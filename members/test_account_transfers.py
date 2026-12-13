from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Sum
from django.test import TestCase, TransactionTestCase
from django.urls import reverse
from . import models as m, account_transfer_services as service, loan_services
from . import test_contribution_loan_allocations as fixtures
from .transaction_balances import member_balances
from .transfer_services import capture_balances


class AccountTransferTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        fixtures.ContributionLoanAllocationTests.setUpTestData.__func__(cls)
        cls.operator.user_permissions.add(
            *Permission.objects.filter(
                content_type__app_label="members",
                codename__in=[
                    f"{action}_accounttransfer"
                    for action in (
                        "view",
                        "add",
                        "change",
                        "submit",
                        "approve",
                        "reject",
                        "reverse",
                        "history",
                        "export",
                    )
                ],
            )
        )
        cls.source = cls.types["Special Deposit"]
        cls.destination = cls.types["Pension"]
        cls.funding = m.PaymentTransaction.objects.create(
            member=cls.member,
            payment_type=cls.source,
            transaction_date=cls.today - timedelta(days=30),
            credit=150000,
            created_by=cls.admin,
        )

    def values(self, loan=True, **changes):
        return (
            dict(
                member=self.member,
                transfer_date=self.today,
                from_account=self.source,
                to_account=None if loan else self.destination,
                to_loan=self.loan if loan else None,
                amount=Decimal("15000"),
                reason="Member unable to pay; recover approved instalment from Special Deposit",
                remarks="",
                initiated_by_edcs=loan,
                authorization_reference="Verified member instruction",
            )
            | changes
        )

    def draft(self, loan=True, **changes):
        return service.save_draft(
            self.operator, operation_key=uuid4(), **self.values(loan, **changes)
        )

    def complete(self, loan=True, **changes):
        obj = self.draft(loan, **changes)
        service.submit(self.operator, obj.pk)
        return service.decide(self.admin, obj.pk, authorization_verified=True)

    def test_special_deposit_loan_recovery_example_after_independent_approval(self):
        obj = self.draft()
        self.assertEqual(obj.status, "draft")
        self.assertFalse(self.loan.postings.exists())
        self.assertEqual(member_balances(self.member, self.today)["total"], "150000.00")
        service.submit(self.operator, obj.pk)
        self.assertFalse(self.loan.postings.exists())
        obj = service.decide(self.admin, obj.pk, authorization_verified=True)
        self.assertEqual(obj.status, "completed")
        self.assertEqual((obj.source_entry.debit, obj.source_entry.credit), (15000, 0))
        self.assertEqual(
            (obj.loan_repayment.interest, obj.loan_repayment.principal), (2000, 13000)
        )
        self.assertEqual(obj.source_entry.reference, obj.loan_repayment.reference)
        self.assertEqual(obj.loan_repayment.source_module, "account_transfer")
        self.loan.refresh_from_db()
        self.assertEqual(self.loan.outstanding_principal, 287000)
        self.assertEqual(member_balances(self.member, self.today)["total"], "135000.00")
        row = self.loan.instalments.get(number=1)
        self.assertEqual(row.principal - row.principal_received, Decimal("3666.67"))
        self.assertEqual(row.payment_status, "Partially Paid")
        self.assertFalse(m.PaymentReceipt.objects.exists())
        self.assertFalse(
            m.PaymentTransaction.objects.filter(source="contribution").exists()
        )
        self.assertEqual(obj.source_entry.source, "transfer")

    def test_deposit_to_deposit_keeps_total_balance_and_reference(self):
        obj = self.complete(False)
        self.assertEqual(
            (obj.source_entry.debit, obj.destination_entry.credit), (15000, 15000)
        )
        self.assertEqual(obj.source_entry.reference, obj.destination_entry.reference)
        self.assertEqual(member_balances(self.member, self.today)["total"], "150000.00")
        self.assertFalse(self.loan.postings.exists())

    def test_administrator_can_approve_own_pending_transfer(self):
        obj = service.save_draft(self.admin, operation_key=uuid4(), **self.values())
        service.submit(self.admin, obj.pk)
        self.assertFalse(self.loan.postings.exists())
        self.client.force_login(self.admin)
        response = self.client.get(reverse("account_transfer_detail", args=[obj.pk]))
        self.assertContains(response, "Administrators can approve pending transfers")
        payload = {
            "action": "approve",
            "authorization_verified": "on",
            "review_hash": response.context["display"]["fingerprint"],
        }
        url = reverse("account_transfer_action", args=[obj.pk])
        self.assertEqual(self.client.post(url, payload).status_code, 302)
        obj.refresh_from_db()
        self.assertEqual(obj.status, "completed")
        self.assertEqual(obj.approved_by_id, self.admin.pk)
        self.assertTrue(
            obj.events.filter(
                action="administrator_approval", actor=self.admin
            ).exists()
        )
        self.assertEqual(self.client.post(url, payload).status_code, 302)
        self.assertEqual(self.loan.postings.count(), 1)

    def test_staff_with_all_permissions_still_cannot_approve_own_transfer(self):
        self.operator.is_staff = True
        self.operator.save(update_fields=["is_staff"])
        obj = self.draft()
        service.submit(self.operator, obj.pk)
        with self.assertRaises(PermissionDenied):
            service.decide(self.operator, obj.pk, authorization_verified=True)
        obj.refresh_from_db()
        self.assertEqual(obj.status, "pending")
        self.assertFalse(self.loan.postings.exists())

    def test_administrator_can_approve_a_level_assigned_to_another_user(self):
        hierarchy = m.ApprovalHierarchy.objects.create(
            name="Transfer reviewer", module="accounttransfer", action="change"
        )
        level = m.ApprovalLevel.objects.create(
            hierarchy=hierarchy,
            position=1,
            name="Assigned reviewer",
            allow_rejection=True,
        )
        level.approvers.add(self.operator)
        obj = self.draft()
        service.submit(self.operator, obj.pk)
        obj = service.decide(self.admin, obj.pk, authorization_verified=True)
        self.assertEqual(obj.status, "completed")
        self.assertTrue(
            obj.events.filter(
                action="administrator_approval", actor=self.admin
            ).exists()
        )

    def test_rejection_retains_balances_and_requires_reason(self):
        obj = self.draft()
        service.submit(self.operator, obj.pk)
        with self.assertRaises(ValidationError):
            service.decide(self.admin, obj.pk, reject=True)
        obj = service.decide(
            self.admin, obj.pk, reject=True, reason="Authorisation not established"
        )
        self.assertEqual(obj.status, "rejected")
        self.assertFalse(self.loan.postings.exists())
        self.assertEqual(member_balances(self.member, self.today)["total"], "150000.00")

    def test_insufficient_balance_future_same_account_and_missing_reason_rejected(self):
        for values in (
            self.values(amount=150001),
            self.values(transfer_date=self.today + timedelta(days=1)),
            self.values(False, to_account=self.source),
            self.values(reason=""),
        ):
            with self.subTest(values=values), self.assertRaises(ValidationError):
                service.save_draft(self.operator, operation_key=uuid4(), **values)
        self.assertFalse(m.AccountTransfer.objects.exists())

    def test_backdated_transfer_preserves_later_source_minimum(self):
        m.PaymentTransaction.objects.create(
            member=self.member,
            payment_type=self.source,
            transaction_date=self.today,
            debit=145000,
            created_by=self.admin,
        )
        with self.assertRaises(ValidationError):
            self.draft(transfer_date=self.today - timedelta(days=1))
        self.assertFalse(self.loan.postings.exists())

    def test_minimum_balance_and_frozen_policy_enforced(self):
        service.save_policy(
            self.admin, self.source, allow_source=True, minimum_balance=140000
        )
        with self.assertRaises(ValidationError):
            self.draft()
        service.save_policy(
            self.admin, self.source, allow_source=True, minimum_balance=0, frozen=True
        )
        with self.assertRaises(ValidationError):
            self.draft()

    def test_atomic_rollback_when_loan_or_deposit_posting_fails(self):
        obj = self.draft()
        service.submit(self.operator, obj.pk)
        with patch(
            "members.loan_services.post_repayment",
            side_effect=ValidationError("Loan unavailable"),
        ):
            with self.assertRaises(ValidationError):
                service.decide(self.admin, obj.pk, authorization_verified=True)
        obj.refresh_from_db()
        self.assertEqual(obj.status, "pending")
        self.assertFalse(
            m.PaymentTransaction.objects.filter(reference=obj.reference).exists()
        )
        self.assertFalse(self.loan.postings.exists())
        self.assertEqual(member_balances(self.member, self.today)["total"], "150000.00")

    def test_duplicate_draft_submit_approval_and_reversal_are_safe(self):
        key = uuid4()
        obj = service.save_draft(self.operator, operation_key=key, **self.values())
        self.assertEqual(
            service.save_draft(self.operator, operation_key=key, **self.values()).pk,
            obj.pk,
        )
        service.submit(self.operator, obj.pk)
        service.submit(self.operator, obj.pk)
        service.decide(self.admin, obj.pk, authorization_verified=True)
        service.decide(self.admin, obj.pk, authorization_verified=True)
        self.assertEqual(self.loan.postings.count(), 1)
        service.request_reversal(
            self.operator,
            obj.pk,
            day=self.today,
            reason="Member recovery instruction withdrawn",
        )
        service.decide_reversal(self.admin, obj.pk)
        service.decide_reversal(self.admin, obj.pk)
        self.assertEqual(self.loan.postings.filter(kind="reversal").count(), 1)
        self.assertEqual(
            m.PaymentTransaction.objects.filter(reference=obj.reference).count(), 2
        )

    def test_deposit_transfer_reversal_is_independently_approved(self):
        obj = self.complete(False)
        service.request_reversal(
            self.operator,
            obj.pk,
            day=self.today,
            reason="Incorrect deposit destination",
        )
        with self.assertRaises(PermissionDenied):
            service.decide_reversal(self.operator, obj.pk)
        obj = service.decide_reversal(self.admin, obj.pk)
        self.assertEqual(obj.status, "reversed")
        self.assertEqual(member_balances(self.member, self.today)["total"], "150000.00")
        self.assertEqual(obj.source_reversal.reverses_id, obj.source_entry_id)
        self.assertEqual(obj.destination_reversal.reverses_id, obj.destination_entry_id)

    def test_loan_reversal_keeps_history_and_future_repayments_consistent(self):
        obj = self.complete()
        service.request_reversal(
            self.operator,
            obj.pk,
            day=self.today,
            reason="Authorised cancellation of recovery",
        )
        obj = service.decide_reversal(self.admin, obj.pk)
        self.loan.refresh_from_db()
        self.assertEqual(self.loan.outstanding_principal, 300000)
        self.assertEqual(self.loan.outstanding_interest, 36000)
        self.assertEqual(self.loan.postings.count(), 2)
        self.assertEqual(member_balances(self.member, self.today)["total"], "150000.00")
        posting = loan_services.post_repayment(
            self.admin,
            self.loan.pk,
            amount=15000,
            received_on=self.today,
            operation_key=uuid4(),
            confirmed=True,
        )
        self.assertEqual((posting.principal, posting.interest), (13000, 2000))
        self.loan.refresh_from_db()
        self.assertEqual(self.loan.outstanding_principal, 287000)
        self.assertEqual(
            loan_services.balances_as_of(self.loan, self.today)["principal"], 287000
        )
        with self.assertRaises(ValidationError):
            loan_services.post_repayment(
                self.admin,
                self.loan.pk,
                amount=100,
                received_on=self.today - timedelta(days=1),
                operation_key=uuid4(),
                confirmed=True,
            )

    def test_reversal_cannot_spend_funds_already_used_at_destination(self):
        obj = self.complete(False)
        m.PaymentTransaction.objects.create(
            member=self.member,
            payment_type=self.destination,
            transaction_date=self.today,
            debit=15000,
            created_by=self.admin,
        )
        service.request_reversal(
            self.operator, obj.pk, day=self.today, reason="Reverse spent funds"
        )
        with self.assertRaises(ValidationError):
            service.decide_reversal(self.admin, obj.pk)
        obj.refresh_from_db()
        self.assertEqual(obj.status, "completed")
        self.assertEqual(obj.reversal_status, "pending")

    def test_completed_entries_and_drafts_cannot_be_mutated_directly(self):
        obj = self.complete(False)
        with self.assertRaises(ValidationError):
            obj.save()
        with self.assertRaises(ValidationError):
            obj.source_entry.save()
        with self.assertRaises(ValidationError):
            service.save_draft(
                self.operator,
                pk=obj.pk,
                operation_key=obj.operation_key,
                **self.values(False),
            )

    def test_backdated_loan_transfer_recalculates_later_receipts(self):
        later = loan_services.post_repayment(
            self.admin,
            self.loan.pk,
            amount=1000,
            received_on=self.today,
            operation_key=uuid4(),
            confirmed=True,
        )
        obj = self.complete(transfer_date=self.today - timedelta(days=1))
        later.refresh_from_db()
        self.assertEqual(later.principal, 1000)
        self.assertEqual(obj.loan_repayment.posted_on, self.today - timedelta(days=1))
        self.assertEqual(
            loan_services.balances_as_of(self.loan, self.today - timedelta(days=1))[
                "principal"
            ],
            287000,
        )

    def test_multiple_hierarchy_levels_and_no_early_posting(self):
        other = get_user_model().objects.create_superuser(
            "second-transfer-reviewer", password="test-only-pass"
        )
        hierarchy = m.ApprovalHierarchy.objects.create(
            name="Two account transfer reviewers",
            module="accounttransfer",
            action="change",
        )
        for number, user in enumerate((self.admin, other), 1):
            level = m.ApprovalLevel.objects.create(
                hierarchy=hierarchy,
                position=number,
                name=f"Reviewer {number}",
                allow_self_approval=True,
            )
            level.approvers.add(user)
        obj = self.draft()
        service.submit(self.operator, obj.pk)
        service.decide(self.admin, obj.pk, authorization_verified=True)
        self.assertFalse(self.loan.postings.exists())
        obj = service.decide(self.admin, obj.pk, authorization_verified=True)
        self.assertEqual(obj.status, "completed")
        self.assertEqual(obj.approval_step, 2)
        self.assertTrue(
            obj.events.filter(
                action="administrator_approval", actor=self.admin
            ).exists()
        )

    def test_history_export_documents_and_member_ledger_activity(self):
        obj = self.complete()
        self.client.force_login(self.operator)
        for route, args in (
            ("account_transfer_list", []),
            ("account_transfer_history", []),
            ("account_transfer_create", []),
            ("account_transfer_detail", [obj.pk]),
        ):
            self.assertEqual(
                self.client.get(reverse(route, args=args)).status_code, 200
            )
        export = self.client.get(reverse("account_transfer_history"), {"export": "csv"})
        self.assertContains(export, obj.reference)
        self.assertTrue(
            m.LedgerRecord.objects.filter(
                source_model="members.accounttransfer", source_id=obj.pk
            ).exists()
        )
        for model, pk in (
            ("members.paymenttransaction", obj.source_entry_id),
            ("members.loanrepayment", obj.loan_repayment_id),
        ):
            self.assertTrue(
                m.LedgerRecord.objects.filter(source_model=model, source_id=pk).exists()
            )
        self.assertEqual(
            Decimal(
                next(
                    item
                    for item in capture_balances(self.member, self.today)[
                        "member_loans"
                    ]
                    if item["loan_id"] == self.loan.pk
                )["principal"]
            ),
            287000,
        )

    def test_permanent_ledger_displays_recovery_components(self):
        obj = self.complete()
        self.client.force_login(self.admin)
        response = self.client.get(
            reverse("member_ledger_detail", args=[obj.ledger_id])
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, obj.reference)
        self.assertContains(response, "Interest paid: LKR 2,000.00")
        self.assertContains(response, "Principal paid: LKR 13,000.00")
        self.assertContains(response, "Outstanding principal: LKR 287,000.00")
        self.assertContains(response, "Remaining repayment obligations:")

    def test_account_lookup_and_permissions(self):
        self.client.force_login(self.operator)
        response = self.client.get(
            reverse("account_transfer_accounts"), {"member": self.member.pk}
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(self.source.pk, [row["id"] for row in response.json()["sources"]])
        self.operator.user_permissions.remove(
            *Permission.objects.filter(codename__endswith="_accounttransfer")
        )
        self.client.force_login(self.operator)
        self.assertEqual(
            self.client.get(reverse("account_transfer_list")).status_code, 403
        )

    def test_zero_id_edit_cannot_use_add_permission_or_create_a_draft(self):
        self.operator.user_permissions.set(
            Permission.objects.filter(
                content_type__app_label="members", codename="add_accounttransfer"
            )
        )
        actor = get_user_model().objects.get(pk=self.operator.pk)
        self.client.force_login(actor)
        self.assertEqual(
            self.client.get(reverse("account_transfer_create")).status_code, 200
        )
        before = m.AccountTransfer.objects.count()
        url = reverse("account_transfer_edit", args=[0])
        for method in ("get", "post"):
            with self.subTest(method=method):
                self.assertEqual(getattr(self.client, method)(url).status_code, 403)
        with self.assertRaises(PermissionDenied):
            service.save_draft(actor, pk=0, operation_key=uuid4(), **self.values())
        self.assertEqual(m.AccountTransfer.objects.count(), before)

    def test_zero_id_edit_with_change_permission_reports_missing_record(self):
        self.client.force_login(self.operator)
        url = reverse("account_transfer_edit", args=[0])
        for method in ("get", "post"):
            with self.subTest(method=method):
                self.assertEqual(getattr(self.client, method)(url).status_code, 404)
        with self.assertRaises(m.AccountTransfer.DoesNotExist):
            service.save_draft(
                self.operator, pk=0, operation_key=uuid4(), **self.values()
            )
        self.assertFalse(m.AccountTransfer.objects.exists())

    def test_staff_without_transfer_permissions_cannot_access_workflow_routes(self):
        obj = self.draft()
        self.operator.is_staff = True
        self.operator.save(update_fields=["is_staff"])
        self.operator.user_permissions.remove(
            *Permission.objects.filter(codename__endswith="_accounttransfer"),
            *Permission.objects.filter(codename="manage_accounttransferpolicy"),
        )
        self.client.force_login(self.operator)
        for route, args in (
            ("account_transfer_list", []),
            ("account_transfer_history", []),
            ("account_transfer_create", []),
            ("account_transfer_edit", [obj.pk]),
            ("account_transfer_detail", [obj.pk]),
            ("account_transfer_settings", []),
        ):
            for method in ("get", "post"):
                with self.subTest(route=route, method=method):
                    self.assertEqual(
                        getattr(self.client, method)(
                            reverse(route, args=args)
                        ).status_code,
                        403,
                    )

    def test_view_permission_preserves_record_access_without_mutation_rights(self):
        obj = self.draft()
        self.operator.user_permissions.set(
            Permission.objects.filter(
                content_type__app_label="members", codename="view_accounttransfer"
            )
        )
        self.client.force_login(self.operator)
        for route, args in (
            ("account_transfer_list", []),
            ("account_transfer_detail", [obj.pk]),
        ):
            self.assertContains(
                self.client.get(reverse(route, args=args)), obj.reference
            )
        for route, args in (
            ("account_transfer_create", []),
            ("account_transfer_edit", [obj.pk]),
            ("account_transfer_settings", []),
        ):
            for method in ("get", "post"):
                with self.subTest(route=route, method=method):
                    self.assertEqual(
                        getattr(self.client, method)(
                            reverse(route, args=args)
                        ).status_code,
                        403,
                    )
        self.assertEqual(
            self.client.post(
                reverse("account_transfer_action", args=[obj.pk]), {"action": "submit"}
            ).status_code,
            403,
        )
        obj.refresh_from_db()
        self.assertEqual(obj.status, "draft")
        self.assertFalse(obj.source_entry_id)

    def test_full_instalment_payment_preserves_contract(self):
        before = list(
            self.loan.instalments.values_list("principal", "interest", "due_date")
        )
        obj = self.complete(amount=Decimal("18666.67"))
        row = self.loan.instalments.get(number=1)
        self.assertEqual(row.payment_status, "Paid")
        self.assertEqual(obj.loan_repayment.principal, Decimal("16666.67"))
        self.assertEqual(
            before,
            list(
                self.loan.instalments.values_list("principal", "interest", "due_date")
            ),
        )

    def test_insufficient_interest_stays_separate_from_principal(self):
        obj = self.complete(amount=1500)
        self.loan.refresh_from_db()
        row = self.loan.instalments.get(number=1)
        self.assertEqual(
            (obj.loan_repayment.interest, obj.loan_repayment.principal), (1500, 0)
        )
        self.assertEqual(row.interest - row.interest_received, 500)
        self.assertEqual(self.loan.outstanding_principal, 300000)
        self.assertEqual(row.payment_status, "Partially Paid")

    def test_each_active_loan_is_individually_selectable(self):
        self.client.force_login(self.operator)
        data = self.client.get(
            reverse("account_transfer_accounts"), {"member": self.member.pk}
        ).json()
        loans = [
            item["value"]
            for item in data["destinations"]
            if item["value"].startswith("loan:")
        ]
        self.assertCountEqual(
            loans, [f"loan:{self.loan.pk}", f"loan:{self.second_loan.pk}"]
        )
        obj = self.complete(to_loan=self.second_loan, amount=1000)
        self.assertEqual(obj.loan_repayment.loan_id, self.second_loan.pk)
        self.assertFalse(self.loan.postings.exists())

    def test_stale_approval_review_requires_new_allocation_display(self):
        obj = self.draft()
        service.submit(self.operator, obj.pk)
        fingerprint = obj.snapshot["fingerprint"]
        m.PaymentTransaction.objects.create(
            member=self.member,
            payment_type=self.source,
            transaction_date=self.today,
            credit=100,
            created_by=self.admin,
        )
        with self.assertRaises(ValidationError):
            service.decide(
                self.admin, obj.pk, authorization_verified=True, review_hash=fingerprint
            )
        self.assertFalse(self.loan.postings.exists())
        self.client.force_login(self.admin)
        response = self.client.get(reverse("account_transfer_detail", args=[obj.pk]))
        current = response.context["display"]["fingerprint"]
        self.assertNotEqual(current, fingerprint)
        response = self.client.post(
            reverse("account_transfer_action", args=[obj.pk]),
            {
                "action": "approve",
                "authorization_verified": "on",
                "review_hash": current,
            },
        )
        self.assertEqual(response.status_code, 302)
        obj.refresh_from_db()
        self.assertEqual(obj.status, "completed")

    def test_required_documents_and_private_download(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        service.save_policy(
            self.admin,
            self.source,
            allow_source=True,
            allow_edcs_recovery=True,
            require_documents=True,
        )
        obj = self.draft()
        with self.assertRaises(ValidationError):
            service.submit(self.operator, obj.pk)
        document = SimpleUploadedFile(
            "recovery.pdf", b"%PDF-1.7\nAuthorised recovery", content_type="text/plain"
        )
        service.save_draft(
            self.operator,
            pk=obj.pk,
            operation_key=obj.operation_key,
            document=document,
            **self.values(),
        )
        service.submit(self.operator, obj.pk)
        response = self.client.get(
            reverse("account_transfer_document", args=[obj.documents.get().pk])
        )
        self.assertEqual(response.status_code, 302)
        self.client.force_login(self.operator)
        response = self.client.get(
            reverse("account_transfer_document", args=[obj.documents.get().pk])
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertIn("attachment", response["Content-Disposition"])
        self.assertIn("no-store", response["Cache-Control"])

    def test_payable_sources_require_explicit_policy(self):
        parent = m.AccountType.objects.create(
            name="Transfer base deposit", create_interest_payable=True
        )
        deposit = m.PaymentType.objects.create(
            name="Transfer main deposit", account_type=parent
        )
        account = deposit.interest_payable_sub_account
        m.PaymentTransaction.objects.create(
            member=self.member,
            payment_type=account,
            transaction_date=self.today,
            credit=20000,
            created_by=self.admin,
        )
        with self.assertRaises(ValidationError):
            self.draft(from_account=account)
        service.save_policy(
            self.admin, account, allow_source=True, allow_edcs_recovery=True
        )
        obj = self.complete(from_account=account)
        self.assertEqual(obj.source_entry.payment_type_id, account.pk)

    def test_foreign_loan_or_unregistered_account_is_rejected(self):
        account = m.PaymentType.objects.create(name="Other member deposit")
        with self.assertRaises(ValidationError):
            self.draft(from_account=account)
        from .test_ledger_access import LedgerAccessTests

        # Use a different active member/ledger from the existing scope fixture.
        from types import SimpleNamespace

        scope = SimpleNamespace()
        LedgerAccessTests.setUpTestData.__func__(scope)
        scope.own, scope.other = scope.rows
        scope.user = scope.own["user"]
        foreign = scope.own["member"]
        loan = loan_services.record_department_loan(
            self.admin,
            member=foreign,
            loan_name=self.product,
            account_number="FOREIGN",
            amount=12000,
            period_months=12,
            rate_frequency="monthly",
            monthly_principal=1000,
            monthly_interest=100,
            first_repayment_date=self.today,
        )
        with self.assertRaises(ValidationError):
            service.preview(
                self.admin, **self.values(member=foreign, to_loan=self.loan, amount=100)
            )
        with self.assertRaises(PermissionDenied):
            service.preview(
                scope.user,
                **self.values(member=scope.other["member"], to_loan=loan, amount=100),
            )

    def test_normal_debit_credit_cannot_bypass_transfer_reversal_approval(self):
        obj = self.complete(False)
        correction = m.PaymentTransaction(
            member=self.member,
            payment_type=self.source,
            transaction_date=self.today,
            credit=obj.amount,
            reverses=obj.source_entry,
            description="Bypass attempt",
            created_by=self.admin,
        )
        with self.assertRaises(ValidationError):
            correction.full_clean()
        with self.assertRaises(ValidationError):
            correction.save()

    def test_full_loan_recovery_and_reversal_reopen_the_loan(self):
        m.PaymentTransaction.objects.create(
            member=self.member,
            payment_type=self.source,
            transaction_date=self.today,
            credit=200000,
            created_by=self.admin,
        )
        amount = self.loan.outstanding_total
        obj = self.complete(amount=amount)
        self.loan.refresh_from_db()
        self.assertEqual(self.loan.status, "settled")
        self.assertEqual(self.loan.outstanding_total, 0)
        service.request_reversal(
            self.operator, obj.pk, day=self.today, reason="Approved correction"
        )
        service.decide_reversal(self.admin, obj.pk)
        self.loan.refresh_from_db()
        self.assertEqual(self.loan.outstanding_total, amount)
        self.assertEqual(self.loan.outstanding_principal, 300000)

    def test_policy_settings_and_approval_order(self):
        self.client.force_login(self.admin)
        url = reverse("account_transfer_settings")
        self.assertEqual(self.client.get(url).status_code, 200)
        response = self.client.post(
            url,
            {
                "action": "policy",
                "account": self.source.pk,
                "allow_source": "on",
                "allow_destination": "on",
                "allow_edcs_recovery": "on",
                "minimum_balance": "1000",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.source.transfer_policy.minimum_balance, 1000)
        payload = {
            "action": "levels",
            "levels-TOTAL_FORMS": 2,
            "levels-INITIAL_FORMS": 0,
            "levels-MAX_NUM_FORMS": 20,
            "levels-MIN_NUM_FORMS": 0,
        }
        for index, position in enumerate((2, 1)):
            payload.update(
                {
                    f"levels-{index}-position": position,
                    f"levels-{index}-name": f"Level {position}",
                    f"levels-{index}-approvers": [self.admin.pk],
                    f"levels-{index}-allow_rejection": "on",
                }
            )
        response = self.client.post(url, payload)
        self.assertEqual(response.status_code, 302)
        hierarchy = m.ApprovalHierarchy.objects.get(module="accounttransfer")
        self.assertEqual(
            list(hierarchy.levels.order_by("position").values_list("name", flat=True)),
            ["Level 1", "Level 2"],
        )
        self.assertFalse(hierarchy.levels.filter(allow_self_approval=True).exists())
        self.assertEqual(self.client.get(url).status_code, 200)


class AccountTransferConcurrencyTests(TransactionTestCase):
    def setUp(self):
        AccountTransferTests.setUpTestData.__func__(self)

    values = AccountTransferTests.values
    draft = AccountTransferTests.draft

    def test_simultaneous_approval_posts_one_repayment(self):
        from .test_loans import LoanConcurrencyTests

        obj = self.draft()
        service.submit(self.operator, obj.pk)
        results = LoanConcurrencyTests.parallel(
            self,
            lambda actor: service.decide(actor, obj.pk, authorization_verified=True).pk,
        )
        self.assertEqual(results[0], results[1])
        self.assertEqual(self.loan.postings.count(), 1)
        self.assertEqual(m.PaymentTransaction.objects.filter(debit__gt=0).count(), 1)

    def test_competing_transfers_cannot_overspend_special_deposit(self):
        from .test_loans import LoanConcurrencyTests

        objects = [self.draft(False, amount=100000) for _ in range(2)]
        for obj in objects:
            service.submit(self.operator, obj.pk)
        from threading import Lock

        guard = Lock()
        pending = list(objects)

        def approve(actor):
            with guard:
                obj = pending.pop()
            try:
                service.decide(actor, obj.pk)
                return "completed"
            except ValidationError:
                return "insufficient"

        results = LoanConcurrencyTests.parallel(self, approve)
        self.assertCountEqual(results, ["completed", "insufficient"])
        self.assertEqual(
            m.AccountTransfer.objects.filter(status="completed").count(), 1
        )
        self.assertEqual(member_balances(self.member, self.today)["total"], "150000.00")
