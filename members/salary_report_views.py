from urllib.parse import urlencode
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError, PermissionDenied
from django.db import IntegrityError
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST
from . import salary_report_services as service
from .salary_report_models import SalaryDeductionType, MemberSalaryDeduction
from .salary_report_forms import (
    SalaryReportFilterForm,
    FinaliseSalaryReportForm,
    SalarySubmissionForm,
    SalaryDeductionTypeForm,
    MemberSalaryDeductionForm,
)
from .loan_access import loan_members
from .loan_views import error_text
from .views import paginated


def page(request, template, **context):
    return render(
        request, "reports/" + template, {"section": "salary_deductions", **context}
    )


def list_permission(actor):
    if not any(
        actor.has_perm("members." + code)
        for code in (
            "view_salarydeductionreport",
            "finalise_salarydeductionreport",
            "submit_salarydeductionreport",
        )
    ):
        raise PermissionDenied


@login_required
def salary_deduction_report_list(request):
    list_permission(request.user)
    reports = service.visible_reports(request.user).select_related(
        "zonal_office", "generated_by"
    )
    return page(
        request,
        "salary_list.html",
        title="Monthly Salary Deduction Report",
        **paginated(request, reports),
    )


@login_required
def salary_deduction_report_create(request):
    service.permission(request.user, "add_salarydeductionreport")
    initial = {
        key: request.GET[key]
        for key in ("year", "month", "district", "department", "member")
        if request.GET.get(key)
    }
    if request.GET.getlist("offices"):
        initial["offices"] = request.GET.getlist("offices")
    form = SalaryReportFilterForm(
        request.POST if request.method == "POST" else None,
        actor=request.user,
        initial=initial,
    )
    if request.method == "POST" and form.is_valid():
        try:
            reports = service.generate_reports(request.user, **form.report_values())
        except ValidationError as error:
            form.add_error(None, error_text(error))
        except IntegrityError:
            form.add_error(
                None,
                "This generation request is already recorded. Review its existing report history.",
            )
        else:
            messages.success(
                request,
                f"{len(reports)} zonal deduction preview(s) prepared. Review the breakdown before finalising.",
            )
            if len(reports) == 1:
                return redirect("salary_deduction_report_detail", pk=reports[0].pk)
            return page(
                request,
                "salary_generated.html",
                title="Zonal deduction previews",
                reports=reports,
            )
    return page(
        request,
        "salary_generate.html",
        title="Generate Monthly Salary Deduction Report",
        form=form,
    )


@login_required
def salary_deduction_report_detail(request, pk):
    service.read_permission(request.user)
    report = get_object_or_404(
        service.visible_reports(request.user).select_related(
            "zonal_office", "generated_by", "finalised_by"
        ),
        pk=pk,
    )
    form = FinaliseSalaryReportForm(
        initial={"review_signature": report.source_signature}
    )
    submission_form = SalarySubmissionForm()
    regenerate_values = {
        key: value
        for key, value in report.criteria.items()
        if key in ("district", "department", "member") and value
    }
    regenerate_values.update(
        year=report.month.year,
        month=report.month.month,
        offices=[report.zonal_office_id],
    )
    return page(
        request,
        "salary_detail.html",
        title=report.reference,
        report=report,
        lines=report.lines.all(),
        form=form,
        submission_form=submission_form,
        regenerate_query=urlencode(regenerate_values, doseq=True),
        submissions=report.submissions.select_related("created_by"),
    )


@login_required
@require_POST
def salary_deduction_report_finalise(request, pk):
    service.permission(request.user, "finalise_salarydeductionreport")
    get_object_or_404(service.visible_reports(request.user), pk=pk)
    form = FinaliseSalaryReportForm(request.POST)
    if form.is_valid():
        try:
            service.finalise_report(
                request.user,
                pk,
                form.cleaned_data["review_signature"],
                checked_by=form.cleaned_data["checked_by"],
                authorised_by=form.cleaned_data["authorised_by"],
            )
        except ValidationError as error:
            messages.error(request, error_text(error))
        except IntegrityError:
            messages.error(
                request,
                "A member or deduction already belongs to a finalised sheet. Generate an updated preview.",
            )
        else:
            messages.success(
                request,
                "Report finalised. Original member-wise amounts are retained; no financial transactions were created.",
            )
    else:
        messages.error(
            request,
            "Review the deduction breakdown and confirm the Computer Numbers before finalising.",
        )
    return redirect("salary_deduction_report_detail", pk=pk)


@login_required
def salary_deduction_report_export(request, pk, kind):
    service.read_permission(request.user)
    report = get_object_or_404(service.visible_reports(request.user), pk=pk)
    from .salary_report_exports import context, report_pdf, report_excel, report_csv

    if kind == "preview":
        return render(request, "reports/salary_official.html", context(report))
    if kind == "pdf":
        payload, mime = report_pdf(report), "application/pdf"
    elif kind == "xlsx":
        payload, mime = (
            report_excel(report),
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
    elif kind == "csv":
        payload, mime = report_csv(report), "text/csv; charset=utf-8"
    else:
        raise PermissionDenied
    response = HttpResponse(payload, content_type=mime)
    response["Content-Disposition"] = (
        f'attachment; filename="{report.reference}.{kind}"'
    )
    return response


@login_required
@require_POST
def salary_deduction_report_submit(request, pk):
    service.permission(request.user, "submit_salarydeductionreport")
    get_object_or_404(service.visible_reports(request.user), pk=pk)
    form = SalarySubmissionForm(request.POST)
    if form.is_valid():
        try:
            result = service.submit_report(
                request.user,
                pk,
                method=form.cleaned_data["method"],
                operation_key=form.cleaned_data["operation_key"],
            )
        except ValidationError as error:
            messages.error(request, error_text(error))
        else:
            messages.success(
                request,
                (
                    "Email submission requested. Review delivery status below."
                    if result.method == "email"
                    else "Manual submission recorded."
                ),
            )
    else:
        messages.error(
            request, "Confirm the submission method and zonal sheet before submitting."
        )
    return redirect("salary_deduction_report_detail", pk=pk)


@login_required
def salary_deduction_report_edit(request, pk):
    raise PermissionDenied(
        "Salary report history is retained. Generate an updated preview before finalisation."
    )


@login_required
def salary_deduction_extra_list(request):
    service.permission(request.user, "manage_salarydeductions")
    return page(
        request,
        "salary_extras.html",
        title="Additional salary deductions",
        deductions=MemberSalaryDeduction.objects.filter(
            member__in=loan_members(request.user)
        ).select_related("member", "deduction_type"),
        types=SalaryDeductionType.objects.all(),
    )


@login_required
def salary_deduction_extra_form(request, pk=None):
    service.permission(request.user, "manage_salarydeductions")
    instance = (
        get_object_or_404(
            MemberSalaryDeduction.objects.filter(member__in=loan_members(request.user)),
            pk=pk,
        )
        if pk is not None
        else None
    )
    form = MemberSalaryDeductionForm(
        request.POST if request.method == "POST" else None,
        actor=request.user,
        instance=instance,
    )
    if request.method == "POST" and form.is_valid():
        try:
            service.save_additional(
                request.user, instance=instance, **form.cleaned_data
            )
        except ValidationError as error:
            form.add_error(None, error_text(error))
        else:
            messages.success(
                request,
                "Additional deduction saved. Finalised sheets retain their original amounts.",
            )
            return redirect("salary_deduction_extra_list")
    return page(
        request,
        "salary_extra_form.html",
        title="Additional salary deduction",
        form=form,
    )


@login_required
def salary_deduction_type_form(request, pk=None):
    service.permission(request.user, "manage_salarydeductions")
    instance = get_object_or_404(SalaryDeductionType, pk=pk) if pk is not None else None
    form = SalaryDeductionTypeForm(
        request.POST if request.method == "POST" else None, instance=instance
    )
    if request.method == "POST" and form.is_valid():
        try:
            service.save_deduction_type(
                request.user, instance=instance, **form.cleaned_data
            )
        except ValidationError as error:
            form.add_error(None, error_text(error))
        else:
            messages.success(request, "Deduction type saved.")
            return redirect("salary_deduction_extra_list")
    return page(
        request, "salary_extra_form.html", title="Salary deduction type", form=form
    )
