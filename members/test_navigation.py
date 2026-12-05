from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse
from .navigation import sidebar_groups, GROUPS
from .permissions import module_access, MODULES


class SidebarNavigationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser("navigation-admin")
        cls.user = get_user_model().objects.create_user("navigation-user")

    def grant(self, *codes):
        self.user.user_permissions.set(
            Permission.objects.filter(
                content_type__app_label="members", codename__in=codes
            )
        )
        self.client.force_login(self.user)

    def test_every_workspace_module_has_one_category(self):
        sections = [section for _, _, _, values in GROUPS for section in values]
        for _, _, section, _, _ in MODULES:
            self.assertEqual(sections.count(section), 1, section)

    def test_administrator_sees_categories_and_each_link_once_in_sidebar(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("dashboard"))
        groups = response.context["sidebar_groups"]
        self.assertEqual(len(groups), 8)
        children = [child["section"] for group in groups for child in group["children"]]
        self.assertEqual(len(children), len(set(children)))
        self.assertContains(response, 'data-sidebar-group="loans"')
        self.assertContains(response, "<summary", count=8)

    def test_empty_parents_and_forbidden_children_are_hidden(self):
        self.grant("view_member")
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(
            [g["key"] for g in response.context["sidebar_groups"]],
            ["membership", "reports", "administration"],
        )
        self.assertNotContains(response, 'data-sidebar-group="loans"')
        self.assertNotContains(response, reverse("access_users"))
        self.assertNotContains(response, reverse("loan_master_list"))

    def test_no_permissions_shows_overview_and_no_parent_menus(self):
        self.grant()
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.context["sidebar_groups"], [])
        self.assertNotContains(response, "data-sidebar-group=")
        self.assertContains(response, "Overview")

    def test_current_group_opens_and_current_child_is_marked(self):
        self.grant("view_loanaccount")
        response = self.client.get(reverse("loan_account_list"))
        self.assertContains(response, 'data-sidebar-group="loans"\n             open')
        self.assertContains(response, 'aria-current="page"')
        self.assertEqual(
            [g["key"] for g in response.context["sidebar_groups"]], ["loans", "reports"]
        )

    def test_add_only_and_approver_only_menus_link_to_authorised_pages(self):
        self.grant("add_loanaccount")
        response = self.client.get(reverse("dashboard"))
        children = response.context["sidebar_groups"][0]["children"]
        self.assertEqual(
            [(c["label"], c["url"]) for c in children],
            [("Assign member loan", "loan_account_create")],
        )
        self.grant("approve_loanaccount")
        response = self.client.get(reverse("dashboard"))
        children = response.context["sidebar_groups"][0]["children"]
        self.assertEqual(children[0]["url"], "loan_account_list")
        self.assertNotContains(response, reverse("loan_account_create"))

    def test_board_approval_permission_has_no_location_prerequisite(self):
        self.grant("view_boardapproval", "record_board_approval")
        response = self.client.get(reverse("board_approval_list"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [g["key"] for g in response.context["sidebar_groups"]], ["membership"]
        )
        self.assertContains(response, reverse("board_approval_list"))
