import csv
import io
from decimal import Decimal

from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse

from . import models as m
from . import test_member_transfers as transfer_fixture


class MemberActivityReportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        transfer_fixture.MemberTransferTests.setUpTestData.__func__(cls)

    def setUp(self):
        self.client.force_login(self.actor)

    def transfer(self, index=1, **overrides):
        return transfer_fixture.MemberTransferTests.transfer(self, index, **overrides)

    def reader(self, name, district, *extra):
        return transfer_fixture.MemberTransferTests.reader(self, name, district, *extra)

    def report(self, index=0, branch=False, export=False, client=None, **params):
        name = "branch_activity" if branch else "lager_member_activity"
        if export:
            name += "_export"
        pk = self.offices[index].district_id if branch else self.lagers[index].pk
        return (client or self.client).get(reverse(name, args=[pk]), params)

    def csv_rows(self, response):
        content = b"".join(response.streaming_content).decode("utf-8-sig")
        return list(csv.DictReader(io.StringIO(content)))

    def test_same_day_transactions_belong_to_their_original_ledgers(self):
        m.PaymentTransaction.objects.create(
            member=self.member,
            payment_type=self.payment_type,
            transaction_date=self.today,
            credit="50",
            reference="BEFORE-SAME-DAY",
        )
        transfer = self.transfer()
        m.PaymentTransaction.objects.create(
            member=self.member,
            payment_type=self.payment_type,
            transaction_date=self.today,
            credit="75",
            reference="AFTER-SAME-DAY",
        )
        source = self.report().context["page_obj"][0]
        destination = self.report(index=1).context["page_obj"][0]
        self.assertEqual(source["ledger"].pk, transfer.from_ledger_id)
        self.assertEqual(source["member_transactions"]["count"], 2)
        self.assertEqual(source["member_transactions"]["credit"], Decimal("250"))
        self.assertEqual(destination["member_transactions"]["count"], 1)
        self.assertEqual(destination["member_transactions"]["credit"], Decimal("75"))
        self.assertEqual(source["member_deposits"], Decimal("1250"))
        self.assertEqual(destination["opening_member_deposits"], Decimal("1250"))
        self.assertEqual(destination["member_deposits"], Decimal("1325"))
        self.assertEqual(source["child_transactions"]["count"], 1)
        self.assertEqual(source["child_deposits"], Decimal("120"))
        self.assertEqual(destination["child_transactions"]["count"], 0)
        self.assertEqual(destination["opening_child_deposits"], Decimal("120"))

    def test_branch_retains_departed_member_and_receiving_branch_shows_carried_balances(
        self,
    ):
        self.transfer()
        for index, expected_balance in ((0, Decimal("1200")), (1, Decimal("1200"))):
            _, client = self.reader(
                f"activity-reader-{index}",
                self.offices[index].district,
                "view_district",
                "view_lager",
                "view_paymenttransaction",
            )
            response = self.report(index=index, branch=True, client=client)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(len(response.context["page_obj"]), 1)
            row = response.context["page_obj"][0]
            self.assertEqual(row["member_deposits"], expected_balance)
            self.assertContains(response, "TRANSFER-001")
            self.assertEqual(
                self.report(index=1 - index, branch=True, client=client).status_code,
                404,
            )
            self.assertEqual(
                self.report(index=1 - index, client=client).status_code, 404
            )

    def test_historical_member_name_and_balances_are_retained(self):
        self.transfer()
        self.member.refresh_from_db()
        self.member.full_name = "Updated destination name"
        self.member.save()
        m.PaymentTransaction.objects.create(
            member=self.member,
            payment_type=self.payment_type,
            transaction_date=self.today,
            credit="90",
        )
        response = self.report(q="Original Member")
        self.assertContains(response, "Original Member")
        self.assertNotContains(response, "Updated destination name")
        self.assertEqual(
            response.context["page_obj"][0]["member_deposits"], Decimal("1200")
        )
        self.assertEqual(
            self.report(q="Updated destination name")
            .context["page_obj"]
            .paginator.count,
            0,
        )

    def test_deposit_loan_outstanding_uses_frozen_transfer_snapshot(self):
        account = m.FixDepositAccount.objects.create(
            member=self.member,
            policy=m.FixDepositPolicy.objects.first(),
            cycle_started_on=self.today,
        )
        loan = m.FixDepositLoan.objects.create(
            account=account,
            issued_on=self.today,
            principal="200",
            interest_rate="8",
            deposit_balance_at_issue="1200",
            maximum_loan_at_issue="1000",
        )
        m.FixLoanEntry.objects.create(
            loan=loan,
            entry_date=self.today,
            kind="interest",
            interest_amount="10",
        )
        self.transfer()
        m.FixLoanEntry.objects.create(
            loan=loan,
            entry_date=self.today,
            kind="repayment",
            principal_amount="20",
            interest_amount="5",
        )
        self.assertEqual(
            self.report().context["page_obj"][0]["deposit_loan_due"], Decimal("210")
        )
        self.assertEqual(
            self.report(index=1).context["page_obj"][0]["deposit_loan_due"],
            Decimal("185"),
        )

    def test_report_and_export_hide_unavailable_financial_modules(self):
        self.transfer()
        _, client = self.reader(
            "non-financial-activity-reader",
            self.offices[0].district,
            "view_district",
            "view_lager",
        )
        row = self.report(client=client).context["page_obj"][0]
        for key in (
            "member_deposits",
            "child_deposits",
            "member_transactions",
            "child_transactions",
            "deposit_loan_due",
            "member_loan_due",
        ):
            self.assertNotIn(key, row)
        exported = self.csv_rows(self.report(export=True, client=client))[0]
        self.assertEqual(exported["Member deposits (LKR)"], "")
        self.assertEqual(exported["Child deposits (LKR)"], "")
        self.assertEqual(exported["Member transactions"], "")

    def test_filters_and_exports_preserve_ledger_periods(self):
        self.transfer()
        self.assertEqual(
            self.report(status="active").context["page_obj"].paginator.count, 0
        )
        self.assertEqual(
            self.report(status="transferred").context["page_obj"].paginator.count, 1
        )
        self.assertEqual(
            self.report(q="unknown").context["page_obj"].paginator.count, 0
        )
        self.assertEqual(
            self.report(branch=True, lager=self.lagers[1].pk, export=True).status_code,
            400,
        )
        self.assertEqual(self.report(status="invalid", export=True).status_code, 400)
        rows = self.csv_rows(self.report(export=True))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["Member no"], "TRANSFER-001")
        self.assertEqual(Decimal(rows[0]["Member deposits (LKR)"]), Decimal("1200"))
        self.assertEqual(rows[0]["Transferred to"], self.offices[1].district.name)
        self.assertEqual(rows[0]["Member transactions"], "1")

    def test_csv_escapes_member_names_that_look_like_formulas(self):
        self.member.full_name = "=formula"
        self.member.save()
        row = self.csv_rows(self.report(export=True))[0]
        self.assertEqual(row["Member name"], "'=formula")

    def test_report_requires_ledger_permission_and_get(self):
        user, client = self.reader(
            "activity-without-ledger",
            self.offices[0].district,
            "view_lager",
            "view_district",
        )
        user.user_permissions.remove(
            Permission.objects.get(codename="view_memberledger")
        )
        self.assertEqual(self.report(client=client).status_code, 403)
        self.assertEqual(self.report(branch=True, client=client).status_code, 403)
        self.assertEqual(
            self.client.post(
                reverse("lager_member_activity", args=[self.lagers[0].pk])
            ).status_code,
            405,
        )
