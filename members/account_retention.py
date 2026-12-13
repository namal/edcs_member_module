"""Retain account identities and configuration; use availability instead of deletion."""

from django.db.models.deletion import ProtectedError

DISABLE_ONLY_MODELS = (
    "AccountType",
    "PaymentType",
    "PaymentPlanTemplate",
    "Child",
    "ChildDepositType",
    "ChildDeposit",
    "FixDepositPolicy",
    "FixDepositAccount",
    "LoanMaster",
    "LoanAccount",
)


def prevent_account_delete(sender, instance, **kwargs):
    raise ProtectedError(
        f"{instance._meta.verbose_name.capitalize()} records cannot be deleted. Disable the record instead.",
        [instance],
    )


class DisableOnlyAdminMixin:
    def has_delete_permission(self, request, obj=None):
        return False
