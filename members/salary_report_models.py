"""Payroll report snapshots and deduction configuration; never financial postings."""

from contextvars import ContextVar
from uuid import uuid4
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models.deletion import ProtectedError

salary_write = ContextVar("salary_report_write", default=False)


def salary_reference():
    return "SD-" + uuid4().hex[:16].upper()


class SalaryReportQuerySet(models.QuerySet):
    def update(self, **kwargs):
        if not salary_write.get():
            raise ValidationError(
                "Use the salary report service to retain report history."
            )
        return super().update(**kwargs)

    def bulk_create(self, *args, **kwargs):
        if not salary_write.get():
            raise ValidationError("Use the salary report service.")
        return super().bulk_create(*args, **kwargs)

    def bulk_update(self, *args, **kwargs):
        if not salary_write.get():
            raise ValidationError("Use the salary report service.")
        return super().bulk_update(*args, **kwargs)

    def delete(self):
        raise ProtectedError("Deduction report history is retained.", self)


class SalaryRecord(models.Model):
    objects = SalaryReportQuerySet.as_manager()

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        if not salary_write.get():
            raise ValidationError("Use the salary report service.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ProtectedError("Deduction report history is retained.", [self])


class SalaryDeductionType(SalaryRecord):
    code = models.CharField(max_length=30, unique=True)
    name = models.CharField(max_length=120, unique=True)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        default_permissions = ()
        ordering = ["name", "pk"]

    def __str__(self):
        return self.name


class MemberSalaryDeduction(SalaryRecord):
    member = models.ForeignKey(
        "members.Member", on_delete=models.PROTECT, related_name="salary_deductions"
    )
    deduction_type = models.ForeignKey(SalaryDeductionType, on_delete=models.PROTECT)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    frequency = models.CharField(
        max_length=10,
        choices=[("recurring", "Recurring monthly"), ("one_time", "One time")],
    )
    effective_from = models.DateField()
    effective_to = models.DateField(null=True, blank=True)
    remarks = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        default_permissions = ()
        ordering = ["member__member_no", "effective_from", "pk"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(amount__gt=0), name="salary_other_positive"
            ),
            models.CheckConstraint(
                condition=models.Q(effective_to__isnull=True)
                | models.Q(effective_to__gte=models.F("effective_from")),
                name="salary_other_valid_dates",
            ),
            models.UniqueConstraint(
                fields=["member", "deduction_type", "effective_from"],
                name="salary_other_unique_start",
            ),
        ]

    def __str__(self):
        return f"{self.member} · {self.deduction_type}"

    def clean(self):
        super().clean()
        if self.effective_to and self.effective_to < self.effective_from:
            raise ValidationError("End date must be on or after the effective date.")
        if self.frequency == "one_time" and self.effective_to:
            raise ValidationError("One-time deductions use their effective date only.")


class SalaryDeductionReport(SalaryRecord):
    reference = models.CharField(
        max_length=24, unique=True, default=salary_reference, editable=False
    )
    batch_key = models.UUIDField(default=uuid4, editable=False)
    request_signature = models.CharField(max_length=64)
    month = models.DateField()
    zonal_office = models.ForeignKey(
        "members.OfficeLocation",
        on_delete=models.PROTECT,
        related_name="salary_reports",
    )
    office_snapshot = models.JSONField(default=dict)
    criteria = models.JSONField(default=dict, blank=True)
    status = models.CharField(
        max_length=12,
        choices=[
            ("draft", "Draft — verification"),
            ("finalised", "Finalised"),
            ("submitted", "Submitted"),
        ],
        default="draft",
    )
    total_members = models.PositiveIntegerField(default=0)
    total_contributions = models.DecimalField(
        max_digits=18, decimal_places=2, default=0
    )
    total_loans = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    total_additional = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    grand_total = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    source_signature = models.CharField(max_length=64)
    excluded_count = models.PositiveIntegerField(default=0)
    validation_errors = models.JSONField(default=list, blank=True)
    generated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="salary_reports_generated",
    )
    prepared_by = models.CharField(max_length=300)
    generated_at = models.DateTimeField(auto_now_add=True)
    finalised_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="salary_reports_finalised",
    )
    finalised_at = models.DateTimeField(null=True, blank=True)
    checked_by = models.CharField(max_length=300, blank=True)
    authorised_by = models.CharField(max_length=300, blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-generated_at", "-pk"]
        default_permissions = ("view", "add")
        verbose_name = "monthly salary deduction report"
        permissions = [
            ("finalise_salarydeductionreport", "Can finalise salary deduction reports"),
            (
                "submit_salarydeductionreport",
                "Can submit and email salary deduction reports",
            ),
            (
                "manage_salarydeductions",
                "Can manage additional salary deductions and deduction types",
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["batch_key", "zonal_office"],
                name="salary_report_unique_operation_zone",
            ),
            models.CheckConstraint(
                condition=models.Q(
                    total_contributions__gte=0,
                    total_loans__gte=0,
                    total_additional__gte=0,
                    grand_total=models.F("total_contributions")
                    + models.F("total_loans")
                    + models.F("total_additional"),
                ),
                name="salary_report_valid_totals",
            ),
        ]

    def __str__(self):
        return self.reference


class SalaryDeductionReportLine(SalaryRecord):
    report = models.ForeignKey(
        SalaryDeductionReport, on_delete=models.PROTECT, related_name="lines"
    )
    member = models.ForeignKey(
        "members.Member", on_delete=models.PROTECT, related_name="salary_report_lines"
    )
    month = models.DateField()
    is_finalised = models.BooleanField(default=False)
    member_snapshot = models.JSONField()
    breakdown = models.JSONField()
    contributions = models.DecimalField(max_digits=16, decimal_places=2)
    loans = models.DecimalField(max_digits=16, decimal_places=2)
    additional = models.DecimalField(max_digits=16, decimal_places=2)
    total = models.DecimalField(max_digits=16, decimal_places=2)

    class Meta:
        default_permissions = ()
        ordering = ["pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["report", "member"], name="salary_report_unique_member"
            ),
            models.UniqueConstraint(
                fields=["member", "month"],
                condition=models.Q(is_finalised=True),
                name="salary_final_member_month_once",
            ),
            models.CheckConstraint(
                condition=models.Q(
                    contributions__gte=0,
                    loans__gte=0,
                    additional__gte=0,
                    total=models.F("contributions")
                    + models.F("loans")
                    + models.F("additional"),
                ),
                name="salary_line_valid_total",
            ),
        ]

    def save(self, *args, **kwargs):
        if (
            self.pk
            and type(self).objects.filter(pk=self.pk, is_finalised=True).exists()
        ):
            raise ValidationError("Finalised member deductions cannot be edited.")
        return super().save(*args, **kwargs)


class SalaryLoanInstruction(SalaryRecord):
    line = models.ForeignKey(
        SalaryDeductionReportLine,
        on_delete=models.PROTECT,
        related_name="loan_instructions",
    )
    instalment = models.OneToOneField(
        "members.LoanInstalment",
        on_delete=models.PROTECT,
        related_name="salary_instruction",
    )
    amount = models.DecimalField(max_digits=16, decimal_places=2)

    class Meta:
        default_permissions = ()


class SalaryOtherInstruction(SalaryRecord):
    line = models.ForeignKey(
        SalaryDeductionReportLine,
        on_delete=models.PROTECT,
        related_name="other_instructions",
    )
    deduction = models.ForeignKey(
        MemberSalaryDeduction, on_delete=models.PROTECT, related_name="instructions"
    )
    month = models.DateField()
    one_time = models.BooleanField(default=False)
    amount = models.DecimalField(max_digits=14, decimal_places=2)

    class Meta:
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["deduction", "month"], name="salary_extra_month_once"
            ),
            models.UniqueConstraint(
                fields=["deduction"],
                condition=models.Q(one_time=True),
                name="salary_one_time_once",
            ),
        ]


class SalaryReportSubmission(SalaryRecord):
    report = models.ForeignKey(
        SalaryDeductionReport, on_delete=models.PROTECT, related_name="submissions"
    )
    operation_key = models.UUIDField(default=uuid4, unique=True)
    method = models.CharField(
        max_length=10, choices=[("email", "Email"), ("manual", "Manual submission")]
    )
    status = models.CharField(
        max_length=12,
        choices=[
            ("queued", "Queued"),
            ("sending", "Sending"),
            ("sent", "Sent"),
            ("failed", "Failed"),
            ("uncertain", "Delivery uncertain"),
        ],
    )
    recipient = models.EmailField(blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    error = models.CharField(max_length=500, blank=True)

    class Meta:
        default_permissions = ()
        ordering = ["-created_at", "-pk"]
