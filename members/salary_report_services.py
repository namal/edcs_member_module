"""Read-only payroll calculations and immutable reporting snapshots."""

from contextlib import contextmanager
from datetime import date
from decimal import Decimal
from uuid import uuid4
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import Exists, OuterRef, Q, Subquery
from django.utils import timezone
from .salary_report_models import (
    SalaryDeductionType,
    MemberSalaryDeduction,
    SalaryDeductionReport,
    SalaryDeductionReportLine,
    SalaryLoanInstruction,
    SalaryOtherInstruction,
    SalaryReportSubmission,
    salary_write,
)
from .loan_access import loan_members, loan_zonal_offices
from .loan_calculations import month_date, ZERO
from .ledger_tracking import ledger_actor
from .approval_services import digest, encode


@contextmanager
def writing(actor):
    token, actor_token = salary_write.set(True), ledger_actor.set(actor)
    try:
        yield
    finally:
        salary_write.reset(token)
        ledger_actor.reset(actor_token)


def permission(actor, code):
    if (
        not actor
        or not actor.is_authenticated
        or not actor.is_active
        or not actor.has_perm("members." + code)
    ):
        raise PermissionDenied(
            "The relevant salary deduction report permission is required."
        )


def read_permission(actor):
    if not any(
        actor.has_perm("members." + code)
        for code in (
            "view_salarydeductionreport",
            "add_salarydeductionreport",
            "finalise_salarydeductionreport",
            "submit_salarydeductionreport",
        )
    ):
        raise PermissionDenied


def salary_members(actor, month=None):
    from .lifecycle import validated_ledgers

    members = loan_members(actor).filter(
        status="active",
        member_admitted_date__isnull=False,
        member_admitted_date__lte=timezone.localdate(),
    )
    ledgers = validated_ledgers(OuterRef("pk"))
    if month:
        end = month_date(month, 1)
        members = members.filter(member_admitted_date__lt=end)
        ledgers = ledgers.filter(opened_on__lt=end)
    return members.annotate(
        valid_salary_ledger=Exists(ledgers),
        salary_ledger_id=Subquery(ledgers.values("pk")[:1]),
        salary_ledger_reference=Subquery(ledgers.values("reference")[:1]),
    ).filter(valid_salary_ledger=True)


def visible_reports(actor):
    # Frozen totals require access to the whole sheet. Never export a partial
    # interpretation of an official report's original reference and totals.
    reports = SalaryDeductionReport.objects.filter(
        zonal_office__in=loan_zonal_offices(actor)
    )
    if actor.is_superuser and actor.is_active:
        return reports
    hidden = SalaryDeductionReportLine.objects.filter(report_id=OuterRef("pk")).exclude(
        member__in=loan_members(actor)
    )
    return reports.annotate(has_hidden_members=Exists(hidden)).filter(
        has_hidden_members=False
    )


def _criteria(actor, month, criteria):
    from .models import School
    from .permissions import accessible_districts, scope_queryset

    if not isinstance(month, date) or month.day != 1:
        raise ValidationError("Choose a valid deduction month.")
    month_date(month, 1)
    criteria = criteria or {}
    if set(criteria) - {"district", "offices", "department", "member"}:
        raise ValidationError("Unsupported report filters.")
    data = {
        key: criteria.get(key) or None for key in ("district", "department", "member")
    }
    offices = loan_zonal_offices(actor)
    if data["district"]:
        if not accessible_districts(actor).filter(pk=data["district"]).exists():
            raise PermissionDenied("The district is outside your assigned access.")
        offices = offices.filter(district_id=data["district"])
    selected = sorted(
        set(
            int(pk)
            for pk in (criteria.get("offices") or offices.values_list("pk", flat=True))
        )
    )
    if not selected or set(
        offices.filter(pk__in=selected).values_list("pk", flat=True)
    ) != set(selected):
        raise PermissionDenied(
            "Select zonal offices with ledgers assigned to your account."
        )
    data["offices"] = selected
    if (
        data["department"]
        and not scope_queryset(actor, School.objects.all())
        .filter(pk=data["department"], zonal_office_id__in=selected)
        .exists()
    ):
        raise PermissionDenied("Choose a department in the selected assigned offices.")
    if (
        data["member"]
        and not salary_members(actor, month)
        .filter(pk=data["member"], office_location_id__in=selected)
        .exists()
    ):
        raise ValidationError(
            "Choose a fully active member with a valid ledger in the selected offices."
        )
    return data


def _members(actor, month, criteria):
    rows = salary_members(actor, month).filter(
        office_location_id__in=criteria["offices"]
    )
    if criteria.get("department"):
        rows = rows.filter(school_id=criteria["department"])
    if criteria.get("member"):
        rows = rows.filter(pk=criteria["member"])
    return rows


def _office(office):
    return dict(
        id=office.pk,
        name=office.name,
        address=office.address,
        email=office.email,
        district=office.district.name,
    )


def _data(actor, month, office, members):
    from .models import PaymentPlan
    from .loan_models import LoanInstalment
    from .lifecycle import validated_ledgers

    end = month_date(month, 1)
    rows = []
    errors = []
    ids = [member.pk for member in members]
    claimed = set(
        SalaryDeductionReportLine.objects.filter(
            member_id__in=ids, month=month, is_finalised=True
        ).values_list("member_id", flat=True)
    )
    plans = {
        p.member_id: p
        for p in PaymentPlan.objects.filter(
            member_id__in=ids, agreement_date__lt=end
        ).prefetch_related("amounts__payment_type")
    }
    loans = {}
    extras = {}
    instalments = LoanInstalment.objects.filter(
        loan__member_id__in=ids,
        loan__is_active=True,
        loan__status__in=["active", "overdue"],
        is_current=True,
        due_date__gte=month,
        due_date__lt=end,
        salary_instruction__isnull=True,
    ).select_related("loan__product")
    for row in instalments:
        if row.outstanding > 0:
            loans.setdefault(row.loan.member_id, []).append(
                dict(
                    id=row.pk,
                    loan_id=row.loan_id,
                    reference=row.loan.reference,
                    product=row.loan.product.name,
                    due_date=str(row.due_date),
                    principal=str(row.principal - row.principal_received),
                    interest=str(
                        row.interest - row.interest_received - row.interest_waived
                    ),
                    charges=str(row.charges - row.charges_received),
                    amount=str(row.outstanding),
                )
            )
    additional = (
        MemberSalaryDeduction.objects.filter(
            member_id__in=ids,
            is_active=True,
            deduction_type__is_active=True,
            effective_from__lt=end,
        )
        .filter(Q(effective_to__isnull=True) | Q(effective_to__gte=month))
        .select_related("deduction_type")
        .order_by("pk")
    )
    used_one_time = set(
        SalaryOtherInstruction.objects.filter(
            one_time=True, deduction_id__in=additional.values("pk")
        ).values_list("deduction_id", flat=True)
    )
    for extra in additional:
        if extra.frequency == "one_time" and (
            extra.effective_from < month or extra.pk in used_one_time
        ):
            continue
        extras.setdefault(extra.member_id, []).append(
            dict(
                id=extra.pk,
                name=extra.deduction_type.name,
                frequency=extra.frequency,
                amount=str(extra.amount),
                effective_from=str(extra.effective_from),
                effective_to=str(extra.effective_to or ""),
            )
        )
    for member in members:
        if member.pk in claimed:
            continue
        if not member.salary_ledger_id:
            raise ValidationError(
                "A selected member no longer has a valid ledger assignment. Generate a new preview."
            )
        accounts = []
        if plan := plans.get(member.pk):
            accounts = [
                dict(
                    id=item.pk,
                    account_id=item.payment_type_id,
                    name=item.payment_type.name,
                    amount=str(item.amount),
                )
                for item in plan.amounts.all()
                if item.amount > 0
            ]
        loan_rows = sorted(loans.get(member.pk, []), key=lambda row: row["id"])
        other_rows = extras.get(member.pk, [])
        contributions = sum((Decimal(row["amount"]) for row in accounts), ZERO)
        loan_total = sum((Decimal(row["amount"]) for row in loan_rows), ZERO)
        other_total = sum((Decimal(row["amount"]) for row in other_rows), ZERO)
        computer = (member.computer_no or "").strip()
        if not computer:
            errors.append(
                dict(
                    member_id=member.pk,
                    message=f"{member.member_no} · {member.full_name}: Computer Number / payroll EPF number is missing.",
                )
            )
        snapshot = dict(
            member_no=member.member_no,
            name=member.full_name,
            computer_no=computer,
            department=member.school.name if member.school_id else "",
            office_id=member.office_location_id,
            ledger_id=member.salary_ledger_id,
            ledger=member.salary_ledger_reference,
        )
        rows.append(
            dict(
                member_id=member.pk,
                snapshot=snapshot,
                breakdown=dict(
                    accounts=accounts,
                    loans=loan_rows,
                    other=other_rows,
                    plan_id=plan.pk if plan else None,
                ),
                contributions=contributions,
                loans=loan_total,
                additional=other_total,
                total=contributions + loan_total + other_total,
            )
        )
    rows.sort(
        key=lambda row: (
            row["snapshot"]["department"].casefold(),
            row["snapshot"]["computer_no"],
            row["snapshot"]["member_no"],
        )
    )
    payload = dict(
        month=str(month),
        office=_office(office),
        rows=encode(rows),
        excluded=len(claimed),
    )
    return dict(
        rows=rows,
        errors=errors,
        excluded=len(claimed),
        signature=digest(payload),
        office=payload["office"],
        totals={
            key: sum((row[key] for row in rows), ZERO)
            for key in ("contributions", "loans", "additional", "total")
        },
    )


@transaction.atomic
def generate_reports(actor, month, criteria=None, *, operation_key):
    permission(actor, "add_salarydeductionreport")
    criteria = _criteria(actor, month, criteria)
    signature = digest({"month": str(month), "criteria": criteria})
    prior = visible_reports(actor).filter(batch_key=operation_key)
    if prior.exists():
        if prior.exclude(request_signature=signature, generated_by=actor).exists():
            raise ValidationError(
                "This operation key belongs to a different report request."
            )
        return list(prior)
    members = list(
        _members(actor, month, criteria)
        .select_for_update(of=("self",))
        .select_related("school", "office_location")
        .order_by("pk")
    )
    if not members:
        raise ValidationError(
            "No fully active members with valid ledger assignments match these filters."
        )
    from .models import OfficeLocation

    offices = OfficeLocation.objects.filter(pk__in=criteria["offices"]).select_related(
        "district"
    )
    reports = []
    with writing(actor):
        for office in offices:
            office_members = [
                member for member in members if member.office_location_id == office.pk
            ]
            if not office_members:
                continue
            data = _data(actor, month, office, office_members)
            if not data["rows"]:
                continue
            report = SalaryDeductionReport.objects.create(
                batch_key=operation_key,
                request_signature=signature,
                month=month,
                zonal_office=office,
                criteria=criteria,
                office_snapshot=data["office"],
                source_signature=data["signature"],
                validation_errors=data["errors"],
                excluded_count=data["excluded"],
                total_members=len(data["rows"]),
                total_contributions=data["totals"]["contributions"],
                total_loans=data["totals"]["loans"],
                total_additional=data["totals"]["additional"],
                grand_total=data["totals"]["total"],
                generated_by=actor,
                prepared_by=actor.get_full_name() or actor.username,
            )
            for row in data["rows"]:
                SalaryDeductionReportLine.objects.create(
                    report=report,
                    member_id=row["member_id"],
                    month=month,
                    member_snapshot=row["snapshot"],
                    breakdown=row["breakdown"],
                    **{
                        key: row[key]
                        for key in ("contributions", "loans", "additional", "total")
                    },
                )
            reports.append(report)
    if not reports:
        raise ValidationError(
            "These members already have finalised salary deduction sheets for this month."
        )
    return reports


def _locked_report(actor, pk):
    from .models import Member, Lager
    from .permissions import require_member_access

    member_ids = list(
        SalaryDeductionReportLine.objects.filter(report_id=pk).values_list(
            "member_id", flat=True
        )
    )
    members = list(
        Member.objects.select_for_update().filter(pk__in=member_ids).order_by("pk")
    )
    list(
        Lager.objects.select_for_update()
        .filter(pk__in=[m.lager_id for m in members if m.lager_id])
        .order_by("pk")
    )
    for member in members:
        require_member_access(actor, member)
    return (
        visible_reports(actor)
        .select_for_update(of=("self",))
        .select_related("zonal_office__district")
        .get(pk=pk)
    )


@transaction.atomic
def finalise_report(actor, pk, review_signature, *, checked_by="", authorised_by=""):
    permission(actor, "finalise_salarydeductionreport")
    report = _locked_report(actor, pk)
    if report.status != "draft":
        return report
    if review_signature != report.source_signature:
        raise ValidationError("Review the report breakdown before finalising.")
    criteria = {**report.criteria, "offices": [report.zonal_office_id]}
    members = list(
        _members(actor, report.month, criteria)
        .select_related("school", "office_location")
        .order_by("pk")
    )
    data = _data(actor, report.month, report.zonal_office, members)
    if data["signature"] != report.source_signature:
        raise ValidationError(
            "Members, contributions, loan schedules or additional deductions changed after preview. Generate and review an updated preview."
        )
    if data["errors"]:
        raise ValidationError([row["message"] for row in data["errors"]])
    with writing(actor):
        for line in report.lines.all():
            line.is_finalised = True
            line.save()
            for item in line.breakdown["loans"]:
                SalaryLoanInstruction.objects.create(
                    line=line, instalment_id=item["id"], amount=Decimal(item["amount"])
                )
            for item in line.breakdown["other"]:
                SalaryOtherInstruction.objects.create(
                    line=line,
                    deduction_id=item["id"],
                    month=report.month,
                    one_time=item["frequency"] == "one_time",
                    amount=Decimal(item["amount"]),
                )
        report.status = "finalised"
        report.finalised_by = actor
        report.finalised_at = timezone.now()
        report.checked_by = checked_by
        report.authorised_by = authorised_by
        report.save()
    return report


@transaction.atomic
def save_deduction_type(actor, *, instance=None, **values):
    permission(actor, "manage_salarydeductions")
    with writing(actor):
        obj = instance or SalaryDeductionType()
        for key in ("code", "name", "description", "is_active"):
            if key in values:
                setattr(obj, key, values[key])
        obj.code = obj.code.strip().upper()
        obj.full_clean()
        obj.save()
    return obj


@transaction.atomic
def save_additional(actor, *, instance=None, **values):
    permission(actor, "manage_salarydeductions")
    member = (
        (loan_members(actor) if instance else salary_members(actor))
        .select_for_update()
        .get(pk=values["member"].pk)
    )
    if instance:
        instance = MemberSalaryDeduction.objects.select_for_update().get(
            pk=instance.pk, member__in=loan_members(actor)
        )
    obj = instance or MemberSalaryDeduction(created_by=actor)
    if (
        instance
        and obj.frequency == "one_time"
        and obj.instructions.filter(one_time=True).exists()
    ):
        if any(
            getattr(obj, key) != values[key]
            for key in ("amount", "effective_from", "effective_to")
        ):
            raise ValidationError(
                "This one-time deduction is already in a finalised sheet. Create a new dated deduction for a new charge."
            )
    if instance and (
        obj.member_id != member.pk
        or obj.deduction_type_id != values["deduction_type"].pk
        or obj.frequency != values["frequency"]
    ):
        raise ValidationError(
            "Retain the member, deduction type and frequency; deactivate the record and create a new instruction for different terms."
        )
    for key in (
        "member",
        "deduction_type",
        "amount",
        "frequency",
        "effective_from",
        "effective_to",
        "remarks",
        "is_active",
    ):
        setattr(obj, key, values[key])
    obj.full_clean()
    if not obj.deduction_type.is_active and obj.is_active:
        raise ValidationError("Choose an active deduction type.")
    if obj.is_active:
        first = obj.effective_from.replace(day=1)
        last = (
            obj.effective_from
            if obj.frequency == "one_time"
            else obj.effective_to or date.max
        ).replace(day=1)
        for other in MemberSalaryDeduction.objects.filter(
            member=member, deduction_type=obj.deduction_type, is_active=True
        ).exclude(pk=obj.pk):
            other_start = other.effective_from.replace(day=1)
            other_end = (
                other.effective_from
                if other.frequency == "one_time"
                else other.effective_to or date.max
            ).replace(day=1)
            if first <= other_end and other_start <= last:
                raise ValidationError(
                    "This member already has this deduction type for an overlapping month."
                )
    with writing(actor):
        obj.save()
    return obj


@transaction.atomic
def submit_report(actor, pk, *, method, operation_key):
    permission(actor, "submit_salarydeductionreport")
    report = _locked_report(actor, pk)
    if report.status == "draft":
        raise ValidationError("Finalise the report before submitting or emailing it.")
    previous = SalaryReportSubmission.objects.filter(
        operation_key=operation_key
    ).first()
    if previous:
        if previous.report_id != report.pk or previous.method != method:
            raise ValidationError("This submission key belongs to another request.")
        return previous
    if method not in ("email", "manual"):
        raise ValidationError("Choose email or manual submission.")
    pending = report.submissions.filter(
        method=method, status__in=["queued", "sending", "sent", "uncertain"]
    ).first()
    if pending:
        return pending
    recipient = report.zonal_office.email.strip() if method == "email" else ""
    if method == "email":
        if not recipient:
            raise ValidationError(
                "Configure the zonal office email address in Zonal Office Master before sending."
            )
        validate_email(recipient)
    with writing(actor):
        submission = SalaryReportSubmission.objects.create(
            report=report,
            operation_key=operation_key,
            method=method,
            status="queued" if method == "email" else "sent",
            recipient=recipient,
            created_by=actor,
            completed_at=timezone.now() if method == "manual" else None,
        )
        if method == "manual":
            report.status = "submitted"
            report.submitted_at = report.submitted_at or submission.completed_at
            report.save()
    if method == "email":
        transaction.on_commit(lambda: deliver_email(submission.pk))
    return submission


def deliver_email(pk):
    """Commit the send attempt first; uncertain outcomes are never retried automatically."""
    from django.core.mail import EmailMessage
    from django.conf import settings
    from .salary_report_exports import report_pdf
    import smtplib

    with transaction.atomic():
        submission = (
            SalaryReportSubmission.objects.select_for_update()
            .select_related("report", "created_by")
            .get(pk=pk)
        )
        if submission.status != "queued":
            return
        with writing(submission.created_by):
            submission.status = "sending"
            submission.save()
    status, error = "sent", ""
    attempted = False
    try:
        payload = report_pdf(submission.report)
        message = EmailMessage(
            subject=f"EDCS salary deduction schedule · {submission.report.month:%B %Y} · {submission.report.reference}",
            body=f'Please find the finalised Monthly Salary Deduction Schedule for {submission.report.office_snapshot["name"]}, {submission.report.month:%B %Y}.\nReference: {submission.report.reference}\nTotal members: {submission.report.total_members}\nGrand total: LKR {submission.report.grand_total:,.2f}',
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[submission.recipient],
        )
        message.attach(f"{submission.report.reference}.pdf", payload, "application/pdf")
        attempted = True
        if message.send(fail_silently=False) != 1:
            status, error = (
                "failed",
                "The email backend did not accept the message. You may retry.",
            )
    except (ConnectionRefusedError, smtplib.SMTPRecipientsRefused) as exc:
        status, error = (
            "failed",
            "Email delivery was rejected or unavailable. Check the configured mail service and recipient.",
        )
    except Exception:
        status, error = (
            (
                "uncertain",
                "Delivery could not be confirmed. Check delivery before attempting another submission.",
            )
            if attempted
            else (
                "failed",
                "The PDF attachment could not be prepared; no email was sent.",
            )
        )
    with transaction.atomic(), writing(submission.created_by):
        submission = (
            SalaryReportSubmission.objects.select_for_update()
            .select_related("report")
            .get(pk=pk)
        )
        submission.status = status
        submission.error = error
        submission.completed_at = timezone.now()
        submission.save()
        if status == "sent":
            report = submission.report
            report.status = "submitted"
            report.submitted_at = report.submitted_at or submission.completed_at
            report.save()
