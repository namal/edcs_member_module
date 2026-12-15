import csv
from itertools import islice

from django import forms
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.http import HttpResponseBadRequest, StreamingHttpResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.views.decorators.http import require_GET

from . import models as m
from .member_ledger_reports import (
    loan_progress,
    member_sheets,
    repayment_totals,
    report_loans,
    report_permissions,
)
from .permissions import district_records, require_permission
from .views import paginated


class SheetFilterForm(forms.Form):
    q = forms.CharField(required=False, label="Member number, name or computer number")
    lager = forms.ModelChoiceField(
        queryset=m.Lager.objects.none(),
        required=False,
        empty_label="All available lagers",
    )

    def __init__(self, *args, actor, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["lager"].queryset = district_records(actor, m.Lager).select_related(
            "zonal_office"
        )
        for field in self.fields.values():
            field.widget.attrs["class"] = "field-input"
        self.fields["lager"].widget.attrs["data-searchable-select"] = ""


def sheet_context(request, **extra):
    return {
        "section": "member_ledger_sheets",
        "title": "Member ledger sheets",
        **report_permissions(request.user),
        **extra,
    }


class CSVBuffer:
    def write(self, value):
        return value


def safe_cell(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def sheet_csv(rows, today, flags):
    """One row per visible member account, including its linkable loan obligation."""
    writer = csv.writer(CSVBuffer())

    def generate():
        yield "\ufeff"
        yield writer.writerow(
            [
                "Member number",
                "Member name",
                "Lager",
                "Balance date",
                "Account kind",
                "Account",
                "Balance / amount payable (LKR)",
                "Remaining repayment months",
            ]
        )
        for row in rows:
            member = row["member"]
            common = [
                member.member_no,
                member.full_name,
                str(member.lager or ""),
                today.isoformat(),
            ]
            accounts = []
            if flags["can_view_accounts"]:
                accounts += [
                    ("Member account", a["payment_type_name"], a["final_balance"], "")
                    for a in row["accounts"]
                ]
            if flags["can_view_children"]:
                accounts += [
                    ("Child deposit", str(a), a.as_of_balance, "")
                    for a in row["children"]
                ]
            if flags["can_view_loans"]:
                accounts += [
                    (
                        "Member loan payable",
                        f'{a["loan"].loan_name} / {a["loan"]}',
                        a["loan"].outstanding_total,
                        a["remaining_months"],
                    )
                    for a in row["loans"]
                ]
            if flags["can_view_fix_loans"]:
                accounts += [
                    ("Deposit loan payable", a["loan"].reference, a["total"], "")
                    for a in row["fix_loans"]
                ]
            for kind, name, amount, months in accounts:
                yield writer.writerow(
                    [safe_cell(value) for value in common + [kind, name]]
                    + [format(amount, ".2f"), months]
                )
            if not accounts:
                yield writer.writerow(
                    [
                        safe_cell(value)
                        for value in common + ["No visible accounts", "", "", ""]
                    ]
                )

    response = StreamingHttpResponse(generate(), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="member-ledger-sheets.csv"'
    return response


@login_required
@require_GET
def ledger_sheets(request):
    flags = report_permissions(request.user)
    today = timezone.localdate()
    form = SheetFilterForm(request.GET, actor=request.user)
    members = (
        district_records(request.user, m.Member)
        .select_related("district", "office_location", "lager")
        .order_by("member_no", "pk")
    )
    if form.is_valid():
        if form.cleaned_data["lager"]:
            members = members.filter(lager=form.cleaned_data["lager"])
        if query := form.cleaned_data["q"]:
            members = members.filter(
                Q(member_no__icontains=query)
                | Q(full_name__icontains=query)
                | Q(computer_no__icontains=query)
            )
    else:
        if request.GET.get("export") == "csv":
            return HttpResponseBadRequest(
                "Correct the report filters before exporting."
            )
        members = members.none()
    if request.GET.get("export") == "csv":

        def batches():
            iterator = iter(members.iterator(chunk_size=100))
            while batch := list(islice(iterator, 100)):
                yield from member_sheets(request.user, batch, today)

        return sheet_csv(batches(), today, flags)
    context = paginated(request, members)
    context["page_obj"].object_list = member_sheets(
        request.user, context["page_obj"].object_list, today
    )
    params = request.GET.copy()
    params.pop("page", None)
    params["export"] = "csv"
    return render(
        request,
        "reports/member_ledger_sheets.html",
        sheet_context(
            request, form=form, today=today, export_query=params.urlencode(), **context
        ),
    )


@login_required
@require_GET
def member_sheet(request, pk):
    report_permissions(request.user)
    member = get_object_or_404(
        district_records(request.user, m.Member).select_related(
            "district", "office_location", "lager"
        ),
        pk=pk,
    )
    today = timezone.localdate()
    row = member_sheets(request.user, [member], today)[0]
    if request.GET.get("export") == "csv":
        return sheet_csv([row], today, report_permissions(request.user))
    return render(
        request,
        "reports/member_ledger_sheet.html",
        sheet_context(
            request, title=member.member_no, row=row, member=member, today=today
        ),
    )


@login_required
@require_GET
def loan_statement(request, pk, loan_pk):
    require_permission(request.user, m.LoanAccount, "view")
    member = get_object_or_404(district_records(request.user, m.Member), pk=pk)
    loan = get_object_or_404(report_loans(request.user), pk=loan_pk, member=member)
    today = timezone.localdate()
    can_view_repayments = request.user.has_perm("members.view_loanrepayment")
    postings = (
        list(
            loan.postings.filter(posted_on__lte=today)
            .select_related("posted_by", "receipt_allocation__receipt")
            .order_by("posted_on", "pk")
        )
        if can_view_repayments
        else []
    )
    for posting in postings:
        amount = posting.principal + posting.interest + posting.charges
        posting.cash_received = (
            amount
            if posting.kind == "repayment"
            else -amount if posting.kind == "reversal" else None
        )
    return render(
        request,
        "reports/member_loan_statement.html",
        sheet_context(
            request,
            title=str(loan),
            member=member,
            loan=loan,
            today=today,
            progress=loan_progress(loan, today),
            paid=repayment_totals(postings),
            **paginated(request, postings),
        ),
    )
