"""Immutable, individually posted quarterly interest snapshots."""

from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator, MaxValueValidator
from django.db import models
from django.db.models.deletion import ProtectedError
from django.utils import timezone

from .ledger_tracking import LedgerTrackedModel
from .posting_policies import PostingQuerySet


class DepositInterestQuarter(LedgerTrackedModel):
    objects = PostingQuerySet.as_manager()
    year = models.ForeignKey(
        "members.DepositInterestYear",
        on_delete=models.PROTECT,
        related_name="posted_quarters",
    )
    member = models.ForeignKey(
        "members.Member", on_delete=models.PROTECT, related_name="interest_quarters"
    )
    payment_type = models.ForeignKey(
        "members.PaymentType",
        on_delete=models.PROTECT,
        related_name="interest_quarters",
    )
    payable_account = models.ForeignKey(
        "members.PaymentType",
        on_delete=models.PROTECT,
        related_name="payable_interest_quarters",
    )
    number = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(4)]
    )
    period_start = models.DateField()
    period_end = models.DateField()
    months = models.JSONField(default=list)
    eligible_months = models.PositiveSmallIntegerField(
        validators=[MaxValueValidator(3)]
    )
    calculation_balance = models.DecimalField(max_digits=24, decimal_places=2)
    annual_rate = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0")), MaxValueValidator(Decimal("100"))],
    )
    interest = models.DecimalField(
        max_digits=24, decimal_places=2, validators=[MinValueValidator(Decimal("0"))]
    )
    excluded = models.BooleanField(default=False)
    exclusion_reason = models.TextField(blank=True)
    ledger_transaction = models.OneToOneField(
        "members.PaymentTransaction",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="quarter_interest_posting",
    )
    posted_at = models.DateTimeField(default=timezone.now, editable=False)
    posted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        editable=False,
    )

    class Meta:
        default_permissions = ()
        ordering = ["period_start", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["member", "payment_type", "period_start"],
                name="unique_deposit_interest_quarter",
            ),
            models.UniqueConstraint(
                fields=["year", "number"], name="unique_interest_year_quarter"
            ),
            models.CheckConstraint(
                condition=models.Q(
                    number__gte=1,
                    number__lte=4,
                    eligible_months__lte=3,
                    period_end__gte=models.F("period_start"),
                    interest__gte=0,
                    annual_rate__gte=0,
                    annual_rate__lte=100,
                ),
                name="valid_interest_quarter_values",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(interest=0, ledger_transaction__isnull=True)
                    | models.Q(interest__gt=0, ledger_transaction__isnull=False)
                ),
                name="interest_quarter_has_posting",
            ),
        ]

    def __str__(self):
        return f"{self.member} · {self.payment_type} · {self.period_start} – {self.period_end}"

    def clean(self):
        super().clean()
        from .deposit_interest import add_months
        from datetime import timedelta

        if self.year_id and (
            self.member_id != self.year.member_id
            or self.payment_type_id != self.year.payment_type_id
        ):
            raise ValidationError(
                "The quarter must belong to its annual account record."
            )
        if self.year_id and self.number in (1, 2, 3, 4):
            start = add_months(self.year.year_start, (self.number - 1) * 3)
            if self.period_start != start or self.period_end != add_months(
                start, 3
            ) - timedelta(days=1):
                raise ValidationError(
                    "The quarter must cover the corresponding three-month period."
                )
        if self.payment_type_id and self.payable_account_id:
            if (
                self.payment_type.interest_payable_sub_account_id
                != self.payable_account_id
                or self.payable_account.payable_for_id != self.payment_type_id
            ):
                raise ValidationError(
                    "Interest must be posted to the main account's linked payable account."
                )
        if self.ledger_transaction_id:
            entry = self.ledger_transaction
            if (
                entry.member_id != self.member_id
                or entry.payment_type_id != self.payable_account_id
                or entry.credit != self.interest
                or entry.debit != 0
                or entry.transaction_date != self.period_end
                or entry.source != "interest"
            ):
                raise ValidationError(
                    "The interest transaction does not match the quarterly calculation."
                )

    def save(self, *args, **kwargs):
        if self.pk and type(self).objects.filter(pk=self.pk).exists():
            raise ValidationError(
                "Posted quarterly interest history cannot be changed."
            )
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ProtectedError(
            "Posted quarterly interest history must be retained.", [self]
        )
