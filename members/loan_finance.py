"""Live Loan Management data for Finance; reads never create payroll instructions."""

from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from .loan_access import loan_members, require_loan_zonal_office
from .loan_calculations import ZERO, month_date


def finance_data(actor, month, *, zonal_office=None, member=None):
    from .loan_services import permission, visible_loans
    from .lifecycle import validated_ledgers
    from .models import PaymentPlan
    from .salary_report_models import MemberSalaryDeduction

    permission(actor, "view_loanaccount")
    month = month.replace(day=1)
    end = month_date(month, 1)
    members = loan_members(actor)
    if zonal_office:
        require_loan_zonal_office(actor, zonal_office.pk)
        members = members.filter(office_location=zonal_office)
    if member:
        # Never trust a supplied member instance to grant record access.
        if not loan_members(actor).filter(pk=member.pk).exists():
            from django.core.exceptions import PermissionDenied

            raise PermissionDenied
        members = members.filter(pk=member.pk)
    members = (
        members.filter(
            status="active",
            member_admitted_date__isnull=False,
            member_admitted_date__lte=timezone.localdate(),
            member_admitted_date__lt=end,
        )
        .annotate(
            valid_ledger=Exists(
                validated_ledgers(OuterRef("pk")).filter(opened_on__lt=end)
            )
        )
        .filter(valid_ledger=True)
        .select_related("office_location")
        .order_by("member_no", "pk")
    )
    people = {person.pk: person for person in members}
    plans = {
        plan.member_id: plan
        for plan in PaymentPlan.objects.filter(
            member_id__in=people,
            agreement_date__lt=end,
        ).prefetch_related("amounts__payment_type")
    }
    summaries = {}
    for person in people.values():
        accounts = (
            [
                dict(name=item.payment_type.name, amount=item.amount)
                for item in plans[person.pk].amounts.all()
            ]
            if person.pk in plans
            else []
        )
        summaries[person.pk] = dict(
            member_id=person.pk,
            member_no=person.member_no,
            member_name=person.full_name,
            computer_no=person.computer_no or "",
            zonal_office=str(person.office_location),
            account_template_total=sum((item["amount"] for item in accounts), ZERO),
            monthly_loan_principal=ZERO,
            monthly_loan_interest=ZERO,
            monthly_loan_repayments=ZERO,
            other_deductions=ZERO,
            accounts=accounts,
            loans=[],
            other=[],
            has_account_template=person.pk in plans,
        )
    loans = list(
        visible_loans(actor)
        .filter(
            member_id__in=people,
            status__in=["active", "overdue", "suspended", "settled"],
        )
        .select_related("product", "member")
        .prefetch_related("instalments")
        .order_by("member_id", "pk")
    )
    loan_rows = []
    for loan in loans:
        current = [row for row in loan.instalments.all() if row.is_current]
        due = (
            [row for row in current if month <= row.due_date < end]
            if loan.is_active and loan.status in ("active", "overdue")
            else []
        )
        principal = sum((row.principal - row.principal_received for row in due), ZERO)
        interest = sum(
            (row.interest - row.interest_received - row.interest_waived for row in due),
            ZERO,
        )
        charges = sum((row.charges - row.charges_received for row in due), ZERO)
        person = people[loan.member_id]
        data = dict(
            id=loan.pk,
            member_id=person.pk,
            member_no=person.member_no,
            member_name=person.full_name,
            computer_no=person.computer_no or "",
            zonal_office=str(person.office_location),
            loan_name=loan.loan_name,
            loan_account_number=loan.account_number
            or loan.existing_reference
            or loan.reference,
            reference=loan.reference,
            status=loan.status,
            is_active=loan.is_active,
            approved_amount=loan.amount,
            period_months=loan.period_months,
            interest_rate=loan.interest_rate,
            rate_frequency=loan.rate_frequency,
            monthly_principal=loan.monthly_principal,
            monthly_interest=loan.monthly_interest,
            first_installment=loan.first_installment,
            first_interest=loan.first_interest,
            total_monthly_repayment=loan.monthly_principal + loan.monthly_interest,
            repayment_commencement_date=loan.first_repayment_date,
            outstanding_balance=loan.outstanding_total,
            outstanding_principal=loan.outstanding_principal,
            outstanding_interest=loan.outstanding_interest,
            remaining_months=sum(
                1 for row in current if row.number > 0 and row.outstanding > 0
            ),
            applicable_principal=principal,
            applicable_interest=interest,
            applicable_monthly_repayment=principal + interest,
        )
        loan_rows.append(data)
        summary = summaries[person.pk]
        summary["loans"].append(data)
        summary["monthly_loan_principal"] += principal
        summary["monthly_loan_interest"] += interest
        summary["monthly_loan_repayments"] += principal + interest
        if charges:
            summary["other_deductions"] += charges
            summary["other"].append(
                dict(
                    name=f"Loan charges · {data['loan_account_number']}", amount=charges
                )
            )
    extras = (
        MemberSalaryDeduction.objects.filter(
            member_id__in=people,
            is_active=True,
            deduction_type__is_active=True,
            effective_from__lt=end,
        )
        .filter(Q(effective_to__isnull=True) | Q(effective_to__gte=month))
        .select_related("deduction_type")
        .order_by("pk")
    )
    for extra in extras:
        if extra.frequency == "one_time" and extra.effective_from < month:
            continue
        summary = summaries[extra.member_id]
        summary["other_deductions"] += extra.amount
        summary["other"].append(
            dict(name=extra.deduction_type.name, amount=extra.amount)
        )
    totals = dict(
        account_template_total=ZERO,
        monthly_loan_repayments=ZERO,
        other_deductions=ZERO,
        total_salary_deduction=ZERO,
    )
    for summary in summaries.values():
        summary["total_salary_deduction"] = (
            summary["account_template_total"]
            + summary["monthly_loan_repayments"]
            + summary["other_deductions"]
        )
        for key in totals:
            totals[key] += summary[key]
    return dict(
        month=month,
        preparation_date=month.replace(day=8),
        loans=loan_rows,
        members=list(summaries.values()),
        totals=totals,
    )
