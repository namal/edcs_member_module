"""Exercise Account-to-Account Transfers in a disposable database.

Run: .venv/bin/python tests/run_account_transfers_ui.py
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

    database = "test_account_transfer_browser_" + uuid4().hex[:12]
    settings.DATABASES["default"]["TEST"] = {"NAME": database}
    settings.DATABASES["default"]["CONN_MAX_AGE"] = 0
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
    settings.ALLOWED_HOSTS = ["testserver", "127.0.0.1", "localhost"]
    settings.DEBUG = True
    settings.SESSION_COOKIE_SECURE = False
    settings.CSRF_COOKIE_SECURE = False
    import django

    django.setup()
    from django.utils import timezone
    from datetime import timedelta
    from decimal import Decimal
    from django.contrib.staticfiles.handlers import StaticFilesHandler
    from django.core.wsgi import get_wsgi_application
    from django.db import connections
    from django.test import Client
    from django.test.runner import DiscoverRunner
    from members import models as m
    from members.test_account_transfers import AccountTransferTests as Fixture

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
        client = Client()
        client.force_login(Fixture.operator)
        assert client.get("/account-transfers/new/")["X-Frame-Options"] == "DENY"
        admin_client = Client()
        admin_client.force_login(Fixture.admin)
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
            "loan": Fixture.loan.pk,
            "secondLoan": Fixture.second_loan.pk,
            "source": Fixture.source.pk,
            "destination": Fixture.destination.pk,
            "adminCookie": {
                "name": settings.SESSION_COOKIE_NAME,
                "value": admin_client.cookies[settings.SESSION_COOKIE_NAME].value,
            },
            "past": str(timezone.localdate() - timedelta(days=1)),
        }
        subprocess.run(
            ["node", "tests/account-transfers.browser.cjs"],
            input=json.dumps(config),
            text=True,
            cwd=ROOT,
            check=True,
            timeout=150,
        )
        obj = m.AccountTransfer.objects.get()
        assert obj.status == "reversed" and obj.reversal_status == "completed"
        assert obj.source_entry.debit == 15000
        assert (
            obj.loan_repayment.principal == 13000
            and obj.loan_repayment.interest == 2000
        )
        assert obj.loan_repayment.posted_on == timezone.localdate() - timedelta(days=1)
        assert obj.loan_repayment.source_module == "account_transfer"
        assert (
            obj.source_entry.reference == obj.loan_repayment.reference == obj.reference
        )
        assert obj.loan_reversal.principal == 13000
        assert not m.PaymentReceipt.objects.exists()
        Fixture.loan.refresh_from_db()
        assert Fixture.loan.outstanding_principal == 300000
        print(
            "Verified paired internal postings, independent approval, shared loan allocation, retained history and reversal in the disposable database."
        )
    finally:
        if server:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()
        runner.teardown_databases(old)


if __name__ == "__main__":
    main()
