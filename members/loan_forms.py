from uuid import uuid4
from decimal import Decimal
from datetime import date, datetime
from django import forms
from django.db.models import Exists, OuterRef
from django.utils import timezone
from .loan_models import LoanMaster
from .loan_access import loan_members, loan_zonal_offices


class Style:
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
        exclude = ("created_at", "updated_at")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.style()
        # Reducing loans use the equal-principal convention selected for this system.
        self.fields["repayment_structure"].choices = [
            ("equal_principal", "Equal principal")
        ]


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
        from .lifecycle import validated_ledgers

        self.fields["member"].queryset = (
            loan_members(actor)
            .filter(status="active", member_admitted_date__isnull=False)
            .annotate(validated_loan_ledger=Exists(validated_ledgers(OuterRef("pk"))))
            .filter(validated_loan_ledger=True)
            .prefetch_related("ledgers")
        )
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
        }.get(action, ())
        for field in required:
            if (
                data.get(field) is None
                or data.get(field) == ""
                or data.get(field) is False
            ):
                self.add_error(field, "This field is required for this action.")
        return data
