"""One entry screen, validated by the existing member or child posting form."""

from django import forms
from decimal import Decimal
from uuid import uuid4

from .child_forms import ChildEntryForm
from .contribution_forms import ChildDepositSelect, RemainingAllocationForm
from .models import (
    ChildDeposit,
    ChildDepositTransaction,
    ChildDepositType,
    PaymentTransaction,
    PaymentType,
    LoanRepayment,
)
from .permissions import district_records, has_module_permission
from .transaction_forms import PaymentTransactionForm, TransactionFilterForm


class AccountTransactionForm(RemainingAllocationForm):
    operation_key = forms.UUIDField(
        required=False, initial=uuid4, widget=forms.HiddenInput()
    )
    loan_review_hash = forms.CharField(required=False, widget=forms.HiddenInput())
    loan_confirmed = forms.BooleanField(
        required=False, label="Confirm this loan repayment allocation"
    )

    def __init__(self, *args, user, **kwargs):
        source = (
            args[0]
            if args and args[0] is not None
            else kwargs.get("data") or kwargs.get("initial", {})
        )
        member_form = PaymentTransactionForm(user=user, initial=kwargs.get("initial"))
        member_id = source.get("member", "")
        member = (
            member_form.fields["member"].queryset.filter(pk=member_id).first()
            if str(member_id).isdigit()
            else None
        )
        self.previous_loan_credit = None
        try:
            key = forms.UUIDField(required=False).clean(source.get("operation_key"))
        except forms.ValidationError:
            key = None
        if key and member:
            from .loan_services import visible_loans

            self.previous_loan_credit = LoanRepayment.objects.filter(
                operation_key=key,
                posted_by=user,
                details__source_module="debit_credit",
                loan__member=member,
                loan__in=visible_loans(user),
            ).first()
        super().__init__(
            *args,
            member=member,
            user=user,
            extra_loan_ids=(
                [self.previous_loan_credit.loan_id] if self.previous_loan_credit else ()
            ),
            **kwargs,
        )
        selector_fields = self.fields
        self.fields = member_form.fields
        self.fields["payment_type"] = selector_fields["payment_type"]
        self.fields["child_deposit"] = selector_fields["child_deposit"]
        for name in ("operation_key", "loan_review_hash", "loan_confirmed"):
            self.fields[name] = selector_fields[name]
        self.fields["transaction_date"].initial = member_form.instance.transaction_date
        self.user = user
        self.instance = PaymentTransaction()
        self.delegate = None
        self.loan_account = None
        self.loan_preview = None

    def clean(self):
        values = super().clean()
        if self.errors:
            return values
        account = values.get("payment_type", "")
        if account.startswith("loan:"):
            from .contribution_services import member_loan_accounts
            from . import loan_services
            from .account_transaction_services import existing_loan_credit

            loan_services.permission(self.user, "add_loanrepayment")
            loan_id = int(account.split(":", 1)[1])
            self.loan_account = (
                member_loan_accounts(self.user, values["member"])
                .filter(pk=loan_id)
                .first()
            )
            if (
                self.loan_account is None
                and self.previous_loan_credit
                and self.previous_loan_credit.loan_id == loan_id
            ):
                self.loan_account = self.previous_loan_credit.loan
            if self.loan_account is None:
                self.add_error(
                    "payment_type", "Choose an eligible loan belonging to this member."
                )
                return values
            values["loan_account"] = self.loan_account
            values["debit"] = values.get("debit") or Decimal("0.00")
            values["credit"] = values.get("credit") or Decimal("0.00")
            if values["debit"] != Decimal("0.00"):
                self.add_error(
                    "debit",
                    "Loan accounts accept credits only. Use the approved loan adjustment process for debits.",
                )
            if values["credit"] <= Decimal("0.00"):
                self.add_error("credit", "Enter a positive loan repayment credit.")
            if not values.get("operation_key"):
                self.add_error(
                    "operation_key",
                    "Refresh the entry form before posting a loan credit.",
                )
            if values.get("reverses"):
                self.add_error(
                    "reverses",
                    "Loan adjustments require the authorised loan correction process.",
                )
            if self.errors:
                return values
            if existing_loan_credit(self.user, values):
                return values
            self.loan_preview = loan_services.preview_repayment(
                self.user,
                loan_id,
                amount=values["credit"],
                received_on=values["transaction_date"],
            )
            if values.get("loan_review_hash") != self.loan_preview["fingerprint"]:
                self.add_error(
                    None,
                    "Review the current loan repayment allocation and confirm before saving.",
                )
            if not values.get("loan_confirmed"):
                self.add_error(
                    "loan_confirmed",
                    "Confirm the displayed loan repayment allocation before saving.",
                )
            self.data = self.data.copy()
            self.data[self.add_prefix("loan_review_hash")] = self.loan_preview[
                "fingerprint"
            ]
            if values.get("loan_review_hash") != self.loan_preview["fingerprint"]:
                self.data[self.add_prefix("loan_confirmed")] = ""
            return values
        if values.get("child_deposit"):
            if values.get("reverses"):
                self.add_error(
                    "reverses",
                    "Use the child account statement to correct a child entry.",
                )
                return values
            self.delegate = ChildEntryForm(
                self.data, user=self.user, deposit=values["child_deposit"]
            )
        else:
            self.delegate = PaymentTransactionForm(self.data, user=self.user)
        if not self.delegate.is_valid():
            for name, errors in self.delegate.errors.as_data().items():
                self.add_error(name if name in self.fields else None, errors)
        else:
            self.instance = self.delegate.instance
            if not isinstance(self.instance, ChildDepositTransaction):
                values["payment_type"] = self.delegate.cleaned_data["payment_type"]
        return values

    def save(self, commit=True):
        if self.loan_account is not None:
            raise forms.ValidationError(
                "Use the shared loan credit posting service for this account."
            )
        return self.delegate.save(commit=commit)


class AccountStatementFilterForm(TransactionFilterForm):
    child_deposit = forms.ModelChoiceField(
        queryset=ChildDeposit.objects.none(),
        required=False,
        label="Child deposit account",
        empty_label="Select the child's deposit account",
        widget=ChildDepositSelect(
            attrs={"class": "field-input", "data-child-deposit": ""}
        ),
    )

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, user=user, **kwargs)
        self.member_type_field = self.fields["payment_type"]
        child_choices = []
        if has_module_permission(user, ChildDeposit, "view"):
            child_choices = [
                (
                    f"child-type:{item.pk}",
                    item.name + (" (inactive)" if not item.is_active else ""),
                )
                for item in ChildDepositType.objects.all()
            ]
            member_id = self.data.get("member", "")
            if str(member_id).isdigit():
                self.fields["child_deposit"].queryset = (
                    district_records(user, ChildDeposit)
                    .filter(child__member_id=member_id)
                    .select_related("child", "deposit_type")
                )
        self.fields["payment_type"] = forms.ChoiceField(
            label="Account",
            widget=forms.Select(attrs={"class": "field-input"}),
            choices=[
                ("", "Select an account"),
                (
                    "Member accounts",
                    [
                        (str(item.pk), self.member_type_field.label_from_instance(item))
                        for item in PaymentType.objects.all()
                    ],
                ),
                ("Child deposit types", child_choices),
            ],
        )

    def clean(self):
        data = super().clean()
        account = data.get("payment_type", "")
        deposit = data.get("child_deposit")
        if account.startswith("child-type:"):
            if deposit is None:
                self.add_error("child_deposit", "Select the child's deposit account.")
            elif str(deposit.deposit_type_id) != account.split(":", 1)[1]:
                self.add_error(
                    "child_deposit",
                    "Choose an account of the selected child deposit type.",
                )
        elif account:
            if deposit is not None:
                self.add_error(
                    "child_deposit",
                    "A child deposit account requires a child deposit type.",
                )
            data["payment_type"] = self.member_type_field.clean(account)
        return data
