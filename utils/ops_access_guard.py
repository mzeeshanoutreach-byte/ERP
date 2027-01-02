from functools import wraps

from flask import current_app, g, jsonify, redirect, render_template, request, session, url_for

from db import get_db_connection

DENY_MSG = "You do not have permission to access this operational area."

# Only system administrators have a blanket bypass. The Managing Director is
# a global project observer, but still receives only the permissions assigned
# by the RBAC catalogue.
SYSTEM_ADMIN_ROLES = {
    "super admin", "admin", "administrator", "system administrator",
}
GLOBAL_OPS_ROLES = SYSTEM_ADMIN_ROLES | {"md", "managing director"}

OPS_MODULE_VIEW_PERMISSIONS = {
    "overview": "operations.view",
    "work_dashboard": "operations.view",
    "contracts": "contracts.view",
    "wbs_relay": "wbs.view",
    "schedule": "schedules.view",
    "procurement": "procurement.view",
    "store": "inventory.view",
    "quality_safety": "quality.view",
}

# Unsafe operations are deliberately mapped by endpoint, not merely by module.
# An unmapped POST/PUT/PATCH/DELETE is denied by default.
OPS_ACTION_PERMISSIONS = {
    "ops_overview.ops_overview_request_api": "procurement.create",
    "ops_overview.ops_overview_alerts_read_all_api": "notifications.view",
    "ops_overview.ops_contracts_create_api": "contracts.create",
    "ops_overview.ops_vo_create_api": "contracts.edit",
    "ops_overview.ops_vo_status_api": "contracts.approve",
    "ops_overview.ops_schedule_task_create_api": "schedules.create",
    "ops_overview.ops_schedule_task_progress_api": "progress.edit",
    "ops_overview.ops_schedule_task_assign_wbs_api": "schedules.edit",
    "ops_overview.ops_mr_create_api": "procurement.create",
    "ops_overview.ops_mr_status_api": "procurement.approve",
    "ops_overview.ops_rfq_create_api": "procurement.create",
    "ops_overview.ops_supplier_quote_create_api": "procurement.create",
    "ops_overview.ops_rfq_award_api": "procurement.approve",
    "ops_overview.ops_goods_receipt_create_api": "inventory.create",
    "ops_overview.ops_supplier_invoice_match_api": "procurement.invoice_match",
    "ops_overview.ops_wbs_node_create_api": "wbs.create",
    "ops_overview.ops_wbs_node_update_api": "wbs.edit",
    "ops_overview.ops_wbs_node_delete_api": "wbs.delete",
    "ops_overview.ops_inventory_create_api": "inventory.create",
    "ops_overview.ops_inventory_adjust_api": "inventory.edit",
    "ops_overview.ops_qs_create_api": "quality.create",
    "ops_overview.ops_qs_status_api": "quality.edit",
}


def _normalize_role(value) -> str:
    return " ".join(str(value or "").lower().replace("_", " ").replace("-", " ").split())


def norm_role() -> str:
    return _normalize_role(
        session.get("role") or session.get("role_name") or session.get("user_role") or ""
    )


def current_username() -> str:
    return (
        session.get("username")
        or session.get("user")
        or session.get("email")
        or ""
    ).strip()


def is_global_ops_user() -> bool:
    return norm_role() in GLOBAL_OPS_ROLES


def _wants_json_error() -> bool:
    if request.path.startswith("/operations/api/") or request.is_json:
        return True
    accept = (request.headers.get("Accept") or "").lower()
    return "application/json" in accept and "text/html" not in accept


def deny_access(message: str = DENY_MSG):
    if _wants_json_error():
        return jsonify({"ok": False, "error": message}), 403
    return render_template("operations/no_access.html", message=message), 403


def _authorization_unavailable():
    message = "Access could not be verified. Please try again."
    if _wants_json_error():
        return jsonify({"ok": False, "error": message}), 503
    return render_template("operations/no_access.html", message=message), 503


def _load_role_permissions(user_id):
    """Load current role grants from MySQL; never trust role grants cached in a cookie."""
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            "SELECT role FROM users WHERE id = %s AND is_active = 1 LIMIT 1",
            (user_id,),
        )
        account = cursor.fetchone()
        if not account:
            return "", set()

        role = _normalize_role(account.get("role"))
        if role in SYSTEM_ADMIN_ROLES:
            return role, {"*"}

        cursor.execute(
            """
            SELECT DISTINCT p.perm_key
            FROM roles r
            JOIN role_permissions rp ON rp.role_id = r.id
            JOIN permissions p ON p.id = rp.permission_id
            WHERE LOWER(TRIM(r.role_name)) = LOWER(TRIM(%s))
            """,
            (account.get("role") or "",),
        )
        permissions = {
            row.get("perm_key")
            for row in cursor.fetchall() or []
            if row.get("perm_key")
        }
        return role, permissions
    finally:
        if cursor:
            cursor.close()
        if conn:
            conn.close()


def _required_permission(module_key: str):
    if request.method in {"GET", "HEAD", "OPTIONS"}:
        return OPS_MODULE_VIEW_PERMISSIONS.get(module_key)

    if request.endpoint == "ops_overview.ops_qs_status_api":
        payload = request.get_json(silent=True) or request.form
        status = _normalize_role(payload.get("status"))
        # Closing a quality/safety record is an approval; routine workflow
        # changes such as Open -> In Progress remain an edit.
        return "quality.approve" if status == "closed" else "quality.edit"

    return OPS_ACTION_PERMISSIONS.get(request.endpoint)


def module_required(module_key: str):
    """Enforce database-backed view and action permissions for operations routes."""
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            user_id = session.get("user_id")
            if not user_id:
                if _wants_json_error():
                    return jsonify({"ok": False, "error": "Authentication required."}), 401
                return redirect(url_for("auth.login"))

            permission_key = _required_permission(module_key)

            # Unknown module or mutation endpoints fail closed.
            if not permission_key:
                return deny_access()

            try:
                role, permissions = _load_role_permissions(user_id)
            except Exception:
                current_app.logger.exception("Operations permission check failed.")
                return _authorization_unavailable()

            if not role:
                session.clear()
                if _wants_json_error():
                    return jsonify({"ok": False, "error": "The account is unavailable."}), 401
                return redirect(url_for("auth.login"))

            g.admin_permissions = permissions
            g.current_role_name = role
            if "*" in permissions or permission_key in permissions:
                return fn(*args, **kwargs)
            return deny_access()

        return wrapper
    return decorator


def get_allowed_projects(cursor):
    """Return only the projects the authenticated user is assigned to."""
    username = current_username()
    role = norm_role()

    if is_global_ops_user():
        cursor.execute(
            "SELECT project_code, project_name, status_label AS status, pm_username, pm_name FROM ops_overview_projects ORDER BY project_code ASC"
        )
        return cursor.fetchall() or [], True

    codes = set()
    if role in {"pm", "project manager"} and username:
        cursor.execute(
            "SELECT project_code FROM ops_overview_projects WHERE LOWER(TRIM(pm_username)) = LOWER(%s)",
            (username,),
        )
        codes.update(r["project_code"] for r in (cursor.fetchall() or []) if r.get("project_code"))

    if username:
        cursor.execute(
            "SELECT DISTINCT project_code FROM ops_project_assignments WHERE LOWER(TRIM(username)) = LOWER(%s)",
            (username,),
        )
        codes.update(r["project_code"] for r in (cursor.fetchall() or []) if r.get("project_code"))

    user_id = session.get("user_id")
    if user_id:
        cursor.execute(
            """
            SELECT DISTINCT p.project_code
            FROM user_project_assignments upa
            JOIN ops_overview_projects p ON p.id = upa.project_id
            WHERE upa.user_id = %s
            """,
            (user_id,),
        )
        codes.update(r["project_code"] for r in (cursor.fetchall() or []) if r.get("project_code"))

    if not codes:
        return [], False

    code_list = sorted(codes)
    placeholders = ",".join(["%s"] * len(code_list))
    cursor.execute(
        f"SELECT project_code, project_name, status_label AS status, pm_username, pm_name FROM ops_overview_projects WHERE project_code IN ({placeholders}) ORDER BY project_code ASC",
        code_list,
    )
    return cursor.fetchall() or [], False
