"""Reconcile lifecycle metadata; retain original financial and ledger records."""

from importlib import import_module
from django.utils import timezone


def reconcile_lifecycle(apps, schema_editor):
    alias = schema_editor.connection.alias
    Member = apps.get_model("members", "Member")
    Ledger = apps.get_model("members", "MemberLedger")
    Period = apps.get_model("members", "MemberActivePeriod")
    Audit = apps.get_model("members", "AuditLog")
    MemberAudit = apps.get_model("members", "MemberAuditEvent")
    Request = apps.get_model("members", "ApprovalRequest")
    snapshot = import_module(
        "members.migrations.0046_enforce_board_admission"
    ).correction_snapshot
    now = timezone.now()
    pending = Request.objects.using(alias).filter(
        module="memberledger", action="add", status="pending"
    )
    pending_ledgers = set(
        pending.filter(target_model="members.memberledger").values_list(
            "target_id", flat=True
        )
    )
    pending_members = set(
        pending.filter(target_model="members.member").values_list(
            "target_id", flat=True
        )
    )
    for member in Member.objects.using(alias).all().order_by("pk").iterator():
        ledger = (
            Ledger.objects.using(alias)
            .filter(member_id=member.pk, status="active")
            .select_related("maintenance_officer", "lager", "zonal_office")
            .first()
        )
        valid = False
        waiting = False
        if ledger:
            waiting = ledger.pk in pending_ledgers or member.pk in pending_members
            epf = (
                apps.get_model("members", "LedgerOfficerProfile")
                .objects.using(alias)
                .filter(user_id=ledger.maintenance_officer_id)
                .values_list("epf_number", flat=True)
                .first()
            )
            valid = bool(
                member.member_admitted_date
                and member.member_admitted_date <= timezone.localdate()
                and member.status not in ("approved", "ledgerwait")
                and ledger.lager_id
                and ledger.lager_id == member.lager_id
                and ledger.lager.zonal_office_id == member.office_location_id
                and ledger.zonal_office.district_id == member.district_id
                and ledger.zonal_office_id == member.office_location_id
                and ledger.district_id == member.district_id
                and ledger.maintenance_officer_id
                and ledger.maintenance_officer.is_active
                and epf
                and epf.strip()
                and not ledger.legacy_assignment_pending
                and not waiting
            )
            issue = (
                "Ledger recorded without Board Approval; authorised review is required."
                if not member.member_admitted_date
                else (
                    "Existing ledger approval is pending."
                    if waiting
                    else (
                        ""
                        if valid
                        else "Ledger assignment is incomplete; authorised zonal-office review is required."
                    )
                )
            )
            history = (
                apps.get_model("members", "LedgerOfficerAssignment")
                .objects.using(alias)
                .filter(ledger_id=ledger.pk)
                .order_by("-changed_at", "-pk")
                .first()
            )
            assigned_at = (
                (history.changed_at if history else ledger.created_at)
                if valid
                else None
            )
            assigned_by = (
                (history.changed_by_id if history else ledger.created_by_id)
                if valid
                else None
            )
            Ledger.objects.using(alias).filter(pk=ledger.pk).update(
                assignment_validated=valid,
                assignment_issue=issue,
                assigned_at=assigned_at,
                assigned_by_id=assigned_by,
            )
            Audit.objects.using(alias).create(
                module="memberledger",
                module_label="Member Ledgers",
                source_model="members.memberledger",
                source_id=ledger.pk,
                record_label=f"Ledger lifecycle review: {ledger.reference}",
                action="updated",
                actor_name="System: member lifecycle reconciliation",
                before={},
                after={
                    "assignment_validated": {
                        "label": "Validated assignment",
                        "value": valid,
                    },
                    "assignment_issue": {"label": "Review issue", "value": issue},
                },
                changes=[
                    {
                        "field": "assignment_validated",
                        "label": "Validated assignment",
                        "before": False,
                        "after": valid,
                    },
                    {
                        "field": "assignment_issue",
                        "label": "Review issue",
                        "before": "",
                        "after": issue,
                    },
                ],
                member_pk=member.pk,
                district_pk=member.district_id,
                zonal_office_pk=member.office_location_id,
                lager_pk=member.lager_id,
                origin="lifecycle_ledger_0047",
                origin_id=ledger.pk,
            )
        target = (
            "applicant"
            if not member.member_admitted_date
            else (
                member.status
                if member.status in ("inactive", "retired")
                else "ledgerwait" if waiting else "active" if valid else "approved"
            )
        )
        if target != "active":
            for period in Period.objects.using(alias).filter(
                member_id=member.pk, ended_at__isnull=True
            ):
                ended = max(now, period.started_at)
                Period.objects.using(alias).filter(pk=period.pk).update(ended_at=ended)
                Audit.objects.using(alias).create(
                    module="memberledger",
                    module_label="Member Ledgers",
                    source_model="members.memberactiveperiod",
                    source_id=period.pk,
                    record_label="Membership period closed during lifecycle reconciliation",
                    action="corrected",
                    actor_name="System: member lifecycle reconciliation",
                    member_pk=member.pk,
                    district_pk=member.district_id,
                    lager_pk=member.lager_id,
                    zonal_office_pk=member.office_location_id,
                    before={"ended_at": {"label": "Ended at", "value": None}},
                    after={
                        "ended_at": {"label": "Ended at", "value": ended.isoformat()}
                    },
                    changes=[
                        {
                            "field": "ended_at",
                            "label": "Ended at",
                            "before": None,
                            "after": ended.isoformat(),
                        }
                    ],
                    origin="lifecycle_period_0047",
                    origin_id=period.pk,
                )
        if target != member.status:
            before = snapshot(member)
            member.status = target
            Member.objects.using(alias).filter(pk=member.pk).update(
                status=target, updated_at=now
            )
            member.updated_at = now
            after = snapshot(member)
            changes = [
                {
                    "field": "status",
                    "label": "Status",
                    "before": before["status"]["display"],
                    "after": after["status"]["display"],
                }
            ]
            MemberAudit.objects.using(alias).create(
                member_pk=member.pk,
                member_no=member.member_no,
                member_name=member.full_name,
                district_id=member.district_id,
                lager_id=member.lager_id,
                action="updated",
                actor_name="System: member lifecycle reconciliation",
                before=before,
                after=after,
                changes=changes,
            )
            Audit.objects.using(alias).create(
                module="member",
                module_label="Members",
                source_model="members.member",
                source_id=member.pk,
                record_label=f"{member.member_no} · {member.full_name}",
                action="updated",
                actor_name="System: member lifecycle reconciliation",
                before=before,
                after=after,
                changes=changes,
                member_pk=member.pk,
                district_pk=member.district_id,
                lager_pk=member.lager_id,
                zonal_office_pk=member.office_location_id,
                origin="lifecycle_member_0047",
                origin_id=member.pk,
            )
