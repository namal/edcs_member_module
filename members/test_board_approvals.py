from datetime import timedelta
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest import skipUnless
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models.deletion import ProtectedError
from django.db import connection, connections, close_old_connections
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from . import models as m
from .board_models import BoardApproval
from .member_audit import MemberQuerySet
from .test_contributions import setup_records
from .test_support import assign_lagers


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class BoardApprovalTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        setup_records(cls)
        cls.operator.user_permissions.add(
            *Permission.objects.filter(
                content_type__app_label="members",
                codename__in=[
                    "view_boardapproval",
                    "record_board_approval",
                    "view_member",
                    "change_member",
                ],
            )
        )
        cls.other = get_user_model().objects.create_user("board-foreign-officer")
        cls.other.assigned_districts.add(cls.district)
        cls.foreign_lager = m.Lager.objects.create(
            zonal_office=cls.member.office_location,
            code="BOARD-FOREIGN",
            name="Other ledger",
        )
        assign_lagers(cls.other, [cls.foreign_lager])
        cls.second = cls.make_member(2)
        cls.foreign = cls.make_member(3, lager=cls.foreign_lager)

    @classmethod
    def make_member(cls, number, **overrides):
        data = {
            field.name: getattr(cls.member, field.attname)
            for field in m.Member._meta.fields
            if not field.primary_key
            and not field.is_relation
            and field.name not in ("created_at", "updated_at")
        }
        data.update(
            district=cls.member.district,
            office_location=cls.member.office_location,
            school=cls.member.school,
            lager=cls.member.lager,
            member_no=f"BOARD-{number}",
            nic_no=f"1990123456{number:02}",
            computer_no=f"BOARD-C{number}",
            full_name=f"Board member {number}",
        )
        data.update(overrides)
        return m.Member.objects.create(**data)

    def setUp(self):
        self.client.force_login(self.operator)
        self.day = timezone.localdate() - timedelta(days=7)

    def record(self, **kwargs):
        return BoardApproval.record(
            actor=self.operator, board_approval_date=self.day, **kwargs
        )

    def test_selected_members_receive_date_without_changing_registration_or_status(
        self,
    ):
        old_date, old_status = self.member.admit_date, self.member.status
        batch = self.record(
            member_ids=[self.member.pk, self.second.pk],
            board_reference_number="MINUTES-14",
        )
        self.assertEqual(batch.total_members, 2)
        self.member.refresh_from_db()
        self.assertEqual(self.member.member_admitted_date, self.day)
        self.assertEqual(self.member.admit_date, old_date)
        self.assertEqual(self.member.status, old_status)
        self.assertFalse(m.ApprovalRequest.objects.exists())
        export = self.client.get(reverse("member_export"))
        self.assertContains(export, "Board Admission Date")
        self.assertContains(export, self.day.isoformat())
        event = m.MemberAuditEvent.objects.filter(
            member_pk=self.member.pk, action="updated"
        ).latest("pk")
        self.assertEqual(event.actor, self.operator)
        self.assertIn(
            "member_admitted_date", [change["field"] for change in event.changes]
        )

    def test_all_includes_all_pages_but_excludes_admitted_and_foreign_members(self):
        first = self.record(member_ids=[self.member.pk])
        batch = self.record(approve_all=True)
        self.assertEqual(
            list(batch.items.values_list("member_id", flat=True)), [self.second.pk]
        )
        self.assertEqual(first.total_members, 1)
        self.foreign.refresh_from_db()
        self.assertIsNone(self.foreign.member_admitted_date)

    def test_foreign_or_stale_selection_rejects_the_entire_batch(self):
        for ids in ([self.member.pk, self.foreign.pk], [self.member.pk, 999999]):
            with self.subTest(ids=ids), self.assertRaises(ValidationError):
                self.record(member_ids=ids)
        self.assertFalse(BoardApproval.objects.exists())
        self.member.refresh_from_db()
        self.assertIsNone(self.member.member_admitted_date)

    def test_duplicate_recording_cannot_overwrite_admitted_date(self):
        self.record(member_ids=[self.member.pk])
        with self.assertRaises(ValidationError):
            self.record(member_ids=[self.member.pk])
        self.assertEqual(BoardApproval.objects.count(), 1)

    def test_future_date_empty_selection_and_conflicting_modes_are_rejected(self):
        for values in ({}, {"member_ids": [self.member.pk], "approve_all": True}):
            with self.subTest(values=values), self.assertRaises(ValidationError):
                self.record(**values)
        with self.assertRaises(ValidationError):
            BoardApproval.record(
                actor=self.operator,
                board_approval_date=timezone.localdate() + timedelta(days=1),
                member_ids=[self.member.pk],
            )
        self.assertFalse(BoardApproval.objects.exists())

    def test_permission_and_active_account_are_required_in_ui_and_service(self):
        self.client.force_login(self.other)
        self.assertEqual(
            self.client.get(reverse("board_approval_create")).status_code, 403
        )
        self.assertEqual(
            self.client.post(reverse("board_approval_create"), {}).status_code, 403
        )
        with self.assertRaises(PermissionDenied):
            BoardApproval.record(
                actor=self.other, board_approval_date=self.day, approve_all=True
            )
        self.operator.is_active = False
        with self.assertRaises(PermissionDenied):
            self.record(approve_all=True)

    def test_form_records_all_and_history_limits_members_to_current_access(self):
        batch = BoardApproval.record(
            actor=self.admin, board_approval_date=self.day, approve_all=True
        )
        response = self.client.get(reverse("board_approval_detail", args=[batch.pk]))
        self.assertContains(response, self.member.member_no)
        self.assertNotContains(response, self.foreign.member_no)
        self.assertContains(
            self.client.get(reverse("board_approval_list")), "Board approvals"
        )

    def test_post_all_records_date_and_returns_read_only_history(self):
        response = self.client.post(
            reverse("board_approval_create"),
            {
                "board_approval_date": self.day.isoformat(),
                "approve_all": "on",
                "board_reference_number": "BOARD-2026-12",
                "remarks": "Admission decision",
            },
            follow=True,
        )
        self.assertContains(response, "BOARD-2026-12")
        self.assertEqual(m.BoardApprovalMember.objects.count(), 2)
        self.assertContains(
            self.client.get(reverse("member_edit", args=[self.member.pk])),
            self.day.isoformat(),
        )

    def test_view_only_user_cannot_record_and_record_only_user_can_use_form(self):
        self.operator.user_permissions.set(
            Permission.objects.filter(codename="view_boardapproval")
        )
        self.assertEqual(
            self.client.get(reverse("board_approval_list")).status_code, 200
        )
        self.assertEqual(
            self.client.post(reverse("board_approval_create"), {}).status_code, 403
        )
        self.operator.user_permissions.set(
            Permission.objects.filter(codename="record_board_approval")
        )
        response = self.client.post(
            reverse("board_approval_create"),
            {
                "board_approval_date": self.day,
                "members": [self.member.pk],
            },
        )
        self.assertRedirects(response, reverse("board_approval_create"))

    def test_csrf_is_enforced_and_get_never_writes(self):
        self.assertContains(
            self.client.get(reverse("board_approval_create")), "Board approval date"
        )
        self.assertFalse(BoardApproval.objects.exists())
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.operator)
        self.assertEqual(
            client.post(reverse("board_approval_create"), {}).status_code, 403
        )

    def test_failure_rolls_back_batch_links_dates_and_audit(self):
        old_events = m.MemberAuditEvent.objects.count()
        with patch.object(
            MemberQuerySet, "update", side_effect=ValidationError("Cannot update date")
        ):
            with self.assertRaises(ValidationError):
                self.record(approve_all=True)
        self.assertFalse(BoardApproval.objects.exists())
        self.assertFalse(m.BoardApprovalMember.objects.exists())
        self.assertEqual(m.MemberAuditEvent.objects.count(), old_events)

    def test_registration_cannot_edit_board_date_and_history_is_permanent(self):
        self.member.member_admitted_date = self.day
        with self.assertRaises(ValidationError):
            self.member.save()
        with self.assertRaises(ValidationError):
            m.Member.objects.filter(pk=self.member.pk).update(
                member_admitted_date=self.day
            )
        batch = self.record(member_ids=[self.member.pk])
        batch.remarks = "Changed"
        with self.assertRaises(ValidationError):
            batch.save()
        with self.assertRaises(ProtectedError):
            BoardApproval.objects.filter(pk=batch.pk).delete()

    def test_audit_logs_do_not_expose_foreign_board_batches(self):
        from .audit_views import visible_logs

        batch = BoardApproval.record(
            actor=self.admin,
            board_approval_date=self.day,
            member_ids=[self.foreign.pk],
            remarks="Foreign branch board decision",
        )
        own = self.record(member_ids=[self.member.pk])
        logs = visible_logs(self.operator).filter(source_model="members.boardapproval")
        self.assertTrue(logs.filter(source_id=own.pk).exists())
        self.assertFalse(logs.filter(source_id=batch.pk).exists())


@skipUnless(connection.vendor == "postgresql", "Requires PostgreSQL row locks")
@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class ConcurrentBoardApprovalTests(TransactionTestCase):
    make_member = BoardApprovalTests.__dict__["make_member"]

    def setUp(self):
        BoardApprovalTests.setUpTestData.__func__(type(self))

    def test_two_submissions_record_only_one_admission(self):
        ready = Barrier(2)

        def record():
            close_old_connections()
            try:
                actor = get_user_model().objects.get(pk=self.operator.pk)
                ready.wait(timeout=10)
                try:
                    BoardApproval.record(
                        actor=actor,
                        board_approval_date=timezone.localdate(),
                        member_ids=[self.member.pk],
                    )
                    return "recorded"
                except ValidationError:
                    return "ineligible"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda _: record(), range(2)))
        self.assertCountEqual(results, ["recorded", "ineligible"])
        self.assertEqual(BoardApproval.objects.count(), 1)
        self.assertEqual(m.BoardApprovalMember.objects.count(), 1)
