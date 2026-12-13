"""Approval-controlled paired internal postings; loans use loan_services exclusively."""

from contextlib import contextmanager
from datetime import date
from decimal import Decimal
from uuid import uuid5
from django import forms
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from . import models as m, loan_services
from .account_transfer_models import transfer_write
from .approval_services import digest, encode
from .contribution_services import received_money
from .financial_eligibility import require_active_member
from .ledger_tracking import ledger_actor
from .permissions import district_records, require_member_access, require_permission
from .transaction_balances import account_statement

ZERO = Decimal("0.00")


@contextmanager
def writing(actor):
    token = transfer_write.set(True)
    who = ledger_actor.set(actor)
    try:
        yield
    finally:
        transfer_write.reset(token)
        ledger_actor.reset(who)


def permission(actor, code):
    if not actor or not actor.is_active or not actor.has_perm("members." + code):
        raise PermissionDenied(
            "The relevant Account-to-Account Transfer permission is required."
        )


def visible(actor):
    current = district_records(actor, m.AccountTransfer).values("pk")
    historical = district_records(actor, m.MemberLedger).values("pk")
    return m.AccountTransfer.objects.filter(
        Q(pk__in=current)
        | Q(ledger_id__in=historical, status__in=("completed", "reversed"))
    )


def _member(actor, pk):
    member = district_records(actor, m.Member).select_for_update().filter(pk=pk).first()
    if member is None:
        raise PermissionDenied("This member is outside your ledger access.")
    require_member_access(actor, member, lock=True)
    require_active_member(member)
    return member


def _get(actor, pk):
    obj = visible(actor).get(pk=pk)
    _member(actor, obj.member_id)
    return (
        visible(actor)
        .select_for_update(of=("self",))
        .select_related("member", "ledger", "from_account", "to_account", "to_loan")
        .get(pk=pk)
    )


def _day(value):
    day = forms.DateField().clean(value)
    if day > timezone.localdate():
        raise ValidationError("Transfer date cannot be in the future.")
    return day


def accounts(member):
    ids = set(
        m.PaymentPlanAmount.objects.filter(plan__member=member).values_list(
            "payment_type_id", flat=True
        )
    )
    ids.update(
        m.OpeningBalanceAmount.objects.filter(
            opening_balance__member=member
        ).values_list("payment_type_id", flat=True)
    )
    ids.update(
        m.PaymentTransaction.objects.filter(member=member).values_list(
            "payment_type_id", flat=True
        )
    )
    return (
        m.PaymentType.objects.filter(
            pk__in=ids, is_active=True, account_type__is_active=True
        )
        .filter(Q(branch__isnull=True) | Q(branch_id=member.district_id))
        .select_related("account_type", "transfer_policy")
        .order_by("name", "pk")
    )


def _policy(account):
    policy = getattr(account, "transfer_policy", None)
    deposit = account.account_type.kind == "deposit"
    return dict(
        allow_source=policy.allow_source if policy else deposit,
        allow_destination=policy.allow_destination if policy else deposit,
        frozen=policy.frozen if policy else False,
        minimum=policy.minimum_balance if policy else ZERO,
        recovery=policy.allow_edcs_recovery if policy else deposit,
        documents=policy.require_documents if policy else False,
    )


def _eligible(account, source=False, recovery=False):
    policy = _policy(account)
    if (
        account.account_type.kind not in ("deposit", "interest_payable")
        or policy["frozen"]
        or not policy["allow_source" if source else "allow_destination"]
    ):
        raise ValidationError(
            "The selected account is restricted, frozen or not eligible for this transfer."
        )
    if source and m.FixDepositPolicy.objects.filter(payment_type=account).exists():
        raise ValidationError(
            "Fixed deposit withdrawals must follow Fix Deposit servicing; they cannot be bypassed by an account transfer."
        )
    if recovery and not policy["recovery"]:
        raise ValidationError(
            "This source account policy does not permit EDCS loan recovery."
        )
    return policy


def available_balance(member, account, day, minimum=ZERO):
    opening = (
        m.OpeningBalanceAmount.objects.filter(
            opening_balance__member=member, payment_type=account
        )
        .select_related("opening_balance")
        .first()
    )
    if opening and day < opening.opening_balance.balance_date:
        raise ValidationError(
            "The transfer date cannot precede this account opening balance."
        )
    balance = account_statement(member, account, None, day)["final_balance"]
    lowest = balance
    # Reuse the statement's opening-date and running-balance rules. A backdated
    # debit must also leave every later saved balance above the minimum.
    future = account_statement(member, account, None, date.max)
    for entry in future["entries"].order_by("transaction_date", "pk"):
        if entry.transaction_date > day:
            lowest = min(lowest, entry.running_balance)
    return balance, max(ZERO, lowest - minimum)


@transaction.atomic
def preview(
    actor,
    *,
    member,
    transfer_date,
    from_account,
    to_account=None,
    to_loan=None,
    amount,
    initiated_by_edcs=False,
    **unused,
):
    member = _member(actor, member.pk)
    day = _day(transfer_date)
    amount = received_money(amount)
    ledger = member.ledgers.get(status="active")
    if ledger.previous_ledger_id and day < ledger.opened_on:
        raise ValidationError(
            "The transfer date cannot precede the current ledger transfer date."
        )
    source = accounts(member).filter(pk=from_account.pk).first()
    if source is None:
        raise ValidationError(
            "Choose a source account belonging to this member and branch."
        )
    policy = _eligible(source, source=True, recovery=initiated_by_edcs)
    balance, available = available_balance(member, source, day, policy["minimum"])
    if amount > available:
        raise ValidationError(
            "The transfer amount exceeds the available transferable source balance, including later transactions and minimum balance requirements."
        )
    m.PaymentTransaction(
        member=member,
        payment_type=source,
        transaction_date=day,
        debit=amount,
        credit=ZERO,
        source="transfer",
        created_by=actor,
    ).full_clean()
    if bool(to_account) == bool(to_loan):
        raise ValidationError("Choose exactly one destination account.")
    if initiated_by_edcs and not to_loan:
        raise ValidationError("EDCS loan recovery must target the member loan account.")
    loan_details = None
    if to_loan:
        loan = (
            loan_services.visible_loans(actor)
            .filter(
                pk=to_loan.pk,
                member=member,
                is_active=True,
                status__in=("active", "overdue"),
            )
            .first()
        )
        if loan is None:
            raise ValidationError("Choose an active loan belonging to this member.")
        loan_details = loan_services.preview_repayment(
            actor, loan.pk, amount=amount, received_on=day
        )
        destination = f"{loan.loan_name} · {loan.account_number or loan.reference}"
    else:
        target = (
            accounts(member)
            .filter(pk=to_account.pk, account_type__kind="deposit")
            .first()
        )
        if target is None or target.pk == source.pk:
            raise ValidationError(
                "Choose a different deposit account belonging to this member."
            )
        destination_policy = _eligible(target)
        policy["documents"] = policy["documents"] or destination_policy["documents"]
        destination = str(target)
        m.PaymentTransaction(
            member=member,
            payment_type=target,
            transaction_date=day,
            debit=ZERO,
            credit=amount,
            source="transfer",
            created_by=actor,
        ).full_clean()
    result = dict(
        member_id=member.pk,
        member_no=member.member_no,
        member_name=member.full_name,
        ledger_id=ledger.pk,
        ledger_number=ledger.reference,
        transfer_date=str(day),
        from_account_id=source.pk,
        from_name=str(source),
        to_account_id=to_account.pk if to_account else None,
        to_loan_id=to_loan.pk if to_loan else None,
        to_name=destination,
        amount=str(amount),
        source_balance=str(balance),
        available_balance=str(available),
        source_closing_balance=str(balance - amount),
        minimum_balance=str(policy["minimum"]),
        documents_required=policy["documents"],
        initiated_by_edcs=bool(initiated_by_edcs),
        loan=loan_details,
    )
    result["fingerprint"] = digest(result)
    return result


def _event(obj, actor, action, reason=""):
    m.AccountTransferEvent.objects.create(
        transfer=obj,
        actor=actor,
        action=action,
        reason=reason,
        snapshot=encode(
            dict(
                status=obj.status,
                step=obj.approval_step,
                reversal_status=obj.reversal_status,
                reversal_step=obj.reversal_step,
                reference=obj.reference,
                financial=obj.snapshot,
            )
        ),
    )


def _values(obj):
    return dict(
        member=obj.member,
        transfer_date=obj.transfer_date,
        from_account=obj.from_account,
        to_account=obj.to_account,
        to_loan=obj.to_loan,
        amount=obj.amount,
        initiated_by_edcs=obj.initiated_by_edcs,
    )


def review(actor, obj):
    data = preview(actor, **_values(obj))
    if data["ledger_id"] != obj.ledger_id:
        raise ValidationError(
            "The member has changed ledgers. Create a new transfer under the current ledger."
        )
    return data


def _steps():
    policies = m.ApprovalHierarchy.objects.filter(is_active=True)
    hierarchy = (
        policies.filter(module="accounttransfer", action="change").first()
        or policies.filter(module="accounttransfer", action="*").first()
        or policies.filter(module="all_modules", action="change").first()
        or policies.filter(module="all_modules", action="*").first()
    )
    steps = []
    if hierarchy:
        for level in hierarchy.levels.order_by("position", "pk"):
            ids = list(
                level.approvers.filter(is_active=True).values_list("pk", flat=True)
            )
            if not ids:
                raise ValidationError(
                    "Each configured approval level needs an active approver."
                )
            steps.append(
                dict(
                    name=level.name,
                    approvers=ids,
                    allow_rejection=level.allow_rejection,
                )
            )
        if not steps:
            raise ValidationError(
                "Configure at least one account transfer approval level."
            )
    return hierarchy, steps or [
        dict(name="Independent authorised reviewer", approvers=[], allow_rejection=True)
    ]


def _reviewer(actor, steps, step, requester, reject=False, *, allow_admin=False):
    if step >= len(steps):
        raise ValidationError("The required approval steps are already complete.")
    if allow_admin and actor.is_superuser:
        return
    if actor.pk == requester:
        raise PermissionDenied(
            "The requester cannot approve or reject their own transfer or reversal."
        )
    current = steps[step]
    if current["approvers"] and actor.pk not in current["approvers"]:
        raise PermissionDenied("You are not assigned to this approval level.")
    if reject and not current["allow_rejection"]:
        raise PermissionDenied("Rejection is disabled for this approval level.")


@transaction.atomic
def save_draft(actor, *, pk=None, operation_key, document=None, **values):
    permission(
        actor, "change_accounttransfer" if pk is not None else "add_accounttransfer"
    )
    if set(values) != {
        "member",
        "transfer_date",
        "from_account",
        "to_account",
        "to_loan",
        "amount",
        "reason",
        "remarks",
        "initiated_by_edcs",
        "authorization_reference",
    }:
        raise ValidationError(
            "Submit exactly the draft transfer fields; approval and posting fields are service-managed."
        )
    member = _member(actor, values["member"].pk)
    obj = (
        _get(actor, pk)
        if pk is not None
        else m.AccountTransfer.objects.filter(operation_key=operation_key).first()
    )
    if obj and pk is None:
        if obj.requested_by_id != actor.pk or any(
            getattr(obj, key) != value for key, value in values.items()
        ):
            raise ValidationError(
                "This operation key belongs to a different transfer. Start a new draft."
            )
        return obj
    if obj and (obj.status != "draft" or obj.member_id != member.pk):
        raise ValidationError(
            "Only draft transfers may be edited, and the member must stay fixed."
        )
    if obj and obj.requested_by_id != actor.pk:
        raise PermissionDenied(
            "Only the requesting user may edit their draft transfer."
        )
    if not values.get("reason", "").strip():
        raise ValidationError("Enter the mandatory transfer reason.")
    result = preview(actor, **values)
    if obj and obj.ledger_id != result["ledger_id"]:
        raise ValidationError("The member has changed ledgers. Create a new transfer.")
    with writing(actor):
        obj = obj or m.AccountTransfer(
            operation_key=operation_key,
            requested_by=actor,
            member=member,
            ledger_id=result["ledger_id"],
        )
        for key, value in values.items():
            setattr(obj, key, value)
        obj.snapshot = result
        obj.full_clean()
        obj.save()
        if document:
            content = document.read(2 * 1024 * 1024 + 1)
            if len(content) > 2 * 1024 * 1024 or not (
                content.startswith(b"%PDF-")
                or content.startswith(b"\x89PNG\r\n\x1a\n")
                or content.startswith(b"\xff\xd8\xff")
            ):
                raise ValidationError(
                    "Supporting documents must be PDF, PNG or JPEG files no larger than 2 MB."
                )
            mime = (
                "application/pdf"
                if content.startswith(b"%PDF-")
                else "image/png" if content.startswith(b"\x89PNG") else "image/jpeg"
            )
            m.AccountTransferDocument.objects.create(
                transfer=obj,
                filename=document.name[:255],
                content_type=mime,
                content=content,
                uploaded_by=actor,
            )
        _event(obj, actor, "draft_saved", obj.reason)
    return obj


@transaction.atomic
def submit(actor, pk):
    permission(actor, "submit_accounttransfer")
    obj = _get(actor, pk)
    if obj.status == "pending":
        return obj
    if obj.status != "draft":
        raise ValidationError("Only a draft transfer may be submitted.")
    if obj.requested_by_id != actor.pk:
        raise PermissionDenied("Only the requesting user may submit this transfer.")
    data = review(actor, obj)
    if data["documents_required"] and not obj.documents.exists():
        raise ValidationError("This account policy requires supporting documentation.")
    hierarchy, steps = _steps()
    with writing(actor):
        obj.snapshot = data
        obj.hierarchy = hierarchy
        obj.approval_steps = steps
        obj.approval_step = 0
        obj.status = "pending"
        obj.save()
        _event(obj, actor, "submitted", obj.reason)
    return obj


@transaction.atomic
def decide(
    actor,
    pk,
    *,
    reject=False,
    reason="",
    authorization_verified=False,
    review_hash=None,
):
    permission(actor, "reject_accounttransfer" if reject else "approve_accounttransfer")
    obj = _get(actor, pk)
    if obj.status == "completed" and not reject:
        return obj
    if obj.status != "pending":
        raise ValidationError("This transfer is not pending approval.")
    _reviewer(
        actor,
        obj.approval_steps,
        obj.approval_step,
        obj.requested_by_id,
        reject,
        allow_admin=not reject,
    )
    if reject and not reason.strip():
        raise ValidationError("Enter the rejection reason.")
    if not reject and obj.to_loan_id and not authorization_verified:
        raise ValidationError(
            "Confirm that the member authorisation or authorised recovery basis has been verified."
        )
    with writing(actor):
        if reject:
            obj.status = "rejected"
            obj.save()
            _event(obj, actor, "rejected", reason)
            return obj
        obj.snapshot = review(actor, obj)
        if review_hash is not None and review_hash != obj.snapshot["fingerprint"]:
            raise ValidationError(
                "Balances or loan allocations changed. Refresh the transfer review before approving."
            )
        if obj.snapshot["documents_required"] and not obj.documents.exists():
            raise ValidationError(
                "Supporting documents are required by the account policy."
            )
        current = obj.approval_steps[obj.approval_step]
        if actor.is_superuser and (
            obj.requested_by_id == actor.pk
            or (current["approvers"] and actor.pk not in current["approvers"])
        ):
            _event(
                obj,
                actor,
                "administrator_approval",
                reason or "Administrator used full approval privileges for this level.",
            )
        obj.approval_step += 1
        _event(
            obj,
            actor,
            "level_approved",
            reason or "Authorisation/recovery basis verified",
        )
        if obj.approval_step == len(obj.approval_steps):
            obj.status = "approved"
            obj.approved_by = actor
            obj.approved_at = timezone.now()
            obj.save()
            _post(actor, obj)
        else:
            obj.save()
    return obj


def _entry(
    actor,
    obj,
    account,
    *,
    debit=ZERO,
    credit=ZERO,
    day=None,
    reverses=None,
    description="",
):
    require_permission(actor, m.PaymentTransaction, "add")
    entry = m.PaymentTransaction(
        source="transfer",
        member=obj.member,
        payment_type=account,
        transaction_date=day or obj.transfer_date,
        debit=debit,
        credit=credit,
        reference=obj.reference,
        description=description or obj.reason,
        created_by=actor,
        reverses=reverses,
    )
    entry.full_clean()
    entry.save()
    return entry


def _post(actor, obj):
    if obj.status != "approved":
        raise ValidationError("Complete approval before posting.")
    obj.source_entry = _entry(actor, obj, obj.from_account, debit=obj.amount)
    if obj.to_loan_id:
        obj.loan_repayment = loan_services.post_repayment(
            actor,
            obj.to_loan_id,
            amount=obj.amount,
            received_on=obj.transfer_date,
            operation_key=uuid5(obj.operation_key, "loan-credit"),
            confirmed=True,
            reference=obj.reference,
            remarks=obj.reason,
            source_module="account_transfer",
        )
    else:
        obj.destination_entry = _entry(actor, obj, obj.to_account, credit=obj.amount)
    obj.status = "completed"
    obj.completed_at = timezone.now()
    obj.save()
    _event(obj, actor, "completed", obj.reason)


@transaction.atomic
def request_reversal(actor, pk, *, day, reason):
    permission(actor, "reverse_accounttransfer")
    obj = _get(actor, pk)
    if obj.status != "completed" or obj.reversal_status in (
        "pending",
        "approved",
        "completed",
    ):
        raise ValidationError(
            "Only a completed transfer without an active reversal can be reversed."
        )
    day = _day(day)
    if day < obj.transfer_date:
        raise ValidationError("A reversal cannot predate the original transfer.")
    if not reason.strip():
        raise ValidationError("Enter the mandatory reversal reason.")
    _, steps = _steps()
    with writing(actor):
        obj.reversal_status = "pending"
        obj.reversal_date = day
        obj.reversal_reason = reason
        obj.reversal_requested_by = actor
        obj.reversal_steps = steps
        obj.reversal_step = 0
        obj.save()
        _event(obj, actor, "reversal_requested", reason)
    return obj


@transaction.atomic
def decide_reversal(actor, pk, *, reject=False, reason=""):
    permission(actor, "reject_accounttransfer" if reject else "approve_accounttransfer")
    permission(actor, "reverse_accounttransfer")
    obj = _get(actor, pk)
    if obj.status == "reversed":
        return obj
    if obj.status != "completed" or obj.reversal_status != "pending":
        raise ValidationError("This reversal is not pending approval.")
    _reviewer(
        actor,
        obj.reversal_steps,
        obj.reversal_step,
        obj.reversal_requested_by_id,
        reject,
    )
    if reject and not reason.strip():
        raise ValidationError("Enter a rejection reason.")
    with writing(actor):
        if reject:
            obj.reversal_status = "rejected"
            obj.save()
            _event(obj, actor, "reversal_rejected", reason)
            return obj
        obj.reversal_step += 1
        _event(obj, actor, "reversal_level_approved", reason)
        if obj.reversal_step < len(obj.reversal_steps):
            obj.save()
            return obj
        if obj.to_account_id:
            policy = _eligible(obj.to_account, source=True)
            _, available = available_balance(
                obj.member, obj.to_account, obj.reversal_date, policy["minimum"]
            )
            if obj.amount > available:
                raise ValidationError(
                    "The destination no longer has sufficient transferable funds to reverse this transfer."
                )
        _eligible(obj.from_account)
        obj.reversal_status = "approved"
        obj.reversal_approved_by = actor
        obj.save()
        if obj.to_loan_id:
            obj.loan_reversal = loan_services.reverse_transfer_repayment(
                actor,
                obj.to_loan_id,
                obj.loan_repayment_id,
                obj.reversal_date,
                operation_key=uuid5(obj.operation_key, "loan-reversal"),
                transfer_reference=obj.reference,
            )
        else:
            obj.destination_reversal = _entry(
                actor,
                obj,
                obj.to_account,
                debit=obj.amount,
                day=obj.reversal_date,
                reverses=obj.destination_entry,
                description=obj.reversal_reason,
            )
        obj.source_reversal = _entry(
            actor,
            obj,
            obj.from_account,
            credit=obj.amount,
            day=obj.reversal_date,
            reverses=obj.source_entry,
            description=obj.reversal_reason,
        )
        obj.reversal_status = "completed"
        obj.status = "reversed"
        obj.save()
        _event(obj, actor, "reversed", obj.reversal_reason)
    return obj


@transaction.atomic
def save_policy(actor, account, **values):
    permission(actor, "manage_accounttransferpolicy")
    if not district_records(actor, m.PaymentType).filter(pk=account.pk).exists():
        raise PermissionDenied("This account is outside your branch access.")
    m.PaymentType.objects.select_for_update().get(pk=account.pk)
    with writing(actor):
        obj, _ = m.AccountTransferPolicy.objects.get_or_create(account=account)
        for key, value in values.items():
            setattr(obj, key, value)
        obj.full_clean()
        obj.save()
    return obj
