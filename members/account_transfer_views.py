import csv
from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import content_disposition_header
from django.views.decorators.http import require_GET, require_POST
from . import models as m, account_transfer_services as service
from .account_transfer_forms import TransferForm, PolicyForm, ApprovalLevels
from .contribution_services import member_loan_accounts, loan_account_label
from .permissions import district_records
from .views import paginated


def access(actor):
    if not any(
        actor.has_perm("members." + code)
        for code in (
            "view_accounttransfer",
            "add_accounttransfer",
            "change_accounttransfer",
            "submit_accounttransfer",
            "approve_accounttransfer",
            "reject_accounttransfer",
            "export_accounttransfer",
            "history_accounttransfer",
            "reverse_accounttransfer",
            "manage_accounttransferpolicy",
        )
    ):
        raise PermissionDenied


def page(request, template, **context):
    return render(
        request,
        "account_transfers/" + template,
        {
            "section": "account_transfers",
            "title": "Account-to-Account Transfer",
            **context,
        },
    )


@login_required
def transfer_list(request, history=False):
    access(request.user)
    if history:
        service.permission(request.user, "history_accounttransfer")
    rows = service.visible(request.user).select_related(
        "member",
        "ledger",
        "from_account",
        "to_account",
        "to_loan",
        "requested_by",
        "approved_by",
    )
    if history:
        rows = rows.exclude(status__in=("draft", "pending", "approved"))
    query = request.GET.get("q", "").strip()
    if query:
        rows = rows.filter(
            Q(reference__icontains=query)
            | Q(snapshot__member_no__icontains=query)
            | Q(snapshot__member_name__icontains=query)
            | Q(snapshot__ledger_number__icontains=query)
        )
    status = request.GET.get("status", "")
    if status in m.AccountTransfer.Status.values:
        rows = rows.filter(status=status)
    for name, lookup in (
        ("date_from", "transfer_date__gte"),
        ("date_to", "transfer_date__lte"),
    ):
        if request.GET.get(name):
            try:
                day = forms.DateField().clean(request.GET[name])
            except ValidationError:
                return HttpResponse("Choose valid date filters.", status=400)
            rows = rows.filter(**{lookup: day})
    if request.GET.get("export") == "csv":
        service.permission(request.user, "export_accounttransfer")
        response = HttpResponse(content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = 'attachment; filename="account-transfers.csv"'
        response.write("\ufeff")
        writer = csv.writer(response)
        writer.writerow(
            [
                "Transfer Reference",
                "Transfer Date",
                "Member Number",
                "Member Name",
                "Ledger Number",
                "From Account",
                "To Account",
                "Transfer Amount",
                "Transfer Reason",
                "Requested By",
                "Approved By",
                "Approval Date",
                "Transfer Status",
            ]
        )
        for obj in rows:
            values = [
                obj.reference,
                obj.transfer_date,
                obj.snapshot.get("member_no"),
                obj.snapshot.get("member_name"),
                obj.snapshot.get("ledger_number"),
                obj.snapshot.get("from_name"),
                obj.snapshot.get("to_name"),
                obj.amount,
                obj.reason,
                obj.requested_by.username,
                obj.approved_by.username if obj.approved_by_id else "",
                obj.approved_at or "",
                obj.get_status_display(),
            ]
            writer.writerow(
                [
                    (
                        "'" + v
                        if isinstance(v, str)
                        and v.lstrip().startswith(("=", "+", "-", "@"))
                        else v
                    )
                    for v in values
                ]
            )
        return response
    return page(
        request,
        "list.html",
        history=history,
        statuses=m.AccountTransfer.Status.choices,
        **paginated(request, rows),
    )


@login_required
def transfer_form(request, pk=None):
    service.permission(
        request.user,
        "change_accounttransfer" if pk is not None else "add_accounttransfer",
    )
    obj = (
        get_object_or_404(service.visible(request.user), pk=pk)
        if pk is not None
        else None
    )
    if obj and obj.status != "draft":
        raise PermissionDenied("Only draft transfers can be edited.")
    initial = (
        {
            "member": obj.member_id,
            "transfer_date": obj.transfer_date,
            "from_account": obj.from_account_id,
            "to_target": (
                f"loan:{obj.to_loan_id}"
                if obj.to_loan_id
                else f"deposit:{obj.to_account_id}"
            ),
            "amount": obj.amount,
            "reason": obj.reason,
            "remarks": obj.remarks,
            "initiated_by_edcs": obj.initiated_by_edcs,
            "authorization_reference": obj.authorization_reference,
            "operation_key": obj.operation_key,
        }
        if obj
        else {"member": request.GET.get("member", "")}
    )
    form = TransferForm(
        request.POST if request.method == "POST" else None,
        request.FILES if request.method == "POST" else None,
        user=request.user,
        initial=initial,
    )
    if request.method == "POST" and form.is_valid():
        try:
            obj = service.save_draft(
                request.user,
                pk=pk,
                operation_key=form.cleaned_data["operation_key"],
                document=form.cleaned_data.get("supporting_document"),
                **form.service_values(),
            )
        except (ValidationError, IntegrityError) as error:
            form.add_error(
                None,
                (
                    error
                    if isinstance(error, ValidationError)
                    else "The transfer conflicts with an existing record. Refresh and review it."
                ),
            )
        else:
            return redirect("account_transfer_detail", pk=obj.pk)
    return page(
        request, "form.html", form=form, transfer=obj, today=timezone.localdate()
    )


@login_required
def transfer_detail(request, pk):
    access(request.user)
    obj = get_object_or_404(
        service.visible(request.user).select_related(
            "member",
            "ledger",
            "from_account",
            "to_account",
            "to_loan",
            "requested_by",
            "approved_by",
            "loan_repayment",
            "loan_reversal",
        ),
        pk=pk,
    )
    display = obj.snapshot
    if obj.status == "pending":
        try:
            display = service.review(request.user, obj)
        except (ValidationError, PermissionDenied):
            pass
    return page(
        request,
        "detail.html",
        transfer=obj,
        display=display,
        today=timezone.localdate(),
        events=obj.events.select_related("actor"),
        documents=obj.documents.all(),
    )


@login_required
@require_POST
def transfer_action(request, pk):
    access(request.user)
    get_object_or_404(service.visible(request.user), pk=pk)
    action = request.POST.get("action", "")
    try:
        if action == "submit":
            service.submit(request.user, pk)
        elif action in ("approve", "reject"):
            service.decide(
                request.user,
                pk,
                reject=action == "reject",
                reason=request.POST.get("reason", ""),
                authorization_verified=request.POST.get("authorization_verified")
                == "on",
                review_hash=(
                    request.POST.get("review_hash", "") if action == "approve" else None
                ),
            )
        elif action == "reverse":
            service.request_reversal(
                request.user,
                pk,
                day=request.POST.get("day"),
                reason=request.POST.get("reason", ""),
            )
        elif action in ("approve_reversal", "reject_reversal"):
            service.decide_reversal(
                request.user,
                pk,
                reject=action == "reject_reversal",
                reason=request.POST.get("reason", ""),
            )
        else:
            raise ValidationError("Choose a valid transfer action.")
    except (ValidationError, IntegrityError) as error:
        messages.error(
            request,
            (
                "; ".join(error.messages)
                if isinstance(error, ValidationError)
                else "A posting conflict occurred; no partial transfer was posted."
            ),
        )
    else:
        messages.success(
            request, "Transfer action completed and recorded in the audit trail."
        )
    return redirect("account_transfer_detail", pk=pk)


@login_required
@require_GET
def account_choices(request):
    access(request.user)
    pk = request.GET.get("member", "")
    member = (
        get_object_or_404(district_records(request.user, m.Member), pk=pk)
        if pk.isdigit()
        else None
    )
    if member is None:
        return JsonResponse({"error": "Select a member."}, status=400)
    try:
        from .financial_eligibility import require_active_member

        require_active_member(member)
        day = service._day(request.GET.get("date", timezone.localdate()))
        sources = []
        destinations = []
        for account in service.accounts(member):
            try:
                policy = service._eligible(account, source=True)
                balance, available = service.available_balance(
                    member, account, day, policy["minimum"]
                )
                sources.append(
                    dict(
                        id=account.pk,
                        label=str(account),
                        balance=str(balance),
                        available=str(available),
                    )
                )
            except ValidationError:
                pass
            try:
                service._eligible(account)
            except ValidationError:
                continue
            if account.account_type.kind == "deposit":
                destinations.append(
                    dict(value=f"deposit:{account.pk}", label=str(account))
                )
        loans = [
            dict(
                value=f"loan:{loan.pk}",
                label=loan_account_label(loan),
                outstanding=str(loan.outstanding_total),
            )
            for loan in member_loan_accounts(request.user, member)
        ]
        data = dict(
            member_no=member.member_no,
            ledger=member.ledgers.get(status="active").reference,
            sources=sources,
            destinations=destinations + loans,
        )
    except ValidationError as error:
        return JsonResponse({"error": " ".join(error.messages)}, status=400)
    response = JsonResponse(data)
    response["Cache-Control"] = "no-store"
    return response


@login_required
@require_GET
def transfer_preview(request):
    access(request.user)
    form = TransferForm(request.GET, user=request.user)
    # Only financial fields are required by this read-only preview.
    form.fields["reason"].required = False
    form.fields["operation_key"].required = False
    if not form.is_valid():
        return JsonResponse(
            {
                "error": "; ".join(
                    str(err) for errs in form.errors.values() for err in errs
                )
            },
            status=400,
        )
    try:
        data = service.preview(request.user, **form.service_values())
    except ValidationError as error:
        return JsonResponse({"error": " ".join(error.messages)}, status=400)
    response = JsonResponse(data)
    response["Cache-Control"] = "no-store"
    return response


@login_required
@require_GET
def document_download(request, pk):
    access(request.user)
    obj = get_object_or_404(
        m.AccountTransferDocument, pk=pk, transfer__in=service.visible(request.user)
    )
    response = HttpResponse(bytes(obj.content), content_type=obj.content_type)
    response["Content-Disposition"] = content_disposition_header(True, obj.filename)
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    return response


@login_required
def transfer_settings(request):
    service.permission(request.user, "manage_accounttransferpolicy")
    selected = request.GET.get("account", "")
    policy = (
        m.AccountTransferPolicy.objects.filter(
            account_id=selected,
            account__in=district_records(request.user, m.PaymentType),
        ).first()
        if selected.isdigit()
        else None
    )
    initial = (
        {
            "account": policy.account_id,
            **{
                key: getattr(policy, key)
                for key in (
                    "allow_source",
                    "allow_destination",
                    "frozen",
                    "minimum_balance",
                    "allow_edcs_recovery",
                    "require_documents",
                )
            },
        }
        if policy
        else {}
    )
    form = PolicyForm(
        (
            request.POST
            if request.method == "POST" and request.POST.get("action") == "policy"
            else None
        ),
        initial=initial,
        user=request.user,
    )
    hierarchy = m.ApprovalHierarchy.objects.filter(
        module="accounttransfer", action="change", is_active=True
    ).first()
    levels = ApprovalLevels(
        (
            request.POST
            if request.method == "POST" and request.POST.get("action") == "levels"
            else None
        ),
        prefix="levels",
        initial=(
            [
                dict(
                    position=level.position,
                    name=level.name,
                    approvers=list(level.approvers.values_list("pk", flat=True)),
                    allow_rejection=level.allow_rejection,
                )
                for level in hierarchy.levels.order_by("position")
            ]
            if hierarchy
            else []
        ),
    )
    if request.method == "POST":
        try:
            if request.POST.get("action") == "policy" and form.is_valid():
                data = form.cleaned_data.copy()
                account = data.pop("account")
                service.save_policy(request.user, account, **data)
                messages.success(request, "Account transfer policy saved.")
                return redirect("account_transfer_settings")
            if request.POST.get("action") == "levels" and levels.is_valid():
                active = [
                    item
                    for item in levels.cleaned_data
                    if item and not item.get("DELETE")
                ]
                if not active:
                    raise ValidationError(
                        "Configure at least one approval level; independent approval is always required."
                    )
                with transaction.atomic(), service.writing(request.user):
                    hierarchy = hierarchy or m.ApprovalHierarchy(
                        module="accounttransfer",
                        action="change",
                        name="Account transfer approval",
                        is_active=True,
                    )
                    hierarchy.version += 1
                    hierarchy.save()
                    hierarchy.levels.all().delete()
                    for position, item in enumerate(
                        sorted(active, key=lambda item: item["position"]), 1
                    ):
                        level = m.ApprovalLevel.objects.create(
                            hierarchy=hierarchy,
                            position=position,
                            name=item["name"],
                            allow_rejection=item["allow_rejection"],
                            allow_self_approval=False,
                        )
                        level.approvers.set(item["approvers"])
                    from .approval_services import audit

                    audit(
                        request.user,
                        hierarchy,
                        "hierarchy_updated",
                        reason="Account transfer approval levels configured",
                    )
                messages.success(
                    request,
                    "Approval levels saved. Pending requests retain their snapshotted approvers.",
                )
                return redirect("account_transfer_settings")
        except ValidationError as error:
            messages.error(request, " ".join(error.messages))
    return page(
        request,
        "settings.html",
        form=form,
        levels=levels,
        policies=m.AccountTransferPolicy.objects.filter(
            account__in=district_records(request.user, m.PaymentType)
        ).select_related("account"),
    )
