from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase, Client
from django.urls import reverse
from django.utils import timezone

from . import models as m
from .board_models import BoardApproval
from .test_contributions import setup_records


class ApplicantReportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        setup_records(cls, applicant=True)
        cls.operator.user_permissions.add(
            *Permission.objects.filter(
                codename__in=["view_boardapproval", "record_board_approval"]
            )
        )
        cls.office2 = m.OfficeLocation.objects.create(
            district=cls.district, name="Report zone two", code="PR-Z2"
        )
        cls.office3 = m.OfficeLocation.objects.create(
            district=cls.district, name="Report zone three", code="PR-Z3"
        )
        cls.rows = [cls.member]
        for number, office in enumerate([cls.office2, cls.office3], 2):
            school = m.School.objects.create(
                district=cls.district,
                zonal_office=office,
                name=f"Report department {number}",
                code=f"PR-D{number}",
            )
            cls.rows.append(
                m.Member.objects.create(
                    district=cls.district,
                    office_location=office,
                    school=school,
                    full_name=f"Applicant report member {number}",
                    member_no=f"PR-{number}",
                    nic_no=f"19901234567{number}",
                    phone_mobile="0771234567",
                    private_address="Home",
                    office_address=f"Workplace address {number}",
                )
            )

    def setUp(self):
        self.client.force_login(self.operator)
        self.url = reverse("board_applicants_report")

    def state(self):
        return (
            list(m.Member.objects.order_by("pk").values()),
            m.MemberLedger.objects.count(),
            m.BoardApproval.objects.count(),
            m.AuditLog.objects.count(),
            m.MemberAuditEvent.objects.count(),
        )

    def test_print_all_is_read_only_and_has_board_signature_sections(self):
        before = self.state()
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["total"], 3)
        for row in self.rows:
            self.assertContains(response, row.full_name)
            self.assertContains(response, row.nic_no)
        for text in (
            "A4 landscape",
            "Board decision",
            "Prepared by",
            "Reviewed by",
            "Board authorisation",
            "School / workplace",
            "Total applicants: 3",
        ):
            self.assertContains(response, text)
        self.assertEqual(self.state(), before)

    def test_selected_list_retains_its_selection_in_pdf_link(self):
        before = self.state()
        response = self.client.post(
            self.url, {"members": [self.rows[1].pk], "report_action": "print"}
        )
        self.assertEqual(response.context["total"], 1)
        self.assertContains(response, self.rows[1].full_name)
        self.assertNotContains(response, self.rows[2].full_name)
        self.assertIn(f"members={self.rows[1].pk}", response.context["report_query"])
        self.assertEqual(self.state(), before)

    def test_one_or_multiple_zonal_offices_can_be_printed(self):
        response = self.client.get(self.url, {"zonal_office": self.office2.pk})
        self.assertEqual(response.context["total"], 1)
        response = self.client.get(
            self.url, {"zonal_offices": [self.office2.pk, self.office3.pk]}
        )
        self.assertEqual(response.context["total"], 2)
        self.assertNotContains(response, self.member.full_name)
        self.assertContains(response, "Workplace address 2")

    def test_pdf_download_is_a_read_only_pdf(self):
        before = self.state()
        response = self.client.post(
            self.url, {"members": [self.member.pk], "report_action": "pdf"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertTrue(response.content.startswith(b"%PDF-"))
        self.assertGreater(len(response.content), 1500)
        self.assertEqual(self.state(), before)

    def test_approved_members_and_stale_or_forged_selection_are_excluded(self):
        BoardApproval.record(
            actor=self.admin,
            board_approval_date=timezone.localdate(),
            member_ids=[self.member.pk],
        )
        response = self.client.get(self.url)
        self.assertEqual(response.context["total"], 2)
        self.assertNotContains(response, self.member.full_name)
        for selected in ([self.member.pk], [999999], ["invalid"]):
            self.assertEqual(
                self.client.post(
                    self.url, {"members": selected, "report_action": "print"}
                ).status_code,
                400,
            )

    def test_board_view_permission_allows_central_printing_without_zonal_assignment(
        self,
    ):
        user = get_user_model().objects.create_user("print-only-board")
        user.user_permissions.add(Permission.objects.get(codename="view_boardapproval"))
        self.client.force_login(user)
        response = self.client.get(self.url)
        self.assertEqual(response.context["total"], 3)
        self.assertContains(response, self.rows[-1].full_name)
        self.assertContains(response, 'id="applicant-report-selection"')
        selected = self.client.post(
            self.url, {"members": [self.member.pk], "report_action": "print"}
        )
        self.assertEqual(selected.status_code, 200)
        self.assertEqual(selected.context["total"], 1)
        self.assertFalse(m.BoardApproval.objects.exists())
        user.user_permissions.clear()
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(Client().get(self.url).status_code, 302)

    def test_invalid_filters_or_empty_selected_submission_do_not_print_everyone(self):
        self.assertEqual(
            self.client.get(self.url, {"zonal_offices": ["99999"]}).status_code, 400
        )
        self.assertEqual(
            self.client.post(self.url, {"report_action": "pdf"}).status_code, 400
        )
