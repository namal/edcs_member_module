import csv
from uuid import uuid4
from decimal import Decimal
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError, PermissionDenied
from django.db import IntegrityError
from django.db.models import Q, F, Exists, OuterRef, Prefetch
from django.http import JsonResponse, HttpResponse
from django.shortcuts import render, redirect, get_object_or_404
from django.views.decorators.http import require_POST, require_GET
from django.utils import timezone
from .currency import format_currency
from .loan_models import (
    LoanMaster,
    LoanAccount,
    LoanRepayment,
    LoanDeductionBatch,
    LoanInstalment,
    LoanAllocation,
)
from .loan_forms import (
    LoanMasterForm,
    LoanAccountForm,
    LoanOpeningForm,
    LoanUploadForm,
    DeductionForm,
    LoanActionForm,
    LoanDepartmentForm,
    LoanFinanceForm,
)
from . import loan_services as service
from . import loan_import
from .loan_access import loan_zonal_offices, deduction_batches
from .views import paginated


def error_text(error):
    return (
        "; ".join(
            f'{key}: {", ".join(values)}' for key, values in error.message_dict.items()
        )
        if hasattr(error, "message_dict")
        else " ".join(error.messages)
    )


def page(request, template, **context):
    return render(request, "loans/" + template, {"section": "loans", **context})


@login_required
def loan_master_list(request):
    service.permission(request.user, "view_loanmaster")
    return page(
        request,
        "masters.html",
        section="loan_masters",
        products=LoanMaster.objects.all(),
        title="Loan Master",
    )


@login_required
def loan_master_form(request, pk=None):
    service.permission(
        request.user, "change_loanmaster" if pk is not None else "add_loanmaster"
    )
    instance = get_object_or_404(LoanMaster, pk=pk) if pk is not None else None
    form = LoanMasterForm(request.POST or None, instance=instance)
    if request.method == "POST" and form.is_valid():
        from .ledger_tracking import ledger_actor

        token = ledger_actor.set(request.user)
        try:
            form.save()
        finally:
            ledger_actor.reset(token)
        messages.success(
            request,
            "Loan Master saved. Existing loan terms remain recorded in their own accounts.",
        )
        if request.user.has_perm("members.view_loanmaster"):
            return redirect("loan_master_list")
        if pk is not None:
            return redirect("loan_master_edit", pk=pk)
        return redirect("loan_master_create")
    return page(
        request,
        "form.html",
        section="loan_masters",
        title="Edit Loan Master" if pk is not None else "Create Loan Master",
        form=form,
    )


@login_required
def loan_account_list(request, report_section="loans"):
    if not any(
        request.user.has_perm("members." + code)
        for code in (
            "view_loanaccount",
            "approve_loanaccount",
            "disburse_loanaccount",
            "reschedule_loanaccount",
        )
    ):
        raise PermissionDenied
    loans = service.visible_loans(request.user).select_related("member", "product")
    if query := request.GET.get("q", "").strip():
        loans = loans.filter(
            Q(reference__icontains=query)
            | Q(account_number__icontains=query)
            | Q(product_snapshot__name__icontains=query)
            | Q(member__full_name__icontains=query)
            | Q(member__member_no__icontains=query)
            | Q(existing_reference__icontains=query)
        )
    status = request.GET.get("status", "")
    if status == "overdue":
        unpaid = LoanInstalment.objects.filter(
            loan_id=OuterRef("pk"), is_current=True, due_date__lt=timezone.localdate()
        ).filter(
            Q(principal__gt=F("principal_received"))
            | Q(interest__gt=F("interest_received") + F("interest_waived"))
            | Q(charges__gt=F("charges_received"))
        )
        loans = (
            loans.filter(status__in=["active", "overdue"])
            .annotate(has_overdue=Exists(unpaid))
            .filter(has_overdue=True)
        )
    elif status in dict(LoanAccount.Status.choices):
        loans = loans.filter(status=status)
    if office := request.GET.get("zonal_office", ""):
        if office.isdigit():
            loans = loans.filter(member__office_location_id=office)
        else:
            loans = loans.none()
    return page(
        request,
        "accounts.html",
        title="Loan Reports" if report_section == "loan_reports" else "Loan Management",
        section=report_section,
        loans=paginated(request, loans),
        statuses=LoanAccount.Status.choices,
        offices=loan_zonal_offices(request.user),
    )


@login_required
def loan_account_create(request):
    service.permission(request.user, "add_loanaccount")
    initial = {"rate_frequency": "annual"}
    if request.GET.get("product", "").isdigit():
        initial["loan_name"] = request.GET["product"]
    if request.GET.get("member", "").isdigit():
        initial["member"] = request.GET["member"]
    form = LoanDepartmentForm(request.POST or None, actor=request.user, initial=initial)
    if request.method == "POST" and form.is_valid():
        try:
            loan = service.record_department_loan(request.user, **form.cleaned_data)
        except ValidationError as error:
            form.add_error(None, error_text(error))
        except IntegrityError:
            form.add_error(
                None, "This loan account number or request is already recorded."
            )
        else:
            messages.success(
                request,
                "Loan recorded. Finance can retrieve these details directly from Loan Management.",
            )
            return redirect("loan_account_detail", pk=loan.pk)
    return page(
        request,
        "form.html",
        title="Loan Details",
        form=form,
        department=True,
        products=list(form.fields["loan_name"].queryset.values("id", "interest_rate")),
    )


@login_required
@require_GET
def loan_finance(request):
    service.permission(request.user, "view_loanaccount")
    params = request.GET.copy()
    if not params.get("month"):
        params["month"] = timezone.localdate().strftime("%Y-%m")
    form = LoanFinanceForm(params, actor=request.user)
    data = None
    if form.is_valid():
        from .loan_finance import finance_data

        data = finance_data(request.user, **form.cleaned_data)
    if request.GET.get("format") == "json":
        if data is None:
            return JsonResponse({"errors": form.errors.get_json_data()}, status=400)
        return JsonResponse(data)
    return page(
        request,
        "finance.html",
        section="loan_finance",
        title="Finance Loan Information",
        form=form,
        data=data,
    )


def require_loan_record_permission(actor):
    if not any(
        actor.has_perm("members." + code)
        for code in (
            "view_loanaccount",
            "change_loanaccount",
            "add_loanaccount",
            "add_loanmigrationbatch",
            "view_loanrepayment",
            "add_loanrepayment",
            "approve_loanaccount",
            "disburse_loanaccount",
            "reschedule_loanaccount",
        )
    ):
        raise PermissionDenied


@login_required
def loan_account_detail(request, pk):
    require_loan_record_permission(request.user)
    loan = get_object_or_404(
        service.visible_loans(request.user).select_related(
            "member", "product", "ledger", "approved_by"
        ),
        pk=pk,
    )
    current = list(
        loan.instalments.filter(is_current=True).prefetch_related(
            Prefetch(
                "allocations",
                queryset=LoanAllocation.objects.filter(is_current=True).select_related(
                    "posting"
                ),
                to_attr="current_allocations",
            )
        )
    )
    history = loan.instalments.filter(is_current=False).prefetch_related(
        Prefetch(
            "allocations",
            queryset=LoanAllocation.objects.filter(is_current=True).select_related(
                "posting"
            ),
            to_attr="current_allocations",
        )
    )
    today = timezone.localdate()
    return page(
        request,
        "detail.html" if loan.department_record else "legacy_detail.html",
        title=str(loan),
        loan=loan,
        schedule=current,
        old_schedule=history,
        postings=(
            loan.postings.select_related("receipt_allocation__receipt")
            if request.user.has_perm("members.view_loanrepayment")
            else []
        ),
        decisions=loan.decisions.select_related("actor"),
        amendments=loan.amendments.all(),
        today=today,
        disbursement_latest=min(today, loan.first_repayment_date),
        operation_key=uuid4(),
        draft_calculation=(
            service._schedule(loan)
            if loan.status in ("draft", "pending", "approved")
            else None
        ),
    )


@login_required
@require_GET
def loan_repayment_preview(request, pk):
    service.permission(request.user, "add_loanrepayment")
    get_object_or_404(service.visible_loans(request.user), pk=pk)
    try:
        if request.GET.get("action", "repay") not in ("repay", "settle"):
            raise ValidationError("Choose a valid repayment action.")
        result = service.preview_repayment(
            request.user,
            pk,
            amount=request.GET.get("amount"),
            received_on=request.GET.get("day"),
            settle=request.GET.get("action") == "settle",
        )
    except ValidationError as error:
        response = JsonResponse({"error": error_text(error)}, status=400)
    else:
        response = JsonResponse(result)
    response["Cache-Control"] = "no-store"
    return response


@login_required
@require_POST
def loan_action(request, pk):
    require_loan_record_permission(request.user)
    get_object_or_404(service.visible_loans(request.user), pk=pk)
    form = LoanActionForm(request.POST)
    if form.is_valid():
        d = form.cleaned_data
        action = d["action"]
        try:
            if action in ("enable", "disable"):
                service.set_loan_active(
                    request.user, pk, action == "enable", d["reason"]
                )
            elif action == "submit":
                service.submit_loan(request.user, pk)
            elif action in ("approve", "reject"):
                service.approve_loan(
                    request.user,
                    pk,
                    d["day"],
                    reject=action == "reject",
                    reason=d["reason"],
                )
            elif action == "disburse":
                service.disburse_loan(
                    request.user,
                    pk,
                    d["day"],
                    operation_key=d["operation_key"],
                    reference=d["reference"],
                )
            elif action in ("repay", "settle"):
                service.post_repayment(
                    request.user,
                    pk,
                    amount=d["amount"],
                    received_on=d["day"],
                    operation_key=d["operation_key"],
                    confirmed=d["confirmed"],
                    reference=d["reference"],
                    remarks=d["reason"],
                    settle=action == "settle",
                )
            elif action == "recover":
                service.add_recovery(
                    request.user,
                    pk,
                    d["amount"],
                    d["day"],
                    d["reason"],
                    operation_key=d["operation_key"],
                )
            elif action == "amend":
                service.propose_amendment(
                    request.user,
                    pk,
                    d["period_months"],
                    d["interest_rate"],
                    d["day"],
                    d["reason"],
                )
            elif action in ("approve_amendment", "reject_amendment"):
                service.approve_amendment(
                    request.user,
                    pk,
                    d["amendment_id"],
                    reject=action == "reject_amendment",
                    reason=d["reason"],
                )
            elif action == "edit":
                values = dict(
                    amount=d["amount"],
                    period_months=d["period_months"],
                    first_repayment_date=d["day"],
                    notes=d["reason"],
                )
                if d.get("interest_rate") is not None:
                    values["interest_rate"] = d["interest_rate"]
                service.update_draft(request.user, pk, values)
            else:
                service.change_loan_status(request.user, pk, action, d["reason"])
        except ValidationError as error:
            messages.error(request, error_text(error))
        except IntegrityError:
            messages.error(
                request,
                "The operation conflicts with an existing loan posting. Refresh to see the current records.",
            )
        else:
            messages.success(
                request, "Loan action completed and recorded in the audit history."
            )
    else:
        messages.error(
            request,
            "; ".join(
                f'{key}: {", ".join(value)}' for key, value in form.errors.items()
            ),
        )
    return redirect("loan_account_detail", pk=pk)


@login_required
@require_GET
def loan_calculate(request):
    if not any(
        request.user.has_perm("members." + code)
        for code in (
            "view_loanmaster",
            "add_loanmaster",
            "change_loanmaster",
            "add_loanaccount",
            "add_loanmigrationbatch",
        )
    ):
        raise PermissionDenied
    from .loan_calculations import calculate_schedule
    from .approval_services import encode

    try:
        values = request.GET
        product = (
            get_object_or_404(LoanMaster, pk=values["product"])
            if values.get("product")
            else None
        )
        if product:
            rate = product.interest_rate
            if values.get("interest_rate") and Decimal(values["interest_rate"]) != rate:
                service.permission(request.user, "override_loanrate")
                rate = values["interest_rate"]
            result = calculate_schedule(
                values.get("amount", product.amount),
                values.get("period_months", product.period_months),
                rate,
                product.rate_frequency,
                product.calculation_method,
                product.repayment_structure,
            )
        else:
            if not any(
                request.user.has_perm("members." + code)
                for code in (
                    "add_loanmaster",
                    "change_loanmaster",
                    "add_loanmigrationbatch",
                )
            ):
                raise PermissionDenied
            result = calculate_schedule(
                values.get("amount"),
                values.get("period_months"),
                values.get("interest_rate"),
                values.get("rate_frequency", "annual"),
                values.get("calculation_method", "flat"),
                "equal_principal",
            )
    except (ValidationError, ValueError, TypeError, ArithmeticError) as error:
        return JsonResponse(
            {
                "error": (
                    error_text(error)
                    if isinstance(error, ValidationError)
                    else "Enter valid loan terms."
                )
            },
            status=400,
        )
    return JsonResponse(encode(result))


@login_required
def loan_migration_list(request):
    service.permission(request.user, "view_loanmigrationbatch")
    return page(
        request,
        "migrations.html",
        section="loan_migration",
        title="Existing Loan Migration",
        batches=loan_import.visible_batches(request.user),
    )


@login_required
def loan_migration_create(request):
    service.permission(request.user, "add_loanmigrationbatch")
    form = LoanOpeningForm(request.POST or None, actor=request.user)
    if request.method == "POST" and form.is_valid():
        try:
            loan = loan_import.create_from_values(request.user, form.cleaned_data)
        except ValidationError as error:
            form.add_error(None, error_text(error))
        except IntegrityError:
            form.add_error(
                None, "This existing loan reference or request is already recorded."
            )
        else:
            messages.success(
                request,
                "Verified opening balance recorded as a draft. Submit for approval to activate collection; no disbursement was created.",
            )
            return redirect("loan_account_detail", pk=loan.pk)
    return page(
        request,
        "form.html",
        section="loan_migration",
        title="Verified Existing Loan",
        form=form,
        migration=True,
    )


@login_required
def loan_migration_upload(request):
    service.permission(request.user, "add_loanmigrationbatch")
    form = LoanUploadForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        try:
            batch = loan_import.preview(request.user, form.cleaned_data["file"])
        except ValidationError as error:
            form.add_error(None, error_text(error))
        else:
            return redirect("loan_migration_detail", pk=batch.pk)
    return page(
        request,
        "form.html",
        section="loan_migration",
        title="Import Existing Loans",
        form=form,
        upload=True,
    )


@login_required
def loan_migration_detail(request, pk):
    if not request.user.has_perm("members.view_loanmigrationbatch"):
        service.permission(request.user, "add_loanmigrationbatch")
    batch = get_object_or_404(loan_import.visible_batches(request.user), pk=pk)
    if request.method == "POST":
        try:
            batch = loan_import.commit(
                request.user, pk, request.POST.get("verified") == "on"
            )
        except ValidationError as error:
            messages.error(request, error_text(error))
        except IntegrityError:
            messages.error(
                request,
                "An existing reference is already recorded; no rows were imported.",
            )
        else:
            messages.success(
                request,
                f"{batch.imported_count} opening balances submitted for loan approval. No disbursement or historical repayments were created.",
            )
        return redirect("loan_migration_detail", pk=batch.pk)
    return page(
        request,
        "migration_detail.html",
        section="loan_migration",
        title="Review Existing Loan Import",
        batch=batch,
    )


@login_required
def loan_migration_template(request):
    service.permission(request.user, "add_loanmigrationbatch")
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = (
        'attachment; filename="existing-loans-template.csv"'
    )
    csv.writer(response).writerow(loan_import.HEADERS)
    return response


@login_required
def loan_deduction_list(request):
    service.permission(request.user, "view_loandeductionbatch")
    batches = deduction_batches(request.user).select_related("zonal_office")
    return page(
        request,
        "deductions.html",
        section="loan_deductions",
        title="Monthly Loan Deductions",
        batches=batches,
    )


@login_required
def loan_deduction_create(request):
    service.permission(request.user, "add_loandeductionbatch")
    form = DeductionForm(request.POST or None, actor=request.user)
    if request.method == "POST" and form.is_valid():
        try:
            batch = service.generate_deductions(request.user, **form.cleaned_data)
        except ValidationError as error:
            form.add_error(None, error_text(error))
        else:
            messages.success(
                request,
                "Loan deduction instructions prepared. Loan balances and payment statuses have not changed.",
            )
            return redirect("loan_deduction_detail", pk=batch.pk)
    return page(
        request,
        "form.html",
        section="loan_deductions",
        title="Generate Monthly Loan Deductions",
        form=form,
    )


def csv_cell(value):
    value = str(value)
    return (
        "'" + value
        if value.startswith(("=", "+", "-", "@", "\t", "\r", "\n"))
        else value
    )


@login_required
def loan_deduction_detail(request, pk):
    if not request.user.has_perm("members.view_loandeductionbatch"):
        service.permission(request.user, "add_loandeductionbatch")
    batch = get_object_or_404(
        deduction_batches(request.user),
        pk=pk,
    )
    matrix = service.deduction_matrix(batch, request.user)
    if request.GET.get("export") in ("csv", "details"):
        response = HttpResponse(content_type="text/csv")
        response["Content-Disposition"] = (
            f'attachment; filename="loan-deductions-{batch.month:%Y-%m}-{batch.pk}.csv"'
        )
        writer = csv.writer(response)
        if request.GET["export"] == "details":
            writer.writerow(
                [
                    "Member number",
                    "Member name",
                    "Computer number",
                    "Ledger",
                    "Loan",
                    "Loan type",
                    "Instalment",
                    "Due date",
                    "Principal",
                    "Interest",
                    "Approved recoveries",
                    "Total deduction",
                    "Outstanding at generation",
                    "Remaining months at generation",
                ]
            )
            for member in matrix["rows"]:
                for line in member["details"]:
                    snap = line.payroll_snapshot
                    writer.writerow(
                        [
                            csv_cell(v)
                            for v in [
                                snap["member_no"],
                                snap["name"],
                                snap["computer_no"],
                                snap["ledger"],
                                snap["loan_reference"],
                                snap["product_name"],
                                line.instalment.number,
                                line.instalment.due_date,
                                format_currency(line.principal),
                                format_currency(line.interest),
                                format_currency(line.charges),
                                format_currency(line.total),
                                format_currency(snap["outstanding"]),
                                snap["remaining_months"],
                            ]
                        ]
                    )
        else:
            writer.writerow(
                [
                    "Member number",
                    "Member name",
                    "Computer number",
                    "Ledger",
                    *[name for pid, name in matrix["columns"]],
                    "Total",
                ]
            )
            for row in matrix["rows"]:
                writer.writerow(
                    [
                        csv_cell(v)
                        for v in [
                            row["snapshot"]["member_no"],
                            row["snapshot"]["name"],
                            row["snapshot"]["computer_no"],
                            row["snapshot"]["ledger"],
                            *[format_currency(value) for value in row["cells"]],
                            format_currency(row["total"]),
                        ]
                    ]
                )
            writer.writerow(
                [
                    "Total",
                    "",
                    "",
                    "",
                    *[format_currency(value) for value in matrix["totals"]],
                    format_currency(matrix["total"]),
                ]
            )
        return response
    return page(
        request,
        "deduction_detail.html",
        section="loan_deductions",
        title="Loan Deduction Sheet",
        batch=batch,
        **matrix,
    )


@login_required
def loan_repayment_list(request):
    service.permission(request.user, "view_loanrepayment")
    postings = LoanRepayment.objects.filter(
        loan__in=service.visible_loans(request.user)
    ).select_related("loan__member", "posted_by")
    return page(
        request,
        "receipts.html",
        section="loan_receipts",
        title="Loan Financial Postings",
        postings=paginated(request, postings),
    )


@login_required
def loan_repayment_create(request):
    service.permission(request.user, "add_loanrepayment")
    return page(
        request,
        "accounts.html",
        title="Select a loan to record repayment",
        loans=paginated(
            request,
            service.visible_loans(request.user)
            .filter(is_active=True, status__in=["active", "overdue"])
            .select_related("member", "product"),
        ),
        statuses=[],
        offices=loan_zonal_offices(request.user),
    )


@login_required
def loan_account_edit(request, pk):
    service.permission(request.user, "change_loanaccount")
    return loan_account_detail(request, pk)


@login_required
def loan_history_readonly(request, pk):
    raise PermissionDenied(
        "Loan history is retained. Use approved loan actions and recorded financial corrections."
    )
