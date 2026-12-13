"""General member loans, verified opening balances and append-only receipts."""

from contextvars import ContextVar
from uuid import uuid4
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator, MaxValueValidator
from django.db import models
from django.db.models.deletion import ProtectedError
from django.utils import timezone
from .ledger_tracking import LedgerTrackedModel

loan_write = ContextVar("loan_service_write", default=False)


def loan_reference():
    return "LN-" + uuid4().hex[:16].upper()


class LoanMaster(models.Model):
    code = models.CharField(max_length=30, unique=True)
    name = models.CharField(max_length=150, unique=True)
    amount = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    period_months = models.PositiveSmallIntegerField(null=True, blank=True)
    interest_rate = models.DecimalField(
        max_digits=7,
        decimal_places=4,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    rate_frequency = models.CharField(
        max_length=10,
        choices=[("annual", "Annual"), ("monthly", "Monthly")],
        default="annual",
    )
    calculation_method = models.CharField(
        max_length=10,
        choices=[("flat", "Flat rate"), ("reducing", "Reducing balance")],
        default="flat",
    )
    repayment_structure = models.CharField(
        max_length=20,
        choices=[("equal_principal", "Equal principal")],
        default="equal_principal",
    )
    allow_multiple = models.BooleanField(default=True)
    allow_additional_payments = models.BooleanField(default=True)
    allow_early_settlement = models.BooleanField(default=True)
    waive_future_interest_on_settlement = models.BooleanField(default=False)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name", "pk"]
        default_permissions = ("view", "add", "change")
        constraints = [
            models.CheckConstraint(
                condition=(models.Q(amount__isnull=True) | models.Q(amount__gt=0))
                & (
                    models.Q(period_months__isnull=True)
                    | models.Q(period_months__gte=1, period_months__lte=1200)
                )
                & models.Q(interest_rate__gte=0, interest_rate__lte=100),
                name="loan_master_valid_terms",
            )
        ]

    def __str__(self):
        return f"{self.code} · {self.name}"

    @property
    def calculation(self):
        from .loan_calculations import calculate_schedule

        return calculate_schedule(
            self.amount,
            self.period_months,
            self.interest_rate,
            self.rate_frequency,
            self.calculation_method,
            self.repayment_structure,
        )

    def clean(self):
        super().clean()
        self.code = self.code.strip().upper()
        if self.amount is not None and self.period_months is not None:
            self.calculation

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)


class LoanHistoryQuerySet(models.QuerySet):
    def update(self, **kwargs):
        if not loan_write.get():
            raise ValidationError(
                "Use the loan service to retain financial and approval history."
            )
        return super().update(**kwargs)

    def bulk_create(self, *args, **kwargs):
        if not loan_write.get():
            raise ValidationError("Use the loan service.")
        return super().bulk_create(*args, **kwargs)

    def bulk_update(self, *args, **kwargs):
        if not loan_write.get():
            raise ValidationError("Use the loan service.")
        return super().bulk_update(*args, **kwargs)

    def delete(self):
        raise ProtectedError("Loan and repayment history must be retained.", self)


class LoanRecord(models.Model):
    objects = LoanHistoryQuerySet.as_manager()

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        if not loan_write.get():
            raise ValidationError("Use the loan service to record this operation.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ProtectedError("Loan history must be retained.", [self])


class LoanAccount(LoanRecord):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        PENDING = "pending", "Pending Approval"
        APPROVED = "approved", "Approved"
        ACTIVE = "active", "Active"
        OVERDUE = "overdue", "Overdue"
        SUSPENDED = "suspended", "Suspended"
        SETTLED = "settled", "Settled"
        CANCELLED = "cancelled", "Cancelled"

    reference = models.CharField(
        max_length=24, unique=True, default=loan_reference, editable=False
    )
    account_number = models.CharField(
        max_length=100, unique=True, null=True, blank=True
    )
    department_record = models.BooleanField(default=False, editable=False)
    operation_key = models.UUIDField(unique=True, default=uuid4, editable=False)
    member = models.ForeignKey(
        "members.Member", on_delete=models.PROTECT, related_name="loans"
    )
    ledger = models.ForeignKey(
        "members.MemberLedger", on_delete=models.PROTECT, related_name="loans"
    )
    product = models.ForeignKey(
        LoanMaster, on_delete=models.PROTECT, related_name="accounts"
    )
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    period_months = models.PositiveSmallIntegerField()
    interest_rate = models.DecimalField(max_digits=7, decimal_places=4)
    rate_frequency = models.CharField(max_length=10)
    calculation_method = models.CharField(max_length=10)
    repayment_structure = models.CharField(max_length=20, default="equal_principal")
    product_snapshot = models.JSONField(default=dict)
    status = models.CharField(
        max_length=12, choices=Status.choices, default=Status.DRAFT
    )
    is_active = models.BooleanField("Account enabled", default=True)
    approval_date = models.DateField(null=True, blank=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="approved_member_loans",
    )
    disbursed_on = models.DateField(null=True, blank=True)
    first_repayment_date = models.DateField()
    monthly_principal = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    monthly_interest = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    first_installment = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(0)],
    )
    first_interest = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(0)],
    )
    monthly_payment = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    total_interest = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    outstanding_principal = models.DecimalField(
        max_digits=14, decimal_places=2, default=0
    )
    outstanding_interest = models.DecimalField(
        max_digits=14, decimal_places=2, default=0
    )
    outstanding_charges = models.DecimalField(
        max_digits=14, decimal_places=2, default=0
    )
    is_migrated = models.BooleanField(default=False)
    existing_reference = models.CharField(max_length=100, blank=True)
    original_issued_on = models.DateField(null=True, blank=True)
    migration_date = models.DateField(null=True, blank=True)
    opening_principal = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    opening_interest = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    opening_overdue = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    remaining_months_at_migration = models.PositiveSmallIntegerField(
        null=True, blank=True
    )
    migration_monthly_principal = models.DecimalField(
        max_digits=14, decimal_places=2, default=0
    )
    migration_monthly_interest = models.DecimalField(
        max_digits=14, decimal_places=2, default=0
    )
    approval_steps = models.JSONField(default=list, blank=True)
    approval_step = models.PositiveSmallIntegerField(default=0)
    hierarchy = models.ForeignKey(
        "members.ApprovalHierarchy", on_delete=models.PROTECT, null=True, blank=True
    )
    schedule_version = models.PositiveIntegerField(default=1)
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_member_loans",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        default_permissions = ("view", "add", "change")
        permissions = [
            ("approve_loanaccount", "Can approve member loans and opening balances"),
            ("disburse_loanaccount", "Can disburse approved member loans"),
            ("override_loanrate", "Can propose member-specific loan interest rates"),
            ("reschedule_loanaccount", "Can propose loan amendments and rescheduling"),
            ("waive_loaninterest", "Can approve early-settlement interest waivers"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["member", "product", "existing_reference"],
                condition=~models.Q(existing_reference=""),
                name="unique_existing_member_loan",
            ),
            models.CheckConstraint(
                condition=models.Q(
                    amount__gt=0,
                    period_months__gte=1,
                    period_months__lte=1200,
                    interest_rate__gte=0,
                    interest_rate__lte=100,
                    outstanding_principal__gte=0,
                    outstanding_interest__gte=0,
                    outstanding_charges__gte=0,
                ),
                name="loan_account_valid_balances",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(first_installment__isnull=True)
                    | models.Q(first_installment__gte=0)
                )
                & (
                    models.Q(first_interest__isnull=True)
                    | models.Q(first_interest__gte=0)
                ),
                name="loan_first_payment_valid_amounts",
            ),
            models.CheckConstraint(
                condition=models.Q(department_record=False)
                | (
                    models.Q(
                        account_number__isnull=False,
                        approval_date__isnull=False,
                        monthly_principal__gt=0,
                        monthly_interest__gte=0,
                        monthly_payment=models.F("monthly_principal")
                        + models.F("monthly_interest"),
                    )
                    & ~models.Q(account_number="")
                ),
                name="loan_department_valid_details",
            ),
        ]

    def __str__(self):
        return self.account_number or self.reference

    @property
    def loan_name(self):
        return self.product_snapshot.get("name") or self.product.name

    @property
    def outstanding_total(self):
        return (
            self.outstanding_principal
            + self.outstanding_interest
            + self.outstanding_charges
        )

    @property
    def remaining_months(self):
        return (
            self.instalments.filter(is_current=True, number__gt=0)
            .filter(
                models.Q(principal__gt=models.F("principal_received"))
                | models.Q(
                    interest__gt=models.F("interest_received")
                    + models.F("interest_waived")
                )
                | models.Q(charges__gt=models.F("charges_received"))
            )
            .count()
        )

    @property
    def effective_status(self):
        if self.status in ("active", "overdue") and any(
            row.outstanding > 0 and row.due_date < timezone.localdate()
            for row in self.instalments.filter(is_current=True)
        ):
            return "Overdue"
        return self.get_status_display()


class LoanInstalment(LoanRecord):
    loan = models.ForeignKey(
        LoanAccount, on_delete=models.PROTECT, related_name="instalments"
    )
    version = models.PositiveIntegerField(default=1)
    is_current = models.BooleanField(default=True)
    number = models.PositiveSmallIntegerField()
    due_date = models.DateField()
    opening_principal = models.DecimalField(max_digits=14, decimal_places=2)
    principal = models.DecimalField(max_digits=14, decimal_places=2)
    interest = models.DecimalField(max_digits=14, decimal_places=2)
    charges = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    closing_principal = models.DecimalField(max_digits=14, decimal_places=2)
    principal_received = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    interest_received = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    charges_received = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    interest_waived = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    received_on = models.DateField(null=True, blank=True)

    class Meta:
        default_permissions = ()
        ordering = ["due_date", "number", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["loan", "version", "number"],
                name="unique_loan_schedule_instalment",
            ),
            models.CheckConstraint(
                condition=models.Q(
                    principal__gte=0,
                    interest__gte=0,
                    charges__gte=0,
                    principal_received__gte=0,
                    interest_received__gte=0,
                    charges_received__gte=0,
                    interest_waived__gte=0,
                    principal_received__lte=models.F("principal"),
                    interest_received__lte=models.F("interest")
                    - models.F("interest_waived"),
                    charges_received__lte=models.F("charges"),
                ),
                name="loan_instalment_valid_receipts",
            ),
        ]

    @property
    def total(self):
        return self.principal + self.interest + self.charges

    @property
    def received(self):
        return self.principal_received + self.interest_received + self.charges_received

    @property
    def outstanding(self):
        return self.total - self.received - self.interest_waived

    @property
    def payment_status(self):
        if self.outstanding == 0:
            return "Paid"
        if self.received:
            return "Partially Paid"
        if self.due_date < timezone.localdate():
            return "Overdue"
        return "Pending"


class LoanRepayment(LoanRecord, LedgerTrackedModel):
    loan = models.ForeignKey(
        LoanAccount, on_delete=models.PROTECT, related_name="postings"
    )
    operation_key = models.UUIDField(unique=True, default=uuid4, editable=False)
    kind = models.CharField(
        max_length=16,
        choices=[
            ("disbursement", "Disbursement"),
            ("repayment", "Repayment received"),
            ("reversal", "Approved repayment reversal"),
            ("waiver", "Approved interest waiver"),
            ("recovery", "Approved loan recovery"),
            ("reschedule", "Approved rescheduling"),
        ],
    )
    posted_on = models.DateField()
    principal = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    interest = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    charges = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    reference = models.CharField(max_length=100, blank=True)
    remarks = models.TextField(blank=True)
    details = models.JSONField(default=dict, blank=True)
    posted_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    posted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        default_permissions = ("view", "add")
        ordering = ["-posted_on", "-pk"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(principal__gte=0, interest__gte=0, charges__gte=0),
                name="loan_posting_nonnegative",
            ),
            models.UniqueConstraint(
                fields=["loan"],
                condition=models.Q(kind="disbursement"),
                name="one_member_loan_disbursement",
            ),
        ]

    def __str__(self):
        return f"{self.loan.reference} · {self.get_kind_display()} · {self.posted_on}"

    @property
    def source_module(self):
        return self.details.get("source_module") or (
            "receive_contribution"
            if hasattr(self, "receipt_allocation")
            else "member_loans"
        )

    @property
    def source_label(self):
        return {
            "member_loans": "Member Loans",
            "receive_contribution": "Receive Contribution",
            "debit_credit": "Debit / Credit",
            "account_transfer": "Account-to-Account Transfer",
        }.get(self.source_module, "Member Loans")

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError(
                "Loan financial postings cannot be edited. Use an approved correction."
            )
        return super().save(*args, **kwargs)


class LoanAllocation(LoanRecord):
    # Replaced allocations remain available for financial audit.
    is_current = models.BooleanField(default=True)
    posting = models.ForeignKey(
        LoanRepayment, on_delete=models.PROTECT, related_name="allocations"
    )
    instalment = models.ForeignKey(
        LoanInstalment, on_delete=models.PROTECT, related_name="allocations"
    )
    principal = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    interest = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    charges = models.DecimalField(max_digits=14, decimal_places=2, default=0)

    class Meta:
        default_permissions = ()


class LoanApprovalDecision(LoanRecord):
    loan = models.ForeignKey(
        LoanAccount, on_delete=models.PROTECT, related_name="decisions"
    )
    action = models.CharField(max_length=30)
    previous_status = models.CharField(max_length=12)
    updated_status = models.CharField(max_length=12)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    occurred_at = models.DateTimeField(auto_now_add=True)
    approval_date = models.DateField(null=True, blank=True)
    reason = models.TextField(blank=True)
    step = models.PositiveSmallIntegerField(default=0)
    snapshot = models.JSONField(default=dict)

    class Meta:
        default_permissions = ()
        ordering = ["occurred_at", "pk"]


class LoanMigrationBatch(LoanRecord):
    filename = models.CharField(max_length=255)
    fingerprint = models.CharField(max_length=64, unique=True)
    rows = models.JSONField(default=list)
    errors = models.JSONField(default=list)
    imported_count = models.PositiveIntegerField(default=0)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        default_permissions = ("view", "add")
        ordering = ["-created_at", "-pk"]


class LoanDeductionBatch(LoanRecord):
    month = models.DateField()
    zonal_office = models.ForeignKey("members.OfficeLocation", on_delete=models.PROTECT)
    generated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    generated_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        default_permissions = ("view", "add")
        constraints = [
            models.UniqueConstraint(
                fields=["month", "zonal_office"],
                name="unique_loan_deduction_month_zone",
            )
        ]
        ordering = ["-month", "zonal_office_id"]


class LoanDeductionLine(LoanRecord):
    batch = models.ForeignKey(
        LoanDeductionBatch, on_delete=models.PROTECT, related_name="lines"
    )
    instalment = models.ForeignKey(
        LoanInstalment, on_delete=models.PROTECT, related_name="deduction_lines"
    )
    principal = models.DecimalField(max_digits=14, decimal_places=2)
    interest = models.DecimalField(max_digits=14, decimal_places=2)
    charges = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    payroll_snapshot = models.JSONField(default=dict)

    class Meta:
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["instalment"], name="unique_scheduled_loan_deduction"
            )
        ]

    @property
    def total(self):
        return self.principal + self.interest + self.charges


class LoanAmendment(LoanRecord):
    loan = models.ForeignKey(
        LoanAccount, on_delete=models.PROTECT, related_name="amendments"
    )
    period_months = models.PositiveSmallIntegerField()
    interest_rate = models.DecimalField(max_digits=7, decimal_places=4)
    first_repayment_date = models.DateField()
    reason = models.TextField()
    balance_snapshot = models.JSONField()
    status = models.CharField(max_length=12, default="pending")
    approval_steps = models.JSONField(default=list, blank=True)
    approval_step = models.PositiveSmallIntegerField(default=0)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="loan_amendments_proposed",
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="loan_amendments_approved",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    approved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        default_permissions = ()
