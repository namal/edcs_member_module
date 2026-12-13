"""Locked loan workflows; deduction generation never posts a repayment."""

from contextlib import contextmanager
from decimal import Decimal
from uuid import uuid4

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from .loan_calculations import (
    money,
    calculate_schedule,
    migrated_schedule,
    ZERO,
    month_date,
    department_schedule,
)
from .loan_models import (
    LoanMaster,
    LoanAccount,
    LoanInstalment,
    LoanRepayment,
    LoanAllocation,
    LoanApprovalDecision,
    LoanDeductionBatch,
    LoanDeductionLine,
    LoanAmendment,
    loan_write,
)
from .ledger_tracking import ledger_actor
from .loan_access import loan_members, require_loan_zonal_office


@contextmanager
def writing(actor):
    token, actor_token = loan_write.set(True), ledger_actor.set(actor)
    try:
        yield
    finally:
        ledger_actor.reset(actor_token)
        loan_write.reset(token)


def permission(actor, code):
    if (
        not actor
        or not actor.is_authenticated
        or not actor.is_active
        or not actor.has_perm("members." + code)
    ):
        raise PermissionDenied("The relevant loan permission is required.")


def visible_loans(actor):
    return LoanAccount.objects.filter(member__in=loan_members(actor))


def _member(actor, pk, eligible=True):
    from .models import Member
    from .permissions import require_member_access

    member = loan_members(actor).select_for_update().get(pk=pk)
    require_member_access(actor, member, lock=True)
    if eligible:
        from .financial_eligibility import require_active_member

        require_active_member(member)
    return member


def _loan(actor, pk, eligible=True, *, allow_disabled=False):
    identity = visible_loans(actor).values("member_id").get(pk=pk)
    member = _member(actor, identity["member_id"], eligible)
    loan = (
        LoanAccount.objects.select_for_update(of=("self",))
        .select_related("product", "member", "ledger")
        .get(pk=pk)
    )
    if not allow_disabled and not loan.is_active:
        raise ValidationError(
            "This loan account is disabled. Enable it before recording new operations."
        )
    return loan


def _day(value, label="Date"):
    from django import forms

    day = forms.DateField().clean(value)
    if day > timezone.localdate():
        raise ValidationError(f"{label} cannot be in the future.")
    return day


def _snapshot(product):
    from .approval_services import encode

    return encode(
        {f.attname: getattr(product, f.attname) for f in product._meta.concrete_fields}
    )


def _decision(loan, actor, action, previous, reason="", day=None, extra=None):
    from .approval_services import encode

    return LoanApprovalDecision.objects.create(
        loan=loan,
        actor=actor,
        action=action,
        previous_status=previous,
        updated_status=loan.status,
        reason=reason,
        approval_date=day,
        step=loan.approval_step,
        snapshot=encode(
            {
                "balance": {
                    "principal": str(loan.outstanding_principal),
                    "interest": str(loan.outstanding_interest),
                    "charges": str(loan.outstanding_charges),
                },
                **(extra or {}),
            }
        ),
    )


def _steps(loan, action="add"):
    from .models import ApprovalHierarchy

    policies = ApprovalHierarchy.objects.filter(is_active=True)
    policy = (
        policies.filter(module="loanaccount", action=action).first()
        or policies.filter(module="loanaccount", action="*").first()
        or policies.filter(module="all_modules", action=action).first()
        or policies.filter(module="all_modules", action="*").first()
    )
    steps = []
    if policy:
        for level in policy.levels.order_by("position", "pk"):
            approvers = list(
                level.approvers.filter(is_active=True).values_list("pk", flat=True)
            )
            if not approvers:
                raise ValidationError(
                    "The configured loan approval hierarchy contains an unassigned level."
                )
            steps.append(
                dict(
                    name=level.name,
                    approvers=approvers,
                    allow_self=level.allow_self_approval,
                    allow_rejection=level.allow_rejection,
                )
            )
        if not steps:
            raise ValidationError(
                "The configured loan approval hierarchy has no levels."
            )
    return policy, steps


def _approve_step(actor, steps, index, requester, reject=False):
    permission(actor, "approve_loanaccount")
    if not steps:
        return
    if index >= len(steps):
        raise ValidationError("This approval is already complete.")
    step = steps[index]
    if actor.pk not in step["approvers"]:
        raise PermissionDenied(
            "You are not an approver at the current loan approval level."
        )
    if actor.pk == requester and not step["allow_self"]:
        raise PermissionDenied("This approval level requires a different approver.")
    if reject and not step["allow_rejection"]:
        raise PermissionDenied("Rejection is disabled at this approval level.")


@transaction.atomic
def create_loan(
    actor,
    *,
    member,
    product,
    amount,
    period_months,
    first_repayment_date,
    interest_rate=None,
    rate_frequency=None,
    calculation_method=None,
    repayment_structure=None,
    notes="",
    operation_key=None,
    migration=None,
):
    permission(actor, "add_loanmigrationbatch" if migration else "add_loanaccount")
    member = _member(actor, member.pk)
    key = operation_key or uuid4()
    prior = LoanAccount.objects.filter(operation_key=key).first()
    if prior:
        if (
            prior.member_id != member.pk
            or prior.product_id != product.pk
            or prior.amount != money(amount)
            or prior.period_months != int(period_months)
            or str(prior.first_repayment_date) != str(first_repayment_date)
            or (
                interest_rate is not None
                and prior.interest_rate != Decimal(str(interest_rate))
            )
        ):
            raise ValidationError(
                "This operation key belongs to another loan or different terms."
            )
        return prior
    product = LoanMaster.objects.select_for_update().get(pk=product.pk)
    if not product.is_active and not migration:
        raise ValidationError("Choose an active loan product.")
    if (
        not product.allow_multiple
        and LoanAccount.objects.filter(member=member, product=product)
        .exclude(status__in=["settled", "cancelled"])
        .exists()
    ):
        raise ValidationError(
            "This product permits only one unsettled loan per member."
        )
    rate = (
        product.interest_rate if interest_rate is None else Decimal(str(interest_rate))
    )
    frequency = rate_frequency or product.rate_frequency
    method = calculation_method or product.calculation_method
    structure = repayment_structure or product.repayment_structure
    if not migration and (
        rate != product.interest_rate
        or frequency != product.rate_frequency
        or method != product.calculation_method
        or structure != product.repayment_structure
    ):
        permission(actor, "override_loanrate")
    from .lifecycle import validated_ledgers

    ledger = validated_ledgers(member).get()
    from django import forms

    first = forms.DateField().clean(first_repayment_date)
    calc = calculate_schedule(
        amount, period_months, rate, frequency, method, structure, first
    )
    fields = {}
    if migration:
        effective = _day(migration["migration_date"], "Migration date")
        original_day = (
            _day(migration["original_issued_on"], "Original issued date")
            if migration.get("original_issued_on")
            else None
        )
        if original_day and original_day > effective:
            raise ValidationError(
                "Original issue date cannot follow the migration date."
            )
        if first < effective:
            raise ValidationError(
                "Next repayment date must be on or after the opening balance effective date."
            )
        p, i = money(migration["outstanding_principal"]), money(
            migration.get("outstanding_interest", 0)
        )
        if p > money(amount):
            raise ValidationError(
                "Outstanding principal cannot exceed original loan principal."
            )
        remaining = int(migration["remaining_months"])
        if remaining > int(period_months):
            raise ValidationError(
                "Remaining months cannot exceed the original loan period."
            )
        if not migration.get("existing_reference", "").strip():
            raise ValidationError("Enter the existing loan reference.")
        calc = migrated_schedule(
            p,
            i,
            remaining,
            migration["monthly_principal"],
            migration["monthly_interest"],
            first,
            overdue=migration.get("overdue_amount", 0),
            effective_date=effective,
            start_number=max(1, int(period_months) - remaining + 1),
            method=method,
            rate=rate,
            frequency=frequency,
        )
        fields = dict(
            is_migrated=True,
            existing_reference=migration["existing_reference"].strip(),
            migration_date=effective,
            original_issued_on=original_day,
            opening_principal=p,
            opening_interest=i,
            opening_overdue=money(migration.get("overdue_amount", 0)),
            remaining_months_at_migration=remaining,
            migration_monthly_principal=money(migration["monthly_principal"]),
            migration_monthly_interest=money(migration["monthly_interest"]),
        )
    with writing(actor):
        loan = LoanAccount(
            member=member,
            ledger=ledger,
            product=product,
            operation_key=key,
            amount=money(amount),
            period_months=period_months,
            interest_rate=rate,
            rate_frequency=frequency,
            calculation_method=method,
            repayment_structure=structure,
            first_repayment_date=first,
            notes=notes,
            created_by=actor,
            product_snapshot=_snapshot(product),
            monthly_principal=calc["monthly_principal"],
            monthly_interest=calc["monthly_interest"],
            monthly_payment=calc["monthly_payment"],
            total_interest=calc["total_interest"],
            **fields,
        )
        loan.full_clean()
        loan.save()
        _decision(
            loan,
            actor,
            "created",
            "",
            extra={
                "migrated": loan.is_migrated,
                "product": loan.product_snapshot,
                "terms": {
                    "amount": str(loan.amount),
                    "period_months": loan.period_months,
                    "interest_rate": str(loan.interest_rate),
                    "rate_frequency": loan.rate_frequency,
                    "calculation_method": loan.calculation_method,
                    "first_repayment_date": str(loan.first_repayment_date),
                    "total_interest": str(loan.total_interest),
                },
            },
        )
    return loan


@transaction.atomic
def update_draft(actor, pk, values):
    permission(actor, "change_loanaccount")
    loan = _loan(actor, pk)
    if loan.status != "draft":
        raise ValidationError(
            "Approved or activated terms require a controlled amendment or a return to draft before disbursement."
        )
    allowed = {
        "amount",
        "period_months",
        "first_repayment_date",
        "interest_rate",
        "notes",
    }
    if set(values) - allowed:
        raise ValidationError("Unsupported draft changes.")
    if (
        "interest_rate" in values
        and Decimal(str(values["interest_rate"])) != loan.interest_rate
    ):
        permission(actor, "override_loanrate")
    if loan.is_migrated:
        raise ValidationError(
            "Replace an unapproved migration through verified migration entry; original balances cannot be silently edited."
        )
    with writing(actor):
        for field, value in values.items():
            setattr(loan, field, value)
        calc = calculate_schedule(
            loan.amount,
            loan.period_months,
            loan.interest_rate,
            loan.rate_frequency,
            loan.calculation_method,
            loan.repayment_structure,
            loan.first_repayment_date,
        )
        (
            loan.monthly_principal,
            loan.monthly_interest,
            loan.monthly_payment,
            loan.total_interest,
        ) = [
            calc[k]
            for k in (
                "monthly_principal",
                "monthly_interest",
                "monthly_payment",
                "total_interest",
            )
        ]
        loan.full_clean()
        loan.save()
        _decision(loan, actor, "draft_changed", "draft", extra=values)
    return loan


@transaction.atomic
def submit_loan(actor, pk):
    loan = _loan(actor, pk)
    if loan.is_migrated:
        permission(actor, "add_loanmigrationbatch")
    elif actor.has_perm("members.change_loanaccount"):
        permission(actor, "change_loanaccount")
    elif loan.created_by_id == actor.pk:
        permission(actor, "add_loanaccount")
    else:
        raise PermissionDenied(
            "Only the creator or an authorised loan editor can submit this request."
        )
    if loan.status != "draft":
        raise ValidationError("Only draft loans can be submitted.")
    policy, steps = _steps(loan)
    with writing(actor):
        loan.status = "pending"
        loan.hierarchy = policy
        loan.approval_steps = steps
        loan.approval_step = 0
        loan.save()
        _decision(
            loan,
            actor,
            "submitted",
            "draft",
            extra={"steps": steps, "hierarchy_id": policy.pk if policy else None},
        )
    return loan


def _schedule(loan):
    if loan.department_record:
        return department_schedule(
            loan.amount,
            loan.period_months,
            loan.interest_rate,
            loan.monthly_principal,
            loan.monthly_interest,
            loan.first_repayment_date,
            loan.rate_frequency,
            first_installment=loan.first_installment,
            first_interest=loan.first_interest,
        )
    if loan.is_migrated:
        return migrated_schedule(
            loan.opening_principal,
            loan.opening_interest,
            loan.remaining_months_at_migration,
            loan.migration_monthly_principal,
            loan.migration_monthly_interest,
            loan.first_repayment_date,
            method=loan.calculation_method,
            rate=loan.interest_rate,
            frequency=loan.rate_frequency,
            overdue=loan.opening_overdue,
            effective_date=loan.migration_date,
            start_number=max(
                1, loan.period_months - loan.remaining_months_at_migration + 1
            ),
        )
    return calculate_schedule(
        loan.amount,
        loan.period_months,
        loan.interest_rate,
        loan.rate_frequency,
        loan.calculation_method,
        loan.repayment_structure,
        loan.first_repayment_date,
    )


def _install(loan, calc):
    if LoanInstalment.objects.filter(loan=loan, version=loan.schedule_version).exists():
        raise ValidationError("A repayment schedule already exists for this version.")
    LoanInstalment.objects.bulk_create(
        [
            LoanInstalment(
                loan=loan,
                version=loan.schedule_version,
                number=row["number"],
                due_date=row["due_date"],
                opening_principal=row["opening_principal"],
                principal=row["principal"],
                interest=row["interest"],
                charges=row["charges"],
                closing_principal=row["closing_principal"],
            )
            for row in calc["rows"]
        ]
    )


@transaction.atomic
def record_department_loan(
    actor,
    *,
    member,
    loan_name,
    account_number,
    amount,
    period_months,
    rate_frequency,
    monthly_principal,
    monthly_interest,
    first_repayment_date,
    notes="",
    operation_key=None,
    monthly_payment=None,
    first_installment=None,
    first_interest=None,
):
    """Record an already approved loan once, immediately available to Finance."""
    permission(actor, "add_loanaccount")
    member = _member(actor, member.pk)
    from django import forms
    from .lifecycle import validated_ledgers

    first = forms.DateField().clean(first_repayment_date)
    try:
        product = LoanMaster.objects.select_for_update().get(
            pk=getattr(loan_name, "pk", None),
            is_active=True,
        )
    except LoanMaster.DoesNotExist:
        raise ValidationError("Select an active loan name created in Loan Master.")
    name = product.name
    interest_rate = product.interest_rate
    number = account_number.strip().upper()
    if not name or len(name) > 150 or not number or len(number) > 100:
        raise ValidationError(
            "Enter a loan name and loan account number within the supported lengths."
        )
    calc = department_schedule(
        amount,
        period_months,
        interest_rate,
        monthly_principal,
        monthly_interest,
        first,
        rate_frequency,
        first_installment=first_installment,
        first_interest=first_interest,
    )
    key = operation_key or uuid4()
    prior = LoanAccount.objects.filter(operation_key=key).first()
    if prior:
        if (
            not prior.department_record
            or prior.member_id != member.pk
            or prior.product_id != product.pk
            or prior.account_number != number
            or prior.loan_name != name
            or prior.amount != money(amount)
            or prior.period_months != int(period_months)
            or prior.interest_rate != Decimal(str(interest_rate))
            or prior.rate_frequency != rate_frequency
            or prior.monthly_principal != calc["monthly_principal"]
            or prior.monthly_interest != calc["monthly_interest"]
            or prior.first_installment != calc["rows"][0]["principal"]
            or prior.first_interest != calc["rows"][0]["interest"]
            or prior.first_repayment_date != first
            or prior.notes != notes
        ):
            raise ValidationError(
                "This request was already used for different loan details."
            )
        return prior
    if LoanAccount.objects.filter(account_number=number).exists():
        raise ValidationError("This loan account number is already recorded.")
    with writing(actor):
        loan = LoanAccount(
            member=member,
            ledger=validated_ledgers(member).get(),
            product=product,
            operation_key=key,
            account_number=number,
            department_record=True,
            amount=money(amount),
            period_months=period_months,
            interest_rate=interest_rate,
            rate_frequency=rate_frequency,
            calculation_method="flat",
            first_repayment_date=first,
            monthly_principal=calc["monthly_principal"],
            monthly_interest=calc["monthly_interest"],
            first_installment=calc["rows"][0]["principal"],
            first_interest=calc["rows"][0]["interest"],
            monthly_payment=calc["monthly_payment"],
            total_interest=calc["total_interest"],
            opening_principal=money(amount),
            opening_interest=calc["total_interest"],
            outstanding_principal=money(amount),
            outstanding_interest=calc["total_interest"],
            status="active",
            approval_date=timezone.localdate(),
            product_snapshot=dict(
                name=name,
                amount=str(money(amount)),
                period_months=int(period_months),
                interest_rate=str(interest_rate),
                rate_frequency=rate_frequency,
                source="loan_department",
            ),
            notes=notes,
            created_by=actor,
        )
        loan.full_clean()
        loan.save()
        _install(loan, calc)
        _decision(
            loan,
            actor,
            "department_recorded",
            "",
            reason=notes,
            day=loan.approval_date,
            extra=dict(
                account_number=number,
                loan_name=name,
                approved_amount=str(loan.amount),
                period_months=loan.period_months,
                interest_rate=str(loan.interest_rate),
                rate_frequency=rate_frequency,
                monthly_principal=str(loan.monthly_principal),
                monthly_interest=str(loan.monthly_interest),
                first_installment=(
                    str(loan.first_installment)
                    if loan.first_installment is not None
                    else None
                ),
                first_interest=(
                    str(loan.first_interest)
                    if loan.first_interest is not None
                    else None
                ),
                monthly_payment=str(loan.monthly_payment),
                commencement_date=str(first),
            ),
        )
    return loan


@transaction.atomic
def approve_loan(actor, pk, approval_date, *, reject=False, reason=""):
    permission(actor, "approve_loanaccount")
    loan = _loan(actor, pk)
    if loan.status != "pending":
        raise ValidationError("This loan is not awaiting approval.")
    day = _day(approval_date, "Approval date")
    if not reject and loan.is_migrated and day < loan.migration_date:
        raise ValidationError("Approval cannot predate the verified opening balance.")
    _approve_step(
        actor, loan.approval_steps, loan.approval_step, loan.created_by_id, reject
    )
    if reject and not reason.strip():
        raise ValidationError("Record the rejection reason.")
    with writing(actor):
        previous = loan.status
        if reject:
            loan.status = "draft"
            loan.approval_step = 0
        else:
            loan.approval_step += 1
            if not loan.approval_steps or loan.approval_step >= len(
                loan.approval_steps
            ):
                loan.status = "approved"
                loan.approval_date = day
                loan.approved_by = actor
                if loan.is_migrated:
                    calc = _schedule(loan)
                    _install(loan, calc)
                    loan.outstanding_principal = loan.opening_principal
                    loan.outstanding_interest = loan.opening_interest
                    loan.status = "active"
                    from .ledger_tracking import record_event
                    from .lifecycle import validated_ledgers

                    record_event(
                        loan, validated_ledgers(loan.member).get(), None, "created"
                    )
        loan.save()
        _decision(
            loan, actor, "rejected" if reject else "approved", previous, reason, day
        )
    return loan


@transaction.atomic
def disburse_loan(actor, pk, day, *, operation_key, reference=""):
    permission(actor, "disburse_loanaccount")
    loan = _loan(actor, pk)
    prior = LoanRepayment.objects.filter(operation_key=operation_key).first()
    if prior:
        if (
            prior.loan_id != loan.pk
            or prior.kind != "disbursement"
            or str(prior.posted_on) != str(day)
        ):
            raise ValidationError(
                "This operation key belongs to another financial posting."
            )
        return loan
    if loan.is_migrated:
        raise ValidationError("Migrated balances never create a new disbursement.")
    if loan.status != "approved" or not loan.approval_date:
        raise ValidationError("Complete loan approval before disbursement.")
    if not loan.product.is_active:
        raise ValidationError(
            "This loan product is inactive; review before disbursement."
        )
    day = _day(day, "Disbursement date")
    if day < loan.approval_date or day > loan.first_repayment_date:
        raise ValidationError(
            f"Disbursement was not posted. The date must be between "
            f"{loan.approval_date:%d %B %Y} (approval) and "
            f"{loan.first_repayment_date:%d %B %Y} (first repayment), inclusive. "
            "If these dates are incorrect, return the loan to draft, correct it "
            "and obtain approval again."
        )
    with writing(actor):
        calc = _schedule(loan)
        _install(loan, calc)
        LoanRepayment.objects.create(
            loan=loan,
            operation_key=operation_key,
            kind="disbursement",
            posted_on=day,
            principal=loan.amount,
            reference=reference,
            posted_by=actor,
            details={"scheduled_interest": str(calc["total_interest"])},
        )
        loan.status = "active"
        loan.disbursed_on = day
        loan.outstanding_principal = loan.amount
        loan.outstanding_interest = calc["total_interest"]
        loan.save()
        _decision(loan, actor, "disbursed", "approved", day=day)
    return loan


def _repayment_plan(
    actor,
    loan,
    amount,
    day,
    settle,
    operation_key,
    reference,
    remarks,
    *,
    allow_zero=False,
):
    from copy import copy
    from .loan_repayments import simulate_repayments

    if loan.status not in ("active", "overdue"):
        raise ValidationError("Only active or overdue loans accept repayments.")
    # Loan Department entries record an already approved loan. Their approval_date
    # is the entry date, so it cannot serve as a lower limit for actual receipts.
    opening_date = loan.migration_date if loan.is_migrated else loan.disbursed_on
    if not loan.department_record and day < opening_date:
        raise ValidationError(
            "Payment cannot predate the loan record, disbursement or migrated opening balance."
        )
    # An approved amendment fixes a new opening balance and contractual schedule.
    # Changing the preceding balance must go through that approval workflow.
    if loan.postings.filter(kind="reschedule", posted_on__gt=day).exists():
        raise ValidationError(
            "A payment before an approved reschedule requires an approved correction "
            "to that reschedule's opening balance."
        )
    if settle and not loan.product_snapshot.get("allow_early_settlement", True):
        raise ValidationError("Early settlement is disabled for this loan product.")
    if settle and loan.postings.filter(kind="repayment", posted_on__gt=day).exists():
        raise ValidationError(
            "Full early settlement must be dated on or after all existing receipts."
        )
    rows = list(
        loan.instalments.select_for_update()
        .filter(is_current=True)
        .order_by("due_date", "number", "pk")
    )
    rows = [copy(row) for row in rows]
    waivers = []
    if settle and loan.product_snapshot.get(
        "waive_future_interest_on_settlement", False
    ):
        permission(actor, "waive_loaninterest")
        for row in rows:
            if row.due_date > day:
                waiver = row.interest - row.interest_received - row.interest_waived
                if waiver:
                    row.interest_waived += waiver
                    waivers.append((row.pk, waiver))
    waived = sum((value for _, value in waivers), ZERO)
    if (
        amount < ZERO
        or (amount == ZERO and not allow_zero)
        or amount > loan.outstanding_total - waived
    ):
        raise ValidationError(
            "Payment must be positive and cannot exceed the outstanding loan balance."
        )
    if settle and amount != loan.outstanding_total - waived:
        raise ValidationError(
            "Early settlement must cover the full remaining principal, applicable interest and charges."
        )
    repayments = list(
        loan.postings.filter(
            kind="repayment",
            allocations__is_current=True,
            allocations__instalment__is_current=True,
        )
        .distinct()
        .order_by("posted_on", "pk")
    )
    reversal = (
        loan.postings.filter(kind="reversal").order_by("-posted_on", "-pk").first()
    )
    if reversal:
        if day < reversal.posted_on:
            raise ValidationError(
                "A repayment before an approved repayment reversal requires an approved accounting correction."
            )
        repayments = [
            entry
            for entry in repayments
            if (entry.posted_on, entry.pk) > (reversal.posted_on, reversal.pk)
        ]
        replay_ids = [entry.pk for entry in repayments]
        by_id = {row.pk: row for row in rows}
        for allocation in LoanAllocation.objects.filter(
            posting_id__in=replay_ids, is_current=True
        ):
            row = by_id[allocation.instalment_id]
            for component in ("principal", "interest", "charges"):
                setattr(
                    row,
                    component + "_received",
                    getattr(row, component + "_received")
                    - getattr(allocation, component),
                )
        frozen_dates = {}
        for allocation in (
            LoanAllocation.objects.filter(instalment_id__in=by_id, is_current=True)
            .exclude(posting_id__in=replay_ids)
            .select_related("posting")
        ):
            frozen_dates[allocation.instalment_id] = max(
                frozen_dates.get(
                    allocation.instalment_id, allocation.posting.posted_on
                ),
                allocation.posting.posted_on,
            )
        for row in rows:
            row.received_on = frozen_dates.get(row.pk)
    # Recoveries retain their original approval date during chronological replay.
    recoveries = {}
    recovery_decisions = {
        decision.snapshot.get("posting"): decision.snapshot.get("due_date")
        for decision in loan.decisions.filter(action="recovery_approved")
    }
    for entry in loan.postings.filter(kind="recovery"):
        row_id = entry.details.get("instalment_id")
        if row_id is None:
            due = recovery_decisions.get(entry.pk)
            row_id = next((row.pk for row in rows if str(row.due_date) == due), None)
        if row_id is not None:
            recoveries.setdefault(row_id, []).append((entry.posted_on, entry.charges))
    candidate = LoanRepayment(
        loan=loan,
        operation_key=operation_key,
        kind="repayment",
        posted_on=day,
        # The simulator reads the cash amount before assigning components.
        principal=amount,
        interest=ZERO,
        charges=ZERO,
        reference=reference,
        remarks=remarks,
        posted_by=actor,
        details={
            "received_reconciled": True,
            "early_settlement": settle,
            "schedule_version": loan.schedule_version,
        },
    )
    rows, results = simulate_repayments(
        loan, rows, repayments, candidate, recoveries, reset_received=not bool(reversal)
    )
    return rows, results, candidate, waivers


def _receipt_snapshot(result):
    return {key: str(value) for key, value in result["breakdown"].items()}


@transaction.atomic
def preview_repayment(
    actor, pk, *, amount, received_on, settle=False, allow_zero=False
):
    permission(actor, "add_loanrepayment")
    loan = _loan(actor, pk)
    amount = money(amount)
    day = _day(received_on, "Payment received date")
    rows, results, candidate, waivers = _repayment_plan(
        actor, loan, amount, day, settle, uuid4(), "", "", allow_zero=allow_zero
    )
    result = next(result for result in results if result["posting"] is candidate)
    preview = {
        **_receipt_snapshot(result),
        "loan_id": loan.pk,
        "member_id": loan.member_id,
        "loan_name": loan.loan_name,
        "loan_account_number": loan.account_number or loan.reference,
        "outstanding_balance": str(loan.outstanding_total),
        "remaining_instalments_after_posting": sum(
            row.number > 0 and row.outstanding > ZERO for row in rows
        ),
        "balance_before_posting": {
            "principal": str(loan.outstanding_principal),
            "interest": str(loan.outstanding_interest),
            "charges": str(loan.outstanding_charges),
            "version": loan.schedule_version,
            "latest_posting_id": loan.postings.order_by("-pk")
            .values_list("pk", flat=True)
            .first(),
        },
        "received_on": str(day),
        "outstanding_principal_after_posting": str(
            sum((row.principal - row.principal_received for row in rows), ZERO)
        ),
        "outstanding_interest_after_posting": str(
            sum(
                (
                    row.interest - row.interest_received - row.interest_waived
                    for row in rows
                ),
                ZERO,
            )
        ),
        "interest_waived": str(sum((value for _, value in waivers), ZERO)),
        "later_receipts_recalculated": sum(
            result["posting"].pk is not None and result["posting"].posted_on > day
            for result in results
        ),
    }
    from .approval_services import digest

    preview["fingerprint"] = digest(preview)
    return preview


@transaction.atomic
def post_repayment(
    actor,
    pk,
    *,
    amount,
    received_on,
    operation_key,
    confirmed,
    reference="",
    remarks="",
    settle=False,
    source_module="member_loans",
):
    permission(actor, "add_loanrepayment")
    if source_module not in (
        "member_loans",
        "receive_contribution",
        "debit_credit",
        "account_transfer",
    ):
        raise ValidationError("Choose a supported loan repayment source.")
    loan = _loan(actor, pk)
    previous = LoanRepayment.objects.filter(operation_key=operation_key).first()
    amount = money(amount)
    day = _day(received_on, "Payment received date")
    if previous:
        if (
            previous.loan_id != loan.pk
            or previous.kind != "repayment"
            or previous.principal + previous.interest + previous.charges != amount
            or previous.posted_on != day
            or previous.details.get("early_settlement", False) != settle
            or previous.source_module != source_module
        ):
            raise ValidationError(
                "This receipt key was already used for a different payment."
            )
        return previous
    if not confirmed:
        raise ValidationError(
            "Confirm that the actual payment was received and reconciled before posting."
        )
    rows, results, posting, waivers = _repayment_plan(
        actor, loan, amount, day, settle, operation_key, reference, remarks
    )
    posting.details["source_module"] = source_module
    with writing(actor):
        waived = sum((value for _, value in waivers), ZERO)
        if waived:
            LoanRepayment.objects.create(
                loan=loan,
                kind="waiver",
                posted_on=day,
                interest=waived,
                posted_by=actor,
                remarks="Configured early-settlement future-interest waiver",
                reference=reference,
                details={"instalments": {str(pk): str(value) for pk, value in waivers}},
            )
        # Save the new cash receipt once. Existing receipts retain date, amount,
        # reference and author; only their derived allocation may be revised.
        new_result = next(result for result in results if result["posting"] is posting)
        for component, value in new_result["totals"].items():
            setattr(posting, component, value)
        posting.details["breakdown"] = _receipt_snapshot(new_result)
        posting.save()
        for result in results:
            entry = result["posting"]
            old_allocations = list(entry.allocations.filter(is_current=True))
            old_parts = {
                allocation.instalment_id: {
                    key: getattr(allocation, key)
                    for key in ("principal", "interest", "charges")
                }
                for allocation in old_allocations
            }
            new_parts = dict(result["allocations"])
            breakdown = _receipt_snapshot(result)
            if entry is not posting and (
                old_parts != new_parts
                or (
                    entry.details.get("breakdown")
                    and any(
                        breakdown.get(key) != value
                        for key, value in entry.details["breakdown"].items()
                    )
                )
            ):
                from .ledger_tracking import ledger_context, record_event

                from .audit_tracking import snapshot, write_event

                audit_before = snapshot(entry)
                before = {
                    key: str(getattr(entry, key))
                    for key in ("principal", "interest", "charges")
                }
                entry.details = {
                    **entry.details,
                    "breakdown": breakdown,
                    "recalculated_by_posting": posting.pk,
                }
                for component, value in result["totals"].items():
                    setattr(entry, component, value)
                # Apply the existing ledger access and historical-record rules.
                _, ledger, record = ledger_context(entry)
                LoanRepayment.objects.filter(pk=entry.pk).update(
                    **result["totals"], details=entry.details
                )
                if ledger:
                    record_event(entry, ledger, record, "updated")
                write_event(
                    entry, "updated", audit_before, snapshot(entry), actor=actor
                )
                _decision(
                    loan,
                    actor,
                    "payment_reallocated",
                    loan.status,
                    reason=f"Allocation and balances for receipt #{entry.pk} recalculated after receipt #{posting.pk}.",
                    day=entry.posted_on,
                    extra={
                        "posting": entry.pk,
                        "trigger_posting": posting.pk,
                        "previous_allocation": before,
                        "allocation": {
                            key: str(value) for key, value in result["totals"].items()
                        },
                    },
                )
            if old_parts != new_parts:
                # Never delete the previous financial allocation history.
                for allocation in old_allocations:
                    allocation.is_current = False
                    allocation.save(update_fields=["is_current"])
                for row_id, parts in result["allocations"]:
                    LoanAllocation.objects.create(
                        posting=entry, instalment_id=row_id, **parts
                    )
        for row in rows:
            row.save()
        loan.outstanding_principal = sum(
            (row.principal - row.principal_received for row in rows), ZERO
        )
        loan.outstanding_interest = sum(
            (
                row.interest - row.interest_received - row.interest_waived
                for row in rows
            ),
            ZERO,
        )
        loan.outstanding_charges = sum(
            (row.charges - row.charges_received for row in rows), ZERO
        )
        before = loan.status
        loan.status = (
            "settled"
            if loan.outstanding_total == ZERO
            else (
                "overdue"
                if any(
                    row.outstanding and row.due_date < timezone.localdate()
                    for row in rows
                )
                else "active"
            )
        )
        loan.save()
        _decision(
            loan,
            actor,
            "payment_posted",
            before,
            day=day,
            extra={
                "posting": posting.pk,
                "amount": str(amount),
                "source_module": source_module,
                "breakdown": posting.details["breakdown"],
            },
        )
    return posting


@transaction.atomic
def set_loan_active(actor, pk, active, reason):
    permission(actor, "change_loanaccount")
    loan = _loan(actor, pk, eligible=False, allow_disabled=True)
    if not reason.strip():
        raise ValidationError(
            "Record the reason for enabling or disabling this account."
        )
    if loan.is_active == active:
        return loan
    with writing(actor):
        before = loan.is_active
        loan.is_active = active
        loan.save(update_fields=["is_active", "updated_at"])
        _decision(
            loan,
            actor,
            "enable" if active else "disable",
            loan.status,
            reason,
            extra={"account_enabled_before": before, "account_enabled_after": active},
        )
    return loan


@transaction.atomic
def change_loan_status(actor, pk, action, reason):
    permission(actor, "change_loanaccount")
    loan = _loan(actor, pk, eligible=False)
    if not reason.strip():
        raise ValidationError("Record the reason for this action.")
    previous = loan.status
    if action == "cancel":
        if loan.status not in ("draft", "pending", "approved"):
            raise ValidationError(
                "A disbursed or migrated active obligation cannot be cancelled."
            )
        new = "cancelled"
    elif action == "suspend":
        if loan.status not in ("active", "overdue"):
            raise ValidationError("Only an active loan can be suspended.")
        new = "suspended"
    elif action == "resume":
        if loan.status != "suspended":
            raise ValidationError("This loan is not suspended.")
        _member(actor, loan.member_id)
        new = "active"
    elif action == "revise":
        if loan.status not in ("pending", "approved") or loan.disbursed_on:
            raise ValidationError("Only an undisbursed request can return to draft.")
        new = "draft"
    else:
        raise ValidationError("Choose a valid loan action.")
    with writing(actor):
        loan.status = new
        if new == "draft":
            loan.approval_date = None
            loan.approved_by = None
            loan.approval_step = 0
        loan.save()
        _decision(loan, actor, action, previous, reason)
    return loan


@transaction.atomic
def add_recovery(actor, pk, amount, due_date, reason, *, operation_key):
    permission(actor, "approve_loanaccount")
    loan = _loan(actor, pk)
    amount = money(amount)
    prior = LoanRepayment.objects.filter(operation_key=operation_key).first()
    if prior:
        if (
            prior.loan_id != loan.pk
            or prior.kind != "recovery"
            or prior.charges != amount
        ):
            raise ValidationError(
                "This recovery key was already used for another posting."
            )
        return prior
    if amount <= 0 or loan.status not in ("active", "overdue") or not reason.strip():
        raise ValidationError(
            "Enter a positive approved recovery and its reason for an active loan."
        )
    from django import forms

    due = forms.DateField().clean(due_date)
    with writing(actor):
        row = loan.instalments.filter(is_current=True, due_date=due).first()
        if row is None:
            number = (
                loan.instalments.filter(version=loan.schedule_version)
                .order_by("-number")
                .values_list("number", flat=True)
                .first()
                or 0
            ) + 1
            row = LoanInstalment(
                loan=loan,
                version=loan.schedule_version,
                number=number,
                due_date=due,
                opening_principal=loan.outstanding_principal,
                principal=ZERO,
                interest=ZERO,
                closing_principal=loan.outstanding_principal,
            )
        row.charges += amount
        row.save()
        loan.outstanding_charges += amount
        loan.save()
        posting = LoanRepayment.objects.create(
            loan=loan,
            operation_key=operation_key,
            kind="recovery",
            posted_on=timezone.localdate(),
            charges=amount,
            remarks=reason,
            posted_by=actor,
            details={"instalment_id": row.pk},
        )
        _decision(
            loan,
            actor,
            "recovery_approved",
            loan.status,
            reason,
            extra={"posting": posting.pk, "due_date": str(due), "amount": str(amount)},
        )
    return posting


@transaction.atomic
def propose_amendment(
    actor, pk, period_months, interest_rate, first_repayment_date, reason
):
    permission(actor, "reschedule_loanaccount")
    loan = _loan(actor, pk)
    if loan.status not in ("active", "overdue") or not reason.strip():
        raise ValidationError(
            "An active loan and a detailed amendment reason are required."
        )
    if loan.amendments.filter(status="pending").exists():
        raise ValidationError("A rescheduling request already awaits approval.")
    if Decimal(str(interest_rate)) != loan.interest_rate:
        permission(actor, "override_loanrate")
    from django import forms

    first = forms.DateField().clean(first_repayment_date)
    if first < timezone.localdate():
        raise ValidationError("The new repayment schedule cannot start in the past.")
    calculate_schedule(
        loan.outstanding_principal,
        period_months,
        interest_rate,
        loan.rate_frequency,
        loan.calculation_method,
        loan.repayment_structure,
        first,
    )
    policy, steps = _steps(loan, "change")
    with writing(actor):
        amendment = LoanAmendment.objects.create(
            loan=loan,
            period_months=period_months,
            interest_rate=interest_rate,
            first_repayment_date=first,
            reason=reason,
            balance_snapshot={
                "principal": str(loan.outstanding_principal),
                "interest": str(loan.outstanding_interest),
                "charges": str(loan.outstanding_charges),
                "version": loan.schedule_version,
            },
            approval_steps=steps,
            created_by=actor,
        )
        _decision(
            loan,
            actor,
            "amendment_requested",
            loan.status,
            reason,
            extra={
                "amendment": amendment.pk,
                "hierarchy_id": policy.pk if policy else None,
                "steps": steps,
            },
        )
    return amendment


@transaction.atomic
def approve_amendment(actor, pk, amendment_pk, *, reject=False, reason=""):
    permission(actor, "approve_loanaccount")
    loan = _loan(actor, pk)
    amendment = LoanAmendment.objects.select_for_update().get(
        pk=amendment_pk, loan=loan
    )
    if amendment.status != "pending":
        raise ValidationError("This amendment is no longer pending.")
    _approve_step(
        actor,
        amendment.approval_steps,
        amendment.approval_step,
        amendment.created_by_id,
        reject,
    )
    if reject:
        if not reason.strip():
            raise ValidationError("Enter the rejection reason.")
        with writing(actor):
            amendment.status = "rejected"
            amendment.save()
            _decision(
                loan,
                actor,
                "amendment_rejected",
                loan.status,
                reason,
                extra={"amendment": amendment.pk},
            )
        return amendment
    current = {
        "principal": str(loan.outstanding_principal),
        "interest": str(loan.outstanding_interest),
        "charges": str(loan.outstanding_charges),
        "version": loan.schedule_version,
    }
    if current != amendment.balance_snapshot:
        raise ValidationError(
            "Loan balances changed after the amendment request. Reject it and submit a revised request."
        )
    with writing(actor):
        amendment.approval_step += 1
        if not amendment.approval_steps or amendment.approval_step >= len(
            amendment.approval_steps
        ):
            today = timezone.localdate()
            due_interest = sum(
                (
                    row.interest - row.interest_received - row.interest_waived
                    for row in loan.instalments.filter(
                        is_current=True, due_date__lte=today
                    )
                ),
                ZERO,
            )
            LoanInstalment.objects.filter(loan=loan, is_current=True).update(
                is_current=False
            )
            old_interest = loan.outstanding_interest
            loan.schedule_version += 1
            calc = calculate_schedule(
                loan.outstanding_principal,
                amendment.period_months,
                amendment.interest_rate,
                loan.rate_frequency,
                loan.calculation_method,
                loan.repayment_structure,
                amendment.first_repayment_date,
            )
            loan.period_months = amendment.period_months
            loan.interest_rate = amendment.interest_rate
            loan.first_repayment_date = amendment.first_repayment_date
            loan.monthly_principal, loan.monthly_interest, loan.monthly_payment = [
                calc[k]
                for k in ("monthly_principal", "monthly_interest", "monthly_payment")
            ]
            loan.total_interest = calc["total_interest"] + due_interest
            loan.outstanding_interest = loan.total_interest
            _install(loan, calc)
            if due_interest or loan.outstanding_charges:
                LoanInstalment.objects.create(
                    loan=loan,
                    version=loan.schedule_version,
                    number=0,
                    due_date=today,
                    opening_principal=loan.outstanding_principal,
                    principal=ZERO,
                    interest=due_interest,
                    charges=loan.outstanding_charges,
                    closing_principal=loan.outstanding_principal,
                )
            amendment.status = "approved"
            amendment.approved_by = actor
            amendment.approved_at = timezone.now()
            loan.save()
            LoanRepayment.objects.create(
                loan=loan,
                kind="reschedule",
                posted_on=today,
                posted_by=actor,
                remarks=f"Approved amendment {amendment.pk}; prior interest {old_interest}; revised interest {loan.outstanding_interest}",
                details={
                    "amendment_id": amendment.pk,
                    "old_interest": str(old_interest),
                    "new_interest": str(loan.outstanding_interest),
                },
            )
        amendment.save()
        _decision(
            loan,
            actor,
            "amendment_approved",
            loan.status,
            amendment.reason,
            extra={"amendment": amendment.pk},
        )
    return amendment


@transaction.atomic
def generate_deductions(actor, month, zonal_office):
    permission(actor, "add_loandeductionbatch")
    require_loan_zonal_office(actor, zonal_office.pk)
    from .models import OfficeLocation

    OfficeLocation.objects.select_for_update().get(pk=zonal_office.pk)
    month = month.replace(day=1)
    end = month_date(month, 1)
    existing = (
        LoanDeductionBatch.objects.select_for_update()
        .filter(month=month, zonal_office=zonal_office)
        .first()
    )
    from .models import Member

    list(
        Member.objects.select_for_update()
        .filter(
            pk__in=loan_members(actor).filter(office_location=zonal_office).values("pk")
        )
        .order_by("pk")
    )
    rows = (
        LoanInstalment.objects.filter(
            loan__in=visible_loans(actor).filter(
                is_active=True,
                status__in=["active", "overdue"],
                member__office_location=zonal_office,
            ),
            is_current=True,
            due_date__lt=end,
        )
        .select_related("loan__member", "loan__product", "loan__ledger")
        .order_by("loan__member_id", "loan_id", "due_date", "pk")
    )
    with writing(actor):
        batch = existing or LoanDeductionBatch.objects.create(
            month=month, zonal_office=zonal_office, generated_by=actor
        )
        for row in rows:
            if row.outstanding <= 0:
                continue
            # Keep one payroll instruction per instalment until actual receipt.
            # Unreceived prior instructions remain visible in their source sheet.
            if LoanDeductionLine.objects.filter(instalment=row).exists():
                continue
            member = row.loan.member
            from .lifecycle import validated_ledgers

            ledger = validated_ledgers(member).first()
            from .financial_eligibility import require_active_member

            try:
                require_active_member(member)
            except ValidationError:
                continue
            LoanDeductionLine.objects.create(
                batch=batch,
                instalment=row,
                principal=row.principal - row.principal_received,
                interest=row.interest - row.interest_received - row.interest_waived,
                charges=row.charges - row.charges_received,
                payroll_snapshot=dict(
                    member_no=member.member_no,
                    name=member.full_name,
                    computer_no=member.computer_no or "",
                    ledger=(ledger.reference if ledger else row.loan.ledger.reference),
                    zonal_office_id=member.office_location_id,
                    loan_reference=row.loan.reference,
                    product_id=row.loan.product_id,
                    product_name=row.loan.product.name,
                    outstanding=str(row.loan.outstanding_total),
                    remaining_months=row.loan.remaining_months,
                ),
            )
    return batch


def deduction_matrix(batch, actor):
    if not actor.has_perm("members.view_loandeductionbatch"):
        permission(actor, "add_loandeductionbatch")
    require_loan_zonal_office(actor, batch.zonal_office_id)
    lines = batch.lines.filter(
        instalment__loan__member__in=loan_members(actor)
    ).select_related("instalment__loan__product")
    products = {}
    members = {}
    for line in lines:
        snap = line.payroll_snapshot
        pid = snap["product_id"]
        products[pid] = snap["product_name"]
        member = members.setdefault(
            line.instalment.loan.member_id,
            dict(snapshot=snap, products={}, total=ZERO, details=[]),
        )
        member["products"][pid] = member["products"].get(pid, ZERO) + line.total
        member["total"] += line.total
        member["details"].append(line)
    columns = sorted(products.items(), key=lambda item: item[1])
    rows = []
    for value in members.values():
        value["cells"] = [value["products"].get(pid, ZERO) for pid, name in columns]
        rows.append(value)
    return dict(
        columns=columns,
        rows=sorted(
            rows,
            key=lambda row: (
                row["snapshot"]["computer_no"],
                row["snapshot"]["member_no"],
            ),
        ),
        totals=[
            sum((row["products"].get(pid, ZERO) for row in rows), ZERO)
            for pid, name in columns
        ],
        total=sum((row["total"] for row in rows), ZERO),
    )


def balances_as_of(loan, day):
    """Rebuild debt from retained opening balances and immutable financial postings."""
    p = i = c = ZERO
    if loan.department_record and (
        loan.approval_date <= day
        or loan.postings.filter(kind="repayment", posted_on__lte=day).exists()
    ):
        # A receipt received before entry proves the approved obligation existed
        # on that date. Recognize its opening balance before subtracting receipts.
        p, i = loan.opening_principal, loan.opening_interest
    if loan.is_migrated and loan.migration_date <= day and loan.approval_date:
        p, i = loan.opening_principal, loan.opening_interest
    for entry in loan.postings.filter(posted_on__lte=day).order_by("posted_on", "pk"):
        if entry.kind == "disbursement":
            p += entry.principal
            i += Decimal(entry.details["scheduled_interest"])
        elif entry.kind == "repayment":
            p -= entry.principal
            i -= entry.interest
            c -= entry.charges
        elif entry.kind == "reversal":
            p += entry.principal
            i += entry.interest
            c += entry.charges
        elif entry.kind == "waiver":
            i -= entry.interest
        elif entry.kind == "recovery":
            c += entry.charges
        elif entry.kind == "reschedule":
            i += Decimal(entry.details["new_interest"]) - Decimal(
                entry.details["old_interest"]
            )
    return dict(principal=p, interest=i, charges=c, total=p + i + c)


@transaction.atomic
def reverse_transfer_repayment(
    actor, pk, original_pk, day, *, operation_key, transfer_reference
):
    """Append a compensating loan posting after independent transfer reversal approval.

    Earlier repayments remain dated and allocated as posted. Subsequent receipts
    start from this audited reversal boundary and reuse the normal simulator.
    """
    from .account_transfer_models import AccountTransfer, transfer_write

    permission(actor, "reverse_accounttransfer")
    permission(actor, "add_loanrepayment")
    loan = _loan(actor, pk)
    day = _day(day, "Reversal date")
    transfer = AccountTransfer.objects.select_for_update().get(
        reference=transfer_reference, loan_repayment_id=original_pk, to_loan=loan
    )
    if (
        not transfer_write.get()
        or transfer.status != "completed"
        or transfer.reversal_status != "approved"
        or transfer.reversal_approved_by_id != actor.pk
        or transfer.reversal_step != len(transfer.reversal_steps)
        or transfer.reversal_requested_by_id == actor.pk
    ):
        raise ValidationError(
            "Complete independent account transfer reversal approval first."
        )
    original = loan.postings.get(
        pk=original_pk, kind="repayment", details__source_module="account_transfer"
    )
    previous = loan.postings.filter(operation_key=operation_key).first()
    if previous:
        return previous
    if loan.postings.filter(kind="reversal", details__reverses=original.pk).exists():
        raise ValidationError("This repayment has already been reversed.")
    if (
        loan.status not in ("active", "overdue", "settled")
        or day < original.posted_on
        or loan.postings.filter(posted_on__gt=day).exists()
    ):
        raise ValidationError(
            "Choose a reversal date after existing loan transactions for an eligible loan."
        )
    allocations = list(
        original.allocations.filter(is_current=True).select_related("instalment")
    )
    if not allocations or any(not item.instalment.is_current for item in allocations):
        raise ValidationError(
            "An approved reschedule changed this repayment schedule. Correct the reschedule through approval before reversal."
        )
    with writing(actor):
        for allocation in allocations:
            row = LoanInstalment.objects.select_for_update().get(
                pk=allocation.instalment_id
            )
            for component in ("principal", "interest", "charges"):
                setattr(
                    row,
                    component + "_received",
                    getattr(row, component + "_received")
                    - getattr(allocation, component),
                )
            allocation.is_current = False
            allocation.save(update_fields=["is_current"])
            row.received_on = (
                row.allocations.filter(is_current=True)
                .order_by("-posting__posted_on", "-posting__pk")
                .values_list("posting__posted_on", flat=True)
                .first()
            )
            row.save()
        posting = LoanRepayment.objects.create(
            loan=loan,
            operation_key=operation_key,
            kind="reversal",
            posted_on=day,
            principal=original.principal,
            interest=original.interest,
            charges=original.charges,
            reference=transfer_reference,
            remarks=transfer.reversal_reason,
            posted_by=actor,
            details={
                "source_module": "account_transfer",
                "reverses": original.pk,
                "approved_transfer": transfer.pk,
            },
        )
        loan.outstanding_principal += original.principal
        loan.outstanding_interest += original.interest
        loan.outstanding_charges += original.charges
        before = loan.status
        loan.status = (
            "overdue"
            if any(
                row.outstanding and row.due_date < timezone.localdate()
                for row in loan.instalments.filter(is_current=True)
            )
            else "active"
        )
        loan.save()
        _decision(
            loan,
            actor,
            "repayment_reversed",
            before,
            transfer.reversal_reason,
            day=day,
            extra={
                "posting": posting.pk,
                "reverses": original.pk,
                "transfer": transfer.pk,
            },
        )
    return posting
