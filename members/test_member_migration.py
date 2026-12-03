from datetime import date
import csv
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase
from django.urls import reverse

from .member_migration import read_member_csv
from .models import (
    District,
    Lager,
    Member,
    MemberMigrationRecord,
    OfficeLocation,
    School,
)
from .test_support import membership_approval_policy, officer_for


class MemberMigrationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser(
            username="migration-admin", password="test-only-pass"
        )
        cls.district = District.objects.get(code="COL")
        cls.office = OfficeLocation.objects.create(
            district=cls.district, name="Migration Office", code="MIG-O"
        )
        cls.officer = officer_for(cls.office)
        cls.lager = Lager.objects.create(
            zonal_office=cls.office,
            name="Migration Lager",
            code="MIG-L",
            maintenance_officer=cls.officer,
        )
        cls.school = School.objects.create(
            district=cls.district,
            zonal_office=cls.office,
            name="Migration Department",
            code="MIG-S",
            location="Colombo",
        )

    def setUp(self):
        self.client.force_login(self.admin)
        self.temp_dir = TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)

    def write_csv(self, rows):
        path = Path(self.temp_dir.name) / "members.csv"
        fields = [field.column for field in Member._meta.concrete_fields]
        with path.open("w", newline="", encoding="utf-8-sig") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
        return path

    def source_row(self, **overrides):
        row = {
            "member_no": "LEGACY-001",
            "full_name": "Legacy Member",
            "computer_no": "C-001",
            "nic_no": "901234567v",
            "gender": "FEMALE",
            "phone_mobile": "771234567",
            "phone_home": "0",
            "private_address": "10 Test Lane",
            "admit_date": "2014-06-06",
        }
        row.update(overrides)
        return row

    def import_record(self, **overrides):
        path = self.write_csv([self.source_row(**overrides)])
        call_command("import_member_csv", path, stdout=StringIO())
        return MemberMigrationRecord.objects.get()

    def complete_payload(self, record, **overrides):
        data = {
            **record.data,
            "district": self.district.pk,
            "office_location": self.office.pk,
            "lager": self.lager.pk,
            "school": self.school.pk,
            "title": "Ms.",
            "date_of_birth": "1990-01-01",
            "office_address": "Office address",
            "maintenance_officer": self.officer.pk,
        }
        data.update(overrides)
        return data

    def test_import_normalizes_and_preserves_original_without_creating_live_member(
        self,
    ):
        record = self.import_record(title="Mr")
        self.assertFalse(Member.objects.exists())
        self.assertEqual(record.data["title"], "Mr.")
        self.assertEqual(record.source_data["title"], "Mr")
        self.assertEqual(record.data["phone_mobile"], "0771234567")
        self.assertEqual(record.data["phone_home"], "")
        self.assertEqual(record.data["gender"], "female")
        self.assertEqual(record.data["nic_no"], "901234567V")
        self.assertEqual(record.source_data["phone_mobile"], "771234567")
        self.assertIn("Branch", record.missing_fields)
        self.assertNotIn("Monthly salary", record.missing_fields)

    def test_dry_run_and_repeat_import_do_not_duplicate_or_overwrite_draft(self):
        path = self.write_csv([self.source_row()])
        call_command("import_member_csv", path, dry_run=True, stdout=StringIO())
        self.assertFalse(MemberMigrationRecord.objects.exists())
        call_command("import_member_csv", path, stdout=StringIO())
        record = MemberMigrationRecord.objects.get()
        record.data["office_address"] = "Collected later"
        record.save()
        call_command("import_member_csv", path, stdout=StringIO())
        self.assertEqual(MemberMigrationRecord.objects.count(), 1)
        record.refresh_from_db()
        self.assertEqual(record.data["office_address"], "Collected later")

    def test_blank_rows_skipped_and_invalid_source_dates_and_duplicate_nics_retained(
        self,
    ):
        path = self.write_csv(
            [
                self.source_row(admit_date="2014-02-30"),
                {},
                self.source_row(member_no="LEGACY-002", computer_no="C-002"),
            ]
        )
        records = read_member_csv(path)
        self.assertEqual(len(records), 2)
        self.assertEqual(records[0].data["admit_date"], "")
        self.assertEqual(records[0].source_data["admit_date"], "2014-02-30")
        self.assertIn("Admission date", records[0].missing_fields)
        self.assertTrue(
            any("invalid source date" in issue for issue in records[0].import_issues)
        )
        self.assertTrue(
            all(
                any("duplicated" in issue for issue in record.import_issues)
                for record in records
            )
        )

    def test_file_validation_rejects_missing_identity_duplicate_numbers_and_malformed_rows(
        self,
    ):
        for rows in [
            [self.source_row(member_no="")],
            [self.source_row(), self.source_row()],
        ]:
            with self.subTest(rows=len(rows)):
                with self.assertRaises(CommandError):
                    call_command(
                        "import_member_csv", self.write_csv(rows), stdout=StringIO()
                    )
        path = Path(self.temp_dir.name) / "malformed.csv"
        path.write_text("member_no,full_name\n1,Name,extra\n")
        with self.assertRaises(CommandError):
            call_command("import_member_csv", path, stdout=StringIO())
        self.assertFalse(MemberMigrationRecord.objects.exists())

    def test_conflicting_reimport_rolls_back_new_records(self):
        self.import_record()
        path = self.write_csv(
            [
                self.source_row(member_no="NEW-002", computer_no="C-002"),
                self.source_row(full_name="Different person"),
            ]
        )
        with self.assertRaises(CommandError):
            call_command("import_member_csv", path, stdout=StringIO())
        self.assertEqual(MemberMigrationRecord.objects.count(), 1)

    def test_dashboard_and_search_show_missing_fields(self):
        record = self.import_record()
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, "Members with missing information")
        self.assertContains(response, record.member_no)
        self.assertContains(response, "Date of birth")
        self.assertEqual(response.context["migration_count"], 1)
        self.assertContains(response, "1 imported profiles awaiting completion")
        for query in [
            record.member_no,
            record.full_name,
            record.data["nic_no"],
            record.data["computer_no"],
        ]:
            response = self.client.get(reverse("member_migration_list"), {"q": query})
            self.assertContains(response, record.member_no)

    def test_incomplete_details_can_be_saved_without_registering_or_changing_identity(
        self,
    ):
        record = self.import_record()
        url = reverse("member_migration_edit", args=[record.pk])
        response = self.client.get(url)
        self.assertContains(response, 'value="0771234567"')
        self.assertContains(response, "Original CSV values")
        response = self.client.post(
            url,
            {
                **record.data,
                "member_no": "TAMPERED",
                "title": "Ms.",
                "office_address": "Collected office address",
                "migration_action": "save_draft",
            },
        )
        self.assertRedirects(response, url)
        record.refresh_from_db()
        self.assertEqual(record.data["office_address"], "Collected office address")
        self.assertEqual(record.data["member_no"], "LEGACY-001")
        self.assertEqual(record.source_data["office_address"], "")
        self.assertNotIn("Office address", record.missing_fields)
        self.assertIn("Date of birth", record.missing_fields)
        record.data["computer_no"] = ""
        self.assertIn("Computer number", record.missing_fields)
        self.assertIsNone(record.member_id)
        self.assertFalse(Member.objects.exists())

    def test_imported_dates_addresses_and_generated_fields_are_visible_without_javascript(
        self,
    ):
        record = self.import_record(
            date_of_birth="1990-01-01T00:00:00",
            admit_date="2014-06-06T00:00:00",
            office_address="Imported Office",
            title="Ms",
        )
        response = self.client.get(reverse("member_migration_edit", args=[record.pk]))
        form = response.context["form"]
        self.assertEqual(str(form["date_of_birth"].value()), "1990-01-01")
        self.assertEqual(str(form["admit_date"].value()), "2014-06-06")
        self.assertEqual(form["office_address"].value(), "Imported Office")
        self.assertEqual(form["short_name"].value(), "Ms. L. Member")
        self.assertEqual(str(form["expected_retirement_date"].value()), "2050-01-01")
        self.assertContains(response, 'value="1990-01-01"')

    def test_registration_requires_all_required_fields_and_keeps_record_pending_on_error(
        self,
    ):
        record = self.import_record()
        response = self.client.post(
            reverse("member_migration_edit", args=[record.pk]), record.data
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.context["form"].cleaned_data["date_of_birth"], date(1990, 5, 2)
        )
        self.assertIn("district", response.context["form"].errors)
        self.assertFalse(Member.objects.exists())
        record.refresh_from_db()
        self.assertIsNone(record.member_id)

    def test_completion_uses_registration_workflow_and_removes_dashboard_reminder(self):
        membership_approval_policy()
        record = self.import_record()
        url = reverse("member_migration_edit", args=[record.pk])
        response = self.client.post(url, self.complete_payload(record))
        record.refresh_from_db()
        self.assertIsNotNone(
            record.member_id, getattr(response.context, "form", response.content)
        )
        member = record.member
        self.assertEqual(member.status, Member.Status.APPLICANT)
        self.assertEqual(member.phone_mobile, "0771234567")
        self.assertIsNotNone(member.expected_retirement_date)
        self.assertTrue(member.ledgers.exists())
        self.assertIsNotNone(record.completed_at)
        self.assertRedirects(
            response,
            reverse("member_detail", args=[member.pk]),
        )
        dashboard = self.client.get(reverse("dashboard"))
        self.assertEqual(dashboard.context["migration_count"], 0)
        response = self.client.get(reverse("member_migration_list"))
        self.assertNotContains(response, record.member_no)
        self.assertRedirects(
            self.client.post(url, self.complete_payload(record)),
            reverse("member_detail", args=[member.pk]),
        )
        self.assertEqual(Member.objects.count(), 1)

    def test_registration_failure_rolls_back_member_and_keeps_migration_record(self):
        from unittest.mock import patch
        from django.core.exceptions import ValidationError

        record = self.import_record()
        with patch(
            "members.transfer_services.initialize_member_ledger",
            side_effect=ValidationError("Ledger initialization failed"),
        ):
            response = self.client.post(
                reverse("member_migration_edit", args=[record.pk]),
                self.complete_payload(record),
            )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].errors)
        self.assertFalse(Member.objects.exists())
        record.refresh_from_db()
        self.assertIsNone(record.member_id)

    def test_unassigned_imports_are_hidden_from_ordinary_users_even_with_all_model_permissions(
        self,
    ):
        record = self.import_record()
        user = get_user_model().objects.create_user(
            username="migration-operator", is_staff=True
        )
        user.user_permissions.set(
            Permission.objects.filter(content_type__app_label="members")
        )
        self.client.force_login(user)
        self.assertNotContains(self.client.get(reverse("dashboard")), record.member_no)
        for name, args in [
            ("member_migration_list", []),
            ("member_migration_edit", [record.pk]),
        ]:
            url = reverse(name, args=args)
            self.assertEqual(self.client.get(url).status_code, 403)
            self.assertEqual(self.client.post(url, record.data).status_code, 403)

    def test_anonymous_users_must_sign_in(self):
        record = self.import_record()
        self.client.logout()
        self.assertEqual(
            self.client.get(reverse("member_migration_list")).status_code, 302
        )
        self.assertEqual(
            self.client.get(
                reverse("member_migration_edit", args=[record.pk])
            ).status_code,
            302,
        )
