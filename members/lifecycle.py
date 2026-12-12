"""Member activation belongs to validated, zonally authorised ledger assignment."""

from contextvars import ContextVar
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F
from django.utils import timezone

ledger_assignment_write = ContextVar("ledger_assignment_write", default=False)


def validated_ledgers(member):
    from .models import MemberLedger

    from .models import ApprovalRequest

    pending = ApprovalRequest.objects.filter(
        module="memberledger", action="add", status="pending", target_id__isnull=False
    )
    return (
        MemberLedger.objects.filter(
            member_id=getattr(member, "pk", member),
            status="active",
            assignment_validated=True,
            legacy_assignment_pending=False,
            assigned_at__isnull=False,
            lager_id=F("member__lager_id"),
            zonal_office_id=F("member__office_location_id"),
            lager__zonal_office_id=F("member__office_location_id"),
            zonal_office__district_id=F("member__district_id"),
            district_id=F("member__district_id"),
            maintenance_officer__is_active=True,
            maintenance_officer__ledger_profile__epf_number__isnull=False,
        )
        .exclude(
            pk__in=pending.filter(target_model="members.memberledger").values(
                "target_id"
            )
        )
        .exclude(
            member_id__in=pending.filter(target_model="members.member").values(
                "target_id"
            )
        )
        .exclude(lager__isnull=True)
        .exclude(maintenance_officer__ledger_profile__epf_number__regex=r"^\s*$")
    )


def assignment_candidates(user):
    from .models import Member
    from .permissions import accessible_districts, accessible_zonal_offices

    rows = Member.objects.filter(
        status=Member.Status.APPROVED, member_admitted_date__isnull=False
    )
    if user.is_superuser and user.is_active:
        return rows
    return rows.filter(
        district__in=accessible_districts(user),
        office_location__in=accessible_zonal_offices(user),
    )


def guard_ledger_assignment(member):
    from .models import Member
    from .status_models import status_write

    if (
        ledger_assignment_write.get()
        or status_write.get()
        or getattr(member, "_member_transfer", False)
    ):
        return
    previous = (
        Member.objects.filter(pk=member.pk).values_list("lager_id", flat=True).first()
        if member.pk
        else None
    )
    if member.lager_id != previous:
        raise ValidationError(
            {
                "lager": "Assign the ledger after Board Approval using Member Ledgers → Ledger Assignment."
            }
        )


@transaction.atomic
def assign_member_ledger(
    actor, member_pk, lager, *, ledger_number="", reason="Initial ledger assignment"
):
    from . import models as m
    from .permissions import require_permission
    from .transfer_services import (
        initialize_member_ledger,
        validate_officer,
        _save_ledger,
        location_snapshot,
    )
    from .ledger_tracking import ledger_actor, officer_identity
    from .status_models import status_write

    require_permission(actor, m.MemberLedger, "add")
    member = (
        assignment_candidates(actor).select_for_update(of=("self",)).get(pk=member_pk)
    )
    if (
        not member.member_admitted_date
        or member.member_admitted_date > timezone.localdate()
    ):
        raise ValidationError("Complete Board Approval before assigning a ledger.")
    master = (
        m.Lager.objects.select_for_update()
        .select_related("zonal_office")
        .get(pk=lager.pk)
    )
    if master.zonal_office_id != member.office_location_id or not master.is_active:
        raise ValidationError(
            {
                "lager": "Choose an active ledger in this member’s authorised zonal office."
            }
        )
    officer = master.maintenance_officer
    validate_officer(officer, member.office_location, lager=master)
    if not reason.strip():
        raise ValidationError(
            {"reason": "Record the reason for assigning this ledger."}
        )
    current = member.ledgers.select_for_update().filter(status="active").first()
    if ledger_number and not current:
        import re

        ledger_number = ledger_number.strip().upper()
        if not re.fullmatch(r"[A-Z0-9][A-Z0-9._/-]{0,19}", ledger_number):
            raise ValidationError(
                {
                    "ledger_number": "Use up to 20 letters, digits, dots, slashes, underscores or hyphens."
                }
            )
    if current and current.assignment_validated:
        raise ValidationError("This member already has a validated ledger assignment.")
    if current and current.lager_id and current.lager_id != master.pk:
        raise ValidationError(
            "Retain the original ledger for existing history. Use Member Transfers after activation to move it."
        )
    if current and ledger_number and ledger_number != current.reference:
        raise ValidationError(
            {
                "ledger_number": "The existing ledger number is retained with its history."
            }
        )
    if (
        not current
        and ledger_number
        and m.MemberLedger.objects.filter(reference__iexact=ledger_number).exists()
    ):
        raise ValidationError(
            {"ledger_number": "This ledger number is already assigned."}
        )
    token, actor_token = ledger_assignment_write.set(True), ledger_actor.set(actor)
    status_token = status_write.set(True)
    try:
        member.lager = master
        member.save(update_fields=["lager", "updated_at"])
        if current:
            name, epf = officer_identity(officer)
            m.LedgerOfficerAssignment.objects.create(
                ledger=current,
                previous_officer=current.maintenance_officer,
                previous_name=current.officer_name,
                previous_epf=current.officer_epf,
                officer=officer,
                officer_name=name,
                officer_epf=epf,
                reason=reason.strip(),
                changed_by=actor,
                changed_by_name=officer_identity(actor)[0],
            )
            current.lager = master
            current.location_snapshot = location_snapshot(member)
            current.maintenance_officer, current.officer_name, current.officer_epf = (
                officer,
                name,
                epf,
            )
            current.legacy_assignment_pending = False
            current.assignment_validated = True
            current.assignment_issue = ""
            current.assigned_at, current.assigned_by = timezone.now(), actor
            _save_ledger(current)
        else:
            current = initialize_member_ledger(
                member, officer=officer, actor=actor, reference=ledger_number or None
            )
        member.status = m.Member.Status.ACTIVE
        member.save(update_fields=["status", "updated_at"])
        if not member.active_periods.filter(ended_at__isnull=True).exists():
            m.MemberActivePeriod.objects.create(
                member=member, ledger=current, started_at=timezone.now()
            )
    finally:
        status_write.reset(status_token)
        ledger_actor.reset(actor_token)
        ledger_assignment_write.reset(token)
    return current
