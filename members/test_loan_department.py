from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase, SimpleTestCase
from django.urls import reverse

from . import loan_services as service
from . import models as m
from . import salary_report_services as salary
from .loan_calculations import department_schedule, month_date
from .loan_finance import finance_data
from .test_contributions import setup_records


class DepartmentScheduleTests(SimpleTestCase):
    def test_supplied_interest_and_final_rounding_are_retained(self):
        result = department_schedule(100, 3, 8, "33.33", "1.25", date(2026, 1, 31))
        self.assertEqual(result["monthly_payment"], Decimal("34.58"))
        self.assertEqual(result["total_interest"], Decimal("3.75"))
        self.assertEqual(result["rows"][-1]["principal"], Decimal("33.34"))
        self.assertEqual(sum(row["principal"] for row in result["rows"]), 100)

    def test_inconsistent_principal_and_invalid_terms_are_rejected(self):
        for principal, months, rate, monthly, interest in [
            (100, 3, 8, 10, 1),
            (100, 3, 8, 60, 1),
            (100, 3, 8, "33.33", -1),
            (100, 3, "NaN", "33.33", 1),
            (100, 0, 8, 1, 1),
            (100, 3, 8, 0, 1),
        ]:
            with (
                self.subTest(terms=(principal, months, rate, monthly, interest)),
                self.assertRaises(ValidationError),
            ):
                department_schedule(
                    principal, months, rate, monthly, interest, date(2026, 1, 31)
                )


class LoanDepartmentTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        setup_records(cls)
        cls.month = cls.today.replace(day=1)
        cls.product = m.LoanMaster.objects.create(
            code="EDUC", name="Education loan", interest_rate=8
        )
        cls.operator.user_permissions.add(
            *Permission.objects.filter(
                content_type__app_label="members",
                codename__in=[
                    "add_loanaccount",
                    "view_loanaccount",
                    "add_loanrepayment",
                ],
            )
        )

    def record(self, actor=None, **overrides):
        return service.record_department_loan(
            actor or self.admin,
            **{
                "member": self.member,
                "loan_name": self.product,
                "account_number": "ED-100",
                "amount": "12000",
                "period_months": 12,
                "rate_frequency": "annual",
                "monthly_principal": "1000",
                "monthly_interest": "100",
                "first_repayment_date": self.today,
                **overrides,
            },
        )

    def data(self, month=None):
        return finance_data(self.operator, month or self.month)

    def test_department_records_once_and_finance_reads_all_required_details(self):
        loan = self.record(self.operator)
        self.assertTrue(loan.department_record)
        self.assertEqual(loan.status, "active")
        self.assertEqual(loan.remaining_months, 12)
        self.assertEqual(loan.outstanding_total, 13200)
        self.assertEqual(loan.monthly_payment, 1100)
        self.assertFalse(loan.postings.exists())
        self.assertEqual(loan.decisions.get().action, "department_recorded")
        self.assertTrue(
            m.AuditLog.objects.filter(
                module="loanaccount", member_pk=self.member.pk
            ).exists()
        )
        row = self.data()["loans"][0]
        for key in (
            "member_no",
            "member_name",
            "loan_name",
            "loan_account_number",
            "approved_amount",
            "period_months",
            "interest_rate",
            "monthly_principal",
            "monthly_interest",
            "total_monthly_repayment",
            "repayment_commencement_date",
            "outstanding_balance",
            "remaining_months",
        ):
            self.assertIn(key, row)
        self.assertEqual(row["loan_account_number"], "ED-100")
        self.assertEqual(row["applicable_monthly_repayment"], 1100)
        self.assertEqual(service.balances_as_of(loan, self.today)["total"], 13200)
        self.assertEqual(
            service.balances_as_of(loan, self.today - timedelta(days=1))["total"], 0
        )

    def test_new_form_replaces_draft_approval_disbursement_flow(self):
        self.client.force_login(self.operator)
        response = self.client.post(
            reverse("loan_account_create"),
            {
                "member": self.member.pk,
                "loan_name": self.product.pk,
                "account_number": " ed-100 ",
                "amount": "12000",
                "period_months": "12",
                "interest_rate": "99",
                "rate_frequency": "annual",
                "monthly_principal": "1000",
                "monthly_interest": "100",
                "monthly_payment": "1",
                "first_repayment_date": self.today.isoformat(),
                "operation_key": str(uuid4()),
            },
        )
        loan = m.LoanAccount.objects.get()
        self.assertRedirects(response, reverse("loan_account_detail", args=[loan.pk]))
        self.assertEqual(loan.account_number, "ED-100")
        self.assertEqual(loan.monthly_payment, 1100)
        self.assertEqual(loan.interest_rate, Decimal("8"))
        page = self.client.get(response.url)
        self.assertContains(page, "Loan Department information shared with Finance")
        self.assertNotContains(page, "Submit for approval")
        self.assertNotContains(page, "Disburse loan")
        self.assertContains(self.client.get(reverse("loan_account_list")), "ED-100")

    def test_duplicate_numbers_and_changed_replays_are_rejected(self):
        key = uuid4()
        loan = self.record(operation_key=key)
        self.assertEqual(self.record(operation_key=key).pk, loan.pk)
        with self.assertRaises(ValidationError):
            self.record(operation_key=key, monthly_interest=101)
        with self.assertRaises(ValidationError):
            self.record(account_number="ed-100")
        self.assertEqual(m.LoanAccount.objects.count(), 1)

    def test_master_form_contains_only_id_name_and_rate(self):
        from .loan_forms import LoanMasterForm

        self.assertEqual(
            list(LoanMasterForm().fields), ["code", "name", "interest_rate"]
        )
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("loan_master_create"),
            {
                "code": " special ",
                "name": "Special loan",
                "interest_rate": "12.5",
            },
        )
        self.assertRedirects(response, reverse("loan_master_list"))
        master = m.LoanMaster.objects.get(code="SPECIAL")
        self.assertEqual(master.interest_rate, Decimal("12.5"))
        self.assertIsNone(master.amount)
        self.assertIsNone(master.period_months)
        from .loan_forms import LoanDepartmentForm

        field = LoanDepartmentForm(actor=self.operator).fields["loan_name"]
        self.assertIn(master, field.queryset)
        self.assertEqual(field.label_from_instance(master), "Special loan")
        response = self.client.get(
            reverse("loan_account_create"), {"product": master.pk}
        )
        self.assertEqual(response.context["form"].initial["loan_name"], str(master.pk))

    def test_department_form_removes_rate_and_keeps_other_fields(self):
        from .loan_forms import LoanDepartmentForm

        form = LoanDepartmentForm(actor=self.operator)
        self.assertEqual(
            list(form.fields),
            [
                "member",
                "loan_name",
                "account_number",
                "amount",
                "period_months",
                "rate_frequency",
                "monthly_principal",
                "monthly_interest",
                "monthly_payment",
                "first_repayment_date",
                "notes",
                "operation_key",
            ],
        )

    def test_master_rate_changes_only_apply_to_new_loans(self):
        loan = self.record()
        self.product.interest_rate = Decimal("14.5")
        self.product.save()
        loan.refresh_from_db()
        new_loan = self.record(account_number="ED-200")
        self.assertEqual(loan.interest_rate, 8)
        self.assertEqual(new_loan.interest_rate, Decimal("14.5"))
        self.assertEqual(loan.product_snapshot["interest_rate"], "8.0000")

    def test_missing_or_inactive_master_cannot_create_department_loan(self):
        with self.assertRaises(ValidationError):
            self.record(loan_name="New unconfigured loan")
        self.product.is_active = False
        self.product.save()
        with self.assertRaises(ValidationError):
            self.record()
        self.assertEqual(m.LoanMaster.objects.count(), 1)
        self.assertEqual(m.LoanAccount.objects.count(), 0)

    def test_master_rejects_invalid_rates_and_preserves_existing_terms_on_edit(self):
        from .loan_forms import LoanMasterForm

        for rate in ("-1", "101", "NaN"):
            self.assertFalse(
                LoanMasterForm(
                    data={"code": "BAD", "name": "Bad loan", "interest_rate": rate}
                ).is_valid()
            )
        self.product.amount = Decimal("12000")
        self.product.period_months = 12
        self.product.save()
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("loan_master_edit", args=[self.product.pk]),
            {
                "code": self.product.code,
                "name": self.product.name,
                "interest_rate": "10",
                "amount": "999",
                "period_months": "999",
            },
        )
        self.assertRedirects(response, reverse("loan_master_list"))
        self.product.refresh_from_db()
        self.assertEqual(self.product.interest_rate, 10)
        self.assertEqual(self.product.amount, 12000)
        self.assertEqual(self.product.period_months, 12)

    def test_receipts_update_balance_monthly_due_and_remaining_months(self):
        loan = self.record()
        with self.assertRaises(ValidationError):
            service.post_repayment(
                self.admin,
                loan.pk,
                amount=1100,
                received_on=self.today - timedelta(days=1),
                operation_key=uuid4(),
                confirmed=True,
            )
        service.post_repayment(
            self.operator,
            loan.pk,
            amount=1100,
            received_on=self.today,
            operation_key=uuid4(),
            confirmed=True,
        )
        loan.refresh_from_db()
        self.assertEqual(loan.remaining_months, 11)
        self.assertEqual(loan.outstanding_total, 12100)
        self.assertEqual(self.data()["members"][0]["monthly_loan_repayments"], 0)
        self.assertEqual(
            self.data(month_date(self.month, 1))["members"][0][
                "monthly_loan_repayments"
            ],
            1100,
        )
        self.assertEqual(service.balances_as_of(loan, self.today)["total"], 12100)

    def test_multiple_loans_future_starts_and_end_dates_are_month_specific(self):
        self.record()
        self.record(
            account_number="ED-200",
            amount=6000,
            period_months=6,
            monthly_interest=50,
            first_repayment_date=month_date(self.today, 1),
        )
        current = self.data()["members"][0]
        upcoming = self.data(month_date(self.month, 1))["members"][0]
        ended = self.data(month_date(self.month, 12))["members"][0]
        self.assertEqual(current["monthly_loan_repayments"], 1100)
        self.assertEqual(upcoming["monthly_loan_repayments"], 2150)
        self.assertEqual(ended["monthly_loan_repayments"], 0)
        self.assertEqual(upcoming["total_salary_deduction"], 3650)

    def test_member_without_loan_still_has_template_deductions(self):
        result = self.data()
        self.assertEqual(result["loans"], [])
        self.assertEqual(result["members"][0]["account_template_total"], 1500)
        self.assertEqual(result["totals"]["total_salary_deduction"], 1500)

    def test_existing_salary_reader_retrieves_department_loan_without_reentry(self):
        self.record()
        reports = salary.generate_reports(
            self.admin,
            self.month,
            {"offices": [self.member.office_location_id]},
            operation_key=uuid4(),
        )
        self.assertEqual(reports[0].total_loans, 1100)
        self.assertEqual(reports[0].grand_total, 2600)
        self.assertEqual(
            reports[0].lines.get().breakdown["loans"][0]["principal"], "1000.00"
        )
        self.assertEqual(m.LoanRepayment.objects.count(), 0)

    def test_suspended_loans_do_not_contribute_to_monthly_deductions(self):
        loan = self.record()
        service.change_loan_status(
            self.admin, loan.pk, "suspend", "Loan Department instruction"
        )
        self.assertEqual(self.data()["members"][0]["monthly_loan_repayments"], 0)
        self.assertEqual(self.data()["loans"][0]["outstanding_balance"], 13200)

    def test_unreceived_previous_month_is_not_added_to_current_month(self):
        self.record(first_repayment_date=month_date(self.today, -1))
        self.assertEqual(self.data()["members"][0]["monthly_loan_repayments"], 1100)

    def test_final_month_uses_reconciled_principal(self):
        self.record(
            amount=100,
            period_months=3,
            monthly_principal="33.33",
            monthly_interest="1.25",
        )
        row = self.data(month_date(self.month, 2))["loans"][0]
        self.assertEqual(row["applicable_principal"], Decimal("33.34"))
        self.assertEqual(row["applicable_monthly_repayment"], Decimal("34.59"))

    def test_live_template_changes_and_other_deduction_effective_dates(self):
        self.record()
        kind = salary.save_deduction_type(
            self.admin,
            code="EXTRA",
            name="Member deduction",
            description="",
            is_active=True,
        )
        salary.save_additional(
            self.admin,
            member=self.member,
            deduction_type=kind,
            amount=75,
            frequency="recurring",
            effective_from=self.month,
            effective_to=month_date(self.month, 1),
            remarks="",
            is_active=True,
        )
        salary.save_additional(
            self.admin,
            member=self.member,
            deduction_type=salary.save_deduction_type(
                self.admin,
                code="ONE",
                name="One-time charge",
                description="",
                is_active=True,
            ),
            amount=25,
            frequency="one_time",
            effective_from=self.month + timedelta(days=1),
            effective_to=None,
            remarks="",
            is_active=True,
        )
        self.assertEqual(self.data()["members"][0]["total_salary_deduction"], 2700)
        item = self.plan.amounts.get(payment_type=self.types["Pension"])
        item.amount = 500
        item.save()
        self.assertEqual(self.data()["members"][0]["total_salary_deduction"], 2800)
        self.assertEqual(
            self.data(month_date(self.month, 1))["members"][0][
                "total_salary_deduction"
            ],
            2775,
        )
        self.assertEqual(
            self.data(month_date(self.month, 2))["members"][0][
                "total_salary_deduction"
            ],
            2700,
        )

    def test_finance_reads_create_no_receipts_or_deduction_instructions(self):
        self.record()
        self.client.force_login(self.operator)
        for _ in range(2):
            response = self.client.get(
                reverse("loan_finance"),
                {"format": "json", "month": self.month.strftime("%Y-%m")},
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                response.json()["totals"]["total_salary_deduction"], "2600.00"
            )
        self.assertEqual(m.LoanRepayment.objects.count(), 0)
        self.assertEqual(m.LoanDeductionBatch.objects.count(), 0)
        self.assertEqual(m.SalaryDeductionReport.objects.count(), 0)
        self.assertEqual(m.SalaryLoanInstruction.objects.count(), 0)
        self.assertContains(self.client.get(reverse("loan_finance")), "ED-100")

    def test_permission_and_scope_apply_to_finance_and_registration(self):
        loan = self.record()
        outsider = get_user_model().objects.create_user("finance-outsider")
        with self.assertRaises(PermissionDenied):
            finance_data(outsider, self.month)
        outsider.user_permissions.add(
            Permission.objects.get(
                codename="view_loanaccount", content_type__app_label="members"
            )
        )
        outsider = get_user_model().objects.get(pk=outsider.pk)
        self.assertEqual(finance_data(outsider, self.month)["loans"], [])
        with self.assertRaises(PermissionDenied):
            finance_data(outsider, self.month, member=self.member)
        self.client.force_login(outsider)
        self.assertEqual(
            self.client.get(reverse("loan_account_detail", args=[loan.pk])).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(reverse("loan_account_create"), {}).status_code, 403
        )
        response = self.client.get(
            reverse("loan_finance"), {"format": "json", "member": self.member.pk}
        )
        self.assertEqual(response.status_code, 400)

    def test_invalid_months_are_reported_and_names_remain_as_recorded(self):
        loan = self.record()
        loan.product.name = "Renamed default product"
        loan.product.save()
        self.assertEqual(self.data()["loans"][0]["loan_name"], "Education loan")
        self.client.force_login(self.operator)
        for month in ("bad", "9999-12", "2026-13"):
            self.assertEqual(
                self.client.get(
                    reverse("loan_finance"), {"format": "json", "month": month}
                ).status_code,
                400,
            )
