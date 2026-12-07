from datetime import date
from decimal import Decimal
from uuid import uuid4
from django import forms
from django.utils import timezone
from .currency_forms import CurrencyInputMixin
from .salary_report_models import SalaryDeductionType, MemberSalaryDeduction
from .salary_report_services import salary_members
from .loan_access import loan_zonal_offices, loan_members
from .permissions import accessible_districts, scope_queryset
from .models import School


class Style(CurrencyInputMixin):
    def style(self):
        for field in self.fields.values():
            field.widget.attrs["class"] = (
                "field-check"
                if isinstance(
                    field.widget, (forms.CheckboxInput, forms.CheckboxSelectMultiple)
                )
                else "field-input"
            )


class SalaryReportFilterForm(Style, forms.Form):
    year = forms.IntegerField(
        min_value=1, max_value=9998, initial=lambda: timezone.localdate().year
    )
    month = forms.ChoiceField(
        choices=[(i, date(2000, i, 1).strftime("%B")) for i in range(1, 13)],
        initial=lambda: timezone.localdate().month,
    )
    district = forms.ModelChoiceField(queryset=None, required=False)
    offices = forms.ModelMultipleChoiceField(
        label="Zonal Education Offices",
        queryset=None,
        required=False,
        help_text="Choose one or more offices. Leave empty to use all your assigned offices with ledgers.",
        widget=forms.SelectMultiple(attrs={"size": 5}),
    )
    department = forms.ModelChoiceField(queryset=None, required=False)
    member = forms.ModelChoiceField(queryset=None, required=False)
    operation_key = forms.UUIDField(initial=uuid4, widget=forms.HiddenInput)

    def __init__(self, *args, actor, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["district"].queryset = accessible_districts(actor)
        self.fields["offices"].queryset = loan_zonal_offices(actor)
        self.fields["department"].queryset = scope_queryset(actor, School.objects.all())
        self.fields["member"].queryset = salary_members(actor)
        self.style()

    def report_values(self):
        data = self.cleaned_data
        return dict(
            month=date(data["year"], int(data["month"]), 1),
            criteria=dict(
                district=data["district"].pk if data["district"] else None,
                offices=list(data["offices"].values_list("pk", flat=True)),
                department=data["department"].pk if data["department"] else None,
                member=data["member"].pk if data["member"] else None,
            ),
            operation_key=data["operation_key"],
        )


class FinaliseSalaryReportForm(Style, forms.Form):
    review_signature = forms.CharField(widget=forms.HiddenInput, max_length=64)
    reviewed = forms.BooleanField(
        label="I reviewed the member deductions and payroll Computer Numbers"
    )
    checked_by = forms.CharField(max_length=300, required=False)
    authorised_by = forms.CharField(max_length=300, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.style()


class SalarySubmissionForm(Style, forms.Form):
    method = forms.ChoiceField(
        choices=[
            ("email", "Email to the zonal office"),
            ("manual", "Record a manual submission"),
        ]
    )
    operation_key = forms.UUIDField(initial=uuid4, widget=forms.HiddenInput)
    confirmed = forms.BooleanField(
        label="Submit only this zonal office’s finalised deduction sheet"
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.style()


class SalaryDeductionTypeForm(Style, forms.ModelForm):
    class Meta:
        model = SalaryDeductionType
        fields = ["code", "name", "description", "is_active"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.style()


class MemberSalaryDeductionForm(Style, forms.ModelForm):
    amount = forms.DecimalField(
        label="Amount (Rs.)", max_digits=14, decimal_places=2, min_value=Decimal("0.01")
    )

    class Meta:
        model = MemberSalaryDeduction
        fields = [
            "member",
            "deduction_type",
            "amount",
            "frequency",
            "effective_from",
            "effective_to",
            "remarks",
            "is_active",
        ]
        widgets = {
            "effective_from": forms.DateInput(attrs={"type": "date"}),
            "effective_to": forms.DateInput(attrs={"type": "date"}),
        }

    def __init__(self, *args, actor, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["member"].queryset = salary_members(actor)
        self.fields["deduction_type"].queryset = SalaryDeductionType.objects.filter(
            is_active=True
        )
        if self.instance.pk:
            self.fields["member"].queryset = loan_members(actor).filter(
                pk=self.instance.member_id
            )
            from django.db.models import Q

            self.fields["deduction_type"].queryset = SalaryDeductionType.objects.filter(
                Q(is_active=True) | Q(pk=self.instance.deduction_type_id)
            )
            for name in ("member", "deduction_type", "frequency"):
                self.fields[name].disabled = True
        self.style()
