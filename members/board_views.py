from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError
from django.db.models import Count, Exists, OuterRef
from django.shortcuts import get_object_or_404, redirect, render

from .board_forms import BoardApprovalForm, BoardApprovalFilterForm
from .board_models import BoardApproval
from .permissions import accessible_members, require_permission
from .views import paginated


def apply_board_decision(request, form, filters):
    """The dashboard and existing entry URL share the same approval service."""
    if request.method != "POST":
        return None
    require_permission(request.user, BoardApproval, "add")
    if not filters.is_valid() or not form.is_valid():
        return None
    data = form.cleaned_data
    try:
        batch = BoardApproval.record(
            actor=request.user,
            board_approval_date=data["board_approval_date"],
            board_reference_number=data["board_reference_number"],
            remarks=data["remarks"],
            approve_all=data["approve_all"],
            member_ids=list(data["members"].values_list("pk", flat=True)),
            filters=request.GET,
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
            f"{batch.total_members} applicants approved and activated; Board admission dates recorded.",
        )
        return redirect(
            "board_approval_list"
            if request.user.has_perm("members.view_boardapproval")
            else "board_approval_create"
        )
    return None


def visible_batches(actor):
    require_permission(actor, BoardApproval, "view")
    return BoardApproval.objects.annotate(visible_member_count=Count("items")).order_by(
        "-board_approval_date", "-pk"
    )


@login_required
def board_approval_list(request):
    require_permission(request.user, BoardApproval, "view")
    batches = visible_batches(request.user).select_related("recorded_by")
    filters = BoardApprovalFilterForm(request.GET)
    can_record = request.user.has_perm("members.record_board_approval")
    if request.method == "POST":
        require_permission(request.user, BoardApproval, "add")
    form = (
        BoardApprovalForm(
            request.POST if request.method == "POST" else None,
            actor=request.user,
            filters=request.GET,
        )
        if can_record
        else None
    )
    if form is not None:
        response = apply_board_decision(request, form, filters)
        if response is not None:
            return response
    pending = filters.apply(BoardApproval.eligible_members(request.user, viewing=True))
    pending_page = Paginator(
        pending.select_related("district", "office_location", "school").order_by(
            "member_no", "pk"
        ),
        10,
    ).get_page(request.GET.get("pending_page"))
    pending_params = request.GET.copy()
    pending_params.pop("pending_page", None)
    return render(
        request,
        "board_approvals/list.html",
        {
            "section": "board_approvals",
            "title": "Board approvals",
            "filter_form": filters,
            "form": form,
            "can_record": can_record,
            "eligible_count": pending_page.paginator.count,
            "selected_ids": (
                {str(pk) for pk in form["members"].value() or []} if form else set()
            ),
            "pending_count": pending_page.paginator.count,
            "pending_members": pending_page,
            "pending_query": pending_params.urlencode(),
            "filter_query": request.GET.urlencode(),
            **paginated(request, batches),
        },
    )


@login_required
def board_approval_create(request):
    require_permission(request.user, BoardApproval, "add")
    filters = BoardApprovalFilterForm(request.GET)
    form = BoardApprovalForm(
        request.POST if request.method == "POST" else None,
        actor=request.user,
        filters=request.GET,
    )
    eligible = form.fields["members"].queryset.select_related(
        "district", "office_location", "lager", "school"
    )
    response = apply_board_decision(request, form, filters)
    if response is not None:
        return response
    selected = {str(pk) for pk in form["members"].value() or []}
    return render(
        request,
        "board_approvals/form.html",
        {
            "section": "board_approvals",
            "title": "Record board approval",
            "form": form,
            "can_record": True,
            "eligible_count": form.fields["members"].queryset.count(),
            "filter_form": filters,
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
    items = batch.items.select_related("member").annotate(
        can_view_member=Exists(
            accessible_members(request.user).filter(pk=OuterRef("member_id"))
        )
    )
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
