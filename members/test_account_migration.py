"""Upgrade a populated legacy schema without replacing account identities."""

from datetime import date
from decimal import Decimal

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase


class AccountSchemaMigrationTests(TransactionTestCase):
    def test_forward_migration_preserves_accounts_members_and_grants(self):
        before = [("members", "0041_retire_workflow_approvals")]
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes()
        try:
            executor.migrate(before)
            old = executor.loader.project_state(before).apps
            Branch = old.get_model("members", "District")
            branch, _ = Branch.objects.get_or_create(
                code="UPGRADE",
                defaults={"name": "Upgrade branch", "province": "Western"},
            )
            office = old.get_model("members", "OfficeLocation").objects.create(
                district=branch, name="Upgrade zone", code="UPGRADE-Z"
            )
            department = old.get_model("members", "School").objects.create(
                district=branch,
                zonal_office=office,
                name="Upgrade department",
                location="Colombo",
                code="UPGRADE-D",
            )
            lager = old.get_model("members", "Lager").objects.create(
                zonal_office=office, name="Upgrade ledger", code="UPGRADE-L"
            )
            account = old.get_model("members", "PaymentType").objects.create(
                name="Legacy upgrade account", interest_rate="8", sort_order=99
            )
            member = old.get_model("members", "Member").objects.create(
                district=branch,
                office_location=office,
                school=department,
                lager=lager,
                member_no="UPGRADE-M",
                computer_no="UPGRADE-C",
                title="Ms.",
                full_name="Upgrade Member",
                short_name="Ms. U. Member",
                gender="female",
                date_of_birth=date(1990, 1, 1),
                pension_date=date(2045, 1, 1),
                expected_retirement_date=date(2050, 1, 1),
                nic_no="199050134567",
                office_address="Office",
                private_address="Home",
                phone_mobile="0771234567",
            )
            entry = old.get_model("members", "PaymentTransaction").objects.create(
                member=member,
                payment_type=account,
                credit="100",
                debit="0",
                transaction_date=date(2026, 1, 1),
            )
            user = old.get_model("auth", "User").objects.create(username="upgrade-user")
            content_type, _ = old.get_model(
                "contenttypes", "ContentType"
            ).objects.get_or_create(app_label="members", model="gender")
            permission, _ = old.get_model("auth", "Permission").objects.get_or_create(
                content_type=content_type,
                codename="view_gender",
                defaults={"name": "Can view gender"},
            )
            user.user_permissions.add(permission)

            executor = MigrationExecutor(connection)
            executor.migrate(latest)
            new = executor.loader.project_state(latest).apps
            migrated_account = new.get_model("members", "PaymentType").objects.get(
                pk=account.pk
            )
            self.assertEqual(migrated_account.account_type.name, account.name)
            self.assertIsNone(migrated_account.branch_id)
            migrated_member = new.get_model("members", "Member").objects.get(
                pk=member.pk
            )
            self.assertEqual(migrated_member.compare_name, "Ms. U. Member")
            self.assertEqual(migrated_member.retirement_date, date(2045, 1, 1))
            migrated_entry = new.get_model("members", "PaymentTransaction").objects.get(
                pk=entry.pk
            )
            self.assertEqual(migrated_entry.payment_type_id, account.pk)
            self.assertEqual(migrated_entry.credit, Decimal(entry.credit))
            self.assertEqual(migrated_entry.source, "manual")
            self.assertFalse("members_gender" in connection.introspection.table_names())
            self.assertTrue(
                new.get_model("members", "Title").objects.filter(name="Ms.").exists()
            )
            migrated_user = new.get_model("auth", "User").objects.get(pk=user.pk)
            self.assertTrue(
                migrated_user.user_permissions.filter(codename="view_title").exists()
            )
        finally:
            MigrationExecutor(connection).migrate(latest)
