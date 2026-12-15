"""Permission-filtered workspace navigation and page breadcrumbs."""

from django.urls import reverse

GROUPS = (
    (
        "membership",
        "Membership",
        "users",
        (
            "members",
            "board_approvals",
            "member_ledgers",
            "member_transfers",
            "membership_status",
            "children",
            "titles",
        ),
    ),
    (
        "deposits",
        "Deposits",
        "wallet",
        ("opening_balances", "deposit_interest", "child_deposits", "fix_deposits"),
    ),
    (
        "payments",
        "Payments & contributions",
        "wallet",
        (
            "payment_plans",
            "payment_plan_templates",
            "member_balance",
            "payment_transactions",
            "account_transfers",
        ),
    ),
    (
        "loans",
        "Loans",
        "wallet",
        (
            "loan_masters",
            "loans",
            "loan_finance",
            "loan_receipts",
            "loan_migration",
            "loan_deductions",
        ),
    ),
    (
        "reports",
        "Reports",
        "grid",
        (
            "member_reports",
            "member_ledger_sheets",
            "registration_reports",
            "deposit_reports",
            "loan_reports",
            "salary_deductions",
        ),
    ),
    (
        "organisation",
        "Organisation",
        "building",
        (
            "districts",
            "offices",
            "schools",
            "department-types",
            "subdivisions",
            "lagers",
        ),
    ),
    (
        "account_setup",
        "Account setup",
        "wallet",
        (
            "account_types",
            "payment_types",
            "child_deposit_types",
            "fix_deposit_policies",
        ),
    ),
    (
        "administration",
        "Administration",
        "shield",
        (
            "audit_logs",
            "member_audit",
            "financial_year_closing",
            "administration",
            "csv_imports",
            "users",
            "roles",
        ),
    ),
)
ADD_LABELS = {
    "members": "Register member",
    "member_ledgers": "Ledger assignment",
    "board_approvals": "Record Board Approval",
    "loans": "Record approved loan",
    "loan_masters": "Create Loan Master",
    "loan_receipts": "Record loan repayment",
    "loan_migration": "Migrate existing loan",
    "loan_deductions": "Generate loan deductions",
}


def sidebar_groups(user, modules):
    entries = {}
    for module in modules:
        if module["section"] in ("loan_migration", "loan_deductions"):
            continue
        if not module["visible"]:
            continue
        item = dict(module)
        if module["section"] == "members":
            item["label"] = "Member directory" if module["view"] else "Register member"
        elif module["url"].endswith("_create"):
            item["label"] = ADD_LABELS.get(module["section"], module["label"])
        entries[item["section"]] = item
    if user.is_authenticated and user.is_active:
        if any(
            user.has_perm("members." + code)
            for code in (
                "view_paymenttransaction",
                "view_childdeposit",
                "view_loanaccount",
                "view_fixdepositaccount",
            )
        ):
            entries["member_ledger_sheets"] = dict(
                section="member_ledger_sheets",
                label="Member ledger sheets",
                url="member_ledger_sheets",
                icon="wallet",
            )
        if user.has_perm("members.view_loanaccount"):
            entries["loan_finance"] = dict(
                section="loan_finance",
                label="Finance loan information",
                url="loan_finance",
                icon="wallet",
            )
        if user.has_perm("members.view_paymenttransaction"):
            entries["member_balance"] = dict(
                section="member_balance",
                label="Member balance",
                url="member_balance",
                icon="wallet",
            )
        if user.has_perm("members.view_member"):
            entries["member_audit"] = dict(
                section="member_audit",
                label="Member audit history",
                url="member_audit",
                icon="users",
            )
        if user.is_superuser:
            for section, label, url, icon in (
                (
                    "financial_year_closing",
                    "Year-end closing",
                    "financial_year_closing_list",
                    "wallet",
                ),
                ("administration", "Control center", "administration", "grid"),
                ("csv_imports", "CSV imports", "csv_import_list", "grid"),
                ("users", "Users & access", "access_users", "users"),
                ("roles", "Roles & permissions", "access_roles", "shield"),
            ):
                entries[section] = dict(
                    section=section, label=label, url=url, icon=icon
                )
    if user.is_authenticated and user.is_active:
        for code, section, label, url in (
            ("view_member", "member_reports", "Member Reports", "reports_members"),
            (
                "view_member",
                "registration_reports",
                "Registration report",
                "member_registration_report",
            ),
            (
                "view_paymenttransaction",
                "deposit_reports",
                "Deposit Reports",
                "reports_deposits",
            ),
            ("view_loanaccount", "loan_reports", "Loan Reports", "reports_loans"),
        ):
            if user.has_perm("members." + code):
                entries[section] = dict(
                    section=section,
                    label=label,
                    url=url,
                    icon=(
                        "users"
                        if section in ("member_reports", "registration_reports")
                        else "wallet"
                    ),
                )
    result = []
    for key, label, icon, sections in GROUPS:
        children = [entries[section] for section in sections if section in entries]
        if children:
            result.append(
                dict(
                    key=key,
                    label=label,
                    icon=icon,
                    sections=list(sections),
                    children=children,
                )
            )
    return result


def page_breadcrumbs(request, section, title, groups):
    """Use the sidebar's authorised destinations for breadcrumb parent links."""
    if not request or not request.user.is_authenticated or not (section or title):
        return []
    if section == "dashboard":
        return [{"label": "Overview", "url": None}]

    crumbs = [{"label": "Overview", "url": reverse("dashboard")}]
    group = next((group for group in groups if section in group["sections"]), None)
    item = (
        next(
            (child for child in group["children"] if child["section"] == section),
            None,
        )
        if group
        else None
    )

    if group:
        # Administration has a landing page; the other sidebar categories do not.
        landing = (
            next(
                (
                    child
                    for child in group["children"]
                    if child["section"] == group["key"]
                ),
                None,
            )
            if group["key"] == "administration"
            else None
        )
        group_url = reverse(landing["url"]) if landing else None
        if group_url != request.path and group["label"] != title:
            crumbs.append({"label": group["label"], "url": group_url})
    elif section == "account":
        crumbs.append({"label": "My account", "url": None})

    if item:
        parent_url = reverse(item["url"])
        if parent_url != request.path:
            crumbs.append({"label": item["label"], "url": parent_url})

    crumbs.append(
        {
            "label": title or (item["label"] if item else "Current page"),
            "url": None,
        }
    )
    return crumbs
