from django.urls import path
from . import account_transfer_views
from . import member_ledger_report_views
from . import (
    registration_reports,
    salary_report_views,
    loan_views,
    balance_views,
    board_views,
    status_views,
    year_end_views,
    audit_views,
    approval_views,
    contribution_views,
    child_views,
    fix_deposit_views,
    interest_views,
    lager_views,
    opening_balance_views,
    payment_views,
    payment_template_views,
    retirement_views,
    transfer_views,
    transaction_views,
    views,
)

urlpatterns = [
    path(
        "reports/member-ledger-sheets/",
        member_ledger_report_views.ledger_sheets,
        name="member_ledger_sheets",
    ),
    path(
        "reports/member-ledger-sheets/<int:pk>/",
        member_ledger_report_views.member_sheet,
        name="member_ledger_sheet",
    ),
    path(
        "reports/member-ledger-sheets/<int:pk>/loans/<int:loan_pk>/",
        member_ledger_report_views.loan_statement,
        name="member_loan_statement",
    ),
    path(
        "account-transfers/",
        account_transfer_views.transfer_list,
        name="account_transfer_list",
    ),
    path(
        "account-transfers/history/",
        account_transfer_views.transfer_list,
        {"history": True},
        name="account_transfer_history",
    ),
    path(
        "account-transfers/new/",
        account_transfer_views.transfer_form,
        name="account_transfer_create",
    ),
    path(
        "account-transfers/settings/",
        account_transfer_views.transfer_settings,
        name="account_transfer_settings",
    ),
    path(
        "account-transfers/<int:pk>/",
        account_transfer_views.transfer_detail,
        name="account_transfer_detail",
    ),
    path(
        "account-transfers/<int:pk>/edit/",
        account_transfer_views.transfer_form,
        name="account_transfer_edit",
    ),
    path(
        "account-transfers/<int:pk>/action/",
        account_transfer_views.transfer_action,
        name="account_transfer_action",
    ),
    path(
        "account-transfers/documents/<int:pk>/",
        account_transfer_views.document_download,
        name="account_transfer_document",
    ),
    path(
        "api/account-transfers/accounts/",
        account_transfer_views.account_choices,
        name="account_transfer_accounts",
    ),
    path(
        "api/account-transfers/preview/",
        account_transfer_views.transfer_preview,
        name="account_transfer_preview",
    ),
    path(
        "reports/member-registrations/",
        registration_reports.registration_report,
        name="member_registration_report",
    ),
    path("members/<int:pk>/dashboard/", views.member_detail, name="member_dashboard"),
    path(
        "members/department-report/",
        views.department_member_report,
        name="department_member_report",
    ),
    path(
        "payment-plans/assign-template/",
        payment_views.payment_plan_bulk_assign,
        name="payment_plan_bulk_assign",
    ),
    path("account-types/", payment_views.account_type_list, name="account_type_list"),
    path(
        "account-types/new/",
        payment_views.account_type_form,
        name="account_type_create",
    ),
    path(
        "account-types/<int:pk>/edit/",
        payment_views.account_type_form,
        name="account_type_edit",
    ),
    path(
        "account-types/<int:pk>/delete/",
        payment_views.account_type_delete,
        name="account_type_delete",
    ),
    path(
        "board-approvals/", board_views.board_approval_list, name="board_approval_list"
    ),
    path(
        "board-approvals/applicants/print/",
        board_views.board_applicants_report,
        name="board_applicants_report",
    ),
    path(
        "board-approvals/new/",
        board_views.board_approval_create,
        name="board_approval_create",
    ),
    path(
        "board-approvals/<int:pk>/",
        board_views.board_approval_detail,
        name="board_approval_detail",
    ),
    path(
        "members/migration/", views.member_migration_list, name="member_migration_list"
    ),
    path(
        "members/migration/<int:migration_pk>/",
        views.member_form,
        name="member_migration_edit",
    ),
    path(
        "membership-status/", status_views.member_status_list, name="member_status_list"
    ),
    path(
        "membership-status/new/",
        status_views.member_status_create,
        name="member_status_create",
    ),
    path(
        "membership-status/<int:pk>/",
        status_views.member_status_detail,
        name="member_status_detail",
    ),
    path(
        "membership-status/documents/<int:pk>/",
        status_views.member_status_document,
        name="member_status_document",
    ),
    path(
        "api/contributions/child-accounts/",
        contribution_views.contribution_child_accounts,
        name="contribution_child_accounts",
    ),
    path(
        "api/contributions/loan-accounts/",
        contribution_views.contribution_loan_accounts,
        name="contribution_loan_accounts",
    ),
    path(
        "api/contributions/loan-preview/",
        contribution_views.contribution_loan_preview,
        name="contribution_loan_preview",
    ),
    path("member-balance/", balance_views.member_balance, name="member_balance"),
    path(
        "year-end-closing/",
        year_end_views.financial_year_closing_list,
        name="financial_year_closing_list",
    ),
    path(
        "year-end-closing/<int:pk>/",
        year_end_views.financial_year_closing_detail,
        name="financial_year_closing_detail",
    ),
    path("audit-logs/", audit_views.audit_log_list, name="audit_log_list"),
    path(
        "audit-logs/new/", audit_views.audit_log_write_disabled, name="audit_log_create"
    ),
    path("audit-logs/<int:pk>/", audit_views.audit_log_detail, name="audit_log_detail"),
    path(
        "audit-logs/<int:pk>/edit/",
        audit_views.audit_log_write_disabled,
        name="audit_log_edit",
    ),
    path(
        "audit-logs/<int:pk>/delete/",
        audit_views.audit_log_write_disabled,
        name="audit_log_delete",
    ),
    path("members/audit/", views.member_audit, name="member_audit"),
    path("titles/", views.title_list, name="title_list"),
    path("titles/new/", views.title_form, name="title_create"),
    path("titles/<int:pk>/edit/", views.title_form, name="title_edit"),
    path("titles/<int:pk>/delete/", views.title_delete, name="title_delete"),
    path(
        "contributions/", contribution_views.contribution_list, name="contribution_list"
    ),
    path(
        "contributions/new/",
        contribution_views.contribution_create,
        name="contribution_create",
    ),
    path(
        "contributions/<int:pk>/",
        contribution_views.contribution_detail,
        name="contribution_detail",
    ),
    path("approvals/", approval_views.request_list, name="approval_request_list"),
    path(
        "approvals/<int:pk>/",
        approval_views.request_detail,
        name="approval_request_detail",
    ),
    path(
        "approval-hierarchies/",
        approval_views.hierarchy_list,
        name="approval_hierarchy_list",
    ),
    path(
        "approval-hierarchies/new/",
        approval_views.hierarchy_form,
        name="approval_hierarchy_create",
    ),
    path(
        "approval-hierarchies/<int:pk>/edit/",
        approval_views.hierarchy_form,
        name="approval_hierarchy_edit",
    ),
    path(
        "approval-hierarchies/<int:pk>/history/",
        approval_views.hierarchy_history,
        name="approval_hierarchy_history",
    ),
    path(
        "member-transfers/",
        transfer_views.member_transfer_list,
        name="member_transfer_list",
    ),
    path(
        "member-transfers/new/",
        transfer_views.member_transfer_create,
        name="member_transfer_create",
    ),
    path(
        "member-transfers/<int:pk>/",
        transfer_views.member_transfer_detail,
        name="member_transfer_detail",
    ),
    path(
        "member-transfers/<int:pk>/edit/",
        transfer_views.permanent_history_action,
        name="member_transfer_edit",
    ),
    path(
        "member-transfers/<int:pk>/delete/",
        transfer_views.permanent_history_action,
        name="member_transfer_delete",
    ),
    path(
        "member-ledgers/", transfer_views.member_ledger_list, name="member_ledger_list"
    ),
    path(
        "member-ledgers/new/",
        transfer_views.member_ledger_create,
        name="member_ledger_create",
    ),
    path(
        "member-ledgers/<int:pk>/",
        transfer_views.member_ledger_detail,
        name="member_ledger_detail",
    ),
    path(
        "member-ledgers/<int:pk>/export/",
        transfer_views.member_ledger_detail,
        {"export": True},
        name="member_ledger_export",
    ),
    path(
        "member-ledgers/<int:pk>/officer/",
        transfer_views.member_ledger_officer,
        name="member_ledger_edit",
    ),
    path(
        "member-ledgers/<int:pk>/delete/",
        transfer_views.permanent_history_action,
        name="member_ledger_delete",
    ),
    path(
        "payment-plan-templates/",
        payment_template_views.payment_plan_template_list,
        name="payment_plan_template_list",
    ),
    path(
        "payment-plan-templates/new/",
        payment_template_views.payment_plan_template_form,
        name="payment_plan_template_create",
    ),
    path(
        "payment-plan-templates/<int:pk>/edit/",
        payment_template_views.payment_plan_template_form,
        name="payment_plan_template_edit",
    ),
    path(
        "payment-plan-templates/<int:pk>/delete/",
        payment_template_views.payment_plan_template_delete,
        name="payment_plan_template_delete",
    ),
    path(
        "payment-plan-templates/options/",
        payment_template_views.payment_plan_template_options,
        name="payment_plan_template_options",
    ),
    path(
        "members/<int:pk>/retire/", retirement_views.member_retire, name="member_retire"
    ),
    path(
        "lagers/<int:pk>/activity/", lager_views.lager_activity, name="lager_activity"
    ),
    path(
        "lagers/<int:pk>/members/activity/",
        lager_views.member_activity,
        name="lager_member_activity",
    ),
    path(
        "lagers/<int:pk>/members/activity/export/",
        lager_views.member_activity,
        {"export": True},
        name="lager_member_activity_export",
    ),
    path(
        "branches/<int:pk>/activity/",
        lager_views.member_activity,
        {"branch": True},
        name="branch_activity",
    ),
    path(
        "branches/<int:pk>/activity/export/",
        lager_views.member_activity,
        {"branch": True, "export": True},
        name="branch_activity_export",
    ),
    path(
        "lagers/<int:pk>/activity/export/",
        lager_views.lager_activity,
        {"export": True},
        name="lager_activity_export",
    ),
    path(
        "deposit-interest/children/<int:pk>/",
        interest_views.deposit_interest_detail,
        {"child_account": True},
        name="child_interest_detail",
    ),
    path(
        "deposit-interest/children/<int:pk>/post/",
        interest_views.deposit_interest_edit,
        {"child_account": True},
        name="child_interest_edit",
    ),
    path(
        "deposit-interest/children/<int:pk>/delete/",
        interest_views.deposit_interest_delete,
        {"child_account": True},
        name="child_interest_delete",
    ),
    path(
        "deposit-interest/",
        interest_views.deposit_interest_list,
        name="deposit_interest_list",
    ),
    path(
        "deposit-interest/calculate/",
        interest_views.deposit_interest_create,
        name="deposit_interest_create",
    ),
    path(
        "deposit-interest/<int:pk>/",
        interest_views.deposit_interest_detail,
        name="deposit_interest_detail",
    ),
    path(
        "deposit-interest/<int:pk>/post/",
        interest_views.deposit_interest_edit,
        name="deposit_interest_edit",
    ),
    path(
        "deposit-interest/<int:pk>/delete/",
        interest_views.deposit_interest_delete,
        name="deposit_interest_delete",
    ),
    path("fix-deposits/", fix_deposit_views.fix_deposit_list, name="fix_deposit_list"),
    path(
        "fix-deposits/new/",
        fix_deposit_views.fix_deposit_form,
        name="fix_deposit_create",
    ),
    path(
        "fix-deposits/<int:pk>/",
        fix_deposit_views.fix_deposit_detail,
        name="fix_deposit_detail",
    ),
    path(
        "fix-deposits/<int:pk>/edit/",
        fix_deposit_views.fix_deposit_form,
        name="fix_deposit_edit",
    ),
    path(
        "fix-deposits/<int:pk>/delete/",
        fix_deposit_views.fix_deposit_delete,
        name="fix_deposit_delete",
    ),
    path(
        "fix-deposits/<int:pk>/loans/new/",
        fix_deposit_views.fix_loan_create,
        name="fix_loan_create",
    ),
    path(
        "fix-deposit-loans/<int:pk>/",
        fix_deposit_views.fix_loan_detail,
        name="fix_loan_detail",
    ),
    path(
        "fix-deposit-loans/<int:pk>/entries/new/",
        fix_deposit_views.fix_loan_entry,
        name="fix_loan_entry",
    ),
    path(
        "fix-deposit-loans/<int:pk>/settle/",
        fix_deposit_views.fix_loan_settle,
        name="fix_loan_settle",
    ),
    path(
        "fix-deposits/<int:pk>/withdrawals/new/",
        fix_deposit_views.fix_withdrawal_create,
        name="fix_withdrawal_create",
    ),
    path(
        "fix-deposit-withdrawals/<int:pk>/review/",
        fix_deposit_views.fix_withdrawal_review,
        name="fix_withdrawal_review",
    ),
    path(
        "fix-deposit-rules/",
        fix_deposit_views.fix_deposit_policy_list,
        name="fix_deposit_policy_list",
    ),
    path(
        "fix-deposit-rules/new/",
        fix_deposit_views.fix_deposit_policy_form,
        name="fix_deposit_policy_create",
    ),
    path(
        "fix-deposit-rules/<int:pk>/edit/",
        fix_deposit_views.fix_deposit_policy_form,
        name="fix_deposit_policy_edit",
    ),
    path(
        "fix-deposit-rules/<int:pk>/delete/",
        fix_deposit_views.fix_deposit_policy_delete,
        name="fix_deposit_policy_delete",
    ),
    path(
        "api/fix-deposits/<int:pk>/status/",
        fix_deposit_views.fix_deposit_status,
        name="fix_deposit_status",
    ),
    path("children/", child_views.child_list, name="child_list"),
    path("children/new/", child_views.child_form, name="child_create"),
    path("children/<int:pk>/", child_views.child_detail, name="child_detail"),
    path("children/<int:pk>/edit/", child_views.child_form, name="child_edit"),
    path("children/<int:pk>/delete/", child_views.child_delete, name="child_delete"),
    path(
        "child-deposit-types/",
        child_views.child_deposit_type_list,
        name="child_deposit_type_list",
    ),
    path(
        "child-deposit-types/new/",
        child_views.child_deposit_type_form,
        name="child_deposit_type_create",
    ),
    path(
        "child-deposit-types/<int:pk>/edit/",
        child_views.child_deposit_type_form,
        name="child_deposit_type_edit",
    ),
    path(
        "child-deposit-types/<int:pk>/delete/",
        child_views.child_deposit_type_delete,
        name="child_deposit_type_delete",
    ),
    path("child-deposits/", child_views.child_deposit_list, name="child_deposit_list"),
    path(
        "child-deposits/new/",
        child_views.child_deposit_form,
        name="child_deposit_create",
    ),
    path(
        "child-deposits/<int:pk>/",
        child_views.child_deposit_detail,
        name="child_deposit_detail",
    ),
    path(
        "child-deposits/<int:pk>/edit/",
        child_views.child_deposit_form,
        name="child_deposit_edit",
    ),
    path(
        "child-deposits/<int:pk>/delete/",
        child_views.child_deposit_delete,
        name="child_deposit_delete",
    ),
    path(
        "child-deposits/<int:deposit_pk>/entries/new/",
        child_views.child_entry_form,
        name="child_entry_create",
    ),
    path(
        "child-deposit-entries/<int:pk>/edit/",
        child_views.child_entry_form,
        name="child_entry_edit",
    ),
    path(
        "child-deposit-entries/<int:pk>/delete/",
        child_views.child_entry_delete,
        name="child_entry_delete",
    ),
    path(
        "api/child-deposits/<int:pk>/balance/",
        child_views.child_deposit_status,
        name="child_deposit_status",
    ),
    path(
        "debit-credit/balances/",
        transaction_views.payment_transaction_report,
        name="payment_transaction_report",
    ),
    path(
        "api/debit-credit/balances/",
        transaction_views.payment_transaction_balances,
        name="payment_transaction_balances",
    ),
    path(
        "api/debit-credit/loan-accounts/",
        contribution_views.contribution_loan_accounts,
        name="payment_transaction_loan_accounts",
    ),
    path(
        "api/debit-credit/loan-preview/",
        contribution_views.contribution_loan_preview,
        name="payment_transaction_loan_preview",
    ),
    path(
        "debit-credit/",
        transaction_views.payment_transaction_list,
        name="payment_transaction_list",
    ),
    path(
        "debit-credit/new/",
        transaction_views.payment_transaction_form,
        name="payment_transaction_create",
    ),
    path(
        "debit-credit/<int:pk>/edit/",
        transaction_views.payment_transaction_form,
        name="payment_transaction_edit",
    ),
    path(
        "debit-credit/<int:pk>/delete/",
        transaction_views.payment_transaction_delete,
        name="payment_transaction_delete",
    ),
    path(
        "opening-balances/",
        opening_balance_views.opening_balance_list,
        name="opening_balance_list",
    ),
    path(
        "opening-balances/new/",
        opening_balance_views.opening_balance_form,
        name="opening_balance_create",
    ),
    path(
        "opening-balances/<int:pk>/",
        opening_balance_views.opening_balance_detail,
        name="opening_balance_detail",
    ),
    path(
        "opening-balances/<int:pk>/edit/",
        opening_balance_views.opening_balance_form,
        name="opening_balance_edit",
    ),
    path(
        "opening-balances/<int:pk>/delete/",
        opening_balance_views.opening_balance_delete,
        name="opening_balance_delete",
    ),
    path("payment-plans/", payment_views.payment_plan_list, name="payment_plan_list"),
    path(
        "payment-plans/new/",
        payment_views.payment_plan_form,
        name="payment_plan_create",
    ),
    path(
        "payment-plans/<int:pk>/",
        payment_views.payment_plan_detail,
        name="payment_plan_detail",
    ),
    path(
        "payment-plans/<int:pk>/edit/",
        payment_views.payment_plan_form,
        name="payment_plan_edit",
    ),
    path(
        "payment-plans/<int:pk>/delete/",
        payment_views.payment_plan_delete,
        name="payment_plan_delete",
    ),
    path("payment-types/", payment_views.payment_type_list, name="payment_type_list"),
    path(
        "payment-types/new/",
        payment_views.payment_type_form,
        name="payment_type_create",
    ),
    path(
        "payment-types/<int:pk>/edit/",
        payment_views.payment_type_form,
        name="payment_type_edit",
    ),
    path(
        "payment-types/<int:pk>/delete/",
        payment_views.payment_type_delete,
        name="payment_type_delete",
    ),
    path("", views.dashboard, name="dashboard"),
    path("members/", views.member_list, name="member_list"),
    path("members/new/", views.member_form, name="member_create"),
    path("members/export/", views.member_export, name="member_export"),
    path("members/<int:pk>/", views.member_detail, name="member_detail"),
    path("members/<int:pk>/edit/", views.member_form, name="member_edit"),
    path("members/<int:pk>/delete/", views.member_delete, name="member_delete"),
    path("districts/", views.district_list, name="district_list"),
    path("districts/new/", views.district_form, name="district_create"),
    path("districts/<int:pk>/edit/", views.district_form, name="district_edit"),
    path("districts/<int:pk>/delete/", views.district_delete, name="district_delete"),
    path("offices/", views.office_list, name="office_list"),
    path("offices/new/", views.office_form, name="office_create"),
    path("offices/<int:pk>/edit/", views.office_form, name="office_edit"),
    path("offices/<int:pk>/delete/", views.office_delete, name="office_delete"),
    path("api/offices/", views.office_options, name="office_options"),
    path("api/locations/", views.location_options, name="location_options"),
]

for kind, prefix in [
    ("department-types", "department_type"),
    ("subdivisions", "subdivision"),
    ("schools", "school"),
    ("lagers", "lager"),
]:
    urlpatterns += [
        path(
            f"{kind}/", views.extra_master_list, {"kind": kind}, name=f"{prefix}_list"
        ),
        path(
            f"{kind}/new/",
            views.extra_master_form,
            {"kind": kind},
            name=f"{prefix}_create",
        ),
        path(
            f"{kind}/<int:pk>/edit/",
            views.extra_master_form,
            {"kind": kind},
            name=f"{prefix}_edit",
        ),
        path(
            f"{kind}/<int:pk>/delete/",
            views.extra_master_delete,
            {"kind": kind},
            name=f"{prefix}_delete",
        ),
    ]

urlpatterns += [
    path("loan-master/", loan_views.loan_master_list, name="loan_master_list"),
    path("loan-master/new/", loan_views.loan_master_form, name="loan_master_create"),
    path(
        "loan-master/<int:pk>/edit/",
        loan_views.loan_master_form,
        name="loan_master_edit",
    ),
    path("loans/", loan_views.loan_account_list, name="loan_account_list"),
    path("loans/new/", loan_views.loan_account_create, name="loan_account_create"),
    path("loans/finance/", loan_views.loan_finance, name="loan_finance"),
    path("loans/<int:pk>/", loan_views.loan_account_detail, name="loan_account_detail"),
    path(
        "loans/<int:pk>/repayment-preview/",
        loan_views.loan_repayment_preview,
        name="loan_repayment_preview",
    ),
    path("loans/<int:pk>/action/", loan_views.loan_action, name="loan_action"),
    path("loan-receipts/", loan_views.loan_repayment_list, name="loan_repayment_list"),
    path(
        "loan-receipts/new/",
        loan_views.loan_repayment_create,
        name="loan_repayment_create",
    ),
    path("loan-migration/", loan_views.loan_migration_list, name="loan_migration_list"),
    path(
        "loan-migration/new/",
        loan_views.loan_migration_create,
        name="loan_migration_create",
    ),
    path(
        "loan-migration/upload/",
        loan_views.loan_migration_upload,
        name="loan_migration_upload",
    ),
    path(
        "loan-migration/template/",
        loan_views.loan_migration_template,
        name="loan_migration_template",
    ),
    path(
        "loan-migration/<int:pk>/",
        loan_views.loan_migration_detail,
        name="loan_migration_detail",
    ),
    path(
        "loan-deductions/", loan_views.loan_deduction_list, name="loan_deduction_list"
    ),
    path(
        "loan-deductions/new/",
        loan_views.loan_deduction_create,
        name="loan_deduction_create",
    ),
    path(
        "loan-deductions/<int:pk>/",
        loan_views.loan_deduction_detail,
        name="loan_deduction_detail",
    ),
    path("api/loan-calculation/", loan_views.loan_calculate, name="loan_calculate"),
]

urlpatterns += [
    path(
        "loans/<int:pk>/edit/", loan_views.loan_account_edit, name="loan_account_edit"
    ),
]
for loan_path, loan_prefix in [
    ("loan-master", "loan_master"),
    ("loans", "loan_account"),
    ("loan-receipts", "loan_repayment"),
    ("loan-migration", "loan_migration"),
    ("loan-deductions", "loan_deduction"),
]:
    for operation in (
        ["delete"]
        if loan_prefix in ("loan_master", "loan_account")
        else ["edit", "delete"]
    ):
        urlpatterns.append(
            path(
                f"{loan_path}/<int:pk>/{operation}/",
                loan_views.loan_history_readonly,
                name=f"{loan_prefix}_{operation}",
            )
        )

urlpatterns += [
    path(
        "reports/members/",
        views.department_member_report,
        {"report_section": "member_reports"},
        name="reports_members",
    ),
    path(
        "reports/deposits/",
        transaction_views.payment_transaction_report,
        {"report_section": "deposit_reports"},
        name="reports_deposits",
    ),
    path(
        "reports/loans/",
        loan_views.loan_account_list,
        {"report_section": "loan_reports"},
        name="reports_loans",
    ),
    path(
        "reports/salary-deductions/",
        salary_report_views.salary_deduction_report_list,
        name="salary_deduction_report_list",
    ),
    path(
        "reports/salary-deductions/new/",
        salary_report_views.salary_deduction_report_create,
        name="salary_deduction_report_create",
    ),
    path(
        "reports/salary-deductions/<int:pk>/",
        salary_report_views.salary_deduction_report_detail,
        name="salary_deduction_report_detail",
    ),
    path(
        "reports/salary-deductions/<int:pk>/finalise/",
        salary_report_views.salary_deduction_report_finalise,
        name="salary_deduction_report_finalise",
    ),
    path(
        "reports/salary-deductions/<int:pk>/submit/",
        salary_report_views.salary_deduction_report_submit,
        name="salary_deduction_report_submit",
    ),
    path(
        "reports/salary-deductions/<int:pk>/export/<str:kind>/",
        salary_report_views.salary_deduction_report_export,
        name="salary_deduction_report_export",
    ),
    path(
        "reports/salary-deductions/<int:pk>/edit/",
        salary_report_views.salary_deduction_report_edit,
        name="salary_deduction_report_edit",
    ),
    path(
        "reports/salary-deductions/<int:pk>/delete/",
        salary_report_views.salary_deduction_report_edit,
        name="salary_deduction_report_delete",
    ),
    path(
        "reports/salary-deductions/additional/",
        salary_report_views.salary_deduction_extra_list,
        name="salary_deduction_extra_list",
    ),
    path(
        "reports/salary-deductions/additional/new/",
        salary_report_views.salary_deduction_extra_form,
        name="salary_deduction_extra_create",
    ),
    path(
        "reports/salary-deductions/additional/<int:pk>/",
        salary_report_views.salary_deduction_extra_form,
        name="salary_deduction_extra_edit",
    ),
    path(
        "reports/salary-deductions/types/new/",
        salary_report_views.salary_deduction_type_form,
        name="salary_deduction_type_create",
    ),
    path(
        "reports/salary-deductions/types/<int:pk>/",
        salary_report_views.salary_deduction_type_form,
        name="salary_deduction_type_edit",
    ),
]
