from datetime import date
from decimal import Decimal

from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse

from . import models as m
from . import test_transactions as fixture


class MemberDashboardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        fixture.TransactionTests.setUpTestData.__func__(cls)
        cls.user.user_permissions.add(Permission.objects.get(codename="view_member"))
        opening = m.OpeningBalance.objects.create(
            member=cls.member, balance_date=date(2026, 1, 1)
        )
        m.OpeningBalanceAmount.objects.create(
            opening_balance=opening, payment_type=cls.payment_type, amount="1000"
        )
        for member, credit in ((cls.member, "100"), (cls.other, "5000")):
            m.PaymentTransaction.objects.create(
                member=member,
                payment_type=cls.payment_type,
                transaction_date=date(2026, 2, 1),
                credit=credit,
            )
        m.PaymentTransaction.objects.create(
            member=cls.member,
            payment_type=cls.payment_type,
            transaction_date=date(2026, 2, 2),
            debit="25",
        )

    def setUp(self):
        self.client.force_login(self.user)

    def test_deposit_dashboard_has_only_four_totals_and_no_member_breakdown(self):
        for route in ("reports_deposits", "payment_transaction_report"):
            response = self.client.get(reverse(route))
            self.assertEqual(response.status_code, 200)
            for label in (
                "Starting balances / brought forward",
                "Total debit",
                "Total credit",
                "Final balance",
            ):
                self.assertContains(response, label)
            self.assertContains(response, 'class="card p-6"', count=4)
            self.assertNotContains(response, "Balances by member and subaccount")
            self.assertNotContains(response, "View statement")
            self.assertEqual(response.context["final_balance"], Decimal("6075"))

    def test_member_dashboard_has_own_balances_and_keeps_existing_profile_links(self):
        for route in ("member_detail", "member_dashboard"):
            response = self.client.get(reverse(route, args=[self.member.pk]))
            self.assertContains(response, "Member dashboard")
            self.assertContains(response, "Balances by member and subaccount")
            report = response.context["deposit_report"]
            self.assertEqual(report["final_balance"], Decimal("1075"))
            self.assertEqual(
                {row["member_id"] for row in report["rows"]}, {self.member.pk}
            )
            self.assertContains(response, "View statement")
        directory = self.client.get(reverse("member_list"))
        self.assertContains(
            directory, reverse("member_dashboard", args=[self.member.pk])
        )

    def test_dashboard_filters_cannot_change_member_and_preserve_statement_dates(self):
        response = self.client.get(
            reverse("member_dashboard", args=[self.member.pk]),
            {
                "member": self.other.pk,
                "date_from": "2026-02-02",
                "date_to": "2026-02-10",
            },
        )
        report = response.context["deposit_report"]
        self.assertEqual(report["total_brought_forward"], Decimal("1100"))
        self.assertEqual(report["total_debit"], Decimal("25"))
        self.assertEqual(report["total_credit"], Decimal("0"))
        self.assertEqual(report["final_balance"], Decimal("1075"))
        self.assertIn("date_from=2026-02-02", report["rows"][0]["statement_url"])
        invalid = self.client.get(
            reverse("member_dashboard", args=[self.member.pk]), {"date_from": "invalid"}
        )
        self.assertTrue(invalid.context["deposit_report"]["form"].errors)
        self.assertNotContains(invalid, "data-final-balance")

    def test_financial_view_permission_and_member_scope_are_required(self):
        self.assertEqual(
            self.client.get(
                reverse("member_dashboard", args=[self.foreign.pk])
            ).status_code,
            404,
        )
        self.user.user_permissions.set(
            Permission.objects.filter(codename="view_member")
        )
        response = self.client.get(reverse("member_dashboard", args=[self.member.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.context["deposit_report"])
        self.assertNotContains(response, "Balances by member and subaccount")
        self.assertNotContains(response, "data-final-balance")
