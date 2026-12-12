"""Presentation helpers; stored values and calculation payloads remain numeric."""

import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext


def is_currency_field(name):
    words = set(re.findall(r"[a-z]+", str(name).lower()))
    if words & {
        "rate",
        "percent",
        "percentage",
        "id",
        "no",
        "number",
        "count",
        "months",
        "date",
        "name",
        "type",
        "members",
        "accounts",
        "frequency",
    }:
        return False
    return bool(
        words
        & {
            "amount",
            "salary",
            "principal",
            "interest",
            "debit",
            "credit",
            "balance",
            "repayment",
            "repayments",
            "installment",
            "instalment",
            "contribution",
            "contributions",
            "charges",
            "payment",
            "paid",
            "received",
            "waived",
            "opening",
            "closing",
            "total",
            "minimum",
            "deduction",
            "deductions",
            "configured",
            "overdue",
        }
    )


def format_currency(value):
    """Format exact decimal amounts with comma groups and two decimal places."""
    if value is None or value == "":
        return ""
    try:
        text = str(value).strip()
        if "," in text:
            if not re.fullmatch(r"[+-]?\d{1,3}(?:,\d{3})+(?:\.\d+)?", text):
                return ""
            text = text.replace(",", "")
        amount = Decimal(text)
        if not amount.is_finite() or abs(amount.adjusted()) > 100:
            return ""
        with localcontext() as context:
            context.prec = max(
                28, len(amount.as_tuple().digits) + max(amount.adjusted(), 0) + 3
            )
            return format(
                amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), ",.2f"
            )
    except (InvalidOperation, ValueError, TypeError):
        return ""
