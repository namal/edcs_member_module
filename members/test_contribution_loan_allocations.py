from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth.models import Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Sum
from django.test import TestCase, TransactionTestCase
from django.urls import reverse

from . import loan_services, models as m, test_remaining_allocations, test_contributions
from .contribution_forms import ContributionForm
from .contribution_services import allocation_preview, post_receipt
from .transaction_balances import member_balances


class ContributionLoanAllocationTests(TestCase):
    preview = test_contributions.ContributionTests.preview
    post = test_contributions.ContributionTests.post

    @classmethod
    def setUpTestData(cls):
        test_remaining_allocations.MultipleRemainingAllocationTests.setUpTestData.__func__(
            cls
        )
        cls.operator.user_permissions.add(
            *Permission.objects.filter(
                content_type__app_label="members",
                codename__in=(
                    "add_loanrepayment",
                    "view_loanaccount",
                    "view_loanrepayment",
                ),
            )
        )
        cls.product = m.LoanMaster.objects.create(
            code="CONTRIB-LOAN", name="Contribution loan", interest_rate=8
        )
        cls.loan = loan_services.record_department_loan(
            cls.admin,
            member=cls.member,
            loan_name=cls.product,
            account_number="CONTRIB-001",
            amount=300000,
            period_months=18,
            rate_frequency="monthly",
            monthly_principal="16666.67",
            monthly_interest=2000,
            first_repayment_date=cls.today,
        )
        cls.second_loan = loan_services.record_department_loan(
            cls.admin,
            member=cls.member,
            loan_name=cls.product,
            account_number="CONTRIB-002",
            amount=60000,
            period_months=12,
            rate_frequency="monthly",
            monthly_principal=5000,
            monthly_interest=500,
            first_repayment_date=cls.today,
        )

    def setUp(self):
        self.client.force_login(self.operator)

    def payload(self, rows=None, **overrides):
        rows = (
            rows
            if rows is not None
            else [(self.loan, "15000"), (self.accounts[1], "500")]
        )
        amount = Decimal("1700") + sum(
            (Decimal(str(value)) for _, value in rows), Decimal("0")
        )
        data = test_remaining_allocations.MultipleRemainingAllocationTests.payload(
            self, rows, str(amount)
        )
        for index, (account, _) in enumerate(rows):
            if isinstance(account, m.LoanAccount):
                data[f"remaining-{index}-payment_type"] = f"loan:{account.pk}"
        return {**data, **overrides}

    def test_example_posts_mixed_allocations_and_links_loan_to_receipt(self):
        schedule = list(
            self.loan.instalments.values_list("principal", "interest", "due_date")
        )
        data = self.preview(self.payload())
        self.assertFalse(m.PaymentReceipt.objects.exists())
        self.assertEqual(
            self.client.post(reverse("contribution_create"), data).status_code, 302
        )
        receipt = m.PaymentReceipt.objects.get()
        allocation = receipt.allocations.get(loan_repayment__isnull=False)
        posting = allocation.loan_repayment
        self.assertEqual(posting.kind, "repayment")
        self.assertEqual((posting.interest, posting.principal), (2000, 13000))
        self.assertEqual(posting.posted_on, receipt.received_on)
        self.assertIn(receipt.receipt_number, posting.remarks)
        self.assertIsNone(allocation.transaction_id)
        self.assertIsNone(allocation.payment_type_id)
        self.assertIsNone(allocation.child_transaction_id)
        self.assertEqual(allocation.amount, 15000)
        self.loan.refresh_from_db()
        row = self.loan.instalments.get(number=1)
        self.assertEqual(self.loan.outstanding_principal, 287000)
        self.assertEqual(row.principal - row.principal_received, Decimal("3666.67"))
        self.assertEqual(row.payment_status, "Partially Paid")
        self.assertEqual(
            schedule,
            list(
                self.loan.instalments.values_list("principal", "interest", "due_date")
            ),
        )
        self.assertEqual(
            receipt.allocations.aggregate(total=Sum("amount"))["total"], 17200
        )
        self.assertEqual(
            m.PaymentTransaction.objects.aggregate(total=Sum("credit"))["total"], 2200
        )
        balance = member_balances(self.member, self.today)
        self.assertEqual(balance["total"], "2200.00")
        self.assertEqual(balance["remaining_contribution_total"], "500.00")
        self.assertTrue(
            m.LedgerRecord.objects.filter(
                source_model="members.loanrepayment", source_id=posting.pk
            ).exists()
        )
        self.assertTrue(
            m.AuditLog.objects.filter(
                source_model="members.paymentreceiptallocation", source_id=allocation.pk
            ).exists()
        )
        receipt_page = self.client.get(
            reverse("contribution_detail", args=[receipt.pk])
        )
        self.assertContains(receipt_page, "287,000.00")
        self.assertContains(
            receipt_page, reverse("loan_account_detail", args=[self.loan.pk])
        )
        loan_page = self.client.get(reverse("loan_account_detail", args=[self.loan.pk]))
        self.assertContains(
            loan_page, reverse("contribution_detail", args=[receipt.pk])
        )

    def test_preview_uses_same_loan_service_and_shows_applicable_due_amounts(self):
        response = self.client.get(
            reverse("contribution_loan_preview"),
            dict(
                member=self.member.pk,
                loan=self.loan.pk,
                received_on=self.today,
                amount=15000,
            ),
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(
            data,
            loan_services.preview_repayment(
                self.operator, self.loan.pk, amount=15000, received_on=self.today
            ),
        )
        self.assertEqual(data["principal_due"], "16666.67")
        self.assertEqual(data["interest_due"], "2000.00")
        self.assertEqual(data["expected_repayment"], "18666.67")
        self.assertEqual(data["closing_principal"], "287000.00")
        self.assertEqual(data["loan_account_number"], "CONTRIB-001")
        self.assertEqual(data["instalment_due_date"], self.today.isoformat())
        self.assertFalse(m.PaymentReceipt.objects.exists())
        self.assertFalse(self.loan.postings.exists())
        empty = self.client.get(
            reverse("contribution_loan_preview"),
            dict(
                member=self.member.pk,
                loan=self.loan.pk,
                received_on=self.today,
            ),
        )
        self.assertEqual(empty.status_code, 200)
        self.assertEqual(empty.json()["principal_paid"], "0.00")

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
                    account_number=f"CASE-{uuid4().hex[:8]}",
                    amount=300000,
                    period_months=18,
                    rate_frequency="monthly",
                    monthly_principal="16666.67",
                    monthly_interest=2000,
                    first_repayment_date=self.today,
                )
                self.assertEqual(
                    self.post(self.payload([(loan, amount)])).status_code, 302
                )
                posting = loan.postings.get(kind="repayment")
                self.assertEqual(posting.interest, Decimal(interest))
                self.assertEqual(posting.principal, Decimal(principal))
                row = loan.instalments.get(number=1)
                self.assertEqual(row.payment_status, status)
                self.assertEqual(
                    row.interest - row.interest_received,
                    Decimal("2000") - Decimal(interest),
                )

    def test_multiple_loans_are_independently_selectable_and_posted(self):
        self.assertEqual(
            self.post(
                self.payload(
                    [
                        (self.loan, "15000"),
                        (self.second_loan, "5500"),
                        (self.accounts[0], "500"),
                    ]
                )
            ).status_code,
            302,
        )
        receipt = m.PaymentReceipt.objects.get()
        self.assertEqual(
            receipt.allocations.filter(loan_repayment__isnull=False).count(), 2
        )
        self.loan.refresh_from_db()
        self.second_loan.refresh_from_db()
        self.assertEqual(self.loan.outstanding_principal, 287000)
        self.assertEqual(self.second_loan.outstanding_principal, 55000)

    def test_backdated_contribution_recalculates_later_loan_receipt(self):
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
            self.post(self.payload(received_on=past.isoformat())).status_code, 302
        )
        posting = m.PaymentReceiptAllocation.objects.get(
            loan_repayment__isnull=False
        ).loan_repayment
        self.assertEqual(posting.posted_on, past)
        self.assertEqual((posting.interest, posting.principal), (2000, 13000))
        later.refresh_from_db()
        self.assertEqual((later.interest, later.principal), (0, 1000))
        self.assertEqual(
            loan_services.balances_as_of(self.loan, past)["principal"], 287000
        )
        self.loan.refresh_from_db()
        self.assertEqual(self.loan.outstanding_principal, 286000)
        self.assertTrue(
            self.loan.decisions.filter(action="payment_reallocated").exists()
        )

    def test_account_list_is_live_and_excludes_ineligible_loans(self):
        response = self.client.get(
            reverse("contribution_loan_accounts"), dict(member=self.member.pk)
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            {row["id"] for row in response.json()["accounts"]},
            {self.loan.pk, self.second_loan.pk},
        )
        self.assertIn("CONTRIB-001", response.json()["accounts"][0]["label"])
        self.assertIn("Outstanding LKR", response.json()["accounts"][0]["label"])
        with loan_services.writing(self.admin):
            self.loan.status = "settled"
            self.loan.outstanding_principal = self.loan.outstanding_interest = Decimal(
                "0"
            )
            self.loan.save()
            self.second_loan.status = "cancelled"
            self.second_loan.save()
        response = self.client.get(
            reverse("contribution_loan_accounts"), dict(member=self.member.pk)
        )
        self.assertEqual(response.json()["accounts"], [])
        self.assertFalse(
            ContributionForm(self.payload(), user=self.operator).is_valid()
        )

    def test_another_members_loan_cannot_be_submitted(self):
        from .test_support import legacy_member

        other = legacy_member(
            district=self.district,
            office_location=self.member.office_location,
            school=self.member.school,
            lager=self.member.lager,
            member_no="OTHER-LOAN-MEMBER",
            full_name="Other borrower",
            gender="female",
            nic_no="198012345678",
            admit_date=self.today,
        )
        with loan_services.writing(self.admin):
            self.second_loan.member = other
            self.second_loan.save()
        response = self.client.get(
            reverse("contribution_loan_accounts"), dict(member=self.member.pk)
        )
        self.assertNotIn(
            self.second_loan.pk, [row["id"] for row in response.json()["accounts"]]
        )
        self.assertEqual(
            self.client.get(
                reverse("contribution_loan_preview"),
                dict(
                    member=self.member.pk,
                    loan=self.second_loan.pk,
                    received_on=self.today,
                    amount=100,
                ),
            ).status_code,
            404,
        )
        self.assertFalse(
            ContributionForm(
                self.payload([(self.second_loan, 100)]), user=self.operator
            ).is_valid()
        )
        with self.assertRaises(ValidationError):
            allocation_preview(
                self.member,
                self.today,
                1600,
                allocations={
                    str(row.payment_type_id): str(row.amount)
                    for row in self.plan.amounts.filter(amount__gt=0)
                },
                remaining_allocations=[
                    {"loan_account_id": self.second_loan.pk, "amount": 100}
                ],
                actor=self.operator,
            )

    def test_permissions_are_required_for_lookup_preview_and_posting(self):
        self.operator.user_permissions.remove(
            Permission.objects.get(
                content_type__app_label="members", codename="add_loanrepayment"
            )
        )
        self.operator = type(self.operator).objects.get(pk=self.operator.pk)
        self.client.force_login(self.operator)
        self.assertEqual(
            self.client.get(
                reverse("contribution_loan_accounts"), dict(member=self.member.pk)
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(
                reverse("contribution_loan_preview"),
                dict(member=self.member.pk, loan=self.loan.pk, received_on=self.today),
            ).status_code,
            403,
        )
        self.assertFalse(
            ContributionForm(self.payload(), user=self.operator).is_valid()
        )
        with self.assertRaises(PermissionDenied):
            allocation_preview(
                self.member,
                self.today,
                16700,
                remaining_allocations=[
                    {"loan_account_id": self.loan.pk, "amount": 15000}
                ],
                actor=self.operator,
            )
        self.assertEqual(
            self.post(self.payload([(self.accounts[0], 500)])).status_code, 302
        )

    def test_overallocation_future_dates_and_repeated_loan_selections_are_rejected(
        self,
    ):
        data = self.payload()
        data["remaining-0-amount"] = "15000.01"
        self.assertFalse(ContributionForm(data, user=self.operator).is_valid())
        self.assertFalse(
            ContributionForm(
                self.payload(received_on=(self.today + timedelta(days=1)).isoformat()),
                user=self.operator,
            ).is_valid()
        )
        self.assertFalse(
            ContributionForm(
                self.payload([(self.loan, 1000), (self.loan, 1000)]), user=self.operator
            ).is_valid()
        )
        self.assertFalse(m.PaymentReceipt.objects.exists())

    def test_duplicate_and_settled_receipt_submissions_post_only_once(self):
        for loan, amount in ((self.loan, "15000"), (self.second_loan, "66000")):
            with self.subTest(amount=amount):
                data = self.preview(self.payload([(loan, amount)]))
                self.assertEqual(
                    self.client.post(reverse("contribution_create"), data).status_code,
                    302,
                )
                self.assertEqual(
                    self.client.post(reverse("contribution_create"), data).status_code,
                    302,
                )
                self.assertEqual(loan.postings.filter(kind="repayment").count(), 1)
        self.second_loan.refresh_from_db()
        self.assertEqual(self.second_loan.status, "settled")
        self.assertEqual(m.PaymentReceipt.objects.count(), 2)

    def test_loan_balance_change_invalidates_review(self):
        data = self.preview(self.payload())
        loan_services.post_repayment(
            self.operator,
            self.loan.pk,
            amount=1000,
            received_on=self.today,
            operation_key=uuid4(),
            confirmed=True,
        )
        page = self.client.post(reverse("contribution_create"), data)
        self.assertContains(page, "Preview the allocation again")
        self.assertFalse(m.PaymentReceipt.objects.exists())

    def test_currency_formatting_does_not_invalidate_loan_review(self):
        data = self.preview(self.payload())
        data["amount"] = f"{Decimal(data['amount']):,.2f}"
        self.assertEqual(
            self.client.post(reverse("contribution_create"), data).status_code, 302
        )
        self.assertEqual(m.PaymentReceipt.objects.count(), 1)

    def test_existing_deposit_allocations_accept_formatted_review_amounts(self):
        data = self.preview(self.payload([(self.accounts[0], "500")]))
        data["amount"] = "2,200.00"
        self.assertEqual(
            self.client.post(reverse("contribution_create"), data).status_code, 302
        )
        self.assertFalse(m.LoanRepayment.objects.exists())
        self.assertEqual(
            m.PaymentTransaction.objects.aggregate(total=Sum("credit"))["total"], 2200
        )

    def test_deposit_failure_rolls_back_loan_receipt_allocations_and_audit(self):
        original_save = m.PaymentTransaction.save

        def fail(entry, *args, **kwargs):
            if entry.payment_type_id == self.accounts[1].pk:
                raise ValidationError("Remaining deposit unavailable")
            return original_save(entry, *args, **kwargs)

        with patch.object(m.PaymentTransaction, "save", fail):
            self.assertContains(
                self.post(self.payload()), "Remaining deposit unavailable"
            )
        self.assertFalse(m.PaymentReceipt.objects.exists())
        self.assertFalse(m.PaymentReceiptAllocation.objects.exists())
        self.assertFalse(m.PaymentTransaction.objects.exists())
        self.assertFalse(self.loan.postings.exists())
        self.assertFalse(
            m.LedgerRecord.objects.filter(source_model="members.loanrepayment").exists()
        )
        self.loan.refresh_from_db()
        self.assertEqual(self.loan.outstanding_principal, 300000)
        self.assertEqual(self.loan.instalments.get(number=1).received, 0)

    def test_mixed_child_deposit_member_deposit_and_loan_allocations(self):
        from datetime import date

        self.operator.user_permissions.add(
            Permission.objects.get(
                content_type__app_label="members", codename="add_childdeposit"
            )
        )
        child_type = m.ChildDepositType.objects.create(
            name="Mixed receipt child deposit"
        )
        child = m.Child.objects.create(
            member=self.member, name="Receipt child", date_of_birth=date(2015, 1, 1)
        )
        deposit = m.ChildDeposit.objects.create(
            child=child, deposit_type=child_type, opened_on=self.plan.agreement_date
        )
        data = self.payload(
            [(self.loan, "15000"), (deposit, "300"), (self.accounts[1], "500")]
        )
        data["remaining-1-payment_type"] = f"child-type:{child_type.pk}"
        data["remaining-1-child_deposit"] = deposit.pk
        self.assertEqual(self.post(data).status_code, 302)
        receipt = m.PaymentReceipt.objects.get()
        self.assertEqual(receipt.amount, 17500)
        self.assertEqual(
            receipt.allocations.get(child_transaction__isnull=False).amount, 300
        )
        self.assertEqual(
            receipt.allocations.get(loan_repayment__isnull=False).amount, 15000
        )
        self.assertEqual(
            m.PaymentTransaction.objects.aggregate(total=Sum("credit"))["total"], 2200
        )

    def test_loan_failure_rolls_back_standard_deposit_credits(self):
        with patch(
            "members.loan_services.post_repayment",
            side_effect=ValidationError("Loan posting unavailable"),
        ):
            self.assertContains(self.post(self.payload()), "Loan posting unavailable")
        self.assertFalse(m.PaymentReceipt.objects.exists())
        self.assertFalse(m.PaymentTransaction.objects.exists())
        self.assertFalse(m.PaymentReceiptAllocation.objects.exists())
        self.assertFalse(self.loan.postings.exists())

    def test_receipt_date_and_loan_balance_restrictions_remain_enforced(self):
        self.plan.agreement_date = self.today
        self.plan.save()
        self.assertFalse(
            ContributionForm(
                self.payload(received_on=(self.today - timedelta(days=1)).isoformat()),
                user=self.operator,
            ).is_valid()
        )
        self.assertFalse(
            ContributionForm(
                self.payload([(self.loan, "336000.01")]), user=self.operator
            ).is_valid()
        )
        self.assertFalse(m.PaymentReceipt.objects.exists())


class ContributionLoanConcurrencyTests(TransactionTestCase):
    payload = ContributionLoanAllocationTests.payload

    def setUp(self):
        ContributionLoanAllocationTests.setUpTestData.__func__(self)

    def test_simultaneous_duplicate_receipt_posts_one_loan_repayment(self):
        from .test_loans import LoanConcurrencyTests

        form = ContributionForm(
            {**self.payload([(self.loan, "15000")]), "intent": "preview"},
            user=self.operator,
        )
        self.assertTrue(form.is_valid(), form.errors)
        values = form.cleaned_data
        fingerprint = form.preview["fingerprint"]
        results = LoanConcurrencyTests.parallel(
            self, lambda actor: post_receipt(actor, values, fingerprint).pk
        )
        self.assertEqual(results[0], results[1])
        self.assertEqual(m.PaymentReceipt.objects.count(), 1)
        self.assertEqual(self.loan.postings.filter(kind="repayment").count(), 1)
        self.loan.refresh_from_db()
        self.assertEqual(self.loan.outstanding_principal, 287000)
