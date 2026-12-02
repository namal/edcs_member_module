from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render

from .board_forms import BoardApprovalForm
from .board_models import BoardApproval
from .permissions import accessible_members, require_permission
from .views import paginated


def visible_batches(actor):
    if actor.is_superuser:
        return BoardApproval.objects.annotate(
            visible_member_count=Count("items")
        ).order_by("-board_approval_date", "-pk")
    return (
        BoardApproval.objects.filter(items__member__in=accessible_members(actor))
        .annotate(visible_member_count=Count("items"))
        .order_by("-board_approval_date", "-pk")
    )


@login_required
def board_approval_list(request):
    require_permission(request.user, BoardApproval, "view")
    batches = visible_batches(request.user).select_related("recorded_by")
    return render(
        request,
        "board_approvals/list.html",
        {
            "section": "board_approvals",
            "title": "Board approvals",
            **paginated(request, batches),
        },
    )


@login_required
def board_approval_create(request):
    require_permission(request.user, BoardApproval, "add")
    form = BoardApprovalForm(
        request.POST if request.method == "POST" else None, actor=request.user
    )
    eligible = form.fields["members"].queryset.select_related(
        "district", "office_location", "lager"
    )
    query = request.GET.get("q", "").strip()
    if query:
        eligible = eligible.filter(
            Q(member_no__icontains=query) | Q(full_name__icontains=query)
        )
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            batch = BoardApproval.record(
                actor=request.user,
                board_approval_date=data["board_approval_date"],
                board_reference_number=data["board_reference_number"],
                remarks=data["remarks"],
                approve_all=data["approve_all"],
                member_ids=list(data["members"].values_list("pk", flat=True)),
            )
        except ValidationError as error:
            form.add_error(None, " ".join(error.messages))
        except IntegrityError:
            form.add_error(
                None, "A selected member was already admitted. Refresh and try again."
            )
        else:
            messages.success(
                request,
                f"Board admission date recorded for {batch.total_members} members.",
            )
            if request.user.has_perm("members.view_boardapproval"):
                return redirect("board_approval_detail", pk=batch.pk)
            return redirect("board_approval_create")
    selected = {str(pk) for pk in form["members"].value() or []}
    return render(
        request,
        "board_approvals/form.html",
        {
            "section": "board_approvals",
            "title": "Record board approval",
            "form": form,
            "eligible_count": form.fields["members"].queryset.count(),
            "query": query,
            "selected_ids": selected,
            **paginated(request, eligible),
        },
    )


@login_required
def board_approval_detail(request, pk):
    require_permission(request.user, BoardApproval, "view")
    batch = get_object_or_404(
        visible_batches(request.user).select_related("recorded_by"), pk=pk
    )
    items = batch.items.filter(
        member__in=accessible_members(request.user)
    ).select_related("member")
    return render(
        request,
        "board_approvals/detail.html",
        {
            "section": "board_approvals",
            "title": "Board approval",
            "batch": batch,
            **paginated(request, items.order_by("member__member_no")),
        },
    )
