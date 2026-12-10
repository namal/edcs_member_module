"""Member-wise activity using permanent ledger ownership across transfers."""

from decimal import Decimal

from django.db.models import Count, OuterRef, Subquery, Sum
from django.utils import timezone

from . import models as m
from .transfer_services import capture_balances, visible_balances

ZERO = Decimal("0.00")


def member_activity_rows(user, ledgers):
    ledgers = list(ledgers)
    as_of = timezone.localdate()
    totals = {}
    # Count saved postings once, rather than counting their audit revisions.
    for model, permission, key in (
        (m.PaymentTransaction, "paymenttransaction", "member_transactions"),
        (m.ChildDepositTransaction, "childdeposit", "child_transactions"),
    ):
        if not user.has_perm(f"members.view_{permission}"):
            continue
        records = m.LedgerRecord.objects.filter(
            source_model=model._meta.label_lower,
            original_ledger_id__in=[ledger.pk for ledger in ledgers],
        )
        rows = (
            model.objects.filter(
                pk__in=records.values("source_id"),
                transaction_date__lte=as_of,
            )
            .annotate(
                report_ledger=Subquery(
                    records.filter(source_id=OuterRef("pk")).values(
                        "original_ledger_id"
                    )[:1]
                )
            )
            .order_by()
            .values("report_ledger")
            .annotate(count=Count("pk"), debit=Sum("debit"), credit=Sum("credit"))
        )
        totals[key] = {row["report_ledger"]: row for row in rows}

    def amount(rows, field):
        return sum((Decimal(str(row[field])) for row in rows), ZERO)

    for ledger in ledgers:
        historical = ledger.status == m.MemberLedger.Status.TRANSFERRED
        snapshot = (
            ledger.closing_balances
            if historical
            else capture_balances(ledger.member, as_of)
        )
        profile = (
            snapshot.get("member_profile", ledger.registration_snapshot)
            if historical
            else {
                "member_no": ledger.member.member_no,
                "full_name": ledger.member.full_name,
            }
        )
        balances = visible_balances(user, snapshot)
        opening = visible_balances(user, ledger.opening_balances)
        row = {
            "ledger": ledger,
            "member_no": profile.get("member_no", ""),
            "member_name": profile.get("full_name", ""),
            "balance_date": ledger.closed_on if historical else as_of,
        }
        for key, field in (
            ("member_deposits", "final_balance"),
            ("child_deposits", "balance"),
        ):
            if key in balances:
                row[key] = amount(balances[key], field)
                row[f"opening_{key}"] = amount(opening.get(key, []), field)
        if "loans" in balances:
            row["deposit_loan_due"] = amount(
                balances["loans"], "principal_due"
            ) + amount(balances["loans"], "interest_due")
        if "member_loans" in balances:
            row["member_loan_due"] = amount(balances["member_loans"], "total")
        for key, values in totals.items():
            row[key] = values.get(
                ledger.pk, {"count": 0, "debit": ZERO, "credit": ZERO}
            )
        yield row
