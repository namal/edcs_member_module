"""Shared deposit totals for the report dashboard and a single member."""

from decimal import Decimal
from urllib.parse import urlencode

from django.urls import reverse
from django.utils import timezone

from .models import Member
from .permissions import district_records
from .transaction_balances import balance_report
from .transaction_forms import TransactionFilterForm


def deposit_report(user, params, *, member=None):
    params = params.copy()
    if member is not None:
        params["member"] = str(member.pk)
    form = TransactionFilterForm(params, user=user, require_selection=False)
    result = {"form": form, "rows": []}
    if not form.is_valid():
        return result
    data = form.cleaned_data
    members = district_records(user, Member)
    if data["member"]:
        members = members.filter(pk=data["member"].pk)
    start = data["date"] or data["date_from"]
    end = data["date"] or data["date_to"] or timezone.localdate()
    rows = balance_report(members, start, end, payment_type=data["payment_type"])
    date_query = {
        key: data[key].isoformat()
        for key in ("date", "date_from", "date_to")
        if data[key]
    }
    for row in rows:
        row["statement_url"] = (
            reverse("payment_transaction_list")
            + "?"
            + urlencode(
                {
                    "member": row["member_id"],
                    "payment_type": row["payment_type_id"],
                    **date_query,
                }
            )
        )
    result.update(
        report_ready=True,
        selected_member=data["member"],
        rows=rows,
        balance_date=end,
        date_from=start,
        member_count=len({row["member_id"] for row in rows}),
        **{
            total: sum((row[field] for row in rows), Decimal("0.00"))
            for total, field in (
                ("total_brought_forward", "brought_forward"),
                ("total_debit", "total_debit"),
                ("total_credit", "total_credit"),
                ("final_balance", "final_balance"),
            )
        },
    )
    return result
