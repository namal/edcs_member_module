from datetime import date

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .loan_forms import DeductionForm
from .models import District, LoanDeductionBatch, OfficeLocation


class LoanDeductionMonthTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser("month-picker-admin")
        cls.office = OfficeLocation.objects.create(
            district=District.objects.get(code="COL"),
            name="Month picker office",
            code="MONTH-Z",
        )

    def form(self, month, **overrides):
        return DeductionForm(
            {"month": month, "zonal_office": self.office.pk, **overrides},
            actor=self.admin,
        )

    def test_native_and_display_month_formats_select_the_same_month(self):
        for value in ("2026-12", "2026-12-17", "December 2026", "Dec 2026"):
            with self.subTest(value=value):
                form = self.form(value)
                self.assertTrue(form.is_valid(), form.errors)
                self.assertEqual(form.cleaned_data["month"], date(2026, 12, 1))

    def test_invalid_months_are_rejected(self):
        for value in ("", "2026-13", "2026-02-31", "not a month", "December 9999"):
            with self.subTest(value=value):
                form = self.form(value)
                self.assertFalse(form.is_valid())
                self.assertIn("month", form.errors)

    def test_picker_defaults_to_current_month_and_includes_the_year(self):
        form = DeductionForm(actor=self.admin)
        self.assertEqual(form["month"].value(), timezone.localdate().replace(day=1))
        self.assertIn('type="month"', str(form["month"]))
        self.assertIn(f'value="{timezone.localdate():%Y-%m}"', str(form["month"]))

    def test_selected_display_month_is_preserved_after_another_field_error(self):
        form = self.form("December 2026", zonal_office="")
        self.assertFalse(form.is_valid())
        self.assertNotIn("month", form.errors)
        self.assertIn('value="2026-12"', str(form["month"]))
        self.assertIn('value="0001-01"', str(self.form("0001-01")["month"]))

    def test_display_month_posts_successfully_to_deduction_generation(self):
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("loan_deduction_create"),
            {"month": "December 2026", "zonal_office": self.office.pk},
        )
        batch = LoanDeductionBatch.objects.get()
        self.assertEqual(batch.month, date(2026, 12, 1))
        self.assertRedirects(
            response, reverse("loan_deduction_detail", args=[batch.pk])
        )
