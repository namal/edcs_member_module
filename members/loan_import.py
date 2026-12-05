"""Verified, previewed imports. Each file commits atomically and creates no cash posting."""

import csv
import hashlib
import io
from pathlib import Path
from uuid import uuid5, NAMESPACE_URL
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from .loan_forms import LoanOpeningForm
from .loan_models import LoanMigrationBatch
from .loan_services import permission, writing, create_loan, submit_loan
from .approval_services import encode

HEADERS = (
    "member_no",
    "ledger_number",
    "product_code",
    "existing_reference",
    "amount",
    "period_months",
    "interest_rate",
    "rate_frequency",
    "calculation_method",
    "original_issued_on",
    "migration_date",
    "outstanding_principal",
    "outstanding_interest",
    "outstanding_total",
    "remaining_months",
    "monthly_principal",
    "monthly_interest",
    "monthly_payment",
    "overdue_amount",
    "first_repayment_date",
    "notes",
)
MIGRATION_FIELDS = (
    "existing_reference",
    "original_issued_on",
    "migration_date",
    "outstanding_principal",
    "outstanding_interest",
    "remaining_months",
    "monthly_principal",
    "monthly_interest",
    "overdue_amount",
)


def visible_batches(actor):
    rows = LoanMigrationBatch.objects.all()
    return rows if actor.is_superuser else rows.filter(created_by=actor)


def _read(upload):
    if upload.size > 2 * 1024 * 1024:
        raise ValidationError("Upload a file no larger than 2 MB.")
    data = upload.read()
    suffix = Path(upload.name).suffix.lower()
    if suffix == ".csv":
        try:
            table = list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))
        except (UnicodeError, csv.Error):
            raise ValidationError("Use a UTF-8 CSV file.")
    elif suffix == ".xlsx":
        from openpyxl import load_workbook
        from zipfile import ZipFile, BadZipFile

        try:
            with ZipFile(io.BytesIO(data)) as archive:
                if (
                    sum(item.file_size for item in archive.infolist())
                    > 20 * 1024 * 1024
                ):
                    raise ValidationError("The expanded spreadsheet is too large.")
            book = load_workbook(io.BytesIO(data), read_only=True, data_only=False)
            table = []
            for row in book.active.iter_rows():
                if len(table) > 1001:
                    raise ValidationError("Maximum 1,000 data rows per file.")
                values = []
                for cell in row:
                    if cell.data_type == "f":
                        raise ValidationError(
                            "Replace spreadsheet formulas with verified values before importing."
                        )
                    value = cell.value
                    if hasattr(value, "date"):
                        value = value.date().isoformat()
                    values.append("" if value is None else str(value))
                table.append(values)
            book.close()
        except (BadZipFile, ValueError, KeyError, OSError):
            raise ValidationError("The spreadsheet could not be read.")
    else:
        raise ValidationError("Use CSV or XLSX format.")
    if not table or len(table) > 1001:
        raise ValidationError("Upload a header and 1–1,000 data rows.")
    headers = [str(v or "").strip().lower() for v in table[0]]
    if len(headers) != len(set(headers)) or set(headers) != set(HEADERS):
        raise ValidationError("Use the supplied column headers exactly.")
    records = []
    for number, row in enumerate(table[1:], 2):
        if not any(str(v).strip() for v in row):
            continue
        if len(row) != len(headers):
            raise ValidationError(
                f"Row {number}: column count does not match the header."
            )
        records.append(
            (number, dict(zip(headers, [str(v or "").strip() for v in row])))
        )
    if not records:
        raise ValidationError("The file contains no loan rows.")
    return data, records


def _validated(actor, row):
    from .loan_access import loan_members
    from .loan_models import LoanMaster

    member = loan_members(actor).filter(member_no=row["member_no"]).first()
    product = LoanMaster.objects.filter(code__iexact=row["product_code"]).first()
    if not member or not product:
        raise ValidationError(
            "Member number is outside your access or the loan product code is unknown."
        )
    form = LoanOpeningForm(
        {
            **row,
            "member": member.pk,
            "product": product.pk,
            "verified": True,
            "operation_key": uuid5(NAMESPACE_URL, str(row)),
        },
        actor=actor,
    )
    if not form.is_valid():
        raise ValidationError(
            "; ".join(f'{k}: {", ".join(v)}' for k, v in form.errors.items())
        )
    from .lifecycle import validated_ledgers

    ledger = validated_ledgers(member).first()
    if row.get("ledger_number") and (
        not ledger or ledger.reference != row["ledger_number"]
    ):
        raise ValidationError(
            "Ledger number does not match the member's current validated ledger."
        )
    values = form.cleaned_data
    from django import forms

    for total, left, right in [
        ("outstanding_total", "outstanding_principal", "outstanding_interest"),
        ("monthly_payment", "monthly_principal", "monthly_interest"),
    ]:
        if (
            row.get(total)
            and forms.DecimalField(max_digits=16, decimal_places=2).clean(row[total])
            != values[left] + values[right]
        ):
            raise ValidationError(
                f"{total} must equal the sum of its principal and interest components."
            )
    # Use the service for the same eligibility, relationship and financial validation
    # as manual entry, then roll back the complete validation transaction.
    with transaction.atomic():
        loan = create_from_values(actor, values)
        transaction.set_rollback(True)
    return encode(
        {
            **row,
            "member_id": member.pk,
            "product_id": product.pk,
            "ledger_number": ledger.reference,
            "outstanding_total": str(
                values["outstanding_principal"] + values["outstanding_interest"]
            ),
            "monthly_payment": str(
                values["monthly_principal"] + values["monthly_interest"]
            ),
        }
    )


def create_from_values(actor, values):
    migration = {name: values[name] for name in MIGRATION_FIELDS}
    return create_loan(
        actor,
        member=values["member"],
        product=values["product"],
        amount=values["amount"],
        period_months=values["period_months"],
        first_repayment_date=values["first_repayment_date"],
        interest_rate=values["interest_rate"],
        rate_frequency=values["rate_frequency"],
        calculation_method=values["calculation_method"],
        notes=values.get("notes", ""),
        operation_key=values["operation_key"],
        migration=migration,
    )


@transaction.atomic
def preview(actor, upload):
    permission(actor, "add_loanmigrationbatch")
    data, records = _read(upload)
    fingerprint = hashlib.sha256(str(actor.pk).encode() + b"\0" + data).hexdigest()
    prior = (
        visible_batches(actor)
        .select_for_update()
        .filter(fingerprint=fingerprint)
        .first()
    )
    if prior and prior.completed_at:
        return prior
    rows = []
    errors = []
    seen = set()
    for number, row in records:
        try:
            identity = (
                row["member_no"],
                row["product_code"].upper(),
                row["existing_reference"],
            )
            if identity in seen:
                raise ValidationError("Duplicate existing loan reference in this file.")
            seen.add(identity)
            values = _validated(actor, row)
            values["source_row"] = number
            rows.append(values)
        except ValidationError as error:
            errors.append({"row": number, "message": " ".join(error.messages)})
    with writing(actor):
        if prior:
            prior.rows = rows
            prior.errors = errors
            prior.save()
            return prior
        return LoanMigrationBatch.objects.create(
            filename=Path(upload.name).name,
            fingerprint=fingerprint,
            rows=rows,
            errors=errors,
            created_by=actor,
        )


@transaction.atomic
def commit(actor, pk, verified):
    permission(actor, "add_loanmigrationbatch")
    batch = visible_batches(actor).select_for_update().get(pk=pk)
    if batch.completed_at:
        return batch
    if batch.errors or not verified:
        raise ValidationError(
            "Resolve every row error and confirm the verified opening balances before importing."
        )
    from .models import Member

    list(
        Member.objects.select_for_update()
        .filter(pk__in=[row["member_id"] for row in batch.rows])
        .order_by("pk")
    )
    for index, row in enumerate(batch.rows):
        # Recheck access, approval eligibility and current product constraints at commit.
        current = _validated(actor, row)
        if (
            current["member_id"] != row["member_id"]
            or current["product_id"] != row["product_id"]
        ):
            raise ValidationError(
                "A member or product reference changed after preview. Revalidate the file before confirming."
            )
        form = LoanOpeningForm(
            {
                **row,
                "member": row["member_id"],
                "product": row["product_id"],
                "verified": True,
                "operation_key": uuid5(
                    NAMESPACE_URL, f"loan-migration:{batch.pk}:{index}"
                ),
            },
            actor=actor,
        )
        if not form.is_valid():
            raise ValidationError("A migration row changed; upload a refreshed file.")
        loan = create_from_values(actor, form.cleaned_data)
        submit_loan(actor, loan.pk)
    with writing(actor):
        batch.imported_count = len(batch.rows)
        batch.completed_at = timezone.now()
        batch.save()
    return batch
