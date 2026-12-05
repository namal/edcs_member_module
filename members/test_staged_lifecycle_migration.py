from datetime import date
from decimal import Decimal
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase
from django.utils import timezone


class StagedLifecycleMigrationTests(TransactionTestCase):
    def migrate(self, target):
        executor = MigrationExecutor(connection)
        executor.migrate(target)
        return executor.loader.project_state(target).apps

    def tearDown(self):
        self.migrate(MigrationExecutor(connection).loader.graph.leaf_nodes("members"))
        super().tearDown()

    def test_reconciliation_preserves_finances_flags_unapproved_ledgers_and_keeps_inactivation(
        self,
    ):
        old = self.migrate([("members", "0046_enforce_board_admission")])
        branch = old.get_model("members", "District").objects.create(
            code="LIFE-MIG", name="Lifecycle branch", province="Western"
        )
        office = old.get_model("members", "OfficeLocation").objects.create(
            district=branch, code="LIFE-MIG-Z", name="Lifecycle zone"
        )
        officer = old.get_model("auth", "User").objects.create(
            username="lifecycle-officer"
        )
        old.get_model("members", "LedgerOfficerProfile").objects.create(
            user=officer, epf_number="LIFE-MIG-EPF"
        )
        master = old.get_model("members", "Lager").objects.create(
            zonal_office=office,
            code="LIFE-MIG-L",
            name="Lifecycle master",
            maintenance_officer=officer,
        )
        Member = old.get_model("members", "Member")
        rows = []
        for number, (status, board, has_ledger, valid) in enumerate(
            [
                ("applicant", None, True, True),
                ("active", date(2020, 1, 1), False, False),
                ("active", date(2020, 1, 1), True, True),
                ("inactive", date(2020, 1, 1), True, True),
                ("active", date(2020, 1, 1), True, False),
                ("approved", date(2020, 1, 1), True, True),
                ("active", date(2020, 1, 1), True, True),
            ]
        ):
            member = Member.objects.create(
                district=branch,
                office_location=office,
                lager=master if has_ledger else None,
                member_no=f"LIFE-MIG-{number}",
                full_name=f"Legacy lifecycle member {number}",
                nic_no=f"90123456{number}V",
                status=status,
                member_admitted_date=board,
            )
            ledger = None
            if has_ledger:
                ledger = old.get_model("members", "MemberLedger").objects.create(
                    member=member,
                    district=branch,
                    zonal_office=office,
                    lager=master,
                    maintenance_officer=officer if valid else None,
                    legacy_assignment_pending=not valid,
                    officer_name="Historical officer",
                    officer_epf="LIFE-MIG-EPF",
                )
                if status == "active":
                    old.get_model("members", "MemberActivePeriod").objects.create(
                        member=member, ledger=ledger, started_at=timezone.now()
                    )
            rows.append((member, ledger))
        policy = old.get_model("members", "ApprovalHierarchy").objects.create(
            name="Existing ledger review", module="memberledger", action="add"
        )
        old.get_model("members", "ApprovalRequest").objects.create(
            hierarchy=policy,
            hierarchy_name=policy.name,
            hierarchy_version=1,
            module="memberledger",
            action="add",
            description="Pending original ledger review",
            requested_by=officer,
            requester_name=officer.username,
            target_model="members.memberledger",
            target_id=rows[-1][1].pk,
            deduplication_key="pending-original-ledger-review",
        )
        typ = old.get_model("members", "AccountType").objects.create(
            code="LIFE-MIG-T", name="Lifecycle deposit type"
        )
        account = old.get_model("members", "PaymentType").objects.create(
            account_type=typ, name="Lifecycle migration deposit"
        )
        transaction = old.get_model("members", "PaymentTransaction").objects.create(
            member=rows[1][0],
            payment_type=account,
            transaction_date=date(2020, 1, 1),
            credit=Decimal("1234.56"),
        )
        transaction_before = (
            old.get_model("members", "PaymentTransaction")
            .objects.filter(pk=transaction.pk)
            .values()
            .get()
        )
        ledger_before = list(
            old.get_model("members", "MemberLedger").objects.order_by("pk").values()
        )
        new = self.migrate([("members", "0047_staged_member_lifecycle")])
        NewMember = new.get_model("members", "Member")
        self.assertEqual(
            [NewMember.objects.get(pk=member.pk).status for member, ledger in rows],
            [
                "applicant",
                "approved",
                "active",
                "inactive",
                "approved",
                "approved",
                "ledgerwait",
            ],
        )
        first = new.get_model("members", "MemberLedger").objects.get(pk=rows[0][1].pk)
        self.assertFalse(first.assignment_validated)
        self.assertIn("without Board Approval", first.assignment_issue)
        validated = new.get_model("members", "MemberLedger").objects.get(
            pk=rows[2][1].pk
        )
        self.assertTrue(validated.assignment_validated)
        self.assertIsNotNone(validated.assigned_at)
        self.assertEqual(
            new.get_model("members", "PaymentTransaction")
            .objects.filter(pk=transaction.pk)
            .values()
            .get(),
            transaction_before,
        )
        for before in ledger_before:
            after = (
                new.get_model("members", "MemberLedger")
                .objects.filter(pk=before["id"])
                .values(*before.keys())
                .get()
            )
            self.assertEqual(before, after)
        self.assertFalse(
            new.get_model("members", "MemberActivePeriod")
            .objects.filter(member_id=rows[4][0].pk, ended_at__isnull=True)
            .exists()
        )
        self.assertTrue(
            new.get_model("members", "MemberAuditEvent")
            .objects.filter(member_pk=rows[1][0].pk, after__status__value="approved")
            .exists()
        )
