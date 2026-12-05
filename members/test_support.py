"""Shared, explicitly identified ledger officers for registration fixtures."""

from django.contrib.auth import get_user_model

from .models import LedgerOfficerProfile, Lager


def assign_lagers(user, lagers):
    """Give an ordinary test operator an explicit EPF and ledger assignment."""
    profile, _ = LedgerOfficerProfile.objects.get_or_create(
        user=user, defaults={"epf_number": f"TEST-ACCESS-{user.pk}"}
    )
    if not profile.epf_number:
        profile.epf_number = f"TEST-ACCESS-{user.pk}"
        profile.save()
    for lager in lagers:
        LedgerOfficerProfile.zonal_offices.through.objects.get_or_create(
            ledgerofficerprofile_id=profile.pk, officelocation_id=lager.zonal_office_id
        )
        Lager.objects.filter(pk=lager.pk).update(maintenance_officer=user)


def assign_member_ledgers(user, members):
    from .models import Member, MemberLedger

    for member in members:
        if not member.lager_id:
            lager, _ = Lager.objects.get_or_create(
                zonal_office=member.office_location,
                code=f"ACL-{user.pk}-{member.office_location_id}",
                defaults={
                    "name": f"Fixture ledger {user.pk}/{member.office_location_id}"
                },
            )
            from .lifecycle import ledger_assignment_write

            token = ledger_assignment_write.set(True)
            try:
                Member.objects.filter(pk=member.pk).update(lager=lager)
            finally:
                ledger_assignment_write.reset(token)
            MemberLedger.objects.filter(member=member, status="active").update(
                lager=lager
            )
            member.lager = lager
        assign_lagers(user, [member.lager])
        from django.utils import timezone

        MemberLedger.objects.filter(member=member, status="active").update(
            legacy_assignment_pending=False,
            assignment_validated=True,
            assigned_at=timezone.now(),
            assigned_by=user,
        )


def officer_for(office):
    user, _ = get_user_model().objects.get_or_create(
        username=f"registration-officer-{office.pk}",
        defaults={"first_name": "Registration", "last_name": f"Officer {office.pk}"},
    )
    user.assigned_districts.add(office.district_id)
    profile, _ = LedgerOfficerProfile.objects.get_or_create(
        user=user,
        defaults={"epf_number": f"TEST-REG-{office.pk}"},
    )
    profile.zonal_offices.add(office)
    Lager.objects.filter(zonal_office=office, maintenance_officer__isnull=True).update(
        maintenance_officer=user
    )
    return user


def membership_approval_policy():
    """Explicit independent activation reviewer for registration integration tests."""
    from django.contrib.auth.models import Permission
    from .models import ApprovalHierarchy, ApprovalLevel

    reviewer, _ = get_user_model().objects.get_or_create(
        username="fixture-membership-reviewer"
    )
    reviewer.user_permissions.add(
        Permission.objects.get(
            codename="change_memberstatusrequest", content_type__app_label="members"
        )
    )
    policy, _ = ApprovalHierarchy.objects.get_or_create(
        module="memberstatusrequest",
        action="change",
        is_active=True,
        defaults={"name": "Fixture membership approval"},
    )
    level, _ = ApprovalLevel.objects.get_or_create(
        hierarchy=policy, position=1, defaults={"name": "Independent higher review"}
    )
    level.approvers.add(reviewer)
    return policy


def legacy_member(**kwargs):
    """Seed an existing membership without going through new registration."""
    from .models import Member
    from .status_models import status_write
    from .board_models import board_write
    from datetime import date

    kwargs.setdefault("status", Member.Status.ACTIVE)
    if kwargs["status"] != Member.Status.APPLICANT:
        kwargs.setdefault(
            "member_admitted_date", kwargs.get("admit_date") or date(2020, 1, 1)
        )
    if kwargs["status"] != Member.Status.APPLICANT:
        office = kwargs.get("office_location")
        lager = kwargs.get("lager")
        if not lager:
            lager, _ = Lager.objects.get_or_create(
                zonal_office=office,
                code=f"LEGACY-{office.pk}",
                defaults={"name": f"Legacy fixture ledger {office.pk}"},
            )
            kwargs["lager"] = lager
        lager.refresh_from_db()
        if not lager.maintenance_officer_id:
            officer = officer_for(office)
            Lager.objects.filter(pk=lager.pk).update(maintenance_officer=officer)
            lager.refresh_from_db()
    token = status_write.set(True)
    board_token = board_write.set(True)
    try:
        return Member.objects.create(**kwargs)
    finally:
        board_write.reset(board_token)
        status_write.reset(token)
