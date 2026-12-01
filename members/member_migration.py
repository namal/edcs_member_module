"""Read legacy CSVs without inventing required member details."""

import csv
from collections import Counter
from datetime import datetime
from pathlib import Path

from django.core.exceptions import ValidationError

from .models import Member, MemberMigrationRecord

# Optional salary, office/home phones, subdivision and pension date do not prevent
# completion. Generated names, timestamps and retirement dates are never imported.
REQUIRED_FIELDS = (
    ("district", "Branch"),
    ("office_location", "Zonal office"),
    ("lager", "Lager"),
    ("school", "Department"),
    ("member_no", "Member number"),
    ("computer_no", "Computer number"),
    ("title", "Title / Salutation"),
    ("full_name", "Full name"),
    ("date_of_birth", "Date of birth"),
    ("office_address", "Office address"),
    ("private_address", "Private address"),
    ("phone_mobile", "Mobile phone"),
    ("admit_date", "Admission date"),
    ("gender", "Gender"),
    ("nic_no", "NIC number"),
)


def parse_member_date(value):
    try:
        return datetime.fromisoformat(value).date()
    except ValueError:
        pass
    for pattern in ("%Y/%m/%d", "%Y.%m.%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(value, pattern).date()
        except ValueError:
            continue
    raise ValueError("Invalid date")


def normalize_row(row):
    data, issues = {}, []
    for field in Member._meta.concrete_fields:
        if (
            not field.editable
            or field.primary_key
            or field.name
            in {
                "status",
                "retirement_age",
                "created_at",
                "updated_at",
            }
        ):
            continue
        value = row.get(field.column, row.get(field.name, "")).strip()
        if field.name in {"member_no", "computer_no", "nic_no"}:
            value = value.upper()
        elif field.name == "title":
            titles = {
                title.rstrip(".").casefold(): title for title in Member.Title.values
            }
            value = titles.get(value.rstrip(".").casefold(), value)
        elif field.name == "gender":
            value = value.lower()
        elif field.name.startswith("phone_"):
            if value == "0":
                value = ""
            elif value.isdigit() and len(value) == 9 and not value.startswith("0"):
                value = "0" + value
        if value and field.get_internal_type() == "DateField":
            try:
                value = parse_member_date(value).isoformat()
            except ValueError:
                issues.append(
                    f"{field.verbose_name}: invalid source date {value!r}; enter the correct date."
                )
                value = ""
        if value and not field.is_relation:
            try:
                field.clean(value, Member())
            except ValidationError as error:
                issues.append(f"{field.verbose_name}: {' '.join(error.messages)}")
        data[field.name] = value
    return data, issues


def read_member_csv(path):
    """Validate the complete file before any database write."""
    with Path(path).open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        headers = reader.fieldnames or []
        if len(headers) != len(set(headers)):
            raise ValueError("The CSV contains duplicate column headers.")
        if not {"member_no", "full_name"}.issubset(headers):
            raise ValueError("CSV headers must include member_no and full_name.")
        return member_records_from_rows(reader, Path(path).name)


def member_records_from_rows(rows, source_file):
    records, seen = [], set()
    for source_row, row in enumerate(rows, start=2):
        if None in row or any(value is None for value in row.values()):
            raise ValueError(f"CSV row {source_row} has the wrong number of columns.")
        if not any(value.strip() for value in row.values()):
            continue
        data, issues = normalize_row(row)
        for name in ("member_no", "full_name"):
            if not data.get(name):
                raise ValueError(f"CSV row {source_row} is missing {name}.")
            if len(data[name]) > Member._meta.get_field(name).max_length:
                raise ValueError(f"CSV row {source_row}: {name} is too long.")
        if data["member_no"] in seen:
            raise ValueError(f"CSV row {source_row} repeats a member number.")
        seen.add(data["member_no"])
        records.append(
            MemberMigrationRecord(
                member_no=data["member_no"],
                full_name=data["full_name"],
                data=data,
                source_data=row,
                source_file=Path(source_file).name,
                source_row=source_row,
                import_issues=issues,
            )
        )
    return flag_duplicate_identifiers(records)


def flag_duplicate_identifiers(records):
    for name in ("nic_no", "computer_no"):
        counts = Counter(record.data[name] for record in records if record.data[name])
        for record in records:
            if record.data[name] and counts[record.data[name]] > 1:
                record.import_issues.append(
                    f"{Member._meta.get_field(name).verbose_name}: duplicated in the source CSV; verify before registration."
                )
    return records


def member_field_coverage(records):
    """Expose source blanks and saved values instead of hiding partial profiles."""
    required = {name for name, label in REQUIRED_FIELDS}
    coverage = []
    for field in Member._meta.concrete_fields:
        if not any(field.name in record.data for record in records):
            continue
        provided = sum(
            bool(
                record.source_data.get(
                    field.column, record.source_data.get(field.name, "")
                ).strip()
            )
            for record in records
        )
        saved = sum(record.data.get(field.name) not in (None, "") for record in records)
        coverage.append(
            {
                "field": field.column,
                "label": str(field.verbose_name),
                "provided": provided,
                "saved": saved,
                "missing": len(records) - saved,
                "required": field.name in required,
            }
        )
    return coverage
