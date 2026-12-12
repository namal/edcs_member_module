from types import SimpleNamespace
from unittest.mock import patch

from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase, override_settings
from django.urls import get_script_prefix, reverse, set_script_prefix

from .middleware import PrivateSessionMiddleware
from .session_policy import LAST_ACTIVITY, SCOPE


@override_settings(SESSION_COOKIE_AGE=900)
class ScriptPrefixSessionTests(SimpleTestCase):
    def setUp(self):
        self.addCleanup(set_script_prefix, get_script_prefix())

    def request(self, route, prefix):
        set_script_prefix(prefix or "/")
        path = reverse(route)
        with override_settings(FORCE_SCRIPT_NAME=prefix or None):
            request = RequestFactory().get(
                path.removeprefix(prefix), SCRIPT_NAME=prefix
            )
        request.user = SimpleNamespace(is_authenticated=True, pk=1)
        request.session = {LAST_ACTIVITY: 400, SCOPE: "test-scope"}
        middleware = PrivateSessionMiddleware(lambda request: HttpResponse())
        with patch("config.middleware.time.time", return_value=1000):
            middleware(request)
        return request

    def test_status_poll_preserves_idle_deadline_at_root_and_under_prefix(self):
        for prefix in ("", "/member-system"):
            with self.subTest(prefix=prefix):
                request = self.request("session_status", prefix)
                self.assertEqual(request.session[LAST_ACTIVITY], 400)

    def test_logout_does_not_refresh_idle_deadline_under_prefix(self):
        request = self.request("logout", "/member-system")
        self.assertEqual(request.session[LAST_ACTIVITY], 400)

    def test_navigation_refreshes_idle_deadline_under_prefix(self):
        request = self.request("dashboard", "/member-system")
        self.assertEqual(request.session[LAST_ACTIVITY], 1000)
