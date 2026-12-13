"""Permanent ledger ownership and append-only transfer/responsibility history."""

from uuid import uuid4

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models.deletion import ProtectedError
from django.utils import timezone


def ledger_reference():
    return f"ML-{uuid4().hex[:12].upper()}"


def transfer_reference():
    return f"MT-{uuid4().hex[:12].upper()}"


class LedgerOfficerProfile(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="ledger_profile",
    )
    epf_number = models.CharField(
        "EPF number", max_length=30, unique=True, null=True, blank=True
    )
    zonal_offices = models.ManyToManyField(
        "members.OfficeLocation",
        blank=True,
        related_name="ledger_officers",
    )
    lagers = models.ManyToManyField(
        "members.Lager",
        blank=True,
        related_name="access_profiles",
        verbose_name="shared lager access",
    )

    class Meta:
        default_permissions = ()

    def __str__(self):
        return f"{self.user.get_full_name() or self.user.username} · EPF {self.epf_number or 'not entered'}"

    def clean(self):
        super().clean()
        self.epf_number = (self.epf_number or "").strip().upper() or None
        if self.pk and not self.epf_number and self.user.assigned_lagers.exists():
            raise ValidationError(
                {
                    "epf_number": "Reassign this user's ledger masters before removing their EPF number."
                }
            )

    def save(self, *args, **kwargs):
        self.clean()
        return super().save(*args, **kwargs)


def validate_zonal_office_assignments(
    sender, instance, action, reverse, pk_set, using, **kwargs
):
    if action not in ("pre_add", "pre_remove", "pre_clear"):
        return
    profiles = (
        LedgerOfficerProfile.objects.using(using).filter(pk__in=pk_set)
        if reverse and pk_set is not None
        else (
            instance.ledger_officers.using(using).all()
            if reverse
            else LedgerOfficerProfile.objects.using(using).filter(pk=instance.pk)
        )
    )
    for profile in profiles.select_for_update().select_related("user"):
        if profile.user.is_superuser:
            continue
        office_ids = {instance.pk} if reverse else pk_set
        if action == "pre_add":
            from .models import OfficeLocation

            if (
                OfficeLocation.objects.using(using)
                .filter(pk__in=office_ids)
                .exclude(
                    district__in=profile.user.assigned_districts.using(using).all()
                )
                .exists()
            ):
                raise ValidationError(
                    "Choose zonal offices belonging to the user's assigned branches."
                )
        else:
            if office_ids is None:
                office_ids = profile.zonal_offices.using(using).values_list(
                    "pk", flat=True
                )
            if (
                profile.user.responsible_ledgers.using(using)
                .filter(status="active", zonal_office_id__in=office_ids)
                .exists()
            ):
                raise ValidationError(
                    "Reassign active ledgers before removing their zonal office from this officer."
                )


def validate_lager_assignments(
    sender, instance, action, reverse, pk_set, using, **kwargs
):
    if action != "pre_add" or not pk_set:
        return
    from .models import Lager

    profiles = LedgerOfficerProfile.objects.using(using).filter(
        pk__in=pk_set if reverse else [instance.pk]
    )
    for profile in profiles.select_for_update().select_related("user"):
        if not (profile.epf_number or "").strip():
            raise ValidationError("Enter an EPF number before assigning shared lagers.")
        lagers = Lager.objects.using(using).filter(
            pk__in=[instance.pk] if reverse else pk_set
        )
        if lagers.exclude(
            zonal_office__in=profile.zonal_offices.using(using).filter(
                district__in=profile.user.assigned_districts.using(using).all()
            )
        ).exists():
            raise ValidationError(
                "Choose lagers in the user's assigned branches and zonal offices."
            )


class PermanentHistory(models.Model):
    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        if self.pk and type(self).objects.filter(pk=self.pk).exists():
            raise ValidationError("Historical audit records cannot be changed.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ProtectedError("Ledger and transfer history must be retained.", [self])


class MemberLedger(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        TRANSFERRED = "transferred", "Transferred / historical"

    member = models.ForeignKey(
        "members.Member", on_delete=models.PROTECT, related_name="ledgers"
    )
    reference = models.CharField(
        max_length=20, unique=True, default=ledger_reference, editable=False
    )
    district = models.ForeignKey(
        "members.District",
        verbose_name="Branch",
        on_delete=models.PROTECT,
        related_name="member_ledgers",
    )
    zonal_office = models.ForeignKey(
        "members.OfficeLocation",
        on_delete=models.PROTECT,
        related_name="member_ledgers",
    )
    lager = models.ForeignKey(
        "members.Lager",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="ledger_pages",
    )
    school = models.ForeignKey(
        "members.School",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="ledger_pages",
    )
    subdivision = models.ForeignKey(
        "members.Subdivision",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="ledger_pages",
    )
    previous_ledger = models.OneToOneField(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="next_ledger",
    )
    opened_on = models.DateField(default=timezone.localdate)
    closed_on = models.DateField(null=True, blank=True)
    status = models.CharField(
        max_length=15, choices=Status.choices, default=Status.ACTIVE
    )
    maintenance_officer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="responsible_ledgers",
    )
    officer_name = models.CharField(max_length=350, blank=True)
    officer_epf = models.CharField(max_length=30, blank=True)
    legacy_assignment_pending = models.BooleanField(default=False)
    assignment_validated = models.BooleanField(default=False)
    assigned_at = models.DateTimeField(null=True, blank=True)
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="validated_ledger_assignments",
    )
    assignment_issue = models.CharField(max_length=300, blank=True)
    registration_snapshot = models.JSONField(default=dict)
    location_snapshot = models.JSONField(default=dict)
    opening_balances = models.JSONField(default=dict)
    closing_balances = models.JSONField(default=dict)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_member_ledgers",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["member__member_no", "opened_on", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["member"],
                condition=models.Q(status="active"),
                name="one_active_member_ledger",
            ),
            models.CheckConstraint(
                condition=models.Q(closed_on__isnull=True, status="active")
                | models.Q(
                    closed_on__isnull=False,
                    status="transferred",
                    closed_on__gte=models.F("opened_on"),
                ),
                name="ledger_valid_closing_state",
            ),
        ]

    @property
    def name(self):
        return self.reference

    @property
    def assigned_lager(self):
        return self.member.lager if self.status == "active" else self.lager

    def __str__(self):
        return f"{self.reference} · {self.member.member_no}"

    def save(self, *args, **kwargs):
        if not getattr(self, "_ledger_service_write", False):
            raise ValidationError(
                "Use Ledger Management or Member Transfers to maintain ledger pages."
            )
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ProtectedError(
            "Original and receiving ledger pages must be retained.", [self]
        )


class MemberTransfer(PermanentHistory):
    member = models.ForeignKey(
        "members.Member", on_delete=models.PROTECT, related_name="transfers"
    )
    reference = models.CharField(
        max_length=20, unique=True, default=transfer_reference, editable=False
    )
    from_ledger = models.OneToOneField(
        MemberLedger, on_delete=models.PROTECT, related_name="outgoing_transfer"
    )
    to_ledger = models.OneToOneField(
        MemberLedger, on_delete=models.PROTECT, related_name="incoming_transfer"
    )
    effective_date = models.DateField()
    reason = models.TextField()
    performed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="performed_member_transfers",
    )
    performed_by_name = models.CharField(max_length=350)
    performed_by_epf = models.CharField(max_length=30, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-effective_date", "-pk"]

    @property
    def name(self):
        return self.reference

    def __str__(self):
        return self.reference

    @property
    def retained_member_name(self):
        return self.from_ledger.closing_balances.get(
            "member_profile", self.from_ledger.registration_snapshot
        ).get("full_name", "")

    @property
    def retained_member_no(self):
        return self.from_ledger.closing_balances.get(
            "member_profile", self.from_ledger.registration_snapshot
        ).get("member_no", "")

    def save(self, *args, **kwargs):
        if not getattr(self, "_transfer_service_write", False):
            raise ValidationError(
                "Use the Member Transfer workflow to create a transfer."
            )
        return super().save(*args, **kwargs)


class LedgerOfficerAssignment(PermanentHistory):
    ledger = models.ForeignKey(
        MemberLedger, on_delete=models.PROTECT, related_name="officer_history"
    )
    previous_officer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="previous_ledger_assignments",
    )
    officer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="ledger_assignments",
    )
    previous_name = models.CharField(max_length=350, blank=True)
    previous_epf = models.CharField(max_length=30, blank=True)
    officer_name = models.CharField(max_length=350)
    officer_epf = models.CharField(max_length=30)
    reason = models.TextField()
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="ledger_officer_changes",
    )
    changed_by_name = models.CharField(max_length=350, blank=True)
    changed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        default_permissions = ()
        ordering = ["changed_at", "pk"]


class LedgerRecord(PermanentHistory):
    """Stable source identity, independent of later member/location changes."""

    member = models.ForeignKey(
        "members.Member", on_delete=models.PROTECT, related_name="ledger_records"
    )
    original_ledger = models.ForeignKey(
        MemberLedger, on_delete=models.PROTECT, related_name="original_records"
    )
    source_model = models.CharField(max_length=80)
    source_id = models.PositiveBigIntegerField()

    class Meta:
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["source_model", "source_id"], name="unique_ledger_source_record"
            )
        ]


class LedgerEvent(PermanentHistory):
    record = models.ForeignKey(
        LedgerRecord, on_delete=models.PROTECT, related_name="events"
    )
    ledger = models.ForeignKey(
        MemberLedger, on_delete=models.PROTECT, related_name="events"
    )
    action = models.CharField(
        max_length=10,
        choices=[
            ("created", "Created"),
            ("updated", "Updated"),
            ("deleted", "Deleted"),
        ],
    )
    effective_on = models.DateField()
    snapshot = models.JSONField()
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="ledger_events",
    )
    actor_name = models.CharField(max_length=350, blank=True)
    actor_epf = models.CharField(max_length=30, blank=True)
    recorded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        default_permissions = ()
        ordering = ["-recorded_at", "-pk"]
        indexes = [models.Index(fields=["ledger", "effective_on"])]
