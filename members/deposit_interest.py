"""Monthly eligibility, quarterly payable postings and legacy annual capitalization."""

from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
import hashlib
import json

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.db.models.deletion import ProtectedError
from django.utils import timezone
from .currency import format_currency

from .models import (
    DepositInterestYear,
    DepositInterestQuarter,
    Member,
    OpeningBalanceAmount,
    PaymentTransaction,
    PaymentType,
)
from .transaction_balances import balance_report
from .interest_calculations import eligible_month_interest

ZERO = Decimal("0.00")
PENNY = Decimal("0.01")


def add_months(day, months):
    index = day.year * 12 + day.month - 1 + months
    return date(index // 12, index % 12 + 1, 1)


def financial_year_start(year):
    return date(year, settings.FINANCIAL_YEAR_START_MONTH, 1)


def current_financial_year(today=None):
    today = today or timezone.localdate()
    return today.year - (today.month < settings.FINANCIAL_YEAR_START_MONTH)


def interest_report(members, start, *, payment_type=None, as_of=None):
    """Read-only bulk calculation. Callers supply a branch-scoped member queryset.

    A missing month-end before the account exists is zero. Negative balances earn
    zero interest. Only fully completed quarters contribute to annual interest.
    Posted years always display their immutable snapshot, never a live revaluation.
    """
    as_of = as_of or timezone.localdate()
    end = add_months(start, 12) - timedelta(days=1)
    through = min(as_of, end)
    if through < start:
        return []
    month_ends = [
        add_months(start, index).replace(
            day=monthrange(
                add_months(start, index).year, add_months(start, index).month
            )[1]
        )
        for index in range(12)
    ]
    monthly = []
    identities = {}
    for day in month_ends:
        values = {}
        if day <= through:
            for item in balance_report(members, None, day, payment_type=payment_type):
                key = (item["member_id"], item["payment_type_id"])
                values[key] = item["final_balance"]
                identities[key] = item
        monthly.append(values)
    closing = {}
    account_totals = {}
    for item in balance_report(members, start, through, payment_type=payment_type):
        key = (item["member_id"], item["payment_type_id"])
        identities[key] = item
        closing[key] = item["final_balance"]
        account_totals[key] = item
    saved = DepositInterestYear.objects.filter(
        member__in=members, year_start=start
    ).select_related("member", "payment_type")
    if payment_type:
        saved = saved.filter(payment_type=payment_type)
    snapshots = {(item.member_id, item.payment_type_id): item for item in saved}
    quarter_history = {
        (item.year_id, item.number): item
        for item in DepositInterestQuarter.objects.filter(
            year_id__in=[item.pk for item in snapshots.values()]
        )
    }
    for key, item in snapshots.items():
        identities.setdefault(
            key,
            {
                "member_id": item.member_id,
                "member_no": item.member.member_no,
                "full_name": item.member.full_name,
                "payment_type_id": item.payment_type_id,
                "payment_type_name": item.payment_type.name,
                "is_active": item.payment_type.is_active,
            },
        )
    types = PaymentType.objects.in_bulk({key[1] for key in identities})
    pension_dates = dict(members.values_list("pk", "pension_date"))
    rows = []
    for key, identity in identities.items():
        previous = snapshots.get(key)
        if previous and previous.posted_at:
            record = previous
        else:
            account = types[key[1]]
            # Linked payable deposits always use three-month periods. Other
            # deposits use this calculator only when configured as quarterly.
            if (
                account.interest_frequency != PaymentType.InterestFrequency.QUARTERLY
                and not account.interest_payable_sub_account_id
            ) or account.account_type.kind in ("loan", "interest_payable"):
                continue
            # The saved relationship controls accounting even if auto-creation is disabled later.
            payable = account.interest_payable_sub_account
            if payable:
                account.validate_payable_relationship()
            # Once the year ends, retain its last saved annual rate. A new year's
            # bank rate must not revalue the previous year's accrued interest.
            rate = (
                previous.annual_rate
                if previous and end < as_of
                else types[key[1]].interest_rate
            )
            quarters = []
            total = ZERO
            for quarter in range(4):
                first = quarter * 3
                complete = month_ends[first + 2] <= through
                months = [
                    {
                        "date": month_ends[index].isoformat(),
                        "balance": (
                            str(monthly[index].get(key, ZERO))
                            if month_ends[index] <= through
                            else None
                        ),
                    }
                    for index in range(first, first + 3)
                ]
                minimum, eligible_months, amount = (
                    eligible_month_interest([item["balance"] for item in months], rate)
                    if complete
                    else (None, None, ZERO)
                )
                pension_date = pension_dates.get(key[0])
                excluded = bool(
                    pension_date
                    and add_months(start, first)
                    <= pension_date
                    <= month_ends[first + 2]
                )
                if complete and excluded:
                    amount = ZERO
                frozen = (
                    quarter_history.get((previous.pk, quarter + 1))
                    if previous
                    else None
                )
                if frozen:
                    snapshot = quarter_snapshot(frozen)
                    total += frozen.interest
                    quarters.append(snapshot)
                    continue
                total += amount
                quarters.append(
                    {
                        "number": quarter + 1,
                        "period_start": add_months(start, first).isoformat(),
                        "period_end": month_ends[first + 2].isoformat(),
                        "annual_rate": str(rate),
                        "eligible_months": eligible_months,
                        "posted": False,
                        "months": months,
                        "complete": complete,
                        "minimum": str(minimum) if complete else None,
                        "interest": str(amount) if complete else None,
                        "excluded": excluded,
                        "exclusion_reason": (
                            f"Member pension date on {pension_date.isoformat()}"
                            if excluded
                            else ""
                        ),
                    }
                )
            principal = closing.get(key, ZERO)
            totals = account_totals.get(key, {})
            record = previous or DepositInterestYear(
                member_id=key[0], payment_type_id=key[1], year_start=start
            )
            for name, value in {
                "year_opening_balance": totals.get("brought_forward", ZERO),
                "opening_effective_on": totals.get("effective_date_from") or start,
                "period_debit": totals.get("total_debit", ZERO),
                "period_credit": totals.get("total_credit", ZERO),
                "year_end": end,
                "annual_rate": rate,
                "quarters": quarters,
                "calculated_through": through,
                "annual_interest": total,
                "closing_balance": principal,
                "next_opening_balance": principal if payable else principal + total,
                "interest_payable_account": payable,
            }.items():
                setattr(record, name, value)
        rows.append(
            {
                **identity,
                "record": record,
                "quarterly_rate": record.annual_rate / Decimal("4"),
                "can_post": not record.posted_at
                and (
                    any(
                        q.get("period_end", end.isoformat()) < as_of.isoformat()
                        and not q.get("posted")
                        and q["complete"]
                        for q in record.quarters
                    )
                    if record.interest_payable_account_id
                    else end < as_of
                ),
                "next_year_start": end + timedelta(days=1),
            }
        )
    return sorted(
        rows,
        key=lambda row: (row["member_no"], row["member_id"], row["payment_type_name"]),
    )


@transaction.atomic
def save_interest_year(member, payment_type, start, *, today=None):
    if (
        start.day != 1
        or start.month != settings.FINANCIAL_YEAR_START_MONTH
        or not 1900 <= start.year <= 9998
    ):
        raise ValidationError("Choose the configured financial-year start date.")
    Member.objects.select_for_update().get(pk=member.pk)
    existing = DepositInterestYear.objects.filter(
        member=member, payment_type=payment_type, year_start=start
    ).first()
    if existing and existing.posted_at:
        return existing
    rows = interest_report(
        Member.objects.filter(pk=member.pk),
        start,
        payment_type=payment_type,
        as_of=today,
    )
    if not rows:
        raise ValidationError(
            "This account has no opening balance or transactions in this financial year."
        )
    record = rows[0]["record"]
    if DepositInterestYear.objects.filter(
        member=member,
        payment_type=payment_type,
        posted_at__isnull=False,
        year_end__gte=start,
        year_start__lte=record.year_end,
    ).exists():
        raise ValidationError(
            "This financial year overlaps an already posted interest year."
        )
    record.full_clean()
    record.save()
    return record


def calculation_fingerprint(record):
    values = {
        name: str(getattr(record, name, None))
        for name in (
            "member_id",
            "payment_type_id",
            "interest_payable_account_id",
            "year_start",
            "year_end",
            "annual_rate",
            "annual_interest",
            "closing_balance",
            "next_opening_balance",
            "year_opening_balance",
            "opening_effective_on",
            "period_credit",
            "period_debit",
        )
    }
    # Posting metadata is not part of the reviewed economic calculation. Keep
    # year-close fingerprints stable when the same figures become posted history.
    values["quarters"] = [
        {
            key: value
            for key, value in quarter.items()
            if key not in {"posted", "posted_at", "ledger_transaction_id"}
        }
        for quarter in record.quarters
    ]
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


@transaction.atomic
def post_interest_year(pk, *, actor=None, today=None, expected_fingerprint=None):
    record = DepositInterestYear.objects.get(pk=pk)
    Member.objects.select_for_update().get(pk=record.member_id)
    PaymentType.objects.select_for_update().get(pk=record.payment_type_id)
    if actor is not None:
        from .permissions import require_member_access

        require_member_access(actor, record.member_id, lock=True)
    record = (
        DepositInterestYear.objects.select_for_update()
        .select_related("member", "payment_type")
        .get(pk=pk)
    )
    if record.posted_at:
        return record
    today = today or timezone.localdate()
    if today <= record.year_end:
        raise ValidationError(
            "Annual interest can be posted only after the financial year has ended."
        )
    others = DepositInterestYear.objects.filter(
        member_id=record.member_id, payment_type_id=record.payment_type_id
    ).exclude(pk=record.pk)
    if others.filter(
        year_start__gt=record.year_start, posted_at__isnull=False
    ).exists():
        raise ValidationError(
            "A later year is already posted. Earlier interest cannot be inserted retrospectively."
        )
    if others.filter(year_start__lt=record.year_start, posted_at__isnull=True).exists():
        raise ValidationError(
            "Post or remove earlier draft interest years before closing this year."
        )
    from .year_end_services import validate_previous_close, validate_account_year

    record = save_interest_year(
        record.member, record.payment_type, record.year_start, today=today
    )
    validate_account_year(record)
    validate_previous_close(record, others)
    if (
        expected_fingerprint is not None
        and calculation_fingerprint(record) != expected_fingerprint
    ):
        raise ValidationError(
            "Balances or the annual rate changed after your review. Review the year-end calculation again before posting."
        )
    if record.interest_payable_account_id:
        post_interest_quarters(record.pk, actor=actor, today=today)
        record = save_interest_year(
            record.member, record.payment_type, record.year_start, today=today
        )
        record.posted_at = timezone.now()
        record.posted_by = actor
        record.save()
        return record
    if record.annual_interest > ZERO:
        if record.annual_interest > Decimal("9999999999.99"):
            raise ValidationError(
                "Annual interest exceeds the ledger entry limit. Contact an administrator."
            )
        entry = PaymentTransaction(
            source=PaymentTransaction.Source.INTEREST,
            member=record.member,
            payment_type=record.interest_payable_account or record.payment_type,
            transaction_date=record.year_end,
            credit=record.annual_interest,
            created_by=actor,
            reference=f"INTEREST-{record.year_start.isoformat()}",
            description=f"Annual deposit interest: eligible monthly minimum balances, {record.annual_rate}% annual rate; each eligible month earns 1/12 of the annual rate.",
        )
        entry._annual_interest_posting = True
        entry.full_clean()
        entry.save()
        record.ledger_transaction = entry
    record.posted_at = timezone.now()
    record.posted_by = actor
    record.save()
    return record


def _closed_years(member_id, payment_type_id=None):
    records = DepositInterestYear.objects.filter(
        member_id=member_id, posted_at__isnull=False
    )
    return (
        records.filter(payment_type_id=payment_type_id) if payment_type_id else records
    )


def _closed_quarters(member_id, payment_type_id=None):
    records = DepositInterestQuarter.objects.filter(member_id=member_id)
    if payment_type_id:
        records = records.filter(
            Q(payment_type_id=payment_type_id) | Q(payable_account_id=payment_type_id)
        )
    return records


def guard_interest_transaction(entry, *, deleting=False):
    if not entry.member_id or not entry.payment_type_id or not entry.transaction_date:
        return
    if entry.pk and (
        DepositInterestYear.objects.filter(
            ledger_transaction_id=entry.pk, posted_at__isnull=False
        ).exists()
        or DepositInterestQuarter.objects.filter(
            ledger_transaction_id=entry.pk
        ).exists()
    ):
        raise ValidationError(
            "Posted interest transactions cannot be edited or deleted through Debit / Credit."
        )
    original = (
        PaymentTransaction.objects.filter(pk=entry.pk).first() if entry.pk else None
    )
    for candidate in (entry, original):
        if candidate and (
            _closed_years(candidate.member_id, candidate.payment_type_id)
            .filter(year_end__gte=candidate.transaction_date)
            .exists()
            or _closed_quarters(candidate.member_id, candidate.payment_type_id)
            .filter(period_end__gte=candidate.transaction_date)
            .exists()
        ):
            if (
                not deleting
                and original
                and all(
                    getattr(original, name) == getattr(entry, name)
                    for name in (
                        "member_id",
                        "payment_type_id",
                        "transaction_date",
                        "debit",
                        "credit",
                    )
                )
            ):
                return
            raise ValidationError(
                "This account's interest year or quarter is closed. Its earlier amounts and dates cannot be changed."
            )


def guard_interest_opening(balance):
    if not balance.member_id:
        return
    original = (
        type(balance).objects.filter(pk=balance.pk).first() if balance.pk else None
    )
    protected = (
        _closed_years(balance.member_id).exists()
        or _closed_quarters(balance.member_id).exists()
        or (
            original
            and (
                _closed_years(original.member_id).exists()
                or _closed_quarters(original.member_id).exists()
            )
        )
    )
    if protected and (
        original is None
        or original.balance_date != balance.balance_date
        or original.member_id != balance.member_id
    ):
        raise ValidationError(
            "The opening date is protected by a posted interest year."
        )


def guard_interest_opening_amount(amount, *, deleting=False):
    original = (
        OpeningBalanceAmount.objects.filter(pk=amount.pk).first() if amount.pk else None
    )
    protected = _closed_years(
        amount.opening_balance.member_id, amount.payment_type_id
    ).exists() or (
        original
        and _closed_years(
            original.opening_balance.member_id, original.payment_type_id
        ).exists()
    )
    protected = (
        protected
        or _closed_quarters(
            amount.opening_balance.member_id, amount.payment_type_id
        ).exists()
        or (
            original
            and _closed_quarters(
                original.opening_balance.member_id, original.payment_type_id
            ).exists()
        )
    )
    if not protected:
        return
    if (
        deleting
        or original is None
        or original.amount != amount.amount
        or original.opening_balance_id != amount.opening_balance_id
        or original.payment_type_id != amount.payment_type_id
    ):
        raise ValidationError(
            "This opening amount is protected by a posted interest year."
        )


def protect_interest_opening_delete(balance):
    if (
        _closed_years(balance.member_id).exists()
        or _closed_quarters(balance.member_id).exists()
    ):
        raise ProtectedError(
            "Opening balances are protected by a posted interest year.", [balance]
        )


def guard_member_pension(member):
    """Pension dates may not rewrite an already posted year's eligibility."""
    if not member.pk:
        return
    previous = Member.objects.filter(pk=member.pk).values("pension_date").first()
    if previous is None:
        return
    field = Member._meta.get_field("pension_date")
    new_date = field.to_python(member.pension_date)
    old_date = previous["pension_date"]
    if new_date == old_date:
        return
    for day in (old_date, new_date):
        if day and (
            DepositInterestYear.objects.filter(
                member_id=member.pk,
                posted_at__isnull=False,
                year_start__lte=day,
                year_end__gte=day,
            ).exists()
            or DepositInterestQuarter.objects.filter(
                member_id=member.pk, period_start__lte=day, period_end__gte=day
            ).exists()
        ):
            raise ValidationError(
                {
                    "pension_date": "The pension date would change a posted interest year and cannot be changed."
                }
            )


def quarter_snapshot(record):
    """Display the exact posted calculation even after rates/configuration change."""
    return {
        "number": record.number,
        "period_start": record.period_start.isoformat(),
        "period_end": record.period_end.isoformat(),
        "annual_rate": str(record.annual_rate),
        "months": record.months,
        "complete": True,
        "eligible_months": record.eligible_months,
        "minimum": str(record.calculation_balance),
        "interest": str(record.interest),
        "excluded": record.excluded,
        "exclusion_reason": record.exclusion_reason,
        "posted": True,
        "posted_at": record.posted_at.isoformat(),
        "ledger_transaction_id": record.ledger_transaction_id,
    }


@transaction.atomic
def post_interest_quarter(pk, number, *, actor=None, today=None):
    """Calculate, snapshot and credit one completed quarter exactly once."""
    from .ledger_tracking import ledger_actor

    token = ledger_actor.set(actor) if actor is not None else None
    try:
        return _post_interest_quarter(pk, number, actor=actor, today=today)
    finally:
        if token is not None:
            ledger_actor.reset(token)


def _post_interest_quarter(pk, number, *, actor, today):
    if number not in (1, 2, 3, 4):
        raise ValidationError("Choose a quarter between 1 and 4.")
    today = today or timezone.localdate()
    record = DepositInterestYear.objects.get(pk=pk)
    Member.objects.select_for_update().get(pk=record.member_id)
    if actor is not None:
        from .permissions import require_member_access, require_permission

        require_permission(actor, DepositInterestYear, "change")
        require_member_access(actor, record.member_id, lock=True)
    record = (
        DepositInterestYear.objects.select_for_update()
        .select_related("member", "payment_type")
        .get(pk=pk)
    )
    existing = DepositInterestQuarter.objects.filter(year=record, number=number).first()
    if existing:
        return existing
    if record.posted_at:
        raise ValidationError(
            "This interest year is already posted. Its history cannot be posted again."
        )
    account = PaymentType.objects.select_for_update().get(pk=record.payment_type_id)
    account.validate_payable_relationship()
    if not account.interest_payable_sub_account_id:
        raise ValidationError(
            "Quarterly posting requires a linked interest payable account."
        )
    if account.account_type.kind != "deposit":
        raise ValidationError(
            "Only quarterly deposit accounts can post payable interest."
        )
    start = add_months(record.year_start, (number - 1) * 3)
    end = add_months(start, 3) - timedelta(days=1)
    if today <= end:
        raise ValidationError(
            "Post interest only after all three month-end balances are final."
        )
    if (
        number > 1
        and not DepositInterestQuarter.objects.filter(
            year=record, number=number - 1
        ).exists()
    ):
        raise ValidationError(
            "Post earlier quarters first, including zero-interest quarters."
        )
    if DepositInterestQuarter.objects.filter(
        member_id=record.member_id,
        payment_type=account,
        period_start__lte=end,
        period_end__gte=start,
    ).exists():
        raise ValidationError(
            "This interest period overlaps a previously posted quarter."
        )
    if DepositInterestYear.objects.filter(
        member_id=record.member_id,
        payment_type=account,
        posted_at__isnull=False,
        year_start__lte=end,
        year_end__gte=start,
    ).exists():
        raise ValidationError("This period already belongs to a posted interest year.")
    earlier = DepositInterestYear.objects.filter(
        member_id=record.member_id,
        payment_type=account,
        year_start__lt=record.year_start,
        posted_at__isnull=True,
    )
    if earlier.exists():
        raise ValidationError(
            "Close earlier draft interest years before posting this quarter."
        )
    record = save_interest_year(record.member, account, record.year_start, today=today)
    quarter = record.quarters[number - 1]
    amount = Decimal(quarter["interest"])
    entry = None
    if amount > ZERO:
        if amount > Decimal("9999999999.99"):
            raise ValidationError("Quarterly interest exceeds the ledger entry limit.")
        entry = PaymentTransaction(
            member=record.member,
            payment_type=account.interest_payable_sub_account,
            transaction_date=end,
            credit=amount,
            source=PaymentTransaction.Source.INTEREST,
            reference=f"INTEREST-{account.pk}-{start.isoformat()}",
            description=f"Quarterly interest for {account.name}: minimum LKR {format_currency(quarter['minimum'])}, annual rate {quarter['annual_rate']}%, {quarter['eligible_months']}/12 eligible months ({start} to {end}).",
            created_by=actor,
        )
        entry._quarter_interest_posting = True
        entry.full_clean()
        entry.save()
    result = DepositInterestQuarter.objects.create(
        year=record,
        member=record.member,
        payment_type=account,
        payable_account=account.interest_payable_sub_account,
        number=number,
        period_start=start,
        period_end=end,
        months=quarter["months"],
        eligible_months=quarter["eligible_months"],
        calculation_balance=Decimal(quarter["minimum"]),
        annual_rate=Decimal(quarter["annual_rate"]),
        interest=amount,
        excluded=quarter["excluded"],
        exclusion_reason=quarter["exclusion_reason"],
        ledger_transaction=entry,
        posted_by=actor,
    )
    save_interest_year(record.member, account, record.year_start, today=today)
    return result


@transaction.atomic
def post_interest_quarters(pk, *, actor=None, today=None, expected_fingerprint=None):
    """Post all completed quarters; retries return without duplicate credits."""
    today = today or timezone.localdate()
    record = DepositInterestYear.objects.get(pk=pk)
    Member.objects.select_for_update().get(pk=record.member_id)
    PaymentType.objects.select_for_update().get(pk=record.payment_type_id)
    if actor is not None:
        from .permissions import require_member_access, require_permission

        require_permission(actor, DepositInterestYear, "change")
        require_member_access(actor, record.member_id, lock=True)
    if record.posted_at:
        return record
    record = save_interest_year(
        record.member, record.payment_type, record.year_start, today=today
    )
    if not record.interest_payable_account_id:
        raise ValidationError("Select a deposit with an associated payable account.")
    if (
        expected_fingerprint is not None
        and calculation_fingerprint(record) != expected_fingerprint
    ):
        raise ValidationError(
            "Balances, rates or interest history changed after review. Review the quarterly calculation again."
        )
    for quarter in record.quarters:
        if quarter["complete"] and date.fromisoformat(quarter["period_end"]) < today:
            post_interest_quarter(pk, quarter["number"], actor=actor, today=today)
    return DepositInterestYear.objects.get(pk=pk)
