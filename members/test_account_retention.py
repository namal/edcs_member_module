from datetime import date
from uuid import uuid4

from django.apps import apps
from django.contrib import admin
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models.deletion import ProtectedError
from django.test import TestCase
from django.urls import reverse

from . import models as m, loan_services, salary_report_services
from .account_retention import DISABLE_ONLY_MODELS
from .access_forms import workspace_permissions
from .contribution_services import member_loan_accounts
from .loan_finance import finance_data
from .permissions import has_module_permission
from .test_loan_department import LoanDepartmentTests


class AccountRetentionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        LoanDepartmentTests.setUpTestData.__func__(cls)
        cls.loan = LoanDepartmentTests.record(cls)
        cls.account_type = m.AccountType.objects.create(name="Retained unused category")
        cls.subaccount = m.PaymentType.objects.create(
            account_type=cls.types["Special Deposit"].account_type,
            name="Retained unused subaccount",
        )
        cls.template = m.PaymentPlanTemplate.objects.create(name="Retained template")
        cls.child = m.Child.objects.create(
            member=cls.member, name="Retained child", date_of_birth=date(2015, 1, 1)
        )
        cls.child_type = m.ChildDepositType.objects.create(name="Retained child type")
        cls.deposit = m.ChildDeposit.objects.create(
            child=cls.child,
            deposit_type=m.ChildDepositType.objects.exclude(
                pk=cls.child_type.pk
            ).first(),
            opened_on=cls.today,
        )
        cls.policy = m.FixDepositPolicy.objects.create(
            name="Retained policy", payment_type=cls.subaccount
        )
        cls.fixed_account = m.FixDepositAccount.objects.create(
            member=cls.member,
            policy=m.FixDepositPolicy.objects.exclude(pk=cls.policy.pk).first(),
            cycle_started_on=cls.today,
        )
        cls.unused_product = m.LoanMaster.objects.create(
            code="RETAIN", name="Retained unused loan", interest_rate=8
        )

    def setUp(self):
        self.client.force_login(self.admin)

    def records(self):
        return [
            self.account_type,
            self.subaccount,
            self.template,
            self.child,
            self.child_type,
            self.deposit,
            self.policy,
            self.fixed_account,
            self.unused_product,
            self.loan,
        ]

    def test_account_records_cannot_be_deleted_individually_or_in_bulk(self):
        self.assertEqual(
            {type(record).__name__ for record in self.records()},
            set(DISABLE_ONLY_MODELS),
        )
        for record in self.records():
            for bulk in (False, True):
                with self.subTest(model=type(record).__name__, bulk=bulk):
                    pk = record.pk
                    with self.assertRaises(ProtectedError), transaction.atomic():
                        if bulk:
                            type(record).objects.filter(pk=pk).delete()
                        else:
                            record.delete()
                    self.assertTrue(type(record).objects.filter(pk=pk).exists())

    def test_delete_permissions_and_advanced_admin_actions_are_unavailable(self):
        catalog = set(workspace_permissions().values_list("codename", flat=True))
        for name in DISABLE_ONLY_MODELS:
            model = apps.get_model("members", name)
            with self.subTest(model=name):
                self.assertFalse(has_module_permission(self.admin, model, "delete"))
                self.assertNotIn(f"delete_{model._meta.model_name}", catalog)
                self.assertFalse(
                    admin.site._registry[model].has_delete_permission(None)
                )

    def test_legacy_delete_urls_deny_get_and_post_even_for_superusers(self):
        for route, record in [
            ("account_type_delete", self.account_type),
            ("payment_type_delete", self.subaccount),
            ("payment_plan_template_delete", self.template),
            ("child_delete", self.child),
            ("child_deposit_type_delete", self.child_type),
            ("child_deposit_delete", self.deposit),
            ("fix_deposit_policy_delete", self.policy),
            ("fix_deposit_delete", self.fixed_account),
        ]:
            for method in ("get", "post"):
                with self.subTest(route=route, method=method):
                    response = getattr(self.client, method)(
                        reverse(route, args=[record.pk])
                    )
                    self.assertEqual(response.status_code, 403)
                    self.assertTrue(type(record).objects.filter(pk=record.pk).exists())

    def test_disabling_configuration_preserves_identity_and_can_be_reversed(self):
        for record in self.records():
            if isinstance(record, m.LoanAccount):
                continue
            with self.subTest(model=type(record).__name__):
                pk = record.pk
                record.is_active = False
                record.save()
                record.refresh_from_db()
                self.assertFalse(record.is_active)
                record.is_active = True
                record.save()
                record.refresh_from_db()
                self.assertTrue(record.is_active)
                self.assertEqual(record.pk, pk)

    def test_disabling_and_enabling_a_loan_preserves_debt_and_history(self):
        loan = self.loan
        before = (
            loan.status,
            loan.outstanding_total,
            loan.instalments.count(),
            loan.postings.count(),
        )
        url = reverse("loan_action", args=[loan.pk])
        response = self.client.post(
            url, {"action": "disable", "reason": "Temporarily disabled"}
        )
        self.assertRedirects(response, reverse("loan_account_detail", args=[loan.pk]))
        loan.refresh_from_db()
        self.assertFalse(loan.is_active)
        self.assertEqual(
            (
                loan.status,
                loan.outstanding_total,
                loan.instalments.count(),
                loan.postings.count(),
            ),
            before,
        )
        self.assertTrue(loan.decisions.filter(action="disable").exists())
        self.assertContains(
            self.client.get(reverse("loan_account_detail", args=[loan.pk])),
            "Enable account",
        )
        with self.assertRaises(ValidationError):
            loan_services.preview_repayment(
                self.admin, loan.pk, amount=100, received_on=self.today
            )
        self.assertFalse(member_loan_accounts(self.admin, self.member).exists())
        self.assertNotContains(
            self.client.get(reverse("loan_repayment_create")), loan.account_number
        )
        self.assertEqual(
            finance_data(self.admin, self.month)["members"][0][
                "monthly_loan_repayments"
            ],
            0,
        )
        batch = loan_services.generate_deductions(
            self.admin, self.month, self.member.office_location
        )
        self.assertFalse(batch.lines.exists())
        reports = salary_report_services.generate_reports(
            self.admin,
            self.month,
            {"offices": [self.member.office_location_id]},
            operation_key=uuid4(),
        )
        self.assertEqual(reports[0].total_loans, 0)
        self.client.post(url, {"action": "enable", "reason": "Enabled again"})
        loan.refresh_from_db()
        self.assertTrue(loan.is_active)
        self.assertEqual(
            (
                loan.status,
                loan.outstanding_total,
                loan.instalments.count(),
                loan.postings.count(),
            ),
            before,
        )
        self.assertTrue(
            member_loan_accounts(self.admin, self.member).filter(pk=loan.pk).exists()
        )
        self.assertTrue(loan.decisions.filter(action="enable").exists())

    def test_a_draft_loan_can_be_disabled_and_enabled_without_approval(self):
        loan = loan_services.create_loan(
            self.admin,
            member=self.member,
            product=self.unused_product,
            amount=12000,
            period_months=12,
            first_repayment_date=self.today,
        )
        loan_services.set_loan_active(self.admin, loan.pk, False, "Pause draft")
        with self.assertRaises(ValidationError):
            loan_services.submit_loan(self.admin, loan.pk)
        loan = loan_services.set_loan_active(
            self.admin, loan.pk, True, "Continue draft"
        )
        self.assertEqual(loan.status, "draft")
        self.assertIsNone(loan.approval_date)

    def test_changing_loan_availability_requires_edit_permission_and_a_reason(self):
        with self.assertRaises(PermissionDenied):
            loan_services.set_loan_active(
                self.operator, self.loan.pk, False, "Unauthorized"
            )
        with self.assertRaises(ValidationError):
            loan_services.set_loan_active(self.admin, self.loan.pk, False, "")
        self.client.post(
            reverse("loan_action", args=[self.loan.pk]), {"action": "disable"}
        )
        self.loan.refresh_from_db()
        self.assertTrue(self.loan.is_active)
