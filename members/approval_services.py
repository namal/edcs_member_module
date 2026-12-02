"""Immediate permission checkpoints and read-only legacy workflow history."""

import hashlib
import json
from contextvars import ContextVar

from django.core.exceptions import PermissionDenied, ValidationError
from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction
from django.http import QueryDict

from .approval_models import ApprovalRequest, ApprovalAuditEvent
from .ledger_tracking import officer_identity
from .approval_scope import PAYMENT_EXCEPTIONS

execution = ContextVar("approval_execution", default=None)


def encode(value):
    return json.loads(json.dumps(value, cls=DjangoJSONEncoder))


def digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, cls=DjangoJSONEncoder).encode()
    ).hexdigest()


def save_request(record, **kwargs):
    record._approval_service_write = True
    try:
        record.save(**kwargs)
    finally:
        record._approval_service_write = False


def audit(
    actor,
    hierarchy,
    action,
    *,
    record=None,
    reason="",
    override=False,
    level="",
    details=None,
):
    name, epf = officer_identity(actor)
    return ApprovalAuditEvent.objects.create(
        hierarchy=hierarchy,
        request=record,
        action=action,
        actor=actor,
        actor_name=name,
        actor_epf=epf,
        reason=reason,
        is_override=override,
        level_name=level,
        details=encode(details or {}),
    )


def hierarchy_snapshot(hierarchy):
    return {
        "name": hierarchy.name,
        "module": hierarchy.module,
        "action": hierarchy.action,
        "is_active": hierarchy.is_active,
        "version": hierarchy.version,
        "levels": [
            {
                "position": level.position,
                "name": level.name,
                "allow_rejection": level.allow_rejection,
                "allow_self_approval": level.allow_self_approval,
                "approvers": [
                    {
                        "id": user.pk,
                        "name": officer_identity(user)[0],
                        "epf": officer_identity(user)[1],
                    }
                    for user in level.approvers.order_by("pk")
                ],
            }
            for level in hierarchy.levels.order_by("position", "pk")
        ],
    }


def target_fingerprint(target):
    if target is None or target.pk is None:
        return ""
    fresh = type(target).objects.get(pk=target.pk)
    state = {
        "record": {
            field.attname: getattr(fresh, field.attname)
            for field in fresh._meta.concrete_fields
        }
    }
    for name in ("amounts", "ledgers", "entries", "loans", "withdrawals"):
        manager = getattr(fresh, name, None)
        if hasattr(manager, "values"):
            state[name] = list(manager.order_by("pk").values())
    for name in ("policy", "deposit_type", "payment_type", "child"):
        if getattr(fresh, f"{name}_id", None):
            related = getattr(fresh, name)
            state[name] = {
                field.attname: getattr(related, field.attname)
                for field in related._meta.concrete_fields
            }
    return digest(state)


def _summary(form, target):
    if form is None:
        return [{"label": "Record", "value": str(target)}] if target else []
    rows = []
    for name, value in form.cleaned_data.items():
        if name in (
            "operation_key",
            "calculation_hash",
            "source_ledger",
            "review_hash",
            "allocation_context",
            "remaining_allocations",  # Derived formset rows are included in allocation_summary.
        ):
            continue
        if hasattr(value, "all"):
            value = ", ".join(str(item) for item in value)
        elif isinstance(value, (list, tuple)):
            value = ", ".join(str(item) for item in value)
        elif value is None:
            value = "—"
        else:
            value = str(value)
        rows.append(
            {
                "label": form.fields[name].label or name.replace("_", " ").capitalize(),
                "value": value,
            }
        )
    return rows


def _parameters(data):
    return {
        key: [str(value) for value in values]
        for key, values in data.lists()
        if key != "csrfmiddlewaretoken"
    }


def approval_scope_identity(target, form=None):
    from .permissions import MEMBER_LOOKUPS
    from .models import Member

    if target is None or not target.pk:
        member = form.cleaned_data.get("member") if form is not None else None
        return (member.lager_id, member.pk) if member else (None, None)
    name = target._meta.model_name
    if name == "lager":
        return target.pk, None
    if name == "memberledger":
        member_id = target.member_id
        return (
            Member.objects.filter(pk=member_id)
            .values_list("lager_id", flat=True)
            .first(),
            member_id,
        )
    lookup = MEMBER_LOOKUPS.get(name)
    if lookup:
        member_id = (
            type(target)
            .objects.filter(pk=target.pk)
            .values_list(lookup, flat=True)
            .first()
        )
        return (
            Member.objects.filter(pk=member_id)
            .values_list("lager_id", flat=True)
            .first(),
            member_id,
        )
    return None, None


def form_checkpoint(
    request,
    form,
    *,
    model=None,
    action=None,
    target=None,
    description=None,
    extra_summary=None,
):
    instance = getattr(form, "instance", None)
    model = model or type(instance)
    action = action or ("change" if instance is not None and instance.pk else "add")
    target = target or (instance if instance is not None and instance.pk else None)
    label = {"add": "Create", "change": "Update", "delete": "Delete"}[action]
    return checkpoint(
        request,
        model,
        action,
        description or f"{label} {model._meta.verbose_name}",
        target=target,
        form=form,
        extra_summary=extra_summary,
    )


def checkpoint(
    request,
    model,
    action,
    description,
    *,
    target=None,
    form=None,
    extra_summary=None,
    approval_module=None,
    required=False,
):
    """Compatibility checkpoint: authorized operations now proceed immediately."""
    from .permissions import require_permission

    require_permission(request.user, model, action)
    if execution.get() is not None:
        raise ValidationError(
            "Workflow approvals have been retired. Use the normal activity form."
        )
    return None


def visible_requests(user):
    rows = ApprovalRequest.objects.all()
    if user.is_superuser:
        return rows
    from .status_services import visible_status_requests, MODULE as STATUS_MODULE

    status_ids = visible_status_requests(user).values("approval_id")
    rows = rows.exclude(module=STATUS_MODULE)
    # Assignment snapshots continue to govern pending requests after policy edits.
    from django.db.models import Q

    from django.db.models import BigIntegerField
    from django.db.models.fields.json import KT
    from django.db.models.functions import Cast
    from .permissions import (
        assigned_lagers,
        accessible_districts,
        accessible_members,
        MEMBER_LOOKUPS,
    )

    member_targets = [f"members.{name}" for name in MEMBER_LOOKUPS] + [
        "members.lager",
        "members.memberledger",
        "members.membertransfer",
    ]
    sensitive_modules = list(MEMBER_LOOKUPS) + [
        "lager",
        "memberledger",
        "membertransfer",
        PAYMENT_EXCEPTIONS,
    ]
    owned = assigned_lagers(user).filter(
        zonal_office__district_id__in=accessible_districts(user).values("pk")
    )
    rows = rows.alias(
        access_lager=Cast(KT("steps__0__access_lager_id"), BigIntegerField()),
        access_member=Cast(KT("steps__0__access_member_id"), BigIntegerField()),
    ).filter(
        Q(access_lager__in=owned.values("pk"))
        | (
            Q(access_lager__isnull=True)
            & ~Q(target_model__in=member_targets)
            & ~Q(module__in=sensitive_modules)
        )
    )
    rows = rows.filter(
        ~Q(status="pending")
        | Q(access_member__isnull=True)
        | Q(access_member__in=accessible_members(user).values("pk"))
    )
    ordinary = rows.filter(
        Q(requested_by=user) | Q(steps__contains=[{"approvers": [{"id": user.pk}]}])
    )
    return ApprovalRequest.objects.filter(
        Q(pk__in=ordinary.values("pk")) | Q(pk__in=status_ids)
    )


def decision_rights(user, record):
    """Historical workflow decisions are read-only."""
    return {"approve": False, "reject": False, "override": False, "cancel": False}


def _querydict(values):
    result = QueryDict(mutable=True)
    for name, items in values.items():
        result.setlist(name, items)
    return result


def _apply(record, actor=None):
    raise PermissionDenied(
        "Workflow approvals are retired; historical requests cannot be replayed."
    )


@transaction.atomic
def decide(actor, request_pk, decision, reason=""):
    raise PermissionDenied(
        "Workflow approvals are retired; historical decisions are read-only."
    )
