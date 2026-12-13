from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase

from .test_contributions import setup_records


class LoanFirstMonthMigrationTests(TransactionTestCase):
    def test_existing_first_payment_and_balances_are_preserved(self):
        setup_records(self)
        previous = [("members", "0052_loan_first_instalment_interest")]
        current = [("members", "0053_loan_first_month_amounts")]
        executor = MigrationExecutor(connection)
        executor.migrate(previous)
        try:
            apps = executor.loader.project_state(previous).apps
            Loan = apps.get_model("members", "LoanAccount")
            Instalment = apps.get_model("members", "LoanInstalment")
            Product = apps.get_model("members", "LoanMaster")
            product = Product.objects.create(
                code="OLD", name="Existing loan", interest_rate=8
            )
            loan = Loan.objects.create(
                member_id=self.member.pk,
                ledger_id=self.member.ledgers.get(status="active").pk,
                product=product,
                account_number="EXISTING-FIRST",
                department_record=True,
                amount=12000,
                period_months=12,
                interest_rate=8,
                rate_frequency="annual",
                calculation_method="flat",
                monthly_principal=1000,
                monthly_interest=100,
                monthly_payment=1100,
                first_instalment_interest=25,
                first_repayment_date=self.today,
                approval_date=self.today,
                outstanding_principal=12000,
                outstanding_interest=1225,
                created_by_id=self.admin.pk,
            )
            row = Instalment.objects.create(
                loan=loan,
                number=1,
                due_date=self.today,
                opening_principal=12000,
                principal=1000,
                interest=125,
                closing_principal=11000,
            )
            executor = MigrationExecutor(connection)
            executor.migrate(current)
            migrated_apps = executor.loader.project_state(current).apps
            migrated = migrated_apps.get_model("members", "LoanAccount").objects.get(
                pk=loan.pk
            )
            self.assertEqual(migrated.first_installment, 1000)
            self.assertEqual(migrated.first_interest, 125)
            self.assertEqual(migrated.outstanding_principal, 12000)
            self.assertEqual(migrated.outstanding_interest, 1225)
            preserved = migrated_apps.get_model(
                "members", "LoanInstalment"
            ).objects.get(pk=row.pk)
            self.assertEqual(preserved.principal, 1000)
            self.assertEqual(preserved.interest, 125)
            self.assertEqual(preserved.closing_principal, 11000)
        finally:
            executor = MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())
