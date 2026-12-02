from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.http import HttpResponseGone
from django.shortcuts import get_object_or_404, render

from .access_views import superuser_required
from .approval_forms import DecisionForm
from .approval_models import ApprovalHierarchy, ApprovalRequest
from .approval_services import decision_rights, visible_requests

from .views import paginated


@superuser_required
def hierarchy_list(request):
    return HttpResponseGone(
        "Approval level configuration has been removed. Historical decisions remain in Audit Logs."
    )


@superuser_required
def hierarchy_form(request, pk=None):
    return HttpResponseGone(
        "Approval levels have been removed. Use the normal activity forms."
    )


@login_required
def request_list(request):
    rows = visible_requests(request.user).select_related("requested_by")
    status = request.GET.get("status", "")
    if status in ApprovalRequest.Status.values:
        rows = rows.filter(status=status)
    query = request.GET.get("q", "").strip()
    if query:
        rows = rows.filter(
            Q(reference__icontains=query)
            | Q(description__icontains=query)
            | Q(requester_name__icontains=query)
        )
    if request.GET.get("mine"):
        rows = rows.filter(requested_by=request.user)
    return render(
        request,
        "approvals/request_list.html",
        {
            "title": "Historical workflow approvals",
            "section": "approvals",
            "statuses": ApprovalRequest.Status.choices,
            "selected_status": status,
            **paginated(request, rows),
        },
    )


@login_required
def request_detail(request, pk):
    if request.method == "POST":
        return HttpResponseGone(
            "Workflow approvals are retired. Historical records are read-only."
        )
    record = get_object_or_404(
        visible_requests(request.user).select_related("hierarchy"), pk=pk
    )
    form = DecisionForm()
    form.fields["reason"].required = (
        request.user.is_superuser or record.module == "memberstatusrequest"
    )
    steps = []
    overridden = (
        record.status == "approved"
        and record.audit_events.filter(action="override_approve").exists()
    )
    for index, item in enumerate(record.steps):
        steps.append(
            {
                **item,
                "current": record.status == "pending" and index == record.current_step,
                "completed": index < record.current_step or record.status == "approved",
                "overridden": overridden and index >= record.current_step,
            }
        )
    return render(
        request,
        "approvals/request_detail.html",
        {
            "title": "Approval request",
            "section": "approvals",
            "record": record,
            "membership_request": (
                record.membership_request
                if record.module == "memberstatusrequest"
                else None
            ),
            "steps": steps,
            "rights": decision_rights(request.user, record),
            "can_open_result": record.status == "approved"
            and bool(record.result_url)
            and (
                request.user.is_superuser
                or record.requested_by_id == request.user.pk
                or record.module == "memberstatusrequest"
            ),
            "form": form,
            "events": record.audit_events.all(),
        },
    )


@superuser_required
def hierarchy_history(request, pk):
    hierarchy = get_object_or_404(ApprovalHierarchy, pk=pk)
    return render(
        request,
        "approvals/hierarchy_history.html",
        {
            "title": "Hierarchy configuration history",
            "section": "approval_hierarchies",
            "hierarchy": hierarchy,
            "events": hierarchy.audit_events.filter(request__isnull=True).order_by(
                "-created_at", "-pk"
            ),
        },
    )
