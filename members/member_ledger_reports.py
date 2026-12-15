"""Read-only member account sheets using the existing posted balance sources."""

from decimal import Decimal
from urllib.parse import urlencode

from django.core.exceptions import PermissionDenied
from django.db.models import Prefetch
from django.urls import reverse

from . import models as m
from .child_services import deposits_with_balances
from .fix_deposit_services import loan_balances
from .loan_services import visible_loans
from .permissions import district_records
from .transaction_balances import balance_report

ZERO = Decimal("0.00")
FINANCIAL_PERMISSIONS = {
    "can_view_accounts": "view_paymenttransaction",
    "can_view_children": "view_childdeposit",
    "can_view_loans": "view_loanaccount",
    "can_view_fix_loans": "view_fixdepositaccount",
    "can_view_repayments": "view_loanrepayment",
}


def report_permissions(actor):
    flags = {
        key: actor.is_active and actor.has_perm("members." + code)
        for key, code in FINANCIAL_PERMISSIONS.items()
    }
    if not any(
        flags[key] for key in FINANCIAL_PERMISSIONS if key != "can_view_repayments"
    ):
        raise PermissionDenied
    return flags


def loan_progress(loan, today):
    """Count actual unpaid scheduled months, including partial and overdue months."""
    schedule = list(loan.report_instalments)
    unpaid = [row for row in schedule if row.outstanding > ZERO]
    return {
        "loan": loan,
        "remaining_months": sum(row.number > 0 for row in unpaid),
        "overdue": sum(
            (row.outstanding for row in unpaid if row.due_date < today), ZERO
        ),
        "next_due": min((row.due_date for row in unpaid), default=None),
        "last_due": max((row.due_date for row in unpaid), default=None),
        "schedule": schedule,
    }


def report_loans(actor):
    return (
        visible_loans(actor)
        .exclude(status__in=("draft", "pending", "approved", "cancelled", "rejected"))
        .select_related("member", "product", "ledger")
        .prefetch_related(
            Prefetch(
                "instalments",
                queryset=m.LoanInstalment.objects.filter(is_current=True),
                to_attr="report_instalments",
            )
        )
        .order_by("member_id", "pk")
    )


def member_sheets(actor, members, today):
    """Build a bounded batch of already-scoped members without per-account queries."""
    flags = report_permissions(actor)
    members = list(members)
    rows = {
        member.pk: {
            "member": member,
            "accounts": [],
            "children": [],
            "loans": [],
            "fix_loans": [],
            "account_total": ZERO,
            "child_total": ZERO,
            "loan_total": ZERO,
            "fix_loan_total": ZERO,
        }
        for member in members
    }
    if not rows:
        return []
    if flags["can_view_accounts"]:
        account_rows = balance_report(m.Member.objects.filter(pk__in=rows), None, today)
        accounts = {
            (row["member_id"], row["payment_type_id"]): row for row in account_rows
        }
        # Registered accounts remain visible even before their first posting.
        registrations = list(
            m.PaymentPlanAmount.objects.filter(plan__member_id__in=rows).values_list(
                "plan__member_id", "payment_type_id"
            )
        )
        registrations += list(
            m.FixDepositAccount.objects.filter(member_id__in=rows).values_list(
                "member_id", "policy__payment_type_id"
            )
        )
        types = m.PaymentType.objects.in_bulk(type_id for _, type_id in registrations)
        for member_id, type_id in registrations:
            account = types[type_id]
            accounts.setdefault(
                (member_id, type_id),
                {
                    "member_id": member_id,
                    "payment_type_id": type_id,
                    "payment_type_name": account.name,
                    "is_active": account.is_active,
                    "brought_forward": ZERO,
                    "total_credit": ZERO,
                    "total_debit": ZERO,
                    "final_balance": ZERO,
                },
            )
        for (member_id, type_id), account in sorted(
            accounts.items(),
            key=lambda item: (item[0][0], item[1]["payment_type_name"]),
        ):
            account["statement_url"] = (
                reverse("payment_transaction_list")
                + "?"
                + urlencode(
                    {
                        "member": member_id,
                        "payment_type": type_id,
                        "date_to": today.isoformat(),
                    }
                )
            )
            rows[member_id]["accounts"].append(account)
            rows[member_id]["account_total"] += account["final_balance"]
    if flags["can_view_children"]:
        for deposit in deposits_with_balances(actor, today).filter(
            child__member_id__in=rows, opened_on__lte=today
        ):
            rows[deposit.child.member_id]["children"].append(deposit)
            rows[deposit.child.member_id]["child_total"] += deposit.as_of_balance
    if flags["can_view_loans"]:
        for loan in report_loans(actor).filter(member_id__in=rows):
            rows[loan.member_id]["loans"].append(loan_progress(loan, today))
            rows[loan.member_id]["loan_total"] += loan.outstanding_total
    if flags["can_view_fix_loans"]:
        for loan in (
            district_records(actor, m.FixDepositLoan)
            .filter(account__member_id__in=rows, issued_on__lte=today)
            .select_related("account__policy__payment_type")
            .prefetch_related("entries")
        ):
            balances = loan_balances(loan, today)
            total = balances["principal_due"] + balances["interest_due"]
            rows[loan.account.member_id]["fix_loans"].append(
                {"loan": loan, "total": total, **balances}
            )
            rows[loan.account.member_id]["fix_loan_total"] += total
    return list(rows.values())


def repayment_totals(postings):
    """Actual money received, net of approved reversals; waivers are separate."""
    totals = {key: ZERO for key in ("principal", "interest", "charges", "waived")}
    for posting in postings:
        if posting.kind in ("repayment", "reversal"):
            sign = -1 if posting.kind == "reversal" else 1
            for key in ("principal", "interest", "charges"):
                totals[key] += sign * getattr(posting, key)
        elif posting.kind == "waiver":
            totals["waived"] += posting.interest
    totals["total"] = totals["principal"] + totals["interest"] + totals["charges"]
    return totals
