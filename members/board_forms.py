from django import forms
from django.db.models import Q
from django.utils import timezone

from .board_models import BoardApproval
from .models import District, OfficeLocation, School


class BoardApprovalFilterForm(forms.Form):
    q = forms.CharField(required=False, label="Member name or number")
    department = forms.ModelChoiceField(queryset=School.objects.all(), required=False)
    district = forms.ModelChoiceField(
        queryset=District.objects.all(), required=False, label="District / branch"
    )
    zonal_office = forms.ModelChoiceField(
        queryset=OfficeLocation.objects.all(), required=False
    )
    registered_from = forms.DateField(
        required=False,
        label="Registered from",
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    registered_to = forms.DateField(
        required=False,
        label="Registered to",
        widget=forms.DateInput(attrs={"type": "date"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs["class"] = "field-input"

    def clean(self):
        data = super().clean()
        start, end = data.get("registered_from"), data.get("registered_to")
        if start and end and start > end:
            self.add_error(
                "registered_to", "Choose a date on or after Registered from."
            )
        return data

    def apply(self, rows):
        if not self.is_valid():
            return rows.none()
        data = self.cleaned_data
        if data.get("q"):
            rows = rows.filter(
                Q(member_no__icontains=data["q"]) | Q(full_name__icontains=data["q"])
            )
        for field, lookup in (
            ("department", "school"),
            ("district", "district"),
            ("zonal_office", "office_location"),
            ("registered_from", "created_at__date__gte"),
            ("registered_to", "created_at__date__lte"),
        ):
            if data.get(field):
                rows = rows.filter(**{lookup: data[field]})
        return rows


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
        label="Approve all applicants matching these filters across every page",
        widget=forms.CheckboxInput(attrs={"class": "field-check"}),
    )
    members = forms.ModelMultipleChoiceField(
        queryset=None,
        required=False,
        widget=forms.CheckboxSelectMultiple(),
    )

    def __init__(self, *args, actor, filters=None, **kwargs):
        super().__init__(*args, **kwargs)
        filter_form = BoardApprovalFilterForm(filters or {})
        self.fields["members"].queryset = filter_form.apply(
            BoardApproval.eligible_members(actor)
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


class BoardApplicantReportForm(BoardApprovalFilterForm):
    zonal_offices = forms.ModelMultipleChoiceField(
        queryset=OfficeLocation.objects.all(),
        required=False,
        label="Zonal offices (select multiple)",
    )

    def __init__(self, *args, **kwargs):
        if args and args[0] is not None:
            data = args[0].copy()
            multiple = (
                data.getlist("zonal_offices")
                if hasattr(data, "getlist")
                else data.get("zonal_offices", [])
            )
            if not multiple and data.get("zonal_office"):
                if hasattr(data, "setlist"):
                    data.setlist("zonal_offices", [data["zonal_office"]])
                else:
                    data["zonal_offices"] = [data["zonal_office"]]
            args = (data, *args[1:])
        super().__init__(*args, **kwargs)
        self.fields.pop("zonal_office")

    def apply(self, rows):
        rows = super().apply(rows)
        if self.is_valid() and self.cleaned_data.get("zonal_offices"):
            rows = rows.filter(office_location__in=self.cleaned_data["zonal_offices"])
        return rows
