"""Audit reachable workspace forms in Chrome using a disposable database.

Run: .venv/bin/python tests/run_responsive_ui.py
Set RESPONSIVE_AUDIT_ONLY=1 to record issues without failing the run.
Reports and screenshots are written to test-results/responsive/.
"""

import json
import logging
import os
from collections import deque
from datetime import date
from html.parser import HTMLParser
from pathlib import Path
import subprocess
import sys
import threading
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4
from wsgiref.simple_server import WSGIRequestHandler, make_server

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.urls.extend(value for key, value in attrs if key == "href" and value)


def main():
    from django.conf import settings

    database = "test_responsive_" + uuid4().hex[:12]
    settings.DATABASES["default"]["TEST"] = {"NAME": database}
    settings.DATABASES["default"]["CONN_MAX_AGE"] = 0
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
    settings.ALLOWED_HOSTS = ["testserver", "127.0.0.1", "localhost"]
    settings.DEBUG = True
    settings.SESSION_COOKIE_SECURE = False
    settings.CSRF_COOKIE_SECURE = False
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    import django

    django.setup()
    from django.contrib.auth.models import Group
    from django.contrib.staticfiles.handlers import StaticFilesHandler
    from django.core.wsgi import get_wsgi_application
    from django.db import connections
    from django.test import Client
    from django.test.runner import DiscoverRunner
    from django.urls import NoReverseMatch, get_resolver, resolve, reverse
    from members import models as m
    from members.test_salary_reports import SalaryReportTests as Fixture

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
        Fixture().generate()
        child = m.Child.objects.create(
            member=Fixture.member,
            name="Mobile layout child with a longer name",
            date_of_birth=date(2015, 1, 1),
        )
        child_type = m.ChildDepositType.objects.create(name="Mobile child savings")
        m.ChildDeposit.objects.create(child=child, deposit_type=child_type)
        policy, _ = m.FixDepositPolicy.objects.get_or_create(
            payment_type=Fixture.types["Fix Deposit"],
            defaults={"name": "Mobile fixed deposit policy"},
        )
        m.FixDepositAccount.objects.create(
            member=Fixture.member, policy=policy, cycle_started_on=Fixture.today
        )
        m.OpeningBalance.objects.get_or_create(member=Fixture.member)
        m.PaymentPlanTemplate.objects.create(name="Mobile monthly agreement")
        Group.objects.create(name="Member and financial operations")
        m.MemberMigrationRecord.objects.create(
            member_no="MOBILE-DRAFT",
            full_name="Mobile incomplete member",
            source_file="mobile-check.csv",
            source_row=2,
        )
        client = Client()
        client.force_login(Fixture.admin)
        queue = deque()
        for name in get_resolver().reverse_dict:
            if isinstance(name, str):
                try:
                    queue.append(reverse(name))
                except NoReverseMatch:
                    pass
        pages = []
        seen = set()
        skipped = []
        while queue:
            raw = queue.popleft()
            url = urlsplit(raw)
            if url.netloc or not url.path.startswith("/"):
                continue
            if url.path.startswith(
                ("/api/", "/static/", "/admin/django/", "/session/")
            ):
                continue
            match = resolve(url.path)
            name = match.url_name or ""
            if name in ("logout", "login", "board_applicants_report") or any(
                token in name
                for token in (
                    "_export",
                    "_backup",
                    "_apply",
                    "_document",
                    "_options",
                    "_template_download",
                )
            ):
                continue
            query = parse_qs(url.query)
            # Keep selection forms as well as their member-selected state.
            query = {
                key: value
                for key, value in query.items()
                if key in ("member", "deposit", "child")
            }
            signature = (name, tuple(sorted(query)))
            if signature in seen:
                continue
            seen.add(signature)
            response = client.get(url.path, query)
            if response.status_code != 200 or "text/html" not in response.get(
                "Content-Type", ""
            ):
                skipped.append({"route": name, "status": response.status_code})
                continue
            html = response.content.decode()
            if 'id="workspace"' not in html:
                continue
            path = response.wsgi_request.get_full_path()
            pages.append({"path": path, "route": name})
            parser = Links()
            parser.feed(html)
            queue.extend(parser.urls)
        pages.insert(0, {"path": reverse("login"), "route": "login", "anonymous": True})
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
        print(
            f"Auditing {len(pages)} workspace pages in a disposable database.",
            flush=True,
        )
        config = {
            "base": f"http://127.0.0.1:{server.server_port}",
            "cookie": {
                "name": settings.SESSION_COOKIE_NAME,
                "value": client.cookies[settings.SESSION_COOKIE_NAME].value,
            },
            "pages": pages,
            "skipped": skipped,
            "report": str(ROOT / "test-results/responsive"),
            "auditOnly": os.environ.get("RESPONSIVE_AUDIT_ONLY") == "1",
        }
        subprocess.run(
            ["node", "tests/responsive.browser.cjs"],
            input=json.dumps(config),
            text=True,
            cwd=ROOT,
            check=True,
            timeout=600,
        )
    finally:
        if server:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()
        runner.teardown_databases(old)


if __name__ == "__main__":
    main()
