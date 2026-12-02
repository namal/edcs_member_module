"""Common account categories for deposit, loan and interest-payable subaccounts."""

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.utils.text import slugify
from uuid import uuid4


def payable_name(name):
    name = name.strip()
    if name.lower().endswith(" account"):
        name = name[:-8].rstrip()
    suffix = " Interest Payable account"
    if len(name) + len(suffix) > 150:
        from hashlib import sha256

        digest = sha256(name.encode()).hexdigest()[:8]
        name = f"{name[:150 - len(suffix) - 10]}-{digest}"
    return f"{name}{suffix}"


class AccountType(models.Model):
    class Kind(models.TextChoices):
        DEPOSIT = "deposit", "Deposit"
        LOAN = "loan", "Loan"
        SHARE = "share", "Share"
        PAYABLE = "interest_payable", "Interest payable"
        OTHER = "other", "Other account"

    code = models.CharField(max_length=40, unique=True, blank=True)
    name = models.CharField(max_length=150, unique=True)
    description = models.TextField(blank=True)
    kind = models.CharField(max_length=20, choices=Kind.choices, default=Kind.DEPOSIT)
    create_interest_payable = models.BooleanField(
        "Create an interest payable account",
        default=False,
        help_text="Creates a separate interest-payable account type and matching branch subaccounts.",
    )
    payable_for = models.OneToOneField(
        "self",
        null=True,
        blank=True,
        editable=False,
        on_delete=models.PROTECT,
        related_name="interest_payable_account",
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name", "pk"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(payable_for__isnull=True)
                    & ~models.Q(kind="interest_payable")
                )
                | models.Q(
                    kind="interest_payable",
                    create_interest_payable=False,
                    payable_for__isnull=False,
                ),
                name="account_type_valid_payable",
            ),
        ]

    def __str__(self):
        return self.name

    def clean(self):
        super().clean()
        self.name = self.name.strip()
        conflicts = type(self).objects.filter(name=payable_name(self.name))
        if self.pk:
            conflicts = conflicts.exclude(payable_for_id=self.pk)
        if self.create_interest_payable and conflicts.exists():
            raise ValidationError(
                {
                    "create_interest_payable": "An unrelated account already uses the generated payable name."
                }
            )
        if self.kind == self.Kind.PAYABLE and self.create_interest_payable:
            raise ValidationError(
                {
                    "create_interest_payable": "An interest payable account cannot create another payable account."
                }
            )
        if self.kind == self.Kind.PAYABLE and not self.payable_for_id:
            raise ValidationError(
                {
                    "kind": "A payable account type must be generated for a main deposit account type."
                }
            )
        if self.payable_for_id and self.payable_for.kind != self.Kind.DEPOSIT:
            raise ValidationError(
                {
                    "payable_for": "A payable account must belong to a deposit account type."
                }
            )
        if self.create_interest_payable and self.kind != self.Kind.DEPOSIT:
            raise ValidationError(
                {
                    "create_interest_payable": "Only deposit accounts can create interest payable accounts."
                }
            )
        if self.pk:
            original_parent = (
                type(self)
                .objects.filter(pk=self.pk)
                .values_list("payable_for_id", flat=True)
                .first()
            )
            if original_parent != self.payable_for_id:
                raise ValidationError(
                    "A payable account's main deposit type cannot be changed."
                )
        if self.payable_for_id and self.kind != self.Kind.PAYABLE:
            raise ValidationError(
                {
                    "kind": "A generated interest payable account must retain its account kind."
                }
            )
        if self.pk:
            previous = type(self).objects.get(pk=self.pk)
            if previous.kind != self.kind and (
                self.sub_accounts.exists()
                or type(self).objects.filter(payable_for=self).exists()
            ):
                raise ValidationError(
                    {"kind": "An account type with subaccounts cannot change kind."}
                )

    @transaction.atomic
    def save(self, *args, **kwargs):
        if self.pk:
            type(self).objects.select_for_update().filter(pk=self.pk).first()
        if not self.code:
            self.code = (
                f"{slugify(self.name)[:25] or 'account'}-{uuid4().hex[:10]}".upper()
            )
        self.clean()
        result = super().save(*args, **kwargs)
        if self.create_interest_payable:
            payable, created = type(self).objects.get_or_create(
                payable_for=self,
                defaults={"name": payable_name(self.name), "kind": self.Kind.PAYABLE},
            )
            if not created and payable.name != payable_name(self.name):
                payable.name = payable_name(self.name)
                payable.save(update_fields=["name"])
            for sub_account in self.sub_accounts.filter(
                interest_payable_sub_account__isnull=True
            ):
                sub_account.ensure_interest_payable()
        return result
