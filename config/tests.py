from datetime import timedelta

from django.conf import settings
from django.contrib.auth import SESSION_KEY, get_user_model
from django.contrib.sessions.models import Session
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone


@override_settings(SESSION_COOKIE_AGE=900)
class SessionSecurityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_superuser(
            "session-admin", password="test-session-password"
        )

    def setUp(self):
        self.client.force_login(self.user)

    def expire_session(self):
        Session.objects.filter(session_key=self.client.session.session_key).update(
            expire_date=timezone.now() - timedelta(seconds=1)
        )

    def test_login_uses_browser_session_cookie_and_short_server_expiry(self):
        self.client.logout()
        before = timezone.now()
        response = self.client.post(
            reverse("login"),
            {"username": self.user.username, "password": "test-session-password"},
        )
        self.assertRedirects(response, reverse("administration"))
        cookie = response.cookies[settings.SESSION_COOKIE_NAME]
        self.assertEqual(cookie["max-age"], "")
        self.assertEqual(cookie["expires"], "")
        self.assertTrue(cookie["httponly"])
        session = Session.objects.get(session_key=cookie.value)
        self.assertGreaterEqual(session.expire_date, before + timedelta(seconds=900))
        self.assertLessEqual(
            session.expire_date, timezone.now() + timedelta(seconds=900)
        )

    def test_activity_refreshes_live_session(self):
        key = self.client.session.session_key
        Session.objects.filter(session_key=key).update(
            expire_date=timezone.now() + timedelta(seconds=30)
        )
        before = timezone.now()
        response = self.client.post(reverse("session_activity"))
        self.assertEqual(response.status_code, 204)
        session = Session.objects.get(session_key=key)
        self.assertGreaterEqual(session.expire_date, before + timedelta(seconds=900))
        self.assertEqual(session.get_decoded()[SESSION_KEY], str(self.user.pk))

    def test_expired_session_cannot_be_refreshed(self):
        key = self.client.session.session_key
        self.expire_session()
        response = self.client.post(reverse("session_activity"))
        self.assertEqual(response.status_code, 401)
        self.assertNotIn(SESSION_KEY, self.client.session)
        self.assertLess(
            Session.objects.get(session_key=key).expire_date, timezone.now()
        )

    def test_expired_session_is_rejected_across_workspace_and_admin(self):
        for name in ("dashboard", "administration", "admin:index"):
            with self.subTest(name=name):
                self.client.force_login(self.user)
                self.expire_session()
                response = self.client.get(reverse(name))
                self.assertEqual(response.status_code, 302)
                self.assertIn("login", response.url)

    def test_activity_requires_post_authentication_and_csrf(self):
        url = reverse("session_activity")
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertEqual(Client().post(url).status_code, 401)
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.user)
        self.assertEqual(csrf_client.post(url).status_code, 403)
        response = csrf_client.get(reverse("administration"))
        token = response.context["session_policy"]["csrfToken"]
        self.assertEqual(csrf_client.post(url, HTTP_X_CSRFTOKEN=token).status_code, 204)

    def test_workspace_and_advanced_admin_have_idle_monitor_and_no_cache(self):
        scope = None
        for name in ("dashboard", "administration", "admin:index"):
            with self.subTest(name=name):
                response = self.client.get(reverse(name))
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, 'id="session-policy"')
                self.assertContains(response, "js/session.js")
                self.assertIn("no-store", response.headers["Cache-Control"])
                self.assertIn("private", response.headers["Cache-Control"])
                policy = response.context["session_policy"]
                self.assertEqual(policy["timeout"], 900)
                self.assertNotEqual(policy["scope"], self.client.session.session_key)
                if scope is not None:
                    self.assertEqual(policy["scope"], scope)
                scope = policy["scope"]

    def test_logout_invalidates_session_and_next_login_uses_new_tab_scope(self):
        response = self.client.get(reverse("administration"))
        scope = response.context["session_policy"]["scope"]
        key = self.client.session.session_key
        self.assertEqual(self.client.get(reverse("logout")).status_code, 405)
        response = self.client.post(reverse("logout"))
        self.assertRedirects(response, reverse("login"))
        self.assertFalse(Session.objects.filter(session_key=key).exists())
        self.client.force_login(self.user)
        response = self.client.get(reverse("administration"))
        self.assertNotEqual(response.context["session_policy"]["scope"], scope)

    def test_expiry_notice_on_login_has_no_idle_monitor(self):
        self.client.logout()
        response = self.client.get(reverse("login"), {"expired": "1"})
        self.assertContains(response, "Your session has expired.")
        self.assertNotContains(response, "js/session.js")

    @override_settings(SESSION_COOKIE_AGE=120)
    def test_configured_timeout_reaches_the_browser(self):
        response = self.client.get(reverse("administration"))
        self.assertEqual(response.context["session_policy"]["timeout"], 120)

    def set_idle_age(self, seconds):
        import time

        session = self.client.session
        session["idle_last_activity"] = time.time() - seconds
        session.save()
        return session.session_key, session["idle_last_activity"]

    def test_expired_login_link_clears_idle_authentication_without_redirect_loop(self):
        key, _ = self.set_idle_age(901)
        for _ in range(3):
            response = self.client.get(reverse("login"), {"expired": "1"})
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, "Your session has expired.")
            self.assertNotContains(response, "js/session.js")
        self.assertFalse(Session.objects.filter(session_key=key).exists())
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_status_check_does_not_refresh_idle_deadline(self):
        key, last = self.set_idle_age(600)
        response = self.client.get(reverse("session_status"))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["authenticated"])
        self.assertGreater(response.json()["remaining"], 298)
        self.assertLessEqual(response.json()["remaining"], 300)
        self.assertEqual(
            Session.objects.get(session_key=key).get_decoded()["idle_last_activity"],
            last,
        )
        self.assertIn("no-store", response["Cache-Control"])

    def test_server_idle_expiry_is_enforced_despite_a_live_database_session(self):
        key, _ = self.set_idle_age(901)
        self.assertGreater(
            Session.objects.get(session_key=key).expire_date, timezone.now()
        )
        response = self.client.get(reverse("session_status"))
        self.assertEqual(response.status_code, 401)
        self.assertFalse(response.json()["authenticated"])
        self.assertFalse(Session.objects.filter(session_key=key).exists())

    def test_navigation_and_genuine_heartbeat_refresh_the_idle_timestamp(self):
        key, last = self.set_idle_age(600)
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertGreater(
            Session.objects.get(session_key=key).get_decoded()["idle_last_activity"],
            last,
        )
        key, last = self.set_idle_age(600)
        self.assertEqual(self.client.post(reverse("session_activity")).status_code, 204)
        self.assertGreater(
            Session.objects.get(session_key=key).get_decoded()["idle_last_activity"],
            last,
        )

    def test_background_api_requests_do_not_extend_idle_timestamp(self):
        key, last = self.set_idle_age(600)
        response = self.client.get(
            reverse("office_options"), HTTP_SEC_FETCH_MODE="cors"
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            Session.objects.get(session_key=key).get_decoded()["idle_last_activity"],
            last,
        )

    def test_manual_json_logout_deletes_session_and_returns_no_redirect(self):
        policy = self.client.get(reverse("dashboard")).context["session_policy"]
        key = self.client.session.session_key
        response = self.client.post(
            reverse("logout"),
            HTTP_ACCEPT="application/json",
            HTTP_X_SESSION_SCOPE=policy["scope"],
        )
        self.assertEqual(response.status_code, 204)
        self.assertFalse(Session.objects.filter(session_key=key).exists())
        self.assertEqual(self.client.get(reverse("login")).status_code, 200)

    def test_old_tab_cannot_refresh_or_logout_a_newer_login(self):
        policy = self.client.get(reverse("dashboard")).context["session_policy"]
        session = self.client.session
        session["idle_scope"] = "new-login-scope"
        session.save()
        for route in ("session_activity", "logout"):
            response = self.client.post(
                reverse(route),
                HTTP_ACCEPT="application/json",
                HTTP_X_SESSION_SCOPE=policy["scope"],
            )
            self.assertEqual(response.status_code, 409)
            self.assertEqual(response.json()["scope"], "new-login-scope")
            self.assertIn(SESSION_KEY, self.client.session)

    def test_status_supplies_fresh_csrf_after_rotation_without_signing_out(self):
        from django.middleware.csrf import _get_new_csrf_string

        client = Client(enforce_csrf_checks=True)
        client.force_login(self.user)
        policy = client.get(reverse("dashboard")).context["session_policy"]
        client.cookies[settings.CSRF_COOKIE_NAME] = _get_new_csrf_string()
        self.assertEqual(
            client.post(
                reverse("session_activity"), HTTP_X_CSRFTOKEN=policy["csrfToken"]
            ).status_code,
            403,
        )
        response = client.get(reverse("session_status"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            client.post(
                reverse("session_activity"),
                HTTP_X_CSRFTOKEN=response.json()["csrfToken"],
                HTTP_X_SESSION_SCOPE=policy["scope"],
            ).status_code,
            204,
        )
        self.assertIn(SESSION_KEY, client.session)

    def test_expiry_policy_and_scope_are_reset_after_login(self):
        first = self.client.get(reverse("dashboard")).context["session_policy"]["scope"]
        self.client.post(reverse("logout"))
        self.client.post(
            reverse("login"),
            {"username": self.user.username, "password": "test-session-password"},
        )
        second = self.client.get(reverse("dashboard")).context["session_policy"]
        self.assertNotEqual(first, second["scope"])
        self.assertGreater(second["remaining"], 895)

    def test_expired_post_cannot_revive_server_idle_session(self):
        self.set_idle_age(901)
        self.assertEqual(self.client.post(reverse("session_activity")).status_code, 401)
        self.assertNotIn(SESSION_KEY, self.client.session)
