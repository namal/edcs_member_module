from uuid import uuid4
from decimal import Decimal
from django import forms
from django.utils import timezone
from .currency_forms import CurrencyInputMixin
from . import models as m, account_transfer_services as service
from .contribution_services import member_loan_accounts, loan_account_label
from .permissions import district_records
from .approval_forms import LevelForm, LevelFormSet


class TransferForm(CurrencyInputMixin, forms.Form):
    member = forms.ModelChoiceField(queryset=m.Member.objects.none())
    transfer_date = forms.DateField(
        initial=timezone.localdate, widget=forms.DateInput(attrs={"type": "date"})
    )
    from_account = forms.ModelChoiceField(
        queryset=m.PaymentType.objects.none(), label="From account"
    )
    to_target = forms.ChoiceField(label="To account")
    amount = forms.DecimalField(
        min_value=Decimal("0.01"),
        max_digits=12,
        decimal_places=2,
        widget=forms.NumberInput(attrs={"min": "0.01", "step": "0.01"}),
    )
    reason = forms.CharField(
        max_length=3000,
        label="Transfer reason",
        widget=forms.Textarea(attrs={"rows": 2}),
    )
    initiated_by_edcs = forms.BooleanField(
        required=False, label="EDCS-initiated loan recovery"
    )
    authorization_reference = forms.CharField(
        max_length=250,
        required=False,
        label="Member instruction / recovery authorisation reference",
    )
    supporting_document = forms.FileField(
        required=False, label="Supporting document (PDF, PNG or JPEG; up to 2 MB)"
    )
    remarks = forms.CharField(
        required=False, max_length=3000, widget=forms.Textarea(attrs={"rows": 2})
    )
    operation_key = forms.UUIDField(initial=uuid4, widget=forms.HiddenInput())

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        self.fields["member"].queryset = district_records(user, m.Member).filter(
            status="active", member_admitted_date__isnull=False
        )
        self.fields["transfer_date"].widget.attrs[
            "max"
        ] = timezone.localdate().isoformat()
        data = self.data if self.is_bound else self.initial
        pk = data.get("member", "")
        member = (
            self.fields["member"].queryset.filter(pk=pk).first()
            if str(pk).isdigit()
            else None
        )
        choices = []
        if member:
            eligible = list(service.accounts(member))
            sources = []
            for account in eligible:
                try:
                    service._eligible(account, source=True)
                except forms.ValidationError:
                    continue
                sources.append(account.pk)
            self.fields["from_account"].queryset = service.accounts(member).filter(
                pk__in=sources
            )
            for account in eligible:
                try:
                    service._eligible(account)
                except forms.ValidationError:
                    continue
                if account.account_type.kind == "deposit":
                    choices.append((f"deposit:{account.pk}", str(account)))
            choices = [
                ("Deposit accounts", choices),
                (
                    "Loan accounts",
                    [
                        (f"loan:{loan.pk}", loan_account_label(loan))
                        for loan in member_loan_accounts(user, member)
                    ],
                ),
            ]
        self.fields["to_target"].choices = [("", "Select a destination"), *choices]
        for field in self.fields.values():
            field.widget.attrs["class"] = (
                "field-check"
                if isinstance(field.widget, forms.CheckboxInput)
                else "field-input"
            )

    def clean(self):
        data = super().clean()
        if data.get("to_target"):
            kind, pk = data["to_target"].split(":", 1)
            member = data.get("member")
            data["to_account"] = (
                service.accounts(member).filter(pk=pk).first()
                if kind == "deposit" and member
                else None
            )
            data["to_loan"] = (
                member_loan_accounts(self.user, member).filter(pk=pk).first()
                if kind == "loan" and member
                else None
            )
        return data

    def service_values(self):
        return {
            name: self.cleaned_data.get(name)
            for name in (
                "member",
                "transfer_date",
                "from_account",
                "to_account",
                "to_loan",
                "amount",
                "reason",
                "remarks",
                "initiated_by_edcs",
                "authorization_reference",
            )
        }


class PolicyForm(CurrencyInputMixin, forms.Form):
    account = forms.ModelChoiceField(queryset=m.PaymentType.objects.all())
    allow_source = forms.BooleanField(required=False)
    allow_destination = forms.BooleanField(required=False, initial=True)
    frozen = forms.BooleanField(required=False)
    minimum_balance = forms.DecimalField(
        min_value=0, max_digits=14, decimal_places=2, initial=0
    )
    allow_edcs_recovery = forms.BooleanField(required=False, initial=True)
    require_documents = forms.BooleanField(required=False)

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["account"].queryset = district_records(user, m.PaymentType).filter(
            account_type__kind__in=("deposit", "interest_payable")
        )
        for field in self.fields.values():
            field.widget.attrs["class"] = (
                "field-check"
                if isinstance(field.widget, forms.CheckboxInput)
                else "field-input"
            )


ApprovalLevels = forms.formset_factory(
    LevelForm,
    formset=LevelFormSet,
    extra=1,
    can_delete=True,
    max_num=20,
    validate_max=True,
    absolute_max=20,
)
