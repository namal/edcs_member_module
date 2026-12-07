"""Decimal-only contractual loan schedules, with final-instalment reconciliation."""

from calendar import monthrange
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from django.core.exceptions import ValidationError

CENT = Decimal("0.01")
ZERO = Decimal("0.00")


def money(value):
    try:
        value = Decimal(str(value))
        if not value.is_finite():
            raise InvalidOperation
        return value.quantize(CENT, rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError, TypeError):
        raise ValidationError("Enter a valid monetary amount.")


def month_date(day, offset):
    index = day.year * 12 + day.month - 1 + offset
    year, month = index // 12, index % 12 + 1
    try:
        return date(year, month, min(day.day, monthrange(year, month)[1]))
    except (ValueError, OverflowError):
        raise ValidationError(
            "The repayment period exceeds the supported calendar range."
        )


def calculate_schedule(
    principal,
    months,
    rate,
    frequency="annual",
    method="flat",
    structure="equal_principal",
    first_due=None,
):
    principal = money(principal)
    try:
        if Decimal(str(months)) != Decimal(str(months)).to_integral_value():
            raise ValueError
        months = int(months)
        rate = Decimal(str(rate))
    except (ValueError, TypeError, InvalidOperation):
        raise ValidationError("Enter valid loan terms.")
    if (
        principal <= 0
        or principal > Decimal("999999999999.99")
        or not 1 <= months <= 1200
    ):
        raise ValidationError(
            "Loan principal must be positive and the period must be 1–1200 months."
        )
    if not rate.is_finite() or not ZERO <= rate <= 100:
        raise ValidationError("Interest rate must be between 0 and 100 percent.")
    if (
        frequency not in ("monthly", "annual")
        or method not in ("flat", "reducing")
        or structure != "equal_principal"
    ):
        raise ValidationError(
            "Choose a valid interest frequency and calculation method."
        )
    monthly_rate = rate / 100 / (12 if frequency == "annual" else 1)
    base = money(principal / months)
    flat_total = money(principal * monthly_rate * months)
    monthly_interest = money(principal * monthly_rate)
    rows = []
    remaining = principal
    interest_sum = ZERO
    for i in range(months):
        opening = remaining
        interest = (
            monthly_interest if method == "flat" else money(opening * monthly_rate)
        )
        if method == "flat" and i == months - 1:
            interest = flat_total - interest_sum
        amount = base
        if interest < 0:
            raise ValidationError(
                "Rounding would create negative final interest. Review the amount, rate or period."
            )
        amount = min(amount, remaining) if i < months - 1 else remaining
        if amount < 0:
            raise ValidationError("These terms produce negative amortisation.")
        remaining = money(remaining - amount)
        interest_sum += interest
        rows.append(
            dict(
                number=i + 1,
                due_date=month_date(first_due, i) if first_due else None,
                opening_principal=opening,
                principal=amount,
                interest=interest,
                charges=ZERO,
                total=amount + interest,
                closing_principal=remaining,
            )
        )
    if interest_sum > Decimal("999999999999.99") or max(
        row["total"] for row in rows
    ) > Decimal("999999999999.99"):
        raise ValidationError(
            "The configured repayment amounts exceed the supported financial limit."
        )
    return dict(
        rows=rows,
        monthly_principal=rows[0]["principal"],
        monthly_interest=rows[0]["interest"],
        monthly_payment=rows[0]["total"],
        total_interest=interest_sum,
        total_repayment=principal + interest_sum,
    )


def department_schedule(
    principal,
    months,
    rate,
    monthly_principal,
    monthly_interest,
    first_due,
    frequency="annual",
):
    """Retain department-supplied amounts; only the last principal reconciles cents."""
    # Validate the amount, period, rate and calendar without deriving interest.
    try:
        rate = Decimal(str(rate))
    except (InvalidOperation, ValueError, TypeError):
        raise ValidationError("Enter a valid loan interest rate.")
    if not rate.is_finite() or not ZERO <= rate <= 100:
        raise ValidationError("Interest rate must be between 0 and 100 percent.")
    terms = calculate_schedule(
        principal, months, 0, frequency=frequency, first_due=first_due
    )
    principal = money(principal)
    months = int(months)
    monthly_principal, monthly_interest = money(monthly_principal), money(
        monthly_interest
    )
    final_principal = principal - monthly_principal * (months - 1)
    if (
        monthly_principal <= 0
        or monthly_interest < 0
        or final_principal <= 0
        or abs(final_principal - monthly_principal) > CENT * months
        or monthly_principal + monthly_interest > Decimal("999999999999.99")
        or monthly_interest * months > Decimal("999999999999.99")
    ):
        raise ValidationError(
            "Monthly principal must repay the approved amount over the repayment period "
            "(allowing a final rounding adjustment). Enter a nonnegative monthly interest amount."
        )
    remaining = principal
    for index, row in enumerate(terms["rows"]):
        part = monthly_principal if index < months - 1 else final_principal
        row.update(
            opening_principal=remaining,
            principal=part,
            interest=monthly_interest,
            total=part + monthly_interest,
            closing_principal=remaining - part,
        )
        remaining -= part
    return dict(
        rows=terms["rows"],
        monthly_principal=monthly_principal,
        monthly_interest=monthly_interest,
        monthly_payment=monthly_principal + monthly_interest,
        total_interest=monthly_interest * months,
        total_repayment=principal + monthly_interest * months,
    )


def migrated_schedule(
    principal,
    interest,
    months,
    monthly_principal,
    monthly_interest,
    first_due,
    *,
    overdue=ZERO,
    effective_date=None,
    start_number=1,
    method="flat",
    rate=None,
    frequency="annual",
):
    principal, interest = money(principal), money(interest)
    monthly_principal, monthly_interest = money(monthly_principal), money(
        monthly_interest
    )
    overdue = money(overdue)
    months = int(months)
    if (
        not 1 <= months <= 1200
        or min(principal, interest, monthly_principal, monthly_interest, overdue) < 0
        or principal + interest <= 0
    ):
        raise ValidationError(
            "Enter nonnegative verified balances and a positive remaining period."
        )
    if overdue > principal + interest:
        raise ValidationError("Overdue amount cannot exceed the outstanding balance.")
    if monthly_principal * (months - 1) > principal or (
        method == "flat" and monthly_interest * (months - 1) > interest
    ):
        raise ValidationError(
            "Monthly terms exceed the verified balances before the final instalment. Review the migration."
        )
    monthly_rate = ZERO
    if method == "reducing":
        try:
            monthly_rate = (
                Decimal(str(rate)) / 100 / (12 if frequency == "annual" else 1)
            )
        except (InvalidOperation, ValueError, TypeError):
            raise ValidationError("Enter the verified reducing-balance interest rate.")
        if money(principal * monthly_rate) != monthly_interest:
            raise ValidationError(
                "The next monthly interest must match the verified remaining principal and reducing-balance rate."
            )
    elif method != "flat":
        raise ValidationError("Choose a supported interest calculation method.")
    rows = []
    remaining_p = principal
    remaining_i = interest
    for i in range(months):
        p = monthly_principal if i < months - 1 else remaining_p
        intr = (
            (
                money(remaining_p * monthly_rate)
                if method == "reducing"
                else monthly_interest
            )
            if i < months - 1
            else remaining_i
        )
        if intr < 0 or intr > remaining_i:
            raise ValidationError(
                "Scheduled interest exceeds the verified opening interest. Review the original contract and opening balances."
            )
        rows.append(
            dict(
                number=start_number + i,
                due_date=month_date(first_due, i),
                opening_principal=remaining_p,
                principal=p,
                interest=intr,
                charges=ZERO,
                total=p + intr,
                closing_principal=remaining_p - p,
            )
        )
        remaining_p -= p
        remaining_i -= intr
    if overdue:
        # Carve verified arrears out of the earliest contractual instalments.
        # They are already part of the opening debt, never an additional charge.
        arrears_p = ZERO
        arrears_i = ZERO
        left = overdue
        for row in rows:
            i = min(left, row["interest"])
            row["interest"] -= i
            arrears_i += i
            left -= i
            p = min(left, row["principal"])
            row["principal"] -= p
            arrears_p += p
            left -= p
            if not left:
                break
        future = [row for row in rows if row["principal"] + row["interest"]]
        arrears = dict(
            number=0,
            due_date=effective_date,
            principal=arrears_p,
            interest=arrears_i,
            charges=ZERO,
        )
        rows = [arrears] + future
        balance = principal
        for index, row in enumerate(rows):
            if index:
                row["due_date"] = month_date(first_due, index - 1)
            row["opening_principal"] = balance
            balance -= row["principal"]
            row["closing_principal"] = balance
            row["total"] = row["principal"] + row["interest"]
    return dict(
        rows=rows,
        monthly_principal=monthly_principal,
        monthly_interest=monthly_interest,
        monthly_payment=monthly_principal + monthly_interest,
        total_interest=interest,
        total_repayment=principal + interest,
    )
