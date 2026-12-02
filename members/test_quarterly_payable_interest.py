from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from io import StringIO
from threading import Barrier
from unittest.mock import patch

from django.core.exceptions import ValidationError, PermissionDenied
from django.core.management import call_command
from django.db import connection, connections, transaction, close_old_connections
from django.db.models import Sum
from django.db.models.deletion import ProtectedError
from django.test import TestCase, SimpleTestCase, TransactionTestCase, override_settings
from django.urls import reverse

from . import models as m
from .deposit_interest import (
    interest_report,
    save_interest_year,
    post_interest_quarter,
    post_interest_quarters,
    post_interest_year,
    calculation_fingerprint,
)
from .interest_calculations import eligible_month_interest
from . import test_transactions

SCENARIOS = [
    ("normal", [10000, 15000, 20000], 3, 10000, "300.00"),
    ("first_zero", [0, 15000, 20000], 2, 15000, "300.00"),
    ("first_two_zero", [0, 0, 20000], 1, 20000, "200.00"),
    ("all_zero", [0, 0, 0], 0, 0, "0.00"),
    ("decreases", [20000, 15000, 10000], 3, 10000, "300.00"),
    ("later_zero", [10000, 0, 20000], 3, 0, "0.00"),
]


class EligibleMonthFormulaTests(SimpleTestCase):
    def test_all_six_requested_scenarios(self):
        for name, balances, count, minimum, expected in SCENARIOS:
            with self.subTest(scenario=name):
                actual_minimum, actual_count, amount = eligible_month_interest(
                    balances, Decimal("12")
                )
                self.assertEqual(
                    (actual_minimum, actual_count, amount),
                    (Decimal(minimum), count, Decimal(expected)),
                )

    def test_decimal_rounding_and_negative_balances(self):
        self.assertEqual(
            eligible_month_interest([0, "1000.00", "1000.00"], "8.00"),
            (Decimal("1000"), 2, Decimal("13.33")),
        )
        self.assertEqual(
            eligible_month_interest(["0.25"] * 3, "8.00")[2], Decimal("0.01")
        )
        self.assertEqual(
            eligible_month_interest([100, -100, 200], "12.00")[2], Decimal("0.00")
        )


@override_settings(FINANCIAL_YEAR_START_MONTH=1)
class QuarterlyPayableInterestTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        test_transactions.TransactionTests.setUpTestData.__func__(cls)
        cls.parent = m.AccountType.objects.create(
            name="Quarterly deposit products", create_interest_payable=True
        )

    def setUp(self):
        self.client.force_login(self.admin)

    def account(self, name="Main deposit", payable=True):
        parent = (
            self.parent
            if payable
            else m.AccountType.objects.create(name=name + " product")
        )
        return m.PaymentType.objects.create(
            account_type=parent,
            branch=self.member.district,
            name=name,
            interest_rate="12.00",
        )

    def balances(self, account, values, year=2026):
        opening, _ = m.OpeningBalance.objects.get_or_create(
            member=self.member, defaults={"balance_date": date(year, 1, 1)}
        )
        m.OpeningBalanceAmount.objects.create(
            opening_balance=opening, payment_type=account, amount=values[0]
        )
        previous = Decimal(values[0])
        for month, value in enumerate(values[1:], 2):
            value = Decimal(value)
            change = value - previous
            if change:
                m.PaymentTransaction.objects.create(
                    member=self.member,
                    payment_type=account,
                    transaction_date=date(year, month, 1),
                    credit=max(change, 0),
                    debit=max(-change, 0),
                )
            previous = value

    def year(self, account, today=date(2026, 4, 1)):
        return save_interest_year(self.member, account, date(2026, 1, 1), today=today)

    def test_all_six_scenarios_calculate_and_post_to_the_corresponding_payable(self):
        for name, values, count, minimum, amount in SCENARIOS:
            with self.subTest(scenario=name):
                account = self.account(name)
                self.balances(account, values)
                year = self.year(account)
                q = post_interest_quarter(
                    year.pk, 1, actor=self.admin, today=date(2026, 4, 1)
                )
                self.assertEqual(
                    (q.eligible_months, q.calculation_balance, q.interest),
                    (count, Decimal(minimum), Decimal(amount)),
                )
                self.assertEqual(
                    q.payable_account_id, account.interest_payable_sub_account_id
                )
                principal_credits = m.PaymentTransaction.objects.filter(
                    member=self.member, payment_type=account, source="interest"
                )
                self.assertFalse(principal_credits.exists())
                if q.interest:
                    self.assertEqual(q.ledger_transaction.credit, q.interest)
                    self.assertEqual(
                        q.ledger_transaction.payment_type_id, q.payable_account_id
                    )
                else:
                    self.assertIsNone(q.ledger_transaction_id)

    def test_all_six_scenarios_apply_to_non_payable_deposit_types(self):
        for name, values, count, minimum, amount in SCENARIOS:
            with self.subTest(scenario=name):
                account = self.account(name, payable=False)
                self.balances(account, values)
                q = self.year(account).quarters[0]
                self.assertEqual(
                    (
                        q["eligible_months"],
                        Decimal(q["minimum"]),
                        Decimal(q["interest"]),
                    ),
                    (count, Decimal(minimum), Decimal(amount)),
                )

    def test_quarterly_posting_does_not_wait_for_year_end_or_compound_principal(self):
        account = self.account()
        self.balances(account, [1000, 1000, 1000])
        year = self.year(account)
        first = post_interest_quarter(
            year.pk, 1, actor=self.admin, today=date(2026, 4, 1)
        )
        self.assertEqual(first.interest, Decimal("30"))
        year.refresh_from_db()
        self.assertIsNone(year.posted_at)
        post_interest_quarters(year.pk, actor=self.admin, today=date(2026, 7, 1))
        quarters = list(year.posted_quarters.order_by("number"))
        self.assertEqual([q.interest for q in quarters], [Decimal("30"), Decimal("30")])
        self.assertEqual(
            [q.calculation_balance for q in quarters],
            [Decimal("1000"), Decimal("1000")],
        )
        self.assertEqual(
            [q.ledger_transaction.transaction_date for q in quarters],
            [date(2026, 3, 31), date(2026, 6, 30)],
        )
        year.refresh_from_db()
        self.assertEqual(year.next_opening_balance, Decimal("1000"))

    def test_payable_balance_is_never_used_as_the_calculation_balance(self):
        account = self.account()
        self.balances(account, [1000, 1000, 1000])
        opening = m.OpeningBalance.objects.get(member=self.member)
        m.OpeningBalanceAmount.objects.create(
            opening_balance=opening,
            payment_type=account.interest_payable_sub_account,
            amount="500000",
        )
        q = post_interest_quarter(self.year(account).pk, 1, today=date(2026, 4, 1))
        self.assertEqual(q.interest, Decimal("30"))
        self.assertEqual(q.calculation_balance, Decimal("1000"))

    def test_retry_and_year_end_do_not_post_the_same_quarter_twice(self):
        account = self.account()
        self.balances(account, [1000] * 3)
        year = self.year(account)
        first = post_interest_quarter(year.pk, 1, today=date(2026, 4, 1))
        self.assertEqual(
            post_interest_quarter(year.pk, 1, today=date(2026, 4, 2)).pk, first.pk
        )
        post_interest_quarters(year.pk, today=date(2027, 1, 1))
        posted = post_interest_year(year.pk, today=date(2027, 1, 1))
        post_interest_year(year.pk, today=date(2027, 1, 2))
        self.assertEqual(posted.posted_quarters.count(), 4)
        self.assertEqual(
            m.PaymentTransaction.objects.filter(
                member=self.member, payment_type=account.interest_payable_sub_account
            ).aggregate(total=Sum("credit"))["total"],
            Decimal("120"),
        )
        self.assertIsNone(posted.ledger_transaction_id)
        self.assertEqual(posted.next_opening_balance, Decimal("1000"))

    def test_no_early_posting_and_earlier_quarters_must_be_posted_first(self):
        account = self.account()
        self.balances(account, [1000] * 3)
        year = self.year(account)
        for number, today in [(1, date(2026, 3, 31)), (2, date(2026, 7, 1))]:
            with self.subTest(number=number), self.assertRaises(ValidationError):
                post_interest_quarter(year.pk, number, today=today)
        self.assertFalse(year.posted_quarters.exists())

    def test_posted_quarter_preserves_its_rate_and_history_after_configuration_changes(
        self,
    ):
        account = self.account()
        self.balances(account, [1000] * 3)
        year = self.year(account)
        first = post_interest_quarter(
            year.pk, 1, actor=self.admin, today=date(2026, 4, 1)
        )
        account.interest_rate = Decimal("24")
        account.save()
        post_interest_quarters(year.pk, today=date(2026, 7, 1))
        second = year.posted_quarters.get(number=2)
        self.assertEqual(
            (first.annual_rate, first.interest), (Decimal("12"), Decimal("30"))
        )
        self.assertEqual(
            (second.annual_rate, second.interest), (Decimal("24"), Decimal("60"))
        )
        first.refresh_from_db()
        self.assertEqual(first.posted_by, self.admin)
        self.assertTrue(
            m.AuditLog.objects.filter(
                source_model="members.depositinterestquarter",
                source_id=first.pk,
                action="created",
                actor_id=self.admin.pk,
            ).exists()
        )
        self.assertTrue(
            m.LedgerRecord.objects.filter(
                source_model="members.depositinterestquarter", source_id=first.pk
            ).exists()
        )
        first.interest = Decimal("100")
        with self.assertRaises(ValidationError):
            first.save()
        with self.assertRaises(ProtectedError):
            first.delete()

    def test_posted_quarter_freezes_balances_opening_amount_and_pension_eligibility(
        self,
    ):
        account = self.account()
        self.balances(account, [1000] * 3)
        year = self.year(account)
        post_interest_quarter(year.pk, 1, today=date(2026, 4, 1))
        with self.assertRaises(ValidationError):
            m.PaymentTransaction.objects.create(
                member=self.member,
                payment_type=account,
                credit="100",
                transaction_date=date(2026, 2, 1),
            )
        opening = m.OpeningBalance.objects.get(member=self.member)
        item = opening.amounts.get(payment_type=account)
        item.amount = Decimal("2000")
        with self.assertRaises(ValidationError):
            item.save()
        self.member.pension_date = date(2026, 3, 1)
        with self.assertRaises(ValidationError):
            self.member.save()
        with self.assertRaises(ProtectedError):
            opening.delete()
        with self.assertRaises(ProtectedError):
            year.delete()

    def test_interest_transaction_cannot_be_modified(self):
        account = self.account()
        self.balances(account, [1000] * 3)
        q = post_interest_quarter(self.year(account).pk, 1, today=date(2026, 4, 1))
        q.ledger_transaction.description = "Changed"
        with self.assertRaises(ValidationError):
            q.ledger_transaction.save()

    def test_unchecking_creation_does_not_detach_or_capitalize_an_existing_payable(
        self,
    ):
        account = self.account()
        self.balances(account, [1000] * 3)
        self.parent.create_interest_payable = False
        self.parent.save()
        year = self.year(account)
        self.assertEqual(
            year.interest_payable_account_id, account.interest_payable_sub_account_id
        )
        self.assertEqual(
            post_interest_quarter(year.pk, 1, today=date(2026, 4, 1)).interest,
            Decimal("30"),
        )
        self.assertEqual(self.year(account).next_opening_balance, Decimal("1000"))

    def test_payable_accounts_cannot_be_created_without_main_accounts_or_reassigned(
        self,
    ):
        with self.assertRaises(ValidationError):
            m.AccountType.objects.create(
                name="Independent payable", kind="interest_payable"
            )
        with self.assertRaises(ValidationError):
            m.PaymentType.objects.create(
                account_type=self.parent.interest_payable_account, name="Orphan payable"
            )
        account = self.account()
        payable = account.interest_payable_sub_account
        self.assertEqual(payable.payable_for_id, account.pk)
        payable.payable_for = None
        with self.assertRaises(ValidationError):
            payable.save()
        account.interest_payable_sub_account = None
        with self.assertRaises(ValidationError):
            account.save()

    def test_main_type_with_a_payable_cannot_become_a_loan_even_before_subaccounts_exist(
        self,
    ):
        self.parent.kind = "loan"
        self.parent.create_interest_payable = False
        with self.assertRaises(ValidationError):
            self.parent.save()

    def test_invalid_branch_main_type_and_self_links_are_rejected(self):
        account = self.account()
        payable = account.interest_payable_sub_account
        payable.branch = self.foreign.district
        with self.assertRaises(ValidationError):
            payable.full_clean()
        payable.branch = account.branch
        payable.payable_for = payable
        with self.assertRaises(ValidationError):
            payable.full_clean()
        loan = m.AccountType.objects.create(name="Loan products", kind="loan")
        with self.assertRaises(ValidationError):
            m.AccountType.objects.create(
                name="Loan payable", kind="interest_payable", payable_for=loan
            )

    def test_zero_interest_quarter_is_recorded_once_without_a_zero_transaction(self):
        account = self.account()
        self.balances(account, [0] * 3)
        year = self.year(account)
        first = post_interest_quarter(year.pk, 1, today=date(2026, 4, 1))
        self.assertIsNone(first.ledger_transaction_id)
        self.assertEqual(first.eligible_months, 0)
        self.assertEqual(
            post_interest_quarter(year.pk, 1, today=date(2026, 4, 2)).pk, first.pk
        )
        self.assertFalse(
            m.PaymentTransaction.objects.filter(source="interest").exists()
        )

    def test_posting_failure_rolls_back_both_transaction_and_history(self):
        account = self.account()
        self.balances(account, [1000] * 3)
        year = self.year(account)
        with patch(
            "members.interest_models.DepositInterestQuarter.save",
            side_effect=ValidationError("Rejected snapshot"),
        ):
            with self.assertRaises(ValidationError):
                post_interest_quarter(year.pk, 1, today=date(2026, 4, 1))
        self.assertFalse(
            m.PaymentTransaction.objects.filter(source="interest").exists()
        )
        self.assertFalse(year.posted_quarters.exists())

    def test_stale_preview_is_rejected_before_posting(self):
        account = self.account()
        self.balances(account, [1000] * 3)
        year = self.year(account)
        old_hash = calculation_fingerprint(year)
        account.interest_rate = Decimal("10")
        account.save()
        with self.assertRaises(ValidationError):
            post_interest_quarters(
                year.pk, today=date(2026, 4, 1), expected_fingerprint=old_hash
            )
        self.assertFalse(year.posted_quarters.exists())

    def test_existing_annual_posting_is_not_rewritten_or_posted_again(self):
        account = self.account(payable=False)
        self.balances(account, [1000] * 3)
        year = self.year(account, today=date(2027, 1, 1))
        posted = post_interest_year(year.pk, today=date(2027, 1, 1))
        existing_entry = posted.ledger_transaction_id
        account.account_type.create_interest_payable = True
        account.account_type.save()
        record = post_interest_year(year.pk, today=date(2027, 1, 2))
        self.assertEqual(record.ledger_transaction_id, existing_entry)
        self.assertFalse(record.posted_quarters.exists())
        self.assertEqual(
            m.PaymentTransaction.objects.filter(source="interest").count(), 1
        )

    def test_posting_endpoint_reviews_and_posts_completed_payable_quarters(self):
        account = self.account()
        self.balances(account, [1000] * 3)
        year = self.year(account)
        with patch(
            "members.interest_views.timezone.localdate", return_value=date(2026, 4, 1)
        ):
            response = self.client.get(reverse("deposit_interest_edit", args=[year.pk]))
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.context["can_post"])
            response = self.client.post(
                reverse("deposit_interest_edit", args=[year.pk]),
                {"calculation_hash": response.context["calculation_hash"]},
            )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(year.posted_quarters.count(), 1)
        self.assertContains(
            self.client.get(reverse("deposit_interest_detail", args=[year.pk])),
            "3 / 12",
        )

    def test_scheduler_posts_current_year_completed_quarters_and_is_idempotent(self):
        account = self.account()
        self.balances(account, [1000] * 3)
        with patch(
            "members.management.commands.process_deposit_interest.timezone.localdate",
            return_value=date(2026, 4, 1),
        ):
            for _ in range(2):
                call_command(
                    "process_deposit_interest", post_ended=True, stdout=StringIO()
                )
        self.assertEqual(
            m.DepositInterestQuarter.objects.filter(payment_type=account).count(), 1
        )
        self.assertEqual(
            m.PaymentTransaction.objects.filter(source="interest").count(), 1
        )

    def test_year_end_closing_preserves_quarterly_credits_and_is_idempotent(self):
        from .year_end_services import closing_preview, close_financial_year

        account = self.account()
        self.balances(account, [1000] * 3)
        year = self.year(account)
        post_interest_quarter(year.pk, 1, actor=self.admin, today=date(2026, 4, 1))

        def close():
            preview = closing_preview(date(2026, 1, 1), today=date(2027, 1, 1))
            return close_financial_year(
                date(2026, 1, 1),
                actor=self.admin,
                reason="Quarterly payable year close",
                expected_fingerprint=preview["fingerprint"],
                today=date(2027, 1, 1),
            )

        first = close()
        self.assertEqual(close().pk, first.pk)
        self.assertEqual(year.posted_quarters.count(), 4)
        self.assertEqual(
            m.PaymentTransaction.objects.filter(source="interest").count(), 4
        )
        year.refresh_from_db()
        self.assertEqual(year.next_opening_balance, Decimal("1000"))
        self.assertEqual(year.annual_interest, Decimal("120"))

    def test_fiscal_quarter_dates_follow_the_configured_financial_year(self):
        with override_settings(FINANCIAL_YEAR_START_MONTH=4):
            account = self.account()
            opening = m.OpeningBalance.objects.create(
                member=self.member, balance_date=date(2026, 4, 1)
            )
            m.OpeningBalanceAmount.objects.create(
                opening_balance=opening, payment_type=account, amount="1000"
            )
            year = save_interest_year(
                self.member, account, date(2026, 4, 1), today=date(2026, 7, 1)
            )
            q = post_interest_quarter(year.pk, 1, today=date(2026, 7, 1))
            self.assertEqual(
                (q.period_start, q.period_end), (date(2026, 4, 1), date(2026, 6, 30))
            )
            self.assertEqual(q.interest, Decimal("30"))

    def test_linked_payables_use_quarterly_periods_even_with_legacy_frequency_settings(
        self,
    ):
        for frequency in ["monthly", "yearly", "custom"]:
            with self.subTest(frequency=frequency):
                account = self.account(name="Legacy " + frequency)
                account.interest_frequency = frequency
                if frequency == "custom":
                    account.interest_period_type = "date_range"
                    account.interest_start_date = date(2026, 1, 1)
                    account.interest_end_date = date(2026, 12, 31)
                account.save()
                self.balances(account, [1000] * 3)
                year = self.year(account)
                q = post_interest_quarter(year.pk, 1, today=date(2026, 4, 1))
                self.assertEqual(q.interest, Decimal("30"))
                self.assertEqual(q.period_end, date(2026, 3, 31))
                self.assertIn("Quarterly", account.interest_period_display)

    def test_posted_quarter_frequency_is_retained_until_its_year_is_closed(self):
        account = self.account()
        self.balances(account, [1000] * 3)
        year = self.year(account)
        post_interest_quarter(year.pk, 1, today=date(2026, 4, 1))
        account.interest_frequency = "monthly"
        with self.assertRaises(ValidationError):
            account.save()
        post_interest_year(year.pk, today=date(2027, 1, 1))
        account.save()
        self.assertEqual(account.interest_frequency, "monthly")

    def test_posting_requires_interest_permission_and_current_member_access(self):
        from django.contrib.auth.models import Permission

        account = self.account()
        self.balances(account, [1000] * 3)
        year = self.year(account)
        with self.assertRaises(PermissionDenied):
            post_interest_quarters(year.pk, actor=self.user, today=date(2026, 4, 1))
        self.user.user_permissions.add(
            Permission.objects.get(codename="change_depositinterestyear")
        )
        self.user = type(self.user).objects.get(pk=self.user.pk)
        self.user.assigned_districts.clear()
        with self.assertRaises(PermissionDenied):
            post_interest_quarter(year.pk, 1, actor=self.user, today=date(2026, 4, 1))
        self.assertFalse(year.posted_quarters.exists())

    def test_database_rejects_orphan_payables_and_detaching_a_link(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL integrity trigger")
        account = self.account()
        from django.db import IntegrityError

        for mutate in [
            lambda: m.PaymentType.objects.filter(pk=account.pk).update(
                interest_payable_sub_account=None
            ),
            lambda: m.PaymentType.objects.bulk_create(
                [
                    m.PaymentType(
                        account_type=self.parent.interest_payable_account,
                        name="Raw orphan",
                    )
                ]
            ),
        ]:
            with transaction.atomic(), self.assertRaises(IntegrityError):
                with transaction.atomic():
                    mutate()
                    connection.check_constraints()
        account.refresh_from_db()
        self.assertIsNotNone(account.interest_payable_sub_account_id)

    def test_database_protects_posted_snapshots_and_transactions(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL immutable-history trigger")
        account = self.account()
        self.balances(account, [1000] * 3)
        q = post_interest_quarter(self.year(account).pk, 1, today=date(2026, 4, 1))
        from django.db import IntegrityError

        for sql, values in [
            (
                "UPDATE members_depositinterestquarter SET interest=999 WHERE id=%s",
                [q.pk],
            ),
            (
                "UPDATE members_paymenttransaction SET credit=999 WHERE id=%s",
                [q.ledger_transaction_id],
            ),
        ]:
            with self.assertRaises(IntegrityError), transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(sql, values)


@override_settings(FINANCIAL_YEAR_START_MONTH=1)
class ConcurrentQuarterPostingTests(TransactionTestCase):
    def test_concurrent_retry_creates_one_snapshot_and_one_credit(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL row locking")
        for code, name in [("COL", "Colombo"), ("KAN", "Kandy")]:
            m.District.objects.get_or_create(
                code=code, defaults={"name": name, "province": "Western"}
            )
        for name in ["Special Deposit", "Fix Deposit"]:
            m.PaymentType.objects.get_or_create(name=name)
        test_transactions.TransactionTests.setUpTestData.__func__(type(self))
        parent = m.AccountType.objects.create(
            name="Concurrent deposit", create_interest_payable=True
        )
        account = m.PaymentType.objects.create(
            name="Concurrent main", account_type=parent, interest_rate="12"
        )
        opening = m.OpeningBalance.objects.create(
            member=self.member, balance_date=date(2026, 1, 1)
        )
        m.OpeningBalanceAmount.objects.create(
            opening_balance=opening, payment_type=account, amount="1000"
        )
        year = save_interest_year(
            self.member, account, date(2026, 1, 1), today=date(2026, 4, 1)
        )
        ready = Barrier(2)

        def worker():
            close_old_connections()
            try:
                ready.wait(timeout=15)
                return post_interest_quarter(year.pk, 1, today=date(2026, 4, 1)).pk
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: worker(), range(2)))
        self.assertEqual(results[0], results[1])
        self.assertEqual(year.posted_quarters.count(), 1)
        self.assertEqual(
            m.PaymentTransaction.objects.filter(source="interest").count(), 1
        )
