"""Correct undated memberships without changing financial or approval history."""

import json

import django.db.models.deletion
from django.core.serializers.json import DjangoJSONEncoder
from django.db import migrations, models
from django.utils import timezone


def correction_snapshot(member):
    values = {}
    for field in member._meta.concrete_fields:
        value = getattr(member, field.attname)
        display = (
            getattr(member, f"get_{field.name}_display")() if field.choices else value
        )
        values[field.name] = {
            "label": str(field.verbose_name),
            "value": value,
            "display": display,
        }
    return json.loads(json.dumps(values, cls=DjangoJSONEncoder))


def correct_undated_memberships(apps, schema_editor):
    alias = schema_editor.connection.alias
    Member = apps.get_model("members", "Member")
    Period = apps.get_model("members", "MemberActivePeriod")
    MemberAudit = apps.get_model("members", "MemberAuditEvent")
    Audit = apps.get_model("members", "AuditLog")
    now = timezone.now()
    actor_name = "System: Board Admission Date correction"
    for member in (
        Member.objects.using(alias)
        .filter(member_admitted_date__isnull=True)
        .order_by("pk")
        .iterator()
    ):
        scope = dict(
            member_pk=member.pk,
            district_pk=member.district_id,
            lager_pk=member.lager_id,
            zonal_office_pk=member.office_location_id,
        )
        # Retain old periods, closing invalid active membership so the real Board
        # approval can open a new period on the same original ledger.
        for period in Period.objects.using(alias).filter(
            member_id=member.pk, ended_at__isnull=True
        ):
            ended_at = max(now, period.started_at)
            Period.objects.using(alias).filter(pk=period.pk).update(ended_at=ended_at)
            Audit.objects.using(alias).create(
                module="boardapproval",
                module_label="Board Approvals",
                source_model="members.memberactiveperiod",
                source_id=period.pk,
                record_label=f"Closed undated membership period for {member.member_no}",
                action="corrected",
                actor_name=actor_name,
                occurred_at=now,
                before={"ended_at": {"label": "Ended at", "value": None}},
                after={
                    "ended_at": {"label": "Ended at", "value": ended_at.isoformat()}
                },
                changes=[
                    {
                        "field": "ended_at",
                        "label": "Ended at",
                        "before": None,
                        "after": ended_at.isoformat(),
                    }
                ],
                origin="board_admission_period_0046",
                origin_id=period.pk,
                **scope,
            )
        if member.status == "applicant":
            continue
        before = correction_snapshot(member)
        previous = member.status
        member.status = "applicant"
        Member.objects.using(alias).filter(pk=member.pk).update(
            status="applicant", updated_at=now
        )
        member.updated_at = now
        after = correction_snapshot(member)
        MemberAudit.objects.using(alias).create(
            member_pk=member.pk,
            member_no=member.member_no,
            member_name=member.full_name,
            district_id=member.district_id,
            lager_id=member.lager_id,
            action="updated",
            actor_name=actor_name,
            before=before,
            after=after,
            changes=[
                {
                    "field": "status",
                    "label": "Status",
                    "before": before["status"]["display"],
                    "after": "Applicant",
                }
            ],
        )
        Audit.objects.using(alias).create(
            module="member",
            module_label="Members",
            source_model="members.member",
            source_id=member.pk,
            record_label=f"{member.member_no} · {member.full_name}",
            action="updated",
            actor_name=actor_name,
            occurred_at=now,
            before=before,
            after=after,
            changes=[
                {
                    "field": "status",
                    "label": "Status",
                    "before": previous,
                    "after": "applicant",
                }
            ],
            origin="board_admission_status_0046",
            origin_id=member.pk,
            **scope,
        )


class Migration(migrations.Migration):
    dependencies = [("members", "0045_applicant_board_activation")]

    operations = [
        migrations.AlterField(
            model_name="boardapprovalmember",
            name="member",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="board_admissions",
                to="members.member",
            ),
        ),
        migrations.AddConstraint(
            model_name="boardapprovalmember",
            constraint=models.UniqueConstraint(
                fields=("board_approval", "member"), name="board_batch_member_unique"
            ),
        ),
        # Reversing schema must not reinstate known-invalid membership statuses.
        migrations.RunPython(correct_undated_memberships, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="member",
            constraint=models.CheckConstraint(
                condition=models.Q(status="applicant")
                | models.Q(member_admitted_date__isnull=False),
                name="member_status_requires_board_date",
            ),
        ),
    ]
