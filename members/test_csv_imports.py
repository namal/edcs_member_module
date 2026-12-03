import csv
import json
from datetime import date, datetime
from io import BytesIO, StringIO

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.urls import reverse
from openpyxl import Workbook

from .test_support import legacy_member
from .csv_imports import (
    MAX_BYTES,
    TARGETS,
    ImportRowsError,
    apply_import,
    prepare_import,
)
from .models import (
    CSVImportBatch,
    District,
    Lager,
    Member,
    MemberMigrationRecord,
    OfficeLocation,
    PaymentType,
    School,
)
from .test_support import officer_for


def csv_bytes(rows, headers=None, delimiter=","):
    stream = StringIO(newline="")
    writer = csv.DictWriter(
        stream, fieldnames=headers or list(rows[0]), delimiter=delimiter
    )
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode("utf-8-sig")


def xlsx_bytes(rows, configure=None):
    book = Workbook()
    sheet = book.active
    for row in rows:
        sheet.append(row)
    if configure:
        configure(book, sheet)
    output = BytesIO()
    book.save(output)
    book.close()
    return output.getvalue()


class CSVImportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser(
            username="csv-admin", password="test-only-pass"
        )
        cls.branch = District.objects.get(code="COL")
        cls.office = OfficeLocation.objects.create(
            district=cls.branch, name="CSV Office", code="CSV-O"
        )
        cls.officer = officer_for(cls.office)
        cls.lager = Lager.objects.create(
            zonal_office=cls.office,
            name="CSV Lager",
            code="CSV-L",
            maintenance_officer=cls.officer,
        )
        cls.school = School.objects.create(
            district=cls.branch,
            zonal_office=cls.office,
            name="CSV School",
            code="CSV-S",
            location="Colombo",
        )

    def setUp(self):
        self.client.force_login(self.admin)

    def prepare(self, target="members", mode="append", rows=None):
        return prepare_import(
            target, mode, "test.csv", csv_bytes(rows or [self.member_row()]), self.admin
        )

    def member_row(self, **changes):
        row = {
            "member_no": "CSV-001",
            "full_name": "CSV Member",
            "computer_no": "CSV-C-001",
            "date_of_birth": "1990/01/01",
            "admit_date": "2014-06-06T00:00:00",
            "gender": "FEMALE",
            "nic_no": "901234567V",
            "phone_mobile": "771234567",
        }
        row.update(changes)
        return row

    def old_pending(self):
        return MemberMigrationRecord.objects.create(
            member_no="OLD",
            full_name="Previous Member",
            data={"member_no": "OLD", "office_address": "Draft progress"},
            source_data={"member_no": "OLD"},
            source_file="old.csv",
            source_row=2,
        )

    def test_preview_does_not_change_member_records(self):
        old = self.old_pending()
        batch = self.prepare(mode="replace")
        self.assertEqual(batch.status, "preview", batch.errors)
        self.assertEqual(batch.summary["created"], 1)
        self.assertEqual(batch.summary["replaced"], 1)
        self.assertEqual(MemberMigrationRecord.objects.get().pk, old.pk)

    def test_replace_preserves_master_data_and_archives_draft_and_source(self):
        self.old_pending()
        branch_count = District.objects.count()
        batch = apply_import(self.prepare(mode="replace").pk, self.admin)
        record = MemberMigrationRecord.objects.get()
        self.assertEqual(record.data["date_of_birth"], "1990-01-01")
        self.assertEqual(record.data["admit_date"], "2014-06-06")
        self.assertEqual(record.data["phone_mobile"], "0771234567")
        self.assertEqual(record.source_data["date_of_birth"], "1990/01/01")
        self.assertEqual(
            batch.payload["replaced_records"][0]["data"]["office_address"],
            "Draft progress",
        )
        self.assertEqual(District.objects.count(), branch_count)
        self.assertFalse(Member.objects.exists())
        self.assertTrue(OfficeLocation.objects.filter(pk=self.office.pk).exists())
        backup = self.client.get(reverse("csv_import_backup", args=[batch.pk]))
        self.assertEqual(backup.status_code, 200)
        self.assertEqual(json.loads(backup.content)[0]["member_no"], "OLD")

    def test_double_confirmation_is_idempotent(self):
        batch = self.prepare()
        apply_import(batch.pk, self.admin)
        apply_import(batch.pk, self.admin)
        self.assertEqual(MemberMigrationRecord.objects.count(), 1)

    def test_member_upsert_preserves_omitted_draft_fields(self):
        record = self.old_pending()
        batch = self.prepare(
            mode="upsert", rows=[{"member_no": "OLD", "full_name": "Updated Name"}]
        )
        apply_import(batch.pk, self.admin)
        record.refresh_from_db()
        self.assertEqual(record.data["office_address"], "Draft progress")
        self.assertEqual(record.full_name, "Updated Name")

    def test_parse_failure_keeps_pending_records(self):
        old = self.old_pending()
        batch = self.prepare(mode="replace", rows=[self.member_row(member_no="")])
        self.assertEqual(batch.status, "invalid")
        self.assertTrue(MemberMigrationRecord.objects.filter(pk=old.pk).exists())
        with self.assertRaises(ValidationError):
            apply_import(batch.pk, self.admin)

    def test_registered_members_and_history_are_preserved(self):
        member = legacy_member(
            district=self.branch,
            office_location=self.office,
            lager=self.lager,
            school=self.school,
            member_no="LIVE",
            computer_no="LIVE-C",
            title="Ms.",
            full_name="Live Member",
            date_of_birth=date(1990, 1, 1),
            office_address="Office",
            private_address="Home",
            phone_mobile="0771234567",
            nic_no="199012345678",
            admit_date=date(2010, 1, 1),
            gender="female",
        )
        old = self.old_pending()
        batch = self.prepare(mode="replace", rows=[self.member_row(member_no="LIVE")])
        self.assertEqual(batch.status, "invalid")
        self.assertTrue(Member.objects.filter(pk=member.pk).exists())
        self.assertTrue(member.ledgers.exists())
        self.assertTrue(MemberMigrationRecord.objects.filter(pk=old.pk).exists())

    def test_payment_type_import_uses_defaults_and_preview_rolls_back(self):
        batch = self.prepare(
            "payment_types",
            rows=[
                {
                    "account_type": PaymentType.objects.first().account_type_id,
                    "branch": self.branch.pk,
                    "name": "CSV Donation",
                }
            ],
        )
        self.assertEqual(batch.status, "preview", batch.errors)
        self.assertFalse(PaymentType.objects.filter(name="CSV Donation").exists())
        apply_import(batch.pk, self.admin)
        item = PaymentType.objects.get(name="CSV Donation")
        self.assertEqual(item.interest_frequency, "quarterly")
        self.assertTrue(item.is_active)

    def test_master_upsert_preserves_omitted_fields_and_parses_boolean(self):
        name = self.branch.name
        batch = self.prepare(
            "districts",
            "upsert",
            [{"code": "COL", "province_short_name": "WP", "is_active": "false"}],
        )
        self.assertEqual(batch.status, "preview", batch.errors)
        apply_import(batch.pk, self.admin)
        self.branch.refresh_from_db()
        self.assertEqual(self.branch.name, name)
        self.assertFalse(self.branch.is_active)
        self.assertEqual(self.branch.province_short_name, "WP")

    def test_explicit_id_update_and_missing_id(self):
        batch = self.prepare(
            "districts",
            "upsert",
            [{"id": str(self.branch.pk), "province_short_name": "WP"}],
        )
        self.assertEqual(batch.status, "preview", batch.errors)
        apply_import(batch.pk, self.admin)
        batch = self.prepare(
            "districts", "upsert", [{"id": "999999999", "province_short_name": "WP"}]
        )
        self.assertEqual(batch.status, "invalid")

    def test_foreign_keys_and_department_location_are_validated(self):
        batch = self.prepare(
            "offices",
            rows=[{"district_id": "999999999", "code": "BAD-O", "name": "Bad office"}],
        )
        self.assertEqual(batch.status, "invalid")
        other = District.objects.get(code="KAN")
        batch = self.prepare(
            "schools",
            rows=[
                {
                    "district_id": str(other.pk),
                    "zonal_office_id": str(self.office.pk),
                    "name": "Mismatched Department",
                    "code": "BAD-S",
                    "location": "Town",
                }
            ],
        )
        self.assertEqual(batch.status, "invalid")

    def test_invalid_boolean_rejected(self):
        batch = self.prepare(
            "districts", "upsert", [{"code": "COL", "is_active": "maybe"}]
        )
        self.assertEqual(batch.status, "invalid")

    def test_duplicate_rows_rejected_in_upsert_mode(self):
        row = {
            "code": "NEW-CSV",
            "name": "CSV New Branch",
            "province": "Eastern Province",
        }
        batch = self.prepare("districts", "upsert", [row, row])
        self.assertEqual(batch.status, "invalid")
        self.assertFalse(District.objects.filter(code="NEW-CSV").exists())

    def test_all_rows_roll_back_if_one_fails(self):
        rows = [
            {
                "code": "GOOD-CSV",
                "name": "Good CSV Branch",
                "province": "Eastern Province",
            },
            {"code": "BAD-CSV", "name": "", "province": "Eastern Province"},
        ]
        batch = self.prepare("districts", rows=rows)
        self.assertEqual(batch.status, "invalid")
        self.assertFalse(District.objects.filter(code="GOOD-CSV").exists())

    def test_changes_after_preview_are_revalidated(self):
        rows = [
            {"code": "NEW-1", "name": "Preview One", "province": "Eastern Province"},
            {"code": "NEW-2", "name": "Preview Two", "province": "Eastern Province"},
        ]
        batch = self.prepare("districts", rows=rows)
        self.assertEqual(batch.status, "preview", batch.errors)
        District.objects.create(
            code="CONFLICT", name="Preview Two", province="Eastern Province"
        )
        with self.assertRaises(ImportRowsError):
            apply_import(batch.pk, self.admin)
        self.assertFalse(District.objects.filter(code="NEW-1").exists())

    def test_unsupported_targets_and_malformed_files_rejected(self):
        cases = [
            ("auth_user", b"username\nroot\n"),
            ("members", b"member_no,full_name,password\n1,Name,pw\n"),
            ("members", b"member_no,full_name\n1,Name,extra\n"),
            ("members", b"member_no,member_no\n1,2\n"),
            ("members", b"member_no,full_name\n"),
            ("members", b"\xff\xff"),
        ]
        for target, content in cases:
            with self.subTest(target=target, content=content):
                with self.assertRaises(ValidationError):
                    prepare_import(target, "append", "bad.csv", content, self.admin)

    def test_semicolon_file_and_size_limit(self):
        batch = prepare_import(
            "members",
            "append",
            "semi.csv",
            csv_bytes([self.member_row()], delimiter=";"),
            self.admin,
        )
        self.assertEqual(batch.status, "preview")
        with self.assertRaises(ValidationError):
            prepare_import(
                "members", "append", "big.csv", b"x" * (MAX_BYTES + 1), self.admin
            )

    def test_master_replacement_is_not_available(self):
        with self.assertRaises(ValidationError):
            self.prepare(
                "districts",
                "replace",
                [{"code": "01", "name": "New", "province": "Eastern Province"}],
            )

    def test_all_table_pages_and_templates_render(self):
        for key in TARGETS:
            with self.subTest(key=key):
                self.assertEqual(
                    self.client.get(
                        reverse("csv_import_list"), {"target": key}
                    ).status_code,
                    200,
                )
                response = self.client.get(reverse("csv_import_template", args=[key]))
                self.assertEqual(response.status_code, 200)
                self.assertEqual(
                    next(csv.reader(StringIO(response.content.decode()))),
                    TARGETS[key].headers,
                )
        self.assertContains(
            self.client.get(reverse("administration")), reverse("csv_import_list")
        )

    def test_web_upload_preview_and_confirm(self):
        response = self.client.post(
            reverse("csv_import_list"),
            {
                "target": "members",
                "mode": "append",
                "csv_file": SimpleUploadedFile(
                    "members.csv",
                    csv_bytes([self.member_row()]),
                    content_type="text/csv",
                ),
            },
        )
        batch = CSVImportBatch.objects.get()
        self.assertRedirects(response, reverse("csv_import_detail", args=[batch.pk]))
        self.assertFalse(MemberMigrationRecord.objects.exists())
        response = self.client.post(reverse("csv_import_apply", args=[batch.pk]))
        self.assertRedirects(response, reverse("csv_import_detail", args=[batch.pk]))
        self.assertEqual(MemberMigrationRecord.objects.count(), 1)
        self.assertContains(
            self.client.get(reverse("csv_import_detail", args=[batch.pk])),
            "Import complete",
        )

    def test_replace_requires_confirmation_and_post(self):
        old = self.old_pending()
        batch = self.prepare(mode="replace")
        url = reverse("csv_import_apply", args=[batch.pk])
        self.assertEqual(self.client.get(url).status_code, 405)
        self.client.post(url)
        self.assertTrue(MemberMigrationRecord.objects.filter(pk=old.pk).exists())
        self.client.post(url, {"confirm_replace": "yes"})
        self.assertFalse(MemberMigrationRecord.objects.filter(pk=old.pk).exists())

    def test_non_admins_cannot_access_imports(self):
        batch = self.prepare()
        user = get_user_model().objects.create_user(username="csv-staff", is_staff=True)
        user.user_permissions.set(
            Permission.objects.filter(content_type__app_label="members")
        )
        self.client.force_login(user)
        for name, args in [
            ("csv_import_list", []),
            ("csv_import_detail", [batch.pk]),
            ("csv_import_apply", [batch.pk]),
            ("csv_import_backup", [batch.pk]),
            ("csv_import_template", ["members"]),
        ]:
            with self.subTest(name=name):
                self.assertEqual(
                    self.client.get(reverse(name, args=args)).status_code, 403
                )
        with self.assertRaises(PermissionDenied):
            prepare_import(
                "members", "append", "test.csv", csv_bytes([self.member_row()]), user
            )
        self.client.logout()
        self.assertEqual(self.client.get(reverse("csv_import_list")).status_code, 302)

    def test_upload_requires_csrf(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.admin)
        response = client.post(
            reverse("csv_import_list"),
            {
                "target": "members",
                "mode": "append",
                "csv_file": SimpleUploadedFile(
                    "test.csv", csv_bytes([self.member_row()])
                ),
            },
        )
        self.assertEqual(response.status_code, 403)

    def test_incomplete_csv_trailing_cells_are_kept_and_reported(self):
        content = b"member_no,full_name,computer_no,date_of_birth,phone_mobile\nPARTIAL,Partial Member,C-1\n"
        batch = prepare_import("members", "append", "partial.csv", content, self.admin)
        self.assertEqual(batch.status, "preview", batch.errors)
        self.assertEqual(batch.summary["incomplete_rows"], 1)
        coverage = {item["field"]: item for item in batch.summary["field_coverage"]}
        self.assertEqual(coverage["date_of_birth"]["provided"], 0)
        self.assertEqual(coverage["date_of_birth"]["saved"], 0)
        apply_import(batch.pk, self.admin)
        record = MemberMigrationRecord.objects.get()
        self.assertEqual(record.full_name, "Partial Member")
        self.assertEqual(record.data["computer_no"], "C-1")
        self.assertEqual(record.data["date_of_birth"], "")
        dashboard = self.client.get(reverse("dashboard"))
        self.assertEqual(dashboard.context["migration_count"], 1)
        self.assertContains(dashboard, "Partial Member")

    def test_excel_dates_numbers_and_formatted_identifiers_are_preserved(self):
        def configure(book, sheet):
            sheet["C2"].number_format = "000"

        content = xlsx_bytes(
            [
                [
                    "member_no",
                    "full_name",
                    "computer_no",
                    "date_of_birth",
                    "admit_date",
                    "phone_mobile",
                    "salary",
                    "private_address",
                ],
                [
                    223867,
                    "Spreadsheet Member",
                    5,
                    datetime(1987, 1, 2),
                    date(2014, 6, 6),
                    771234567,
                    85000.5,
                    None,
                ],
            ],
            configure,
        )
        batch = prepare_import("members", "append", "members.xlsx", content, self.admin)
        self.assertEqual(batch.status, "preview", batch.errors)
        self.assertEqual(batch.payload["worksheet"], "Sheet")
        self.assertEqual(batch.summary["incomplete_rows"], 1)
        apply_import(batch.pk, self.admin)
        record = MemberMigrationRecord.objects.get()
        for key, value in {
            "member_no": "223867",
            "computer_no": "005",
            "date_of_birth": "1987-01-02",
            "admit_date": "2014-06-06",
            "phone_mobile": "0771234567",
            "salary": "85000.5",
            "private_address": "",
        }.items():
            self.assertEqual(record.data[key], value, key)
        self.assertEqual(record.source_data["computer_no"], "005")
        coverage = {item["field"]: item for item in batch.summary["field_coverage"]}
        self.assertEqual(coverage["date_of_birth"]["saved"], 1)
        self.assertEqual(coverage["private_address"]["missing"], 1)

    def test_excel_active_sheet_and_trailing_blank_columns(self):
        def configure(book, sheet):
            sheet.title = "Notes"
            members = book.create_sheet("Members")
            members.append(["member_no", "full_name"])
            members.append(["SHEET-1", "Active Sheet Member"])
            members["K1"].number_format = "0"
            book.active = 1

        content = xlsx_bytes([["Notes only"]], configure)
        batch = prepare_import("members", "append", "book.xlsx", content, self.admin)
        self.assertEqual(batch.status, "preview", batch.errors)
        self.assertEqual(batch.payload["worksheet"], "Members")
        apply_import(batch.pk, self.admin)
        self.assertEqual(MemberMigrationRecord.objects.get().member_no, "SHEET-1")

    def test_excel_formulas_are_reported_instead_of_silently_omitted(self):
        content = xlsx_bytes([["member_no", "full_name"], ["=1+1", "Formula Member"]])
        with self.assertRaisesMessage(ValidationError, "contains a formula"):
            prepare_import("members", "append", "formulas.xlsx", content, self.admin)
        self.assertFalse(MemberMigrationRecord.objects.exists())

    def test_bad_excel_files_are_rejected(self):
        for filename in ["broken.xlsx", "old.xls"]:
            with self.subTest(filename=filename):
                with self.assertRaises(ValidationError):
                    prepare_import(
                        "members", "append", filename, b"invalid workbook", self.admin
                    )

    def test_excel_zero_salary_and_false_boolean_remain_present(self):
        content = xlsx_bytes(
            [["member_no", "full_name", "salary"], ["ZERO", "Zero Salary", 0]]
        )
        batch = prepare_import("members", "append", "zero.xlsx", content, self.admin)
        apply_import(batch.pk, self.admin)
        self.assertEqual(MemberMigrationRecord.objects.get().data["salary"], "0")
        content = xlsx_bytes([["code", "is_active"], ["COL", False]])
        batch = prepare_import(
            "districts", "upsert", "branches.xlsx", content, self.admin
        )
        self.assertEqual(batch.status, "preview", batch.errors)
        apply_import(batch.pk, self.admin)
        self.branch.refresh_from_db()
        self.assertFalse(self.branch.is_active)

    def test_utf16_excel_csv_is_accepted(self):
        text = "member_no\tfull_name\tprivate_address\nUTF16\tUnicode Member\tAddress\n"
        batch = prepare_import(
            "members", "append", "unicode.csv", text.encode("utf-16"), self.admin
        )
        self.assertEqual(batch.status, "preview", batch.errors)
        apply_import(batch.pk, self.admin)
        self.assertEqual(
            MemberMigrationRecord.objects.get().data["private_address"], "Address"
        )

    def test_excel_web_upload_and_saved_field_report(self):
        content = xlsx_bytes(
            [
                ["member_no", "full_name", "office_address", "date_of_birth"],
                ["WEB-XLSX", "Excel Web Member", "Saved Office", date(1990, 1, 1)],
            ]
        )
        response = self.client.post(
            reverse("csv_import_list"),
            {
                "target": "members",
                "mode": "append",
                "csv_file": SimpleUploadedFile(
                    "web.xlsx",
                    content,
                    content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                ),
            },
        )
        batch = CSVImportBatch.objects.get()
        self.assertRedirects(response, reverse("csv_import_detail", args=[batch.pk]))
        self.client.post(reverse("csv_import_apply", args=[batch.pk]))
        detail = self.client.get(reverse("csv_import_detail", args=[batch.pk]))
        self.assertContains(detail, "Member information saved")
        self.assertContains(detail, "Still missing")
        table = self.client.get(reverse("csv_import_list"))
        self.assertContains(table, "Saved Office")
        self.assertContains(table, "1990-01-01")
        self.assertContains(
            table,
            reverse(
                "member_migration_edit", args=[MemberMigrationRecord.objects.get().pk]
            ),
        )

    def test_coverage_uses_saved_draft_values_when_unchanged_rows_skipped(self):
        batch = self.prepare()
        apply_import(batch.pk, self.admin)
        record = MemberMigrationRecord.objects.get()
        record.data["office_address"] = "Collected Later"
        record.save()
        batch = self.prepare()
        self.assertEqual(batch.summary["skipped"], 1)
        coverage = {item["field"]: item for item in batch.summary["field_coverage"]}
        self.assertEqual(coverage["office_address"]["provided"], 0)
        self.assertEqual(coverage["office_address"]["saved"], 1)

    def test_all_supplied_csv_fields_survive_import_and_partial_profile_save(self):
        values = {
            "member_no": "ALL-VALUES",
            "computer_no": "C-ALL",
            "full_name": "Complete Source Member",
            "salary": "50000.00",
            "office_address": "Desk 4, Department\nMain Road",
            "private_address": "Home address",
            "phone_office": "0112345678",
            "phone_mobile": "0771234567",
            "phone_home": "0117654321",
            "admit_date": "2014-06-06T00:00:00",
            "gender": "FEMALE",
            "nic_no": "901234567V",
            "district_id": str(self.branch.pk),
            "office_location_id": str(self.office.pk),
            "school_id": str(self.school.pk),
            "lager_id": str(self.lager.pk),
            "date_of_birth": "1990-01-01T00:00:00",
            "title": "Mrs",
        }
        batch = prepare_import(
            "members", "append", "mapped.csv", csv_bytes([values]), self.admin
        )
        self.assertEqual(batch.status, "preview", batch.errors)
        batch = apply_import(batch.pk, self.admin)
        record = MemberMigrationRecord.objects.get()
        expected = {
            **values,
            "admit_date": "2014-06-06",
            "date_of_birth": "1990-01-01",
            "gender": "female",
            "title": "Mrs.",
        }
        for field in [
            "member_no",
            "computer_no",
            "full_name",
            "salary",
            "office_address",
            "private_address",
            "phone_office",
            "phone_mobile",
            "phone_home",
            "admit_date",
            "gender",
            "nic_no",
            "date_of_birth",
            "title",
        ]:
            self.assertEqual(record.data[field], expected[field], field)
        self.assertEqual(record.source_data, values)
        self.assertEqual(batch.summary["incomplete_rows"], 0)
        payload = {**record.data, "migration_action": "save_draft"}
        response = self.client.post(
            reverse("member_migration_edit", args=[record.pk]), payload
        )
        self.assertEqual(response.status_code, 302, getattr(response, "context", None))
        record.refresh_from_db()
        for field in [
            "office_address",
            "private_address",
            "date_of_birth",
            "admit_date",
            "salary",
            "phone_office",
            "phone_mobile",
            "phone_home",
        ]:
            self.assertEqual(record.data[field], expected[field], field)
        dashboard = self.client.get(reverse("dashboard"))
        self.assertEqual(dashboard.context["migration_count"], 1)

    def test_escaped_quotes_after_the_csv_detection_sample_preserve_address(self):
        rows = [
            self.member_row(
                member_no=f"QUOTE-{number}",
                computer_no=f"C-QUOTE-{number}",
                office_address="Department office address " * 5,
            )
            for number in range(120)
        ]
        address = 'Room "A", Department office\nUpper floor'
        rows[-1]["office_address"] = address
        content = csv_bytes(rows)
        self.assertGreater(len(content), 8192)
        batch = prepare_import(
            "members", "append", "quoted_addresses.csv", content, self.admin
        )
        self.assertEqual(batch.status, "preview", batch.errors)
        self.assertEqual(batch.row_count, 120)
        apply_import(batch.pk, self.admin)
        record = MemberMigrationRecord.objects.get(member_no="QUOTE-119")
        self.assertEqual(record.data["office_address"], address)
        self.assertEqual(record.source_data["office_address"], address)
