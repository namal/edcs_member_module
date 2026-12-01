"""Validated CSV imports for administrator-managed member and master tables."""

import csv
import hashlib
import re
from dataclasses import dataclass
from datetime import date, datetime
from io import BytesIO, StringIO
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from .child_forms import ChildDepositTypeForm
from .fix_deposit_forms import FixPolicyForm
from .forms import (
    DistrictForm,
    GenderForm,
    LagerForm,
    OfficeLocationForm,
    SchoolForm,
    SubdivisionForm,
)
from .ledger_tracking import ledger_actor
from .member_migration import member_field_coverage, member_records_from_rows
from .models import (
    CSVImportBatch,
    ChildDepositType,
    District,
    FixDepositPolicy,
    Gender,
    Lager,
    Member,
    MemberMigrationRecord,
    OfficeLocation,
    PaymentType,
    School,
    Subdivision,
)
from .payment_forms import PaymentTypeForm
from .transfer_services import json_values

MAX_BYTES = 5 * 1024 * 1024
MAX_ROWS = 10000
MODES = [
    ("append", "Add new records"),
    ("upsert", "Add or update matching records"),
    ("replace", "Replace incomplete members"),
]


@dataclass(frozen=True)
class ImportTarget:
    key: str
    label: str
    model: type
    form: type | None
    match_field: str

    @property
    def fields(self):
        names = self.form.Meta.fields if self.form else None
        return [
            field
            for field in self.model._meta.concrete_fields
            if not field.primary_key
            and field.editable
            and (names is None or field.name in names)
            and not (self.key == "members" and field.name == "status")
        ]

    @property
    def headers(self):
        if self.key == "members":
            return [field.column for field in Member._meta.concrete_fields]
        return [field.column for field in self.fields]


TARGETS = {
    item.key: item
    for item in (
        ImportTarget(
            "members",
            "Members (incomplete migration records)",
            Member,
            None,
            "member_no",
        ),
        ImportTarget(
            "districts", "Branches / Districts", District, DistrictForm, "code"
        ),
        ImportTarget(
            "offices", "Zonal offices", OfficeLocation, OfficeLocationForm, "code"
        ),
        ImportTarget(
            "subdivisions", "Subdivisions", Subdivision, SubdivisionForm, "code"
        ),
        ImportTarget("schools", "Departments", School, SchoolForm, "code"),
        ImportTarget("lagers", "Lagers / Ledgers", Lager, LagerForm, "code"),
        ImportTarget("genders", "Genders", Gender, GenderForm, "code"),
        ImportTarget(
            "payment_types", "Payment types", PaymentType, PaymentTypeForm, "name"
        ),
        ImportTarget(
            "child_deposit_types",
            "Child deposit types",
            ChildDepositType,
            ChildDepositTypeForm,
            "name",
        ),
        ImportTarget(
            "fix_deposit_policies",
            "Fix deposit rules",
            FixDepositPolicy,
            FixPolicyForm,
            "name",
        ),
    )
}


class ImportRowsError(Exception):
    def __init__(self, errors):
        self.errors = errors
        super().__init__("CSV validation failed; no table records were changed.")


def require_admin(user):
    if not user or not user.is_active or not user.is_superuser:
        raise PermissionDenied


def spreadsheet_cell_value(cell):
    value = cell.value
    if cell.data_type == "f":
        raise ValidationError(
            f"Excel cell {cell.coordinate} contains a formula. Paste its calculated value before uploading."
        )
    if value is None:
        return ""
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)) and float(value).is_integer():
        integer = int(value)
        if integer >= 0 and re.fullmatch(r"0{1,30}", cell.number_format):
            return str(integer).zfill(len(cell.number_format))
        return str(integer)
    return str(value)


def read_spreadsheet(content):
    from openpyxl import load_workbook
    from openpyxl.utils.exceptions import InvalidFileException
    from xml.etree.ElementTree import ParseError

    workbook = None
    try:
        with ZipFile(BytesIO(content)) as archive:
            if sum(item.file_size for item in archive.infolist()) > 50 * 1024 * 1024:
                raise ValidationError(
                    "The expanded Excel workbook must be 50 MB or smaller."
                )
        workbook = load_workbook(BytesIO(content), read_only=True, data_only=False)
        sheet = workbook.active
        if sheet is None or not hasattr(sheet, "iter_rows"):
            raise ValidationError(
                "Select a data worksheet as the active sheet before uploading."
            )
        if sheet.max_row and sheet.max_row > MAX_ROWS + 1:
            raise ValidationError("Upload at most 10,000 rows at a time.")
        if sheet.max_column and sheet.max_column > 200:
            raise ValidationError("The worksheet must have at most 200 columns.")
        cells = iter(sheet.iter_rows())
        header_cells = next(cells, ())
        headers = [spreadsheet_cell_value(cell).strip() for cell in header_cells]
        while headers and not headers[-1]:
            headers.pop()
        rows = []
        for number, row in enumerate(cells, 2):
            values = [spreadsheet_cell_value(cell) for cell in row]
            if any(values[len(headers) :]):
                raise ValidationError(
                    f"Row {number} contains data beyond the header columns."
                )
            rows.append(dict(zip(headers, values[: len(headers)])))
        return headers, rows, {"worksheet": sheet.title, "format": "xlsx"}
    except (
        BadZipFile,
        InvalidFileException,
        ParseError,
        KeyError,
        ValueError,
    ) as error:
        raise ValidationError(
            "Use a valid .xlsx workbook, or export it as CSV."
        ) from error
    finally:
        if workbook is not None:
            workbook.close()


def parse_upload(content, target, filename="upload.csv"):
    if len(content) > MAX_BYTES:
        raise ValidationError("The upload must be 5 MB or smaller.")
    try:
        suffix = Path(filename).suffix.lower()
        metadata = {"format": "csv"}
        if suffix == ".xlsx":
            headers, source_rows, metadata = read_spreadsheet(content)
        elif suffix in {".xls", ".xlsm", ".xlsb"}:
            raise ValidationError(
                "Save the spreadsheet as .xlsx or CSV before uploading."
            )
        else:
            encoding = (
                "utf-16"
                if content.startswith((b"\xff\xfe", b"\xfe\xff"))
                else "utf-8-sig"
            )
            text = content.decode(encoding)
            try:
                dialect = csv.Sniffer().sniff(text[:8192], delimiters=",;\t")
            except csv.Error:
                dialect = csv.excel
            # Excel escapes embedded quotes by doubling them. Sniffer may infer
            # doublequote=False when its sample ends before the first such cell.
            reader = csv.DictReader(
                StringIO(text, newline=""), dialect=dialect, doublequote=True
            )
            headers = [name.strip() for name in reader.fieldnames or []]
            reader.fieldnames = headers
            source_rows = reader
        if (
            not headers
            or any(not name for name in headers)
            or len(headers) != len(set(headers))
        ):
            raise ValidationError("The CSV needs nonempty, unique column headers.")
        allowed = {field.column for field in target.model._meta.concrete_fields}
        allowed |= {field.name for field in target.fields}
        if target.key == "members":
            allowed.add(
                "requires_ledger_approval"
            )  # Legacy export column; never applied.
        unknown = set(headers) - allowed
        if unknown:
            raise ValidationError(
                "Columns do not belong to the selected table: "
                + ", ".join(sorted(unknown))
            )
        rows = []
        for number, row in enumerate(source_rows, 2):
            if None in row:
                raise ValidationError(f"Row {number} has the wrong number of columns.")
            # Missing spreadsheet cells and omitted trailing CSV cells represent
            # unknown values; the rest of the member's supplied details survive.
            row = {header: row.get(header) or "" for header in headers}
            for field in target.fields:
                if (
                    field.column != field.name
                    and field.column in row
                    and field.name in row
                    and row[field.column].strip() != row[field.name].strip()
                ):
                    raise ValidationError(
                        f"Row {number} has conflicting values for {field.column}."
                    )
            rows.append(row)
            if len(rows) > MAX_ROWS:
                raise ValidationError("Upload at most 10,000 rows at a time.")
        if not any(any(value.strip() for value in row.values()) for row in rows):
            raise ValidationError("The CSV has no data rows.")
        if target.key == "members" and not {"member_no", "full_name"}.issubset(headers):
            raise ValidationError("Member CSVs must include member_no and full_name.")
        return {"headers": headers, "rows": rows, **metadata}
    except (UnicodeError, csv.Error) as error:
        raise ValidationError(
            "Use a valid UTF-8/UTF-16 CSV file or .xlsx workbook."
        ) from error


def master_form(target, row, mode, user):
    instance = None
    identifier = row.get("id", "").strip()
    if mode == "upsert":
        if identifier:
            if not identifier.isdigit():
                raise ValidationError("id must be an existing numeric row ID.")
            instance = (
                target.model.objects.select_for_update().filter(pk=identifier).first()
            )
            if instance is None:
                raise ValidationError("The supplied id does not exist in this table.")
        else:
            key = row.get(target.match_field, "").strip()
            if not key:
                raise ValidationError(
                    f"Include {target.match_field} or id to identify each row."
                )
            matches = target.model.objects.select_for_update().filter(
                **{target.match_field + "__iexact": key}
            )
            if matches.count() > 1:
                raise ValidationError(
                    "More than one existing record matches this row; use id."
                )
            instance = matches.first()
    data = {}
    for field in target.fields:
        aliases = [name for name in (field.column, field.name) if name in row]
        if len(set(row[name].strip() for name in aliases)) > 1:
            raise ValidationError(f"Conflicting values for {field.column}.")
        if aliases:
            value = row[aliases[0]].strip()
        elif instance:
            value = getattr(instance, field.attname)
        else:
            value = field.get_default() if field.has_default() else ""
        if value == "" and instance is None and field.has_default():
            value = field.get_default()
        if field.get_internal_type() == "BooleanField":
            if isinstance(value, str):
                key = value.lower()
                if key not in {"true", "false", "yes", "no", "1", "0", "on", "off", ""}:
                    raise ValidationError(f"{field.column}: use true/false or 1/0.")
                value = key in {"true", "yes", "1", "on"}
        data[field.name] = value
    if target.key in {"subdivisions", "lagers"}:
        office = (
            OfficeLocation.objects.filter(pk=data.get("zonal_office")).first()
            if str(data.get("zonal_office", "")).isdigit()
            else None
        )
        data["district"] = office.district_id if office else ""
    form = target.form(data, instance=instance, user=user)
    if not form.is_valid():
        raise ValidationError(
            [
                f"{field}: {message}"
                for field, messages in form.errors.items()
                for message in messages
            ]
        )
    return form, instance is None


def run_rows(target, mode, payload, filename, user, *, dry_run=False):
    require_admin(user)
    if mode not in {key for key, label in MODES} or (
        mode == "replace" and target.key != "members"
    ):
        raise ValidationError(
            "Replacement is available only for incomplete member records."
        )
    summary = {
        "created": 0,
        "updated": 0,
        "skipped": 0,
        "replaced": 0,
        "review_rows": 0,
    }
    backup = []
    errors = []
    token = ledger_actor.set(user)
    try:
        with transaction.atomic():
            if target.key == "members":
                report_records = []
                try:
                    records = member_records_from_rows(payload["rows"], filename)
                except ValueError as error:
                    raise ImportRowsError(
                        [{"row": "File", "messages": [str(error)]}]
                    ) from error
                if mode == "replace":
                    pending = MemberMigrationRecord.objects.select_for_update().filter(
                        member__isnull=True
                    )
                    backup = json_values(list(pending.values()))
                    summary["replaced"] = len(backup)
                    pending.delete()
                for record in records:
                    if Member.objects.filter(
                        member_no__iexact=record.member_no
                    ).exists():
                        errors.append(
                            {
                                "row": record.source_row,
                                "messages": [
                                    "This member number is already registered. Edit the existing member instead."
                                ],
                            }
                        )
                        continue
                    existing = (
                        MemberMigrationRecord.objects.select_for_update()
                        .filter(member_no=record.member_no)
                        .first()
                    )
                    if existing:
                        if existing.member_id:
                            errors.append(
                                {
                                    "row": record.source_row,
                                    "messages": [
                                        "This migration record is already completed."
                                    ],
                                }
                            )
                            continue
                        if (
                            existing.source_data == record.source_data
                            and mode != "upsert"
                        ):
                            summary["skipped"] += 1
                            record.data = existing.data
                            report_records.append(record)
                            continue
                        if mode == "append":
                            errors.append(
                                {
                                    "row": record.source_row,
                                    "messages": [
                                        "Member number already imported; use add or update mode."
                                    ],
                                }
                            )
                            continue
                        record.pk = existing.pk
                        record.created_at = existing.created_at
                        provided = {
                            field.name
                            for field in Member._meta.concrete_fields
                            if field.column in record.source_data
                            or field.name in record.source_data
                        }
                        record.data = {
                            **existing.data,
                            **{
                                name: value
                                for name, value in record.data.items()
                                if name in provided
                            },
                        }
                        summary["updated"] += 1
                    else:
                        summary["created"] += 1
                    record.save()
                    report_records.append(record)
                    summary["review_rows"] += bool(record.import_issues)
                summary["incomplete_rows"] = sum(
                    bool(record.missing_fields) for record in report_records
                )
                summary["review_rows"] = sum(
                    bool(record.import_issues) for record in report_records
                )
                summary["field_coverage"] = member_field_coverage(report_records)
            else:
                seen = set()
                for number, row in enumerate(payload["rows"], 2):
                    if not any(value.strip() for value in row.values()):
                        continue
                    try:
                        with transaction.atomic():
                            form, created = master_form(target, row, mode, user)
                            identity = (
                                "key",
                                str(form.cleaned_data[target.match_field]).casefold(),
                            )
                            if identity in seen or ("id", form.instance.pk) in seen:
                                raise ValidationError(
                                    "This record occurs more than once in the CSV."
                                )
                            saved = form.save()
                            seen.update({identity, ("id", saved.pk)})
                            summary["created" if created else "updated"] += 1
                    except (ValidationError, IntegrityError) as error:
                        messages = (
                            error.messages
                            if isinstance(error, ValidationError)
                            else ["This row conflicts with another record."]
                        )
                        errors.append({"row": number, "messages": messages})
                        if len(errors) >= 100:
                            break
            if errors:
                raise ImportRowsError(errors)
            if dry_run:
                transaction.set_rollback(True)
    finally:
        ledger_actor.reset(token)
    return summary, backup


def prepare_import(target_key, mode, filename, content, user):
    require_admin(user)
    if target_key not in TARGETS:
        raise ValidationError("Choose a supported table.")
    target = TARGETS[target_key]
    payload = parse_upload(content, target, filename)
    errors, summary = [], {}
    try:
        summary, _ = run_rows(target, mode, payload, filename, user, dry_run=True)
    except ImportRowsError as error:
        errors = error.errors
    return CSVImportBatch.objects.create(
        target=target_key,
        mode=mode,
        filename=Path(filename).name[:255],
        file_sha256=hashlib.sha256(content).hexdigest(),
        payload=payload,
        row_count=sum(
            any(value.strip() for value in row.values()) for row in payload["rows"]
        ),
        created_by=user,
        summary=summary,
        errors=errors,
        status=(
            CSVImportBatch.Status.INVALID if errors else CSVImportBatch.Status.PREVIEW
        ),
    )


@transaction.atomic
def apply_import(batch_id, user):
    require_admin(user)
    batch = CSVImportBatch.objects.select_for_update().get(pk=batch_id)
    if batch.status == CSVImportBatch.Status.IMPORTED:
        return batch
    if batch.status != CSVImportBatch.Status.PREVIEW:
        raise ValidationError("Correct the CSV and upload it again before importing.")
    summary, backup = run_rows(
        TARGETS[batch.target], batch.mode, batch.payload, batch.filename, user
    )
    if batch.mode == "replace":
        batch.payload = {**batch.payload, "replaced_records": backup}
    batch.summary = summary
    batch.status = CSVImportBatch.Status.IMPORTED
    batch.imported_at = timezone.now()
    batch.save(update_fields=["payload", "summary", "status", "imported_at"])
    return batch
