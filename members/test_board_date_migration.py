"""Repair legacy admission dates without losing accounts, periods or decisions."""

from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db import connection, transaction, IntegrityError
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase
from django.utils import timezone


class BoardDateMigrationTests(TransactionTestCase):
    def migrate(self, target):
        executor = MigrationExecutor(connection)
        executor.migrate(target)
        return executor.loader.project_state(target).apps

    def tearDown(self):
        self.migrate(MigrationExecutor(connection).loader.graph.leaf_nodes("members"))
        super().tearDown()

    def test_undated_members_are_corrected_and_gayathri_can_be_approved(self):
        old = self.migrate([("members", "0045_applicant_board_activation")])
        Branch = old.get_model("members", "District")
        branch = Branch.objects.create(
            code="BD-DATE", name="Board date branch", province="Western"
        )
        office = old.get_model("members", "OfficeLocation").objects.create(
            district=branch, name="Board date zone", code="BD-DATE-Z"
        )
        Member = old.get_model("members", "Member")
        rows = []
        for index, status in enumerate(
            ("active", "inactive", "retired", "pending", "applicant", "active")
        ):
            member = Member.objects.create(
                district=branch,
                office_location=office,
                full_name=(
                    "Gayathri" if index == 0 else f"Date correction member {index}"
                ),
                member_no=f"DATE-{index}",
                nic_no=f"90123456{index}V",
                status=status,
            )
            rows.append(member)
        dated = Member.objects.create(
            district=branch,
            office_location=office,
            full_name="Already admitted",
            member_no="DATE-VALID",
            nic_no="901234569V",
            status="active",
            member_admitted_date=date(2020, 1, 1),
        )
        user = old.get_model("auth", "User").objects.create(
            username="date-board-admin", is_superuser=True
        )
        old_board = old.get_model("members", "BoardApproval").objects.create(
            board_approval_date=date(2020, 1, 1), recorded_by=user
        )
        old_link = old.get_model("members", "BoardApprovalMember").objects.create(
            board_approval=old_board, member=rows[-1]
        )
        ledgers = []
        for member in (rows[0], rows[-1]):
            ledger = old.get_model("members", "MemberLedger").objects.create(
                member=member, district=branch, zonal_office=office
            )
            ledgers.append(ledger)
            old.get_model("members", "MemberActivePeriod").objects.create(
                member=member,
                ledger=ledger,
                started_at=timezone.now() - timedelta(days=10),
            )
        account_type = old.get_model("members", "AccountType").objects.create(
            code="BD-DATE-T", name="Date correction category"
        )
        account = old.get_model("members", "PaymentType").objects.create(
            account_type=account_type, name="Date correction deposit"
        )
        entry = old.get_model("members", "PaymentTransaction").objects.create(
            member=rows[0],
            payment_type=account,
            transaction_date=date(2020, 1, 1),
            credit=Decimal("1250.50"),
        )
        original_transaction = (
            old.get_model("members", "PaymentTransaction")
            .objects.filter(pk=entry.pk)
            .values()
            .get()
        )
        original_details = Member.objects.filter(
            pk__in=[row.pk for row in rows] + [dated.pk]
        ).values()
        details = {
            row["id"]: {
                key: value
                for key, value in row.items()
                if key not in ("status", "updated_at")
            }
            for row in original_details
        }

        new = self.migrate([("members", "0046_enforce_board_admission")])
        NewMember = new.get_model("members", "Member")
        self.assertEqual(
            NewMember.objects.filter(
                pk__in=[row.pk for row in rows], status="applicant"
            ).count(),
            6,
        )
        self.assertEqual(NewMember.objects.get(pk=dated.pk).status, "active")
        for row in NewMember.objects.filter(pk__in=details).values():
            self.assertEqual(
                {
                    key: value
                    for key, value in row.items()
                    if key not in ("status", "updated_at")
                },
                details[row["id"]],
            )
        self.assertEqual(
            new.get_model("members", "PaymentTransaction")
            .objects.filter(pk=entry.pk)
            .values()
            .get(),
            original_transaction,
        )
        self.assertEqual(
            new.get_model("members", "BoardApprovalMember")
            .objects.get(pk=old_link.pk)
            .board_approval_id,
            old_board.pk,
        )
        self.assertFalse(
            new.get_model("members", "MemberActivePeriod")
            .objects.filter(
                member_id__in=[row.pk for row in rows], ended_at__isnull=True
            )
            .exists()
        )
        audit = new.get_model("members", "MemberAuditEvent").objects.get(
            member_pk=rows[0].pk
        )
        self.assertEqual(audit.before["status"]["value"], "active")
        self.assertEqual(audit.after["status"]["value"], "applicant")
        self.assertIn("System", audit.actor_name)
        with self.assertRaises(IntegrityError), transaction.atomic():
            NewMember.objects.filter(pk=rows[0].pk).update(status="active")

        # Historical assertions above target 0046. Runtime services use the
        # current model schema, including the zonal-office email column.
        self.migrate(MigrationExecutor(connection).loader.graph.leaf_nodes("members"))
        from .board_models import BoardApproval
        from .models import (
            Member as LiveMember,
            BoardApprovalMember,
            MemberActivePeriod,
        )

        actor = get_user_model().objects.get(pk=user.pk)
        self.assertSetEqual(
            set(BoardApproval.eligible_members(actor).values_list("pk", flat=True)),
            {row.pk for row in rows},
        )
        approved = BoardApproval.record(
            actor=actor,
            member_ids=[rows[0].pk, rows[-1].pk],
            board_approval_date=timezone.localdate(),
        )
        self.assertEqual(approved.total_members, 2)
        self.assertEqual(LiveMember.objects.get(pk=rows[0].pk).status, "approved")
        self.assertEqual(
            BoardApprovalMember.objects.filter(member_id=rows[-1].pk).count(), 2
        )
        self.assertEqual(
            MemberActivePeriod.objects.filter(member_id=rows[0].pk).count(), 1
        )
        self.assertFalse(
            MemberActivePeriod.objects.filter(
                member_id=rows[0].pk, ended_at__isnull=True
            ).exists()
        )
