"""Account owners change their passwords; administrators may reset any account."""

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse


class PasswordChangeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user(
            "password-owner", password="Original-Password-482!"
        )
        cls.other = get_user_model().objects.create_user(
            "other-owner", password="Other-Password-293!"
        )
        cls.admin = get_user_model().objects.create_superuser(
            "password-admin", password="Admin-Password-548!"
        )

    def setUp(self):
        self.client.force_login(self.user)
        self.url = reverse("password_change")

    def payload(self, **overrides):
        return {
            "old_password": "Original-Password-482!",
            "new_password1": "Replacement-Password-739!",
            "new_password2": "Replacement-Password-739!",
            **overrides,
        }

    def test_anonymous_users_must_sign_in(self):
        self.client.logout()
        for method in ("get", "post"):
            response = getattr(self.client, method)(self.url)
            self.assertRedirects(response, reverse("login") + "?next=" + self.url)

    def test_every_user_can_access_their_password_form_with_eye_controls(self):
        for user in (self.user, self.other, self.admin):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                response = self.client.get(self.url)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.context["form"].user.pk, user.pk)
                self.assertContains(response, "data-password-toggle", count=3)
                self.assertContains(response, 'autocomplete="current-password"')
                self.assertContains(response, 'autocomplete="new-password"', count=2)
                self.assertContains(response, f'href="{self.url}"')

    def test_change_updates_only_owner_and_keeps_current_session(self):
        other_hash = self.other.password
        response = self.client.post(self.url, self.payload())
        self.assertRedirects(response, self.url)
        self.user.refresh_from_db()
        self.other.refresh_from_db()
        self.assertTrue(self.user.check_password(self.payload()["new_password1"]))
        self.assertFalse(self.user.check_password(self.payload()["old_password"]))
        self.assertEqual(self.other.password, other_hash)
        self.assertEqual(self.client.get(self.url).status_code, 200)

    def test_invalid_passwords_do_not_change_account_or_echo_secrets(self):
        for overrides, field in (
            ({"old_password": "Wrong-Password-834!"}, "old_password"),
            ({"old_password": ""}, "old_password"),
            ({"new_password2": "Different-Password-493!"}, "new_password2"),
            ({"new_password1": "123", "new_password2": "123"}, "new_password2"),
            ({"new_password1": "", "new_password2": ""}, "new_password1"),
        ):
            with self.subTest(overrides=overrides):
                payload = self.payload(**overrides)
                response = self.client.post(self.url, payload)
                self.assertEqual(response.status_code, 200)
                self.assertIn(field, response.context["form"].errors)
                self.user.refresh_from_db()
                self.assertTrue(self.user.check_password("Original-Password-482!"))
                for secret in payload.values():
                    if secret:
                        self.assertNotContains(response, f'value="{secret}"')

    def test_forged_target_ids_cannot_change_another_account(self):
        other_hash = self.other.password
        response = self.client.post(
            f"{self.url}?user_id={self.other.pk}",
            self.payload(
                user_id=self.other.pk, pk=self.other.pk, username=self.other.username
            ),
        )
        self.assertRedirects(response, self.url)
        self.other.refresh_from_db()
        self.user.refresh_from_db()
        self.assertEqual(self.other.password, other_hash)
        self.assertTrue(self.user.check_password(self.payload()["new_password1"]))

    def test_other_sessions_require_login_after_change(self):
        other_session = Client()
        other_session.force_login(self.user)
        self.client.post(self.url, self.payload())
        self.assertRedirects(
            other_session.get(self.url), reverse("login") + "?next=" + self.url
        )

    def test_password_change_requires_csrf(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.user)
        self.assertEqual(client.post(self.url, self.payload()).status_code, 403)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("Original-Password-482!"))

    def test_django_admin_can_reset_other_passwords(self):
        self.client.force_login(self.admin)
        url = reverse("admin:auth_user_password_change", args=[self.user.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        response = self.client.post(
            url,
            {
                "password1": "Injected-Password-192!",
                "password2": "Injected-Password-192!",
                "usable_password": "true",
            },
        )
        self.assertRedirects(
            response, reverse("admin:auth_user_change", args=[self.user.pk])
        )
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("Injected-Password-192!"))
        response = self.client.get(
            reverse("admin:auth_user_change", args=[self.user.pk])
        )
        self.assertContains(response, "password/")

    def test_django_admin_can_reset_own_password_and_keep_session(self):
        self.client.force_login(self.admin)
        url = reverse("admin:auth_user_password_change", args=[self.admin.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertRedirects(
            self.client.post(
                url,
                {
                    "password1": "Injected-Password-192!",
                    "password2": "Injected-Password-192!",
                    "usable_password": "true",
                },
            ),
            reverse("admin:auth_user_change", args=[self.admin.pk]),
        )
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.check_password("Injected-Password-192!"))
        self.assertEqual(self.client.get(self.url).status_code, 200)

    def test_admin_can_reset_any_workspace_password(self):
        self.client.force_login(self.admin)
        for user in (self.user, self.admin):
            with self.subTest(user=user.username):
                url = reverse("access_user_edit", args=[user.pk])
                response = self.client.get(url)
                self.assertContains(response, 'name="password1"')
                self.assertContains(response, 'name="password2"')
                self.assertContains(response, "data-password-toggle", count=2)
                response = self.client.post(
                    url,
                    {
                        "username": user.username,
                        "is_active": "on",
                        "password1": "Injected-Password-192!",
                        "password2": "Injected-Password-192!",
                    },
                )
                self.assertRedirects(response, reverse("access_users"))
                user.refresh_from_db()
                self.assertTrue(user.check_password("Injected-Password-192!"))
                self.assertEqual(self.client.get(self.url).status_code, 200)

    def test_ordinary_users_cannot_reset_any_account_through_admin_routes(self):
        from django.contrib.auth.models import Permission

        # Staff flags and auth permissions do not confer workspace administrator access.
        self.user.is_staff = True
        self.user.save()
        self.user.user_permissions.set(
            Permission.objects.filter(content_type__app_label="auth")
        )
        self.client.force_login(self.user)
        for user in (self.user, self.other, self.admin):
            for route in ("access_user_edit", "admin:auth_user_password_change"):
                with self.subTest(user=user.username, route=route):
                    url = reverse(route, args=[user.pk])
                    old_hash = user.password
                    response = self.client.post(
                        url,
                        {
                            "username": user.username,
                            "password1": "Unauthorized-Reset-849!",
                            "password2": "Unauthorized-Reset-849!",
                            "usable_password": "true",
                        },
                    )
                    self.assertIn(response.status_code, (302, 403))
                    if response.status_code == 302:
                        self.assertIn(reverse("admin:login"), response.url)
                    user.refresh_from_db()
                    self.assertEqual(user.password, old_hash)

    def test_admin_reset_requires_matching_valid_passwords(self):
        self.client.force_login(self.admin)
        url = reverse("access_user_edit", args=[self.user.pk])
        old_hash = self.user.password
        for first, second in (
            ("Replacement-Password-739!", "Mismatch-Password-943!"),
            ("Replacement-Password-739!", ""),
            ("123", "123"),
        ):
            with self.subTest(first=first, second=second):
                response = self.client.post(
                    url,
                    {
                        "username": self.user.username,
                        "is_active": "on",
                        "password1": first,
                        "password2": second,
                    },
                )
                self.assertTrue(response.context["form"].errors)
                self.user.refresh_from_db()
                self.assertEqual(self.user.password, old_hash)

    def test_admin_reset_invalidates_target_sessions_and_keeps_admin_signed_in(self):
        owner_client = Client()
        owner_client.force_login(self.user)
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("access_user_edit", args=[self.user.pk]),
            {
                "username": self.user.username,
                "is_active": "on",
                "password1": "Replacement-Password-739!",
                "password2": "Replacement-Password-739!",
            },
        )
        self.assertRedirects(response, reverse("access_users"))
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.assertRedirects(
            owner_client.get(self.url), reverse("login") + "?next=" + self.url
        )

    def test_password_form_rejects_non_admin_password_resets_directly(self):
        from .access_forms import WorkspaceUserForm

        form = WorkspaceUserForm(
            {
                "username": self.other.username,
                "is_active": "on",
                "password1": "Unauthorized-Reset-849!",
                "password2": "Unauthorized-Reset-849!",
            },
            actor=self.user,
            instance=self.other,
        )
        self.assertNotIn("password1", form.fields)
        self.assertFalse(form.is_valid())
        self.assertIn("__all__", form.errors)
