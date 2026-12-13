"""Independent internal-account transfers with retained approvals and paired postings."""

from contextvars import ContextVar
from uuid import uuid4
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models.deletion import ProtectedError
from .ledger_tracking import LedgerTrackedModel

transfer_write = ContextVar("account_transfer_write", default=False)


def transfer_reference():
    return "AT-" + uuid4().hex[:20].upper()


class TransferQuerySet(models.QuerySet):
    def bulk_create(self, *args, **kwargs):
        raise ValidationError(
            "Save account transfer records individually through the service."
        )

    def bulk_update(self, *args, **kwargs):
        raise ValidationError(
            "Save account transfer records individually through the service."
        )

    def update(self, **kwargs):
        if not transfer_write.get():
            raise ValidationError(
                "Use Account-to-Account Transfer to retain approvals and history."
            )
        return super().update(**kwargs)

    def delete(self):
        raise ProtectedError("Account transfer history must be retained.", self)


class TransferRecord(models.Model):
    objects = TransferQuerySet.as_manager()

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        if not transfer_write.get():
            raise ValidationError("Use the account transfer service.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ProtectedError("Account transfer history must be retained.", [self])


class AccountTransferPolicy(TransferRecord):
    account = models.OneToOneField(
        "members.PaymentType", on_delete=models.PROTECT, related_name="transfer_policy"
    )
    allow_source = models.BooleanField(default=False)
    allow_destination = models.BooleanField(default=True)
    frozen = models.BooleanField(default=False)
    minimum_balance = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    allow_edcs_recovery = models.BooleanField(default=False)
    require_documents = models.BooleanField(default=False)

    class Meta:
        default_permissions = ()
        constraints = [
            models.CheckConstraint(
                condition=models.Q(minimum_balance__gte=0),
                name="transfer_policy_minimum_nonnegative",
            )
        ]

    def __str__(self):
        return str(self.account)


class AccountTransfer(TransferRecord, LedgerTrackedModel):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        PENDING = "pending", "Pending Approval"
        APPROVED = "approved", "Approved"
        COMPLETED = "completed", "Completed"
        REJECTED = "rejected", "Rejected"
        REVERSED = "reversed", "Reversed"

    reference = models.CharField(
        max_length=24, unique=True, default=transfer_reference, editable=False
    )
    operation_key = models.UUIDField(default=uuid4, unique=True, editable=False)
    member = models.ForeignKey(
        "members.Member", on_delete=models.PROTECT, related_name="account_transfers"
    )
    ledger = models.ForeignKey(
        "members.MemberLedger",
        on_delete=models.PROTECT,
        related_name="account_transfers",
    )
    transfer_date = models.DateField()
    from_account = models.ForeignKey(
        "members.PaymentType",
        on_delete=models.PROTECT,
        related_name="outgoing_transfers",
    )
    to_account = models.ForeignKey(
        "members.PaymentType",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="incoming_transfers",
    )
    to_loan = models.ForeignKey(
        "members.LoanAccount",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="incoming_account_transfers",
    )
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    reason = models.TextField()
    remarks = models.TextField(blank=True)
    initiated_by_edcs = models.BooleanField(default=False)
    authorization_reference = models.CharField(max_length=250, blank=True)
    snapshot = models.JSONField(default=dict)
    status = models.CharField(
        max_length=12, choices=Status.choices, default=Status.DRAFT
    )
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="requested_account_transfers",
    )
    hierarchy = models.ForeignKey(
        "members.ApprovalHierarchy", null=True, blank=True, on_delete=models.PROTECT
    )
    approval_steps = models.JSONField(default=list, blank=True)
    approval_step = models.PositiveSmallIntegerField(default=0)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="approved_account_transfers",
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    source_entry = models.OneToOneField(
        "members.PaymentTransaction",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="outgoing_account_transfer",
    )
    destination_entry = models.OneToOneField(
        "members.PaymentTransaction",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="incoming_account_transfer",
    )
    loan_repayment = models.OneToOneField(
        "members.LoanRepayment",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="account_transfer",
    )
    reversal_status = models.CharField(
        max_length=12,
        blank=True,
        choices=[
            ("pending", "Pending reversal approval"),
            ("approved", "Approved reversal"),
            ("completed", "Reversal completed"),
            ("rejected", "Reversal rejected"),
        ],
    )
    reversal_date = models.DateField(null=True, blank=True)
    reversal_reason = models.TextField(blank=True)
    reversal_requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="requested_account_transfer_reversals",
    )
    reversal_approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="approved_account_transfer_reversals",
    )
    reversal_steps = models.JSONField(default=list, blank=True)
    reversal_step = models.PositiveSmallIntegerField(default=0)
    source_reversal = models.OneToOneField(
        "members.PaymentTransaction",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="source_account_transfer_reversal",
    )
    destination_reversal = models.OneToOneField(
        "members.PaymentTransaction",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="destination_account_transfer_reversal",
    )
    loan_reversal = models.OneToOneField(
        "members.LoanRepayment",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="reversed_account_transfer",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        default_permissions = ("view", "add", "change")
        permissions = (
            ("submit_accounttransfer", "Submit account transfer for approval"),
            ("approve_accounttransfer", "Approve account transfer"),
            ("reject_accounttransfer", "Reject account transfer"),
            ("reverse_accounttransfer", "Request/review account transfer reversal"),
            ("history_accounttransfer", "View account transfer history"),
            ("export_accounttransfer", "Export account transfer reports"),
            (
                "manage_accounttransferpolicy",
                "Manage transfer policies and approval levels",
            ),
        )
        constraints = [
            models.CheckConstraint(
                condition=models.Q(amount__gt=0), name="account_transfer_positive"
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(to_account__isnull=False, to_loan__isnull=True)
                    & ~models.Q(from_account=models.F("to_account"))
                )
                | models.Q(to_account__isnull=True, to_loan__isnull=False),
                name="account_transfer_one_destination",
            ),
        ]

    def __str__(self):
        return self.reference


class AccountTransferEvent(TransferRecord):
    transfer = models.ForeignKey(
        AccountTransfer, on_delete=models.PROTECT, related_name="events"
    )
    action = models.CharField(max_length=40)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    reason = models.TextField(blank=True)
    snapshot = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "pk"]
        default_permissions = ()


class AccountTransferDocument(TransferRecord):
    transfer = models.ForeignKey(
        AccountTransfer, on_delete=models.PROTECT, related_name="documents"
    )
    filename = models.CharField(max_length=255)
    content_type = models.CharField(max_length=100)
    content = models.BinaryField()
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        default_permissions = ()
