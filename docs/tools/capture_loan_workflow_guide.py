"""Capture the current loan workflow with training records in a disposable database."""

import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import threading
from uuid import uuid4
from wsgiref.simple_server import WSGIRequestHandler, make_server

ROOT = Path(__file__).resolve().parents[2]
ASSETS = ROOT / "docs/loan_workflow_assets"
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")


def main():
    from django.conf import settings

    database = "test_loan_guide_" + uuid4().hex[:12]
    settings.DATABASES["default"]["TEST"] = {"NAME": database}
    settings.DATABASES["default"]["CONN_MAX_AGE"] = 0
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
    settings.ALLOWED_HOSTS = ["testserver", "localhost", "127.0.0.1"]
    settings.DEBUG = True
    settings.SESSION_COOKIE_SECURE = False
    settings.CSRF_COOKIE_SECURE = False
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    import django

    django.setup()
    from django.contrib.staticfiles.handlers import StaticFilesHandler
    from django.core.wsgi import get_wsgi_application
    from django.db import connections
    from django.test import Client
    from django.test.runner import DiscoverRunner
    from django.utils import timezone
    from members import models as m
    from members.test_loans import LoanWorkflowTests as Fixture

    class QuietHandler(WSGIRequestHandler):
        def log_message(self, *args):
            pass

    logging.disable(logging.CRITICAL)
    runner = DiscoverRunner(verbosity=0, interactive=False)
    old = runner.setup_databases()
    server = None
    try:
        assert settings.DATABASES["default"]["NAME"] == database
        Fixture.setUpTestData()
        Fixture.admin.first_name = "Training"
        Fixture.admin.last_name = "Administrator"
        Fixture.admin.save(update_fields=["first_name", "last_name"])
        Fixture.member.full_name = "Training Member"
        Fixture.member.computer_no = "10021"
        Fixture.member.save(update_fields=["full_name", "computer_no"])
        office = Fixture.member.office_location
        office.name = "Training Zonal Office"
        office.save(update_fields=["name"])
        client = Client()
        client.force_login(Fixture.admin)
        ASSETS.mkdir(parents=True, exist_ok=True)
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
            "office": office.pk,
            "today": str(timezone.localdate()),
            "assets": str(ASSETS),
        }
        subprocess.run(
            ["node", "docs/tools/capture_loan_workflow_screenshots.cjs"],
            input=json.dumps(config),
            text=True,
            cwd=ROOT,
            check=True,
            timeout=240,
        )
        from decimal import Decimal

        loan = m.LoanAccount.objects.get(product__code="TRAIN-WELFARE")
        assert loan.amount == 200000 and loan.period_months == 24
        assert loan.outstanding_total == Decimal("222333.34")
        assert loan.remaining_months == 23
        assert m.LoanDeductionLine.objects.filter(instalment__loan=loan).count() == 1
        report = m.SalaryDeductionReport.objects.get()
        assert report.status == "draft"
        assert report.lines.get().loans == Decimal("9666.66")
        evidence = json.loads((ASSETS / "capture-evidence.json").read_text())
        evidence["verified"] = {
            "loan_principal": "200000.00",
            "months": 24,
            "annual_flat_rate": "8.00",
            "first_instalment": "9666.66",
            "total_before_receipt": "232000.00",
            "received": "9666.66",
            "outstanding_after_receipt": str(loan.outstanding_total),
            "remaining_months_after_receipt": loan.remaining_months,
            "salary_report_loan_total": "9666.66",
            "loan_only_sheet_not_required_for_salary_report": True,
            "deduction_generation_preserved_balance": True,
        }
        (ASSETS / "capture-evidence.json").write_text(
            json.dumps(evidence, indent=2) + "\n"
        )
        print("Captured and verified the loan workflow using training records.")
    finally:
        if server:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()
        runner.teardown_databases(old)


if __name__ == "__main__":
    main()
