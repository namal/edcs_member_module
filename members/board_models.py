"""Board admission records, independent of registration and activity workflows."""

from contextvars import ContextVar

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import models, transaction
from django.db.models.deletion import ProtectedError
from django.utils import timezone

board_write = ContextVar("board_admission_write", default=False)


def guard_admission_date(member):
    if board_write.get():
        return
    previous = (
        type(member)
        .objects.filter(pk=member.pk)
        .values_list("member_admitted_date", flat=True)
        .first()
        if member.pk
        else None
    )
    value = member._meta.get_field("member_admitted_date").to_python(
        member.member_admitted_date
    )
    if value != previous:
        raise ValidationError(
            {
                "member_admitted_date": "Record admission dates using the Board Approval form."
            }
        )


class BoardHistoryQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError("Board admission history cannot be changed.")

    def delete(self):
        raise ProtectedError("Board admission history must be retained.", self)

    def bulk_update(self, *args, **kwargs):
        raise ValidationError("Board admission history cannot be changed.")

    def bulk_create(self, *args, **kwargs):
        if not board_write.get():
            raise ValidationError(
                "Use BoardApproval.record() to record board admissions."
            )
        return super().bulk_create(*args, **kwargs)


class BoardHistory(models.Model):
    objects = BoardHistoryQuerySet.as_manager()

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        if not board_write.get() or (
            self.pk and type(self).objects.filter(pk=self.pk).exists()
        ):
            raise ValidationError(
                "Use BoardApproval.record(); board history cannot be changed."
            )
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ProtectedError("Board admission history must be retained.", [self])


class BoardApproval(BoardHistory):
    board_approval_date = models.DateField()
    board_reference_number = models.CharField(max_length=100, blank=True)
    remarks = models.TextField(blank=True)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="recorded_board_approvals",
        editable=False,
    )
    recorded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-board_approval_date", "-pk"]
        default_permissions = ("view",)
        permissions = [("record_board_approval", "Can record bulk board approval")]

    def __str__(self):
        return f"Board approval #{self.pk} · {self.board_approval_date}"

    @property
    def total_members(self):
        return self.items.count()

    def clean(self):
        super().clean()
        if self.board_approval_date and self.board_approval_date > timezone.localdate():
            raise ValidationError(
                {"board_approval_date": "Approval date cannot be in the future."}
            )

    @classmethod
    def eligible_members(cls, actor):
        from .permissions import accessible_members

        if (
            not actor
            or not actor.is_authenticated
            or not actor.is_active
            or not actor.has_perm("members.record_board_approval")
        ):
            raise PermissionDenied("Board approval recording permission is required.")
        return accessible_members(actor).filter(
            member_admitted_date__isnull=True, board_admission__isnull=True
        )

    @classmethod
    @transaction.atomic
    def record(
        cls,
        *,
        actor,
        board_approval_date,
        member_ids=None,
        approve_all=False,
        board_reference_number="",
        remarks="",
    ):
        from .models import Lager, Member
        from .ledger_tracking import ledger_actor

        eligible = cls.eligible_members(actor)
        if approve_all:
            if member_ids:
                raise ValidationError(
                    "Choose all eligible members or individual members, not both."
                )
            requested = None
        else:
            try:
                requested = {int(pk) for pk in (member_ids or [])}
            except (TypeError, ValueError):
                raise ValidationError("Select valid members.")
            if not requested:
                raise ValidationError(
                    "Select at least one member or choose all eligible members."
                )
            eligible = eligible.filter(pk__in=requested)

        # Match financial/status services: lock members before their ledger masters.
        ids = list(
            eligible.order_by("pk")
            .select_for_update(of=("self",))
            .values_list("pk", flat=True)
        )
        list(
            Lager.objects.select_for_update()
            .filter(pk__in=Member.objects.filter(pk__in=ids).values("lager_id"))
            .order_by("pk")
        )
        # Recheck scope after acquiring the ownership locks.
        current = set(
            cls.eligible_members(actor).filter(pk__in=ids).values_list("pk", flat=True)
        )
        if current != set(ids) or (requested is not None and current != requested):
            raise ValidationError(
                "Some members are already admitted or outside your access. Refresh the form."
            )
        if not ids:
            raise ValidationError("No eligible members found.")

        batch = cls(
            board_approval_date=board_approval_date,
            board_reference_number=board_reference_number.strip(),
            remarks=remarks.strip(),
            recorded_by=actor,
        )
        batch.full_clean()
        token, actor_token = board_write.set(True), ledger_actor.set(actor)
        try:
            batch.save(force_insert=True)
            BoardApprovalMember.objects.bulk_create(
                [BoardApprovalMember(board_approval=batch, member_id=pk) for pk in ids],
                batch_size=1000,
            )
            count = Member.objects.filter(
                pk__in=ids, member_admitted_date__isnull=True
            ).update(
                member_admitted_date=batch.board_approval_date,
                updated_at=timezone.now(),
            )
            if count != len(ids):
                raise ValidationError(
                    "Member admission changed concurrently. Please retry."
                )
        finally:
            ledger_actor.reset(actor_token)
            board_write.reset(token)
        return batch


class BoardApprovalMember(BoardHistory):
    board_approval = models.ForeignKey(
        BoardApproval, on_delete=models.PROTECT, related_name="items"
    )
    member = models.OneToOneField(
        "members.Member", on_delete=models.PROTECT, related_name="board_admission"
    )

    class Meta:
        default_permissions = ()

    def __str__(self):
        return f"{self.member} · {self.board_approval.board_approval_date}"
