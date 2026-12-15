import csv
from datetime import timedelta
from decimal import Decimal
from io import StringIO
from types import SimpleNamespace
from uuid import uuid4

from django.contrib.auth.models import Permission
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from . import (
    loan_services,
    models as m,
    test_contribution_loan_allocations as loan_fixtures,
)
from .member_ledger_reports import repayment_totals
from .test_support import legacy_member


class MemberLedgerSheetTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        loan_fixtures.ContributionLoanAllocationTests.setUpTestData.__func__(cls)
        office = m.OfficeLocation.objects.create(
            district=cls.district, name="Private report office", code="PRIVATE-REPORT"
        )
        cls.foreign = legacy_member(
            district=cls.district,
            office_location=office,
            member_no="PRIVATE-REPORT-MEMBER",
            full_name="Hidden report member",
            nic_no="199012345699",
            gender="female",
            salary=0,
            office_address="Office",
            private_address="Home",
            phone_mobile="0771234567",
        )

    def setUp(self):
        self.client.force_login(self.operator)

    def grant(self, *codes):
        self.operator.user_permissions.set(
            Permission.objects.filter(
                content_type__app_label="members", codename__in=codes
            )
        )

    def sheet(self, member=None, **params):
        return self.client.get(
            reverse("member_ledger_sheet", args=[(member or self.member).pk]), params
        )

    def statement(self, loan=None, member=None, **params):
        return self.client.get(
            reverse(
                "member_loan_statement",
                args=[(member or self.member).pk, (loan or self.loan).pk],
            ),
            params,
        )

    def pay(self, amount, **kwargs):
        return loan_services.post_repayment(
            self.admin,
            self.loan.pk,
            amount=amount,
            received_on=self.today,
            operation_key=uuid4(),
            confirmed=True,
            **kwargs,
        )

    def test_account_sheet_reconciles_opening_and_postings_and_links_all_transactions(
        self,
    ):
        account = self.types["Special Deposit"]
        parent = m.OpeningBalance.objects.create(
            member=self.member, balance_date=self.today - timedelta(days=10)
        )
        m.OpeningBalanceAmount.objects.create(
            opening_balance=parent, payment_type=account, amount=1000
        )
        for offset, debit, credit in (
            (-11, 0, 999),
            (-9, 0, 200),
            (-8, 50, 0),
            (1, 0, 9999),
        ):
            m.PaymentTransaction.objects.create(
                member=self.member,
                payment_type=account,
                transaction_date=self.today + timedelta(days=offset),
                debit=debit,
                credit=credit,
                created_by=self.admin,
            )
        response = self.sheet()
        self.assertEqual(response.status_code, 200)
        row = response.context["row"]
        item = next(a for a in row["accounts"] if a["payment_type_id"] == account.pk)
        self.assertEqual(
            (
                item["brought_forward"],
                item["total_credit"],
                item["total_debit"],
                item["final_balance"],
            ),
            (1000, 200, 50, 1150),
        )
        self.assertEqual(row["account_total"], 1150)
        statement = self.client.get(item["statement_url"])
        self.assertEqual(statement.status_code, 200)
        self.assertEqual(statement.context["final_balance"], 1150)
        self.assertEqual(statement.context["page_obj"].paginator.count, 2)

    def test_registered_accounts_with_no_postings_show_zero_without_counting_unpaid_plans(
        self,
    ):
        response = self.sheet()
        self.assertEqual(response.context["row"]["account_total"], 0)
        expected = set(self.plan.amounts.values_list("payment_type_id", flat=True))
        self.assertEqual(
            {a["payment_type_id"] for a in response.context["row"]["accounts"]},
            expected,
        )
        self.assertTrue(
            all(a["final_balance"] == 0 for a in response.context["row"]["accounts"])
        )

    def test_partial_and_full_month_payments_change_actual_remaining_instalments(self):
        self.pay("15000", reference="LEDGER-PARTIAL")
        response = self.statement()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["paid"]["principal"], 13000)
        self.assertEqual(response.context["paid"]["interest"], 2000)
        self.assertEqual(response.context["paid"]["total"], 15000)
        self.assertEqual(response.context["progress"]["remaining_months"], 18)
        self.assertEqual(response.context["loan"].outstanding_total, 321000)
        self.assertContains(response, "LEDGER-PARTIAL")
        self.pay("3666.67")
        response = self.statement()
        self.assertEqual(response.context["progress"]["remaining_months"], 17)
        self.assertEqual(response.context["paid"]["total"], Decimal("18666.67"))
        self.assertEqual(
            response.context["loan"].outstanding_total, Decimal("317333.33")
        )
        sheet = self.sheet()
        item = next(
            item
            for item in sheet.context["row"]["loans"]
            if item["loan"].pk == self.loan.pk
        )
        self.assertEqual(item["remaining_months"], 17)

    def test_disabled_loan_remains_on_sheet_with_amount_still_payable(self):
        loan_services.set_loan_active(
            self.admin, self.loan.pk, False, "Retain for report"
        )
        item = next(
            item
            for item in self.sheet().context["row"]["loans"]
            if item["loan"].pk == self.loan.pk
        )
        self.assertFalse(item["loan"].is_active)
        self.assertEqual(item["loan"].outstanding_total, 336000)
        self.assertEqual(item["remaining_months"], 18)

    def test_approved_transfer_reversal_reconciles_paid_total_and_outstanding(self):
        from . import account_transfer_services as transfers

        self.operator.user_permissions.add(
            *Permission.objects.filter(
                content_type__app_label="members",
                codename__in=(
                    "add_accounttransfer",
                    "submit_accounttransfer",
                    "reverse_accounttransfer",
                ),
            )
        )
        source = self.types["Special Deposit"]
        m.PaymentTransaction.objects.create(
            member=self.member,
            payment_type=source,
            transaction_date=self.today,
            credit=50000,
        )
        obj = transfers.save_draft(
            self.operator,
            operation_key=uuid4(),
            member=self.member,
            transfer_date=self.today,
            from_account=source,
            to_account=None,
            to_loan=self.loan,
            amount=Decimal("15000"),
            reason="Approved report recovery",
            remarks="",
            initiated_by_edcs=True,
            authorization_reference="Member instruction",
        )
        transfers.submit(self.operator, obj.pk)
        transfers.decide(self.admin, obj.pk, authorization_verified=True)
        self.assertEqual(self.statement().context["paid"]["total"], 15000)
        transfers.request_reversal(
            self.operator, obj.pk, day=self.today, reason="Approved correction"
        )
        transfers.decide_reversal(self.admin, obj.pk)
        response = self.statement()
        self.assertEqual(response.context["paid"]["total"], 0)
        self.assertEqual(response.context["loan"].outstanding_total, 336000)
        self.assertEqual(response.context["progress"]["remaining_months"], 18)
        self.assertEqual(
            [posting.cash_received for posting in response.context["page_obj"]],
            [15000, -15000],
        )

    def test_overdue_instalment_is_included_in_both_amount_due_and_remaining_months(
        self,
    ):
        loan = loan_services.record_department_loan(
            self.admin,
            member=self.member,
            loan_name=self.product,
            account_number="REPORT-OVERDUE",
            amount=1200,
            period_months=12,
            rate_frequency="monthly",
            monthly_principal=100,
            monthly_interest=10,
            first_repayment_date=self.today - timedelta(days=1),
        )
        response = self.statement(loan)
        self.assertEqual(response.context["progress"]["overdue"], 110)
        self.assertEqual(response.context["progress"]["remaining_months"], 12)
        self.assertEqual(response.context["loan"].outstanding_total, 1320)

    def test_settled_loan_shows_zero_payable_and_no_remaining_months(self):
        self.pay("336000")
        response = self.statement()
        self.assertEqual(response.context["loan"].outstanding_total, 0)
        self.assertEqual(response.context["progress"]["remaining_months"], 0)
        self.assertIsNone(response.context["progress"]["next_due"])
        self.assertEqual(response.context["paid"]["total"], 336000)

    def test_child_balances_are_separate_and_link_to_the_child_statement(self):
        self.client.force_login(self.admin)
        child = m.Child.objects.create(
            member=self.member, name="Report child", date_of_birth="2015-01-01"
        )
        deposit = m.ChildDeposit.objects.create(
            child=child,
            deposit_type=m.ChildDepositType.objects.first(),
            opened_on=self.today,
            opening_amount=100,
        )
        m.ChildDepositTransaction.objects.create(
            deposit=deposit,
            transaction_date=self.today,
            credit=50,
            created_by=self.admin,
        )
        row = self.sheet().context["row"]
        self.assertEqual(row["child_total"], 150)
        self.assertEqual(row["account_total"], 0)
        self.assertEqual(row["children"][0].as_of_balance, 150)

    def test_deposit_secured_loan_uses_existing_principal_and_interest_balances(self):
        from .fix_deposit_services import issue_loan

        self.client.force_login(self.admin)
        policy = m.FixDepositPolicy.objects.get(payment_type=self.types["Fix Deposit"])
        policy.loan_interest_rate = 8
        policy.save()
        account = m.FixDepositAccount.objects.create(
            member=self.member,
            policy=policy,
            cycle_started_on=self.today - timedelta(days=400),
        )
        m.PaymentTransaction.objects.create(
            member=self.member,
            payment_type=policy.payment_type,
            transaction_date=self.today,
            credit=100000,
        )
        loan = issue_loan(self.admin, account.pk, self.today, Decimal("1000"))
        response = self.sheet()
        self.assertEqual(response.context["row"]["fix_loan_total"], 1000)
        self.assertEqual(response.context["row"]["fix_loans"][0]["loan"].pk, loan.pk)

    def test_report_is_scoped_and_foreign_member_and_mismatched_loan_return_404(self):
        response = self.client.get(reverse("member_ledger_sheets"))
        self.assertEqual(response.context["page_obj"].paginator.count, 1)
        self.assertNotContains(response, self.foreign.full_name)
        self.assertEqual(self.sheet(self.foreign).status_code, 404)
        self.client.force_login(self.admin)
        self.assertEqual(self.statement(member=self.foreign).status_code, 404)

    def test_individual_module_permissions_hide_other_financial_sections_and_exports(
        self,
    ):
        self.grant("view_paymenttransaction")
        response = self.sheet()
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Member loan accounts")
        self.assertEqual(response.context["row"]["loans"], [])
        self.assertEqual(self.statement().status_code, 403)
        export = self.sheet(export="csv")
        text = b"".join(export.streaming_content).decode("utf-8-sig")
        self.assertNotIn("Member loan payable", text)
        self.grant("view_loanaccount")
        response = self.sheet()
        self.assertNotContains(response, "Member accounts</h2>")
        self.assertContains(response, self.loan.account_number)
        statement = self.statement()
        self.assertEqual(statement.status_code, 200)
        self.assertNotContains(statement, "Payments and loan transactions")

    def test_no_financial_permission_denies_report_and_navigation(self):
        self.grant("view_member")
        self.assertEqual(
            self.client.get(reverse("member_ledger_sheets")).status_code, 403
        )
        self.assertEqual(self.sheet().status_code, 403)
        response = self.client.get(reverse("dashboard"))
        self.assertNotContains(response, f'href="{reverse("member_ledger_sheets")}"')
        self.client.logout()
        self.assertEqual(self.sheet().status_code, 302)

    def test_search_and_lager_filters_preserve_scope_in_csv_export(self):
        url = reverse("member_ledger_sheets")
        response = self.client.get(
            url, {"q": self.member.member_no, "lager": self.member.lager_id}
        )
        self.assertEqual(response.context["page_obj"].paginator.count, 1)
        self.assertEqual(
            self.client.get(url, {"q": "missing"}).context["page_obj"].paginator.count,
            0,
        )
        self.assertEqual(
            self.client.get(
                url, {"lager": self.foreign.lager_id, "export": "csv"}
            ).status_code,
            400,
        )
        export = self.client.get(url, {"q": self.member.member_no, "export": "csv"})
        text = b"".join(export.streaming_content).decode("utf-8-sig")
        records = list(csv.reader(StringIO(text)))
        loan_row = next(
            row
            for row in records
            if len(row) > 5 and self.loan.account_number in row[5]
        )
        self.assertEqual(loan_row[-2:], ["336000.00", "18"])
        self.assertNotIn(self.foreign.full_name, text)

    def test_csv_escapes_user_supplied_formulas_and_exports_negative_balances_as_numbers(
        self,
    ):
        account = m.PaymentType.objects.create(name="=2+2")
        m.PaymentTransaction.objects.create(
            member=self.member,
            payment_type=account,
            transaction_date=self.today,
            debit=10,
        )
        response = self.sheet(export="csv")
        records = list(
            csv.reader(
                StringIO(b"".join(response.streaming_content).decode("utf-8-sig"))
            )
        )
        row = next(row for row in records if len(row) > 5 and row[5] == "'=2+2")
        self.assertEqual(row[-2], "-10.00")

    def test_report_gets_and_exports_do_not_create_financial_or_audit_records(self):
        watched = (
            m.PaymentTransaction,
            m.PaymentReceipt,
            m.LoanRepayment,
            m.LoanAllocation,
            m.DepositInterestYear,
            m.AuditLog,
            m.LoanDeductionBatch,
        )
        before = [model.objects.count() for model in watched]
        self.sheet()
        self.statement()
        self.client.get(reverse("member_ledger_sheets"))
        list(self.sheet(export="csv").streaming_content)
        self.assertEqual([model.objects.count() for model in watched], before)
        self.assertEqual(
            self.client.post(
                reverse("member_ledger_sheet", args=[self.member.pk]), {}
            ).status_code,
            405,
        )


class RecordedRepaymentTotalTests(SimpleTestCase):
    def test_reversals_reduce_cash_received_and_waivers_are_not_cash_payments(self):
        def posting(kind, principal=0, interest=0, charges=0):
            return SimpleNamespace(
                kind=kind,
                principal=Decimal(principal),
                interest=Decimal(interest),
                charges=Decimal(charges),
            )

        totals = repayment_totals(
            [
                posting("disbursement", 1000),
                posting("repayment", 10, 2, 1),
                posting("reversal", 3, 1),
                posting("waiver", interest=4),
            ]
        )
        self.assertEqual(
            totals,
            {"principal": 7, "interest": 1, "charges": 1, "waived": 4, "total": 9},
        )
