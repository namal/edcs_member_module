from uuid import uuid4
from decimal import Decimal
from datetime import date, datetime
from django import forms
from django.db.models import Exists, OuterRef
from django.utils import timezone
from .currency_forms import CurrencyInputMixin
from .loan_models import LoanMaster
from .loan_access import loan_members, loan_zonal_offices
from .loan_calculations import department_interest, money


class Style(CurrencyInputMixin):
    def style(self):
        for field in self.fields.values():
            field.widget.attrs["class"] = (
                "field-check"
                if isinstance(field.widget, forms.CheckboxInput)
                else "field-input"
            )


class LoanMasterForm(Style, forms.ModelForm):
    class Meta:
        model = LoanMaster
        fields = ("code", "name", "interest_rate", "is_active")
        labels = {
            "code": "Loan ID",
            "name": "Loan name",
            "interest_rate": "Interest rate (%)",
            "is_active": "Enabled",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.style()


class LedgerMemberChoice(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        ledger = next(
            (
                item
                for item in obj.ledgers.all()
                if item.status == "active" and item.assignment_validated
            ),
            None,
        )
        return f'{obj} · Ledger {ledger.reference if ledger else "unassigned"}'


def eligible_loan_members(actor):
    from .lifecycle import validated_ledgers

    return (
        loan_members(actor)
        .filter(status="active", member_admitted_date__isnull=False)
        .annotate(validated_loan_ledger=Exists(validated_ledgers(OuterRef("pk"))))
        .filter(validated_loan_ledger=True)
        .prefetch_related("ledgers")
    )


class LoanAccountForm(Style, forms.Form):
    member = LedgerMemberChoice(queryset=None)
    product = forms.ModelChoiceField(queryset=LoanMaster.objects.filter(is_active=True))
    amount = forms.DecimalField(
        max_digits=14, decimal_places=2, min_value=Decimal("0.01")
    )
    period_months = forms.IntegerField(min_value=1, max_value=1200)
    interest_rate = forms.DecimalField(
        max_digits=7, decimal_places=4, min_value=0, max_value=100, required=False
    )
    first_repayment_date = forms.DateField(
        widget=forms.DateInput(attrs={"type": "date"})
    )
    notes = forms.CharField(required=False, widget=forms.Textarea)
    operation_key = forms.UUIDField(widget=forms.HiddenInput, initial=uuid4)

    def __init__(self, *args, actor, migration=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["member"].queryset = eligible_loan_members(actor)
        if migration:
            self.fields["product"].queryset = LoanMaster.objects.all()
        if not migration and not actor.has_perm("members.override_loanrate"):
            self.fields["interest_rate"].disabled = True
            self.fields["interest_rate"].help_text = (
                "Uses the configured Loan Master rate. Rate overrides require a separate permission and approval."
            )
        self.style()

    def clean(self):
        data = super().clean()
        if self.fields["interest_rate"].disabled:
            data["interest_rate"] = None
        return data


class LoanNameChoice(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return obj.name


class LoanDepartmentForm(Style, forms.Form):
    """Terms supplied by the Loan Department, shared directly with Finance."""

    member = LedgerMemberChoice(queryset=None)
    loan_name = LoanNameChoice(
        queryset=LoanMaster.objects.filter(is_active=True),
        label="Loan name",
        help_text="Select a loan created in Loan Master. Its interest rate is applied automatically.",
    )
    account_number = forms.CharField(label="Loan account number", max_length=100)
    amount = forms.DecimalField(
        label="Approved loan amount",
        max_digits=14,
        decimal_places=2,
        min_value=Decimal("0.01"),
    )
    period_months = forms.IntegerField(
        label="Repayment period (months)", min_value=1, max_value=1200
    )
    rate_frequency = forms.ChoiceField(
        label="Interest rate frequency",
        choices=[("annual", "Annual"), ("monthly", "Monthly")],
    )
    monthly_principal = forms.DecimalField(
        label="Monthly principal repayment",
        max_digits=14,
        decimal_places=2,
        min_value=Decimal("0.01"),
        required=False,
        help_text="Calculated as approved loan amount ÷ repayment period (months). You can edit this amount or leave it blank to calculate automatically. Any remaining principal is collected in the final instalment.",
    )
    monthly_interest = forms.DecimalField(
        label="Monthly interest",
        max_digits=14,
        decimal_places=2,
        min_value=0,
        required=False,
        help_text="Calculated from the Loan Master rate. You can edit this amount or leave it blank to calculate automatically.",
    )
    first_installment = forms.DecimalField(
        label="First installment",
        max_digits=14,
        decimal_places=2,
        min_value=0,
        required=False,
        help_text="Principal amount for the first month only. Leave blank to use the regular principal repayment.",
    )
    first_interest = forms.DecimalField(
        label="First interest",
        max_digits=14,
        decimal_places=2,
        min_value=0,
        required=False,
        help_text="Interest amount for the first month only. Leave blank to use the monthly interest. This amount is not divided by 12.",
    )
    monthly_payment = forms.DecimalField(
        label="Total monthly loan repayment (calculated)",
        disabled=True,
        required=False,
        max_digits=16,
        decimal_places=2,
    )
    first_repayment_date = forms.DateField(
        label="Repayment commencement date",
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    notes = forms.CharField(required=False, widget=forms.Textarea)
    operation_key = forms.UUIDField(widget=forms.HiddenInput, initial=uuid4)

    def __init__(self, *args, actor, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["member"].queryset = eligible_loan_members(actor)
        if self["rate_frequency"].value() == "annual":
            self.fields["monthly_interest"].label = "Yearly interest"
            self.fields[
                "monthly_interest"
            ].help_text += " The yearly amount is divided by 12 for monthly repayments."
        else:
            self.fields[
                "monthly_interest"
            ].help_text += " Monthly interest = (approved loan amount × Loan Master rate ÷ 100) ÷ 12."
        self.style()

    def clean_account_number(self):
        from .loan_models import LoanAccount

        value = self.cleaned_data["account_number"].strip().upper()
        if LoanAccount.objects.filter(account_number=value).exists():
            raise forms.ValidationError("This loan account number is already recorded.")
        return value

    def clean(self):
        data = super().clean()
        if (
            "monthly_principal" not in self.errors
            and data.get("monthly_principal") is None
            and data.get("amount") is not None
            and data.get("period_months") is not None
        ):
            try:
                data["monthly_principal"] = self.fields["monthly_principal"].clean(
                    money(data["amount"] / data["period_months"])
                )
            except forms.ValidationError as error:
                self.add_error("monthly_principal", error)
        frequency = data.get("rate_frequency")
        if "monthly_interest" not in self.errors and frequency:
            interest = data.get("monthly_interest")
            if interest is None and data.get("loan_name") and data.get("amount"):
                interest = department_interest(
                    data["amount"], data["loan_name"].interest_rate, frequency
                )
                try:
                    interest = self.fields["monthly_interest"].clean(interest)
                except forms.ValidationError as error:
                    self.add_error("monthly_interest", error)
                    interest = None
            if interest is not None:
                data["monthly_interest"] = money(
                    interest / 12 if frequency == "annual" else interest
                )
        if (
            data.get("monthly_principal") is not None
            and data.get("monthly_interest") is not None
        ):
            data["monthly_payment"] = (
                data["monthly_principal"] + data["monthly_interest"]
            )
        return data


class LoanOpeningForm(LoanAccountForm):
    existing_reference = forms.CharField(max_length=100)
    original_issued_on = forms.DateField(
        required=False, widget=forms.DateInput(attrs={"type": "date"})
    )
    migration_date = forms.DateField(
        initial=timezone.localdate, widget=forms.DateInput(attrs={"type": "date"})
    )
    outstanding_principal = forms.DecimalField(
        max_digits=14, decimal_places=2, min_value=0
    )
    outstanding_interest = forms.DecimalField(
        max_digits=14, decimal_places=2, min_value=0
    )
    outstanding_total = forms.DecimalField(
        max_digits=16,
        decimal_places=2,
        disabled=True,
        required=False,
        label="Outstanding total (calculated)",
    )
    monthly_payment = forms.DecimalField(
        max_digits=16,
        decimal_places=2,
        disabled=True,
        required=False,
        label="Monthly payment (calculated)",
    )
    remaining_months = forms.IntegerField(min_value=1, max_value=1200)
    monthly_principal = forms.DecimalField(max_digits=14, decimal_places=2, min_value=0)
    monthly_interest = forms.DecimalField(max_digits=14, decimal_places=2, min_value=0)
    overdue_amount = forms.DecimalField(
        max_digits=14, decimal_places=2, min_value=0, initial=0
    )
    rate_frequency = forms.ChoiceField(
        choices=LoanMaster._meta.get_field("rate_frequency").choices
    )
    calculation_method = forms.ChoiceField(
        choices=LoanMaster._meta.get_field("calculation_method").choices
    )
    verified = forms.BooleanField(
        label="I verified the original terms and opening balances against the source records"
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, migration=True, **kwargs)
        self.fields["amount"].label = "Original loan amount"
        self.fields["period_months"].label = "Original period (months)"
        self.fields["first_repayment_date"].label = "Next repayment date"
        self.fields["interest_rate"].required = True
        self.style()


class LoanUploadForm(Style, forms.Form):
    file = forms.FileField(
        help_text="CSV or XLSX; one loan per row. Maximum 2 MB and 1,000 rows."
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.style()


class DeductionMonthInput(forms.DateInput):
    input_type = "month"

    def format_value(self, value):
        if isinstance(value, str):
            for pattern in ("%Y-%m", "%Y-%m-%d", "%B %Y", "%b %Y"):
                try:
                    value = datetime.strptime(value.strip(), pattern).date()
                    break
                except ValueError:
                    continue
        if isinstance(value, date):
            return f"{value.year:04d}-{value.month:02d}"
        return super().format_value(value)


class DeductionForm(Style, forms.Form):
    month = forms.DateField(
        input_formats=["%Y-%m", "%Y-%m-%d", "%B %Y", "%b %Y"],
        initial=lambda: timezone.localdate().replace(day=1),
        widget=DeductionMonthInput(
            format="%Y-%m", attrs={"min": "0001-01", "max": "9998-12"}
        ),
    )
    zonal_office = forms.ModelChoiceField(queryset=None)

    def __init__(self, *args, actor, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["zonal_office"].queryset = loan_zonal_offices(actor)
        self.style()

    def clean_month(self):
        month = self.cleaned_data["month"]
        if month.year > 9998:
            raise forms.ValidationError("Choose a year between 1 and 9998.")
        return month.replace(day=1)


class LoanFinanceForm(Style, forms.Form):
    month = DeductionForm.base_fields["month"]
    zonal_office = forms.ModelChoiceField(queryset=None, required=False)
    member = forms.ModelChoiceField(queryset=None, required=False)

    def __init__(self, *args, actor, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["zonal_office"].queryset = loan_zonal_offices(actor)
        self.fields["member"].queryset = loan_members(actor)
        self.style()

    def clean_month(self):
        return DeductionForm.clean_month(self)


class LoanActionForm(Style, forms.Form):
    action = forms.ChoiceField(
        choices=[
            (v, v)
            for v in (
                "submit",
                "approve",
                "reject",
                "disburse",
                "repay",
                "settle",
                "cancel",
                "suspend",
                "resume",
                "revise",
                "recover",
                "amend",
                "approve_amendment",
                "reject_amendment",
                "edit",
                "enable",
                "disable",
            )
        ]
    )
    day = forms.DateField(
        required=False, widget=forms.DateInput(attrs={"type": "date"})
    )
    amount = forms.DecimalField(
        max_digits=14, decimal_places=2, min_value=Decimal("0.01"), required=False
    )
    reference = forms.CharField(max_length=100, required=False)
    reason = forms.CharField(required=False, widget=forms.Textarea)
    confirmed = forms.BooleanField(required=False)
    period_months = forms.IntegerField(min_value=1, max_value=1200, required=False)
    interest_rate = forms.DecimalField(
        max_digits=7, decimal_places=4, min_value=0, max_value=100, required=False
    )
    amendment_id = forms.IntegerField(min_value=1, required=False)
    operation_key = forms.UUIDField(required=False)

    def clean(self):
        data = super().clean()
        action = data.get("action")
        required = {
            "approve": ("day",),
            "reject": ("day", "reason"),
            "disburse": ("day", "operation_key"),
            "repay": ("day", "amount", "operation_key", "confirmed"),
            "settle": ("day", "amount", "operation_key", "confirmed"),
            "recover": ("day", "amount", "reason", "operation_key"),
            "amend": ("day", "period_months", "interest_rate", "reason"),
            "approve_amendment": ("amendment_id",),
            "reject_amendment": ("amendment_id", "reason"),
            "edit": ("day", "amount", "period_months"),
            "cancel": ("reason",),
            "suspend": ("reason",),
            "resume": ("reason",),
            "revise": ("reason",),
            "enable": ("reason",),
            "disable": ("reason",),
        }.get(action, ())
        for field in required:
            if (
                data.get(field) is None
                or data.get(field) == ""
                or data.get(field) is False
            ):
                self.add_error(field, "This field is required for this action.")
        if action in ("repay", "settle"):
            day = data.get("day")
            if day and day > timezone.localdate():
                self.add_error("day", "Payment received date cannot be in the future.")
        return data
