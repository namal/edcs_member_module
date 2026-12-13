from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.db.models import Sum
from django.test import TestCase, TransactionTestCase
from django.urls import reverse

from . import loan_services, models as m, test_contributions
from . import test_contribution_loan_allocations as fixtures
from .account_transaction_forms import AccountTransactionForm
from .account_transaction_services import post_loan_credit


class DebitCreditLoanTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        fixtures.ContributionLoanAllocationTests.setUpTestData.__func__(cls)

    def setUp(self):
        self.client.force_login(self.operator)

    def payload(self, **changes):
        return (
            dict(
                member=self.member.pk,
                payment_type=f"loan:{self.loan.pk}",
                transaction_date=self.today.isoformat(),
                debit="0",
                credit="15000",
                reference="DEBIT-CREDIT-LOAN",
                description="Received loan credit",
                operation_key=str(uuid4()),
            )
            | changes
        )

    def review(self, data=None):
        data = data or self.payload()
        response = self.client.get(
            reverse("payment_transaction_loan_preview"),
            dict(
                member=data["member"],
                loan=data["payment_type"].split(":")[1],
                received_on=data["transaction_date"],
                amount=str(data["credit"]).replace(",", ""),
            ),
        )
        self.assertEqual(response.status_code, 200, response.content)
        return {
            **data,
            "loan_review_hash": response.json()["fingerprint"],
            "loan_confirmed": "on",
        }

    def post(self, data=None):
        return self.client.post(
            reverse("payment_transaction_create"), self.review(data)
        )

    def test_example_records_loan_credit_and_audit_without_deposit_credit(self):
        schedule = list(
            self.loan.instalments.values_list("principal", "interest", "due_date")
        )
        self.assertRedirects(
            self.post(), reverse("loan_account_detail", args=[self.loan.pk])
        )
        posting = self.loan.postings.get(kind="repayment")
        self.assertEqual((posting.interest, posting.principal), (2000, 13000))
        self.assertEqual(posting.posted_by, self.operator)
        self.assertEqual(posting.source_module, "debit_credit")
        self.assertEqual(posting.posted_on, self.today)
        self.assertFalse(m.PaymentTransaction.objects.exists())
        self.assertFalse(m.PaymentReceipt.objects.exists())
        self.loan.refresh_from_db()
        self.assertEqual(self.loan.outstanding_principal, 287000)
        row = self.loan.instalments.get(number=1)
        self.assertEqual(row.principal - row.principal_received, Decimal("3666.67"))
        self.assertEqual(row.payment_status, "Partially Paid")
        self.assertEqual(
            schedule,
            list(
                self.loan.instalments.values_list("principal", "interest", "due_date")
            ),
        )
        event = m.LedgerRecord.objects.get(
            source_model="members.loanrepayment", source_id=posting.pk
        ).events.get(action="created")
        self.assertEqual(event.actor, self.operator)
        self.assertEqual(event.effective_on, self.today)
        self.assertEqual(
            event.snapshot["data"]["details"]["source_module"], "debit_credit"
        )
        self.assertTrue(
            m.AuditLog.objects.filter(
                source_model="members.loanrepayment", source_id=posting.pk
            ).exists()
        )

    def test_full_partial_and_insufficient_interest_payments(self):
        for amount, interest, principal, status in (
            ("18666.67", "2000", "16666.67", "Paid"),
            ("15000", "2000", "13000", "Partially Paid"),
            ("1500", "1500", "0", "Partially Paid"),
        ):
            with self.subTest(amount=amount):
                loan = loan_services.record_department_loan(
                    self.admin,
                    member=self.member,
                    loan_name=self.product,
                    account_number=f"DEBIT-{uuid4().hex[:8]}",
                    amount=300000,
                    period_months=18,
                    rate_frequency="monthly",
                    monthly_principal="16666.67",
                    monthly_interest=2000,
                    first_repayment_date=self.today,
                )
                self.assertEqual(
                    self.post(
                        self.payload(payment_type=f"loan:{loan.pk}", credit=amount)
                    ).status_code,
                    302,
                )
                posting = loan.postings.get(kind="repayment")
                self.assertEqual(
                    (posting.interest, posting.principal),
                    (Decimal(interest), Decimal(principal)),
                )
                row = loan.instalments.get(number=1)
                self.assertEqual(row.payment_status, status)
                self.assertEqual(
                    row.interest - row.interest_received,
                    Decimal(2000) - Decimal(interest),
                )

    def test_multiple_loans_and_labels_are_individually_selectable(self):
        response = self.client.get(
            reverse("payment_transaction_loan_accounts"), dict(member=self.member.pk)
        )
        self.assertEqual(
            {row["id"] for row in response.json()["accounts"]},
            {self.loan.pk, self.second_loan.pk},
        )
        for row in response.json()["accounts"]:
            self.assertIn(row["account_number"], row["label"])
            self.assertIn("Outstanding LKR", row["label"])
        self.assertEqual(
            self.post(
                self.payload(payment_type=f"loan:{self.second_loan.pk}", credit="5500")
            ).status_code,
            302,
        )
        self.second_loan.refresh_from_db()
        self.loan.refresh_from_db()
        self.assertEqual(self.second_loan.outstanding_principal, 55000)
        self.assertEqual(self.loan.outstanding_principal, 300000)

    def test_backdated_credit_recalculates_later_payment(self):
        later = loan_services.post_repayment(
            self.operator,
            self.loan.pk,
            amount=1000,
            received_on=self.today,
            confirmed=True,
            operation_key=uuid4(),
        )
        past = self.today - timedelta(days=1)
        self.assertEqual(
            self.post(self.payload(transaction_date=past.isoformat())).status_code, 302
        )
        later.refresh_from_db()
        self.assertEqual((later.interest, later.principal), (0, 1000))
        self.assertEqual(
            loan_services.balances_as_of(self.loan, past)["principal"], 287000
        )
        self.loan.refresh_from_db()
        self.assertEqual(self.loan.outstanding_principal, 286000)

    def test_all_three_sources_share_one_loan_and_transaction_history(self):
        loan_services.post_repayment(
            self.operator,
            self.loan.pk,
            amount=1000,
            received_on=self.today,
            confirmed=True,
            operation_key=uuid4(),
        )
        data = fixtures.ContributionLoanAllocationTests.payload(
            self,
            [(self.loan, "1000")],
            received_on=(self.today - timedelta(days=1)).isoformat(),
        )
        data = test_contributions.ContributionTests.preview(self, data)
        self.assertEqual(
            self.client.post(reverse("contribution_create"), data).status_code, 302
        )
        self.assertEqual(
            self.post(
                self.payload(
                    transaction_date=(self.today - timedelta(days=2)).isoformat()
                )
            ).status_code,
            302,
        )
        self.loan.refresh_from_db()
        self.assertEqual(self.loan.outstanding_principal, 285000)
        self.assertEqual(
            {p.source_module for p in self.loan.postings.all()},
            {"member_loans", "receive_contribution", "debit_credit"},
        )
        self.assertEqual(self.loan.postings.count(), 3)
        self.assertEqual(
            m.PaymentTransaction.objects.aggregate(total=Sum("credit"))["total"], 1700
        )

    def test_review_and_confirmation_are_required(self):
        response = self.client.post(
            reverse("payment_transaction_create"), self.payload()
        )
        self.assertEqual(response.status_code, 200)
        self.assertIsNotNone(response.context["form"].loan_preview)
        self.assertContains(response, "287,000.00")
        self.assertFalse(self.loan.postings.exists())
        data = self.review()
        data["loan_confirmed"] = ""
        self.assertEqual(
            self.client.post(reverse("payment_transaction_create"), data).status_code,
            200,
        )
        self.assertFalse(self.loan.postings.exists())

    def test_changed_balance_requires_review_and_fresh_confirmation(self):
        data = self.review()
        loan_services.post_repayment(
            self.operator,
            self.loan.pk,
            amount=500,
            received_on=self.today,
            confirmed=True,
            operation_key=uuid4(),
        )
        response = self.client.post(reverse("payment_transaction_create"), data)
        self.assertContains(response, "Review the current loan repayment allocation")
        self.assertFalse(response.context["form"]["loan_confirmed"].value())
        self.assertEqual(self.loan.postings.count(), 1)

    def test_duplicate_full_settlement_posts_once_and_rejects_changed_data(self):
        data = self.review(self.payload(credit="336000"))
        self.assertEqual(
            self.client.post(reverse("payment_transaction_create"), data).status_code,
            302,
        )
        self.assertEqual(
            self.client.post(reverse("payment_transaction_create"), data).status_code,
            302,
        )
        self.loan.refresh_from_db()
        self.assertEqual(self.loan.status, "settled")
        self.assertEqual(self.loan.postings.count(), 1)
        self.assertEqual(
            self.client.post(
                reverse("payment_transaction_create"), {**data, "reference": "ALTERED"}
            ).status_code,
            200,
        )
        self.assertEqual(self.loan.postings.count(), 1)

    def test_debits_overpayments_future_dates_and_invalid_credits_are_rejected(self):
        for changes in (
            {"debit": "100", "credit": "0"},
            {"debit": "1"},
            {"credit": "336000.01"},
            {"credit": "0"},
            {"credit": "-1"},
            {"credit": "NaN"},
            {"credit": "1.001"},
            {"transaction_date": (self.today + timedelta(days=1)).isoformat()},
            {"operation_key": ""},
        ):
            with self.subTest(changes=changes):
                self.assertFalse(
                    AccountTransactionForm(
                        self.payload(**changes), user=self.operator
                    ).is_valid()
                )
        self.assertFalse(self.loan.postings.exists())

    def test_ineligible_loans_are_excluded(self):
        for status in ("settled", "cancelled", "suspended", "pending"):
            with self.subTest(status=status):
                with loan_services.writing(self.admin):
                    self.loan.status = status
                    self.loan.save()
                response = self.client.get(
                    reverse("payment_transaction_loan_accounts"),
                    dict(member=self.member.pk),
                )
                self.assertNotIn(
                    self.loan.pk, [row["id"] for row in response.json()["accounts"]]
                )
                self.assertFalse(
                    AccountTransactionForm(
                        self.payload(), user=self.operator
                    ).is_valid()
                )

    def test_loan_permission_required_and_normal_deposit_still_works(self):
        self.operator.user_permissions.remove(
            Permission.objects.get(
                content_type__app_label="members", codename="add_loanrepayment"
            )
        )
        self.operator = type(self.operator).objects.get(pk=self.operator.pk)
        self.client.force_login(self.operator)
        self.assertEqual(
            self.client.get(
                reverse("payment_transaction_loan_accounts"),
                dict(member=self.member.pk),
            ).status_code,
            403,
        )
        self.assertFalse(
            AccountTransactionForm(self.payload(), user=self.operator).is_valid()
        )
        self.assertEqual(
            self.client.post(
                reverse("payment_transaction_create"),
                self.payload(
                    payment_type=self.accounts[0].pk, credit="100", operation_key=""
                ),
            ).status_code,
            302,
        )

    def test_another_members_loan_cannot_be_posted(self):
        from .test_support import legacy_member

        other = legacy_member(
            district=self.district,
            office_location=self.member.office_location,
            school=self.member.school,
            lager=self.member.lager,
            member_no="OTHER-DEBIT-BORROWER",
            full_name="Other borrower",
            gender="female",
            nic_no="198012345678",
            admit_date=self.today,
        )
        self.assertFalse(
            AccountTransactionForm(
                self.payload(member=other.pk), user=self.operator
            ).is_valid()
        )
        response = self.client.get(
            reverse("payment_transaction_loan_preview"),
            dict(
                member=other.pk, loan=self.loan.pk, received_on=self.today, amount=100
            ),
        )
        self.assertEqual(response.status_code, 404)
        self.assertFalse(self.loan.postings.exists())

    def test_current_ledger_scope_is_required(self):
        self.operator.assigned_lagers.clear()
        self.client.force_login(self.operator)
        response = self.client.get(
            reverse("payment_transaction_loan_accounts"), dict(member=self.member.pk)
        )
        self.assertIn(response.status_code, (200, 404))
        if response.status_code == 200:
            self.assertEqual(response.json()["accounts"], [])
        self.assertFalse(
            AccountTransactionForm(self.payload(), user=self.operator).is_valid()
        )

    def test_posting_failure_rolls_back_loan_and_ledger_events(self):
        data = self.review()
        with patch.object(
            m.LoanAllocation,
            "save",
            side_effect=ValidationError("Loan allocation unavailable"),
        ):
            self.assertContains(
                self.client.post(reverse("payment_transaction_create"), data),
                "Loan allocation unavailable",
            )
        self.assertFalse(self.loan.postings.exists())
        self.assertFalse(
            m.LedgerRecord.objects.filter(source_model="members.loanrepayment").exists()
        )
        self.loan.refresh_from_db()
        self.assertEqual(self.loan.outstanding_principal, 300000)
        self.assertEqual(self.loan.instalments.get(number=1).received, 0)

    def test_currency_formatting_keeps_review_valid(self):
        data = self.review()
        data["credit"] = "15,000.00"
        self.assertEqual(
            self.client.post(reverse("payment_transaction_create"), data).status_code,
            302,
        )

    def test_operation_key_from_another_repayment_source_cannot_be_reused(self):
        key = uuid4()
        loan_services.post_repayment(
            self.operator,
            self.loan.pk,
            amount=1000,
            received_on=self.today,
            confirmed=True,
            operation_key=key,
        )
        data = self.review(self.payload(operation_key=str(key)))
        response = self.client.post(reverse("payment_transaction_create"), data)
        self.assertContains(response, "already used for a different financial posting")
        self.assertEqual(self.loan.postings.count(), 1)

    def test_historical_member_loan_receipt_without_source_remains_idempotent(self):
        key = uuid4()
        posting = loan_services.post_repayment(
            self.operator,
            self.loan.pk,
            amount=1000,
            received_on=self.today,
            confirmed=True,
            operation_key=key,
        )
        details = {k: v for k, v in posting.details.items() if k != "source_module"}
        with loan_services.writing(self.admin):
            m.LoanRepayment.objects.filter(pk=posting.pk).update(details=details)
        repeated = loan_services.post_repayment(
            self.operator,
            self.loan.pk,
            amount=1000,
            received_on=self.today,
            confirmed=True,
            operation_key=key,
        )
        self.assertEqual(repeated.pk, posting.pk)
        self.assertEqual(repeated.source_module, "member_loans")

    def test_historical_contribution_receipt_source_is_inferred_from_its_link(self):
        data = fixtures.ContributionLoanAllocationTests.payload(
            self, [(self.loan, "1000")]
        )
        data = test_contributions.ContributionTests.preview(self, data)
        self.assertEqual(
            self.client.post(reverse("contribution_create"), data).status_code, 302
        )
        posting = self.loan.postings.get()
        details = {k: v for k, v in posting.details.items() if k != "source_module"}
        with loan_services.writing(self.admin):
            m.LoanRepayment.objects.filter(pk=posting.pk).update(details=details)
        posting.refresh_from_db()
        self.assertEqual(posting.source_module, "receive_contribution")


class DebitCreditLoanConcurrencyTests(TransactionTestCase):
    payload = DebitCreditLoanTests.payload

    def setUp(self):
        fixtures.ContributionLoanAllocationTests.setUpTestData.__func__(self)

    def test_parallel_duplicate_credits_post_once(self):
        from .test_loans import LoanConcurrencyTests

        data = self.payload()
        preview = loan_services.preview_repayment(
            self.admin, self.loan.pk, amount=15000, received_on=self.today
        )
        form = AccountTransactionForm(
            {
                **data,
                "loan_review_hash": preview["fingerprint"],
                "loan_confirmed": "on",
            },
            user=self.admin,
        )
        self.assertTrue(form.is_valid(), form.errors)
        results = LoanConcurrencyTests.parallel(
            self, lambda user: post_loan_credit(user, form.cleaned_data).pk
        )
        self.assertEqual(results[0], results[1])
        self.assertEqual(self.loan.postings.count(), 1)
        self.loan.refresh_from_db()
        self.assertEqual(self.loan.outstanding_principal, 287000)
