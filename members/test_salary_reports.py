import csv
import io
from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core import mail
from django.core.exceptions import ValidationError, PermissionDenied
from django.test import TestCase, override_settings
from django.urls import reverse
from . import models as m
from . import salary_report_services as service
from . import loan_services
from .salary_report_models import (
    SalaryDeductionReport,
    SalaryDeductionReportLine,
    SalaryLoanInstruction,
    SalaryOtherInstruction,
    SalaryReportSubmission,
    MemberSalaryDeduction,
)
from .salary_report_exports import report_csv, report_excel, report_pdf
from .loan_calculations import month_date
from .test_contributions import setup_records
from .test_support import legacy_member, assign_member_ledgers


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class SalaryReportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        setup_records(cls)
        cls.month = cls.today.replace(day=1)
        cls.member.computer_no = "10021"
        cls.member.save(update_fields=["computer_no"])
        cls.office = cls.member.office_location
        cls.office.email = "zone-one@example.com"
        cls.office.address = "No. 1, Education Road\nColombo"
        cls.office.save()
        cls.product = m.LoanMaster.objects.create(
            code="SAL-INST",
            name="Salary instant loan",
            amount=300000,
            period_months=18,
            interest_rate=8,
        )
        cls.loan = loan_services.create_loan(
            cls.admin,
            member=cls.member,
            product=cls.product,
            amount=300000,
            period_months=18,
            first_repayment_date=cls.today,
        )
        loan_services.submit_loan(cls.admin, cls.loan.pk)
        loan_services.approve_loan(cls.admin, cls.loan.pk, cls.today)
        loan_services.disburse_loan(
            cls.admin, cls.loan.pk, cls.today, operation_key=uuid4()
        )
        cls.typ = service.save_deduction_type(
            cls.admin,
            code="WELFARE",
            name="Welfare deduction",
            description="",
            is_active=True,
        )
        cls.extra = service.save_additional(
            cls.admin,
            member=cls.member,
            deduction_type=cls.typ,
            amount=Decimal("500"),
            frequency="recurring",
            effective_from=cls.month,
            effective_to=None,
            remarks="Agreed member deduction",
            is_active=True,
        )
        cls.operator.user_permissions.add(
            *Permission.objects.filter(
                content_type__app_label="members",
                codename__in=[
                    "view_salarydeductionreport",
                    "add_salarydeductionreport",
                ],
            )
        )

    def setUp(self):
        self.client.force_login(self.admin)

    def generate(self, actor=None, criteria=None, key=None):
        return service.generate_reports(
            actor or self.admin,
            self.month,
            criteria or {"member": self.member.pk},
            operation_key=key or uuid4(),
        )[0]

    def final(self, report=None):
        report = report or self.generate()
        return service.finalise_report(
            self.admin,
            report.pk,
            report.source_signature,
            checked_by="Checker",
            authorised_by="Authorised Officer",
        )

    def financial_snapshot(self):
        names = [
            "PaymentTransaction",
            "ChildDepositTransaction",
            "PaymentReceipt",
            "PaymentReceiptAllocation",
            "LoanAccount",
            "LoanInstalment",
            "LoanRepayment",
            "LedgerRecord",
            "LedgerEvent",
        ]
        return {
            name: list(getattr(m, name).objects.order_by("pk").values())
            for name in names
        }

    def second_member(self, zone=None, owner=None, index=2):
        zone = zone or self.office
        owner = owner or self.operator
        school = m.School.objects.create(
            district=self.district,
            zonal_office=zone,
            name=f"Salary department {index}",
            code=f"SAL-D{index}",
        )
        lager = m.Lager.objects.create(
            zonal_office=zone, name=f"Salary ledger {index}", code=f"SAL-L{index}"
        )
        member = legacy_member(
            district=self.district,
            office_location=zone,
            school=school,
            lager=lager,
            member_no=f"SAL-M{index}",
            full_name=f"Salary Member {index}",
            computer_no=f"1002{index}",
            nic_no=f"1990123456{index}0",
            salary=10000,
            office_address="Office",
            private_address="Home",
            phone_mobile="0771234567",
            gender="female",
            admit_date=date(2020, 1, 1),
        )
        assign_member_ledgers(owner, [member])
        plan = m.PaymentPlan.objects.create(member=member, agreement_date=self.month)
        m.PaymentPlanAmount.objects.create(
            plan=plan, payment_type=self.types["Special Deposit"], amount=1200
        )
        return member

    def test_uses_member_specific_plan_and_correct_monthly_loan(self):
        template = m.PaymentPlanTemplate.objects.create(
            name="Master amount must not be charged"
        )
        m.PaymentPlanTemplateAmount.objects.create(
            template=template, payment_type=self.types["Special Deposit"], amount=9999
        )
        self.plan.source_template = template
        self.plan.save()
        report = self.generate()
        line = report.lines.get()
        self.assertEqual(
            (line.contributions, line.loans, line.additional, line.total),
            (Decimal("1500"), Decimal("18666.67"), Decimal("500"), Decimal("20666.67")),
        )
        self.assertEqual(report.total_members, 1)
        self.assertEqual(report.grand_total, line.total)

    def test_multiple_active_loans_all_contribute(self):
        loan = loan_services.create_loan(
            self.admin,
            member=self.member,
            product=self.product,
            amount=200000,
            period_months=24,
            first_repayment_date=self.today,
        )
        loan_services.submit_loan(self.admin, loan.pk)
        loan_services.approve_loan(self.admin, loan.pk, self.today)
        loan_services.disburse_loan(
            self.admin, loan.pk, self.today, operation_key=uuid4()
        )
        report = self.generate()
        self.assertEqual(report.total_loans, Decimal("28333.33"))
        self.assertEqual(len(report.lines.get().breakdown["loans"]), 2)

    def test_partial_receipts_reduce_only_the_unpaid_scheduled_amount(self):
        loan_services.post_repayment(
            self.admin,
            self.loan.pk,
            amount=1000,
            received_on=self.today,
            operation_key=uuid4(),
            confirmed=True,
        )
        self.assertEqual(self.generate().total_loans, Decimal("17666.67"))

    def test_future_month_uses_its_own_instalment_not_accumulated_arrears(self):
        future = month_date(self.month, 1)
        report = service.generate_reports(
            self.admin, future, {"member": self.member.pk}, operation_key=uuid4()
        )[0]
        self.assertEqual(report.total_loans, Decimal("18666.67"))
        self.assertEqual(len(report.lines.get().breakdown["loans"]), 1)

    def test_recurring_and_one_time_deductions_follow_effective_months(self):
        typ = service.save_deduction_type(
            self.admin,
            code="ONCE",
            name="One-time charge",
            description="",
            is_active=True,
        )
        service.save_additional(
            self.admin,
            member=self.member,
            deduction_type=typ,
            amount=300,
            frequency="one_time",
            effective_from=self.today,
            effective_to=None,
            remarks="",
            is_active=True,
        )
        self.assertEqual(self.generate().total_additional, 800)
        future = service.generate_reports(
            self.admin,
            month_date(self.month, 1),
            {"member": self.member.pk},
            operation_key=uuid4(),
        )[0]
        self.assertEqual(future.total_additional, 500)

    def test_inactive_and_expired_additional_deductions_are_excluded(self):
        with service.writing(self.admin):
            self.extra.effective_to = self.month - timedelta(days=1)
            self.extra.effective_from = self.month - timedelta(days=60)
            self.extra.save()
        self.assertEqual(self.generate().total_additional, 0)

    def test_overlapping_instructions_of_same_type_are_rejected(self):
        with self.assertRaises(ValidationError):
            service.save_additional(
                self.admin,
                member=self.member,
                deduction_type=self.typ,
                amount=200,
                frequency="recurring",
                effective_from=self.today,
                effective_to=None,
                remarks="",
                is_active=True,
            )

    def test_settled_and_suspended_loans_are_excluded(self):
        loan_services.change_loan_status(
            self.admin, self.loan.pk, "suspend", "Stop payroll instructions"
        )
        self.assertEqual(self.generate().total_loans, 0)
        loan_services.change_loan_status(self.admin, self.loan.pk, "resume", "Resume")
        loan_services.post_repayment(
            self.admin,
            self.loan.pk,
            amount=336000,
            received_on=self.today,
            operation_key=uuid4(),
            confirmed=True,
            settle=True,
        )
        self.assertEqual(self.generate().total_loans, 0)

    def test_only_active_validated_members_are_eligible(self):
        m.MemberLedger.objects.filter(member=self.member).update(
            assignment_validated=False
        )
        with self.assertRaises(ValidationError):
            self.generate()
        self.assertFalse(
            service.salary_members(self.admin).filter(pk=self.member.pk).exists()
        )

    def test_missing_computer_number_blocks_finalisation(self):
        self.member.computer_no = None
        self.member.save(update_fields=["computer_no"])
        report = self.generate()
        self.assertTrue(report.validation_errors)
        with self.assertRaises(ValidationError):
            self.final(report)
        self.assertFalse(report.lines.filter(is_finalised=True).exists())

    def test_preview_and_finalisation_do_not_write_financial_records(self):
        before = self.financial_snapshot()
        report = self.generate()
        self.final(report)
        report_csv(report)
        report_excel(report)
        self.assertEqual(self.financial_snapshot(), before)

    def test_finalised_snapshot_does_not_change_after_plan_or_loan_changes(self):
        report = self.final()
        original = report_csv(report)
        item = self.plan.amounts.get(payment_type=self.types["Special Deposit"])
        item.amount = 999
        item.save()
        loan_services.post_repayment(
            self.admin,
            self.loan.pk,
            amount=1000,
            received_on=self.today,
            operation_key=uuid4(),
            confirmed=True,
        )
        report.refresh_from_db()
        self.assertEqual(report.grand_total, Decimal("20666.67"))
        self.assertEqual(report_csv(report), original)

    def test_stale_preview_cannot_be_finalised(self):
        report = self.generate()
        item = self.plan.amounts.get(payment_type=self.types["Special Deposit"])
        item.amount = 999
        item.save()
        with self.assertRaises(ValidationError):
            self.final(report)
        report.refresh_from_db()
        self.assertEqual(report.status, "draft")

    def test_review_confirmation_is_required(self):
        report = self.generate()
        with self.assertRaises(ValidationError):
            service.finalise_report(self.admin, report.pk, "not-reviewed")
        response = self.client.post(
            reverse("salary_deduction_report_finalise", args=[report.pk]),
            {"review_signature": report.source_signature},
        )
        report.refresh_from_db()
        self.assertEqual(report.status, "draft")

    def test_finalisation_is_idempotent_and_second_sheet_cannot_duplicate_member(self):
        a = self.generate()
        b = self.generate()
        self.final(a)
        self.final(a)
        with self.assertRaises(ValidationError):
            self.final(b)
        self.assertEqual(
            SalaryDeductionReportLine.objects.filter(
                member=self.member, month=self.month, is_finalised=True
            ).count(),
            1,
        )
        self.assertEqual(SalaryLoanInstruction.objects.count(), 1)
        self.assertEqual(SalaryOtherInstruction.objects.count(), 1)

    def test_generation_key_is_idempotent(self):
        key = uuid4()
        a = self.generate(key=key)
        b = self.generate(key=key)
        self.assertEqual(a.pk, b.pk)

    def test_multiple_offices_have_separate_reports_and_address_snapshots(self):
        office = m.OfficeLocation.objects.create(
            district=self.district,
            name="Second salary zone",
            code="SAL-Z2",
            address="Second office address",
            email="zone-two@example.com",
        )
        other = self.second_member(zone=office)
        reports = service.generate_reports(
            self.admin,
            self.month,
            {"offices": [self.office.pk, office.pk]},
            operation_key=uuid4(),
        )
        self.assertEqual(len(reports), 2)
        for report in reports:
            ids = set(report.lines.values_list("member_id", flat=True))
            self.assertEqual(
                ids,
                (
                    {self.member.pk}
                    if report.zonal_office_id == self.office.pk
                    else {other.pk}
                ),
            )
        self.assertEqual(
            next(r for r in reports if r.zonal_office_id == office.pk).office_snapshot[
                "address"
            ],
            "Second office address",
        )

    def test_filters_by_department_and_individual_member(self):
        other = self.second_member()
        report = service.generate_reports(
            self.admin,
            self.month,
            {"department": other.school_id},
            operation_key=uuid4(),
        )[0]
        self.assertEqual(
            list(report.lines.values_list("member_id", flat=True)), [other.pk]
        )

    def test_same_zone_different_ledger_is_not_visible(self):
        other_owner = get_user_model().objects.create_user("salary-other-owner")
        other_owner.assigned_districts.add(self.district)
        other = self.second_member(owner=other_owner)
        report = self.generate(self.operator, criteria={"offices": [self.office.pk]})
        self.assertEqual(
            list(report.lines.values_list("member_id", flat=True)), [self.member.pk]
        )
        combined = service.generate_reports(
            self.admin, self.month, {"offices": [self.office.pk]}, operation_key=uuid4()
        )[0]
        self.client.force_login(self.operator)
        self.assertEqual(
            self.client.get(
                reverse("salary_deduction_report_detail", args=[combined.pk])
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(
                reverse("salary_deduction_report_export", args=[combined.pk, "csv"])
            ).status_code,
            404,
        )

    def test_permission_enforced_for_generation_finalisation_extras_and_submit(self):
        report = self.generate()
        self.client.force_login(self.operator)
        self.assertEqual(
            self.client.post(
                reverse("salary_deduction_report_finalise", args=[report.pk]),
                {"reviewed": "on", "review_signature": report.source_signature},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(reverse("salary_deduction_extra_create")).status_code, 403
        )
        self.assertEqual(
            self.client.post(
                reverse("salary_deduction_report_submit", args=[report.pk]), {}
            ).status_code,
            403,
        )
        self.operator.user_permissions.clear()
        self.assertEqual(
            self.client.get(reverse("salary_deduction_report_list")).status_code, 403
        )

    def test_official_exports_have_only_the_five_payroll_columns(self):
        report = self.final()
        csv_text = report_csv(report)
        self.assertIn("Computer Number", csv_text)
        self.assertIn("20,666.67", csv_text)
        self.assertTrue(all(len(row) <= 5 for row in csv.reader(io.StringIO(csv_text))))
        self.assertNotIn(self.loan.reference, csv_text)
        self.assertNotIn(self.extra.deduction_type.name, csv_text)
        self.assertNotIn("Account contributions", csv_text)
        from openpyxl import load_workbook

        book = load_workbook(io.BytesIO(report_excel(report)), data_only=False)
        sheet = book.active
        self.assertEqual(
            list(next(sheet.iter_rows(min_row=11, max_row=11, values_only=True))),
            [
                "No.",
                "Department / School Name",
                "Computer Number",
                "Member Name",
                "Deduction Amount (Rs.)",
            ],
        )
        self.assertEqual(sheet.cell(12, 5).value, 20666.67)
        self.assertEqual(len(book.sheetnames), 1)
        response = self.client.get(
            reverse("salary_deduction_report_export", args=[report.pk, "preview"])
        )
        self.assertNotContains(response, self.loan.reference)
        self.assertNotContains(response, "Internal deduction breakdown")
        self.assertContains(response, "Zonal Director of Education")

    def test_pdf_is_a4_and_has_page_number_styles(self):
        report = self.final()
        payload = report_pdf(report)
        self.assertTrue(payload.startswith(b"%PDF"))
        response = self.client.get(
            reverse("salary_deduction_report_export", args=[report.pk, "preview"])
        )
        self.assertContains(response, "counter(page)")
        self.assertContains(response, "display:table-header-group")

    def test_generation_printing_and_manual_submission_leave_finances_unchanged(self):
        report = self.final()
        before = self.financial_snapshot()
        for kind in ("preview", "csv", "xlsx", "pdf"):
            self.assertEqual(
                self.client.get(
                    reverse("salary_deduction_report_export", args=[report.pk, kind])
                ).status_code,
                200,
            )
        service.submit_report(
            self.admin, report.pk, method="manual", operation_key=uuid4()
        )
        self.assertEqual(self.financial_snapshot(), before)
        report.refresh_from_db()
        self.assertEqual(report.status, "submitted")

    def test_email_uses_zonal_master_recipient_and_only_its_sheet(self):
        report = self.final()
        before = self.financial_snapshot()
        key = uuid4()
        with self.captureOnCommitCallbacks(execute=True):
            service.submit_report(
                self.admin, report.pk, method="email", operation_key=key
            )
        report.refresh_from_db()
        self.assertEqual(report.status, "submitted")
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["zone-one@example.com"])
        self.assertEqual(len(mail.outbox[0].attachments), 1)
        with self.captureOnCommitCallbacks(execute=True):
            service.submit_report(
                self.admin, report.pk, method="email", operation_key=key
            )
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(self.financial_snapshot(), before)

    def test_missing_office_email_and_draft_submission_are_rejected(self):
        report = self.generate()
        with self.assertRaises(ValidationError):
            service.submit_report(
                self.admin, report.pk, method="manual", operation_key=uuid4()
            )
        self.final(report)
        self.office.email = ""
        self.office.save()
        with self.assertRaises(ValidationError):
            service.submit_report(
                self.admin, report.pk, method="email", operation_key=uuid4()
            )

    def test_finalised_rows_and_report_history_cannot_be_edited_directly(self):
        report = self.final()
        line = report.lines.get()
        with self.assertRaises(ValidationError):
            line.save()
        with self.assertRaises(ValidationError):
            SalaryDeductionReport.objects.filter(pk=report.pk).update(grand_total=1)
        with self.assertRaises(ValidationError):
            report.save()

    def test_report_views_and_menu_under_reports(self):
        report = self.generate()
        for route, args in [
            ("salary_deduction_report_list", []),
            ("salary_deduction_report_create", []),
            ("salary_deduction_report_detail", [report.pk]),
            ("salary_deduction_extra_list", []),
            ("salary_deduction_extra_create", []),
            ("salary_deduction_type_create", []),
            ("reports_members", []),
            ("reports_deposits", []),
            ("reports_loans", []),
        ]:
            with self.subTest(route=route):
                self.assertEqual(
                    self.client.get(reverse(route, args=args)).status_code, 200
                )
        response = self.client.get(reverse("salary_deduction_report_list"))
        self.assertContains(response, 'data-sidebar-group="reports"')
        self.assertContains(response, "Monthly Salary Deduction Report")

    def test_post_generation_and_finalisation_workflow(self):
        response = self.client.post(
            reverse("salary_deduction_report_create"),
            dict(
                year=self.month.year,
                month=self.month.month,
                offices=[self.office.pk],
                member=self.member.pk,
                operation_key=uuid4(),
            ),
        )
        self.assertEqual(response.status_code, 302)
        report = SalaryDeductionReport.objects.get()
        response = self.client.post(
            reverse("salary_deduction_report_finalise", args=[report.pk]),
            dict(review_signature=report.source_signature, reviewed="on"),
        )
        self.assertEqual(response.status_code, 302)
        report.refresh_from_db()
        self.assertEqual(report.status, "finalised")

    def test_audit_trail_records_generator_and_finaliser(self):
        report = self.final()
        self.assertTrue(
            m.AuditLog.objects.filter(
                source_model="members.salarydeductionreport",
                source_id=report.pk,
                actor_id=self.admin.pk,
                action="created",
            ).exists()
        )
        self.assertTrue(
            m.AuditLog.objects.filter(
                source_model="members.salarydeductionreport",
                source_id=report.pk,
                action="updated",
            ).exists()
        )

    def test_email_failure_preserves_finalised_status_and_retry_is_explicit(self):
        report = self.final()
        with patch(
            "django.core.mail.EmailMessage.send", return_value=0
        ), self.captureOnCommitCallbacks(execute=True):
            service.submit_report(
                self.admin, report.pk, method="email", operation_key=uuid4()
            )
        report.refresh_from_db()
        self.assertEqual(report.status, "finalised")
        self.assertEqual(report.submissions.get().status, "failed")
        with self.captureOnCommitCallbacks(execute=True):
            service.submit_report(
                self.admin, report.pk, method="email", operation_key=uuid4()
            )
        report.refresh_from_db()
        self.assertEqual(report.status, "submitted")
        self.assertEqual(len(mail.outbox), 1)

    def test_uncertain_email_delivery_is_not_retried_automatically(self):
        report = self.final()
        with patch(
            "django.core.mail.EmailMessage.send",
            side_effect=RuntimeError("connection lost"),
        ), self.captureOnCommitCallbacks(execute=True):
            service.submit_report(
                self.admin, report.pk, method="email", operation_key=uuid4()
            )
        self.assertEqual(report.submissions.get().status, "uncertain")
        with self.captureOnCommitCallbacks(execute=True):
            service.submit_report(
                self.admin, report.pk, method="email", operation_key=uuid4()
            )
        self.assertEqual(report.submissions.count(), 1)

    def test_email_retrieves_current_office_master_email(self):
        report = self.final()
        self.office.email = "updated-office@example.com"
        self.office.save()
        with self.captureOnCommitCallbacks(execute=True):
            service.submit_report(
                self.admin, report.pk, method="email", operation_key=uuid4()
            )
        self.assertEqual(mail.outbox[0].to, ["updated-office@example.com"])

    def test_each_office_email_contains_only_its_own_members(self):
        office = m.OfficeLocation.objects.create(
            district=self.district,
            name="Private second office",
            code="SAL-MAIL-Z2",
            address="Second address",
            email="second-office@example.com",
        )
        other = self.second_member(zone=office)
        reports = service.generate_reports(
            self.admin,
            self.month,
            {"offices": [self.office.pk, office.pk]},
            operation_key=uuid4(),
        )
        for report in reports:
            self.final(report)

        def attachment(report):
            return (
                "|".join(line.member_snapshot["name"] for line in report.lines.all())
            ).encode()

        with patch("members.salary_report_exports.report_pdf", side_effect=attachment):
            for report in reports:
                with self.captureOnCommitCallbacks(execute=True):
                    service.submit_report(
                        self.admin, report.pk, method="email", operation_key=uuid4()
                    )
        self.assertEqual(len(mail.outbox), 2)
        for message in mail.outbox:
            content = message.attachments[0].content
            if message.to == ["zone-one@example.com"]:
                self.assertIn(self.member.full_name.encode(), content)
                self.assertNotIn(other.full_name.encode(), content)
            else:
                self.assertEqual(message.to, ["second-office@example.com"])
                self.assertIn(other.full_name.encode(), content)
                self.assertNotIn(self.member.full_name.encode(), content)

    def test_inactive_deduction_type_stops_future_drafts_without_changing_history(self):
        report = self.final()
        service.save_deduction_type(
            self.admin,
            instance=self.typ,
            code=self.typ.code,
            name=self.typ.name,
            description="",
            is_active=False,
        )
        future = service.generate_reports(
            self.admin,
            month_date(self.month, 1),
            {"member": self.member.pk},
            operation_key=uuid4(),
        )[0]
        self.assertEqual(future.total_additional, 0)
        report.refresh_from_db()
        self.assertEqual(report.total_additional, 500)

    def test_whole_sheet_access_is_revalidated_after_ledger_reassignment(self):
        report = self.generate(self.operator)
        other = get_user_model().objects.create_user("salary-new-ledger-owner")
        other.assigned_districts.add(self.district)
        assign_member_ledgers(other, [self.member])
        self.client.force_login(self.operator)
        self.assertEqual(
            self.client.get(
                reverse("salary_deduction_report_export", args=[report.pk, "pdf"])
            ).status_code,
            404,
        )

    def test_managing_additional_deductions_requires_scope_and_effective_dates(self):
        self.operator.user_permissions.add(
            Permission.objects.get(
                content_type__app_label="members", codename="manage_salarydeductions"
            )
        )
        typ = service.save_deduction_type(
            self.operator,
            code="DATED",
            name="Dated deduction",
            description="",
            is_active=True,
        )
        with self.assertRaises(ValidationError):
            service.save_additional(
                self.operator,
                member=self.member,
                deduction_type=typ,
                amount=-1,
                frequency="recurring",
                effective_from=self.today,
                effective_to=None,
                remarks="",
                is_active=True,
            )
        with self.assertRaises(ValidationError):
            service.save_additional(
                self.operator,
                member=self.member,
                deduction_type=typ,
                amount=100,
                frequency="recurring",
                effective_from=self.today,
                effective_to=self.today - timedelta(days=1),
                remarks="",
                is_active=True,
            )

    def test_csv_and_excel_keep_text_names_from_becoming_formulas(self):
        self.member.full_name = '=HYPERLINK("example.com")'
        self.member.save(update_fields=["full_name"])
        report = self.generate()
        self.assertIn("'=HYPERLINK", report_csv(report))
        from openpyxl import load_workbook

        sheet = load_workbook(io.BytesIO(report_excel(report)), data_only=False).active
        self.assertEqual(sheet.cell(12, 4).data_type, "s")

    def test_add_only_report_user_can_generate_and_review_without_finalising(self):
        self.operator.user_permissions.set(
            Permission.objects.filter(
                content_type__app_label="members", codename="add_salarydeductionreport"
            )
        )
        report = self.generate(self.operator)
        self.client.force_login(self.operator)
        self.assertEqual(
            self.client.get(
                reverse("salary_deduction_report_detail", args=[report.pk])
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.get(reverse("salary_deduction_report_list")).status_code, 403
        )
        self.assertEqual(
            self.client.post(
                reverse("salary_deduction_report_finalise", args=[report.pk]),
                {"review_signature": report.source_signature, "reviewed": "on"},
            ).status_code,
            403,
        )

    def test_readonly_get_does_not_finalise_or_submit(self):
        report = self.generate()
        self.assertEqual(
            self.client.get(
                reverse("salary_deduction_report_finalise", args=[report.pk])
            ).status_code,
            405,
        )
        self.assertEqual(
            self.client.get(
                reverse("salary_deduction_report_submit", args=[report.pk])
            ).status_code,
            405,
        )
        report.refresh_from_db()
        self.assertEqual(report.status, "draft")

    def test_finalised_one_time_instruction_cannot_be_reused_by_editing_its_date(self):
        typ = service.save_deduction_type(
            self.admin,
            code="FINAL-ONCE",
            name="Final one-time deduction",
            description="",
            is_active=True,
        )
        deduction = service.save_additional(
            self.admin,
            member=self.member,
            deduction_type=typ,
            amount=300,
            frequency="one_time",
            effective_from=self.today,
            effective_to=None,
            remarks="",
            is_active=True,
        )
        self.final()
        with self.assertRaises(ValidationError):
            service.save_additional(
                self.admin,
                instance=deduction,
                member=self.member,
                deduction_type=typ,
                amount=300,
                frequency="one_time",
                effective_from=month_date(self.today, 1),
                effective_to=None,
                remarks="",
                is_active=True,
            )


from django.test import TransactionTestCase


class SalaryReportConcurrencyTests(TransactionTestCase):
    def setUp(self):
        SalaryReportTests.setUpTestData.__func__(type(self))

    def test_competing_finalisations_claim_each_member_and_instalment_once(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from django.db import close_old_connections, connections

        reports = [
            service.generate_reports(
                self.admin,
                self.month,
                {"member": self.member.pk},
                operation_key=uuid4(),
            )[0]
            for _ in range(2)
        ]
        ready = Barrier(2)

        def worker(report):
            close_old_connections()
            try:
                actor = get_user_model().objects.get(pk=self.admin.pk)
                ready.wait(timeout=10)
                try:
                    service.finalise_report(actor, report.pk, report.source_signature)
                except ValidationError:
                    return "stale"
                return "finalised"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            result = list(pool.map(worker, reports))
        self.assertCountEqual(result, ["finalised", "stale"])
        self.assertEqual(
            SalaryDeductionReportLine.objects.filter(
                member=self.member, is_finalised=True
            ).count(),
            1,
        )
        self.assertEqual(SalaryLoanInstruction.objects.count(), 1)
        self.loan.refresh_from_db()
        self.assertEqual(self.loan.outstanding_total, 336000)


class SalaryReportPaginationTests(TestCase):
    def test_a4_multipage_sheet_repeats_headers_and_page_numbers(self):
        import shutil, subprocess, tempfile
        from pathlib import Path
        from types import SimpleNamespace
        from django.utils import timezone

        if not shutil.which("pdftotext"):
            self.skipTest("PDF text validation requires pdftotext.")
        lines = [
            SimpleNamespace(
                member_snapshot=dict(
                    department="Department",
                    computer_no=str(10000 + i),
                    name=f"PAYROLL-MEMBER-{i:03d}",
                ),
                total=Decimal("100.00"),
            )
            for i in range(120)
        ]
        report = SimpleNamespace(
            pk=1,
            reference="SD-PAGINATION-TEST",
            month=date(2026, 12, 1),
            status="finalised",
            office_snapshot=dict(name="Test Education Office", address="Test address"),
            generated_at=timezone.now(),
            grand_total=Decimal("12000"),
            total_members=120,
            prepared_by="Preparer",
            checked_by="Checker",
            authorised_by="Authoriser",
            lines=SimpleNamespace(all=lambda: lines),
        )
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "report.pdf"
            path.write_bytes(report_pdf(report))
            text = subprocess.run(
                ["pdftotext", "-layout", str(path), "-"],
                check=True,
                capture_output=True,
                text=True,
            ).stdout
        pages = [part for part in text.split("\f") if part.strip()]
        self.assertGreater(len(pages), 1)
        for number, page in enumerate(pages, 1):
            self.assertIn(f"Page {number} of {len(pages)}", page)
            if "PAYROLL-MEMBER-" in page:
                self.assertIn("Computer", page)
                self.assertIn("Deduction", page)
        self.assertEqual(text.count("Grand Total"), 1)
