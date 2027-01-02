"""Action-level permission resolution for administrator route handlers.

The route map is intentionally deny-by-default. A missing mapping is a
System Administrator-only action until a reviewed permission is assigned.
"""
from __future__ import annotations


ADMIN_VIEW_PERMISSIONS = {
    "admin.user_management": "users.view",
    "admin.employees_management": "employees.view",
    "admin.roles_permissions": "roles.view",
    "admin.departments_management": "departments.view",
    "admin.clients_consultants": "clients.view",
    "admin.contractors_suppliers": "vendors.view",
    "admin.finance_management": "finance.view",
    "admin.invoices_billing": "accounts.view",
    "admin.accounts_management": "accounts.view",
    "admin.reports_analytics": "reports.view",
    "admin.audit_logs": "audit.view",
}

SYSTEM_ADMIN_ONLY_ENDPOINTS = {
    "admin.security_access",
    # The legacy company-wide procurement register and APIs have no project
    # identity. Operational users must use the assigned-project workflow.
    "admin.procurement_management",
    "admin.save_procurement_api",
    "admin.transition_procurement_api",
    "admin.delete_procurement_api",
    # The company-wide project register has no project scope; all writes stay
    # with System Administrators until the legacy model is replaced.
    "admin.save_project_contract_api",
    "admin.delete_project_contract_api",
    "admin.delete_security_event_api",
    "admin.backup_restore",
    "admin.create_backup_api",
    "admin.restore_backup_api",
    "admin.delete_backup_api",
    "admin.system_settings",
    "admin.save_system_settings_api",
    # The legacy store table can mutate balances without the operational
    # stock-movement ledger. Keep its write paths privileged until migrated.
    "admin.save_store_item_api",
    "admin.delete_store_item_api",
    # Report definitions have no create/edit/delete permissions in the
    # catalogue; only exporting a Ready report is delegated.
    "admin.save_report_analytics_api",
    "admin.delete_report_analytics_api",
    # Audit/security event histories are system records, not user CRUD.
    "admin.create_audit_log_api",
    "admin.delete_audit_log_api",
    "admin.save_security_event_api",
    "admin.flag_security_event_api",
    # User/credential administration includes account status, role and
    # project assignments; it remains System Administrator-only for writes.
}


def resolve_admin_permission(endpoint: str | None, method: str, form=None, json_data=None, role: str | None = None) -> str | None:
    """Return the required permission key, or None for System Administrator-only.

    Form and JSON mappings are read-only request data supplied by Flask.
    Unknown endpoints/actions deliberately return None rather than inheriting
    a broad legacy permission.
    """
    endpoint = (endpoint or "").strip()
    method = (method or "GET").upper()
    form = form or {}
    data = json_data or {}
    normalized_role = " ".join(str(role or "").lower().replace("_", " ").replace("-", " ").split())

    if endpoint in SYSTEM_ADMIN_ONLY_ENDPOINTS:
        return None

    if method in {"GET", "HEAD"}:
        return ADMIN_VIEW_PERMISSIONS.get(endpoint)

    if method == "POST":
        if endpoint == "admin.user_management":
            return None

        if endpoint == "admin.employees_management":
            action = (form.get("form_type") or "").strip()
            return {
                "create_employee": "employees.create",
                "update_employee": "employees.edit",
                "toggle_status": "employees.edit",
            }.get(action)

        if endpoint == "admin.roles_permissions":
            action = (form.get("form_type") or "create_role").strip() or "create_role"
            return {
                "create_role": "roles.create",
                "seed_default_roles": None,
                "delete_role": "roles.delete",
                "edit_role": "roles.edit",
            }.get(action)

        if endpoint == "admin.create_role":
            return "roles.create"

        if endpoint == "admin.update_role_permissions":
            return "roles.assign"

        if endpoint == "admin.departments_management":
            action = (form.get("form_type") or "").strip()
            if action != "save_department":
                return None
            return "departments.edit" if form.get("dept_id") else "departments.create"

        if endpoint == "admin.delete_department_api" and method == "DELETE":
            return "departments.delete"

        if endpoint == "admin.save_client_consultant_api":
            return "clients.edit" if data.get("id") else "clients.create"
        if endpoint == "admin.delete_client_consultant_api":
            return "clients.delete"

        if endpoint == "admin.save_contractor_supplier_api":
            return "vendors.edit" if data.get("id") else "vendors.create"
        if endpoint == "admin.delete_contractor_supplier_api":
            return "vendors.delete"

        if endpoint == "admin.save_project_contract_api":
            return "projects.edit" if data.get("id") else "projects.create"
        if endpoint == "admin.delete_project_contract_api":
            return "projects.delete"

        if endpoint == "admin.save_finance_transaction_api":
            return "finance.create"

        if endpoint == "admin.clear_finance_transaction_api":
            return "finance.approve"

        if endpoint == "admin.save_invoice_billing_api":
            return "accounts.edit" if data.get("id") else "accounts.create"
        if endpoint == "admin.delete_invoice_billing_api":
            return "accounts.delete"
        if endpoint == "admin.transition_invoice_api":
            return "accounts.approve"

        if endpoint == "admin.save_account_management_api":
            return "accounts.edit" if data.get("id") else "accounts.create"
        if endpoint == "admin.delete_account_management_api":
            return "accounts.delete"

        if endpoint == "admin.save_procurement_api":
            return "procurement.edit" if data.get("id") else "procurement.create"

        if endpoint == "admin.transition_procurement_api":
            return "procurement.approve"
        if endpoint == "admin.delete_procurement_api":
            return "procurement.delete"

        if endpoint == "admin.track_report_download_api":
            return "reports.export"

    if method == "DELETE":
        if endpoint == "admin.delete_department_api":
            return "departments.delete"
        if endpoint == "admin.delete_client_consultant_api":
            return "clients.delete"
        if endpoint == "admin.delete_contractor_supplier_api":
            return "vendors.delete"
        if endpoint == "admin.delete_project_contract_api":
            return "projects.delete"
        if endpoint == "admin.delete_invoice_billing_api":
            return "accounts.delete"
        if endpoint == "admin.delete_account_management_api":
            return "accounts.delete"
        if endpoint == "admin.delete_procurement_api":
            return "procurement.delete"

    return None
