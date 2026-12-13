"""Decimal repayment simulation shared by the receipt preview and financial posting.

Contractual amounts and interest calculations are never changed by this module.
Receipts use (received date, posting ID) order; a new same-day receipt comes last.
"""

from copy import copy

from django.core.exceptions import ValidationError

from .loan_calculations import ZERO

COMPONENTS = ("interest", "charges", "principal")


def simulate_repayments(
    loan, rows, postings, candidate, recovery_dates, *, reset_received=True
):
    rows = [copy(row) for row in rows]
    for row in rows:
        if reset_received:
            for component in COMPONENTS:
                setattr(row, component + "_received", ZERO)
            row.received_on = None
    principal_balance = sum(
        (row.principal - row.principal_received for row in rows), ZERO
    )
    results = []
    entries = sorted(
        [*postings, candidate],
        key=lambda entry: (entry.posted_on, entry.pk is None, entry.pk or 0),
    )

    def future_charges(row, day):
        return sum(
            (
                value
                for approved_on, value in recovery_dates.get(row.pk, [])
                if approved_on > day
            ),
            ZERO,
        )

    for entry in entries:
        amount = entry.principal + entry.interest + entry.charges
        remaining = amount
        opening = principal_balance
        totals = dict.fromkeys(COMPONENTS, ZERO)
        allocations = []
        first_unpaid = next(
            (
                row
                for row in rows
                if row.outstanding - future_charges(row, entry.posted_on) > ZERO
            ),
            None,
        )
        principal_due = (
            first_unpaid.principal - first_unpaid.principal_received
            if first_unpaid
            else ZERO
        )
        interest_due = (
            first_unpaid.interest
            - first_unpaid.interest_received
            - first_unpaid.interest_waived
            if first_unpaid
            else ZERO
        )
        charges_due = (
            first_unpaid.charges
            - first_unpaid.charges_received
            - future_charges(first_unpaid, entry.posted_on)
            if first_unpaid
            else ZERO
        )
        due = sum(
            (
                row.outstanding - future_charges(row, entry.posted_on)
                for row in rows
                if row.due_date <= entry.posted_on
            ),
            ZERO,
        )
        if (
            not entry.details.get("early_settlement", False)
            and not loan.product_snapshot.get("allow_additional_payments", True)
            and amount > due
        ):
            raise ValidationError(
                "Additional or advance repayments are disabled for this product."
                if entry is candidate
                else "This backdated receipt would turn a later repayment into an unapproved advance payment."
            )
        for row in rows:
            if remaining <= ZERO:
                break
            parts = {}
            for component in COMPONENTS:
                outstanding = getattr(row, component) - getattr(
                    row, component + "_received"
                )
                if component == "interest":
                    outstanding -= row.interest_waived
                elif component == "charges":
                    # An approved recovery cannot be paid before it was posted.
                    outstanding -= future_charges(row, entry.posted_on)
                received = min(remaining, max(outstanding, ZERO))
                parts[component] = received
                totals[component] += received
                remaining -= received
                setattr(
                    row,
                    component + "_received",
                    getattr(row, component + "_received") + received,
                )
            if sum(parts.values(), ZERO):
                row.received_on = entry.posted_on
                allocations.append((row.pk, parts))
        if remaining:
            raise ValidationError(
                "The payment exceeds the balance available on its received date."
            )
        principal_balance -= totals["principal"]
        results.append(
            dict(
                posting=entry,
                totals=totals,
                allocations=allocations,
                breakdown=dict(
                    received_amount=amount,
                    opening_principal=opening,
                    principal_due=principal_due,
                    interest_due=interest_due,
                    expected_repayment=principal_due + interest_due + charges_due,
                    instalment_number=first_unpaid.number if first_unpaid else "",
                    instalment_due_date=(
                        first_unpaid.due_date.isoformat() if first_unpaid else ""
                    ),
                    interest_paid=totals["interest"],
                    principal_paid=totals["principal"],
                    charges_paid=totals["charges"],
                    outstanding_principal_instalment=(
                        max(
                            first_unpaid.principal - first_unpaid.principal_received,
                            ZERO,
                        )
                        if first_unpaid
                        else ZERO
                    ),
                    outstanding_interest=(
                        first_unpaid.interest
                        - first_unpaid.interest_received
                        - first_unpaid.interest_waived
                        if first_unpaid
                        else ZERO
                    ),
                    closing_principal=principal_balance,
                ),
            )
        )
    return rows, results
