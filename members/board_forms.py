from django import forms
from django.utils import timezone

from .board_models import BoardApproval


class BoardApprovalForm(forms.Form):
    board_approval_date = forms.DateField(
        label="Board approval date",
        initial=timezone.localdate,
        widget=forms.DateInput(attrs={"type": "date", "class": "field-input"}),
    )
    board_reference_number = forms.CharField(
        label="Board reference number",
        max_length=100,
        required=False,
        widget=forms.TextInput(attrs={"class": "field-input"}),
    )
    remarks = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"class": "field-input", "rows": 3}),
    )
    approve_all = forms.BooleanField(
        required=False,
        label="Apply to all eligible members in my access",
        widget=forms.CheckboxInput(attrs={"class": "field-check"}),
    )
    members = forms.ModelMultipleChoiceField(
        queryset=None,
        required=False,
        widget=forms.CheckboxSelectMultiple(),
    )

    def __init__(self, *args, actor, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["members"].queryset = BoardApproval.eligible_members(
            actor
        ).order_by("member_no", "pk")

    def clean_board_approval_date(self):
        value = self.cleaned_data["board_approval_date"]
        if value > timezone.localdate():
            raise forms.ValidationError("Approval date cannot be in the future.")
        return value

    def clean(self):
        data = super().clean()
        if data.get("approve_all") and data.get("members"):
            raise forms.ValidationError(
                "Choose all eligible members or individual members, not both."
            )
        if (
            not data.get("approve_all")
            and not data.get("members")
            and "members" not in self.errors
        ):
            raise forms.ValidationError(
                "Select at least one member or choose all eligible members."
            )
        return data
