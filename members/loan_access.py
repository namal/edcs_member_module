"""Current ledger ownership and assigned locations bound every loan record read."""

from django.core.exceptions import PermissionDenied
from django.db.models import Exists, OuterRef, Q
from .permissions import accessible_members, accessible_zonal_offices, assigned_lagers


def loan_members(actor):
    members = accessible_members(actor)
    if actor and actor.is_authenticated and actor.is_active and actor.is_superuser:
        return members
    # Registration can expose unassigned applicants. Loan records always need
    # an explicitly assigned current ledger, including historical obligations.
    return members.filter(lager_id__in=assigned_lagers(actor).values("pk"))


def loan_zonal_offices(actor):
    offices = accessible_zonal_offices(actor)
    if actor and actor.is_authenticated and actor.is_active and actor.is_superuser:
        return offices
    return offices.filter(pk__in=assigned_lagers(actor).values("zonal_office_id"))


def require_loan_zonal_office(actor, pk):
    if not loan_zonal_offices(actor).filter(pk=pk).exists():
        raise PermissionDenied(
            "Choose a zonal office with a ledger assigned to your account."
        )


def deduction_batches(actor):
    from .loan_models import LoanDeductionBatch, LoanDeductionLine

    batches = LoanDeductionBatch.objects.filter(
        zonal_office__in=loan_zonal_offices(actor)
    )
    if actor and actor.is_authenticated and actor.is_active and actor.is_superuser:
        return batches
    lines = LoanDeductionLine.objects.filter(
        batch_id=OuterRef("pk"), instalment__loan__member__in=loan_members(actor)
    )
    return batches.annotate(has_visible_loans=Exists(lines)).filter(
        Q(has_visible_loans=True) | Q(generated_by=actor)
    )
