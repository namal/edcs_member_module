"""Upgrade existing memberships without rewriting financial history."""

from datetime import date
from decimal import Decimal

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase


class BoardActivationMigrationTests(TransactionTestCase):
    old_target = [("members", "0044_depositinterestquarter_and_more")]
    new_target = [("members", "0045_applicant_board_activation")]

    def migrate(self, target):
        executor = MigrationExecutor(connection)
        executor.migrate(target)
        return executor.loader.project_state(target).apps

    def tearDown(self):
        self.migrate(MigrationExecutor(connection).loader.graph.leaf_nodes("members"))
        super().tearDown()

    def test_upgrade_preserves_active_members_transactions_and_existing_admissions(
        self,
    ):
        old = self.migrate(self.old_target)
        branch = old.get_model("members", "District").objects.create(
            code="BD-UPGRADE", name="Upgrade branch", province="Western"
        )
        office = old.get_model("members", "OfficeLocation").objects.create(
            district=branch, code="BOARD-UPGRADE-Z", name="Upgrade zone"
        )
        Member = old.get_model("members", "Member")
        active = Member.objects.create(
            district=branch,
            office_location=office,
            status="active",
            member_no="BOARD-UPGRADE-A",
            nic_no="901234567V",
            full_name="Existing active member",
        )
        pending = Member.objects.create(
            district=branch,
            office_location=office,
            status="pending",
            member_no="BOARD-UPGRADE-P",
            nic_no="901234568V",
            full_name="Pending applicant",
        )
        user = old.get_model("auth", "User").objects.create(
            username="upgrade-board-user"
        )
        batch = old.get_model("members", "BoardApproval").objects.create(
            board_approval_date=date(2026, 1, 1),
            recorded_by=user,
        )
        admission = old.get_model("members", "BoardApprovalMember").objects.create(
            board_approval=batch,
            member=active,
        )
        Member.objects.filter(pk=active.pk).update(
            member_admitted_date=date(2026, 1, 1)
        )
        category = old.get_model("members", "AccountType").objects.create(
            code="BOARD-UPGRADE", name="Upgrade account type", kind="deposit"
        )
        account = old.get_model("members", "PaymentType").objects.create(
            account_type=category, branch=branch, name="Upgrade deposit"
        )
        entry = old.get_model("members", "PaymentTransaction").objects.create(
            member=active,
            payment_type=account,
            transaction_date=date(2026, 1, 1),
            credit=Decimal("1250.50"),
            debit=Decimal("0"),
        )
        new = self.migrate(self.new_target)
        NewMember = new.get_model("members", "Member")
        self.assertEqual(NewMember.objects.get(pk=active.pk).status, "active")
        self.assertEqual(
            NewMember.objects.get(pk=active.pk).member_admitted_date, date(2026, 1, 1)
        )
        self.assertEqual(NewMember.objects.get(pk=pending.pk).status, "applicant")
        saved_entry = new.get_model("members", "PaymentTransaction").objects.get(
            pk=entry.pk
        )
        self.assertEqual(
            (saved_entry.member_id, saved_entry.payment_type_id, saved_entry.credit),
            (active.pk, account.pk, Decimal("1250.50")),
        )
        saved_admission = new.get_model("members", "BoardApprovalMember").objects.get(
            pk=admission.pk
        )
        self.assertEqual(saved_admission.previous_status, "")
        self.assertEqual(saved_admission.updated_status, "")
        self.assertEqual(saved_admission.board_approval_id, batch.pk)
