from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError, PermissionDenied
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from . import models as m
from .board_models import BoardApproval
from .forms import MemberForm
from .lifecycle import assign_member_ledger, assignment_candidates, validated_ledgers
from .test_contributions import setup_records
from .test_support import assign_lagers


class StagedLifecycleTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        setup_records(cls, applicant=True)
        cls.master = m.Lager.objects.get(code="ALLOC-L")
        cls.operator.user_permissions.add(
            *Permission.objects.filter(
                content_type__app_label="members",
                codename__in=[
                    "add_member",
                    "view_member",
                    "view_boardapproval",
                    "record_board_approval",
                    "add_memberledger",
                    "view_memberledger",
                ],
            )
        )

    def setUp(self):
        self.client.force_login(self.operator)

    def approve(self):
        return BoardApproval.record(
            actor=self.admin,
            board_approval_date=timezone.localdate(),
            member_ids=[self.member.pk],
        )

    def test_registration_has_no_ledger_fields_or_ledger_side_effects(self):
        form = MemberForm(user=self.operator)
        for name in ("lager", "maintenance_officer", "officer_epf"):
            self.assertNotIn(name, form.fields)
        self.assertIsNone(self.member.lager_id)
        self.assertEqual(self.member.status, "applicant")
        self.assertFalse(self.member.ledgers.exists())
        self.assertFalse(self.member.active_periods.exists())
        self.assertContains(self.client.get(reverse("member_create")), "NIC number")
        self.assertEqual(
            self.client.get(
                reverse("member_detail", args=[self.member.pk])
            ).status_code,
            200,
        )

    def test_board_approval_does_not_activate_or_assign_a_ledger(self):
        batch = self.approve()
        self.member.refresh_from_db()
        self.assertEqual(self.member.status, m.Member.Status.APPROVED)
        self.assertIsNotNone(self.member.member_admitted_date)
        self.assertFalse(self.member.ledgers.exists())
        self.assertFalse(self.member.active_periods.exists())
        self.assertEqual(batch.items.get().updated_status, "approved")
        self.assertFalse(BoardApproval.eligible_members(self.admin).exists())
        self.assertIn(self.member, assignment_candidates(self.operator))
        with self.assertRaises(ValidationError):
            m.PaymentTransaction.objects.create(
                member=self.member,
                payment_type=self.types["Special Deposit"],
                transaction_date=timezone.localdate(),
                credit=Decimal("10"),
            )

    def test_ledger_assignment_activates_on_the_assigned_ledger_without_an_extra_process(
        self,
    ):
        self.approve()
        ledger = assign_member_ledger(
            self.operator, self.member.pk, self.master, ledger_number="MEM-2026-001"
        )
        self.member.refresh_from_db()
        self.assertEqual(self.member.status, "active")
        self.assertEqual(self.member.lager_id, self.master.pk)
        self.assertEqual(ledger.reference, "MEM-2026-001")
        self.assertTrue(ledger.assignment_validated)
        self.assertEqual(ledger.assigned_by, self.operator)
        self.assertIsNotNone(ledger.assigned_at)
        self.assertTrue(validated_ledgers(self.member).exists())
        self.assertEqual(self.member.active_periods.get().ledger_id, ledger.pk)
        self.assertFalse(m.MemberStatusRequest.objects.exists())
        self.assertFalse(m.ApprovalRequest.objects.exists())
        m.PaymentTransaction.objects.create(
            member=self.member,
            payment_type=self.types["Special Deposit"],
            transaction_date=timezone.localdate(),
            credit=Decimal("10"),
        )
        self.assertEqual(m.PaymentTransaction.objects.count(), 1)
        self.assertTrue(
            m.MemberAuditEvent.objects.filter(
                member_pk=self.member.pk,
                actor=self.operator,
                after__status__value="active",
            ).exists()
        )
        self.assertEqual(ledger.officer_history.get().changed_by, self.operator)
        with self.assertRaises(m.Member.DoesNotExist):
            assign_member_ledger(self.operator, self.member.pk, self.master)
        self.assertEqual(self.member.ledgers.count(), 1)

    def test_applicant_cannot_be_assigned_a_ledger_even_with_permissions(self):
        self.assertNotIn(self.member, assignment_candidates(self.operator))
        with self.assertRaises(m.Member.DoesNotExist):
            assign_member_ledger(self.operator, self.member.pk, self.master)
        with self.assertRaises(ValidationError):
            from .transfer_services import initialize_member_ledger

            initialize_member_ledger(self.member, officer=self.operator)
        self.assertFalse(m.MemberLedger.objects.exists())

    def test_ledger_assignment_http_workflow_and_no_board_date_forgery(self):
        self.assertNotContains(
            self.client.get(reverse("member_ledger_create")), self.member.full_name
        )
        self.approve()
        response = self.client.get(
            reverse("member_ledger_create"), {"member": self.member.pk}
        )
        self.assertContains(response, self.member.member_no)
        response = self.client.post(
            reverse("member_ledger_create"),
            {
                "member": self.member.pk,
                "lager": self.master.pk,
                "ledger_number": "HTTP-LEDGER",
                "reason": "Board-approved original ledger assignment",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.member.refresh_from_db()
        self.assertEqual(self.member.status, "active")
        self.assertEqual(self.member.ledgers.get().reference, "HTTP-LEDGER")

    def test_board_user_without_zonal_access_cannot_assign(self):
        user = get_user_model().objects.create_user("central-board-no-zone")
        user.user_permissions.add(
            *Permission.objects.filter(
                codename__in=[
                    "view_boardapproval",
                    "record_board_approval",
                    "add_memberledger",
                ]
            )
        )
        BoardApproval.record(
            actor=user,
            board_approval_date=timezone.localdate(),
            member_ids=[self.member.pk],
        )
        self.assertNotIn(self.member, assignment_candidates(user))
        with self.assertRaises(m.Member.DoesNotExist):
            assign_member_ledger(user, self.member.pk, self.master)
        self.assertFalse(self.member.ledgers.exists())

    def test_foreign_zonal_ledger_and_duplicate_numbers_are_rejected(self):
        self.approve()
        office = m.OfficeLocation.objects.create(
            district=self.district, name="Other zone", code="LIFE-Z2"
        )
        master = m.Lager.objects.create(
            zonal_office=office, name="Other master", code="LIFE-L2"
        )
        with self.assertRaises(ValidationError):
            assign_member_ledger(self.operator, self.member.pk, master)
        self.assertFalse(self.member.ledgers.exists())

    def test_financial_apis_require_both_stages(self):
        url = reverse("payment_transaction_balances")
        self.assertEqual(
            self.client.get(url, {"member": self.member.pk}).status_code, 403
        )
        self.approve()
        self.assertEqual(
            self.client.get(url, {"member": self.member.pk}).status_code, 403
        )
        assign_member_ledger(self.operator, self.member.pk, self.master)
        self.assertEqual(
            self.client.get(url, {"member": self.member.pk}).status_code, 200
        )

    def test_zonal_assignment_user_does_not_need_to_own_the_ledger_master(self):
        self.approve()
        clerk = get_user_model().objects.create_user("zonal-assignment-clerk")
        clerk.assigned_districts.add(self.district)
        profile = m.LedgerOfficerProfile.objects.create(user=clerk)
        profile.zonal_offices.add(self.member.office_location)
        clerk.user_permissions.add(
            *Permission.objects.filter(
                codename__in=["add_memberledger", "view_memberledger"]
            )
        )
        self.client.force_login(clerk)
        self.assertContains(
            self.client.get(reverse("member_ledger_list")), self.member.full_name
        )
        ledger = assign_member_ledger(clerk, self.member.pk, self.master)
        self.assertTrue(ledger.assignment_validated)
        self.assertEqual(ledger.assigned_by, clerk)
        self.assertEqual(ledger.maintenance_officer, self.operator)
        from .permissions import accessible_members

        self.assertNotIn(self.member, accessible_members(clerk))

    def test_querysets_cannot_assign_ledgers_before_board_approval(self):
        with self.assertRaises(ValidationError):
            m.Member.objects.filter(pk=self.member.pk).update(lager=self.master)
        self.member.refresh_from_db()
        self.assertIsNone(self.member.lager_id)
        self.member.lager = self.master
        with self.assertRaises(ValidationError):
            m.Member.objects.bulk_update([self.member], ["lager"])

    def test_duplicate_ledger_numbers_and_unsafe_number_characters_are_rejected(self):
        self.approve()
        assign_member_ledger(
            self.operator, self.member.pk, self.master, ledger_number="LIFE-UNIQUE"
        )
        second = m.Member.objects.create(
            district=self.district,
            office_location=self.member.office_location,
            school=self.member.school,
            member_no="LIFE-SECOND",
            nic_no="199012345679",
            full_name="Second lifecycle applicant",
        )
        BoardApproval.record(
            actor=self.admin,
            board_approval_date=timezone.localdate(),
            member_ids=[second.pk],
        )
        with self.assertRaises(ValidationError):
            assign_member_ledger(
                self.operator, second.pk, self.master, ledger_number="LIFE-UNIQUE"
            )
        response = self.client.post(
            reverse("member_ledger_create"),
            {
                "member": second.pk,
                "lager": self.master.pk,
                "ledger_number": "bad\nnumber",
                "reason": "Initial assignment",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("ledger_number", response.context["form"].errors)
        self.assertFalse(second.ledgers.exists())
