"""Common eligibility rule for member financial writes and entry APIs."""

from django.core.exceptions import ValidationError


def require_active_member(member):
    from .models import Member

    # Always consult the database; forms and queued approvals can hold stale objects.
    status, admitted = Member.objects.values_list("status", "member_admitted_date").get(
        pk=member.pk
    )
    if status != Member.Status.ACTIVE or admitted is None:
        raise ValidationError(
            "Only Active Members can perform financial transactions. "
            "Applicants must complete Board Approval and have a valid Board Admission Date first."
        )
