"""Loan permissions are intersected with current zone and ledger assignments."""

from datetime import date
from uuid import uuid4
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import PermissionDenied
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from . import models as m
from . import loan_services as service
from .loan_access import loan_members, loan_zonal_offices, deduction_batches
from .loan_calculations import month_date
from .test_support import legacy_member, assign_member_ledgers


class LoanRecordAccessTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.today = timezone.localdate()
        cls.admin = get_user_model().objects.create_superuser("loan-scope-admin")
        cls.owner = get_user_model().objects.create_user("loan-scope-owner")
        cls.other = get_user_model().objects.create_user("loan-scope-other")
        cls.district = m.District.objects.get(code="COL")
        for user in (cls.owner, cls.other):
            user.assigned_districts.add(cls.district)
            user.user_permissions.set(
                Permission.objects.filter(
                    content_type__app_label="members",
                    codename__in=[
                        "view_loanaccount",
                        "view_loanrepayment",
                        "view_loandeductionbatch",
                        "add_loandeductionbatch",
                        "add_loanrepayment",
                        "add_loanaccount",
                        "view_loanmigrationbatch",
                    ],
                )
            )
        cls.zone = m.OfficeLocation.objects.create(
            district=cls.district, code="LS-Z1", name="Loan assigned zone"
        )
        cls.other_zone = m.OfficeLocation.objects.create(
            district=cls.district, code="LS-Z2", name="Loan unassigned zone"
        )
        cls.product = m.LoanMaster.objects.create(
            code="LS-P",
            name="Scoped loan product",
            amount=12000,
            period_months=12,
            interest_rate=0,
        )
        cls.rows = []
        # Same-zone different ledgers, and an owned ledger outside the assigned zone.
        for number, (zone, user) in enumerate(
            [(cls.zone, cls.owner), (cls.zone, cls.other), (cls.other_zone, cls.owner)],
            1,
        ):
            school = m.School.objects.create(
                district=cls.district,
                zonal_office=zone,
                code=f"LS-D{number}",
                name=f"Loan department {number}",
            )
            master = m.Lager.objects.create(
                zonal_office=zone, code=f"LS-L{number}", name=f"Loan ledger {number}"
            )
            member = legacy_member(
                district=cls.district,
                office_location=zone,
                school=school,
                lager=master,
                member_no=f"LS-M{number}",
                full_name=f"Loan scope private member {number}",
                nic_no=f"1990123456{number}0",
                salary=1000,
                office_address="Office",
                private_address="Home",
                phone_mobile="0771234567",
                gender="female",
                admit_date=date(2020, 1, 1),
            )
            assign_member_ledgers(user, [member])
            loan = service.create_loan(
                cls.admin,
                member=member,
                product=cls.product,
                amount=12000,
                period_months=12,
                first_repayment_date=cls.today,
            )
            service.submit_loan(cls.admin, loan.pk)
            service.approve_loan(cls.admin, loan.pk, cls.today)
            service.disburse_loan(
                cls.admin,
                loan.pk,
                cls.today,
                operation_key=uuid4(),
                reference=f"PRIVATE-LOAN-{number}",
            )
            cls.rows.append((member, master, loan))
        # Retain master ownership, revoke just the second-zone assignment.
        cls.owner.ledger_profile.zonal_offices.remove(cls.other_zone)
        cls.batch = service.generate_deductions(cls.admin, cls.today, cls.zone)

    def setUp(self):
        self.client.force_login(self.owner)

    def test_list_and_detail_require_both_current_zone_and_ledger(self):
        response = self.client.get(reverse("loan_account_list"))
        self.assertContains(response, self.rows[0][2].reference)
        for member, master, loan in self.rows[1:]:
            self.assertNotContains(response, member.full_name)
            self.assertNotContains(response, loan.reference)
            self.assertEqual(
                self.client.get(
                    reverse("loan_account_detail", args=[loan.pk])
                ).status_code,
                404,
            )
        self.assertEqual(
            set(service.visible_loans(self.owner).values_list("pk", flat=True)),
            {self.rows[0][2].pk},
        )

    def test_receipts_and_exports_never_include_other_ledgers(self):
        response = self.client.get(reverse("loan_repayment_list"))
        self.assertContains(response, "PRIVATE-LOAN-1")
        self.assertNotContains(response, "PRIVATE-LOAN-2")
        self.assertNotContains(response, "PRIVATE-LOAN-3")
        for export in ("csv", "details"):
            response = self.client.get(
                reverse("loan_deduction_detail", args=[self.batch.pk]),
                {"export": export},
            )
            self.assertContains(response, self.rows[0][0].full_name)
            self.assertNotContains(response, self.rows[1][0].full_name)

    def test_tampered_filters_and_posted_loan_ids_do_not_bypass_scope(self):
        response = self.client.get(
            reverse("loan_account_list"), {"zonal_office": self.other_zone.pk}
        )
        self.assertNotContains(response, self.rows[2][2].reference)
        before = m.LoanRepayment.objects.count()
        response = self.client.post(
            reverse("loan_action", args=[self.rows[1][2].pk]),
            dict(
                action="repay",
                amount=1000,
                day=self.today,
                operation_key=uuid4(),
                confirmed="on",
            ),
        )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(m.LoanRepayment.objects.count(), before)

    def test_module_permission_is_required_even_with_correct_assignments(self):
        self.owner.user_permissions.clear()
        for route, args in [
            ("loan_account_list", []),
            ("loan_account_detail", [self.rows[0][2].pk]),
            ("loan_repayment_list", []),
            ("loan_deduction_detail", [self.batch.pk]),
        ]:
            with self.subTest(route=route):
                self.assertEqual(
                    self.client.get(reverse(route, args=args)).status_code, 403
                )

    def test_post_endpoint_checks_permissions_before_parsing_or_revealing_records(self):
        self.owner.user_permissions.clear()
        for payload in (
            {},
            {
                "action": "repay",
                "amount": "1000",
                "day": str(self.today),
                "confirmed": "on",
                "operation_key": str(uuid4()),
            },
        ):
            response = self.client.post(
                reverse("loan_action", args=[self.rows[0][2].pk]), payload
            )
            self.assertEqual(response.status_code, 403)

    def test_role_permissions_apply_with_the_same_record_scope(self):
        role = Group.objects.create(name="Scoped loan reviewers")
        role.permissions.add(
            Permission.objects.get(
                content_type__app_label="members", codename="view_loanaccount"
            )
        )
        self.owner.user_permissions.clear()
        self.owner.groups.add(role)
        response = self.client.get(reverse("loan_account_list"))
        self.assertContains(response, self.rows[0][2].reference)
        self.assertNotContains(response, self.rows[1][2].reference)

    def test_revoking_ledger_or_zone_access_removes_loan_visibility(self):
        self.owner.ledger_profile.zonal_offices.clear()
        self.assertFalse(service.visible_loans(self.owner).exists())
        self.assertFalse(loan_zonal_offices(self.owner).exists())
        self.assertEqual(
            self.client.get(
                reverse("loan_account_detail", args=[self.rows[0][2].pk])
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(
                reverse("loan_deduction_detail", args=[self.batch.pk])
            ).status_code,
            404,
        )

    def test_an_assigned_zone_alone_does_not_grant_a_ledger(self):
        m.Lager.objects.filter(pk=self.rows[0][1].pk).update(
            maintenance_officer=self.other
        )
        self.assertFalse(service.visible_loans(self.owner).exists())
        self.assertFalse(loan_zonal_offices(self.owner).exists())

    def test_unassigned_applicant_exception_is_not_used_for_old_loan_records(self):
        member = self.rows[0][0]
        # An inconsistent historical import must not inherit registration access.
        # Normal application services correctly prohibit this lifecycle reversal.
        from django.db import connection

        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE members_member SET lager_id=NULL, member_admitted_date=NULL, status=%s WHERE id=%s",
                ["applicant", member.pk],
            )
        from .permissions import accessible_members

        self.assertTrue(accessible_members(self.owner).filter(pk=member.pk).exists())
        self.assertFalse(loan_members(self.owner).filter(pk=member.pk).exists())
        from .audit_views import visible_logs

        self.assertFalse(
            visible_logs(self.owner)
            .filter(module="loanaccount", member_pk=member.pk)
            .exists()
        )
        self.assertEqual(
            self.client.get(
                reverse("loan_account_detail", args=[self.rows[0][2].pk])
            ).status_code,
            404,
        )

    def test_other_ledgers_batches_are_not_listed_in_the_same_zone(self):
        # A batch whose lines belong exclusively to another ledger must disappear.
        with service.writing(self.admin):
            batch = m.LoanDeductionBatch.objects.create(
                month=month_date(self.today.replace(day=1), -1),
                zonal_office=self.zone,
                generated_by=self.other,
            )
            row = self.rows[1][2].instalments.order_by("number")[1]
            m.LoanDeductionLine.objects.create(
                batch=batch,
                instalment=row,
                principal=row.principal,
                interest=row.interest,
                payroll_snapshot={},
            )
        self.assertFalse(deduction_batches(self.owner).filter(pk=batch.pk).exists())
        self.assertEqual(
            self.client.get(
                reverse("loan_deduction_detail", args=[batch.pk])
            ).status_code,
            404,
        )

    def test_assigned_zone_without_ledger_cannot_generate_a_batch(self):
        with self.assertRaises(PermissionDenied):
            service.generate_deductions(self.owner, self.today, self.other_zone)
        from .loan_forms import DeductionForm, LoanAccountForm

        form = DeductionForm(actor=self.owner)
        self.assertEqual(
            set(form.fields["zonal_office"].queryset.values_list("pk", flat=True)),
            {self.zone.pk},
        )
        form = LoanAccountForm(actor=self.owner)
        self.assertEqual(
            set(form.fields["member"].queryset.values_list("pk", flat=True)),
            {self.rows[0][0].pk},
        )

    def test_multiple_assigned_zones_include_only_owned_ledgers(self):
        self.owner.ledger_profile.zonal_offices.add(self.other_zone)
        self.assertEqual(
            set(service.visible_loans(self.owner).values_list("pk", flat=True)),
            {self.rows[0][2].pk, self.rows[2][2].pk},
        )

    def test_financial_audit_uses_the_same_loan_ledger_scope(self):
        from .audit_views import visible_logs

        self.owner.user_permissions.add(
            Permission.objects.get(
                content_type__app_label="members", codename="view_auditlog"
            )
        )
        logs = visible_logs(self.owner).filter(module="loanaccount")
        self.assertTrue(logs.filter(member_pk=self.rows[0][0].pk).exists())
        self.assertFalse(logs.filter(member_pk=self.rows[1][0].pk).exists())
        self.assertFalse(logs.filter(member_pk=self.rows[2][0].pk).exists())

    def test_administrator_retains_all_loan_records(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("loan_account_list"))
        for member, master, loan in self.rows:
            self.assertContains(response, loan.reference)
