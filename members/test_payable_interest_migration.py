from datetime import date
from decimal import Decimal

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase
from django.utils import timezone


class PayableInterestMigrationTests(TransactionTestCase):
    def test_links_are_backfilled_without_reposting_legacy_annual_interest(self):
        before = [("members", "0043_childdeposittransaction_source")]
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes()
        try:
            executor.migrate(before)
            old = executor.loader.project_state(before).apps
            branch, _ = old.get_model("members", "District").objects.get_or_create(
                code="PM", defaults={"name": "Payable migration", "province": "Western"}
            )
            office = old.get_model("members", "OfficeLocation").objects.create(
                district=branch, name="Migration zone", code="PM-Z"
            )
            member = old.get_model("members", "Member").objects.create(
                district=branch,
                office_location=office,
                member_no="PM-1",
                nic_no="199050134567",
                gender="female",
                title="Ms.",
                full_name="Payable migration member",
            )
            Type = old.get_model("members", "AccountType")
            deposit_type = Type.objects.create(
                name="Legacy deposit product",
                code="PM-D",
                kind="deposit",
                create_interest_payable=True,
            )
            payable_type = Type.objects.create(
                name="Legacy payable product",
                code="PM-P",
                kind="interest_payable",
                payable_for=deposit_type,
            )
            Account = old.get_model("members", "PaymentType")
            main = Account.objects.create(
                account_type=deposit_type,
                branch=branch,
                name="Legacy main",
                interest_rate="8",
            )
            payable = Account.objects.create(
                account_type=payable_type, branch=branch, name="Legacy payable"
            )
            main.interest_payable_sub_account = payable
            main.save()
            opening = old.get_model("members", "OpeningBalance").objects.create(
                member=member, balance_date=date(2025, 1, 1)
            )
            old.get_model("members", "OpeningBalanceAmount").objects.create(
                opening_balance=opening, payment_type=main, amount="1000"
            )
            entry = old.get_model("members", "PaymentTransaction").objects.create(
                member=member,
                payment_type=main,
                transaction_date=date(2025, 12, 31),
                credit="80",
                source="interest",
            )
            year = old.get_model("members", "DepositInterestYear").objects.create(
                member=member,
                payment_type=main,
                year_start=date(2025, 1, 1),
                year_end=date(2025, 12, 31),
                calculated_through=date(2025, 12, 31),
                annual_rate="8",
                annual_interest="80",
                closing_balance="1000",
                next_opening_balance="1080",
                ledger_transaction=entry,
                posted_at=timezone.now(),
                quarters=[{"number": 1, "interest": "80.00", "legacy": True}],
            )
            executor = MigrationExecutor(connection)
            executor.migrate(latest)
            from . import models as m
            from .deposit_interest import post_interest_year

            self.assertEqual(
                m.PaymentType.objects.get(pk=payable.pk).payable_for_id, main.pk
            )
            self.assertEqual(
                m.PaymentType.objects.get(pk=main.pk).interest_payable_sub_account_id,
                payable.pk,
            )
            posted = post_interest_year(year.pk, today=date(2026, 1, 1))
            self.assertEqual(posted.ledger_transaction_id, entry.pk)
            self.assertEqual(posted.next_opening_balance, Decimal("1080"))
            self.assertEqual(
                posted.quarters, [{"number": 1, "interest": "80.00", "legacy": True}]
            )
            self.assertFalse(
                m.DepositInterestQuarter.objects.filter(year_id=year.pk).exists()
            )
            self.assertEqual(
                m.PaymentTransaction.objects.filter(member_id=member.pk).count(), 1
            )
            self.assertEqual(
                m.OpeningBalanceAmount.objects.get(
                    opening_balance_id=opening.pk
                ).amount,
                Decimal("1000"),
            )
        finally:
            MigrationExecutor(connection).migrate(latest)
