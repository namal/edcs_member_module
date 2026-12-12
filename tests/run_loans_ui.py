"""Exercise Loan Department entry, Finance retrieval and received repayment in Chrome.

Run: .venv/bin/python tests/run_loans_ui.py
No live members, entries, users or settings are changed.
"""

import json
from decimal import Decimal
import logging
import os
from pathlib import Path
import subprocess
import sys
import threading
from uuid import uuid4
from wsgiref.simple_server import WSGIRequestHandler, make_server

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")


def main():
    from django.conf import settings

    database = "test_loan_browser_" + uuid4().hex[:12]
    settings.DATABASES["default"]["TEST"] = {"NAME": database}
    settings.DATABASES["default"]["CONN_MAX_AGE"] = 0
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
    settings.ALLOWED_HOSTS = ["testserver", "127.0.0.1", "localhost"]
    settings.DEBUG = True
    settings.SESSION_COOKIE_SECURE = False
    settings.CSRF_COOKIE_SECURE = False
    import django

    django.setup()
    from django.contrib.auth.models import Permission
    from django.contrib.staticfiles.handlers import StaticFilesHandler
    from django.core.wsgi import get_wsgi_application
    from django.db import connections
    from django.test import Client
    from django.test.runner import DiscoverRunner
    from members import models as m
    from members.test_loans import LoanWorkflowTests as Fixture
    from django.urls import reverse
    from django.utils import timezone

    class QuietHandler(WSGIRequestHandler):
        def log_message(self, *args):
            pass

    logging.getLogger("django.server").setLevel(logging.ERROR)
    runner = DiscoverRunner(verbosity=0, interactive=False)
    old = runner.setup_databases()
    server = None
    try:
        assert settings.DATABASES["default"]["NAME"] == database
        Fixture.setUpTestData()
        Fixture.operator.user_permissions.set(
            Permission.objects.filter(content_type__app_label="members")
        )
        client = Client()
        client.force_login(Fixture.admin)
        assert client.get("/loans/new/")["X-Frame-Options"] == "DENY"
        server = make_server(
            "127.0.0.1",
            0,
            StaticFilesHandler(get_wsgi_application()),
            handler_class=QuietHandler,
        )

        def serve():
            try:
                server.serve_forever()
            finally:
                connections.close_all()

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        config = {
            "base": f"http://127.0.0.1:{server.server_port}",
            "cookie": {
                "name": settings.SESSION_COOKIE_NAME,
                "value": client.cookies[settings.SESSION_COOKIE_NAME].value,
            },
            "member": Fixture.member.pk,
            "office": Fixture.member.office_location_id,
            "today": str(timezone.localdate()),
            "adminLoanUrl": reverse("admin:members_loanaccount_change", args=[0]),
        }
        subprocess.run(
            ["node", "tests/loans.browser.cjs"],
            input=json.dumps(config),
            text=True,
            cwd=ROOT,
            check=True,
            timeout=150,
        )
        loan = m.LoanAccount.objects.get()
        assert loan.amount == 200000 and loan.period_months == 24
        assert loan.status == "active" and loan.outstanding_total == Decimal(
            "229716.59"
        )
        assert loan.first_installment == 8000 and loan.first_interest == 50
        first = loan.instalments.get(number=1)
        second = loan.instalments.get(number=2)
        assert first.principal == 8000 and first.interest == 50
        assert second.principal == Decimal("8333.33") and second.interest == Decimal(
            "1333.33"
        )
        assert loan.postings.filter(kind="repayment").count() == 1
        assert m.LoanDeductionLine.objects.count() == 0
        assert m.SalaryDeductionReport.objects.count() == 0
        Fixture.product.refresh_from_db()
        assert Fixture.product.amount == 300000 and Fixture.product.period_months == 18
        print(
            "Verified loan balances and immutable product defaults in the disposable database."
        )
    finally:
        if server:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()
        runner.teardown_databases(old)


if __name__ == "__main__":
    main()
