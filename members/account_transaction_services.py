"""Loan credits from the existing Debit/Credit entry form.

Allocation and ledger posting are always delegated to loan_services; a loan credit
never creates a deposit PaymentTransaction or uses a parallel balance calculation.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction

from . import loan_services
from .models import LoanRepayment, PaymentTransaction
from .permissions import require_permission


def existing_loan_credit(actor, values):
    posting = LoanRepayment.objects.filter(
        operation_key=values["operation_key"]
    ).first()
    if posting is None:
        return None
    if (
        posting.kind != "repayment"
        or posting.source_module != "debit_credit"
        or posting.posted_by_id != actor.pk
        or posting.loan_id != values["loan_account"].pk
        or posting.posted_on != values["transaction_date"]
        or posting.principal + posting.interest + posting.charges != values["credit"]
        or posting.reference != values["reference"]
        or posting.remarks != values["description"]
        or values["debit"] != Decimal("0.00")
    ):
        raise ValidationError(
            "This operation key was already used for a different financial posting."
        )
    return posting


@transaction.atomic
def post_loan_credit(actor, values):
    require_permission(actor, PaymentTransaction, "add")
    loan_services.permission(actor, "add_loanrepayment")
    loan = loan_services._loan(actor, values["loan_account"].pk)
    if loan.member_id != values["member"].pk:
        raise ValidationError("Choose a loan belonging to the selected member.")
    if values["debit"] != Decimal("0.00") or values["credit"] <= Decimal("0.00"):
        raise ValidationError(
            "Loan accounts accept positive credits only. Use the approved loan adjustment process for debits."
        )
    previous = existing_loan_credit(actor, values)
    if previous:
        return previous
    preview = loan_services.preview_repayment(
        actor, loan.pk, amount=values["credit"], received_on=values["transaction_date"]
    )
    if (
        not values.get("loan_confirmed")
        or values.get("loan_review_hash") != preview["fingerprint"]
    ):
        raise ValidationError(
            "Review the current loan repayment allocation and confirm before saving."
        )
    return loan_services.post_repayment(
        actor,
        loan.pk,
        amount=values["credit"],
        received_on=values["transaction_date"],
        operation_key=values["operation_key"],
        confirmed=True,
        reference=values["reference"],
        remarks=values["description"],
        source_module="debit_credit",
    )
