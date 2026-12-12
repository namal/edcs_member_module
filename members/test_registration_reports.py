import csv
import io
from datetime import date, timedelta

from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from . import models as m
from . import test_transactions as fixture
from .test_support import legacy_member


class RegistrationReportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        fixture.TransactionTests.setUpTestData.__func__(cls)
        cls.user.user_permissions.add(Permission.objects.get(codename="view_member"))
        cls.status_members = {m.Member.Status.ACTIVE: cls.member}
        for index, status in enumerate(m.Member.Status.values):
            if status == m.Member.Status.ACTIVE:
                continue
            cls.status_members[status] = legacy_member(
                district=cls.member.district,
                office_location=cls.member.office_location,
                school=cls.member.school,
                lager=cls.member.lager,
                member_no=f"REG-{status}",
                full_name=f"Registration {status}",
                nic_no=f"1990123456{index:02d}",
                salary="0",
                status=status,
                admit_date=date(2020, 1, 1),
                pension_date=(
                    timezone.localdate() if status == m.Member.Status.RETIRED else None
                ),
            )

    def setUp(self):
        self.client.force_login(self.user)
        self.url = reverse("member_registration_report")

    def csv_rows(self, response):
        return list(
            csv.DictReader(
                io.StringIO(b"".join(response.streaming_content).decode("utf-8-sig"))
            )
        )

    def test_all_status_levels_are_included_and_link_to_member_dashboards(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            {row["code"] for row in response.context["status_counts"]},
            set(m.Member.Status.values),
        )
        self.assertEqual(
            response.context["member_count"], len(m.Member.Status.values) + 1
        )
        for member in self.status_members.values():
            self.assertContains(response, member.member_no)
            self.assertContains(response, reverse("member_dashboard", args=[member.pk]))
        self.assertNotContains(response, self.foreign.full_name)

    def test_status_search_and_registration_dates_filter_members(self):
        for status, member in self.status_members.items():
            response = self.client.get(
                self.url, {"status": status, "q": member.member_no}
            )
            self.assertEqual(response.context["member_count"], 1)
            self.assertEqual(response.context["page_obj"][0].pk, member.pk)
        today = timezone.localdate()
        response = self.client.get(self.url, {"date_from": today, "date_to": today})
        self.assertEqual(
            response.context["member_count"], len(m.Member.Status.values) + 1
        )
        response = self.client.get(self.url, {"date_to": today - timedelta(days=1)})
        self.assertEqual(response.context["member_count"], 0)

    def test_csv_includes_all_statuses_and_keeps_filters(self):
        rows = self.csv_rows(self.client.get(self.url, {"export": "csv"}))
        self.assertEqual(len(rows), len(m.Member.Status.values) + 1)
        self.assertEqual({row["Status"] for row in rows}, set(m.Member.Status.labels))
        rows = self.csv_rows(
            self.client.get(self.url, {"status": "applicant", "export": "csv"})
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["Status"], "Applicant")

    def test_invalid_and_inaccessible_filters_do_not_show_other_members(self):
        for filters in (
            {"status": "unknown"},
            {"date_from": "invalid"},
            {"district": self.foreign.district_id},
            {"date_from": "2026-12-31", "date_to": "2026-01-01"},
        ):
            response = self.client.get(self.url, filters)
            self.assertTrue(response.context["form"].errors)
            self.assertEqual(response.context["member_count"], 0)
            response = self.client.get(self.url, {**filters, "export": "csv"})
            self.assertEqual(response.status_code, 400)

    def test_export_includes_other_pages_and_escapes_spreadsheet_formulas(self):
        for index in range(12):
            m.Member.objects.create(
                district=self.member.district,
                office_location=self.member.office_location,
                member_no=f"REG-EXTRA-{index}",
                full_name="=unsafe()",
                nic_no=f"1990111111{index:02d}",
                admit_date=date(2020, 1, 1),
            )
        report = self.client.get(self.url)
        self.assertTrue(report.context["page_obj"].has_next())
        rows = self.csv_rows(self.client.get(self.url, {"export": "csv"}))
        self.assertEqual(len(rows), len(m.Member.Status.values) + 13)
        self.assertEqual(
            {
                row["Member name"]
                for row in rows
                if row["Member ID"].startswith("REG-EXTRA-")
            },
            {"'=unsafe()"},
        )

    def test_permission_and_login_required_and_report_is_read_only(self):
        before = (
            m.Member.objects.count(),
            m.MemberLedger.objects.count(),
            m.PaymentTransaction.objects.count(),
        )
        self.client.get(self.url)
        self.csv_rows(self.client.get(self.url, {"export": "csv"}))
        self.assertEqual(
            before,
            (
                m.Member.objects.count(),
                m.MemberLedger.objects.count(),
                m.PaymentTransaction.objects.count(),
            ),
        )
        self.assertEqual(self.client.post(self.url).status_code, 405)
        self.user.user_permissions.clear()
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)
