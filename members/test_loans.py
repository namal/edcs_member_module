import csv
import io
from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError, PermissionDenied
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import transaction
from django.test import TestCase, SimpleTestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone
from . import models as m
from . import loan_services as svc
from . import loan_import
from .loan_calculations import (
    calculate_schedule,
    migrated_schedule,
    month_date,
    money,
    ZERO,
)
from .test_contributions import setup_records


class LoanCalculationTests(SimpleTestCase):
    def test_flat_example_and_final_reconciliation(self):
        result = calculate_schedule("300000", 18, "8")
        self.assertEqual(
            [
                result[k]
                for k in (
                    "monthly_principal",
                    "monthly_interest",
                    "monthly_payment",
                    "total_interest",
                    "total_repayment",
                )
            ],
            [Decimal(v) for v in ("16666.67", "2000", "18666.67", "36000", "336000")],
        )
        self.assertEqual(result["rows"][-1]["principal"], Decimal("16666.61"))
        self.assertEqual(
            sum(row["principal"] for row in result["rows"]), Decimal("300000")
        )
        self.assertEqual(result["rows"][-1]["closing_principal"], 0)

    def test_sum_rounded_components_and_final_instalment(self):
        result = calculate_schedule("200000", 24, "8")
        self.assertEqual(result["monthly_payment"], Decimal("9666.66"))
        self.assertEqual(sum(row["total"] for row in result["rows"]), Decimal("232000"))
        for row in result["rows"]:
            self.assertEqual(row["total"], row["principal"] + row["interest"])

    def test_reducing_equal_principal_decreases_interest(self):
        result = calculate_schedule("12000", 12, "12", method="reducing")
        self.assertEqual(
            [row["principal"] for row in result["rows"]], [Decimal("1000")] * 12
        )
        self.assertEqual(
            [
                result["rows"][0]["interest"],
                result["rows"][1]["interest"],
                result["rows"][-1]["interest"],
            ],
            [Decimal("120"), Decimal("110"), Decimal("10")],
        )
        self.assertEqual(result["total_interest"], Decimal("780"))

    def test_monthly_rate_and_zero_rate(self):
        self.assertEqual(
            calculate_schedule("1000", 10, "1", frequency="monthly")["total_interest"],
            100,
        )
        self.assertEqual(calculate_schedule("1000", 3, "0")["total_repayment"], 1000)

    def test_month_end_dates_remain_anchored(self):
        result = calculate_schedule(1000, 3, 0, first_due=date(2024, 1, 31))
        self.assertEqual(
            [row["due_date"] for row in result["rows"]],
            [date(2024, 1, 31), date(2024, 2, 29), date(2024, 3, 31)],
        )

    def test_migrated_example_generates_only_remaining_eight(self):
        result = migrated_schedule(
            "133333.33",
            "16000",
            8,
            "16666.67",
            "2000",
            date(2026, 12, 1),
            start_number=11,
        )
        self.assertEqual([row["number"] for row in result["rows"]], list(range(11, 19)))
        self.assertEqual(result["rows"][-1]["principal"], Decimal("16666.64"))
        self.assertEqual(
            sum(row["total"] for row in result["rows"]), Decimal("149333.33")
        )

    def test_overdue_is_part_of_opening_balance_not_additional_debt(self):
        result = migrated_schedule(
            1000,
            100,
            2,
            400,
            30,
            date(2026, 12, 1),
            overdue=100,
            effective_date=date(2026, 11, 30),
        )
        self.assertEqual(sum(row["total"] for row in result["rows"]), 1100)
        self.assertEqual(result["rows"][0]["number"], 0)

    def test_invalid_terms_and_balances_rejected(self):
        for p, n, r in [
            ("0", 2, 8),
            (100, 0, 8),
            (100, 2, -1),
            (100, 1201, 8),
            ("NaN", 2, 8),
            (100, 2, "NaN"),
        ]:
            with self.subTest(p=p, n=n, r=r), self.assertRaises(ValidationError):
                calculate_schedule(p, n, r)
        with self.assertRaises(ValidationError):
            migrated_schedule(100, 10, 3, 100, 5, date(2026, 12, 1))


class LoanWorkflowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        setup_records(cls)
        cls.product = m.LoanMaster.objects.create(
            code="inst",
            name="Instant Loan",
            amount="300000",
            period_months=18,
            interest_rate=8,
        )
        cls.operator.user_permissions.add(
            *Permission.objects.filter(
                content_type__app_label="members",
                codename__in=[
                    "view_loanmaster",
                    "add_loanaccount",
                    "change_loanaccount",
                    "view_loanaccount",
                    "view_loanrepayment",
                    "add_loanrepayment",
                    "view_loanmigrationbatch",
                    "add_loanmigrationbatch",
                    "view_loandeductionbatch",
                    "add_loandeductionbatch",
                ],
            )
        )

    def setUp(self):
        self.client.force_login(self.admin)

    def draft(self, actor=None, **values):
        return svc.create_loan(
            actor or self.admin,
            member=self.member,
            product=self.product,
            amount="300000",
            period_months=18,
            first_repayment_date=self.today,
            **values,
        )

    def active(self, actor=None):
        loan = self.draft(actor)
        svc.submit_loan(actor or self.admin, loan.pk)
        svc.approve_loan(self.admin, loan.pk, self.today)
        return svc.disburse_loan(self.admin, loan.pk, self.today, operation_key=uuid4())

    def repay(self, loan, amount, key=None, **kwargs):
        return svc.post_repayment(
            self.admin,
            loan.pk,
            amount=amount,
            received_on=self.today,
            operation_key=key or uuid4(),
            confirmed=True,
            reference="BANK-001",
            **kwargs,
        )

    def opening_values(self):
        return dict(
            existing_reference="OLD-001",
            original_issued_on=self.today - timedelta(days=400),
            migration_date=self.today,
            outstanding_principal="133333.33",
            outstanding_interest="16000",
            remaining_months=8,
            monthly_principal="16666.67",
            monthly_interest="2000",
            overdue_amount=0,
        )

    def imported(self):
        return self.draft(migration=self.opening_values())

    def csv_upload(self, rows=None):
        row = dict(
            member_no=self.member.member_no,
            ledger_number=self.member.ledgers.get(status="active").reference,
            product_code=self.product.code,
            amount="300000",
            period_months=18,
            interest_rate=8,
            rate_frequency="annual",
            calculation_method="flat",
            first_repayment_date=str(self.today),
            outstanding_total="149333.33",
            monthly_payment="18666.67",
            notes="",
            **{key: str(value) for key, value in self.opening_values().items()},
        )
        stream = io.StringIO()
        writer = csv.DictWriter(stream, fieldnames=loan_import.HEADERS)
        writer.writeheader()
        writer.writerows(rows or [row])
        return SimpleUploadedFile("loans.csv", stream.getvalue().encode())

    def test_draft_and_submission_move_no_money(self):
        loan = self.draft()
        self.assertEqual(loan.outstanding_total, 0)
        self.assertFalse(loan.instalments.exists())
        self.assertFalse(loan.postings.exists())
        svc.submit_loan(self.admin, loan.pk)
        loan.refresh_from_db()
        self.assertEqual(loan.status, "pending")

    def test_approval_required_before_disbursement(self):
        loan = self.draft()
        with self.assertRaises(ValidationError):
            svc.disburse_loan(self.admin, loan.pk, self.today, operation_key=uuid4())
        svc.submit_loan(self.admin, loan.pk)
        with self.assertRaises(ValidationError):
            svc.approve_loan(self.admin, loan.pk, None)
        svc.approve_loan(self.admin, loan.pk, self.today)
        loan.refresh_from_db()
        self.assertEqual(loan.status, "approved")
        self.assertFalse(loan.postings.exists())

    def test_disbursement_has_schedule_balance_and_ledger_event(self):
        loan = self.active()
        self.assertEqual(loan.instalments.count(), 18)
        self.assertEqual(loan.outstanding_total, 336000)
        posting = loan.postings.get(kind="disbursement")
        self.assertTrue(
            m.LedgerRecord.objects.filter(
                source_model="members.loanrepayment",
                source_id=posting.pk,
                member=self.member,
            ).exists()
        )

    def test_disbursement_date_rejection_and_retry_populate_empty_deduction_sheet(self):
        loan = self.draft()
        svc.submit_loan(self.admin, loan.pk)
        svc.approve_loan(self.admin, loan.pk, self.today)
        batch = svc.generate_deductions(
            self.admin, self.today, self.member.office_location
        )
        self.assertFalse(batch.lines.exists())
        detail = self.client.get(reverse("loan_account_detail", args=[loan.pk]))
        self.assertContains(detail, f'min="{self.today.isoformat()}"')
        self.assertContains(detail, f'max="{self.today.isoformat()}"')
        self.assertContains(detail, "no disbursement has been posted")

        key = uuid4()
        response = self.client.post(
            reverse("loan_action", args=[loan.pk]),
            dict(
                action="disburse",
                day=self.today - timedelta(days=32),
                operation_key=key,
            ),
            follow=True,
        )
        self.assertContains(response, "Disbursement was not posted.")
        self.assertContains(response, self.today.strftime("%d %B %Y"))
        loan.refresh_from_db()
        self.assertEqual(loan.status, "approved")
        self.assertIsNone(loan.disbursed_on)
        self.assertFalse(loan.instalments.exists())
        self.assertFalse(loan.postings.exists())

        response = self.client.post(
            reverse("loan_action", args=[loan.pk]),
            dict(action="disburse", day=self.today, operation_key=key),
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        loan.refresh_from_db()
        self.assertEqual(loan.status, "active")
        self.assertEqual(loan.instalments.count(), 18)
        self.assertEqual(loan.postings.filter(kind="disbursement").count(), 1)
        regenerated = svc.generate_deductions(
            self.admin, self.today, self.member.office_location
        )
        self.assertEqual(regenerated.pk, batch.pk)
        self.assertEqual(regenerated.lines.get().total, Decimal("18666.67"))

    def test_duplicate_disbursement_is_idempotent_and_second_key_rejected(self):
        loan = self.active()
        key = loan.postings.get(kind="disbursement").operation_key
        svc.disburse_loan(self.admin, loan.pk, self.today, operation_key=key)
        with self.assertRaises(ValidationError):
            svc.disburse_loan(self.admin, loan.pk, self.today, operation_key=uuid4())
        self.assertEqual(loan.postings.count(), 1)

    def test_duplicate_assignment_key_creates_one_loan(self):
        key = uuid4()
        a = self.draft(operation_key=key)
        b = self.draft(operation_key=key)
        self.assertEqual(a.pk, b.pk)

    def test_product_defaults_are_snapshotted(self):
        loan = self.draft()
        self.product.interest_rate = 12
        self.product.amount = 500000
        self.product.save()
        loan.refresh_from_db()
        self.assertEqual(loan.interest_rate, 8)
        self.assertEqual(loan.monthly_interest, 2000)
        self.assertEqual(loan.product_snapshot["interest_rate"], "8.0000")

    def test_custom_amount_period_and_protected_rate(self):
        loan = svc.create_loan(
            self.operator,
            member=self.member,
            product=self.product,
            amount=200000,
            period_months=24,
            first_repayment_date=self.today,
        )
        self.assertEqual(loan.monthly_payment, Decimal("9666.66"))
        with self.assertRaises(PermissionDenied):
            self.draft(self.operator, interest_rate=9)
        changed = self.draft(interest_rate=9)
        self.assertEqual(changed.interest_rate, 9)
        self.assertEqual(changed.status, "draft")

    def test_single_outstanding_product_constraint(self):
        self.product.allow_multiple = False
        self.product.save()
        self.draft()
        with self.assertRaises(ValidationError):
            self.draft()

    def test_inactive_product_cannot_be_assigned(self):
        self.product.is_active = False
        self.product.save()
        with self.assertRaises(ValidationError):
            self.draft()

    def test_member_needs_board_approval_and_validated_ledger(self):
        m.MemberLedger.objects.filter(member=self.member).update(
            assignment_validated=False
        )
        with self.assertRaises(ValidationError):
            self.draft()
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("loan_account_create"),
            dict(
                member=self.member.pk,
                product=self.product.pk,
                amount=300000,
                period_months=18,
                first_repayment_date=str(self.today),
                operation_key=uuid4(),
            ),
        )
        self.assertContains(response, "Select a valid choice")

    def test_activated_terms_cannot_be_directly_edited(self):
        loan = self.active()
        with self.assertRaises(ValidationError):
            svc.update_draft(self.admin, loan.pk, {"amount": 100})
        loan.amount = 100
        with self.assertRaises(ValidationError):
            loan.save()
        with self.assertRaises(ValidationError):
            m.LoanAccount.objects.filter(pk=loan.pk).update(amount=100)

    def test_partial_repayment_only_updates_received_components(self):
        loan = self.active()
        posting = self.repay(loan, 1000)
        loan.refresh_from_db()
        row = loan.instalments.get(number=1)
        self.assertEqual(row.interest_received, 1000)
        self.assertEqual(row.principal_received, 0)
        self.assertEqual(row.payment_status, "Partially Paid")
        self.assertEqual(loan.outstanding_total, 335000)
        self.assertEqual(posting.allocations.count(), 1)

    def test_paid_only_after_actual_reconciled_receipt(self):
        loan = self.active()
        with self.assertRaises(ValidationError):
            svc.post_repayment(
                self.admin,
                loan.pk,
                amount="18666.67",
                received_on=self.today,
                operation_key=uuid4(),
                confirmed=False,
            )
        self.assertEqual(loan.instalments.get(number=1).payment_status, "Pending")
        self.repay(loan, "18666.67")
        self.assertEqual(loan.instalments.get(number=1).payment_status, "Paid")

    def test_duplicate_receipt_is_idempotent_and_mismatch_rejected(self):
        loan = self.active()
        key = uuid4()
        first = self.repay(loan, 1000, key)
        second = self.repay(loan, 1000, key)
        self.assertEqual(first.pk, second.pk)
        with self.assertRaises(ValidationError):
            self.repay(loan, 2000, key)
        loan.refresh_from_db()
        self.assertEqual(loan.outstanding_total, 335000)

    def test_overpayment_rolls_back_and_postings_cannot_change(self):
        loan = self.active()
        with self.assertRaises(ValidationError):
            self.repay(loan, 400000)
        loan.refresh_from_db()
        self.assertEqual(loan.outstanding_total, 336000)
        self.assertFalse(loan.postings.filter(kind="repayment").exists())
        receipt = self.repay(loan, 1000)
        with self.assertRaises(ValidationError):
            receipt.save()
        with self.assertRaises(ValidationError):
            m.LoanRepayment.objects.filter(pk=receipt.pk).update(principal=5)

    def test_early_settlement_stops_deductions(self):
        loan = self.active()
        self.repay(loan, 336000, settle=True)
        loan.refresh_from_db()
        self.assertEqual(loan.status, "settled")
        self.assertEqual(loan.remaining_months, 0)
        batch = svc.generate_deductions(
            self.admin, self.today, self.member.office_location
        )
        self.assertFalse(batch.lines.exists())

    def test_configured_waiver_requires_permission_and_reconciles(self):
        self.product.waive_future_interest_on_settlement = True
        self.product.save()
        loan = self.active()
        # First instalment is due today, so retain its 2,000 interest.
        self.repay(loan, 302000, settle=True)
        loan.refresh_from_db()
        self.assertEqual(loan.status, "settled")
        self.assertEqual(loan.postings.get(kind="waiver").interest, 34000)

    def test_migration_keeps_original_and_verified_balances_without_disbursement(self):
        loan = self.imported()
        self.assertEqual(loan.outstanding_total, 0)
        svc.submit_loan(self.admin, loan.pk)
        svc.approve_loan(self.admin, loan.pk, self.today)
        loan.refresh_from_db()
        self.assertEqual(loan.status, "active")
        self.assertEqual(loan.amount, 300000)
        self.assertEqual(loan.outstanding_total, Decimal("149333.33"))
        self.assertEqual(loan.instalments.count(), 8)
        self.assertEqual(loan.instalments.order_by("number").first().number, 11)
        self.assertFalse(loan.postings.exists())
        self.assertIsNone(loan.disbursed_on)
        with self.assertRaises(ValidationError):
            svc.disburse_loan(self.admin, loan.pk, self.today, operation_key=uuid4())

    def test_duplicate_old_reference_rejected(self):
        self.imported()
        with self.assertRaises(ValidationError):
            self.imported()

    def test_migration_rejects_inconsistent_remaining_terms(self):
        migration = self.opening_values()
        migration["remaining_months"] = 19
        with self.assertRaises(ValidationError):
            self.draft(migration=migration)

    def test_csv_preview_changes_no_loans_and_commit_is_idempotent(self):
        batch = loan_import.preview(self.admin, self.csv_upload())
        self.assertFalse(batch.errors)
        self.assertEqual(len(batch.rows), 1)
        self.assertFalse(m.LoanAccount.objects.exists())
        self.assertFalse(m.LoanRepayment.objects.exists())
        loan_import.commit(self.admin, batch.pk, True)
        loan_import.commit(self.admin, batch.pk, True)
        self.assertEqual(m.LoanAccount.objects.count(), 1)
        loan = m.LoanAccount.objects.get()
        self.assertEqual(loan.status, "pending")
        self.assertFalse(loan.postings.exists())

    def test_csv_errors_block_entire_import(self):
        upload = self.csv_upload()
        reader = list(csv.DictReader(io.StringIO(upload.read().decode())))
        second = {**reader[0], "member_no": "UNKNOWN"}
        batch = loan_import.preview(self.admin, self.csv_upload([reader[0], second]))
        self.assertEqual(len(batch.errors), 1)
        with self.assertRaises(ValidationError):
            loan_import.commit(self.admin, batch.pk, True)
        self.assertFalse(m.LoanAccount.objects.exists())

    def test_duplicate_import_rows_detected(self):
        upload = self.csv_upload()
        row = list(csv.DictReader(io.StringIO(upload.read().decode())))[0]
        batch = loan_import.preview(self.admin, self.csv_upload([row, row]))
        self.assertEqual(len(batch.errors), 1)

    def test_xlsx_uses_same_validation_and_rejects_formulas(self):
        from openpyxl import Workbook

        row = list(csv.DictReader(io.StringIO(self.csv_upload().read().decode())))[0]
        book = Workbook()
        sheet = book.active
        sheet.append(list(loan_import.HEADERS))
        sheet.append([row[h] for h in loan_import.HEADERS])
        stream = io.BytesIO()
        book.save(stream)
        batch = loan_import.preview(
            self.admin, SimpleUploadedFile("loans.xlsx", stream.getvalue())
        )
        self.assertFalse(batch.errors)
        sheet["D2"] = "=300000"
        stream = io.BytesIO()
        book.save(stream)
        with self.assertRaises(ValidationError):
            loan_import.preview(
                self.admin, SimpleUploadedFile("formulas.xlsx", stream.getvalue())
            )

    def test_deductions_are_idempotent_and_do_not_change_balances(self):
        loan = self.active()
        before = list(
            loan.instalments.values_list("principal_received", "interest_received")
        )
        batch = svc.generate_deductions(
            self.admin, self.today, self.member.office_location
        )
        again = svc.generate_deductions(
            self.admin, self.today, self.member.office_location
        )
        self.assertEqual(batch.pk, again.pk)
        self.assertEqual(batch.lines.count(), 1)
        self.assertEqual(batch.lines.get().total, Decimal("18666.67"))
        loan.refresh_from_db()
        self.assertEqual(loan.outstanding_total, 336000)
        self.assertEqual(
            before,
            list(
                loan.instalments.values_list("principal_received", "interest_received")
            ),
        )

    def test_dynamic_products_combine_multiple_member_loans(self):
        self.active()
        other = m.LoanMaster.objects.create(
            code="EM",
            name="Emergency Loan",
            amount=12000,
            period_months=12,
            interest_rate=0,
        )
        loan = svc.create_loan(
            self.admin,
            member=self.member,
            product=other,
            amount=12000,
            period_months=12,
            first_repayment_date=self.today,
        )
        svc.submit_loan(self.admin, loan.pk)
        svc.approve_loan(self.admin, loan.pk, self.today)
        svc.disburse_loan(self.admin, loan.pk, self.today, operation_key=uuid4())
        batch = svc.generate_deductions(
            self.admin, self.today, self.member.office_location
        )
        matrix = svc.deduction_matrix(batch, self.admin)
        self.assertEqual(len(matrix["columns"]), 2)
        self.assertEqual(matrix["total"], Decimal("19666.67"))
        self.assertEqual(len(matrix["rows"]), 1)

    def test_deductions_do_not_duplicate_unreceived_instalment_next_month(self):
        loan = self.active()
        first = svc.generate_deductions(
            self.admin, self.today, self.member.office_location
        )
        second = svc.generate_deductions(
            self.admin, month_date(self.today, 1), self.member.office_location
        )
        self.assertEqual(first.lines.count(), 1)
        self.assertEqual(second.lines.count(), 1)
        self.assertEqual(
            m.LoanDeductionLine.objects.filter(instalment__number=1).count(), 1
        )

    def test_approved_recovery_and_idempotency(self):
        loan = self.active()
        key = uuid4()
        svc.add_recovery(
            self.admin, loan.pk, 500, self.today, "Approved fee", operation_key=key
        )
        svc.add_recovery(
            self.admin, loan.pk, 500, self.today, "Approved fee", operation_key=key
        )
        loan.refresh_from_db()
        self.assertEqual(loan.outstanding_charges, 500)
        self.assertEqual(loan.instalments.get(number=1).charges, 500)

    def test_controlled_amendment_preserves_receipts_and_old_schedule(self):
        loan = self.active()
        posting = self.repay(loan, 1000)
        amendment = svc.propose_amendment(
            self.admin, loan.pk, 12, 8, month_date(self.today, 1), "Approved extension"
        )
        svc.approve_amendment(self.admin, loan.pk, amendment.pk)
        loan.refresh_from_db()
        self.assertEqual(loan.schedule_version, 2)
        self.assertEqual(loan.instalments.filter(is_current=False).count(), 18)
        posting.refresh_from_db()
        self.assertEqual(posting.interest, 1000)
        self.assertEqual(
            loan.outstanding_total,
            sum(row.outstanding for row in loan.instalments.filter(is_current=True)),
        )

    def test_stale_amendment_cannot_apply_and_can_be_rejected(self):
        loan = self.active()
        amendment = svc.propose_amendment(
            self.admin, loan.pk, 12, 8, month_date(self.today, 1), "Extension"
        )
        self.repay(loan, 1000)
        with self.assertRaises(ValidationError):
            svc.approve_amendment(self.admin, loan.pk, amendment.pk)
        svc.approve_amendment(
            self.admin, loan.pk, amendment.pk, reject=True, reason="Balances changed"
        )
        amendment.refresh_from_db()
        self.assertEqual(amendment.status, "rejected")

    def test_hierarchy_approvers_and_self_approval_rules_preserved(self):
        policy = m.ApprovalHierarchy.objects.create(
            name="Loan policy", module="loanaccount", action="add"
        )
        levels = []
        for n, user in enumerate(self.approvers, 1):
            user.user_permissions.add(
                Permission.objects.get(
                    codename="approve_loanaccount", content_type__app_label="members"
                )
            )
            # Approvers still follow normal loan member scope; use superusers to test hierarchy only.
            user.is_superuser = True
            user.save()
            level = m.ApprovalLevel.objects.create(
                hierarchy=policy, position=n, name=f"Level {n}"
            )
            level.approvers.add(user)
            levels.append(level)
        loan = self.draft()
        svc.submit_loan(self.admin, loan.pk)
        with self.assertRaises(PermissionDenied):
            svc.approve_loan(self.admin, loan.pk, self.today)
        svc.approve_loan(self.approvers[0], loan.pk, self.today)
        loan.refresh_from_db()
        self.assertEqual(loan.status, "pending")
        svc.approve_loan(self.approvers[1], loan.pk, self.today)
        loan.refresh_from_db()
        self.assertEqual(loan.status, "approved")

    def test_scope_and_approval_permission_enforced(self):
        loan = self.active()
        self.client.force_login(self.operator)
        response = self.client.post(
            reverse("loan_action", args=[loan.pk]),
            {"action": "approve", "day": str(self.today)},
        )
        self.assertEqual(response.status_code, 403)
        outsider = get_user_model().objects.create_user("loan-outsider")
        outsider.user_permissions.add(
            *Permission.objects.filter(
                content_type__app_label="members",
                codename__in=[
                    "view_loanaccount",
                    "add_loanrepayment",
                    "view_loandeductionbatch",
                ],
            )
        )
        self.client.force_login(outsider)
        self.assertEqual(
            self.client.get(reverse("loan_account_detail", args=[loan.pk])).status_code,
            404,
        )
        with self.assertRaises(PermissionDenied):
            svc.generate_deductions(outsider, self.today, self.member.office_location)

    def test_views_calculator_exports_and_post_only_actions(self):
        loan = self.active()
        batch = svc.generate_deductions(
            self.admin, self.today, self.member.office_location
        )
        routes = [
            ("loan_master_list", []),
            ("loan_master_create", []),
            ("loan_master_edit", [self.product.pk]),
            ("loan_account_list", []),
            ("loan_account_create", []),
            ("loan_account_detail", [loan.pk]),
            ("loan_migration_list", []),
            ("loan_migration_create", []),
            ("loan_migration_upload", []),
            ("loan_deduction_list", []),
            ("loan_deduction_create", []),
            ("loan_deduction_detail", [batch.pk]),
            ("loan_repayment_list", []),
        ]
        for name, args in routes:
            with self.subTest(route=name):
                self.assertEqual(
                    self.client.get(reverse(name, args=args)).status_code, 200
                )
        response = self.client.get(
            reverse("loan_calculate"),
            {"product": self.product.pk, "amount": 200000, "period_months": 24},
        )
        self.assertEqual(response.json()["monthly_payment"], "9666.66")
        self.assertEqual(
            self.client.get(reverse("loan_action", args=[loan.pk])).status_code, 405
        )
        export = self.client.get(
            reverse("loan_deduction_detail", args=[batch.pk]), {"export": "details"}
        )
        self.assertContains(export, "Outstanding at generation")

    def test_audit_trail_preserves_approver_and_status_transitions(self):
        loan = self.active()
        self.repay(loan, 1000)
        decision = loan.decisions.get(action="approved")
        self.assertEqual(decision.actor, self.admin)
        self.assertEqual(decision.previous_status, "pending")
        self.assertEqual(decision.updated_status, "approved")
        self.assertEqual(decision.approval_date, self.today)
        self.assertTrue(
            m.AuditLog.objects.filter(
                module="loanaccount", member_pk=self.member.pk
            ).exists()
        )

    def test_inactive_member_keeps_debt_but_cannot_post_or_receive_deductions(self):
        loan = self.active()
        from .status_models import status_write

        token = status_write.set(True)
        try:
            self.member.status = "inactive"
            self.member.save(update_fields=["status"])
        finally:
            status_write.reset(token)
        with self.assertRaises(ValidationError):
            self.repay(loan, 1000)
        loan.refresh_from_db()
        self.assertEqual(loan.status, "active")
        self.assertEqual(loan.outstanding_total, 336000)
        batch = svc.generate_deductions(
            self.admin, self.today, self.member.office_location
        )
        self.assertFalse(batch.lines.exists())

    def test_readonly_migration_and_deduction_views_preserve_member_scope(self):
        batch = loan_import.preview(self.admin, self.csv_upload())
        self.client.force_login(self.operator)
        self.assertEqual(
            self.client.get(
                reverse("loan_migration_detail", args=[batch.pk])
            ).status_code,
            404,
        )
        self.client.force_login(self.admin)
        self.assertEqual(
            self.client.get(
                reverse("loan_migration_detail", args=[batch.pk])
            ).status_code,
            200,
        )

    def test_disabled_interest_uses_selected_product_rate(self):
        from .loan_forms import LoanAccountForm

        other = m.LoanMaster.objects.create(
            code="SPECIAL",
            name="Special Loan",
            amount=10000,
            period_months=12,
            interest_rate=14,
        )
        form = LoanAccountForm(
            dict(
                member=self.member.pk,
                product=other.pk,
                amount=10000,
                period_months=12,
                interest_rate=0,
                first_repayment_date=self.today,
                operation_key=uuid4(),
            ),
            actor=self.operator,
            initial={"interest_rate": 8},
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertIsNone(form.cleaned_data["interest_rate"])
        loan = svc.create_loan(self.operator, **form.cleaned_data)
        self.assertEqual(loan.interest_rate, 14)

    def test_as_of_balances_and_transfer_snapshots_include_general_debt(self):
        from .transfer_services import capture_balances

        loan = self.active()
        self.repay(loan, 1000)
        balance = svc.balances_as_of(loan, self.today)
        self.assertEqual(balance["total"], 335000)
        self.assertEqual(
            svc.balances_as_of(loan, self.today - timedelta(days=1))["total"], 0
        )
        snapshot = capture_balances(self.member, self.today)
        self.assertEqual(snapshot["member_loans"][0]["total"], "335000.00")

    def test_migration_ledger_opening_event_without_fake_cash(self):
        loan = self.imported()
        svc.submit_loan(self.admin, loan.pk)
        svc.approve_loan(self.admin, loan.pk, self.today)
        self.assertFalse(loan.postings.exists())
        self.assertTrue(
            m.LedgerRecord.objects.filter(
                source_model="members.loanaccount", source_id=loan.pk
            ).exists()
        )

    def test_original_issue_date_can_be_unknown_on_verified_migration(self):
        migration = self.opening_values()
        migration["original_issued_on"] = None
        loan = self.draft(migration=migration)
        self.assertIsNone(loan.original_issued_on)

    def test_second_scoped_generator_can_add_new_loans_to_shared_zone_sheet(self):
        first = svc.generate_deductions(
            self.admin, self.today, self.member.office_location
        )
        self.assertFalse(first.lines.exists())
        self.active()
        again = svc.generate_deductions(
            self.operator, self.today, self.member.office_location
        )
        self.assertEqual(first.pk, again.pk)
        self.assertEqual(again.lines.count(), 1)

    def test_missing_board_date_blocks_even_a_stale_active_member(self):
        # Simulate an inconsistent legacy row without invoking lifecycle services.
        with transaction.atomic():
            from django.db import connection

            with connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE members_member SET member_admitted_date=NULL, status=%s WHERE id=%s",
                    ["applicant", self.member.pk],
                )
            with self.assertRaises(ValidationError):
                self.draft()
        self.assertFalse(m.LoanAccount.objects.exists())

    def test_settlement_waiver_is_rolled_back_on_wrong_payment_amount(self):
        self.product.waive_future_interest_on_settlement = True
        self.product.save()
        loan = self.active()
        with self.assertRaises(ValidationError):
            self.repay(loan, 300000, settle=True)
        loan.refresh_from_db()
        self.assertEqual(loan.outstanding_interest, 36000)
        self.assertFalse(loan.postings.filter(kind="waiver").exists())
        self.assertFalse(loan.instalments.exclude(interest_waived=0).exists())

    def test_financial_api_rejects_unauthorised_rate_override(self):
        self.client.force_login(self.operator)
        response = self.client.get(
            reverse("loan_calculate"),
            dict(
                product=self.product.pk,
                amount=300000,
                period_months=18,
                interest_rate=1,
            ),
        )
        self.assertEqual(response.status_code, 403)
        response = self.client.get(
            reverse("loan_calculate"),
            dict(product=self.product.pk, amount="NaN", period_months=18),
        )
        self.assertEqual(response.status_code, 400)

    def test_can_suspend_but_not_cancel_disbursed_obligation(self):
        loan = self.active()
        with self.assertRaises(ValidationError):
            svc.change_loan_status(self.admin, loan.pk, "cancel", "Stop")
        svc.change_loan_status(self.admin, loan.pk, "suspend", "Review collections")
        loan.refresh_from_db()
        self.assertEqual(loan.outstanding_total, 336000)
        with self.assertRaises(ValidationError):
            self.repay(loan, 1000)
        svc.change_loan_status(self.admin, loan.pk, "resume", "Review complete")
        loan.refresh_from_db()
        self.assertEqual(loan.status, "active")

    def test_overdue_filter_finds_unpaid_active_loan_when_date_advances(self):
        loan = self.active()
        with patch(
            "members.loan_views.timezone.localdate",
            return_value=self.today + timedelta(days=1),
        ):
            response = self.client.get(
                reverse("loan_account_list"), {"status": "overdue"}
            )
        self.assertContains(response, loan.reference)

    def test_duplicate_assignment_key_cannot_be_reused_for_other_terms(self):
        key = uuid4()
        self.draft(operation_key=key)
        with self.assertRaises(ValidationError):
            svc.create_loan(
                self.admin,
                member=self.member,
                product=self.product,
                amount=1000,
                period_months=18,
                first_repayment_date=self.today,
                operation_key=key,
            )

    def test_import_rejects_a_different_members_ledger_number(self):
        row = list(csv.DictReader(io.StringIO(self.csv_upload().read().decode())))[0]
        row["ledger_number"] = "ANOTHER-LEDGER"
        batch = loan_import.preview(self.admin, self.csv_upload([row]))
        self.assertEqual(len(batch.errors), 1)
        self.assertIn("Ledger number", batch.errors[0]["message"])

    def test_reducing_migration_preserves_verified_total_and_declining_interest(self):
        migration = dict(
            existing_reference="OLD-RED",
            original_issued_on=None,
            migration_date=self.today,
            outstanding_principal=12000,
            outstanding_interest=780,
            remaining_months=12,
            monthly_principal=1000,
            monthly_interest=120,
            overdue_amount=0,
        )
        loan = svc.create_loan(
            self.admin,
            member=self.member,
            product=self.product,
            amount=24000,
            period_months=24,
            interest_rate=12,
            calculation_method="reducing",
            first_repayment_date=self.today,
            migration=migration,
        )
        svc.submit_loan(self.admin, loan.pk)
        svc.approve_loan(self.admin, loan.pk, self.today)
        rows = list(loan.instalments.order_by("number"))
        self.assertEqual(len(rows), 12)
        self.assertEqual(rows[0].number, 13)
        self.assertEqual(
            [rows[0].interest, rows[1].interest, rows[-1].interest], [120, 110, 10]
        )
        loan.refresh_from_db()
        self.assertEqual(loan.outstanding_total, 12780)
        self.assertFalse(loan.postings.exists())

    def test_migration_totals_are_verified_against_source_components(self):
        row = list(csv.DictReader(io.StringIO(self.csv_upload().read().decode())))[0]
        row["outstanding_total"] = "999999"
        batch = loan_import.preview(self.admin, self.csv_upload([row]))
        self.assertEqual(len(batch.errors), 1)
        self.assertIn("outstanding_total", batch.errors[0]["message"])
        self.assertFalse(m.LoanAccount.objects.exists())

    def test_reupload_revalidates_an_uncommitted_file(self):
        batch = loan_import.preview(self.admin, self.csv_upload())
        again = loan_import.preview(self.admin, self.csv_upload())
        self.assertEqual(batch.pk, again.pk)
        self.assertFalse(again.errors)
        self.assertFalse(m.LoanAccount.objects.exists())

    def test_approval_permission_alone_exposes_scoped_review_interface(self):
        loan = self.draft()
        svc.submit_loan(self.admin, loan.pk)
        self.operator.user_permissions.set(
            Permission.objects.filter(
                content_type__app_label="members", codename="approve_loanaccount"
            )
        )
        self.client.force_login(self.operator)
        self.assertContains(
            self.client.get(reverse("loan_account_list")), loan.reference
        )
        self.assertContains(
            self.client.get(reverse("dashboard")), reverse("loan_account_list")
        )
        response = self.client.post(
            reverse("loan_action", args=[loan.pk]),
            {"action": "approve", "day": str(self.today)},
        )
        self.assertEqual(response.status_code, 302)
        loan.refresh_from_db()
        self.assertEqual(loan.status, "approved")

    def test_add_only_loan_creator_can_submit_own_request(self):
        self.operator.user_permissions.set(
            Permission.objects.filter(
                content_type__app_label="members", codename="add_loanaccount"
            )
        )
        loan = self.draft(self.operator)
        svc.submit_loan(self.operator, loan.pk)
        loan.refresh_from_db()
        self.assertEqual(loan.status, "pending")

    def test_migration_creator_can_review_own_upload_without_history_permission(self):
        self.operator.user_permissions.set(
            Permission.objects.filter(
                content_type__app_label="members", codename="add_loanmigrationbatch"
            )
        )
        batch = loan_import.preview(self.operator, self.csv_upload())
        self.assertFalse(batch.errors)
        self.client.force_login(self.operator)
        self.assertEqual(
            self.client.get(
                reverse("loan_migration_detail", args=[batch.pk])
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.get(reverse("loan_migration_list")).status_code, 403
        )

    def test_deduction_creator_can_review_scoped_generation_without_history_permission(
        self,
    ):
        self.active()
        self.operator.user_permissions.set(
            Permission.objects.filter(
                content_type__app_label="members", codename="add_loandeductionbatch"
            )
        )
        batch = svc.generate_deductions(
            self.operator, self.today, self.member.office_location
        )
        self.client.force_login(self.operator)
        self.assertContains(
            self.client.get(reverse("loan_deduction_detail", args=[batch.pk])),
            "18,666.67",
        )
        self.assertEqual(
            self.client.get(reverse("loan_deduction_list")).status_code, 403
        )

    def test_specific_loan_action_policy_takes_precedence_over_wildcard(self):
        wildcard = m.ApprovalHierarchy.objects.create(
            name="Any loan change", module="loanaccount", action="*"
        )
        level = m.ApprovalLevel.objects.create(
            hierarchy=wildcard, position=1, name="Wildcard reviewer"
        )
        level.approvers.add(self.admin)
        specific = m.ApprovalHierarchy.objects.create(
            name="New loan review", module="loanaccount", action="add"
        )
        level = m.ApprovalLevel.objects.create(
            hierarchy=specific, position=1, name="Specific reviewer"
        )
        level.approvers.add(self.approvers[0])
        loan = self.draft()
        svc.submit_loan(self.admin, loan.pk)
        loan.refresh_from_db()
        self.assertEqual(loan.hierarchy_id, specific.pk)
        self.assertEqual(loan.approval_steps[0]["approvers"], [self.approvers[0].pk])


class LoanConcurrencyTests(TransactionTestCase):
    def setUp(self):
        setup_records(self)
        self.product = m.LoanMaster.objects.create(
            code="CONCURRENT",
            name="Concurrent loan",
            amount=12000,
            period_months=12,
            interest_rate=0,
        )
        self.loan = svc.create_loan(
            self.admin,
            member=self.member,
            product=self.product,
            amount=12000,
            period_months=12,
            first_repayment_date=self.today,
        )
        svc.submit_loan(self.admin, self.loan.pk)
        svc.approve_loan(self.admin, self.loan.pk, self.today)
        svc.disburse_loan(self.admin, self.loan.pk, self.today, operation_key=uuid4())

    def parallel(self, operation):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from django.db import close_old_connections, connections

        ready = Barrier(2)

        def worker(_):
            close_old_connections()
            try:
                actor = get_user_model().objects.get(pk=self.admin.pk)
                ready.wait(timeout=10)
                return operation(actor)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            return list(pool.map(worker, range(2)))

    def test_simultaneous_same_receipt_posts_once(self):
        key = uuid4()
        results = self.parallel(
            lambda actor: svc.post_repayment(
                actor,
                self.loan.pk,
                amount=1000,
                received_on=self.today,
                operation_key=key,
                confirmed=True,
            ).pk
        )
        self.assertEqual(results[0], results[1])
        self.loan.refresh_from_db()
        self.assertEqual(self.loan.outstanding_principal, 11000)
        self.assertEqual(self.loan.postings.filter(kind="repayment").count(), 1)

    def test_simultaneous_deduction_generation_creates_one_instruction(self):
        results = self.parallel(
            lambda actor: svc.generate_deductions(
                actor, self.today, self.member.office_location
            ).pk
        )
        self.assertEqual(results[0], results[1])
        self.assertEqual(m.LoanDeductionLine.objects.count(), 1)
        self.loan.refresh_from_db()
        self.assertEqual(self.loan.outstanding_principal, 12000)
