import csv
from itertools import islice

from django import forms
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import HttpResponseBadRequest, StreamingHttpResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.views.decorators.http import require_GET
from .currency import format_currency

from .lager_activity import (
    activity_groups,
    activity_query,
    decorate_event,
    lager_summaries,
)
from .models import District, Lager, Member, MemberLedger
from .member_activity import member_activity_rows
from .permissions import district_records, require_permission


class LagerActivityFilterForm(forms.Form):
    member = forms.ModelChoiceField(
        queryset=Member.objects.none(),
        required=False,
        empty_label="All members in this lager",
    )
    category = forms.ChoiceField(required=False, label="Activity type")
    date_from = forms.DateField(
        required=False,
        label="From date",
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    date_to = forms.DateField(
        required=False, label="To date", widget=forms.DateInput(attrs={"type": "date"})
    )

    def __init__(self, *args, members, groups, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["member"].queryset = members if groups else members.none()
        self.fields["member"].widget.attrs["data-searchable-select"] = ""
        self.fields["category"].choices = [
            ("", "All available activity"),
            *groups.items(),
        ]
        for field in self.fields.values():
            field.widget.attrs["class"] = "field-input"

    def clean(self):
        data = super().clean()
        start = data.get("date_from")
        end = data.get("date_to") or timezone.localdate()
        if start and start > end:
            self.add_error("date_to", "To date must be on or after From date.")
        return data


class CSVBuffer:
    def write(self, value):
        return value


class MemberActivityFilterForm(forms.Form):
    q = forms.CharField(required=False, label="Member number / name")
    status = forms.ChoiceField(
        required=False,
        choices=[
            ("", "All ledger periods"),
            *MemberLedger.Status.choices,
            ("pending", "Pending Ledger Assignment"),
        ],
    )
    lager = forms.ModelChoiceField(queryset=Lager.objects.none(), required=False)

    def __init__(self, *args, lagers, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["lager"].queryset = lagers
        self.fields["lager"].empty_label = "All available lagers"
        for field in self.fields.values():
            field.widget.attrs["class"] = "field-input"


def member_activity_csv(rows):
    writer = csv.writer(CSVBuffer())

    def content():
        yield "\ufeff"
        yield writer.writerow(
            [
                "Member no",
                "Member name",
                "Ledger",
                "Branch",
                "Lager",
                "Status",
                "Opened",
                "Closed",
                "Balance date",
                "Transferred from",
                "Transferred to",
                "Member transactions",
                "Member debit (LKR)",
                "Member credit (LKR)",
                "Child transactions",
                "Child debit (LKR)",
                "Child credit (LKR)",
                "Carried member deposits (LKR)",
                "Member deposits (LKR)",
                "Carried child deposits (LKR)",
                "Child deposits (LKR)",
                "Deposit loan outstanding (LKR)",
                "Member loan outstanding (LKR)",
            ]
        )
        for row in rows:
            ledger = row["ledger"]
            values = [
                row["member_no"],
                row["member_name"],
                ledger.reference,
                ledger.district.name,
                ledger.lager.code if ledger.lager else "",
                (
                    "Pending Ledger Assignment"
                    if ledger.legacy_assignment_pending
                    else ledger.get_status_display()
                ),
                ledger.opened_on,
                ledger.closed_on,
                row["balance_date"],
                (
                    ledger.previous_ledger.location_snapshot.get("district", "")
                    if ledger.previous_ledger_id
                    else ""
                ),
                (
                    ledger.next_ledger.location_snapshot.get("district", "")
                    if hasattr(ledger, "next_ledger")
                    else ""
                ),
            ]
            for key in ("member_transactions", "child_transactions"):
                values.extend(
                    row.get(key, {}).get(field, "")
                    for field in ("count", "debit", "credit")
                )
            values.extend(
                row.get(key, "")
                for key in (
                    "opening_member_deposits",
                    "member_deposits",
                    "opening_child_deposits",
                    "child_deposits",
                    "deposit_loan_due",
                    "member_loan_due",
                )
            )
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
    response["Content-Disposition"] = 'attachment; filename="member-wise-activity.csv"'
    return response


@login_required
@require_GET
def member_activity(request, pk, branch=False, export=False):
    require_permission(request.user, MemberLedger, "view")
    model = District if branch else Lager
    require_permission(request.user, model, "view")
    location = get_object_or_404(district_records(request.user, model), pk=pk)
    ledgers = district_records(request.user, MemberLedger).filter(
        **{"district" if branch else "lager": location}
    )
    lagers = district_records(request.user, Lager).filter(
        pk__in=ledgers.values("lager_id")
    )
    form = MemberActivityFilterForm(request.GET, lagers=lagers)
    if form.is_valid():
        data = form.cleaned_data
        if data["status"] == "pending":
            ledgers = ledgers.filter(status="active", legacy_assignment_pending=True)
        elif data["status"]:
            ledgers = ledgers.filter(status=data["status"])
        if data["lager"]:
            ledgers = ledgers.filter(lager=data["lager"])
        if data["q"]:
            query = data["q"]
            ledgers = ledgers.filter(
                Q(status="active")
                & (
                    Q(member__member_no__icontains=query)
                    | Q(member__full_name__icontains=query)
                )
                | Q(status="transferred")
                & (
                    Q(closing_balances__member_profile__member_no__icontains=query)
                    | Q(closing_balances__member_profile__full_name__icontains=query)
                    | Q(registration_snapshot__member_no__icontains=query)
                    | Q(registration_snapshot__full_name__icontains=query)
                )
            )
    elif export:
        return HttpResponseBadRequest("Correct the report filters before exporting.")
    else:
        ledgers = ledgers.none()
    ledgers = ledgers.select_related(
        "member", "district", "lager", "zonal_office", "previous_ledger", "next_ledger"
    ).order_by("registration_snapshot__member_no", "opened_on", "pk")
    if export:

        def export_rows():
            records = iter(ledgers.iterator(chunk_size=100))
            while batch := list(islice(records, 100)):
                yield from member_activity_rows(request.user, batch)

        return member_activity_csv(export_rows())
    page = Paginator(ledgers, 25).get_page(request.GET.get("page"))
    page.object_list = list(member_activity_rows(request.user, page.object_list))
    params = request.GET.copy()
    params.pop("page", None)
    return render(
        request,
        "lagers/member_activity.html",
        {
            "section": "districts" if branch else "lagers",
            "title": "Branch activity" if branch else "Member-wise lager activity",
            "location": location,
            "branch_report": branch,
            "form": form,
            "page_obj": page,
            "query_string": params.urlencode(),
        },
    )


def activity_csv(lager, events):
    writer = csv.writer(CSVBuffer())

    def safe(value):
        if value is None:
            return ""
        if isinstance(value, str) and value.lstrip().startswith(
            ("=", "+", "-", "@", "\t", "\r")
        ):
            return "'" + value
        return value

    def rows():
        yield "\ufeff"
        yield writer.writerow(
            [
                "Lager code",
                "Branch",
                "Zonal office",
                "Date",
                "Member no",
                "Member name",
                "Activity",
                "Child",
                "Account type",
                "Reference",
                "Debit (LKR)",
                "Credit (LKR)",
                "Record amount (LKR)",
                "Details",
            ]
        )
        records = (
            events.iterator(chunk_size=1000) if hasattr(events, "iterator") else events
        )
        for event in records:
            event = decorate_event(event)
            values = [
                lager.code,
                lager.district.name,
                lager.zonal_office.name,
                *[
                    (
                        format_currency(event[key])
                        if key in ("event_debit", "event_credit", "event_amount")
                        else event[key]
                    )
                    for key in (
                        "event_date",
                        "event_member_no",
                        "event_member_name",
                        "event_label",
                        "event_child",
                        "event_account",
                        "event_reference",
                        "event_debit",
                        "event_credit",
                        "event_amount",
                        "event_details",
                    )
                ],
            ]
            yield writer.writerow([safe(value) for value in values])

    response = StreamingHttpResponse(rows(), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = (
        f'attachment; filename="lager-{lager.pk}-activity.csv"'
    )
    return response


@login_required
@require_GET
def lager_activity(request, pk, export=False):
    require_permission(request.user, Lager, "view")
    lager = get_object_or_404(
        district_records(request.user, Lager).select_related("zonal_office__district"),
        pk=pk,
    )
    members = (
        district_records(request.user, Member)
        .filter(lager=lager)
        .order_by("member_no", "pk")
    )
    groups = activity_groups(request.user)
    form = LagerActivityFilterForm(request.GET, members=members, groups=groups)
    events = []
    summaries = {}
    selected_member = None
    end = timezone.localdate()
    if form.is_valid():
        data = form.cleaned_data
        selected_member = data["member"]
        if selected_member:
            members = members.filter(pk=selected_member.pk)
        end = data["date_to"] or end
        chosen_groups = (
            {data["category"]: groups[data["category"]]} if data["category"] else groups
        )
        events = activity_query(members, chosen_groups, data["date_from"], end)
        if export:
            return activity_csv(lager, events)
        summaries = lager_summaries(request.user, members, data["date_from"], end)
    elif export:
        return HttpResponseBadRequest("Correct the activity filters before exporting.")
    page = Paginator(events, 25).get_page(request.GET.get("page"))
    page.object_list = [decorate_event(row) for row in page.object_list]
    params = request.GET.copy()
    params.pop("page", None)
    return render(
        request,
        "lagers/activity.html",
        {
            "section": "lagers",
            "title": "Lager activity",
            "lager": lager,
            "form": form,
            "groups": groups,
            "selected_member": selected_member,
            "member_count": members.count(),
            "summaries": summaries,
            "balance_date": end,
            "page_obj": page,
            "query_string": params.urlencode(),
        },
    )
