"""Workflow levels are retired; ordinary authorized writes apply immediately."""

from decimal import Decimal
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import PermissionDenied
from django.test import TestCase, override_settings
from django.urls import reverse
from . import models as m
from .approval_services import decide


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class ImmediateActivityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from .test_member_transfers import MemberTransferTests

        MemberTransferTests.setUpTestData.__func__(cls)
        cls.requester = get_user_model().objects.create_user(
            "approval-requester", password="test-only-pass"
        )
        cls.requester.assigned_districts.add(
            *(office.district for office in cls.offices)
        )
        cls.requester.user_permissions.set(
            Permission.objects.filter(content_type__app_label="members")
        )
        from .test_support import assign_member_ledgers

        assign_member_ledgers(cls.requester, [cls.member])
        cls.requester.ledger_profile.zonal_offices.add(*cls.offices)
        cls.first = get_user_model().objects.create_user(
            "first-approver", password="test-only-pass", first_name="First Approver"
        )
        cls.second = get_user_model().objects.create_user(
            "second-approver", password="test-only-pass", first_name="Second Approver"
        )
        cls.outsider = get_user_model().objects.create_user("outside-approver")

    def setUp(self):
        self.client.force_login(self.requester)

    def hierarchy(
        self, module="paymenttransaction", action="change", *, rejection=True
    ):
        policy = m.ApprovalHierarchy.objects.create(
            name=f"Two levels for {module}", module=module, action=action
        )
        for position, user in enumerate((self.first, self.second), 1):
            level = m.ApprovalLevel.objects.create(
                hierarchy=policy,
                position=position,
                name=f"Review {position}",
                allow_rejection=rejection,
            )
            level.approvers.add(user)
        return policy

    def entry_payload(self):
        return {
            "member": self.member.pk,
            "payment_type": self.payment_type.pk,
            "transaction_date": self.today.isoformat(),
            "credit": "50.00",
            "debit": "0",
            "reference": "PENDING-APPROVAL",
            "description": "Reviewed deposit",
        }

    def test_edit_ignores_global_and_specific_legacy_levels(self):
        self.hierarchy(module="all_modules")
        self.hierarchy()
        response = self.client.post(
            reverse("payment_transaction_edit", args=[self.old_entry.pk]),
            self.entry_payload(),
        )
        self.assertEqual(response.status_code, 302)
        self.old_entry.refresh_from_db()
        self.assertEqual(self.old_entry.credit, Decimal("50"))
        self.assertFalse(m.ApprovalRequest.objects.exists())

    def test_creates_post_immediately_and_financial_deletion_stays_disabled(self):
        self.hierarchy(module="all_modules")
        response = self.client.post(
            reverse("payment_transaction_create"), self.entry_payload()
        )
        self.assertEqual(response.status_code, 302)
        entry = m.PaymentTransaction.objects.get(reference="PENDING-APPROVAL")
        self.assertEqual(
            self.client.post(
                reverse("payment_transaction_delete", args=[entry.pk])
            ).status_code,
            403,
        )
        self.assertFalse(m.ApprovalRequest.objects.exists())

    def test_invalid_form_and_missing_permission_cannot_write(self):
        self.hierarchy()
        payload = self.entry_payload()
        payload["credit"] = "-1"
        self.assertEqual(
            self.client.post(
                reverse("payment_transaction_create"), payload
            ).status_code,
            200,
        )
        self.requester.user_permissions.clear()
        self.assertEqual(
            self.client.post(
                reverse("payment_transaction_edit", args=[self.old_entry.pk]),
                self.entry_payload(),
            ).status_code,
            403,
        )
        self.old_entry.refresh_from_db()
        self.assertEqual(self.old_entry.credit, Decimal("200"))
        self.assertFalse(m.ApprovalRequest.objects.exists())

    def test_member_transfer_applies_immediately_with_existing_policy(self):
        from .test_member_transfers import MemberTransferTests

        self.hierarchy(module="membertransfer", action="add")
        response = self.client.post(
            reverse("member_transfer_create"), MemberTransferTests.payload(self)
        )
        self.assertEqual(response.status_code, 302)
        self.member.refresh_from_db()
        self.assertEqual(self.member.office_location_id, self.offices[1].pk)
        self.assertEqual(m.MemberTransfer.objects.count(), 1)
        self.assertFalse(m.ApprovalRequest.objects.exists())

    def test_child_entries_and_payment_plans_apply_immediately(self):
        self.hierarchy(module="childdeposit")
        response = self.client.post(
            reverse("child_entry_edit", args=[self.old_child_entry.pk]),
            {
                "transaction_date": self.today.isoformat(),
                "credit": "10",
                "debit": "0",
                "reference": "DIRECT-CHILD",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.old_child_entry.refresh_from_db()
        self.assertEqual(self.old_child_entry.credit, Decimal("10"))
        self.hierarchy(module="paymentplan")
        response = self.client.post(
            reverse("payment_plan_edit", args=[self.plan.pk]),
            {
                "agreement_date": "2025-01-01",
                f"amount_{self.payment_type.pk}": "75",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            self.plan.amounts.get(payment_type=self.payment_type).amount, Decimal("75")
        )
        self.assertFalse(m.ApprovalRequest.objects.exists())

    def test_retirement_applies_immediately_and_blocks_later_financial_changes(self):
        self.hierarchy(module="member")
        response = self.client.post(
            reverse("member_retire", args=[self.member.pk]),
            {"retirement_date": self.today.isoformat()},
        )
        self.assertEqual(response.status_code, 302)
        self.member.refresh_from_db()
        self.assertEqual(self.member.status, "retired")
        self.hierarchy(module="openingbalance")
        opening = self.member.opening_balance
        response = self.client.post(
            reverse("opening_balance_edit", args=[opening.pk]),
            {
                "balance_date": "2025-01-01",
                f"amount_{self.payment_type.pk}": "1500",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Only Active Members")
        self.assertNotEqual(
            opening.amounts.get(payment_type=self.payment_type).amount, Decimal("1500")
        )
        self.assertFalse(m.ApprovalRequest.objects.exists())

    def test_configuration_and_historical_decisions_are_retired(self):
        self.client.force_login(self.actor)
        for name in ("approval_hierarchy_list", "approval_hierarchy_create"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 410)
            self.assertEqual(self.client.post(reverse(name), {}).status_code, 410)
        with self.assertRaises(PermissionDenied):
            decide(self.actor, 99999, "approve", "Legacy approvals cannot execute")
        response = self.client.get(reverse("dashboard"))
        self.assertNotContains(response, "Approval hierarchies")
