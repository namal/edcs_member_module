"""Exercise the monthly salary deduction report in Chrome and a disposable database.

Run: .venv/bin/python tests/run_salary_report_ui.py
No live members, entries, users or settings are changed.
"""

import json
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

    database = "test_salary_browser_" + uuid4().hex[:12]
    settings.DATABASES["default"]["TEST"] = {"NAME": database}
    settings.DATABASES["default"]["CONN_MAX_AGE"] = 0
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
    settings.ALLOWED_HOSTS = ["testserver", "127.0.0.1", "localhost"]
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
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
    from members.test_salary_reports import SalaryReportTests as Fixture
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
        before = Fixture().financial_snapshot()
        client = Client()
        client.force_login(Fixture.admin)
        assert (
            client.get("/reports/salary-deductions/new/")["X-Frame-Options"] == "DENY"
        )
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
            "loanReference": Fixture.loan.reference,
        }
        subprocess.run(
            ["node", "tests/salary-report.browser.cjs"],
            input=json.dumps(config),
            text=True,
            cwd=ROOT,
            check=True,
            timeout=150,
        )
        from django.core import mail

        report = m.SalaryDeductionReport.objects.get()
        assert report.status == "submitted"
        from decimal import Decimal

        assert report.grand_total == Decimal("20666.67")
        assert report.lines.get().is_finalised
        assert Fixture().financial_snapshot() == before
        assert len(mail.outbox) == 1 and mail.outbox[0].to == ["zone-one@example.com"]
        print(
            "Verified final report, single-office email and unchanged financial records in disposable database."
        )
    finally:
        if server:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()
        runner.teardown_databases(old)


if __name__ == "__main__":
    main()
