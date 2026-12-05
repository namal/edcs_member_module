"""Common eligibility rule for member financial writes and entry APIs."""

from django.core.exceptions import ValidationError


def require_active_member(member):
    from .models import Member

    # Always consult the database; forms and queued approvals can hold stale objects.
    status, admitted = Member.objects.values_list("status", "member_admitted_date").get(
        pk=member.pk
    )
    from .lifecycle import validated_ledgers

    if (
        status != Member.Status.ACTIVE
        or admitted is None
        or not validated_ledgers(member).exists()
    ):
        raise ValidationError(
            "Only Active Members with Board Approval and a validated ledger assignment "
            "can perform financial transactions. Complete Board Approval and Ledger Assignment first."
        )
