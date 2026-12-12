"""Read-only registration reporting across every membership status."""

import csv

from django import forms
from django.contrib.auth.decorators import login_required
from django.db.models import Count, Q
from django.http import HttpResponseBadRequest, StreamingHttpResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET

from .models import District, Member, OfficeLocation
from .permissions import district_records, require_permission
from .views import paginated


class RegistrationReportForm(forms.Form):
    q = forms.CharField(required=False, label="Member ID or name")
    status = forms.ChoiceField(
        required=False, choices=[("", "All status levels"), *Member.Status.choices]
    )
    district = forms.ModelChoiceField(
        queryset=District.objects.none(), required=False, label="Branch"
    )
    office = forms.ModelChoiceField(
        queryset=OfficeLocation.objects.none(), required=False, label="Zonal office"
    )
    date_from = forms.DateField(
        required=False,
        label="Registered from",
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    date_to = forms.DateField(
        required=False,
        label="Registered to",
        widget=forms.DateInput(attrs={"type": "date"}),
    )

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["district"].queryset = district_records(user, District)
        self.fields["office"].queryset = district_records(user, OfficeLocation)
        for field in self.fields.values():
            field.widget.attrs["class"] = "field-input"

    def clean(self):
        data = super().clean()
        start, end = data.get("date_from"), data.get("date_to")
        if start and end and start > end:
            self.add_error(
                "date_to", "Registered to must be on or after Registered from."
            )
        district, office = data.get("district"), data.get("office")
        if district and office and office.district_id != district.pk:
            self.add_error("office", "Choose a zonal office in the selected branch.")
        return data


class CSVBuffer:
    def write(self, value):
        return value


def registration_csv(members):
    writer = csv.writer(CSVBuffer())

    def content():
        yield "\ufeff"
        yield writer.writerow(
            [
                "Member ID",
                "Member name",
                "Registered on",
                "Admission date",
                "Board admission date",
                "Status",
                "Branch",
                "Zonal office",
                "Department",
                "Lager code",
            ]
        )
        for member in members.iterator(chunk_size=1000):
            values = [
                member.member_no,
                member.full_name,
                member.created_at.isoformat(),
                member.admit_date,
                member.member_admitted_date,
                member.get_status_display(),
                member.district.name,
                member.office_location.name,
                member.school.name if member.school_id else "",
                member.lager.code if member.lager_id else "",
            ]
            yield writer.writerow(
                [
                    (
                        "'" + value
                        if isinstance(value, str)
                        and value.lstrip().startswith(("=", "+", "-", "@", "\t", "\r"))
                        else value
                    )
                    for value in values
                ]
            )

    response = StreamingHttpResponse(content(), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="member-registrations.csv"'
    return response


@login_required
@require_GET
def registration_report(request):
    require_permission(request.user, Member, "view")
    form = RegistrationReportForm(request.GET, user=request.user)
    members = district_records(request.user, Member).select_related(
        "district", "office_location", "school", "lager"
    )
    if form.is_valid():
        data = form.cleaned_data
        if data["q"]:
            members = members.filter(
                Q(member_no__icontains=data["q"]) | Q(full_name__icontains=data["q"])
            )
        for field, lookup in (
            ("status", "status"),
            ("district", "district"),
            ("office", "office_location"),
            ("date_from", "created_at__date__gte"),
            ("date_to", "created_at__date__lte"),
        ):
            if data[field]:
                members = members.filter(**{lookup: data[field]})
    elif request.GET.get("export") == "csv":
        return HttpResponseBadRequest(
            "Correct the registration filters before exporting."
        )
    else:
        members = members.none()
    members = members.order_by("-created_at", "-pk")
    if request.GET.get("export") == "csv":
        return registration_csv(members)
    counts = dict(
        members.order_by()
        .values("status")
        .annotate(total=Count("pk"))
        .values_list("status", "total")
    )
    return render(
        request,
        "reports/member_registrations.html",
        {
            "section": "registration_reports",
            "title": "Member registration report",
            "form": form,
            "member_count": sum(counts.values()),
            "status_counts": [
                {"code": code, "label": label, "count": counts.get(code, 0)}
                for code, label in Member.Status.choices
            ],
            **paginated(request, members),
        },
    )
