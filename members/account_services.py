"""Assign contribution snapshots using the same validation as individual plans."""

from django.core.exceptions import ValidationError
from django.db import transaction

from .models import Member, PaymentPlan, PaymentPlanTemplate
from .payment_forms import PaymentPlanForm
from .permissions import require_member_access, require_permission


@transaction.atomic
def assign_template(
    *, actor, members, template, agreement_date, replace_existing=False
):
    require_permission(actor, PaymentPlan, "add")
    if replace_existing:
        require_permission(actor, PaymentPlan, "change")
    template = PaymentPlanTemplate.objects.select_for_update().get(pk=template.pk)
    if not template.is_active:
        raise ValidationError("Choose an active template.")
    # Lock in member order to serialize individual and bulk plan creation.
    member_ids = list(members.order_by("pk").values_list("pk", flat=True))
    locked = Member.objects.select_for_update().filter(pk__in=member_ids).order_by("pk")
    created = updated = skipped = 0
    for member in locked:
        require_member_access(actor, member.pk, lock=True)
        plan = PaymentPlan.objects.filter(member=member).first()
        if plan and not replace_existing:
            skipped += 1
            continue
        form = PaymentPlanForm(
            {
                "apply_template": str(template.pk),
                "agreement_date": agreement_date.isoformat(),
            },
            member=member,
            instance=plan,
            user=actor,
        )
        if not form.is_valid():
            details = "; ".join(
                f"{name}: {', '.join(errors)}" for name, errors in form.errors.items()
            )
            raise ValidationError(f"{member.member_no}: {details}")
        form.save()
        if plan:
            updated += 1
        else:
            created += 1
    return created, updated, skipped
