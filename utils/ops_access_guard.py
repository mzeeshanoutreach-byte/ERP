from functools import wraps
from flask import jsonify, render_template, request, session

DENY_MSG = "You have no access to this page."

GLOBAL_OPS_ROLES = {
    "md", "managing director",
    "super admin", "admin", "administrator", "system administrator",
}
PM_ROLES = {"pm", "project manager"}
FINANCE_ONLY_ROLES = {"finance", "finance manager", "accountant", "accounts", "billing"}

PROCUREMENT_ROLES = {"procurement", "procurement officer"}
STORE_ROLES = {"store", "store officer", "storekeeper", "inventory officer"}
PLANNING_ROLES = {"planning", "planning engineer", "planner"}
QA_HSE_ROLES = {"qa", "hse", "qa/hse", "qa hse", "quality", "safety", "quality engineer", "safety officer"}
SITE_ROLES = {"site engineer", "civil", "electrical", "mechanical", "operations", "operations manager", "ops"}

OPS_READ_ROLES = GLOBAL_OPS_ROLES | PM_ROLES | SITE_ROLES | PLANNING_ROLES | STORE_ROLES | PROCUREMENT_ROLES | QA_HSE_ROLES

MODULE_ALLOWED_ROLES = {
    "overview": OPS_READ_ROLES,
    "work_dashboard": GLOBAL_OPS_ROLES | PM_ROLES | SITE_ROLES | PLANNING_ROLES,
    "contracts": GLOBAL_OPS_ROLES | PM_ROLES | {"contracts", "commercial", "quantity surveyor"},
    "wbs_relay": GLOBAL_OPS_ROLES | PM_ROLES | PLANNING_ROLES | {"site engineer", "civil", "electrical", "mechanical"},
    "schedule": GLOBAL_OPS_ROLES | PM_ROLES | PLANNING_ROLES | {"site engineer"},
    "manpower": GLOBAL_OPS_ROLES | PM_ROLES | {"site engineer", "operations", "hr"},
    "procurement": GLOBAL_OPS_ROLES | PM_ROLES | PROCUREMENT_ROLES | STORE_ROLES,
    "store": GLOBAL_OPS_ROLES | PM_ROLES | STORE_ROLES | PROCUREMENT_ROLES | {"site engineer"},
    "quality_safety": GLOBAL_OPS_ROLES | PM_ROLES | QA_HSE_ROLES | {"site engineer"},
}


def norm_role() -> str:
    raw = session.get("role") or session.get("role_name") or session.get("user_role") or ""
    return " ".join(str(raw).lower().replace("_", " ").replace("-", " ").split())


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
    if request.path.startswith("/operations/api/"):
        return True
    accept = (request.headers.get("Accept") or "").lower()
    return request.is_json or ("application/json" in accept and "text/html" not in accept)


def deny_access(message: str = DENY_MSG):
    if _wants_json_error():
        return jsonify({"ok": False, "error": message}), 403
    return render_template("operations/no_access.html", message=message), 403


def module_required(module_key: str):
    allowed_roles = MODULE_ALLOWED_ROLES.get(module_key, GLOBAL_OPS_ROLES | PM_ROLES)

    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            role = norm_role()
            if not session.get("user_id") or (not current_username() and not role):
                return deny_access()
            if role in FINANCE_ONLY_ROLES and not is_global_ops_user():
                return deny_access()
            if not is_global_ops_user() and role not in allowed_roles:
                return deny_access()
            return fn(*args, **kwargs)
        return wrapper
    return decorator


def get_allowed_projects(cursor):
    """Returns (projects_list, is_global)."""
    username = current_username()
    role = norm_role()

    if is_global_ops_user():
        cursor.execute(
            "SELECT project_code, project_name, status_label AS status, pm_username, pm_name FROM ops_overview_projects ORDER BY project_code ASC"
        )
        return cursor.fetchall() or [], True

    codes = set()
    if role in PM_ROLES and username:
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
