from datetime import timedelta
from decimal import Decimal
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
        setup_records(cls, applicant=True)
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
        cls.foreign_office = m.OfficeLocation.objects.create(
            district=cls.district, name="Foreign Board office", code="BD-FZ"
        )
        cls.foreign_school = m.School.objects.create(
            district=cls.district,
            zonal_office=cls.foreign_office,
            name="Foreign department",
            code="BD-FD",
        )
        cls.foreign_lager = m.Lager.objects.create(
            zonal_office=cls.foreign_office,
            code="BOARD-FOREIGN",
            name="Other ledger",
        )
        assign_lagers(cls.other, [cls.foreign_lager])
        cls.second = cls.make_member(2)
        cls.foreign = cls.make_member(
            3, office_location=cls.foreign_office, school=cls.foreign_school
        )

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
        data.pop("lager", None)
        return m.Member.objects.create(**data)

    def setUp(self):
        self.client.force_login(self.operator)
        self.day = timezone.localdate() - timedelta(days=7)

    def record(self, **kwargs):
        return BoardApproval.record(
            actor=self.operator, board_approval_date=self.day, **kwargs
        )

    def test_selected_applicants_are_activated_without_changing_registration_date(
        self,
    ):
        old_date = self.member.admit_date
        self.assertEqual(self.member.status, "applicant")
        batch = self.record(
            member_ids=[self.member.pk, self.second.pk],
            board_reference_number="MINUTES-14",
        )
        self.assertEqual(batch.total_members, 2)
        self.member.refresh_from_db()
        self.assertEqual(self.member.member_admitted_date, self.day)
        self.assertEqual(self.member.admit_date, old_date)
        self.assertEqual(self.member.status, "approved")
        self.assertFalse(self.member.active_periods.exists())
        self.assertFalse(self.member.ledgers.exists())
        self.assertFalse(m.MemberStatusRequest.objects.exists())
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

    def test_all_includes_foreign_ledgers_and_excludes_already_approved_members(self):
        first = self.record(member_ids=[self.member.pk])
        batch = self.record(approve_all=True)
        self.assertEqual(
            list(batch.items.order_by("member_id").values_list("member_id", flat=True)),
            [self.second.pk, self.foreign.pk],
        )
        self.assertEqual(first.total_members, 1)
        self.foreign.refresh_from_db()
        self.assertEqual(self.foreign.member_admitted_date, self.day)

    def test_stale_selection_rejects_the_entire_batch(self):
        for ids in ([self.member.pk, 999999], [self.foreign.pk, 999999]):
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

    def test_board_history_includes_members_from_all_ledgers(self):
        batch = BoardApproval.record(
            actor=self.admin, board_approval_date=self.day, approve_all=True
        )
        response = self.client.get(reverse("board_approval_detail", args=[batch.pk]))
        self.assertContains(response, self.member.member_no)
        self.assertContains(response, self.foreign.member_no)
        self.assertNotContains(
            response, reverse("member_detail", args=[self.foreign.pk])
        )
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
        self.assertEqual(m.BoardApprovalMember.objects.count(), 3)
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

    def test_new_model_registration_cannot_choose_active_status(self):
        new = self.make_member(4, status="active")
        self.assertEqual(new.status, "applicant")
        self.assertIsNone(new.member_admitted_date)
        self.assertFalse(new.active_periods.exists())
        self.assertIn(new, BoardApproval.eligible_members(self.operator))

    def test_applicant_status_cannot_be_changed_through_another_workflow(self):
        from .status_models import status_write
        from .status_services import submit_status_request

        for status in ("active", "inactive", "retired", "pending"):
            with self.subTest(status=status):
                self.member.status = status
                with self.assertRaises(ValidationError):
                    self.member.save(update_fields=["status"])
                with self.assertRaises(ValidationError):
                    m.Member.objects.filter(pk=self.member.pk).update(status=status)
        token = status_write.set(True)
        try:
            with self.assertRaises(ValidationError):
                m.Member.objects.filter(pk=self.member.pk).update(status="active")
        finally:
            status_write.reset(token)
        self.member.refresh_from_db()
        with self.assertRaises((PermissionDenied, ValidationError)):
            submit_status_request(
                self.operator,
                self.member.pk,
                "activate",
                "new_registration",
                "Attempted alternate activation",
                timezone.localdate(),
            )
        self.assertEqual(self.member.status, "applicant")

    def test_board_permission_with_no_assignments_covers_other_branches_and_departments(
        self,
    ):
        branch = m.District.objects.get(code="KAN")
        office = m.OfficeLocation.objects.create(
            district=branch, code="BOARD-KAN", name="Kandy Board zone"
        )
        school = m.School.objects.create(
            district=branch,
            zonal_office=office,
            code="BOARD-KAN-D",
            name="Kandy Board department",
        )
        lager = m.Lager.objects.create(
            zonal_office=office, code="BOARD-KAN-L", name="Kandy Board ledger"
        )
        distant = self.make_member(
            9, district=branch, office_location=office, school=school, lager=lager
        )
        board_user = get_user_model().objects.create_user("central-board-only")
        board_user.user_permissions.add(
            *Permission.objects.filter(
                content_type__app_label="members",
                codename__in=(
                    "view_boardapproval",
                    "record_board_approval",
                    "view_member",
                    "view_paymenttransaction",
                ),
            )
        )
        self.client.force_login(board_user)
        for name in ("board_approval_list", "board_approval_create"):
            response = self.client.get(reverse(name))
            self.assertNotContains(response, "No branches are assigned to your account")
            self.assertNotContains(response, "Your account has no assigned ledger")
        self.assertContains(
            self.client.get(reverse("board_approval_create")), distant.member_no
        )
        self.assertContains(
            self.client.get(reverse("board_approval_list")), distant.member_no
        )
        self.assertEqual(
            self.client.get(reverse("member_detail", args=[distant.pk])).status_code,
            404,
        )
        ledgers_before = list(
            m.MemberLedger.objects.order_by("pk").values_list(
                "pk", "maintenance_officer_id"
            )
        )
        response = self.client.post(
            reverse("board_approval_create"),
            {
                "members": [self.member.pk, distant.pk],
                "board_approval_date": self.day,
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            m.Member.objects.filter(
                pk__in=[self.member.pk, distant.pk], status="approved"
            ).count(),
            2,
        )
        self.assertEqual(
            list(
                m.MemberLedger.objects.order_by("pk").values_list(
                    "pk", "maintenance_officer_id"
                )
            ),
            ledgers_before,
        )
        self.assertEqual(
            self.client.get(reverse("member_detail", args=[distant.pk])).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(
                reverse("payment_transaction_balances"), {"member": distant.pk}
            ).status_code,
            404,
        )
        self.assertFalse(m.MemberStatusRequest.objects.exists())
        self.assertFalse(m.ApprovalRequest.objects.exists())

    def test_department_branch_zonal_and_registration_date_filters(self):
        from .board_forms import BoardApprovalFilterForm

        school = m.School.objects.create(
            district=self.district,
            zonal_office=self.member.office_location,
            code="BOARD-FILTER-D",
            name="Separate Board department",
        )
        distant = self.make_member(5, school=school)
        old_date = timezone.now() - timedelta(days=30)
        m.Member.objects.filter(pk=self.foreign.pk).update(created_at=old_date)
        cases = [
            ({"department": school.pk}, {distant.pk}),
            ({"district": m.District.objects.get(code="KAN").pk}, set()),
            (
                {"district": self.district.pk},
                {self.member.pk, self.second.pk, self.foreign.pk, distant.pk},
            ),
            (
                {"zonal_office": self.member.office_location_id},
                {self.member.pk, self.second.pk, distant.pk},
            ),
            (
                {
                    "registered_from": timezone.localdate(),
                    "registered_to": timezone.localdate(),
                },
                {self.member.pk, self.second.pk, distant.pk},
            ),
            (
                {"registered_to": timezone.localdate() - timedelta(days=1)},
                {self.foreign.pk},
            ),
        ]
        for filters, expected in cases:
            with self.subTest(filters=filters):
                form = BoardApprovalFilterForm(filters)
                self.assertTrue(form.is_valid(), form.errors)
                self.assertSetEqual(
                    set(
                        form.apply(
                            BoardApproval.eligible_members(self.operator)
                        ).values_list("pk", flat=True)
                    ),
                    expected,
                )
        response = self.client.post(
            reverse("board_approval_create") + f"?department={school.pk}",
            {"approve_all": "on", "board_approval_date": self.day},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            list(m.BoardApprovalMember.objects.values_list("member_id", flat=True)),
            [distant.pk],
        )

    def test_filtered_approve_all_includes_every_page(self):
        members = [self.make_member(number) for number in range(10, 22)]
        url = reverse("board_approval_create") + "?q=BOARD-&page=2"
        response = self.client.get(url)
        self.assertEqual(response.context["eligible_count"], 14)
        self.assertEqual(
            self.client.post(
                url, {"approve_all": "on", "board_approval_date": self.day}
            ).status_code,
            302,
        )
        self.assertSetEqual(
            set(m.BoardApprovalMember.objects.values_list("member_id", flat=True)),
            {member.pk for member in members} | {self.second.pk, self.foreign.pk},
        )
        self.member.refresh_from_db()
        self.assertEqual(self.member.status, "applicant")

    def test_invalid_filters_cannot_approve_all(self):
        for filters in (
            {"district": "999999"},
            {"registered_from": "invalid"},
            {"registered_from": "2026-12-02", "registered_to": "2026-12-01"},
        ):
            with self.subTest(filters=filters), self.assertRaises(ValidationError):
                self.record(approve_all=True, filters=filters)
        self.assertFalse(BoardApproval.objects.exists())

    def test_approval_audit_has_actor_date_and_both_statuses(self):
        batch = self.record(member_ids=[self.member.pk])
        item = batch.items.get()
        self.assertEqual(
            (item.previous_status, item.updated_status), ("applicant", "approved")
        )
        self.assertEqual(batch.recorded_by, self.operator)
        self.assertEqual(batch.board_approval_date, self.day)
        event = m.MemberAuditEvent.objects.filter(
            member_pk=self.member.pk, action="updated"
        ).latest("pk")
        self.assertEqual(event.actor, self.operator)
        self.assertEqual(event.before["status"]["value"], "applicant")
        self.assertEqual(event.after["status"]["value"], "approved")
        self.assertEqual(
            event.after["member_admitted_date"]["value"], self.day.isoformat()
        )
        self.assertTrue(
            m.AuditLog.objects.filter(
                source_model="members.boardapprovalmember",
                source_id=item.pk,
                actor_id=self.operator.pk,
            ).exists()
        )
        self.assertFalse(self.member.active_periods.exists())
        with self.assertRaises(ValidationError):
            item.updated_status = "inactive"
            item.save()

    def test_approved_and_stale_selection_rolls_back_all_members(self):
        self.record(member_ids=[self.member.pk])
        with self.assertRaises(ValidationError):
            self.record(member_ids=[self.member.pk, self.second.pk])
        self.second.refresh_from_db()
        self.assertEqual(self.second.status, "applicant")
        self.assertFalse(self.second.active_periods.exists())
        self.assertEqual(BoardApproval.objects.count(), 1)

    def test_applicant_financial_forms_apis_and_direct_postings_are_blocked(self):
        from datetime import date
        from .contribution_services import allocation_preview
        from .contribution_forms import ContributionForm
        from .transaction_forms import PaymentTransactionForm
        from .fix_deposit_forms import FixAccountForm

        for form in (
            ContributionForm(user=self.admin),
            PaymentTransactionForm(user=self.admin),
            FixAccountForm(user=self.admin),
        ):
            self.assertNotIn(self.member, form.fields["member"].queryset)
        self.client.force_login(self.admin)
        for name in ("payment_transaction_balances", "contribution_child_accounts"):
            self.assertEqual(
                self.client.get(reverse(name), {"member": self.member.pk}).status_code,
                403,
            )
        payment_type = next(iter(self.types.values()))
        for amounts in ({"credit": Decimal("100")}, {"debit": Decimal("100")}):
            with self.subTest(amounts=amounts), self.assertRaises(ValidationError):
                m.PaymentTransaction.objects.create(
                    member=self.member,
                    payment_type=payment_type,
                    transaction_date=timezone.localdate(),
                    **amounts,
                )
        with self.assertRaises(ValidationError):
            m.OpeningBalance.objects.create(
                member=self.member, balance_date=timezone.localdate()
            )
        policy, _ = m.FixDepositPolicy.objects.get_or_create(
            payment_type=payment_type, defaults={"name": "Applicant test rule"}
        )
        with self.assertRaises(ValidationError):
            m.FixDepositAccount.objects.create(
                member=self.member, policy=policy, cycle_started_on=date(2020, 1, 1)
            )
        child = m.Child.objects.create(
            member=self.member, name="Applicant child", date_of_birth=date(2015, 1, 1)
        )
        deposit_type = m.ChildDepositType.objects.create(name="Applicant child savings")
        with self.assertRaises(ValidationError):
            m.ChildDeposit.objects.create(
                child=child,
                deposit_type=deposit_type,
                opened_on=timezone.localdate(),
                opening_amount="100",
            )
        with self.assertRaises(ValidationError):
            allocation_preview(self.member, timezone.localdate(), "100")
        response = self.client.post(
            reverse("payment_transaction_create"),
            {
                "member": self.member.pk,
                "payment_type": payment_type.pk,
                "transaction_date": timezone.localdate(),
                "credit": "100",
                "debit": "0",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(m.PaymentTransaction.objects.exists())
        self.assertFalse(m.PaymentReceipt.objects.exists())

    def test_approval_enables_finances_on_existing_ledger_and_prevents_stale_status_bypass(
        self,
    ):
        from .financial_eligibility import require_active_member
        from .status_models import status_write

        from .lifecycle import assign_member_ledger

        self.record(member_ids=[self.member.pk])
        ledger = assign_member_ledger(
            self.admin, self.member.pk, m.Lager.objects.get(code="ALLOC-L")
        )
        # The Python object still says Applicant; eligibility uses persisted status.
        require_active_member(self.member)
        payment_type = next(iter(self.types.values()))
        entry = m.PaymentTransaction.objects.create(
            member=self.member,
            payment_type=payment_type,
            transaction_date=timezone.localdate(),
            credit="100",
        )
        self.assertEqual(
            m.LedgerRecord.objects.get(
                source_model="members.paymenttransaction", source_id=entry.pk
            ).original_ledger_id,
            ledger.pk,
        )
        self.member.refresh_from_db()
        token = status_write.set(True)
        try:
            m.Member.objects.filter(pk=self.member.pk).update(status="inactive")
        finally:
            status_write.reset(token)
        # Conversely a stale Active object cannot post after inactivation.
        with self.assertRaises(ValidationError):
            m.PaymentTransaction.objects.create(
                member=self.member,
                payment_type=payment_type,
                transaction_date=timezone.localdate(),
                credit="50",
            )
        self.assertEqual(m.PaymentTransaction.objects.count(), 1)
        self.client.force_login(self.admin)
        url = reverse("payment_transaction_balances")
        self.assertEqual(
            self.client.get(url, {"member": self.member.pk}).status_code, 403
        )
        self.assertEqual(
            self.client.get(
                url, {"member": self.member.pk, "statement": "1"}
            ).status_code,
            200,
        )

    def test_nonactive_members_cannot_use_existing_loans_withdrawals_or_child_accounts(
        self,
    ):
        from datetime import date
        from .status_models import status_write
        from .fix_deposit_services import issue_loan, request_withdrawal

        self.record(member_ids=[self.member.pk])
        from .lifecycle import assign_member_ledger

        assign_member_ledger(
            self.admin, self.member.pk, m.Lager.objects.get(code="ALLOC-L")
        )
        policy = m.FixDepositPolicy.objects.first()
        account = m.FixDepositAccount.objects.create(
            member=self.member, policy=policy, cycle_started_on=date(2020, 1, 1)
        )
        child = m.Child.objects.create(
            member=self.member, name="Existing child", date_of_birth=date(2015, 1, 1)
        )
        deposit_type = m.ChildDepositType.objects.create(name="Existing child savings")
        deposit = m.ChildDeposit.objects.create(
            child=child,
            deposit_type=deposit_type,
            opened_on=timezone.localdate(),
            opening_amount=Decimal("100"),
        )
        self.client.force_login(self.admin)
        for status in ("inactive", "retired"):
            token = status_write.set(True)
            try:
                m.Member.objects.filter(pk=self.member.pk).update(status=status)
            finally:
                status_write.reset(token)
            for name, pk in (
                ("fix_deposit_status", account.pk),
                ("child_deposit_status", deposit.pk),
            ):
                with self.subTest(status=status, api=name):
                    self.assertEqual(
                        self.client.get(reverse(name, args=[pk])).status_code, 403
                    )
            for action in (
                lambda: issue_loan(
                    self.admin, account.pk, timezone.localdate(), Decimal("10")
                ),
                lambda: request_withdrawal(
                    self.admin, account.pk, timezone.localdate(), Decimal("10")
                ),
                lambda: m.FixDepositLoan.objects.create(
                    account=account,
                    issued_on=timezone.localdate(),
                    principal=Decimal("10"),
                    interest_rate=Decimal("8"),
                    deposit_balance_at_issue=Decimal("100"),
                    maximum_loan_at_issue=Decimal("90"),
                ),
                lambda: m.FixDepositWithdrawal.objects.create(
                    account=account, amount=Decimal("10")
                ),
                lambda: m.ChildDepositTransaction.objects.create(
                    deposit=deposit,
                    transaction_date=timezone.localdate(),
                    credit=Decimal("10"),
                ),
            ):
                with (
                    self.subTest(status=status),
                    self.assertRaisesMessage(ValidationError, "Only Active Members"),
                ):
                    action()
        self.assertFalse(m.FixDepositLoan.objects.exists())
        self.assertFalse(m.FixDepositWithdrawal.objects.exists())
        self.assertFalse(m.ChildDepositTransaction.objects.exists())

    def test_dashboard_loads_all_applicants_and_required_columns_without_filters(self):
        response = self.client.get(reverse("board_approval_list"))
        self.assertEqual(response.context["pending_count"], 3)
        for member in (self.member, self.second, self.foreign):
            self.assertContains(response, member.full_name)
            self.assertContains(response, member.nic_no)
            self.assertContains(response, f'value="{member.pk}"')
        for heading in (
            "Member number",
            "Member name",
            "NIC number",
            "Registration date",
            "Department",
            "District / branch",
            "Zonal office",
            "Current member status",
            "Board Admission Date",
            "Apply Board Approval",
        ):
            self.assertContains(response, heading)
        self.assertContains(response, 'type="date"')

    def test_dashboard_individual_approval_refreshes_queue_and_records_date(self):
        response = self.client.post(
            reverse("board_approval_list"),
            {
                "members": [self.member.pk],
                "board_approval_date": self.day,
            },
            follow=True,
        )
        self.assertRedirects(response, reverse("board_approval_list"))
        self.assertContains(response, "1 applicants approved")
        self.assertEqual(response.context["pending_count"], 2)
        self.assertNotIn(
            self.member.pk,
            [member.pk for member in response.context["pending_members"]],
        )
        self.member.refresh_from_db()
        self.assertEqual(self.member.status, "approved")
        self.assertEqual(self.member.member_admitted_date, self.day)

    def test_dashboard_bulk_approval_requires_date_and_preserves_state_on_failure(self):
        for value in (
            "",
            "not-a-date",
            (timezone.localdate() + timedelta(days=1)).isoformat(),
        ):
            response = self.client.post(
                reverse("board_approval_list"),
                {
                    "members": [self.member.pk, self.foreign.pk],
                    "board_approval_date": value,
                },
            )
            self.assertEqual(response.status_code, 200)
            self.assertIn("board_approval_date", response.context["form"].errors)
            self.assertEqual(response.context["pending_count"], 3)
        self.assertFalse(BoardApproval.objects.exists())
        response = self.client.post(
            reverse("board_approval_list"),
            {
                "approve_all": "on",
                "board_approval_date": self.day,
            },
            follow=True,
        )
        self.assertEqual(response.context["pending_count"], 0)
        self.assertEqual(
            m.Member.objects.filter(
                status="approved", member_admitted_date=self.day
            ).count(),
            3,
        )

    def test_zonal_office_select_all_approves_only_filtered_applicants(self):
        office = m.OfficeLocation.objects.create(
            district=self.district, name="Separate Board zone", code="BD-Z2"
        )
        school = m.School.objects.create(
            district=self.district,
            zonal_office=office,
            name="Separate department",
            code="BD-D2",
        )
        lager = m.Lager.objects.create(
            zonal_office=office, code="BD-L2", name="Separate ledger"
        )
        distant = self.make_member(
            9, office_location=office, school=school, lager=lager
        )
        url = reverse("board_approval_list") + f"?zonal_office={office.pk}"
        response = self.client.get(url)
        self.assertEqual(response.context["pending_count"], 1)
        response = self.client.post(
            url, {"approve_all": "on", "board_approval_date": self.day}, follow=True
        )
        self.assertEqual(response.context["pending_count"], 3)
        distant.refresh_from_db()
        self.assertEqual(distant.status, "approved")
        self.member.refresh_from_db()
        self.assertEqual(self.member.status, "applicant")

    def test_view_permission_does_not_allow_dashboard_posting(self):
        self.operator.user_permissions.set(
            Permission.objects.filter(codename="view_boardapproval")
        )
        response = self.client.get(reverse("board_approval_list"))
        self.assertContains(response, self.foreign.nic_no)
        self.assertNotContains(response, "Apply Board Approval")
        self.assertEqual(
            self.client.post(
                reverse("board_approval_list"),
                {
                    "approve_all": "on",
                    "board_approval_date": self.day,
                },
            ).status_code,
            403,
        )
        self.assertFalse(BoardApproval.objects.exists())

    def test_database_cannot_activate_an_undated_member_even_without_model_guards(self):
        from django.db import IntegrityError, transaction

        with self.assertRaises(IntegrityError), transaction.atomic():
            m.Member._base_manager.filter(pk=self.member.pk).update(status="active")
        self.member.refresh_from_db()
        self.assertEqual(self.member.status, "applicant")
        self.assertIsNone(self.member.member_admitted_date)

    def test_an_old_approval_link_does_not_hide_an_undated_applicant(self):
        from .board_models import board_write

        token = board_write.set(True)
        try:
            old = BoardApproval.objects.create(
                board_approval_date=self.day, recorded_by=self.operator
            )
            original = m.BoardApprovalMember.objects.create(
                board_approval=old, member=self.member
            )
        finally:
            board_write.reset(token)
        self.assertIn(self.member, BoardApproval.eligible_members(self.operator))
        new = self.record(member_ids=[self.member.pk])
        self.assertNotEqual(new.pk, old.pk)
        original.refresh_from_db()
        self.assertEqual(original.board_approval_id, old.pk)
        self.assertEqual(self.member.board_admissions.count(), 2)
        self.assertNotIn(self.member, BoardApproval.eligible_members(self.operator))
        with self.assertRaises(ValidationError):
            self.record(member_ids=[self.member.pk])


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
        self.assertEqual(m.MemberActivePeriod.objects.count(), 0)
