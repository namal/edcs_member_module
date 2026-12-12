from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.urls import reverse

from . import loan_services as service, models as m
from .loan_calculations import month_date
from .loan_forms import LoanActionForm
from .test_contributions import setup_records


class ReceivedRepaymentTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        setup_records(cls)
        cls.product = m.LoanMaster.objects.create(
            code="RECEIVED", name="Received repayment loan", interest_rate=8
        )

    def record(self, **overrides):
        opened = overrides.pop("recorded_on", self.today - timedelta(days=100))
        with patch("members.loan_services.timezone.localdate", return_value=opened):
            return service.record_department_loan(
                self.admin,
                member=self.member,
                loan_name=self.product,
                account_number=f"RECEIVED-{uuid4().hex[:16]}",
                amount="3000000.00",
                period_months=14,
                rate_frequency="monthly",
                monthly_principal="214285.71",
                monthly_interest="20000.00",
                first_repayment_date=overrides.pop("first_repayment_date", opened),
                **overrides,
            )

    def pay(self, loan, amount, day=None, key=None, **kwargs):
        return service.post_repayment(
            self.admin,
            loan.pk,
            amount=amount,
            received_on=day or self.today,
            operation_key=key or uuid4(),
            confirmed=True,
            **kwargs,
        )

    def test_full_partial_and_insufficient_interest_match_examples(self):
        for amount, interest, principal, unpaid, unpaid_interest, closing, status in (
            ("234285.71", "20000", "214285.71", "0", "0", "2785714.29", "Paid"),
            ("200000", "20000", "180000", "34285.71", "0", "2820000", "Partially Paid"),
            ("15000", "15000", "0", "214285.71", "5000", "3000000", "Partially Paid"),
        ):
            with self.subTest(amount=amount):
                # Each example starts from the same contractual terms.
                loan = self.record()
                scheduled = list(
                    loan.instalments.values_list(
                        "due_date",
                        "principal",
                        "interest",
                        "opening_principal",
                        "closing_principal",
                    )
                )
                preview = service.preview_repayment(
                    self.admin, loan.pk, amount=amount, received_on=self.today
                )
                self.assertFalse(loan.postings.exists())
                posting = self.pay(loan, amount)
                loan.refresh_from_db()
                row = loan.instalments.get(number=1)
                self.assertEqual(posting.interest, Decimal(interest))
                self.assertEqual(posting.principal, Decimal(principal))
                self.assertEqual(
                    row.principal - row.principal_received, Decimal(unpaid)
                )
                self.assertEqual(
                    row.interest - row.interest_received, Decimal(unpaid_interest)
                )
                self.assertEqual(loan.outstanding_principal, Decimal(closing))
                self.assertEqual(row.payment_status, status)
                self.assertEqual(
                    preview["closing_principal"],
                    str(Decimal(closing).quantize(Decimal("0.01"))),
                )
                self.assertEqual(
                    preview["outstanding_interest"],
                    str(Decimal(unpaid_interest).quantize(Decimal("0.01"))),
                )
                self.assertEqual(
                    posting.details["breakdown"]["principal_paid"],
                    preview["principal_paid"],
                )
                self.assertEqual(
                    scheduled,
                    list(
                        loan.instalments.values_list(
                            "due_date",
                            "principal",
                            "interest",
                            "opening_principal",
                            "closing_principal",
                        )
                    ),
                )
                self.assertEqual(loan.period_months, 14)
                self.assertEqual(loan.interest_rate, 8)

    def test_backdated_receipt_recalculates_later_allocation_and_as_of_balances(self):
        loan = self.record()
        key = uuid4()
        later = self.pay(loan, "15000", key=key)
        original_allocation = later.allocations.get()
        backdate = self.today - timedelta(days=2)
        preview = service.preview_repayment(
            self.admin, loan.pk, amount="200000", received_on=backdate
        )
        self.assertEqual(preview["later_receipts_recalculated"], 1)
        self.assertEqual(preview["interest_paid"], "20000.00")
        self.assertEqual(preview["principal_paid"], "180000.00")
        backdated = self.pay(loan, "200000", day=backdate)
        later.refresh_from_db()
        loan.refresh_from_db()
        self.assertEqual(backdated.posted_on, backdate)
        self.assertEqual((later.interest, later.principal), (0, 15000))
        self.assertEqual(loan.outstanding_principal, 2805000)
        self.assertEqual(loan.outstanding_interest, 260000)
        self.assertEqual(service.balances_as_of(loan, backdate)["principal"], 2820000)
        self.assertEqual(service.balances_as_of(loan, backdate)["interest"], 260000)
        self.assertEqual(service.balances_as_of(loan, self.today)["principal"], 2805000)
        self.assertEqual(loan.instalments.get(number=1).received_on, self.today)
        original_allocation.refresh_from_db()
        self.assertFalse(original_allocation.is_current)
        self.assertEqual(original_allocation.interest, 15000)
        self.assertEqual(later.allocations.get(is_current=True).principal, 15000)
        self.assertTrue(loan.decisions.filter(action="payment_reallocated").exists())
        record = m.LedgerRecord.objects.get(
            source_model="members.loanrepayment", source_id=later.pk
        )
        self.assertEqual(record.events.count(), 2)
        self.assertEqual(
            record.events.earliest("pk").snapshot["data"]["interest"], "15000.00"
        )
        self.assertEqual(self.pay(loan, "15000", key=key).pk, later.pk)
        self.assertEqual(loan.postings.filter(kind="repayment").count(), 2)

    def test_multiple_receipts_finish_interest_before_paying_principal(self):
        loan = self.record()
        self.pay(loan, "15000")
        posting = self.pay(loan, "200000")
        self.assertEqual((posting.interest, posting.principal), (5000, 195000))
        self.assertEqual(
            loan.instalments.get(number=1).payment_status, "Partially Paid"
        )
        loan.refresh_from_db()
        self.assertEqual(loan.outstanding_principal, 2805000)

    def test_unpaid_principal_is_carried_without_double_counting(self):
        loan = self.record()
        first = loan.first_repayment_date
        self.pay(loan, "200000", day=first)
        self.pay(loan, "234285.71", day=month_date(first, 1))
        loan.refresh_from_db()
        self.assertEqual(loan.outstanding_principal, Decimal("2605714.29"))
        first_row, second_row = list(loan.instalments.order_by("number")[:2])
        self.assertEqual(first_row.payment_status, "Paid")
        self.assertEqual(second_row.principal_received, 180000)
        self.assertEqual(
            second_row.principal - second_row.principal_received, Decimal("34285.71")
        )
        self.assertEqual(second_row.payment_status, "Partially Paid")

    def test_date_default_frontend_limits_and_actual_balances(self):
        loan = self.record()
        self.pay(loan, "200000")
        self.client.force_login(self.admin)
        response = self.client.get(reverse("loan_account_detail", args=[loan.pk]))
        self.assertContains(response, f'value="{self.today.isoformat()}"')
        self.assertContains(response, f'max="{self.today.isoformat()}"')
        self.assertNotContains(response, f'min="{loan.approval_date.isoformat()}"')
        self.assertContains(response, "data-repayment-preview")
        self.assertContains(response, "data-preview-url=")
        self.assertEqual(response.context["loan"].outstanding_principal, 2820000)
        self.assertEqual(
            response.context["schedule"][1].principal, Decimal("214285.71")
        )

    def test_future_date_rejected_by_form_service_and_preview(self):
        loan = self.record()
        future = self.today + timedelta(days=1)
        form = LoanActionForm(
            dict(
                action="repay",
                day=future,
                amount=100,
                confirmed=True,
                operation_key=uuid4(),
            )
        )
        self.assertFalse(form.is_valid())
        self.assertIn("day", form.errors)
        with self.assertRaisesMessage(ValidationError, "future"):
            self.pay(loan, 100, day=future)
        self.client.force_login(self.admin)
        response = self.client.get(
            reverse("loan_repayment_preview", args=[loan.pk]),
            dict(amount=100, day=future),
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(loan.postings.exists())

    def test_any_past_date_before_department_entry_can_be_previewed_and_posted(self):
        loan = self.record(recorded_on=self.today)
        self.client.force_login(self.admin)
        for offset in (1, 365, 3650):
            with self.subTest(days_before_entry=offset):
                past = self.today - timedelta(days=offset)
                response = self.client.get(
                    reverse("loan_repayment_preview", args=[loan.pk]),
                    dict(amount=100, day=past),
                )
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()["received_on"], past.isoformat())
        self.assertFalse(loan.postings.exists())
        past = self.today - timedelta(days=3650)
        response = self.client.post(
            reverse("loan_action", args=[loan.pk]),
            dict(
                action="repay",
                day=past,
                amount=200000,
                operation_key=uuid4(),
                confirmed=True,
            ),
        )
        self.assertEqual(response.status_code, 302)
        posting = loan.postings.get(kind="repayment")
        self.assertEqual(posting.posted_on, past)
        loan.refresh_from_db()
        self.assertEqual(loan.approval_date, self.today)
        self.assertEqual(loan.outstanding_principal, 2820000)
        self.assertEqual(service.balances_as_of(loan, past)["principal"], 2820000)
        self.assertEqual(service.balances_as_of(loan, past)["interest"], 260000)
        self.assertEqual(
            service.balances_as_of(loan, past - timedelta(days=1))["total"], 0
        )
        self.assertEqual(service.balances_as_of(loan, self.today)["principal"], 2820000)

    def test_receipts_before_entry_recalculate_in_date_order(self):
        loan = self.record(recorded_on=self.today)
        later = self.pay(loan, 15000, day=self.today - timedelta(days=1))
        earlier_day = self.today - timedelta(days=2)
        self.pay(loan, 200000, day=earlier_day)
        later.refresh_from_db()
        self.assertEqual((later.interest, later.principal), (0, 15000))
        self.assertEqual(
            service.balances_as_of(loan, earlier_day)["principal"], 2820000
        )
        self.assertEqual(service.balances_as_of(loan, self.today)["principal"], 2805000)

    def test_preview_is_read_only_and_enforces_permissions(self):
        loan = self.record()
        self.client.force_login(self.admin)
        response = self.client.get(
            reverse("loan_repayment_preview", args=[loan.pk]),
            dict(amount=15000, day=self.today),
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response["Cache-Control"])
        self.assertEqual(response.json()["outstanding_interest"], "5000.00")
        loan.refresh_from_db()
        self.assertEqual(loan.outstanding_principal, 3000000)
        self.assertFalse(loan.postings.exists())
        self.assertFalse(m.LoanAllocation.objects.exists())
        with self.assertRaises(PermissionDenied):
            service.preview_repayment(
                self.operator, loan.pk, amount=100, received_on=self.today
            )

    def test_backdated_duplicate_key_and_amount_mismatch(self):
        loan = self.record()
        day = self.today - timedelta(days=3)
        key = uuid4()
        first = self.pay(loan, 200000, day=day, key=key)
        again = self.pay(loan, 200000, day=day, key=key)
        self.assertEqual(first.pk, again.pk)
        with self.assertRaises(ValidationError):
            self.pay(loan, 200001, day=day, key=key)
        self.assertEqual(loan.postings.count(), 1)

    def test_invalid_backdated_post_rolls_back_allocations_and_balance(self):
        loan = self.record()
        later = self.pay(loan, 15000)
        with self.assertRaises(ValidationError):
            self.pay(loan, 4000000, day=self.today - timedelta(days=1))
        later.refresh_from_db()
        self.assertEqual((later.interest, later.principal), (15000, 0))
        self.assertEqual(later.allocations.count(), 1)
        self.assertTrue(later.allocations.get().is_current)
        loan.refresh_from_db()
        self.assertEqual(loan.outstanding_principal, 3000000)
        self.assertFalse(loan.decisions.filter(action="payment_reallocated").exists())

    def test_legacy_and_migrated_backdated_receipts_reconcile(self):
        opened = self.today - timedelta(days=100)
        for migrated in (False, True):
            with self.subTest(migrated=migrated):
                migration = None
                if migrated:
                    migration = dict(
                        existing_reference="HISTORIC-001",
                        original_issued_on=None,
                        migration_date=opened,
                        outstanding_principal="12000",
                        outstanding_interest="960",
                        remaining_months=12,
                        monthly_principal="1000",
                        monthly_interest="80",
                        overdue_amount=0,
                    )
                loan = service.create_loan(
                    self.admin,
                    member=self.member,
                    product=self.product,
                    amount=12000,
                    period_months=12,
                    first_repayment_date=opened,
                    migration=migration,
                )
                service.submit_loan(self.admin, loan.pk)
                service.approve_loan(self.admin, loan.pk, opened)
                if not migrated:
                    service.disburse_loan(
                        self.admin, loan.pk, opened, operation_key=uuid4()
                    )
                later = self.pay(loan, 50)
                self.pay(loan, 80, day=self.today - timedelta(days=1))
                later.refresh_from_db()
                loan.refresh_from_db()
                self.assertEqual((later.interest, later.principal), (0, 50))
                self.assertEqual(loan.outstanding_principal, 11950)
                self.assertEqual(loan.outstanding_interest, 880)
                balance = service.balances_as_of(loan, self.today)
                self.assertEqual(balance["principal"], 11950)
                self.assertEqual(balance["interest"], 880)
                self.client.force_login(self.admin)
                response = self.client.get(
                    reverse("loan_account_detail", args=[loan.pk])
                )
                self.assertContains(response, "data-repayment-form")
                self.assertContains(response, f'value="{self.today.isoformat()}"')

    def test_backdated_receipt_does_not_pay_a_later_approved_recovery(self):
        loan = self.record()
        first = loan.first_repayment_date
        service.add_recovery(
            self.admin, loan.pk, 5000, first, "Approved charge", operation_key=uuid4()
        )
        receipt = self.pay(loan, 200000, day=self.today - timedelta(days=1))
        self.assertEqual(receipt.charges, 0)
        self.assertEqual(receipt.principal, 180000)
        loan.refresh_from_db()
        self.assertEqual(loan.outstanding_charges, 5000)
        self.assertEqual(service.balances_as_of(loan, receipt.posted_on)["charges"], 0)
        later = self.pay(loan, 5000)
        self.assertEqual(later.charges, 5000)
        self.assertEqual(later.principal, 0)

    def test_backdating_preserves_approved_reschedule_boundary(self):
        loan = self.record()
        amendment = service.propose_amendment(
            self.admin,
            loan.pk,
            12,
            8,
            month_date(self.today, 1),
            "Approved revised terms",
        )
        service.approve_amendment(self.admin, loan.pk, amendment.pk)
        with self.assertRaisesMessage(ValidationError, "approved correction"):
            self.pay(loan, 100, day=self.today - timedelta(days=1))
        loan.refresh_from_db()
        self.assertEqual(loan.schedule_version, 2)
        self.assertFalse(loan.postings.filter(kind="repayment").exists())

    def test_old_receipt_without_preview_metadata_is_not_rewritten(self):
        loan = self.record()
        receipt = self.pay(loan, 15000, day=self.today - timedelta(days=1))
        # Existing releases did not store a preview breakdown on the receipt.
        with service.writing(self.admin):
            m.LoanRepayment.objects.filter(pk=receipt.pk).update(
                details={"received_reconciled": True, "early_settlement": False}
            )
        self.pay(loan, 200000)
        receipt.refresh_from_db()
        self.assertNotIn("recalculated_by_posting", receipt.details)
        self.assertEqual(receipt.allocations.count(), 1)
        self.assertFalse(loan.decisions.filter(action="payment_reallocated").exists())

    def test_backdated_settlement_cannot_precede_later_receipts(self):
        loan = self.record()
        self.pay(loan, 15000)
        loan.refresh_from_db()
        with self.assertRaisesMessage(ValidationError, "all existing receipts"):
            self.pay(
                loan,
                loan.outstanding_total,
                day=self.today - timedelta(days=1),
                settle=True,
            )
        self.assertEqual(loan.postings.filter(kind="repayment").count(), 1)

    def test_backdating_cannot_create_an_unapproved_advance_receipt(self):
        # Only one instalment is due, and the product disallows advance payments.
        first = self.today - timedelta(days=3)
        loan = self.record(first_repayment_date=first)
        with service.writing(self.admin):
            loan.product_snapshot["allow_additional_payments"] = False
            loan.save()
        self.pay(loan, "234285.71")
        with self.assertRaisesMessage(ValidationError, "unapproved advance"):
            self.pay(loan, 100, day=self.today - timedelta(days=1))
        self.assertEqual(loan.postings.filter(kind="repayment").count(), 1)
