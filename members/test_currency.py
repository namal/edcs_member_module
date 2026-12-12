from decimal import Decimal
from uuid import uuid4

from django import forms
from django.template import Context, Template
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from .currency import format_currency
from .currency_forms import CurrencyInputMixin
from .test_contributions import setup_records
from . import models as m


class CurrencyFormattingTests(SimpleTestCase):
    def test_record_labels_accept_decimal_strings_as_well_as_decimal_objects(self):
        account = m.PaymentType(name="Savings")
        for model in (m.PaymentPlanAmount, m.OpeningBalanceAmount):
            self.assertEqual(
                str(model(payment_type=account, amount="1234.50")), "Savings · 1,234.50"
            )

    def test_exact_grouping_two_decimals_and_rounding(self):
        for value, expected in [
            (0, "0.00"),
            ("1000", "1,000.00"),
            (Decimal("1234567.89"), "1,234,567.89"),
            ("9999999999999999.99", "9,999,999,999,999,999.99"),
            ("-1234.565", "-1,234.57"),
            ("1,234.50", "1,234.50"),
            (None, ""),
            ("", ""),
            ("NaN", ""),
            ("1,23.45", ""),
        ]:
            with self.subTest(value=value):
                self.assertEqual(format_currency(value), expected)

    def test_templates_format_amounts_but_preserve_identifiers_rates_and_counts(self):
        template = Template(
            "{% load currency %}{{ amount|currency }}|{{ salary|currency_field:'Monthly salary (LKR)' }}|{{ number|currency_field:'member_no' }}|{{ rate|currency_field:'interest_rate' }}|{{ count|currency_field:'total_members' }}"
        )
        self.assertEqual(
            template.render(
                Context(
                    {
                        "amount": Decimal("1234567.89"),
                        "salary": "150000",
                        "number": "0012345",
                        "rate": "8.1250",
                        "count": "1200",
                    }
                )
            ),
            "1,234,567.89|150,000.00|0012345|8.1250|1200",
        )

    def test_grouped_form_input_retains_limits_precision_and_prefixes(self):
        class AmountForm(CurrencyInputMixin, forms.Form):
            amount = forms.DecimalField(max_digits=14, decimal_places=2, min_value=0)
            interest_rate = forms.DecimalField(max_digits=7, decimal_places=4)

        form = AmountForm(
            {"row-amount": "1,234.56", "row-interest_rate": "8.1250"}, prefix="row"
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["amount"], Decimal("1234.56"))
        self.assertEqual(form.cleaned_data["interest_rate"], Decimal("8.1250"))
        for value in ("1,23.45", "1,234.567", "-1,234.56", "1,000,000,000,000.00"):
            with self.subTest(value=value):
                self.assertFalse(
                    AmountForm({"amount": value, "interest_rate": "8"}).is_valid()
                )


class CurrencyWorkflowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        setup_records(cls)
        cls.product = m.LoanMaster.objects.create(
            code="CURRENCY", name="Currency loan", interest_rate=8
        )

    def test_grouped_loan_entry_displays_comma_amounts_and_keeps_api_numeric(self):
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("loan_account_create"),
            {
                "member": self.member.pk,
                "loan_name": self.product.pk,
                "account_number": "1234567",
                "amount": "12,000.00",
                "period_months": 12,
                "rate_frequency": "annual",
                "monthly_principal": "1,000.00",
                "monthly_interest": "1,200.00",
                "first_repayment_date": str(self.today),
                "operation_key": uuid4(),
            },
        )
        self.assertEqual(response.status_code, 302)
        loan = m.LoanAccount.objects.get()
        self.assertEqual(loan.amount, 12000)
        detail = self.client.get(response.url)
        for text in ("12,000.00", "1,100.00", "13,200.00", "1234567"):
            self.assertContains(detail, text)
        self.assertNotContains(detail, "1,234,567")
        self.assertContains(self.client.get(reverse("loan_finance")), "2,600.00")
        payload = self.client.get(reverse("loan_finance"), {"format": "json"}).json()
        self.assertEqual(payload["loans"][0]["approved_amount"], "12000.00")
        self.assertEqual(payload["totals"]["total_salary_deduction"], "2600.00")
