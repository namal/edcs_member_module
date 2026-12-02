"""Decimal-only month eligibility shared by member and child deposit calculators."""

from decimal import Decimal, ROUND_HALF_UP

ZERO = Decimal("0.00")
PENNY = Decimal("0.01")


def eligible_month_interest(balances, annual_rate):
    """Ignore opening zero months; subsequent zero/negative balances earn zero.

    A quarter is supplied only after all three month-end balances are available.
    Negative balances are retained and never produce a negative interest charge.
    """
    values = [Decimal(value) for value in balances]
    first = next(
        (index for index, value in enumerate(values) if value != ZERO), len(values)
    )
    eligible = values[first:]
    minimum = min(eligible, default=ZERO)
    amount = (
        max(minimum, ZERO)
        * Decimal(annual_rate)
        * Decimal(len(eligible))
        / Decimal("1200")
    ).quantize(PENNY, rounding=ROUND_HALF_UP)
    return minimum, len(eligible), amount
