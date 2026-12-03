from importlib import import_module

from django.db import connection
from django.db.migrations.loader import MigrationLoader
from django.test import TestCase

from . import models as m
from .test_contributions import setup_records


class RetireApprovalMigrationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        setup_records(cls)

    def test_retirement_preserves_history_without_posting_pending_money_or_changing_board_dates(
        self,
    ):
        original_board_date = self.member.member_admitted_date
        apps = (
            MigrationLoader(None)
            .project_state([("members", "0040_board_admissions")])
            .apps
        )
        Member = apps.get_model("members", "Member")
        Policy = apps.get_model("members", "ApprovalHierarchy")
        Request = apps.get_model("members", "ApprovalRequest")
        StatusRequest = apps.get_model("members", "MemberStatusRequest")
        policy = Policy.objects.create(
            name="Legacy approval", module="all_modules", action="change"
        )
        request = Request.objects.create(
            hierarchy=policy,
            hierarchy_name=policy.name,
            hierarchy_version=1,
            module="paymentexception",
            action="add",
            description="Unposted legacy payment",
            requested_by_id=self.operator.pk,
            requester_name=self.operator.username,
            deduplication_key="legacy-pending-payment",
        )
        Member.objects.filter(pk=self.member.pk).update(status="pending")
        status = StatusRequest.objects.create(
            member_id=self.member.pk,
            lager_id=self.member.lager_id,
            ledger_id=self.member.ledgers.get().pk,
            kind="activate",
            source_status="pending",
            reason="new_registration",
            description="Legacy activation request",
            requested_effective_date=self.today,
            requested_by_id=self.operator.pk,
            requester_name=self.operator.username,
        )
        migration = import_module("members.migrations.0041_retire_workflow_approvals")
        migration.retire_approvals(apps, connection.schema_editor())
        request.refresh_from_db()
        status.refresh_from_db()
        policy.refresh_from_db()
        self.member.refresh_from_db()
        self.assertFalse(policy.is_active)
        self.assertEqual(request.status, "cancelled")
        self.assertIsNotNone(request.completed_at)
        self.assertEqual(status.state, "cancelled")
        self.assertEqual(self.member.status, "active")
        self.assertEqual(self.member.member_admitted_date, original_board_date)
        self.assertFalse(m.PaymentTransaction.objects.exists())
        self.assertFalse(m.BoardApproval.objects.exists())
        self.assertEqual(self.member.active_periods.count(), 1)
        migration.retire_approvals(apps, connection.schema_editor())
        self.assertEqual(self.member.active_periods.count(), 1)
