from datetime import date
from decimal import Decimal

from django.apps import apps
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models.deletion import ProtectedError
from django.test import TestCase
from django.urls import reverse

from .test_support import legacy_member
from . import models as m
from .account_services import assign_template
from .deposit_interest import interest_report, post_interest_year, save_interest_year
from .forms import MemberForm
from .ledger_tracking import ledger_actor
from .member_identity import nic_identity
from .payment_forms import PaymentTypeForm
from .test_contributions import setup_records


class AccountRequirementTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        setup_records(cls)
        cls.member.title = "Ms."
        cls.member.date_of_birth = date(1990, 1, 1)
        cls.member.computer_no = "AC-COMPUTER"
        cls.member.save()
        values = {
            field.name: getattr(cls.member, field.attname)
            for field in m.Member._meta.concrete_fields
            if not field.primary_key and not field.is_relation and field.editable
        }
        values.update(
            member_no="ALLOC-002", computer_no="AC-COMPUTER-2", nic_no="199056712345"
        )
        cls.second = legacy_member(
            district=cls.member.district,
            office_location=cls.member.office_location,
            lager=cls.member.lager,
            school=cls.member.school,
            **values,
        )
        cls.template = m.PaymentPlanTemplate.objects.create(
            name="Account requirement template", description="Monthly deductions"
        )
        cls.account = cls.types["Special Deposit"]
        m.PaymentPlanTemplateAmount.objects.create(
            template=cls.template, payment_type=cls.account, amount="125", is_fixed=True
        )

    def setUp(self):
        self.client.force_login(self.admin)

    def assign(self, **overrides):
        data = dict(
            actor=self.admin,
            members=m.Member.objects.filter(pk__in=[self.member.pk, self.second.pk]),
            template=self.template,
            agreement_date=date(2026, 1, 1),
        )
        data.update(overrides)
        token = ledger_actor.set(data["actor"])
        try:
            return assign_template(**data)
        finally:
            ledger_actor.reset(token)

    def test_payable_checkbox_creates_parent_and_branch_pairs_only_once(self):
        parent = m.AccountType.objects.create(
            name="Fix account", create_interest_payable=True
        )
        self.assertEqual(
            parent.interest_payable_account.name, "Fix Interest Payable account"
        )
        child = m.SubAccount.objects.create(
            account_type=parent, branch=self.district, name="Fixed deposit"
        )
        payable = child.interest_payable_sub_account
        self.assertEqual(payable.branch, self.district)
        self.assertEqual(payable.account_type.payable_for, parent)
        parent.save()
        child.save()
        self.assertEqual(parent.interest_payable_account.sub_accounts.count(), 1)
        parent.create_interest_payable = False
        parent.save()
        parent.create_interest_payable = True
        parent.save()
        self.assertEqual(parent.interest_payable_account.sub_accounts.count(), 1)

    def test_payable_name_collision_is_reported_before_saving(self):
        m.AccountType.objects.create(
            name="Collision Interest Payable account", kind=m.AccountType.Kind.OTHER
        )
        with self.assertRaises(ValidationError):
            m.AccountType.objects.create(name="Collision", create_interest_payable=True)
        self.assertFalse(m.AccountType.objects.filter(name="Collision").exists())

    def test_enabling_payable_later_pairs_existing_subaccounts(self):
        parent = self.account.account_type
        parent.create_interest_payable = True
        parent.save()
        self.account.refresh_from_db()
        self.assertIsNotNone(self.account.interest_payable_sub_account_id)

    def test_new_subaccount_requires_parent_and_defaults_to_all_branches(self):
        form = PaymentTypeForm(
            {"name": "Missing hierarchy", "sort_order": 0}, user=self.admin
        )
        self.assertFalse(form.is_valid())
        self.assertIn("account_type", form.errors)
        self.assertNotIn("branch", form.errors)
        self.assertTrue(form.fields["branch"].disabled)
        self.assertTrue(form.fields["branch"].widget.is_hidden)
        form = PaymentTypeForm(
            {
                "account_type": self.account.account_type_id,
                "name": "Shared subaccount",
                "sort_order": 0,
                "branch": self.district.pk,
            },
            user=self.admin,
        )
        self.assertTrue(form.is_valid(), form.errors)
        shared = form.save()
        self.assertIsNone(shared.branch_id)
        response = self.client.get(reverse("payment_type_create"))
        self.assertContains(response, "Legacy / all branches")
        self.assertNotContains(response, '<select name="branch"')

    def test_duplicate_shared_subaccounts_are_rejected_by_the_form(self):
        form = PaymentTypeForm(
            {
                "account_type": self.account.account_type_id,
                "name": self.account.name,
                "sort_order": 0,
            },
            user=self.admin,
        )
        self.assertFalse(form.is_valid())

    def test_new_shared_deposit_creates_a_shared_payable_subaccount(self):
        parent = m.AccountType.objects.create(
            name="Shared deposit family", create_interest_payable=True
        )
        form = PaymentTypeForm(
            {"account_type": parent.pk, "name": "Shared main deposit", "sort_order": 0},
            user=self.admin,
        )
        self.assertTrue(form.is_valid(), form.errors)
        account = form.save()
        self.assertIsNone(account.branch_id)
        self.assertIsNone(account.interest_payable_sub_account.branch_id)

    def test_same_subaccount_name_in_different_branches_is_supported(self):
        other = m.District.objects.get(code="KAN")
        for branch in [self.district, other]:
            m.SubAccount.objects.create(
                account_type=self.account.account_type,
                branch=branch,
                name="Branch deposit",
            )
        self.assertEqual(m.SubAccount.objects.filter(name="Branch deposit").count(), 2)

    def test_branch_transaction_rejected_for_different_member_branch(self):
        account = m.SubAccount.objects.create(
            account_type=self.account.account_type,
            branch=m.District.objects.get(code="KAN"),
            name="Other branch",
        )
        entry = m.PaymentTransaction(
            member=self.member, payment_type=account, credit="100"
        )
        with self.assertRaises(ValidationError):
            entry.full_clean()

    def test_bulk_assignment_copies_fixed_amounts_and_skips_saved_plan(self):
        self.assertEqual(self.assign(), (1, 0, 1))
        plan = m.PaymentPlan.objects.get(member=self.second)
        item = plan.amounts.get(payment_type=self.account)
        self.assertEqual(item.amount, Decimal("125"))
        self.assertTrue(item.is_fixed)
        self.assertEqual(plan.source_template, self.template)
        self.assertEqual(self.assign(), (0, 0, 2))
        self.assertTrue(
            m.LedgerRecord.objects.filter(
                member=self.second, source_model="members.paymentplan"
            ).exists()
        )

    def test_bulk_selection_stays_within_operator_access(self):
        data = {
            "template": self.template.pk,
            "agreement_date": "2026-01-01",
            "all_members": "on",
        }
        self.client.force_login(self.operator)
        self.assertEqual(
            self.client.post(reverse("payment_plan_bulk_assign"), data).status_code, 403
        )

    def test_bulk_failure_rolls_back_earlier_members(self):
        m.PaymentPlan.objects.filter(member=self.member).delete()
        # The first member can use the template; the second cannot.
        foreign = m.SubAccount.objects.create(
            account_type=self.account.account_type,
            branch=m.District.objects.get(code="KAN"),
            name="Foreign template item",
        )
        m.PaymentPlanTemplateAmount.objects.create(
            template=self.template, payment_type=foreign, amount="20"
        )
        with self.assertRaises(ValidationError):
            self.assign()
        self.assertFalse(
            m.PaymentPlan.objects.filter(member__in=[self.member, self.second]).exists()
        )

    def test_bulk_select_all_http_and_fixed_replacement(self):
        response = self.client.post(
            reverse("payment_plan_bulk_assign"),
            {
                "template": self.template.pk,
                "agreement_date": "2026-01-01",
                "department": self.member.school_id,
                "all_members": "on",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(m.PaymentPlan.objects.filter(member=self.second).count(), 1)
        self.assertEqual(self.assign(replace_existing=True), (0, 2, 0))
        self.assertTrue(
            m.PaymentPlanAmount.objects.get(
                plan__member=self.second, payment_type=self.account
            ).is_fixed
        )

    def test_computer_name_defaults_and_preserves_override(self):
        self.assertEqual(self.member.compare_name, self.member.short_name)
        self.member.compare_name = "Different computer name"
        self.member.save()
        self.member.full_name = "Changed Full Name"
        self.member.save()
        self.member.refresh_from_db()
        self.assertEqual(self.member.compare_name, "Different computer name")
        self.assertFalse(self.member.computer_name_matches)
        form = MemberForm(instance=self.member)
        self.assertFalse(form.fields["compare_name"].disabled)

    def test_recorded_retirement_overrides_age_sixty(self):
        self.member.pension_date = date(2045, 4, 1)
        self.member.save(update_fields=["pension_date"])
        self.member.refresh_from_db()
        self.assertEqual(self.member.expected_retirement_date, date(2050, 1, 1))
        self.assertEqual(self.member.retirement_date, date(2045, 4, 1))

    def test_nic_decodes_old_new_and_rejects_invalid_days(self):
        self.assertEqual(nic_identity("900013456V")["date_of_birth"], date(1990, 1, 1))
        identity = nic_identity("199050134567")
        self.assertEqual(identity["gender"], "female")
        self.assertEqual(identity["date_of_birth"], date(1990, 1, 1))
        for invalid in ["199000034567", "199086734567", "199006034567", "not-a-nic"]:
            with self.subTest(invalid=invalid), self.assertRaises(ValidationError):
                nic_identity(invalid)

    def test_title_master_replaces_gender_table(self):
        self.assertFalse(
            any(
                model.__name__ == "Gender"
                for model in apps.get_app_config("members").get_models()
            )
        )
        title = m.Title.objects.create(code="doctor", name="Dr.")
        self.assertIn((title.name, title.name), MemberForm().fields["title"].choices)
        self.member.title = title.name
        self.member.save()
        with transaction.atomic(), self.assertRaises(ProtectedError):
            title.delete()
        for route in [
            "title_list",
            "title_create",
            "account_type_list",
            "account_type_create",
            "department_type_list",
            "department_type_create",
            "payment_plan_bulk_assign",
        ]:
            self.assertEqual(self.client.get(reverse(route)).status_code, 200, route)

    def test_department_report_groups_members_and_exports(self):
        response = self.client.get(
            reverse("department_member_report"), {"school": self.member.school_id}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["member_count"], 2)
        self.assertEqual(list(response.context["groups"])[0]["total"], 2)
        csv = self.client.get(
            reverse("department_member_report"),
            {"school": self.member.school_id, "export": "csv"},
        )
        self.assertContains(csv, self.member.member_no)
        self.assertContains(csv, self.second.member_no)
        self.assertIn("attachment", csv["Content-Disposition"])

    def test_manual_source_cannot_be_overridden_by_post(self):
        response = self.client.post(
            reverse("payment_transaction_create"),
            {
                "member": self.second.pk,
                "payment_type": self.account.pk,
                "transaction_date": "2026-01-01",
                "credit": "100",
                "debit": "0",
                "source": "interest",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            m.PaymentTransaction.objects.get(member=self.second).source, "manual"
        )

    def test_payable_interest_keeps_principal_out_of_capitalization(self):
        parent = self.account.account_type
        parent.create_interest_payable = True
        parent.save()
        self.account.refresh_from_db()
        self.account.interest_rate = Decimal("8")
        self.account.save()
        opening = m.OpeningBalance.objects.create(
            member=self.member, balance_date=date(2025, 1, 1)
        )
        m.OpeningBalanceAmount.objects.create(
            opening_balance=opening, payment_type=self.account, amount="1000"
        )
        record = save_interest_year(
            self.member, self.account, date(2025, 1, 1), today=date(2026, 1, 1)
        )
        self.assertEqual(record.annual_interest, Decimal("80"))
        self.assertEqual(record.next_opening_balance, Decimal("1000"))
        posted = post_interest_year(record.pk, actor=self.admin, today=date(2026, 1, 1))
        self.assertIsNone(posted.ledger_transaction_id)
        self.assertEqual(posted.posted_quarters.count(), 4)
        self.assertTrue(
            all(
                q.ledger_transaction.payment_type
                == self.account.interest_payable_sub_account
                and q.ledger_transaction.source == "interest"
                for q in posted.posted_quarters.all()
            )
        )

    def test_monthly_and_loan_accounts_do_not_use_quarterly_engine(self):
        self.account.interest_frequency = "monthly"
        self.account.save()
        m.PaymentTransaction.objects.create(
            member=self.member,
            payment_type=self.account,
            credit="1000",
            transaction_date=date(2025, 1, 1),
        )
        self.assertEqual(
            interest_report(
                m.Member.objects.filter(pk=self.member.pk),
                date(2025, 1, 1),
                payment_type=self.account,
                as_of=date(2026, 1, 1),
            ),
            [],
        )
