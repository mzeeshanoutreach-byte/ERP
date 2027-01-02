import csv
import hashlib
import io
import math
import re
import secrets
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from functools import wraps

from flask import (
    Blueprint,
    Response,
    current_app,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import generate_password_hash

from db import get_db_connection
from utils.audit_helpers import log_audit_event
from utils.auth_helpers import get_company_settings, login_required
from utils.admin_access import resolve_admin_permission

admin_bp = Blueprint("admin", __name__, url_prefix="/admin")

ADMIN_ROLES = ("admin", "administrator", "super admin", "system administrator")
ALLOWED_ROLES = (
    "System Administrator",
    "Managing Director",
    "Project Manager",
    "Planning Engineer",
    "Site Engineer",
    "Procurement Officer",
    "Store Officer",
    "Finance Officer",
    "Accounts Officer",
    "HR/Admin",
    "Client/Consultant",
)
ALLOWED_STATUSES = {"Active", "Inactive", "Locked"}


def _wants_json_response():
    return (
        request.is_json
        or request.path.startswith(("/api/", "/admin/api/"))
        or "application/json" in (request.headers.get("Accept") or "").lower()
    )


def admin_action_required(fn):
    """Enforce a current database-backed permission for each admin route action.

    System Administrator remains the only blanket bypass. Every other role
    must hold the precise module/action permission resolved from the route.
    Unknown actions are denied by default.
    """
    @wraps(fn)
    def wrapper(*args, **kwargs):
        user_id = session.get("user_id")
        if not user_id:
            if _wants_json_response():
                return jsonify({"ok": False, "message": "Authentication required."}), 401
            flash("Please sign in to continue.", "warning")
            return redirect(url_for("auth.login"))

        conn = None
        cursor = None
        allowed = False
        permission_key = None
        try:
            conn = get_db_connection()
            cursor = conn.cursor(dictionary=True)
            cursor.execute("SELECT role FROM users WHERE id = %s AND is_active = 1 LIMIT 1", (user_id,))
            account = cursor.fetchone()
            if not account:
                if _wants_json_response():
                    return jsonify({"ok": False, "message": "The account is unavailable."}), 401
                flash("Your account is unavailable. Please sign in again.", "warning")
                return redirect(url_for("auth.login"))

            role = " ".join(str(account.get("role") or "").lower().replace("_", " ").replace("-", " ").split())
            permission_key = resolve_admin_permission(
                request.endpoint,
                request.method,
                form=request.form,
                json_data=request.get_json(silent=True) or {},
                role=account.get("role"),
            )
            if role in ADMIN_ROLES:
                g.admin_permissions = {"*"}
                allowed = True
            else:
                cursor.execute(
                    """
                    SELECT p.perm_key
                    FROM roles r
                    JOIN role_permissions rp ON rp.role_id = r.id
                    JOIN permissions p ON p.id = rp.permission_id
                    WHERE LOWER(TRIM(r.role_name)) = LOWER(TRIM(%s))
                    """,
                    (account.get("role") or "",),
                )
                g.admin_permissions = {
                    row.get("perm_key")
                    for row in cursor.fetchall() or []
                    if row.get("perm_key")
                }
                allowed = bool(permission_key and permission_key in g.admin_permissions)
        except Exception:
            current_app.logger.exception("Administrator permission check failed.")
            if _wants_json_response():
                return jsonify({"ok": False, "message": "Access could not be verified. Please try again."}), 503
            flash("Access could not be verified. Please try again.", "danger")
            return redirect(url_for("auth.dashboard"))
        finally:
            if cursor:
                cursor.close()
            if conn and conn.is_connected():
                conn.close()

        if not allowed:
            if _wants_json_response():
                return jsonify({"ok": False, "message": "You do not have permission to perform this action."}), 403
            flash("You do not have permission to perform this action.", "danger")
            return redirect(url_for("auth.dashboard"))
        return fn(*args, **kwargs)

    return wrapper


def _table_exists(cursor, table_name):
    cursor.execute(
        """
        SELECT 1
        FROM information_schema.tables
        WHERE table_schema = DATABASE() AND table_name = %s
        LIMIT 1
        """,
        (table_name,),
    )
    return cursor.fetchone() is not None


def _columns(cursor, table_name):
    cursor.execute(
        """
        SELECT COLUMN_NAME AS column_name
        FROM information_schema.columns
        WHERE table_schema = DATABASE() AND table_name = %s
        """,
        (table_name,),
    )
    cols = set()
    for r in cursor.fetchall() or []:
        if isinstance(r, dict):
            val = r.get("column_name") or r.get("COLUMN_NAME")
        else:
            val = r[0] if r else None
        if val:
            cols.add(str(val).lower())
    return cols


def _write_audit(cursor, actor_id, action, entity_id, details, module_name="ERP"):
    """Write the audit record on the same connection/transaction as the change."""
    cursor.execute(
        """
        INSERT INTO audit_logs (
            actor_user_id, action, module_name, target_record, details, ip_address
        )
        VALUES (%s, %s, %s, %s, %s, %s)
        """,
        (
            actor_id,
            action,
            module_name,
            str(entity_id or ""),
            details,
            request.remote_addr or "",
        ),
    )


def _sync_employee_user_link(cursor, employee_id=None, user_id=None):
    """Maintain a reciprocal one-to-one employee <-> login-account relationship.

    Pass (employee_id, user_id) to link, (employee_id, None) to unlink from the
    employee side, or (None, user_id) to unlink from the account side.
    """
    employee_id = int(employee_id) if employee_id else None
    user_id = int(user_id) if user_id else None
    if employee_id is None and user_id is None:
        return

    account_side_unlink = employee_id is None and user_id is not None
    user = None
    employee = None
    hinted_user_id = None

    if user_id is not None:
        cursor.execute(
            "SELECT id, employee_id FROM users WHERE id = %s FOR UPDATE",
            (user_id,),
        )
        user = cursor.fetchone()
        if not user:
            raise ValueError("The selected login account does not exist.")

    if account_side_unlink:
        employee_id = user.get("employee_id")
        if employee_id is not None:
            cursor.execute(
                "SELECT id, user_id FROM employees WHERE id = %s FOR UPDATE",
                (employee_id,),
            )
            employee = cursor.fetchone()
            if not employee:
                raise ValueError("The login account references a missing employee record. Reconcile the identity link first.")
            if employee.get("user_id") not in (None, user_id):
                raise ValueError("The employee is linked to another login account. Reconcile the identity link first.")
            cursor.execute(
                "UPDATE employees SET user_id = NULL WHERE id = %s AND user_id = %s",
                (employee_id, user_id),
            )
        cursor.execute("UPDATE users SET employee_id = NULL WHERE id = %s", (user_id,))
        return

    if employee_id is not None and user_id is None:
        # Discover the old link without locking the employee first. All
        # subsequent relationship locks are then acquired user-before-employee.
        cursor.execute("SELECT user_id FROM employees WHERE id = %s", (employee_id,))
        hint = cursor.fetchone()
        if not hint:
            raise ValueError("The selected employee record does not exist.")
        hinted_user_id = hint.get("user_id")
        if not hinted_user_id:
            cursor.execute(
                "SELECT id FROM users WHERE employee_id = %s LIMIT 1",
                (employee_id,),
            )
            mirror = cursor.fetchone()
            hinted_user_id = mirror.get("id") if mirror else None
        if hinted_user_id:
            cursor.execute(
                "SELECT id, employee_id FROM users WHERE id = %s FOR UPDATE",
                (hinted_user_id,),
            )
            user = cursor.fetchone()

    if employee_id is not None:
        cursor.execute(
            "SELECT id, user_id FROM employees WHERE id = %s FOR UPDATE",
            (employee_id,),
        )
        employee = cursor.fetchone()
        if not employee:
            raise ValueError("The selected employee record does not exist.")

    if user_id is None:
        # Employee-side unlink.
        employee_user_id = employee.get("user_id") if employee else None
        if employee_user_id and hinted_user_id and int(employee_user_id) != int(hinted_user_id):
            raise ValueError("The employee login link changed concurrently. Refresh and try again.")
        linked_user_id = employee_user_id or hinted_user_id
        if linked_user_id:
            if not user or int(user.get("id") or 0) != int(linked_user_id):
                raise ValueError("The employee login link changed concurrently. Refresh and try again.")
            if user.get("employee_id") not in (None, employee_id):
                raise ValueError("The linked login account points to a different employee. Reconcile the identity link first.")
            cursor.execute(
                "UPDATE users SET employee_id = NULL WHERE id = %s AND employee_id = %s",
                (linked_user_id, employee_id),
            )
        cursor.execute("UPDATE employees SET user_id = NULL WHERE id = %s", (employee_id,))
        return

    if not employee or not user:
        raise ValueError("Both an employee record and a login account are required.")
    if employee.get("user_id") not in (None, user_id):
        raise ValueError("This employee is already linked to another login account. Unlink it first.")
    if user.get("employee_id") not in (None, employee_id):
        raise ValueError("This login account is already linked to another employee. Unlink it first.")

    cursor.execute(
        "UPDATE employees SET user_id = %s WHERE id = %s",
        (user_id, employee_id),
    )
    cursor.execute(
        "UPDATE users SET employee_id = %s WHERE id = %s",
        (employee_id, user_id),
    )


def _issue_password_setup_token(cursor, target_user_id, actor_id, hours=24):
    raw_token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    expires_at = datetime.now() + timedelta(hours=hours)
    if _table_exists(cursor, "password_setup_tokens"):
        cursor.execute(
            """
            UPDATE password_setup_tokens
            SET used_at = NOW()
            WHERE user_id = %s AND used_at IS NULL
            """,
            (target_user_id,),
        )
        cursor.execute(
            """
            INSERT INTO password_setup_tokens (user_id, token_hash, expires_at, created_by)
            VALUES (%s, %s, %s, %s)
            """,
            (target_user_id, token_hash, expires_at, actor_id),
        )
    return raw_token, expires_at


def _sync_project_assignments(cursor, target_user_id, project_ids):
    if not _table_exists(cursor, "user_project_assignments"):
        return
    cursor.execute("DELETE FROM user_project_assignments WHERE user_id = %s", (target_user_id,))
    clean_ids = sorted({int(pid) for pid in project_ids if str(pid).isdigit() and int(pid) > 0})
    for pid in clean_ids:
        cursor.execute(
            """
            INSERT INTO user_project_assignments (user_id, project_id)
            VALUES (%s, %s)
            """,
            (target_user_id, pid),
        )


def _project_table(cursor):
    # The current schema stores operational project records in this table. Keep
    # a fallback for installations that may later add a normalized projects table.
    if _table_exists(cursor, "ops_overview_projects"):
        return "ops_overview_projects"
    if _table_exists(cursor, "projects"):
        return "projects"
    return None


def _load_projects(cursor):
    table_name = _project_table(cursor)
    if not table_name:
        return []
    p_cols = _columns(cursor, table_name)
    name_col = "project_name" if "project_name" in p_cols else ("name" if "name" in p_cols else "id")
    code_col = "project_code" if "project_code" in p_cols else None
    select_sql = (
        f"SELECT id, {code_col} AS code, {name_col} AS label FROM `{table_name}` ORDER BY {name_col} ASC"
        if code_col
        else f"SELECT id, '' AS code, {name_col} AS label FROM `{table_name}` ORDER BY {name_col} ASC"
    )
    cursor.execute(select_sql)
    return cursor.fetchall()


@admin_bp.route("/user-management", methods=["GET", "POST"])
@login_required
@admin_action_required
def user_management():
    conn = None
    cursor = None
    actor_id = session.get("user_id")
    available_roles = []

    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT role_name FROM roles ORDER BY role_name ASC")
        available_roles = [
            (row.get("role_name") or "").strip()
            for row in cursor.fetchall() or []
            if (row.get("role_name") or "").strip()
        ]
        u_cols = _columns(cursor, "users")
        has_emp_table = _table_exists(cursor, "employees")
        has_upa_table = _table_exists(cursor, "user_project_assignments")
        project_table = _project_table(cursor)
        has_proj_table = project_table is not None

        if request.method == "POST":
            action_type = (request.form.get("action_type") or "create").strip()

            if action_type in {"create", "update"}:
                user_id = request.form.get("user_id", type=int)
                full_name = " ".join((request.form.get("full_name") or "").strip().split())
                email = (request.form.get("email") or "").strip().lower()
                role = (request.form.get("role") or "").strip()
                department = (request.form.get("department") or "").strip() or None
                designation = (request.form.get("designation") or "").strip() or None
                account_status = (request.form.get("account_status") or "Active").strip()
                employee_id = request.form.get("employee_id", type=int) or None
                project_ids = request.form.getlist("assigned_projects")
                send_invite = request.form.get("send_invite") in {"1", "on", "true"}
                password = request.form.get("password") or ""

                cursor.execute(
                    "SELECT role_name FROM roles WHERE LOWER(TRIM(role_name)) = LOWER(TRIM(%s)) LIMIT 1",
                    (role,),
                )
                selected_role = cursor.fetchone()
                if not full_name or not email or not selected_role:
                    flash("Full Name, valid Email, and a role configured in Role Management are required.", "danger")
                    return redirect(url_for("admin.user_management"))
                role = selected_role["role_name"]

                if account_status not in ALLOWED_STATUSES:
                    account_status = "Active"

                if action_type == "create":
                    cursor.execute("SELECT id FROM users WHERE LOWER(email) = %s", (email,))
                    if cursor.fetchone():
                        flash("A user account with this email already exists.", "danger")
                        return redirect(url_for("admin.user_management"))

                    if employee_id and "employee_id" in u_cols:
                        cursor.execute("SELECT id FROM users WHERE employee_id = %s", (employee_id,))
                        if cursor.fetchone():
                            flash("Selected Employee ID is already linked to another account.", "danger")
                            return redirect(url_for("admin.user_management"))

                    if password and len(password) < 12:
                        flash("Use at least 12 characters for an initial password, or leave it blank and send an invitation.", "danger")
                        return redirect(url_for("admin.user_management"))

                    raw_secret = password or secrets.token_urlsafe(24)
                    pw_hash = generate_password_hash(raw_secret)
                    is_active = 1 if account_status == "Active" else 0
                    must_set = 1 if (send_invite or not password) else 0

                    insert_cols = ["full_name", "email", "password_hash", "role", "is_active"]
                    insert_vals = [full_name, email, pw_hash, role, is_active]

                    if "employee_id" in u_cols:
                        # Identity linking is performed by the reciprocal
                        # helper after the user row exists.
                        insert_cols.append("employee_id")
                        insert_vals.append(None)
                    if "department" in u_cols:
                        insert_cols.append("department")
                        insert_vals.append(department)
                    if "designation" in u_cols:
                        insert_cols.append("designation")
                        insert_vals.append(designation)
                    if "account_status" in u_cols:
                        insert_cols.append("account_status")
                        insert_vals.append(account_status)
                    if "must_set_password" in u_cols:
                        insert_cols.append("must_set_password")
                        insert_vals.append(must_set)

                    placeholders = ", ".join(["%s"] * len(insert_cols))
                    cursor.execute(
                        f"INSERT INTO users ({', '.join(insert_cols)}) VALUES ({placeholders})",
                        tuple(insert_vals),
                    )
                    new_id = cursor.lastrowid

                    if employee_id and has_emp_table and "employee_id" in u_cols:
                        try:
                            _sync_employee_user_link(cursor, employee_id, new_id)
                        except ValueError as exc:
                            conn.rollback()
                            flash(str(exc), "danger")
                            return redirect(url_for("admin.user_management"))

                    _sync_project_assignments(cursor, new_id, project_ids)

                    invite_msg = ""
                    if send_invite or not password:
                        raw_token, exp = _issue_password_setup_token(cursor, new_id, actor_id)
                        setup_url = url_for("auth.set_password_with_token", token=raw_token, _external=True)
                        invite_msg = f" Password setup link (expires {exp:%Y-%m-%d %H:%M}): {setup_url}"

                    _write_audit(
                        cursor,
                        actor_id,
                        "CREATE_USER",
                        new_id,
                        f"Created account {email} ({role}, {account_status}, emp_id={employee_id})",
                        module_name="User Management",
                    )
                    conn.commit()
                    flash(f"User account created for {full_name}.{invite_msg}", "success")
                    return redirect(url_for("admin.user_management"))

                if not user_id:
                    flash("Invalid user selected for update.", "danger")
                    return redirect(url_for("admin.user_management"))

                cursor.execute("SELECT id, email, role FROM users WHERE id = %s FOR UPDATE", (user_id,))
                if not cursor.fetchone():
                    flash("User not found.", "danger")
                    return redirect(url_for("admin.user_management"))

                cursor.execute(
                    "SELECT id FROM users WHERE LOWER(email) = %s AND id != %s",
                    (email, user_id),
                )
                if cursor.fetchone():
                    flash("Email is already used by another user account.", "danger")
                    return redirect(url_for("admin.user_management"))

                if employee_id and "employee_id" in u_cols:
                    cursor.execute(
                        "SELECT id FROM users WHERE employee_id = %s AND id != %s",
                        (employee_id, user_id),
                    )
                    if cursor.fetchone():
                        flash("Employee ID is already linked to another account.", "danger")
                        return redirect(url_for("admin.user_management"))

                sets = ["full_name = %s", "email = %s", "role = %s", "is_active = %s"]
                params = [full_name, email, role, 1 if account_status == "Active" else 0]
                if "department" in u_cols:
                    sets.append("department = %s")
                    params.append(department)
                if "designation" in u_cols:
                    sets.append("designation = %s")
                    params.append(designation)
                if "account_status" in u_cols:
                    sets.append("account_status = %s")
                    params.append(account_status)
                if account_status == "Active" and "failed_login_attempts" in u_cols:
                    sets.append("failed_login_attempts = 0")
                if account_status == "Active" and "locked_until" in u_cols:
                    sets.append("locked_until = NULL")

                if "session_version" in u_cols:
                    sets.append("session_version = session_version + 1")
                params.append(user_id)
                cursor.execute(f"UPDATE users SET {', '.join(sets)} WHERE id = %s", tuple(params))

                if has_emp_table and "employee_id" in u_cols:
                    try:
                        _sync_employee_user_link(cursor, employee_id, user_id)
                    except ValueError as exc:
                        conn.rollback()
                        flash(str(exc), "danger")
                        return redirect(url_for("admin.user_management"))

                _sync_project_assignments(cursor, user_id, project_ids)
                _write_audit(
                    cursor,
                    actor_id,
                    "UPDATE_USER",
                    user_id,
                    f"Updated account {email} ({role}, {account_status})",
                    module_name="User Management",
                )
                conn.commit()
                flash(f"Updated account for {full_name}.", "success")
                return redirect(url_for("admin.user_management"))

            if action_type in {"deactivate", "reactivate", "lock", "unlock", "reset_password"}:
                user_id = request.form.get("user_id", type=int)
                if not user_id:
                    flash("Invalid user ID.", "danger")
                    return redirect(url_for("admin.user_management"))

                if action_type == "deactivate" and int(actor_id or 0) == user_id:
                    flash("You cannot deactivate your own active Administrator account.", "warning")
                    return redirect(url_for("admin.user_management"))

                cursor.execute("SELECT id, email FROM users WHERE id = %s", (user_id,))
                target = cursor.fetchone()
                if not target:
                    flash("User not found.", "danger")
                    return redirect(url_for("admin.user_management"))

                if action_type == "reset_password":
                    raw_token, exp = _issue_password_setup_token(cursor, user_id, actor_id)
                    reset_sets = []
                    if "must_set_password" in u_cols:
                        reset_sets.append("must_set_password = 1")
                    if "session_version" in u_cols:
                        reset_sets.append("session_version = session_version + 1")
                    if reset_sets:
                        cursor.execute(
                            f"UPDATE users SET {', '.join(reset_sets)} WHERE id = %s",
                            (user_id,),
                        )
                    _write_audit(
                        cursor, actor_id, "RESET_PASSWORD_INVITE", user_id,
                        f"Issued reset link for {target['email']}",
                        module_name="User Management",
                    )
                    conn.commit()
                    setup_url = url_for("auth.set_password_with_token", token=raw_token, _external=True)
                    flash(f"Password reset link generated (expires {exp:%Y-%m-%d %H:%M}): {setup_url}", "success")
                    return redirect(url_for("admin.user_management"))

                status_map = {
                    "deactivate": ("Inactive", 0, "DEACTIVATE_USER"),
                    "reactivate": ("Active", 1, "REACTIVATE_USER"),
                    "lock": ("Locked", 0, "LOCK_USER"),
                    "unlock": ("Active", 1, "UNLOCK_USER"),
                }
                new_status, new_active, audit_action = status_map[action_type]
                sets = ["is_active = %s"]
                params = [new_active]
                if "account_status" in u_cols:
                    sets.append("account_status = %s")
                    params.append(new_status)
                if action_type in {"reactivate", "unlock"}:
                    if "failed_login_attempts" in u_cols:
                        sets.append("failed_login_attempts = 0")
                    if "locked_until" in u_cols:
                        sets.append("locked_until = NULL")
                if "session_version" in u_cols:
                    sets.append("session_version = session_version + 1")
                params.append(user_id)
                cursor.execute(f"UPDATE users SET {', '.join(sets)} WHERE id = %s", tuple(params))
                _write_audit(
                    cursor, actor_id, audit_action, user_id,
                    f"Account {target['email']} set to {new_status}",
                    module_name="User Management",
                )
                conn.commit()
                flash(f"Account status updated to {new_status}.", "success")
                return redirect(url_for("admin.user_management"))

        status_expr = (
            "COALESCE(account_status, CASE WHEN is_active = 1 THEN 'Active' ELSE 'Inactive' END)"
            if "account_status" in u_cols
            else "CASE WHEN is_active = 1 THEN 'Active' ELSE 'Inactive' END"
        )
        cursor.execute(
            f"""
            SELECT
                COUNT(*) AS total_users,
                SUM(CASE WHEN {status_expr} = 'Active' THEN 1 ELSE 0 END) AS active_users,
                SUM(CASE WHEN {status_expr} != 'Active' THEN 1 ELSE 0 END) AS inactive_users,
                SUM(CASE WHEN {status_expr} = 'Locked' THEN 1 ELSE 0 END) AS locked_users,
                COUNT(DISTINCT NULLIF(TRIM(role), '')) AS roles_count
            FROM users
            """
        )
        summary = cursor.fetchone() or {}

        q = (request.args.get("q") or "").strip()
        role_filter = (request.args.get("role") or "").strip()
        dept_filter = (request.args.get("department") or "").strip()
        status_filter = (request.args.get("status") or "").strip()
        project_filter = (request.args.get("project") or "").strip()
        page = max(request.args.get("page", 1, type=int) or 1, 1)
        per_page = 10

        emp_code_expr = "COALESCE(e.employee_code, CAST(u.employee_id AS CHAR))" if ("employee_id" in u_cols and has_emp_table) else ("CAST(u.employee_id AS CHAR)" if "employee_id" in u_cols else "NULL")
        dept_expr = "COALESCE(NULLIF(TRIM(u.department), ''), e.department, 'Unassigned')" if ("department" in u_cols and has_emp_table) else ("COALESCE(NULLIF(TRIM(u.department), ''), 'Unassigned')" if "department" in u_cols else "'Unassigned'")
        desig_expr = "COALESCE(u.designation, e.designation)" if ("designation" in u_cols and has_emp_table) else ("u.designation" if "designation" in u_cols else "NULL")
        last_login_expr = "u.last_login_at" if "last_login_at" in u_cols else "NULL"
        failed_expr = "COALESCE(u.failed_login_attempts, 0)" if "failed_login_attempts" in u_cols else "0"

        join_sql = " FROM users u "
        if has_emp_table and "employee_id" in u_cols:
            join_sql += " LEFT JOIN employees e ON e.id = u.employee_id OR e.user_id = u.id "

        proj_names_expr = "'All Projects'"
        if has_upa_table and has_proj_table:
            p_cols = _columns(cursor, project_table)
            p_label = "p.project_name" if "project_name" in p_cols else ("p.name" if "name" in p_cols else "p.id")
            join_sql += (
                f" LEFT JOIN (SELECT upa.user_id, GROUP_CONCAT(DISTINCT {p_label} ORDER BY {p_label} SEPARATOR ', ') AS proj_names, "
                f"GROUP_CONCAT(DISTINCT upa.project_id) AS proj_ids "
                f"FROM user_project_assignments upa JOIN `{project_table}` p ON p.id = upa.project_id GROUP BY upa.user_id) up ON up.user_id = u.id "
            )
            proj_names_expr = "COALESCE(up.proj_names, 'Unassigned')"

        where_sql = " WHERE 1=1 "
        params = []
        if q:
            like = f"%{q}%"
            where_sql += " AND (u.full_name LIKE %s OR u.email LIKE %s OR CAST(u.id AS CHAR) LIKE %s OR CONCAT('U', LPAD(u.id, 3, '0')) LIKE %s)"
            params.extend([like, like, like, like])
        if role_filter:
            where_sql += " AND u.role = %s"
            params.append(role_filter)
        if dept_filter:
            where_sql += f" AND {dept_expr} = %s"
            params.append(dept_filter)
        if status_filter in ALLOWED_STATUSES:
            where_sql += f" AND {status_expr.replace('account_status', 'u.account_status').replace('is_active', 'u.is_active')} = %s"
            params.append(status_filter)
        if project_filter and has_upa_table:
            where_sql += " AND FIND_IN_SET(%s, COALESCE(up.proj_ids, '')) > 0"
            params.append(project_filter)

        cursor.execute(f"SELECT COUNT(*) AS cnt {join_sql} {where_sql}", tuple(params))
        total_filtered = int((cursor.fetchone() or {}).get("cnt") or 0)
        total_pages = max(math.ceil(total_filtered / per_page), 1)
        page = min(page, total_pages)
        offset = (page - 1) * per_page

        cursor.execute(
            f"""
            SELECT
                u.id,
                u.full_name,
                u.email,
                u.role,
                u.is_active,
                {emp_code_expr} AS employee_code,
                {"u.employee_id" if "employee_id" in u_cols else "NULL"} AS employee_id,
                {dept_expr} AS department,
                {desig_expr} AS designation,
                {status_expr.replace('account_status', 'u.account_status').replace('is_active', 'u.is_active')} AS account_status,
                {proj_names_expr} AS assigned_projects,
                {"COALESCE(up.proj_ids, '')" if has_upa_table and has_proj_table else "''"} AS assigned_project_ids,
                {last_login_expr} AS last_login_at,
                {failed_expr} AS failed_login_attempts
            {join_sql}
            {where_sql}
            ORDER BY u.id DESC
            LIMIT %s OFFSET %s
            """,
            tuple(params + [per_page, offset]),
        )
        users = cursor.fetchall()

        employees = []
        if has_emp_table:
            cursor.execute("SELECT id, employee_code, full_name, department, designation FROM employees ORDER BY full_name ASC")
            employees = cursor.fetchall()

        projects = _load_projects(cursor)
        departments = sorted(
            {
                d
                for d in (
                    [r["department"] for r in users if r.get("department")]
                    + [e["department"] for e in employees if e.get("department")]
                )
                if d and d != "Unassigned"
            }
        )

        security_events = []
        if _table_exists(cursor, "audit_logs"):
            cursor.execute(
                """
                SELECT id, action, details, actor_user_id AS user_id
                FROM audit_logs
                WHERE action IN (
                    'LOGIN', 'LOGOUT', 'LOGIN_FAILED', 'ACCOUNT_LOCKED',
                    'CREATE_USER', 'UPDATE_USER', 'UPDATE_USER_ROLE',
                    'DEACTIVATE_USER', 'REACTIVATE_USER', 'LOCK_USER', 'UNLOCK_USER',
                    'RESET_PASSWORD_INVITE', 'PASSWORD_SET'
                )
                ORDER BY id DESC
                LIMIT 8
                """
            )
            security_events = cursor.fetchall()

        company = get_company_settings()
        return render_template(
            "admin/user_management.html",
            company=company,
            summary=summary,
            users=users,
            employees=employees,
            projects=projects,
            roles=available_roles,
            departments=departments,
            security_events=security_events,
            filters={
                "q": q,
                "role": role_filter,
                "department": dept_filter,
                "status": status_filter,
                "project": project_filter,
            },
            pagination={
                "page": page,
                "per_page": per_page,
                "total": total_filtered,
                "total_pages": total_pages,
            },
        )
    except Exception as exc:
        current_app.logger.exception("Administrator route operation failed.")
        if conn:
            try:
                conn.rollback()
            except Exception:
                current_app.logger.exception("Administrator route operation failed.")
                pass
        flash("Unable to load user-management data. Please try again.", "danger")
        return redirect(url_for("auth.dashboard"))
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()


def _lock_active_department(cursor, department_name):
    """Lock an active canonical department before assigning an employee to it."""
    normalized_name = " ".join(str(department_name or "").strip().split())
    if not normalized_name or len(normalized_name) > 80:
        return None
    cursor.execute(
        """
        SELECT id, department_name, status
        FROM departments
        WHERE LOWER(TRIM(department_name)) = LOWER(TRIM(%s))
        LIMIT 1
        FOR UPDATE
        """,
        (normalized_name,),
    )
    row = cursor.fetchone()
    if not row or row.get("status") != "Active":
        return None
    return row


@admin_bp.route("/employees", methods=["GET", "POST"])
@login_required
@admin_action_required
def employees_management():
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)

        if request.method == "POST":
            form_type = (request.form.get("form_type") or "").strip()

            if form_type == "create_employee":
                emp_code = (request.form.get("employee_code") or "").strip().upper()
                full_name = " ".join((request.form.get("full_name") or "").strip().split())
                email = (request.form.get("email") or "").strip().lower() or None
                phone = (request.form.get("phone") or "").strip() or None
                department = (request.form.get("department") or "General").strip()
                designation = (request.form.get("designation") or "Staff").strip()
                role_name = (request.form.get("role_name") or "").strip() or None
                employment_type = (request.form.get("employment_type") or "Full-Time").strip()
                status = (request.form.get("status") or "Active").strip()
                hire_date = (request.form.get("hire_date") or "").strip() or None
                reporting_manager = (request.form.get("reporting_manager") or "").strip() or None
                user_id = request.form.get("user_id", type=int) or None

                if not emp_code or not full_name:
                    flash("Employee Code and Full Name are required.", "danger")
                    return redirect(url_for("admin.employees_management"))
                if len(department) > 80:
                    flash("Department must be 80 characters or fewer.", "danger")
                    return redirect(url_for("admin.employees_management"))
                if not _lock_active_department(cursor, department):
                    flash("Create or select an active department in Department Management before assigning an employee.", "danger")
                    return redirect(url_for("admin.employees_management"))

                if status not in {"Active", "On Leave", "Inactive", "Terminated"}:
                    status = "Active"

                cursor.execute("SELECT id FROM employees WHERE employee_code = %s", (emp_code,))
                if cursor.fetchone():
                    flash(f"Employee Code '{emp_code}' already exists.", "danger")
                    return redirect(url_for("admin.employees_management"))

                if email:
                    cursor.execute("SELECT id FROM employees WHERE LOWER(email) = %s", (email,))
                    if cursor.fetchone():
                        flash(f"Email '{email}' is already assigned to another employee.", "danger")
                        return redirect(url_for("admin.employees_management"))

                cursor.execute(
                    """
                    INSERT INTO employees (
                        employee_code, full_name, email, phone, department,
                        designation, role_name, employment_type, status,
                        hire_date, reporting_manager, user_id
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NULL)
                    """,
                    (
                        emp_code, full_name, email, phone, department,
                        designation, role_name, employment_type, status,
                        hire_date, reporting_manager,
                    ),
                )
                new_employee_id = cursor.lastrowid
                if user_id:
                    try:
                        _sync_employee_user_link(cursor, new_employee_id, user_id)
                    except ValueError as exc:
                        conn.rollback()
                        flash(str(exc), "danger")
                        return redirect(url_for("admin.employees_management"))
                _write_audit(
                    cursor,
                    session.get("user_id"),
                    "CREATE_EMPLOYEE",
                    emp_code,
                    f"Added employee '{full_name}' ({department}); user_id={user_id or 'unlinked'}",
                    module_name="Employees",
                )
                conn.commit()
                flash(f"Employee '{full_name}' ({emp_code}) created.", "success")
                return redirect(url_for("admin.employees_management"))

            if form_type == "update_employee":
                emp_id = request.form.get("emp_id", type=int)
                full_name = " ".join((request.form.get("full_name") or "").strip().split())
                email = (request.form.get("email") or "").strip().lower() or None
                phone = (request.form.get("phone") or "").strip() or None
                department = (request.form.get("department") or "General").strip()
                designation = (request.form.get("designation") or "Staff").strip()
                role_name = (request.form.get("role_name") or "").strip() or None
                employment_type = (request.form.get("employment_type") or "Full-Time").strip()
                status = (request.form.get("status") or "Active").strip()
                hire_date = (request.form.get("hire_date") or "").strip() or None
                reporting_manager = (request.form.get("reporting_manager") or "").strip() or None
                user_id = request.form.get("user_id", type=int) or None

                if not emp_id or not full_name:
                    flash("Invalid employee record or missing name.", "danger")
                    return redirect(url_for("admin.employees_management"))
                if len(department) > 80:
                    flash("Department must be 80 characters or fewer.", "danger")
                    return redirect(url_for("admin.employees_management"))
                cursor.execute(
                    "SELECT id, department, user_id FROM employees WHERE id = %s FOR UPDATE",
                    (emp_id,),
                )
                existing_employee = cursor.fetchone()
                if not existing_employee:
                    flash("The selected employee no longer exists.", "warning")
                    return redirect(url_for("admin.employees_management"))
                existing_department = str(existing_employee.get("department") or "").strip()
                if "user_id" not in request.form:
                    user_id = existing_employee.get("user_id")
                if existing_department.casefold() != department.casefold():
                    if not _lock_active_department(cursor, department):
                        flash("Select an active registered department before changing the employee's department.", "danger")
                        return redirect(url_for("admin.employees_management"))

                if status not in {"Active", "On Leave", "Inactive", "Terminated"}:
                    status = "Active"

                if email:
                    cursor.execute(
                        "SELECT id FROM employees WHERE LOWER(email) = %s AND id != %s",
                        (email, emp_id),
                    )
                    if cursor.fetchone():
                        flash(f"Email '{email}' is already used by another employee.", "danger")
                        return redirect(url_for("admin.employees_management"))

                cursor.execute(
                    """
                    UPDATE employees
                    SET full_name = %s, email = %s, phone = %s, department = %s,
                        designation = %s, role_name = %s, employment_type = %s,
                        status = %s, hire_date = %s, reporting_manager = %s
                    WHERE id = %s
                    """,
                    (
                        full_name, email, phone, department, designation,
                        role_name, employment_type, status, hire_date,
                        reporting_manager, emp_id,
                    ),
                )
                try:
                    _sync_employee_user_link(cursor, emp_id, user_id)
                except ValueError as exc:
                    conn.rollback()
                    flash(str(exc), "danger")
                    return redirect(url_for("admin.employees_management"))
                _write_audit(
                    cursor,
                    session.get("user_id"),
                    "UPDATE_EMPLOYEE",
                    str(emp_id),
                    f"Updated employee '{full_name}' ({status}); user_id={user_id or 'unlinked'}",
                    module_name="Employees",
                )
                conn.commit()
                flash(f"Employee '{full_name}' updated.", "success")
                return redirect(url_for("admin.employees_management"))

            if form_type == "toggle_status":
                emp_id = request.form.get("emp_id", type=int)
                new_status = (request.form.get("status") or "Inactive").strip()
                if not emp_id or new_status not in {"Active", "On Leave", "Inactive", "Terminated"}:
                    conn.rollback()
                    flash("Select a valid employee and status.", "warning")
                    return redirect(url_for("admin.employees_management"))
                cursor.execute(
                    "UPDATE employees SET status = %s WHERE id = %s",
                    (new_status, emp_id),
                )
                if cursor.rowcount != 1:
                    conn.rollback()
                    flash("The employee no longer exists.", "warning")
                    return redirect(url_for("admin.employees_management"))
                _write_audit(
                    cursor, session.get("user_id"), "EMPLOYEE_STATUS", str(emp_id),
                    f"Changed status to '{new_status}'", module_name="Employees",
                )
                conn.commit()
                flash(f"Employee status updated to {new_status}.", "success")
                return redirect(url_for("admin.employees_management"))

            if form_type == "link_user":
                emp_id = request.form.get("emp_id", type=int)
                user_id = request.form.get("user_id", type=int) or None
                try:
                    _sync_employee_user_link(cursor, emp_id, user_id)
                except ValueError as exc:
                    conn.rollback()
                    flash(str(exc), "danger")
                    return redirect(url_for("admin.employees_management"))
                _write_audit(
                    cursor, session.get("user_id"), "LINK_EMPLOYEE_USER",
                    str(emp_id), f"Linked user_id={user_id or 'unlinked'}",
                    module_name="Employees",
                )
                conn.commit()
                flash("Login account link updated.", "success")
                return redirect(url_for("admin.employees_management"))

            if form_type == "unlink_user":
                emp_id = request.form.get("emp_id", type=int)
                try:
                    _sync_employee_user_link(cursor, emp_id, None)
                except ValueError as exc:
                    conn.rollback()
                    flash(str(exc), "danger")
                    return redirect(url_for("admin.employees_management"))
                _write_audit(
                    cursor, session.get("user_id"), "UNLINK_EMPLOYEE_USER",
                    str(emp_id), "Unlinked login account",
                    module_name="Employees",
                )
                conn.commit()
                flash("Login account unlinked.", "success")
                return redirect(url_for("admin.employees_management"))

            if form_type not in {"create_employee", "update_employee", "toggle_status", "link_user", "unlink_user"}:
                conn.rollback()
                flash("Unsupported employee action.", "danger")
                return redirect(url_for("admin.employees_management"))

        emp_code_q = (request.args.get("emp_code") or "").strip()
        q = (request.args.get("q") or "").strip()
        dept_filter = (request.args.get("department") or "").strip()
        designation_filter = (request.args.get("designation") or "").strip()
        role_filter = (request.args.get("role") or "").strip()
        status_filter = (request.args.get("status") or "").strip()

        sql = """
            SELECT e.*, u.email AS linked_user_email, u.role AS linked_user_role
            FROM employees e
            LEFT JOIN users u ON u.id = e.user_id
            WHERE 1=1
        """
        params = []

        if emp_code_q:
            sql += " AND e.employee_code LIKE %s"
            params.append(f"%{emp_code_q}%")
        if q:
            sql += " AND (e.employee_code LIKE %s OR e.full_name LIKE %s OR e.email LIKE %s OR e.phone LIKE %s)"
            like_q = f"%{q}%"
            params.extend([like_q, like_q, like_q, like_q])
        if dept_filter:
            sql += " AND e.department = %s"
            params.append(dept_filter)
        if designation_filter:
            sql += " AND e.designation = %s"
            params.append(designation_filter)
        if role_filter:
            sql += " AND COALESCE(e.role_name, u.role) = %s"
            params.append(role_filter)
        if status_filter:
            sql += " AND e.status = %s"
            params.append(status_filter)

        sql += " ORDER BY e.id DESC"
        cursor.execute(sql, params)
        employees = cursor.fetchall()

        cursor.execute("SELECT role_name FROM roles ORDER BY role_name ASC")
        roles = cursor.fetchall()

        cursor.execute("SELECT id, full_name, email, role FROM users ORDER BY full_name ASC")
        users = cursor.fetchall()

        cursor.execute("SELECT DISTINCT department FROM employees WHERE department IS NOT NULL AND department != '' ORDER BY department ASC")
        departments = [r["department"] for r in cursor.fetchall()]
        cursor.execute("SELECT department_name FROM departments WHERE status = 'Active' ORDER BY department_name ASC")
        active_departments = [r["department_name"] for r in cursor.fetchall()]

        cursor.execute("SELECT DISTINCT designation FROM employees WHERE designation IS NOT NULL AND designation != '' ORDER BY designation ASC")
        designations = [r["designation"] for r in cursor.fetchall()]

        cursor.execute(
            """
            SELECT
                COUNT(*) AS total_emp,
                SUM(CASE WHEN status = 'Active' THEN 1 ELSE 0 END) AS active_emp,
                SUM(CASE WHEN status != 'Active' THEN 1 ELSE 0 END) AS inactive_emp,
                SUM(CASE WHEN user_id IS NOT NULL THEN 1 ELSE 0 END) AS linked_emp
            FROM employees
            """
        )
        raw_stats = cursor.fetchone() or {}
        stats = {
            "total_emp": int(raw_stats.get("total_emp") or 0),
            "active_emp": int(raw_stats.get("active_emp") or 0),
            "inactive_emp": int(raw_stats.get("inactive_emp") or 0),
            "linked_emp": int(raw_stats.get("linked_emp") or 0),
        }

        return render_template(
            "admin/employees.html",
            employees=employees,
            roles=roles,
            users=users,
            departments=departments,
            active_departments=active_departments,
            designations=designations,
            stats=stats,
            emp_code_q=emp_code_q,
            q=q,
            dept_filter=dept_filter,
            designation_filter=designation_filter,
            role_filter=role_filter,
            status_filter=status_filter,
        )
    except Exception as exc:
        current_app.logger.exception("Administrator route operation failed.")
        if conn:
            try:
                conn.rollback()
            except Exception:
                current_app.logger.exception("Administrator route operation failed.")
                pass
        flash("The operation could not be completed. Please try again.", "danger")
        return render_template(
            "admin/employees.html",
            employees=[],
            roles=[],
            users=[],
            departments=[],
            active_departments=[],
            designations=[],
            stats={"total_emp": 0, "active_emp": 0, "inactive_emp": 0, "linked_emp": 0},
            emp_code_q="",
            q="",
            dept_filter="",
            designation_filter="",
            role_filter="",
            status_filter="",
        )
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()


@admin_bp.route("/roles", methods=["GET", "POST"])
@login_required
@admin_action_required
def roles_permissions():
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)

        if request.method == "POST":
            action = (request.form.get("form_type") or "create_role").strip() or "create_role"
            if action not in {"create_role", "seed_default_roles", "delete_role", "edit_role"}:
                conn.rollback()
                return jsonify({"ok": False, "message": "Unsupported role action."}), 400
            role_id = request.form.get("role_id", type=int)

            if action == "seed_default_roles":
                from utils.rbac_setup import seed_rbac

                summary = seed_rbac(apply_default_role_templates=True)
                _write_audit(
                    cursor,
                    session.get("user_id"),
                    "SEED_DEFAULT_RBAC",
                    "roles",
                    f"Verified default ERP role and permission catalogue ({summary.get('roles_total', 0)} roles, {summary.get('permissions_total', 0)} permissions). Existing custom grants were preserved.",
                    module_name="Roles & Permissions",
                )
                conn.commit()
                flash("Default ERP role templates were checked. Existing role assignments were preserved.", "success")
                return redirect(url_for("admin.roles_permissions"))

            if action == "delete_role":
                if not role_id:
                    flash("Select a role to delete.", "warning")
                    return redirect(url_for("admin.roles_permissions"))

                cursor.execute(
                    "SELECT id, role_name, is_system_role FROM roles WHERE id = %s FOR UPDATE",
                    (role_id,),
                )
                target = cursor.fetchone()
                if not target:
                    flash("The selected role no longer exists.", "warning")
                    return redirect(url_for("admin.roles_permissions"))
                if bool(target.get("is_system_role")):
                    flash("Built-in ERP roles cannot be deleted.", "danger")
                    return redirect(url_for("admin.roles_permissions", role_id=role_id))

                role_name = (target.get("role_name") or "").strip()
                cursor.execute(
                    "SELECT COUNT(*) AS total FROM users WHERE LOWER(TRIM(role)) = LOWER(TRIM(%s))",
                    (role_name,),
                )
                assigned_users = int((cursor.fetchone() or {}).get("total") or 0)
                if assigned_users:
                    flash(
                        f"'{role_name}' is assigned to {assigned_users} user(s). Reassign those accounts before deleting the role.",
                        "warning",
                    )
                    return redirect(url_for("admin.roles_permissions", role_id=role_id))

                cursor.execute("DELETE FROM role_permissions WHERE role_id = %s", (role_id,))
                cursor.execute("DELETE FROM roles WHERE id = %s AND is_system_role = 0", (role_id,))
                if cursor.rowcount != 1:
                    conn.rollback()
                    flash("The role could not be deleted. Refresh and try again.", "danger")
                    return redirect(url_for("admin.roles_permissions"))
                _write_audit(
                    cursor,
                    session.get("user_id"),
                    "DELETE_ROLE",
                    role_id,
                    f"Deleted custom role '{role_name}'.",
                    module_name="Roles & Permissions",
                )
                conn.commit()
                flash(f"Custom role '{role_name}' was deleted.", "success")
                return redirect(url_for("admin.roles_permissions"))

            if action == "edit_role":
                role_name = " ".join((request.form.get("role_name") or "").strip().split())
                description = (request.form.get("description") or "").strip() or None
                if not role_id or not role_name:
                    flash("A role name is required.", "warning")
                    return redirect(url_for("admin.roles_permissions"))
                if len(role_name) > 100 or len(description or "") > 255:
                    flash("Role name or description is too long.", "warning")
                    return redirect(url_for("admin.roles_permissions", role_id=role_id))

                cursor.execute(
                    "SELECT role_name, is_system_role FROM roles WHERE id = %s FOR UPDATE",
                    (role_id,),
                )
                target = cursor.fetchone()
                if not target:
                    flash("The selected role no longer exists.", "warning")
                    return redirect(url_for("admin.roles_permissions"))
                if bool(target.get("is_system_role")):
                    flash("Built-in ERP roles are locked and cannot be edited.", "danger")
                    return redirect(url_for("admin.roles_permissions", role_id=role_id))

                cursor.execute(
                    "SELECT id FROM roles WHERE LOWER(TRIM(role_name)) = LOWER(TRIM(%s)) AND id <> %s LIMIT 1",
                    (role_name, role_id),
                )
                if cursor.fetchone():
                    flash(f"Another role already uses '{role_name}'.", "warning")
                    return redirect(url_for("admin.roles_permissions", role_id=role_id))

                old_name = (target.get("role_name") or "").strip()
                cursor.execute(
                    "UPDATE roles SET role_name = %s, description = %s WHERE id = %s AND is_system_role = 0",
                    (role_name, description, role_id),
                )
                # User accounts store the role name as a string. Rename those
                # assignments in this transaction so they retain their grants.
                cursor.execute(
                    """
                    UPDATE users
                    SET role = %s,
                        session_version = session_version + 1
                    WHERE LOWER(TRIM(role)) = LOWER(TRIM(%s))
                    """,
                    (role_name, old_name),
                )
                reassigned_users = cursor.rowcount
                _write_audit(
                    cursor,
                    session.get("user_id"),
                    "UPDATE_ROLE",
                    role_id,
                    f"Updated custom role '{old_name}' to '{role_name}' and retained {reassigned_users} user assignment(s).",
                    module_name="Roles & Permissions",
                )
                conn.commit()
                flash(f"Role '{role_name}' was updated.", "success")
                return redirect(url_for("admin.roles_permissions", role_id=role_id))

            role_name = " ".join((request.form.get("role_name") or request.form.get("name") or "").strip().split())
            description = (request.form.get("description") or "").strip()
            if not role_name:
                flash("Role name is required.", "warning")
                return redirect(url_for("admin.roles_permissions"))
            if len(role_name) > 100 or len(description) > 255:
                flash("Role name or description is too long.", "warning")
                return redirect(url_for("admin.roles_permissions"))

            cursor.execute("SELECT id FROM roles WHERE LOWER(TRIM(role_name)) = LOWER(TRIM(%s))", (role_name,))
            if cursor.fetchone():
                flash(f"Role '{role_name}' already exists.", "warning")
                return redirect(url_for("admin.roles_permissions", role_name=role_name))

            cursor.execute(
                "INSERT INTO roles (role_name, description, is_system_role) VALUES (%s, %s, 0)",
                (role_name, description or None),
            )
            new_role_id = cursor.lastrowid
            _write_audit(
                cursor,
                session.get("user_id"),
                "CREATE_ROLE",
                new_role_id,
                f"Created custom role '{role_name}'.",
                module_name="Roles & Permissions",
            )
            conn.commit()
            flash(f"Role '{role_name}' created successfully.", "success")
            return redirect(url_for("admin.roles_permissions", role_id=new_role_id))

        role_id_param = request.args.get("role_id", type=int)
        role_name = (request.args.get("role_name") or "").strip()
        search_q = (request.args.get("q") or "").strip()

        if search_q:
            cursor.execute(
                "SELECT * FROM roles WHERE role_name LIKE %s OR description LIKE %s ORDER BY id ASC",
                (f"%{search_q}%", f"%{search_q}%"),
            )
        else:
            cursor.execute("SELECT * FROM roles ORDER BY id ASC")
        roles = cursor.fetchall()

        cursor.execute("SELECT COUNT(*) AS cnt FROM roles")
        total_roles = int((cursor.fetchone() or {}).get("cnt") or 0)

        cursor.execute("SELECT COUNT(*) AS cnt FROM users")
        total_users = int((cursor.fetchone() or {}).get("cnt") or 0)

        cursor.execute("SELECT COUNT(DISTINCT permission_id) AS cnt FROM role_permissions")
        customized_permissions_count = int((cursor.fetchone() or {}).get("cnt") or 0)

        cursor.execute("SELECT role, COUNT(*) AS cnt FROM users GROUP BY role")
        role_user_counts = {
            (r.get("role") or "").strip().lower(): int(r.get("cnt") or 0)
            for r in cursor.fetchall()
        }

        selected_role = None
        if role_id_param:
            selected_role = next((r for r in roles if r.get("id") == role_id_param), None)
        if not selected_role and role_name:
            selected_role = next(
                (r for r in roles if (r.get("role_name") or "").strip().lower() == role_name.lower()),
                None,
            )
        if not selected_role and roles:
            selected_role = roles[0]

        permissions = []
        selected_permission_ids = set()
        selected_role_user_count = 0
        if selected_role:
            selected_role_user_count = role_user_counts.get(
                (selected_role.get("role_name") or "").strip().lower(), 0
            )
            cursor.execute("SELECT * FROM permissions ORDER BY id ASC")
            permissions = cursor.fetchall()

            cursor.execute(
                "SELECT permission_id FROM role_permissions WHERE role_id = %s",
                (selected_role["id"],),
            )
            selected_permission_ids = {int(row["permission_id"]) for row in cursor.fetchall()}

        recent_changes = []
        try:
            cursor.execute(
                """
                SELECT * FROM audit_logs
                WHERE module_name IN ('Roles & Permissions', 'Roles', 'Permissions')
                   OR action LIKE '%ROLE%'
                   OR action LIKE '%PERMISSION%'
                ORDER BY id DESC
                LIMIT 8
                """
            )
            recent_changes = cursor.fetchall()
        except Exception:
            current_app.logger.exception("Administrator route operation failed.")
            recent_changes = []

        return render_template(
            "admin/roles.html",
            roles=roles,
            selected_role=selected_role,
            search_q=search_q,
            permissions=permissions,
            selected_permission_ids=selected_permission_ids,
            total_roles=total_roles,
            total_users=total_users,
            active_roles=total_roles,
            customized_permissions_count=customized_permissions_count,
            role_user_counts=role_user_counts,
            selected_role_user_count=selected_role_user_count,
            recent_changes=recent_changes,
        )
    except Exception as exc:
        current_app.logger.exception("Administrator route operation failed.")
        if conn:
            try:
                conn.rollback()
            except Exception:
                current_app.logger.exception("Administrator route operation failed.")
                pass
        flash("The operation could not be completed. Please try again.", "danger")
        return render_template(
            "admin/roles.html",
            roles=[],
            selected_role=None,
            search_q="",
            permissions=[],
            selected_permission_ids=set(),
            total_roles=0,
            total_users=0,
            active_roles=0,
            customized_permissions_count=0,
            role_user_counts={},
            selected_role_user_count=0,
            recent_changes=[],
        )
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()


@admin_bp.route("/roles/create", methods=["POST"])
@login_required
@admin_action_required
def create_role():
    role_name = " ".join((request.form.get("role_name") or request.form.get("name") or "").strip().split())
    description = (request.form.get("description") or "").strip() or None

    if not role_name:
        flash("Role name is required.", "warning")
        return redirect(url_for("admin.roles_permissions"))

    if len(role_name) > 100 or len(description or "") > 255:
        flash("Role name or description is too long.", "warning")
        return redirect(url_for("admin.roles_permissions"))

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            "SELECT id FROM roles WHERE LOWER(TRIM(role_name)) = LOWER(TRIM(%s)) LIMIT 1",
            (role_name,),
        )
        if cursor.fetchone():
            flash(f"Role '{role_name}' already exists.", "warning")
            return redirect(url_for("admin.roles_permissions", role_name=role_name))

        cursor.execute(
            "INSERT INTO roles (role_name, description, is_system_role) VALUES (%s, %s, 0)",
            (role_name, description),
        )
        new_role_id = cursor.lastrowid
        _write_audit(
            cursor,
            session.get("user_id"),
            "CREATE_ROLE",
            new_role_id,
            f"Created custom role '{role_name}'.",
            module_name="Roles & Permissions",
        )
        conn.commit()
        flash(f"Role '{role_name}' created successfully.", "success")
        return redirect(url_for("admin.roles_permissions", role_id=new_role_id))
    except Exception:
        current_app.logger.exception("Custom role creation failed.")
        if conn:
            conn.rollback()
        flash("Unable to create the role. Please try again.", "danger")
        return redirect(url_for("admin.roles_permissions"))
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()


@admin_bp.route("/roles/<int:role_id>/permissions", methods=["POST"])
@login_required
@admin_action_required
def update_role_permissions(role_id):
    selected_ids = sorted({
        int(raw_id)
        for raw_id in request.form.getlist("permission_ids")
        if raw_id.isdigit()
    })

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            "SELECT id, role_name, is_system_role FROM roles WHERE id = %s FOR UPDATE",
            (role_id,),
        )
        role_row = cursor.fetchone()
        if not role_row:
            flash("The selected role no longer exists.", "warning")
            return redirect(url_for("admin.roles_permissions"))

        if selected_ids:
            placeholders = ",".join(["%s"] * len(selected_ids))
            cursor.execute(
                f"SELECT id, perm_key FROM permissions WHERE id IN ({placeholders})",
                selected_ids,
            )
            permission_rows = cursor.fetchall() or []
            valid_ids = {int(row["id"]) for row in permission_rows}
            if valid_ids != set(selected_ids):
                flash("One or more selected permissions are invalid. No changes were saved.", "danger")
                return redirect(url_for("admin.roles_permissions", role_id=role_id))
            if "*" not in getattr(g, "admin_permissions", set()):
                if bool(role_row.get("is_system_role")):
                    return jsonify({
                        "ok": False,
                        "message": "Built-in role permissions can only be maintained by a System Administrator.",
                    }), 403
                actor_permissions = set(getattr(g, "admin_permissions", set()))
                requested_permissions = {row.get("perm_key") for row in permission_rows}
                if not requested_permissions.issubset(actor_permissions):
                    return jsonify({
                        "ok": False,
                        "message": "You cannot grant permissions that are not assigned to your own role.",
                    }), 403

        role_label = (role_row.get("role_name") or "").strip()
        cursor.execute("DELETE FROM role_permissions WHERE role_id = %s", (role_id,))
        for permission_id in selected_ids:
            cursor.execute(
                "INSERT INTO role_permissions (role_id, permission_id) VALUES (%s, %s)",
                (role_id, permission_id),
            )
        _write_audit(
            cursor,
            session.get("user_id"),
            "UPDATE_ROLE_PERMISSIONS",
            role_id,
            f"Updated {len(selected_ids)} permissions for role '{role_label}'.",
            module_name="Roles & Permissions",
        )
        conn.commit()
        flash(f"Permissions updated for '{role_label}'.", "success")
    except Exception:
        current_app.logger.exception("Role permission update failed.")
        if conn:
            conn.rollback()
        flash("Unable to update permissions. Please try again.", "danger")
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()

    return redirect(url_for("admin.roles_permissions", role_id=role_id))


@admin_bp.route("/departments", methods=["GET", "POST"])
@login_required
@admin_action_required
def departments_management():
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)

        if request.method == "POST":
            form_type = (request.form.get("form_type") or "").strip()
            if form_type != "save_department":
                conn.rollback()
                flash("Unsupported department action.", "danger")
                return redirect(url_for("admin.departments_management"))

            dept_id = request.form.get("dept_id", type=int) or None
            name = " ".join((request.form.get("department_name") or "").strip().split())
            head = " ".join((request.form.get("department_head") or "").strip().split())
            desc = (request.form.get("description") or "").strip() or None
            status = "Active" if request.form.get("is_active") else "Inactive"

            # Employee department labels are stored in VARCHAR(80). Enforce
            # that limit here so renames remain lossless in the legacy table.
            if (
                not name or not head or len(name) > 80 or len(head) > 120
                or (desc and len(desc) > 65535)
            ):
                conn.rollback()
                flash("Department name (up to 80 characters) and head are required; description must be within the supported length.", "warning")
                return redirect(url_for("admin.departments_management"))

            if dept_id:
                cursor.execute(
                    """
                    SELECT id, department_name
                    FROM departments
                    WHERE id = %s
                    FOR UPDATE
                    """,
                    (dept_id,),
                )
                target = cursor.fetchone()
                if not target:
                    conn.rollback()
                    flash("The selected department no longer exists.", "warning")
                    return redirect(url_for("admin.departments_management"))

                cursor.execute(
                    """
                    SELECT id
                    FROM departments
                    WHERE LOWER(TRIM(department_name)) = LOWER(TRIM(%s))
                      AND id <> %s
                    LIMIT 1
                    """,
                    (name, dept_id),
                )
                if cursor.fetchone():
                    conn.rollback()
                    flash(f"Department '{name}' already exists.", "warning")
                    return redirect(url_for("admin.departments_management"))

                old_name = (target.get("department_name") or "").strip()
                if old_name.casefold() != name.casefold():
                    # Lock dependent employees after the department row. The
                    # employee create/update paths take the same department
                    # lock before writing their department field.
                    cursor.execute(
                        """
                        SELECT id
                        FROM employees
                        WHERE LOWER(TRIM(department)) = LOWER(TRIM(%s))
                        FOR UPDATE
                        """,
                        (old_name,),
                    )
                    linked_employees = cursor.fetchall() or []
                    cursor.execute(
                        """
                        UPDATE employees
                        SET department = %s
                        WHERE LOWER(TRIM(department)) = LOWER(TRIM(%s))
                        """,
                        (name, old_name),
                    )
                    employee_count = len(linked_employees)
                else:
                    employee_count = 0

                cursor.execute(
                    """
                    UPDATE departments
                    SET department_name = %s, department_head = %s,
                        description = %s, status = %s
                    WHERE id = %s
                    """,
                    (name, head, desc, status, dept_id),
                )
                _write_audit(
                    cursor,
                    session.get("user_id"),
                    "UPDATE_DEPARTMENT",
                    dept_id,
                    f"Updated department '{old_name}' to '{name}'; migrated {employee_count} employee department reference(s).",
                    module_name="Department Management",
                )
                conn.commit()
                flash(f"Department '{name}' updated.", "success")
            else:
                cursor.execute(
                    """
                    SELECT id
                    FROM departments
                    WHERE LOWER(TRIM(department_name)) = LOWER(TRIM(%s))
                    LIMIT 1
                    """,
                    (name,),
                )
                if cursor.fetchone():
                    conn.rollback()
                    flash(f"Department '{name}' already exists.", "warning")
                    return redirect(url_for("admin.departments_management"))

                cursor.execute(
                    """
                    INSERT INTO departments
                        (department_name, department_head, description, status)
                    VALUES (%s, %s, %s, %s)
                    """,
                    (name, head, desc, status),
                )
                new_id = cursor.lastrowid
                _write_audit(
                    cursor,
                    session.get("user_id"),
                    "CREATE_DEPARTMENT",
                    new_id,
                    f"Created department '{name}' with status {status}.",
                    module_name="Department Management",
                )
                conn.commit()
                flash(f"Department '{name}' created.", "success")
            return redirect(url_for("admin.departments_management"))

        cursor.execute(
            """
            SELECT d.id, d.department_name AS name, d.department_head AS head,
                   (
                       SELECT COUNT(*)
                       FROM employees e
                       WHERE LOWER(TRIM(e.department)) = LOWER(TRIM(d.department_name))
                   ) AS employees,
                   d.projects_count AS projects, d.status, d.description
            FROM departments d
            ORDER BY d.id DESC
            """
        )
        departments_data = cursor.fetchall() or []
        cursor.execute(
            """
            SELECT DISTINCT full_name
            FROM employees
            WHERE status = 'Active' AND TRIM(full_name) <> ''
            ORDER BY full_name ASC
            LIMIT 500
            """
        )
        employee_heads = [row["full_name"] for row in cursor.fetchall() or []]

        dept_stats = {
            "total_depts": len(departments_data),
            "total_employees": sum(int(row.get("employees") or 0) for row in departments_data),
            "with_projects": sum(1 for row in departments_data if int(row.get("projects") or 0) > 0),
            "active_depts": sum(1 for row in departments_data if row.get("status") == "Active"),
        }
        return render_template(
            "admin/departments.html",
            departments_data=departments_data,
            dept_stats=dept_stats,
            employee_heads=employee_heads,
        )
    except Exception as exc:
        current_app.logger.exception("Department management operation failed.")
        if conn:
            try:
                conn.rollback()
            except Exception:
                pass
        if getattr(exc, "errno", None) == 1062:
            flash("That department name is already in use.", "warning")
        else:
            flash("The department change could not be saved. Please try again.", "danger")
        return redirect(url_for("admin.departments_management"))
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()


@admin_bp.route("/api/departments/<int:dept_id>", methods=["DELETE"])
@login_required
@admin_action_required
def delete_department_api(dept_id):
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            """
            SELECT id, department_name, projects_count
            FROM departments
            WHERE id = %s
            FOR UPDATE
            """,
            (dept_id,),
        )
        department = cursor.fetchone()
        if not department:
            return jsonify({"ok": False, "message": "Department not found."}), 404

        name = (department.get("department_name") or "").strip()
        project_count = int(department.get("projects_count") or 0)
        if project_count > 0:
            return jsonify({
                "ok": False,
                "message": f"'{name}' is still linked to {project_count} project record(s). Mark it inactive until those links are reassigned.",
            }), 409

        cursor.execute(
            """
            SELECT id
            FROM employees
            WHERE LOWER(TRIM(department)) = LOWER(TRIM(%s))
            FOR UPDATE
            """,
            (name,),
        )
        linked_employees = cursor.fetchall() or []
        if linked_employees:
            return jsonify({
                "ok": False,
                "message": f"'{name}' is assigned to {len(linked_employees)} employee record(s). Reassign those employees before deleting the department.",
            }), 409

        cursor.execute("DELETE FROM departments WHERE id = %s", (dept_id,))
        if cursor.rowcount != 1:
            conn.rollback()
            return jsonify({"ok": False, "message": "The department changed before deletion. Refresh and try again."}), 409

        _write_audit(
            cursor,
            session.get("user_id"),
            "DELETE_DEPARTMENT",
            dept_id,
            f"Deleted department '{name}'.",
            module_name="Department Management",
        )
        conn.commit()
        return jsonify({"ok": True, "id": dept_id})
    except Exception:
        current_app.logger.exception("Department deletion failed.")
        if conn:
            try:
                conn.rollback()
            except Exception:
                pass
        return jsonify({"ok": False, "message": "The department could not be deleted. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()


@admin_bp.route("/clients-consultants", methods=["GET"])
@login_required
@admin_action_required
def clients_consultants():
    conn = None
    cursor = None
    rows = []
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            """
            SELECT id, name, type, contact, email, status, notes
            FROM clients_consultants
            ORDER BY id DESC
            """
        )
        rows = cursor.fetchall()
    except Exception as exc:
        current_app.logger.exception("Administrator route operation failed.")
        flash("Unable to load clients and consultants. Please try again.", "danger")
        rows = []
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()

    return render_template("admin/clients_consultants.html", clients_data=rows)


@admin_bp.route("/api/clients-consultants", methods=["POST"])
@login_required
@admin_action_required

def save_client_consultant_api():
    data = request.get_json(silent=True) or {}
    rec_id = data.get("id")
    name = " ".join((data.get("name") or "").strip().split())
    rec_type = (data.get("type") or "Client").strip()
    contact = (data.get("contact") or "").strip()
    email = (data.get("email") or "").strip().lower()
    status = (data.get("status") or "Active").strip()
    notes = (data.get("notes") or "").strip() or None

    if rec_type not in {"Client", "Consultant"} or status not in {"Active", "Inactive"}:
        return jsonify({"ok": False, "error": "Select a valid contact type and status."}), 400
    if not name or len(name) > 150 or not contact or len(contact) > 50:
        return jsonify({"ok": False, "error": "Name and contact are required and must fit their field limits."}), 400
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) or len(email) > 150:
        return jsonify({"ok": False, "error": "Enter a valid email address."}), 400
    if len(notes or "") > 65535:
        return jsonify({"ok": False, "error": "Notes are too long."}), 400

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        if rec_id:
            cursor.execute("SELECT id FROM clients_consultants WHERE id=%s FOR UPDATE", (int(rec_id),))
            if not cursor.fetchone():
                return jsonify({"ok": False, "error": "Client or consultant not found."}), 404
            cursor.execute(
                """
                UPDATE clients_consultants
                SET name=%s, type=%s, contact=%s, email=%s, status=%s, notes=%s
                WHERE id=%s
                """,
                (name, rec_type, contact, email, status, notes, int(rec_id)),
            )
            action = "UPDATE_CLIENT_CONSULTANT"
        else:
            cursor.execute(
                """
                INSERT INTO clients_consultants (name, type, contact, email, status, notes)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (name, rec_type, contact, email, status, notes),
            )
            rec_id = cursor.lastrowid
            action = "CREATE_CLIENT_CONSULTANT"
        _write_audit(
            cursor, session.get("user_id"), action, rec_id,
            f"Saved {rec_type} '{name}' ({status})",
            module_name="Clients & Consultants",
        )
        conn.commit()
        return jsonify({"ok": True, "id": rec_id})
    except Exception as exc:
        current_app.logger.exception("Client/consultant create or update failed.")
        if conn:
            conn.rollback()
        if getattr(exc, "errno", None) == 1062:
            return jsonify({"ok": False, "error": "A client/consultant record with those details already exists."}), 409
        return jsonify({"ok": False, "error": "The record could not be saved. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()


@admin_bp.route("/api/clients-consultants/<int:rec_id>", methods=["DELETE"])
@login_required
@admin_action_required
def delete_client_consultant_api(rec_id):
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("DELETE FROM clients_consultants WHERE id=%s", (rec_id,))
        conn.commit()
        try:
            log_audit_event(
                action="DELETE_CLIENT_CONSULTANT",
                module_name="Clients & Consultants",
                target_record=str(rec_id),
                details=f"Deleted record id={rec_id}",
            )
        except Exception:
            current_app.logger.exception("Administrator route operation failed.")
            pass
        return jsonify({"ok": True})
    except Exception as exc:
        current_app.logger.exception("Administrator route operation failed.")
        if conn:
            try:
                conn.rollback()
            except Exception:
                current_app.logger.exception("Administrator route operation failed.")
                pass
        return jsonify({"ok": False, "error": "The operation could not be completed. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()
@admin_bp.route("/contractors-suppliers", methods=["GET"])
@login_required
@admin_action_required
def contractors_suppliers():
    q = (request.args.get("q") or "").strip()
    rec_type = (request.args.get("type") or "").strip()
    status = (request.args.get("status") or "").strip()

    conn = None
    cursor = None
    rows = []
    stats = {
        "total_contractors": 0,
        "total_suppliers": 0,
        "active_partners": 0,
    }
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)

        cursor.execute(
            """
            SELECT
                SUM(CASE WHEN type = 'Contractor' THEN 1 ELSE 0 END) AS total_contractors,
                SUM(CASE WHEN type = 'Supplier' THEN 1 ELSE 0 END) AS total_suppliers,
                SUM(CASE WHEN status = 'Active' THEN 1 ELSE 0 END) AS active_partners
            FROM contractors_suppliers
            """
        )
        raw_stats = cursor.fetchone() or {}
        stats = {
            "total_contractors": int(raw_stats.get("total_contractors") or 0),
            "total_suppliers": int(raw_stats.get("total_suppliers") or 0),
            "active_partners": int(raw_stats.get("active_partners") or 0),
        }

        sql = """
            SELECT id, name, type, contact, email, status, notes
            FROM contractors_suppliers
            WHERE 1=1
        """
        params = []
        if q:
            like = f"%{q}%"
            sql += " AND (name LIKE %s OR contact LIKE %s OR email LIKE %s)"
            params.extend([like, like, like])
        if rec_type in {"Contractor", "Supplier"}:
            sql += " AND type = %s"
            params.append(rec_type)
        if status in {"Active", "Inactive"}:
            sql += " AND status = %s"
            params.append(status)
        sql += " ORDER BY id DESC"

        cursor.execute(sql, tuple(params))
        rows = cursor.fetchall()
    except Exception as exc:
        current_app.logger.exception("Administrator route operation failed.")
        flash("Unable to load contractors and suppliers. Please try again.", "danger")
        rows = []
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()

    company = get_company_settings()
    return render_template(
        "admin/contractors_suppliers.html",
        company=company,
        partners_data=rows,
        stats=stats,
        filters={"q": q, "type": rec_type, "status": status},
    )


@admin_bp.route("/api/contractors-suppliers", methods=["POST"])
@login_required
@admin_action_required

def save_contractor_supplier_api():
    data = request.get_json(silent=True) or {}
    rec_id = data.get("id")
    name = " ".join((data.get("name") or "").strip().split())
    rec_type = (data.get("type") or "Contractor").strip()
    contact = (data.get("contact") or "").strip()
    email = (data.get("email") or "").strip().lower()
    status = (data.get("status") or "Active").strip()
    notes = (data.get("notes") or "").strip() or None

    if rec_type not in {"Contractor", "Supplier"} or status not in {"Active", "Inactive"}:
        return jsonify({"ok": False, "error": "Select a valid supplier type and status."}), 400
    if not name or len(name) > 150 or not contact or len(contact) > 120:
        return jsonify({"ok": False, "error": "Name and contact are required and must fit their field limits."}), 400
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) or len(email) > 150:
        return jsonify({"ok": False, "error": "Enter a valid email address."}), 400
    if len(notes or "") > 65535:
        return jsonify({"ok": False, "error": "Notes are too long."}), 400

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        if rec_id:
            cursor.execute("SELECT id FROM contractors_suppliers WHERE id=%s FOR UPDATE", (int(rec_id),))
            if not cursor.fetchone():
                return jsonify({"ok": False, "error": "Contractor or supplier not found."}), 404
            cursor.execute(
                """
                UPDATE contractors_suppliers
                SET name=%s, type=%s, contact=%s, email=%s, status=%s, notes=%s
                WHERE id=%s
                """,
                (name, rec_type, contact, email, status, notes, int(rec_id)),
            )
            action = "UPDATE_CONTRACTOR_SUPPLIER"
        else:
            cursor.execute(
                """
                INSERT INTO contractors_suppliers (name, type, contact, email, status, notes)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (name, rec_type, contact, email, status, notes),
            )
            rec_id = cursor.lastrowid
            action = "CREATE_CONTRACTOR_SUPPLIER"
        _write_audit(
            cursor, session.get("user_id"), action, rec_id,
            f"Saved {rec_type} '{name}' ({status})",
            module_name="Contractors & Suppliers",
        )
        conn.commit()
        return jsonify({"ok": True, "id": rec_id})
    except Exception as exc:
        current_app.logger.exception("Contractor/supplier create or update failed.")
        if conn:
            conn.rollback()
        if getattr(exc, "errno", None) == 1062:
            return jsonify({"ok": False, "error": "A contractor/supplier with those details already exists."}), 409
        return jsonify({"ok": False, "error": "The record could not be saved. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()


@admin_bp.route("/api/contractors-suppliers/<int:rec_id>", methods=["DELETE"])
@login_required
@admin_action_required
def delete_contractor_supplier_api(rec_id):
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("DELETE FROM contractors_suppliers WHERE id=%s", (rec_id,))
        conn.commit()
        try:
            log_audit_event(
                action="DELETE_CONTRACTOR_SUPPLIER",
                module_name="Contractors & Suppliers",
                target_record=str(rec_id),
                details=f"Deleted partner id={rec_id}",
            )
        except Exception:
            current_app.logger.exception("Administrator route operation failed.")
            pass
        return jsonify({"ok": True})
    except Exception as exc:
        current_app.logger.exception("Administrator route operation failed.")
        if conn:
            try:
                conn.rollback()
            except Exception:
                current_app.logger.exception("Administrator route operation failed.")
                pass
        return jsonify({"ok": False, "error": "The operation could not be completed. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()

@admin_bp.route("/projects-contracts", methods=["GET"])
@login_required
@admin_action_required
def projects_contracts():
    q = (request.args.get("q") or "").strip()
    status = (request.args.get("status") or "").strip()

    conn = None
    cursor = None
    rows = []
    stats = {
        "total_projects": 0,
        "active_projects": 0,
        "completed_projects": 0,
        "on_hold_projects": 0,
    }
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)

        cursor.execute(
            """
            SELECT
                COUNT(*) AS total_projects,
                SUM(CASE WHEN status IN ('Active', 'In Progress') THEN 1 ELSE 0 END) AS active_projects,
                SUM(CASE WHEN status = 'Completed' THEN 1 ELSE 0 END) AS completed_projects,
                SUM(CASE WHEN status = 'On Hold' THEN 1 ELSE 0 END) AS on_hold_projects
            FROM projects_contracts
            """
        )
        raw_stats = cursor.fetchone() or {}
        stats = {
            "total_projects": int(raw_stats.get("total_projects") or 0),
            "active_projects": int(raw_stats.get("active_projects") or 0),
            "completed_projects": int(raw_stats.get("completed_projects") or 0),
            "on_hold_projects": int(raw_stats.get("on_hold_projects") or 0),
        }

        sql = """
            SELECT id, project_code, name, client_name, status, progress, contract_value, notes
            FROM projects_contracts
            WHERE 1=1
        """
        params = []
        if q:
            like = f"%{q}%"
            sql += " AND (name LIKE %s OR project_code LIKE %s OR client_name LIKE %s)"
            params.extend([like, like, like])
        if status in {"In Progress", "Active", "Completed", "On Hold", "Planned"}:
            sql += " AND status = %s"
            params.append(status)
        sql += " ORDER BY id DESC"

        cursor.execute(sql, tuple(params))
        rows = cursor.fetchall()
    except Exception as exc:
        current_app.logger.exception("Administrator route operation failed.")
        flash("Unable to load projects and contracts. Please try again.", "danger")
        rows = []
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()

    company = get_company_settings()
    return render_template(
        "admin/projects_contracts.html",
        company=company,
        projects_data=rows,
        stats=stats,
        filters={"q": q, "status": status},
    )


@admin_bp.route("/api/projects-contracts", methods=["POST"])
@login_required
@admin_action_required
def save_project_contract_api():
    data = request.get_json(silent=True) or {}
    rec_id = data.get("id")
    project_code = " ".join((data.get("project_code") or "").strip().split()).upper()
    name = " ".join((data.get("name") or "").strip().split())
    client_name = " ".join((data.get("client_name") or "").strip().split())
    status = (data.get("status") or "In Progress").strip()
    notes = (data.get("notes") or "").strip() or None

    if status not in {"In Progress", "Active", "Completed", "On Hold", "Planned"}:
        return jsonify({"ok": False, "error": "Select a valid project status."}), 400
    try:
        progress = int(data.get("progress") or 0)
        contract_value = float(data.get("contract_value") or 0)
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "Progress and contract value must be valid numbers."}), 400
    if not 0 <= progress <= 100:
        return jsonify({"ok": False, "error": "Progress must be between 0 and 100."}), 400
    if not math.isfinite(contract_value) or contract_value < 0 or contract_value > 999999999999.99:
        return jsonify({"ok": False, "error": "Contract value must be a finite, non-negative amount within the supported range."}), 400
    if not project_code or len(project_code) > 32 or not name or len(name) > 180 or not client_name or len(client_name) > 180:
        return jsonify({"ok": False, "error": "Project code, name and client are required and must fit the defined field lengths."}), 400

    status_map = {
        "Planned": "Planned",
        "Active": "On Track",
        "In Progress": "In Progress",
        "On Hold": "On Hold",
        "Completed": "Completed",
    }
    ops_status = status_map[status]
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)

        if rec_id:
            cursor.execute(
                "SELECT id, project_code FROM projects_contracts WHERE id = %s FOR UPDATE",
                (int(rec_id),),
            )
            existing = cursor.fetchone()
            if not existing:
                return jsonify({"ok": False, "error": "Project not found."}), 404
            original_code = existing["project_code"]
            if original_code != project_code:
                return jsonify({
                    "ok": False,
                    "error": "Project codes are permanent identifiers and cannot be changed after creation.",
                }), 409
            cursor.execute(
                """
                UPDATE projects_contracts
                SET name=%s, client_name=%s, status=%s, progress=%s,
                    contract_value=%s, notes=%s
                WHERE id=%s
                """,
                (name, client_name, status, progress, contract_value, notes, int(rec_id)),
            )
            action = "UPDATE_PROJECT_CONTRACT"
        else:
            cursor.execute(
                """
                INSERT INTO projects_contracts
                    (project_code, name, client_name, status, progress, contract_value, notes)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (project_code, name, client_name, status, progress, contract_value, notes),
            )
            rec_id = cursor.lastrowid
            action = "CREATE_PROJECT_CONTRACT"

        # Keep the operational project register in sync in the same transaction.
        # This makes newly created projects assignable and visible to operations.
        cursor.execute(
            "SELECT id FROM ops_overview_projects WHERE project_code = %s FOR UPDATE",
            (project_code,),
        )
        operational_project = cursor.fetchone()
        if operational_project:
            cursor.execute(
                """
                UPDATE ops_overview_projects
                SET project_name=%s, contract_value=%s, actual_pct=%s, status_label=%s
                WHERE id=%s
                """,
                (name, contract_value, progress, ops_status, operational_project["id"]),
            )
        else:
            cursor.execute(
                """
                INSERT INTO ops_overview_projects
                    (project_code, project_name, discipline, project_manager,
                     contract_value, planned_pct, actual_pct, status_label, record_date)
                VALUES (%s, %s, 'Civil', 'Unassigned', %s, 0, %s, %s, CURDATE())
                """,
                (project_code, name, contract_value, progress, ops_status),
            )

        _write_audit(
            cursor,
            session.get("user_id"),
            action,
            rec_id,
            f"Saved project '{project_code} - {name}' ({status}, {progress}%).",
            module_name="Projects & Contracts",
        )
        conn.commit()
        return jsonify({"ok": True, "id": rec_id, "project_code": project_code})
    except Exception as exc:
        current_app.logger.exception("Administrator project create/update failed.")
        if conn:
            conn.rollback()
        if getattr(exc, "errno", None) == 1062:
            return jsonify({"ok": False, "error": "A project with this code already exists."}), 409
        return jsonify({"ok": False, "error": "The project could not be saved. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()


@admin_bp.route("/api/projects-contracts/<int:rec_id>", methods=["DELETE"])
@login_required
@admin_action_required
def delete_project_contract_api(rec_id):
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            "SELECT id, project_code, name FROM projects_contracts WHERE id = %s FOR UPDATE",
            (rec_id,),
        )
        project = cursor.fetchone()
        if not project:
            return jsonify({"ok": False, "error": "Project not found."}), 404

        cursor.execute(
            "SELECT id FROM ops_overview_projects WHERE project_code = %s FOR UPDATE",
            (project["project_code"],),
        )
        ops_project = cursor.fetchone()
        blockers = []
        references = (
            ("ops_contracts", "project_code"),
            ("ops_schedule_tasks", "project_code"),
            ("ops_material_requests", "project_code"),
            ("ops_inventory_items", "project_code"),
            ("ops_quality_safety_logs", "project_code"),
            ("ops_overview_activities", "project_code"),
            ("ops_overview_requests", "project_code"),
            ("ops_project_assignments", "project_code"),
            ("invoices_billing", "project_code"),
        )
        for table_name, column_name in references:
            cursor.execute(
                f"SELECT COUNT(*) AS cnt FROM `{table_name}` WHERE `{column_name}` = %s",
                (project["project_code"],),
            )
            count = int((cursor.fetchone() or {}).get("cnt") or 0)
            if count:
                blockers.append(f"{table_name} ({count})")

        if ops_project:
            cursor.execute(
                "SELECT COUNT(*) AS cnt FROM user_project_assignments WHERE project_id = %s",
                (ops_project["id"],),
            )
            assigned_users = int((cursor.fetchone() or {}).get("cnt") or 0)
            if assigned_users:
                blockers.append(f"user assignments ({assigned_users})")

        if blockers:
            return jsonify({
                "ok": False,
                "error": "This project has linked operational records or assignments. Remove or archive those relationships first.",
                "dependencies": blockers,
            }), 409

        if ops_project:
            cursor.execute("DELETE FROM ops_overview_projects WHERE id = %s", (ops_project["id"],))
        cursor.execute("DELETE FROM projects_contracts WHERE id = %s", (rec_id,))
        _write_audit(
            cursor,
            session.get("user_id"),
            "DELETE_PROJECT_CONTRACT",
            rec_id,
            f"Deleted unused project '{project['project_code']} - {project['name']}'.",
            module_name="Projects & Contracts",
        )
        conn.commit()
        return jsonify({"ok": True})
    except Exception:
        current_app.logger.exception("Administrator project deletion failed.")
        if conn:
            conn.rollback()
        return jsonify({"ok": False, "error": "The project could not be deleted. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()


@admin_bp.route("/finance-management", methods=["GET"])
@login_required
@admin_action_required
def finance_management():
    tab = (request.args.get("tab") or "overview").strip().lower()
    if tab not in {"overview", "expenses", "revenue", "profitability"}:
        tab = "overview"
    q = (request.args.get("q") or "").strip()
    page = max(request.args.get("page", 1, type=int) or 1, 1)
    page_size = 50

    conn = None
    cursor = None
    entries = []
    stats = {
        "total_revenue": 0.0,
        "total_expenses": 0.0,
        "profit": 0.0,
        "profit_margin": 0.0,
    }
    chart_labels = []
    revenue_series = []
    expense_series = []
    total_entries = 0

    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)

        cursor.execute(
            """
            SELECT
                COALESCE(SUM(CASE WHEN entry_type = 'Revenue' THEN amount ELSE 0 END), 0) AS total_revenue,
                COALESCE(SUM(CASE WHEN entry_type = 'Expense' THEN amount ELSE 0 END), 0) AS total_expenses
            FROM finance_transactions
            WHERE status = 'Cleared'
            """
        )
        totals = cursor.fetchone() or {}
        revenue = float(totals.get("total_revenue") or 0)
        expenses = float(totals.get("total_expenses") or 0)
        profit = revenue - expenses
        margin = (profit / revenue * 100) if revenue else 0.0
        stats = {
            "total_revenue": revenue,
            "total_expenses": expenses,
            "profit": profit,
            "profit_margin": round(margin, 1),
        }

        where_parts = ["1=1"]
        params = []
        if tab == "expenses":
            where_parts.append("entry_type = 'Expense'")
        elif tab == "revenue":
            where_parts.append("entry_type = 'Revenue'")
        if q:
            like = f"%{q}%"
            where_parts.append("(title LIKE %s OR category LIKE %s)")
            params.extend([like, like])
        where_sql = " AND ".join(where_parts)

        cursor.execute(
            f"SELECT COUNT(*) AS cnt FROM finance_transactions WHERE {where_sql}",
            tuple(params),
        )
        total_entries = int((cursor.fetchone() or {}).get("cnt") or 0)
        offset = (page - 1) * page_size
        cursor.execute(
            f"""
            SELECT id, entry_date, month_label, entry_type, category, title, amount, status, notes
            FROM finance_transactions
            WHERE {where_sql}
            ORDER BY entry_date DESC, id DESC
            LIMIT %s OFFSET %s
            """,
            tuple(params + [page_size, offset]),
        )
        entries = cursor.fetchall() or []

        cursor.execute(
            """
            SELECT DATE_FORMAT(entry_date, '%Y-%m') AS period,
                   DATE_FORMAT(entry_date, '%b %Y') AS label,
                   entry_type,
                   COALESCE(SUM(amount), 0) AS total_amt
            FROM finance_transactions
            WHERE status = 'Cleared'
              AND entry_date >= DATE_SUB(DATE_FORMAT(CURDATE(), '%Y-%m-01'), INTERVAL 5 MONTH)
            GROUP BY period, label, entry_type
            ORDER BY period ASC
            """
        )
        month_map = {}
        period_labels = {}
        for row in cursor.fetchall() or []:
            period = row.get("period")
            if not period:
                continue
            period_labels[period] = row.get("label") or period
            month_map[(period, row.get("entry_type"))] = float(row.get("total_amt") or 0)

        periods = sorted(period_labels)
        chart_labels = [period_labels[period] for period in periods]
        revenue_series = [month_map.get((period, "Revenue"), 0.0) for period in periods]
        expense_series = [month_map.get((period, "Expense"), 0.0) for period in periods]
    except Exception:
        current_app.logger.exception("Could not load finance records.")
        flash("Unable to load finance records. Please try again.", "danger")
        entries = []
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()

    company = get_company_settings()
    return render_template(
        "admin/finance_management.html",
        company=company,
        stats=stats,
        entries=entries,
        active_tab=tab,
        q=q,
        page=page,
        page_size=page_size,
        total_entries=total_entries,
        total_pages=max(1, math.ceil(total_entries / page_size)),
        chart_labels=chart_labels,
        revenue_series=revenue_series,
        expense_series=expense_series,
    )


@admin_bp.route("/api/finance-transactions", methods=["POST"])
@login_required
@admin_action_required
def save_finance_transaction_api():
    data = request.get_json(silent=True) or {}
    entry_date_raw = (data.get("entry_date") or "").strip()
    entry_type = (data.get("entry_type") or "Revenue").strip()
    category = " ".join((data.get("category") or "General").strip().split())
    title = " ".join((data.get("title") or "").strip().split())
    status = (data.get("status") or "Draft").strip()
    notes = (data.get("notes") or "").strip() or None

    if entry_type not in {"Revenue", "Expense"}:
        return jsonify({"ok": False, "error": "Select Revenue or Expense."}), 400
    if status not in {"Pending", "Draft"}:
        return jsonify({
            "ok": False,
            "error": "New finance entries must start as Pending or Draft. Clearing is a separate approval action.",
        }), 400
    try:
        entry_date = datetime.strptime(entry_date_raw, "%Y-%m-%d").date()
    except ValueError:
        return jsonify({"ok": False, "error": "Enter a valid transaction date."}), 400
    try:
        amount = Decimal(str(data.get("amount") or "0"))
        if not amount.is_finite() or amount <= 0 or amount > Decimal("999999999999.99"):
            raise InvalidOperation
        quantized_amount = amount.quantize(Decimal("0.01"))
        if quantized_amount != amount:
            return jsonify({"ok": False, "error": "Amount supports a maximum of two decimal places."}), 400
    except (InvalidOperation, ValueError, TypeError):
        return jsonify({"ok": False, "error": "Enter a valid positive amount."}), 400
    if not title or len(title) > 180 or len(category) > 100:
        return jsonify({"ok": False, "error": "A title is required and category/title lengths must be within the limits."}), 400
    if len(notes or "") > 65535:
        return jsonify({"ok": False, "error": "Notes are too long."}), 400

    month_label = entry_date.strftime("%b %Y")
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO finance_transactions
                (entry_date, month_label, entry_type, category, title, amount, status, notes)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (entry_date, month_label, entry_type, category, title, quantized_amount, status, notes),
        )
        new_id = cursor.lastrowid
        _write_audit(
            cursor,
            session.get("user_id"),
            "CREATE_FINANCE_ENTRY",
            new_id,
            f"Added {entry_type} '{title}' ({quantized_amount}) with status {status}.",
            module_name="Finance Management",
        )
        conn.commit()
        return jsonify({"ok": True, "id": new_id})
    except Exception:
        current_app.logger.exception("Could not create finance ledger entry.")
        if conn:
            conn.rollback()
        return jsonify({"ok": False, "error": "The finance entry could not be saved. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()



@admin_bp.route("/api/finance-transactions/<int:rec_id>/clear", methods=["POST"])
@login_required
@admin_action_required
def clear_finance_transaction_api(rec_id):
    """Approve one pending/draft finance ledger entry without changing its details."""
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            "SELECT id, entry_type, title, amount, status FROM finance_transactions WHERE id = %s FOR UPDATE",
            (rec_id,),
        )
        entry = cursor.fetchone()
        if not entry:
            return jsonify({"ok": False, "error": "Finance entry not found."}), 404
        current_status = (entry.get("status") or "").strip()
        if current_status == "Cleared":
            return jsonify({"ok": False, "error": "This finance entry has already been cleared."}), 409
        if current_status not in {"Pending", "Draft"}:
            return jsonify({"ok": False, "error": "This finance entry cannot be cleared from its current state."}), 409

        cursor.execute(
            "UPDATE finance_transactions SET status = 'Cleared' WHERE id = %s AND status = %s",
            (rec_id, current_status),
        )
        if cursor.rowcount != 1:
            conn.rollback()
            return jsonify({"ok": False, "error": "The finance entry changed before approval. Refresh and try again."}), 409

        # Clearing the linked expense is the payment approval event for a
        # matched supplier invoice. Keep both records in this transaction.
        cursor.execute(
            """
            UPDATE ops_supplier_invoices
            SET status = 'Paid', paid_at = NOW()
            WHERE finance_transaction_id = %s AND status = 'Matched'
            """,
            (rec_id,),
        )
        supplier_invoice_paid = cursor.rowcount > 0
        if supplier_invoice_paid:
            _write_audit(
                cursor,
                session.get("user_id"),
                "PAY_SUPPLIER_INVOICE",
                rec_id,
                f"Supplier invoice linked to finance entry {rec_id} was marked Paid after finance clearance.",
                module_name="Procurement & Finance",
            )
        _write_audit(
            cursor,
            session.get("user_id"),
            "CLEAR_FINANCE_ENTRY",
            rec_id,
            f"Cleared {entry.get('entry_type')} entry '{entry.get('title')}' ({entry.get('amount')}).",
            module_name="Finance Management",
        )
        conn.commit()
        return jsonify({"ok": True, "id": rec_id, "status": "Cleared", "supplier_invoice_paid": supplier_invoice_paid})
    except Exception:
        current_app.logger.exception("Finance entry approval failed.")
        if conn:
            conn.rollback()
        return jsonify({"ok": False, "error": "The finance entry could not be cleared. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()


@admin_bp.route("/invoices-billing", methods=["GET"])
@login_required
@admin_action_required
def invoices_billing():
    q = (request.args.get("q") or "").strip()
    status = (request.args.get("status") or "").strip()

    conn = None
    cursor = None
    invoices_data = []
    db_connected = False
    stats = {
        "total_invoices": "Unavailable",
        "paid_invoices": "Unavailable",
        "draft_invoices": "Unavailable",
        "pending_invoices": "Unavailable",
        "overdue_invoices": "Unavailable",
        "total_billed": "Unavailable",
    }

    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        db_connected = True

        cursor.execute(
            """
            SELECT
                COUNT(*) AS total_invoices,
                SUM(CASE WHEN status = 'Draft' THEN 1 ELSE 0 END) AS draft_invoices,
                SUM(CASE WHEN status = 'Paid' THEN 1 ELSE 0 END) AS paid_invoices,
                SUM(CASE WHEN status = 'Pending' AND (due_date IS NULL OR due_date >= CURRENT_DATE()) THEN 1 ELSE 0 END) AS pending_invoices,
                SUM(CASE WHEN status = 'Overdue' OR (status = 'Pending' AND due_date < CURRENT_DATE()) THEN 1 ELSE 0 END) AS overdue_invoices,
                COALESCE(SUM(CASE WHEN status <> 'Draft' THEN amount ELSE 0 END), 0) AS total_billed
            FROM invoices_billing
            """
        )
        raw_stats = cursor.fetchone() or {}
        stats = {
            "total_invoices": int(raw_stats.get("total_invoices") or 0),
            "draft_invoices": int(raw_stats.get("draft_invoices") or 0),
            "paid_invoices": int(raw_stats.get("paid_invoices") or 0),
            "pending_invoices": int(raw_stats.get("pending_invoices") or 0),
            "overdue_invoices": int(raw_stats.get("overdue_invoices") or 0),
            "total_billed": float(raw_stats.get("total_billed") or 0.0),
        }

        sql = """
            SELECT id, invoice_no, client_name, project_code, issue_date, due_date, amount,
                   CASE
                       WHEN status = 'Pending' AND due_date < CURRENT_DATE() THEN 'Overdue'
                       ELSE status
                   END AS status,
                   notes
            FROM invoices_billing
            WHERE 1=1
        """
        params = []
        if q:
            like = f"%{q}%"
            sql += " AND (invoice_no LIKE %s OR client_name LIKE %s OR project_code LIKE %s)"
            params.extend([like, like, like])
        if status == "Overdue":
            sql += " AND (status = 'Overdue' OR (status = 'Pending' AND due_date < CURRENT_DATE()))"
        elif status == "Pending":
            sql += " AND status = 'Pending' AND (due_date IS NULL OR due_date >= CURRENT_DATE())"
        elif status in {"Paid", "Draft"}:
            sql += " AND status = %s"
            params.append(status)
        sql += " ORDER BY issue_date DESC, id DESC"

        cursor.execute(sql, tuple(params))
        invoices_data = cursor.fetchall() or []
    except Exception as exc:
        current_app.logger.exception("Administrator route operation failed.")
        flash("Unable to load invoices and billing. Please try again.", "danger")
        invoices_data = []
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()

    company = get_company_settings()
    return render_template(
        "admin/invoices_billing.html",
        company=company,
        invoices_data=invoices_data,
        stats=stats,
        db_connected=db_connected,
        filters={"q": q, "status": status},
    )


@admin_bp.route("/api/invoices-billing", methods=["POST"])
@login_required
@admin_action_required

def save_invoice_billing_api():
    data = request.get_json(silent=True) or {}
    rec_id = data.get("id")
    invoice_no = " ".join((data.get("invoice_no") or "").strip().upper().split())
    client_name = " ".join((data.get("client_name") or "").strip().split())
    project_code = " ".join((data.get("project_code") or "").strip().upper().split()) or None
    issue_date_raw = (data.get("issue_date") or "").strip()
    due_date_raw = (data.get("due_date") or "").strip()
    requested_status = (data.get("status") or "Draft").strip()
    notes = (data.get("notes") or "").strip() or None

    if requested_status != "Draft":
        return jsonify({
            "ok": False,
            "error": "Invoices are saved as Draft. Issuing and payment status changes use the approval workflow.",
        }), 400
    try:
        issue_date = datetime.strptime(issue_date_raw, "%Y-%m-%d").date()
        due_date = datetime.strptime(due_date_raw, "%Y-%m-%d").date() if due_date_raw else None
    except ValueError:
        return jsonify({"ok": False, "error": "Invoice dates must use YYYY-MM-DD."}), 400
    if due_date and due_date < issue_date:
        return jsonify({"ok": False, "error": "Due date cannot be before issue date."}), 400
    try:
        amount = Decimal(str(data.get("amount") or "0"))
        if not amount.is_finite() or amount < 0 or amount > Decimal("999999999999.99"):
            raise InvalidOperation
        amount = amount.quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError, ValueError):
        return jsonify({"ok": False, "error": "Invoice amount must be a finite, non-negative value."}), 400
    if not invoice_no or len(invoice_no) > 40 or not client_name or len(client_name) > 150:
        return jsonify({"ok": False, "error": "Invoice number and client are required and must fit their field limits."}), 400
    if len(notes or "") > 65535:
        return jsonify({"ok": False, "error": "Notes are too long."}), 400

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        if project_code:
            cursor.execute(
                """
                SELECT project_code FROM projects_contracts WHERE project_code = %s
                UNION
                SELECT project_code FROM ops_overview_projects WHERE project_code = %s
                LIMIT 1
                """,
                (project_code, project_code),
            )
            if not cursor.fetchone():
                return jsonify({"ok": False, "error": "Select an existing project."}), 400

        if rec_id:
            cursor.execute(
                "SELECT id, status FROM invoices_billing WHERE id = %s FOR UPDATE",
                (int(rec_id),),
            )
            existing = cursor.fetchone()
            if not existing:
                return jsonify({"ok": False, "error": "Invoice not found."}), 404
            if (existing.get("status") or "").strip() != "Draft":
                return jsonify({
                    "ok": False,
                    "error": "Only Draft invoices can be edited. Issued invoices are retained for the billing audit trail.",
                }), 409
            cursor.execute(
                """
                UPDATE invoices_billing
                SET invoice_no = %s, client_name = %s, project_code = %s, issue_date = %s,
                    due_date = %s, amount = %s, notes = %s
                WHERE id = %s AND status = 'Draft'
                """,
                (invoice_no, client_name, project_code, issue_date, due_date, amount, notes, int(rec_id)),
            )
            if cursor.rowcount != 1:
                conn.rollback()
                return jsonify({"ok": False, "error": "The draft invoice changed before it could be saved. Refresh and try again."}), 409
            action = "UPDATE_INVOICE"
        else:
            cursor.execute(
                """
                INSERT INTO invoices_billing
                    (invoice_no, client_name, project_code, issue_date, due_date, amount, status, notes)
                VALUES (%s, %s, %s, %s, %s, %s, 'Draft', %s)
                """,
                (invoice_no, client_name, project_code, issue_date, due_date, amount, notes),
            )
            rec_id = cursor.lastrowid
            action = "CREATE_INVOICE"
        _write_audit(
            cursor, session.get("user_id"), action, rec_id,
            f"Saved Draft invoice {invoice_no} for {client_name} ({amount})",
            module_name="Invoices & Billing",
        )
        conn.commit()
        return jsonify({"ok": True, "id": rec_id, "status": "Draft"})
    except Exception as exc:
        current_app.logger.exception("Invoice create or update failed.")
        if conn:
            conn.rollback()
        if getattr(exc, "errno", None) == 1062:
            return jsonify({"ok": False, "error": "Invoice number already exists."}), 409
        return jsonify({"ok": False, "error": "The invoice could not be saved. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()



@admin_bp.route("/api/invoices-billing/<int:rec_id>/transition", methods=["POST"])
@login_required
@admin_action_required
def transition_invoice_api(rec_id):
    data = request.get_json(silent=True) or {}
    target_status = (data.get("status") or "").strip()
    if target_status not in {"Pending", "Paid"}:
        return jsonify({"ok": False, "error": "Select a supported invoice action."}), 400

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            """
            SELECT id, invoice_no, client_name, status, due_date,
                   CASE
                       WHEN status = 'Pending' AND due_date < CURRENT_DATE() THEN 'Overdue'
                       ELSE status
                   END AS effective_status
            FROM invoices_billing
            WHERE id = %s
            FOR UPDATE
            """,
            (rec_id,),
        )
        invoice = cursor.fetchone()
        if not invoice:
            return jsonify({"ok": False, "error": "Invoice not found."}), 404

        current_status = (invoice.get("effective_status") or "").strip()
        allowed = {
            "Draft": {"Pending"},
            "Pending": {"Paid"},
            "Overdue": {"Paid"},
        }
        if target_status not in allowed.get(current_status, set()):
            return jsonify({
                "ok": False,
                "error": "This invoice status transition is not allowed.",
                "current_status": current_status,
                "requested_status": target_status,
            }), 409

        stored_status = (invoice.get("status") or "").strip()
        cursor.execute(
            "UPDATE invoices_billing SET status = %s WHERE id = %s AND status = %s",
            (target_status, rec_id, stored_status),
        )
        if cursor.rowcount != 1:
            conn.rollback()
            return jsonify({"ok": False, "error": "The invoice changed before the action was recorded. Refresh and try again."}), 409

        action = "ISSUE_INVOICE" if target_status == "Pending" else "MARK_INVOICE_PAID"
        _write_audit(
            cursor,
            session.get("user_id"),
            action,
            rec_id,
            f"Invoice {invoice.get('invoice_no')} for {invoice.get('client_name')} changed from {current_status} to {target_status}.",
            module_name="Invoices & Billing",
        )
        conn.commit()
        return jsonify({"ok": True, "id": rec_id, "status": target_status})
    except Exception:
        current_app.logger.exception("Invoice status transition failed.")
        if conn:
            conn.rollback()
        return jsonify({"ok": False, "error": "The invoice status could not be updated. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()


@admin_bp.route("/api/invoices-billing/<int:rec_id>", methods=["DELETE"])
@login_required
@admin_action_required
def delete_invoice_billing_api(rec_id):
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            "SELECT id, invoice_no, status FROM invoices_billing WHERE id = %s FOR UPDATE",
            (rec_id,),
        )
        invoice = cursor.fetchone()
        if not invoice:
            return jsonify({"ok": False, "error": "Invoice not found."}), 404
        if (invoice.get("status") or "").strip() != "Draft":
            return jsonify({
                "ok": False,
                "error": "Only Draft invoices can be deleted. Issued and paid invoices are retained for audit.",
            }), 409
        cursor.execute(
            "DELETE FROM invoices_billing WHERE id = %s AND status = 'Draft'",
            (rec_id,),
        )
        if cursor.rowcount != 1:
            conn.rollback()
            return jsonify({"ok": False, "error": "The draft invoice changed before deletion. Refresh and try again."}), 409
        _write_audit(
            cursor,
            session.get("user_id"),
            "DELETE_INVOICE",
            rec_id,
            f"Deleted Draft invoice {invoice.get('invoice_no')}.",
            module_name="Invoices & Billing",
        )
        conn.commit()
        return jsonify({"ok": True})
    except Exception:
        current_app.logger.exception("Invoice deletion failed.")
        if conn:
            conn.rollback()
        return jsonify({"ok": False, "error": "The invoice could not be deleted. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()


@admin_bp.route("/accounts-management", methods=["GET"])
@login_required
@admin_action_required
def accounts_management():
    q = (request.args.get("q") or "").strip()
    acc_type = (request.args.get("type") or "").strip()
    status = (request.args.get("status") or "").strip()

    conn = None
    cursor = None
    accounts_data = []
    db_connected = False
    stats = {
        "total_accounts": "Unavailable",
        "receivable_total": "Unavailable",
        "payable_total": "Unavailable",
        "active_accounts": "Unavailable",
    }

    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        db_connected = True

        cursor.execute(
            """
            SELECT
                COUNT(*) AS total_accounts,
                COALESCE(SUM(CASE WHEN account_type IN ('Bank', 'Cash', 'Receivable') THEN balance ELSE 0 END), 0) AS receivable_total,
                COALESCE(SUM(CASE WHEN account_type = 'Payable' THEN balance ELSE 0 END), 0) AS payable_total,
                SUM(CASE WHEN status = 'Active' THEN 1 ELSE 0 END) AS active_accounts
            FROM accounts_management
            """
        )
        raw_stats = cursor.fetchone() or {}
        stats = {
            "total_accounts": int(raw_stats.get("total_accounts") or 0),
            "receivable_total": float(raw_stats.get("receivable_total") or 0.0),
            "payable_total": float(raw_stats.get("payable_total") or 0.0),
            "active_accounts": int(raw_stats.get("active_accounts") or 0),
        }

        sql = """
            SELECT id, account_code, account_name, account_type, balance, status, notes
            FROM accounts_management
            WHERE 1=1
        """
        params = []
        if q:
            like = f"%{q}%"
            sql += " AND (account_code LIKE %s OR account_name LIKE %s)"
            params.extend([like, like])
        if acc_type in {"Bank", "Cash", "Receivable", "Payable"}:
            sql += " AND account_type = %s"
            params.append(acc_type)
        if status in {"Active", "Inactive"}:
            sql += " AND status = %s"
            params.append(status)
        sql += " ORDER BY id DESC"

        cursor.execute(sql, tuple(params))
        accounts_data = cursor.fetchall() or []
    except Exception as exc:
        current_app.logger.exception("Administrator route operation failed.")
        flash("Unable to load account records. Please try again.", "danger")
        accounts_data = []
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()

    company = get_company_settings()
    return render_template(
        "admin/accounts_management.html",
        company=company,
        accounts_data=accounts_data,
        stats=stats,
        db_connected=db_connected,
        filters={"q": q, "type": acc_type, "status": status},
    )


@admin_bp.route("/api/accounts-management", methods=["POST"])
@login_required
@admin_action_required
def save_account_management_api():
    data = request.get_json(silent=True) or {}
    rec_id = data.get("id")
    account_code = " ".join((data.get("account_code") or "").strip().upper().split())
    account_name = " ".join((data.get("account_name") or "").strip().split())
    account_type = (data.get("account_type") or "Bank").strip()
    status = (data.get("status") or "Active").strip()
    notes = (data.get("notes") or "").strip() or None

    if account_type not in {"Bank", "Cash", "Receivable", "Payable"}:
        account_type = "Bank"
    if status not in {"Active", "Inactive"}:
        status = "Active"
    try:
        balance = float(data.get("balance") or 0)
    except (TypeError, ValueError):
        balance = 0.0

    if not account_code or not account_name:
        return jsonify({"ok": False, "error": "Account code and account name are required."}), 400

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        if rec_id:
            cursor.execute(
                """
                UPDATE accounts_management
                SET account_code=%s, account_name=%s, account_type=%s,
                    balance=%s, status=%s, notes=%s
                WHERE id=%s
                """,
                (account_code, account_name, account_type, balance, status, notes, int(rec_id)),
            )
            action = "UPDATE_ACCOUNT"
        else:
            cursor.execute(
                """
                INSERT INTO accounts_management
                    (account_code, account_name, account_type, balance, status, notes)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (account_code, account_name, account_type, balance, status, notes),
            )
            rec_id = cursor.lastrowid
            action = "CREATE_ACCOUNT"
        conn.commit()
        try:
            log_audit_event(
                action=action,
                module_name="Accounts Management",
                target_record=str(rec_id),
                details=f"Saved account {account_code} - {account_name} ({account_type}, {balance})",
            )
        except Exception:
            current_app.logger.exception("Administrator route operation failed.")
            pass
        return jsonify({"ok": True, "id": rec_id})
    except Exception as exc:
        current_app.logger.exception("Administrator route operation failed.")
        if conn:
            try:
                conn.rollback()
            except Exception:
                current_app.logger.exception("Administrator route operation failed.")
                pass
        if "Duplicate entry" in str(exc) or getattr(exc, "errno", None) == 1062:
            return jsonify({"ok": False, "error": "Account code already exists."}), 409
        return jsonify({"ok": False, "error": "The operation could not be completed. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()


@admin_bp.route("/api/accounts-management/<int:rec_id>", methods=["DELETE"])
@login_required
@admin_action_required
def delete_account_management_api(rec_id):
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("DELETE FROM accounts_management WHERE id=%s", (rec_id,))
        affected = cursor.rowcount
        conn.commit()
        if affected == 0:
            return jsonify({"ok": False, "error": "Account not found."}), 404
        try:
            log_audit_event(
                action="DELETE_ACCOUNT",
                module_name="Accounts Management",
                target_record=str(rec_id),
                details=f"Deleted account id={rec_id}",
            )
        except Exception:
            current_app.logger.exception("Administrator route operation failed.")
            pass
        return jsonify({"ok": True})
    except Exception as exc:
        current_app.logger.exception("Administrator route operation failed.")
        if conn:
            try:
                conn.rollback()
            except Exception:
                current_app.logger.exception("Administrator route operation failed.")
                pass
        return jsonify({"ok": False, "error": "The operation could not be completed. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()
@admin_bp.route("/procurement", methods=["GET"])
@login_required
@admin_action_required
def procurement_management():
    q = (request.args.get("q") or "").strip()
    status = (request.args.get("status") or "").strip()

    conn = None
    cursor = None
    procurement_data = []
    db_connected = False
    stats = {
        "total_requests": "Unavailable",
        "open_requests": "Unavailable",
        "purchase_orders": "Unavailable",
        "total_cost": "Unavailable",
    }

    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        db_connected = True

        cursor.execute(
            """
            SELECT
                COUNT(*) AS total_requests,
                SUM(CASE WHEN status = 'Pending' THEN 1 ELSE 0 END) AS open_requests,
                SUM(CASE WHEN status IN ('Approved', 'Ordered') THEN 1 ELSE 0 END) AS purchase_orders,
                COALESCE(SUM(estimated_cost), 0) AS total_cost
            FROM procurement_requests
            """
        )
        raw_stats = cursor.fetchone() or {}
        stats = {
            "total_requests": int(raw_stats.get("total_requests") or 0),
            "open_requests": int(raw_stats.get("open_requests") or 0),
            "purchase_orders": int(raw_stats.get("purchase_orders") or 0),
            "total_cost": float(raw_stats.get("total_cost") or 0.0),
        }

        sql = """
            SELECT id, request_no, item_name, quantity, unit, supplier_name, estimated_cost, status, notes
            FROM procurement_requests
            WHERE 1=1
        """
        params = []
        if q:
            like = f"%{q}%"
            sql += " AND (request_no LIKE %s OR item_name LIKE %s OR supplier_name LIKE %s)"
            params.extend([like, like, like])
        if status in {"Pending", "Approved", "Ordered", "Rejected"}:
            sql += " AND status = %s"
            params.append(status)
        sql += " ORDER BY id DESC"

        cursor.execute(sql, tuple(params))
        procurement_data = cursor.fetchall() or []
    except Exception as exc:
        current_app.logger.exception("Administrator route operation failed.")
        flash("Unable to load procurement requests. Please try again.", "danger")
        procurement_data = []
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()

    company = get_company_settings()
    return render_template(
        "admin/procurement.html",
        company=company,
        procurement_data=procurement_data,
        stats=stats,
        db_connected=db_connected,
        filters={"q": q, "status": status},
    )


@admin_bp.route("/api/procurement", methods=["POST"])
@login_required
@admin_action_required

def save_procurement_api():
    data = request.get_json(silent=True) or {}
    rec_id = data.get("id")
    request_no = " ".join((data.get("request_no") or "").strip().upper().split())
    item_name = " ".join((data.get("item_name") or "").strip().split())
    unit = " ".join((data.get("unit") or "units").strip().split()) or "units"
    supplier_name = " ".join((data.get("supplier_name") or "").strip().split()) or None
    status = (data.get("status") or "Pending").strip()
    notes = (data.get("notes") or "").strip() or None

    if status not in {"Pending", "Approved", "Ordered", "Rejected"}:
        return jsonify({"ok": False, "error": "Select a valid procurement status."}), 400
    if not rec_id and status != "Pending":
        return jsonify({
            "ok": False,
            "error": "New procurement requests must start in Pending status. Approval is a separate action.",
        }), 400
    if rec_id and status != "Pending":
        return jsonify({
            "ok": False,
            "error": "Procurement status changes must use the dedicated approval action.",
        }), 400
    try:
        quantity = Decimal(str(data.get("quantity") or "0"))
        estimated_cost = Decimal(str(data.get("estimated_cost") or "0"))
        if (
            not quantity.is_finite() or quantity <= 0 or quantity > Decimal("9999999999.99")
            or not estimated_cost.is_finite() or estimated_cost < 0 or estimated_cost > Decimal("999999999999.99")
        ):
            raise InvalidOperation
        quantity = quantity.quantize(Decimal("0.01"))
        estimated_cost = estimated_cost.quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError, ValueError):
        return jsonify({"ok": False, "error": "Quantity must be positive and estimated cost must be finite and non-negative."}), 400
    if not request_no or len(request_no) > 32 or not item_name or len(item_name) > 180 or len(unit) > 32:
        return jsonify({"ok": False, "error": "Request number, item and unit must fit their field limits."}), 400
    if len(supplier_name or "") > 180 or len(notes or "") > 65535:
        return jsonify({"ok": False, "error": "Supplier or notes exceed the supported field lengths."}), 400

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        if rec_id:
            cursor.execute(
                "SELECT id, status FROM procurement_requests WHERE id=%s FOR UPDATE",
                (int(rec_id),),
            )
            existing = cursor.fetchone()
            if not existing:
                return jsonify({"ok": False, "error": "Procurement request not found."}), 404

            current_status = (existing.get("status") or "Pending").strip()
            if current_status != "Pending":
                return jsonify({
                    "ok": False,
                    "error": "Only pending procurement requests can be edited. Use the approval workflow for later stages.",
                    "current_status": current_status,
                }), 409

            cursor.execute(
                """
                UPDATE procurement_requests
                SET request_no=%s, item_name=%s, quantity=%s, unit=%s,
                    supplier_name=%s, estimated_cost=%s, notes=%s
                WHERE id=%s AND status='Pending'
                """,
                (request_no, item_name, quantity, unit, supplier_name, estimated_cost, notes, int(rec_id)),
            )
            action = "UPDATE_PROCUREMENT"
        else:
            cursor.execute(
                """
                INSERT INTO procurement_requests
                    (request_no, item_name, quantity, unit, supplier_name, estimated_cost, status, notes)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (request_no, item_name, quantity, unit, supplier_name, estimated_cost, status, notes),
            )
            rec_id = cursor.lastrowid
            action = "CREATE_PROCUREMENT"
        _write_audit(
            cursor, session.get("user_id"), action, rec_id,
            f"Saved request {request_no} - {item_name} ({quantity} {unit}, {status})",
            module_name="Procurement",
        )
        conn.commit()
        return jsonify({"ok": True, "id": rec_id})
    except Exception as exc:
        current_app.logger.exception("Procurement create or update failed.")
        if conn:
            conn.rollback()
        if getattr(exc, "errno", None) == 1062:
            return jsonify({"ok": False, "error": "Procurement request number already exists."}), 409
        return jsonify({"ok": False, "error": "The procurement request could not be saved. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()



@admin_bp.route("/api/procurement/<int:rec_id>/transition", methods=["POST"])
@login_required
@admin_action_required
def transition_procurement_api(rec_id):
    """Apply a reviewed procurement status transition, without editing request data."""
    data = request.get_json(silent=True) or {}
    target_status = (data.get("status") or "").strip()
    if target_status not in {"Approved", "Rejected", "Ordered"}:
        return jsonify({"ok": False, "error": "Select a supported procurement decision."}), 400

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            "SELECT id, request_no, item_name, status FROM procurement_requests WHERE id = %s FOR UPDATE",
            (rec_id,),
        )
        request_row = cursor.fetchone()
        if not request_row:
            return jsonify({"ok": False, "error": "Procurement request not found."}), 404

        current_status = (request_row.get("status") or "Pending").strip()
        allowed_transitions = {
            "Pending": {"Approved", "Rejected"},
            "Approved": {"Ordered"},
            "Rejected": set(),
            "Ordered": set(),
        }
        if target_status not in allowed_transitions.get(current_status, set()):
            return jsonify({
                "ok": False,
                "error": "This procurement status transition is not allowed.",
                "current_status": current_status,
                "requested_status": target_status,
            }), 409

        cursor.execute(
            "UPDATE procurement_requests SET status = %s WHERE id = %s AND status = %s",
            (target_status, rec_id, current_status),
        )
        if cursor.rowcount != 1:
            conn.rollback()
            return jsonify({"ok": False, "error": "The request changed before approval. Refresh and try again."}), 409

        action = {
            "Approved": "APPROVE_PROCUREMENT",
            "Rejected": "REJECT_PROCUREMENT",
            "Ordered": "MARK_PROCUREMENT_ORDERED",
        }[target_status]
        _write_audit(
            cursor,
            session.get("user_id"),
            action,
            rec_id,
            f"Changed procurement request {request_row.get('request_no')} - {request_row.get('item_name')} from {current_status} to {target_status}.",
            module_name="Procurement",
        )
        conn.commit()
        return jsonify({"ok": True, "id": rec_id, "status": target_status})
    except Exception:
        current_app.logger.exception("Procurement status transition failed.")
        if conn:
            conn.rollback()
        return jsonify({"ok": False, "error": "The procurement status could not be updated. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()


@admin_bp.route("/api/procurement/<int:rec_id>", methods=["DELETE"])
@login_required
@admin_action_required
def delete_procurement_api(rec_id):
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            "SELECT id, request_no, status FROM procurement_requests WHERE id = %s FOR UPDATE",
            (rec_id,),
        )
        request_row = cursor.fetchone()
        if not request_row:
            return jsonify({"ok": False, "error": "Procurement request not found."}), 404
        if (request_row.get("status") or "Pending").strip() != "Pending":
            return jsonify({
                "ok": False,
                "error": "Only pending procurement requests can be deleted. Approved or ordered records are retained for audit.",
            }), 409
        cursor.execute(
            "DELETE FROM procurement_requests WHERE id = %s AND status = 'Pending'",
            (rec_id,),
        )
        if cursor.rowcount != 1:
            conn.rollback()
            return jsonify({"ok": False, "error": "The procurement request changed before deletion. Refresh and try again."}), 409
        _write_audit(
            cursor,
            session.get("user_id"),
            "DELETE_PROCUREMENT",
            rec_id,
            f"Deleted pending procurement request {request_row.get('request_no')}.",
            module_name="Procurement",
        )
        conn.commit()
        return jsonify({"ok": True})
    except Exception:
        current_app.logger.exception("Procurement request deletion failed.")
        if conn:
            conn.rollback()
        return jsonify({"ok": False, "error": "The procurement request could not be deleted. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()

@admin_bp.route("/store-management", methods=["GET"])
@login_required
@admin_action_required
def store_management():
    q = (request.args.get("q") or "").strip()
    category = (request.args.get("category") or "").strip()
    status = (request.args.get("status") or "").strip()

    conn = None
    cursor = None
    store_data = []
    categories = []
    db_connected = False
    stats = {
        "total_items": "Unavailable",
        "in_stock": "Unavailable",
        "low_stock": "Unavailable",
        "out_of_stock": "Unavailable",
    }

    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        db_connected = True

        cursor.execute(
            """
            SELECT
                COUNT(*) AS total_items,
                SUM(CASE WHEN status = 'In Stock' THEN 1 ELSE 0 END) AS in_stock,
                SUM(CASE WHEN status = 'Low Stock' THEN 1 ELSE 0 END) AS low_stock,
                SUM(CASE WHEN status = 'Out of Stock' THEN 1 ELSE 0 END) AS out_of_stock
            FROM store_inventory
            """
        )
        raw_stats = cursor.fetchone() or {}
        stats = {
            "total_items": int(raw_stats.get("total_items") or 0),
            "in_stock": int(raw_stats.get("in_stock") or 0),
            "low_stock": int(raw_stats.get("low_stock") or 0),
            "out_of_stock": int(raw_stats.get("out_of_stock") or 0),
        }

        cursor.execute("SELECT DISTINCT category FROM store_inventory ORDER BY category ASC")
        categories = [r["category"] for r in (cursor.fetchall() or []) if r.get("category")]

        sql = """
            SELECT id, item_code, item_name, category, quantity, reorder_level,
                   unit, warehouse_location, status, notes
            FROM store_inventory
            WHERE 1=1
        """
        params = []
        if q:
            like = f"%{q}%"
            sql += " AND (item_code LIKE %s OR item_name LIKE %s OR warehouse_location LIKE %s)"
            params.extend([like, like, like])
        if category:
            sql += " AND category = %s"
            params.append(category)
        if status in {"In Stock", "Low Stock", "Out of Stock"}:
            sql += " AND status = %s"
            params.append(status)
        sql += " ORDER BY id DESC"

        cursor.execute(sql, tuple(params))
        store_data = cursor.fetchall() or []
    except Exception as exc:
        current_app.logger.exception("Administrator route operation failed.")
        flash("Unable to load store inventory. Please try again.", "danger")
        store_data = []
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()

    company = get_company_settings()
    return render_template(
        "admin/store_management.html",
        company=company,
        store_data=store_data,
        categories=categories,
        stats=stats,
        db_connected=db_connected,
        filters={"q": q, "category": category, "status": status},
    )


@admin_bp.route("/api/store-management", methods=["POST"])
@login_required
@admin_action_required

def save_store_item_api():
    data = request.get_json(silent=True) or {}
    rec_id = data.get("id")
    item_code = " ".join((data.get("item_code") or "").strip().upper().split())
    item_name = " ".join((data.get("item_name") or "").strip().split())
    category = " ".join((data.get("category") or "Material").strip().split()) or "Material"
    unit = " ".join((data.get("unit") or "units").strip().split()) or "units"
    warehouse_location = " ".join((data.get("warehouse_location") or "").strip().split()) or None
    notes = (data.get("notes") or "").strip() or None

    try:
        quantity = Decimal(str(data.get("quantity") or "0"))
        reorder_level = Decimal(str(data.get("reorder_level") or "0"))
        if (
            not quantity.is_finite() or quantity < 0 or quantity > Decimal("9999999999.99")
            or not reorder_level.is_finite() or reorder_level < 0 or reorder_level > Decimal("9999999999.99")
        ):
            raise InvalidOperation
        quantity = quantity.quantize(Decimal("0.01"))
        reorder_level = reorder_level.quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError, ValueError):
        return jsonify({"ok": False, "error": "Stock and reorder quantities must be finite and non-negative."}), 400
    if not item_code or len(item_code) > 32 or not item_name or len(item_name) > 180:
        return jsonify({"ok": False, "error": "Item code and name are required and must fit their field limits."}), 400
    if len(category) > 100 or len(unit) > 32 or len(warehouse_location or "") > 120 or len(notes or "") > 65535:
        return jsonify({"ok": False, "error": "Inventory fields exceed the supported lengths."}), 400

    # Stock status is derived from quantities; clients cannot supply a contradictory label.
    if quantity <= 0:
        status = "Out of Stock"
    elif quantity <= reorder_level:
        status = "Low Stock"
    else:
        status = "In Stock"

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        if rec_id:
            cursor.execute("SELECT id FROM store_inventory WHERE id=%s FOR UPDATE", (int(rec_id),))
            if not cursor.fetchone():
                return jsonify({"ok": False, "error": "Inventory item not found."}), 404
            cursor.execute(
                """
                UPDATE store_inventory
                SET item_code=%s, item_name=%s, category=%s, quantity=%s,
                    reorder_level=%s, unit=%s, warehouse_location=%s, status=%s, notes=%s
                WHERE id=%s
                """,
                (item_code, item_name, category, quantity, reorder_level, unit, warehouse_location, status, notes, int(rec_id)),
            )
            action = "UPDATE_STORE_ITEM"
        else:
            cursor.execute(
                """
                INSERT INTO store_inventory
                    (item_code, item_name, category, quantity, reorder_level, unit, warehouse_location, status, notes)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (item_code, item_name, category, quantity, reorder_level, unit, warehouse_location, status, notes),
            )
            rec_id = cursor.lastrowid
            action = "CREATE_STORE_ITEM"
        _write_audit(
            cursor, session.get("user_id"), action, rec_id,
            f"Saved item {item_code} - {item_name} ({quantity} {unit}, {status})",
            module_name="Store Management",
        )
        conn.commit()
        return jsonify({"ok": True, "id": rec_id})
    except Exception as exc:
        current_app.logger.exception("Store item create or update failed.")
        if conn:
            conn.rollback()
        if getattr(exc, "errno", None) == 1062:
            return jsonify({"ok": False, "error": "Inventory item code already exists."}), 409
        return jsonify({"ok": False, "error": "The inventory item could not be saved. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()


@admin_bp.route("/api/store-management/<int:rec_id>", methods=["DELETE"])
@login_required
@admin_action_required
def delete_store_item_api(rec_id):
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("DELETE FROM store_inventory WHERE id=%s", (rec_id,))
        affected = cursor.rowcount
        conn.commit()
        if affected == 0:
            return jsonify({"ok": False, "error": "Item not found."}), 404
        try:
            log_audit_event(
                action="DELETE_STORE_ITEM",
                module_name="Store Management",
                target_record=str(rec_id),
                details=f"Deleted store item id={rec_id}",
            )
        except Exception:
            current_app.logger.exception("Administrator route operation failed.")
            pass
        return jsonify({"ok": True})
    except Exception as exc:
        current_app.logger.exception("Administrator route operation failed.")
        if conn:
            try:
                conn.rollback()
            except Exception:
                current_app.logger.exception("Administrator route operation failed.")
                pass
        return jsonify({"ok": False, "error": "The operation could not be completed. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()
@admin_bp.route("/reports-analytics", methods=["GET"])
@login_required
@admin_action_required
def reports_analytics():
    q = (request.args.get("q") or "").strip()
    active_tab = (request.args.get("tab") or "Overview").strip()
    if active_tab not in {"Overview", "Department", "Project", "Finance", "HR"}:
        active_tab = "Overview"

    conn = None
    cursor = None
    reports_data = []
    db_connected = False
    stats = {
        "total_reports": "Unavailable",
        "generated_today": "Unavailable",
        "downloads_total": "Unavailable",
        "last_report": "Unavailable",
    }
    project_status_counts = {"Planned": 0, "In Progress": 0, "Completed": 0, "On Hold": 0}
    project_status_data_available = False
    expense_breakdown = {"Materials": 0, "Labor": 0, "Others": 0}
    expense_data_available = False

    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        db_connected = True

        cursor.execute(
            """
            SELECT
                COUNT(*) AS total_reports,
                SUM(CASE WHEN generated_date = CURDATE() THEN 1 ELSE 0 END) AS generated_today,
                COALESCE(SUM(downloads_count), 0) AS downloads_total,
                MAX(generated_date) AS last_report
            FROM reports_analytics
            """
        )
        raw_stats = cursor.fetchone() or {}
        last_dt = raw_stats.get("last_report")
        stats = {
            "total_reports": int(raw_stats.get("total_reports") or 0),
            "generated_today": int(raw_stats.get("generated_today") or 0),
            "downloads_total": int(raw_stats.get("downloads_total") or 0),
            "last_report": str(last_dt) if last_dt else "No reports yet",
        }

        try:
            cursor.execute(
                """
                SELECT status, COUNT(*) AS cnt
                FROM projects_contracts
                GROUP BY status
                """
            )
            for r in (cursor.fetchall() or []):
                st = (r.get("status") or "").strip()
                if st in project_status_counts:
                    project_status_counts[st] = int(r.get("cnt") or 0)
            project_status_data_available = True
        except Exception:
            current_app.logger.exception("Administrator route operation failed.")
            project_status_counts = {"Planned": 0, "In Progress": 0, "Completed": 0, "On Hold": 0}
            project_status_data_available = False

        try:
            cursor.execute(
                """
                SELECT
                    COALESCE(SUM(CASE WHEN LOWER(category) LIKE '%mat%' OR LOWER(category) LIKE '%steel%' OR LOWER(category) LIKE '%cement%' THEN amount ELSE 0 END), 0) AS mat_amt,
                    COALESCE(SUM(CASE WHEN LOWER(category) LIKE '%lab%' OR LOWER(category) LIKE '%hr%' OR LOWER(category) LIKE '%pay%' THEN amount ELSE 0 END), 0) AS lab_amt,
                    COALESCE(SUM(CASE WHEN LOWER(category) NOT LIKE '%mat%' AND LOWER(category) NOT LIKE '%lab%' AND LOWER(category) NOT LIKE '%hr%' AND LOWER(category) NOT LIKE '%pay%' THEN amount ELSE 0 END), 0) AS oth_amt
                FROM finance_transactions
                WHERE entry_type = 'Expense'
                """
            )
            exp_row = cursor.fetchone() or {}
            m_amt = float(exp_row.get("mat_amt") or 0)
            l_amt = float(exp_row.get("lab_amt") or 0)
            o_amt = float(exp_row.get("oth_amt") or 0)
            total_exp = m_amt + l_amt + o_amt
            if total_exp > 0:
                expense_breakdown = {
                    "Materials": round((m_amt / total_exp) * 100),
                    "Labor": round((l_amt / total_exp) * 100),
                    "Others": max(0, 100 - round((m_amt / total_exp) * 100) - round((l_amt / total_exp) * 100)),
                }
                expense_data_available = True
        except Exception:
            current_app.logger.exception("Administrator route operation failed.")
            pass

        sql = """
            SELECT id, report_code, report_title, category, downloads_count,
                   generated_date, status, summary_notes
            FROM reports_analytics
            WHERE 1=1
        """
        params = []
        if active_tab != "Overview":
            sql += " AND category = %s"
            params.append(active_tab)
        if q:
            like = f"%{q}%"
            sql += " AND (report_code LIKE %s OR report_title LIKE %s OR summary_notes LIKE %s)"
            params.extend([like, like, like])
        sql += " ORDER BY generated_date DESC, id DESC"

        cursor.execute(sql, tuple(params))
        reports_data = cursor.fetchall() or []
    except Exception as exc:
        current_app.logger.exception("Administrator route operation failed.")
        flash("Unable to load reports and analytics. Please try again.", "danger")
        reports_data = []
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()

    company = get_company_settings()
    return render_template(
        "admin/reports_analytics.html",
        company=company,
        reports_data=reports_data,
        stats=stats,
        active_tab=active_tab,
        project_status_counts=project_status_counts,
        project_status_data_available=project_status_data_available,
        expense_breakdown=expense_breakdown,
        expense_data_available=expense_data_available,
        db_connected=db_connected,
        q=q,
    )


@admin_bp.route("/api/reports-analytics", methods=["POST"])
@login_required
@admin_action_required
def save_report_analytics_api():
    data = request.get_json(silent=True) or {}
    rec_id = data.get("id")
    report_code = " ".join((data.get("report_code") or "").strip().upper().split())
    report_title = " ".join((data.get("report_title") or "").strip().split())
    category = (data.get("category") or "Overview").strip()
    generated_date = (data.get("generated_date") or "").strip()
    status = (data.get("status") or "Ready").strip()
    summary_notes = (data.get("summary_notes") or "").strip() or None

    if category not in {"Overview", "Department", "Project", "Finance", "HR"}:
        return jsonify({"ok": False, "error": "Select a supported report category."}), 400
    if status not in {"Ready", "Scheduled", "Draft"}:
        return jsonify({"ok": False, "error": "Select a supported report status."}), 400
    if not report_code or not report_title or not generated_date:
        return jsonify({"ok": False, "error": "Report code, title, and date are required."}), 400
    if len(report_code) > 32 or len(report_title) > 180 or len(summary_notes or "") > 65535:
        return jsonify({"ok": False, "error": "Report code/title/notes exceed the supported field lengths."}), 400
    try:
        report_date_value = datetime.strptime(generated_date, "%Y-%m-%d").date()
    except ValueError:
        return jsonify({"ok": False, "error": "Generated date must use YYYY-MM-DD."}), 400

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        if rec_id:
            cursor.execute(
                "SELECT id FROM reports_analytics WHERE id = %s FOR UPDATE",
                (int(rec_id),),
            )
            if not cursor.fetchone():
                return jsonify({"ok": False, "error": "Report not found."}), 404
            cursor.execute(
                """
                UPDATE reports_analytics
                SET report_code=%s, report_title=%s, category=%s,
                    generated_date=%s, status=%s, summary_notes=%s
                WHERE id=%s
                """,
                (report_code, report_title, category, report_date_value, status, summary_notes, int(rec_id)),
            )
            action = "UPDATE_REPORT"
        else:
            cursor.execute(
                """
                INSERT INTO reports_analytics
                    (report_code, report_title, category, generated_date, status, summary_notes)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (report_code, report_title, category, report_date_value, status, summary_notes),
            )
            rec_id = cursor.lastrowid
            action = "CREATE_REPORT"
        conn.commit()
        try:
            log_audit_event(
                action=action,
                module_name="Reports & Analytics",
                target_record=str(rec_id),
                details=f"Saved report {report_code} - {report_title} ({category}, {status})",
            )
        except Exception:
            current_app.logger.exception("Administrator route operation failed.")
            pass
        return jsonify({"ok": True, "id": rec_id})
    except Exception as exc:
        current_app.logger.exception("Administrator route operation failed.")
        if conn:
            try:
                conn.rollback()
            except Exception:
                current_app.logger.exception("Administrator route operation failed.")
                pass
        if "Duplicate entry" in str(exc) or getattr(exc, "errno", None) == 1062:
            return jsonify({"ok": False, "error": "Report code already exists."}), 409
        return jsonify({"ok": False, "error": "The operation could not be completed. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()


@admin_bp.route("/api/reports-analytics/<int:rec_id>/download", methods=["POST"])
@login_required
@admin_action_required
def track_report_download_api(rec_id):
    """Generate a real CSV export for a saved report definition."""
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            "SELECT report_code, report_title, category, status FROM reports_analytics WHERE id = %s FOR UPDATE",
            (rec_id,),
        )
        report = cursor.fetchone()
        if not report:
            return jsonify({"ok": False, "error": "Report not found."}), 404
        if report["status"] != "Ready":
            return jsonify({"ok": False, "error": "Only reports marked Ready can be exported."}), 409

        queries = {
            "Overview": """
                SELECT metric, value FROM (
                    SELECT 'Users' AS metric, COUNT(*) AS value FROM users
                    UNION ALL SELECT 'Employees', COUNT(*) FROM employees
                    UNION ALL SELECT 'Projects', COUNT(*) FROM projects_contracts
                    UNION ALL SELECT 'Invoices', COUNT(*) FROM invoices_billing
                    UNION ALL SELECT 'Finance entries', COUNT(*) FROM finance_transactions
                    UNION ALL SELECT 'Material requests', COUNT(*) FROM procurement_requests
                ) AS overview_metrics
                ORDER BY metric
            """,
            "Department": """
                SELECT department, COUNT(*) AS employee_count,
                       SUM(CASE WHEN LOWER(status) = 'active' THEN 1 ELSE 0 END) AS active_employees
                FROM employees
                GROUP BY department
                ORDER BY department
            """,
            "Project": """
                SELECT project_code, name, client_name, status, progress,
                       contract_value, notes, created_at, updated_at
                FROM projects_contracts
                ORDER BY project_code
            """,
            "Finance": """
                SELECT entry_date, entry_type, category, title, amount, status, notes
                FROM finance_transactions
                ORDER BY entry_date DESC, id DESC
            """,
            "HR": """
                SELECT employee_code, full_name, email, phone, department,
                       designation, role_name, employment_type, status,
                       hire_date, reporting_manager
                FROM employees
                ORDER BY department, full_name
            """,
        }
        query = queries.get(report["category"])
        if not query:
            return jsonify({"ok": False, "error": "This report category is not supported for export."}), 400

        cursor.execute(query)
        rows = cursor.fetchall() or []
        columns = [column[0] for column in cursor.description]
        buffer = io.StringIO(newline="")
        writer = csv.writer(buffer, lineterminator="\r\n")
        writer.writerow(columns)
        for row in rows:
            safe_values = []
            for column in columns:
                value = row.get(column)
                if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@", "\t", "\r")):
                    value = "'" + value
                safe_values.append(value)
            writer.writerow(safe_values)

        cursor.execute(
            "UPDATE reports_analytics SET downloads_count = downloads_count + 1 WHERE id = %s",
            (rec_id,),
        )
        _write_audit(
            cursor,
            session.get("user_id"),
            "EXPORT_REPORT",
            rec_id,
            f"Exported {report['category']} report '{report['report_code']}' as CSV ({len(rows)} rows).",
            module_name="Reports & Analytics",
        )
        conn.commit()

        safe_code = re.sub(r"[^A-Za-z0-9_-]+", "-", str(report["report_code"])).strip("-") or f"report-{rec_id}"
        response = Response("\\ufeff" + buffer.getvalue(), mimetype="text/csv; charset=utf-8")
        response.headers["Content-Disposition"] = f'attachment; filename="{safe_code}.csv"'
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Export-Row-Count"] = str(len(rows))
        return response
    except Exception:
        current_app.logger.exception("Report CSV export failed.")
        if conn:
            conn.rollback()
        return jsonify({"ok": False, "error": "The report could not be exported. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()


@admin_bp.route("/api/reports-analytics/<int:rec_id>", methods=["DELETE"])
@login_required
@admin_action_required
def delete_report_analytics_api(rec_id):
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("DELETE FROM reports_analytics WHERE id=%s", (rec_id,))
        affected = cursor.rowcount
        conn.commit()
        if affected == 0:
            return jsonify({"ok": False, "error": "Report not found."}), 404
        try:
            log_audit_event(
                action="DELETE_REPORT",
                module_name="Reports & Analytics",
                target_record=str(rec_id),
                details=f"Deleted report id={rec_id}",
            )
        except Exception:
            current_app.logger.exception("Administrator route operation failed.")
            pass
        return jsonify({"ok": True})
    except Exception as exc:
        current_app.logger.exception("Administrator route operation failed.")
        if conn:
            try:
                conn.rollback()
            except Exception:
                current_app.logger.exception("Administrator route operation failed.")
                pass
        return jsonify({"ok": False, "error": "The operation could not be completed. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()
@admin_bp.route("/audit-logs", methods=["GET"])
@login_required
@admin_action_required
def audit_logs():
    q = (request.args.get("q") or "").strip()
    module_filter = (request.args.get("module") or "").strip()
    action_filter = (request.args.get("action") or "").strip()
    date_from = (request.args.get("date_from") or "").strip()
    date_to = (request.args.get("date_to") or "").strip()

    conn = None
    cursor = None
    logs_data = []
    modules_list = []
    actions_list = []
    db_connected = False
    stats = {
        "total_logs": "Unavailable",
        "today_logs": "Unavailable",
        "creates_count": "Unavailable",
        "updates_count": "Unavailable",
    }

    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        db_connected = True

        cursor.execute(
            """
            SELECT
                COUNT(*) AS total_logs,
                SUM(CASE WHEN DATE(created_at) = CURDATE() THEN 1 ELSE 0 END) AS today_logs,
                SUM(CASE WHEN LOWER(action) LIKE '%create%' OR LOWER(action) LIKE '%add%' OR LOWER(action) LIKE '%insert%' THEN 1 ELSE 0 END) AS creates_count,
                SUM(CASE WHEN LOWER(action) LIKE '%update%' OR LOWER(action) LIKE '%edit%' OR LOWER(action) LIKE '%delete%' THEN 1 ELSE 0 END) AS updates_count
            FROM audit_logs
            """
        )
        raw_stats = cursor.fetchone() or {}
        stats = {
            "total_logs": int(raw_stats.get("total_logs") or 0),
            "today_logs": int(raw_stats.get("today_logs") or 0),
            "creates_count": int(raw_stats.get("creates_count") or 0),
            "updates_count": int(raw_stats.get("updates_count") or 0),
        }

        cursor.execute("SELECT DISTINCT module_name FROM audit_logs WHERE module_name IS NOT NULL AND module_name <> '' ORDER BY module_name ASC")
        modules_list = [r["module_name"] for r in (cursor.fetchall() or [])]

        cursor.execute("SELECT DISTINCT action FROM audit_logs WHERE action IS NOT NULL AND action <> '' ORDER BY action ASC")
        actions_list = [r["action"] for r in (cursor.fetchall() or [])]

        sql = """
            SELECT
                al.id,
                COALESCE(u.email, CONCAT('User #', al.actor_user_id), 'System') AS username,
                al.module_name,
                al.action,
                al.target_record,
                al.details AS description,
                al.ip_address,
                al.created_at
            FROM audit_logs AS al
            LEFT JOIN users AS u ON u.id = al.actor_user_id
            WHERE 1=1
        """
        params = []
        if module_filter:
            sql += " AND al.module_name = %s"
            params.append(module_filter)
        if action_filter:
            sql += " AND al.action = %s"
            params.append(action_filter)
        if date_from:
            sql += " AND DATE(al.created_at) >= %s"
            params.append(date_from)
        if date_to:
            sql += " AND DATE(al.created_at) <= %s"
            params.append(date_to)
        if q:
            like = f"%{q}%"
            sql += " AND (u.email LIKE %s OR CAST(al.actor_user_id AS CHAR) LIKE %s OR al.module_name LIKE %s OR al.action LIKE %s OR al.details LIKE %s OR al.target_record LIKE %s)"
            params.extend([like, like, like, like, like, like])
        sql += " ORDER BY al.created_at DESC, al.id DESC LIMIT 300"

        cursor.execute(sql, tuple(params))
        logs_data = cursor.fetchall() or []
    except Exception as exc:
        current_app.logger.exception("Administrator route operation failed.")
        flash("Unable to load audit logs. Please try again.", "danger")
        logs_data = []
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()

    company = get_company_settings()
    return render_template(
        "admin/audit_logs.html",
        company=company,
        logs_data=logs_data,
        modules_list=modules_list,
        actions_list=actions_list,
        stats=stats,
        db_connected=db_connected,
        filters={
            "q": q,
            "module": module_filter,
            "action": action_filter,
            "date_from": date_from,
            "date_to": date_to,
        },
    )


@admin_bp.route("/api/audit-logs", methods=["POST"])
@login_required
@admin_action_required
def create_audit_log_api():
    return jsonify({
        "ok": False,
        "error": "Audit entries are generated automatically by audited system actions. Manual entries are disabled.",
    }), 405


@admin_bp.route("/api/audit-logs/<int:rec_id>", methods=["DELETE"])
@login_required
@admin_action_required
def delete_audit_log_api(rec_id):
    return jsonify({
        "ok": False,
        "error": "Audit history is immutable and cannot be deleted through the application.",
    }), 405


@admin_bp.route("/security-access", methods=["GET"])
@login_required
@admin_action_required
def security_access():
    q = (request.args.get("q") or "").strip()
    event_type = (request.args.get("event_type") or "").strip()
    status = (request.args.get("status") or "").strip()

    conn = None
    cursor = None
    events_data = []
    db_connected = False
    stats = {
        "active_sessions": "Unavailable",
        "failed_logins": "Unavailable",
        "suspicious_activity": "Unavailable",
        "monitoring_events": "Unavailable",
    }

    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        db_connected = True

        cursor.execute(
            """
            SELECT
                SUM(CASE WHEN event_type = 'Active Session' AND status <> 'Resolved' THEN 1 ELSE 0 END) AS active_sessions,
                SUM(CASE WHEN event_type = 'Failed Login' AND status IN ('Open', 'Monitoring') THEN 1 ELSE 0 END) AS failed_logins,
                SUM(CASE WHEN event_type = 'Suspicious Activity' AND status IN ('Open', 'Monitoring') THEN 1 ELSE 0 END) AS suspicious_activity,
                SUM(CASE WHEN status = 'Monitoring' THEN 1 ELSE 0 END) AS monitoring_events
            FROM security_monitoring_events
            """
        )
        raw_stats = cursor.fetchone() or {}
        stats = {
            "active_sessions": int(raw_stats.get("active_sessions") or 0),
            "failed_logins": int(raw_stats.get("failed_logins") or 0),
            "suspicious_activity": int(raw_stats.get("suspicious_activity") or 0),
            "monitoring_events": int(raw_stats.get("monitoring_events") or 0),
        }

        sql = """
            SELECT id, event_code, event_type, username, ip_address,
                   description, severity, status, event_time
            FROM security_monitoring_events
            WHERE 1=1
        """
        params = []
        if event_type in {"Active Session", "Failed Login", "Suspicious Activity", "Blocked IP"}:
            sql += " AND event_type = %s"
            params.append(event_type)
        if status in {"Open", "Monitoring", "Blocked", "Resolved"}:
            sql += " AND status = %s"
            params.append(status)
        if q:
            like = f"%{q}%"
            sql += " AND (event_code LIKE %s OR username LIKE %s OR ip_address LIKE %s OR description LIKE %s)"
            params.extend([like, like, like, like])
        sql += " ORDER BY event_time DESC, id DESC LIMIT 200"

        cursor.execute(sql, tuple(params))
        events_data = cursor.fetchall() or []
    except Exception as exc:
        current_app.logger.exception("Administrator route operation failed.")
        flash("Unable to load security and access monitoring. Please try again.", "danger")
        events_data = []
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()

    company = get_company_settings()
    return render_template(
        "admin/security_access.html",
        company=company,
        events_data=events_data,
        stats=stats,
        db_connected=db_connected,
        filters={"q": q, "event_type": event_type, "status": status},
    )

@admin_bp.route("/api/security-access", methods=["POST"])
@login_required
@admin_action_required
def save_security_event_api():
    data = request.get_json(silent=True) or {}
    rec_id = data.get("id")
    event_code = " ".join((data.get("event_code") or "").strip().upper().split())
    event_type = (data.get("event_type") or "Failed Login").strip()
    username = (data.get("username") or "system").strip() or "system"
    ip_address = (data.get("ip_address") or "").strip()
    description = (data.get("description") or "").strip()
    severity = (data.get("severity") or "Medium").strip()
    status = (data.get("status") or "Open").strip()
    event_time = (data.get("event_time") or "").strip().replace("T", " ")

    if event_type not in {"Active Session", "Failed Login", "Suspicious Activity", "Blocked IP"}:
        event_type = "Failed Login"
    if severity not in {"Low", "Medium", "High", "Critical"}:
        severity = "Medium"
    if status not in {"Open", "Monitoring", "Resolved"}:
        return jsonify({"ok": False, "error": "Select a valid event status."}), 400
    if not event_code or not ip_address or not description:
        return jsonify({"ok": False, "error": "Event code, IP address, and description are required."}), 400

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        if rec_id:
            if event_time:
                cursor.execute(
                    """
                    UPDATE security_monitoring_events
                    SET event_code=%s, event_type=%s, username=%s, ip_address=%s,
                        description=%s, severity=%s, status=%s, event_time=%s
                    WHERE id=%s
                    """,
                    (event_code, event_type, username, ip_address, description, severity, status, event_time, int(rec_id)),
                )
            else:
                cursor.execute(
                    """
                    UPDATE security_monitoring_events
                    SET event_code=%s, event_type=%s, username=%s, ip_address=%s,
                        description=%s, severity=%s, status=%s
                    WHERE id=%s
                    """,
                    (event_code, event_type, username, ip_address, description, severity, status, int(rec_id)),
                )
            action = "UPDATE_SECURITY_EVENT"
        else:
            if event_time:
                cursor.execute(
                    """
                    INSERT INTO security_monitoring_events
                        (event_code, event_type, username, ip_address, description, severity, status, event_time)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (event_code, event_type, username, ip_address, description, severity, status, event_time),
                )
            else:
                cursor.execute(
                    """
                    INSERT INTO security_monitoring_events
                        (event_code, event_type, username, ip_address, description, severity, status)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (event_code, event_type, username, ip_address, description, severity, status),
                )
            rec_id = cursor.lastrowid
            action = "CREATE_SECURITY_EVENT"
        conn.commit()
        try:
            log_audit_event(
                action=action,
                module_name="Security & Access Monitoring",
                target_record=str(rec_id),
                details=f"{event_code} ({event_type}, {ip_address}, {status})",
            )
        except Exception:
            current_app.logger.exception("Administrator route operation failed.")
            pass
        return jsonify({"ok": True, "id": rec_id})
    except Exception as exc:
        current_app.logger.exception("Administrator route operation failed.")
        if conn:
            try:
                conn.rollback()
            except Exception:
                current_app.logger.exception("Administrator route operation failed.")
                pass
        if "Duplicate entry" in str(exc) or getattr(exc, "errno", None) == 1062:
            return jsonify({"ok": False, "error": "Event code already exists."}), 409
        return jsonify({"ok": False, "error": "The operation could not be completed. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()


@admin_bp.route("/api/security-access/<int:rec_id>/flag", methods=["POST"])
@login_required
@admin_action_required
def flag_security_event_api(rec_id):
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            """
            UPDATE security_monitoring_events
            SET status = 'Monitoring'
            WHERE id = %s
            """,
            (rec_id,),
        )
        affected = cursor.rowcount
        conn.commit()
        if affected == 0:
            return jsonify({"ok": False, "error": "Security event not found."}), 404
        try:
            log_audit_event(
                action="FLAG_SECURITY_EVENT",
                module_name="Security & Access Monitoring",
                target_record=str(rec_id),
                details=f"Marked security event id={rec_id} for monitoring. No firewall or network access rule was changed.",
            )
        except Exception:
            current_app.logger.exception("Administrator route operation failed.")
            pass
        return jsonify({"ok": True, "network_enforced": False, "status": "Monitoring"})
    except Exception as exc:
        current_app.logger.exception("Administrator route operation failed.")
        if conn:
            try:
                conn.rollback()
            except Exception:
                current_app.logger.exception("Administrator route operation failed.")
                pass
        return jsonify({"ok": False, "error": "The operation could not be completed. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()


@admin_bp.route("/api/security-access/<int:rec_id>", methods=["DELETE"])
@login_required
@admin_action_required
def delete_security_event_api(rec_id):
    return jsonify({
        "ok": False,
        "error": "Security event history is retained for investigation and cannot be deleted here.",
    }), 405


@admin_bp.route("/backup-restore", methods=["GET"])
@login_required
@admin_action_required
def backup_restore():
    q = (request.args.get("q") or "").strip()
    status = (request.args.get("status") or "").strip()

    conn = None
    cursor = None
    backups_data = []
    latest_backup = None
    db_connected = False
    stats = {
        "total_backups": "Unavailable",
        "successful_count": "Unavailable",
        "restored_count": "Unavailable",
        "total_size_mb": "Unavailable",
    }

    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        db_connected = True

        cursor.execute(
            """
            SELECT
                COUNT(*) AS total_backups,
                SUM(CASE WHEN status = 'Successful' THEN 1 ELSE 0 END) AS successful_count,
                SUM(CASE WHEN status = 'Restored' THEN 1 ELSE 0 END) AS restored_count,
                COALESCE(SUM(file_size_mb), 0) AS total_size_mb
            FROM backup_restore_logs
            """
        )
        raw_stats = cursor.fetchone() or {}
        stats = {
            "total_backups": int(raw_stats.get("total_backups") or 0),
            "successful_count": int(raw_stats.get("successful_count") or 0),
            "restored_count": int(raw_stats.get("restored_count") or 0),
            "total_size_mb": round(float(raw_stats.get("total_size_mb") or 0), 2),
        }

        cursor.execute(
            """
            SELECT id, backup_code, backup_type, file_name, file_size_mb,
                   storage_target, status, notes, created_by, created_at, restored_at
            FROM backup_restore_logs
            ORDER BY created_at DESC, id DESC
            LIMIT 1
            """
        )
        latest_backup = cursor.fetchone()

        sql = """
            SELECT id, backup_code, backup_type, file_name, file_size_mb,
                   storage_target, status, notes, created_by, created_at, restored_at
            FROM backup_restore_logs
            WHERE 1=1
        """
        params = []
        if status in {"Successful", "Restored", "Failed", "In Progress"}:
            sql += " AND status = %s"
            params.append(status)
        if q:
            like = f"%{q}%"
            sql += " AND (backup_code LIKE %s OR file_name LIKE %s OR storage_target LIKE %s OR notes LIKE %s)"
            params.extend([like, like, like, like])
        sql += " ORDER BY created_at DESC, id DESC LIMIT 100"

        cursor.execute(sql, tuple(params))
        backups_data = cursor.fetchall() or []
    except Exception as exc:
        current_app.logger.exception("Administrator route operation failed.")
        flash("Unable to load backup metadata. Please try again.", "danger")
        backups_data = []
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()

    company = get_company_settings()
    return render_template(
        "admin/backup_restore.html",
        company=company,
        latest_backup=latest_backup,
        backups_data=backups_data,
        stats=stats,
        db_connected=db_connected,
        filters={"q": q, "status": status},
    )

@admin_bp.route("/api/backup-restore/create", methods=["POST"])
@login_required
@admin_action_required
def create_backup_api():
    """Do not misrepresent a metadata record as an actual database backup."""
    return jsonify({
        "ok": False,
        "error": "Backup creation is disabled until an external backup provider is configured.",
    }), 501

@admin_bp.route("/api/backup-restore/restore", methods=["POST"])
@login_required
@admin_action_required
def restore_backup_api():
    """Do not misrepresent a status change as a database restore."""
    return jsonify({
        "ok": False,
        "error": "Backup restore is disabled until a tested external backup provider is configured.",
    }), 501

@admin_bp.route("/api/backup-restore/<int:rec_id>", methods=["DELETE"])
@login_required
@admin_action_required
def delete_backup_api(rec_id):
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("DELETE FROM backup_restore_logs WHERE id=%s", (rec_id,))
        affected = cursor.rowcount
        conn.commit()
        if affected == 0:
            return jsonify({"ok": False, "error": "Backup record not found."}), 404
        try:
            log_audit_event(
                action="DELETE_BACKUP",
                module_name="Backup & Restore",
                target_record=str(rec_id),
                details=f"Deleted backup record id={rec_id}",
            )
        except Exception:
            current_app.logger.exception("Administrator route operation failed.")
            pass
        return jsonify({"ok": True})
    except Exception as exc:
        current_app.logger.exception("Administrator route operation failed.")
        if conn:
            try:
                conn.rollback()
            except Exception:
                current_app.logger.exception("Administrator route operation failed.")
                pass
        return jsonify({"ok": False, "error": "The operation could not be completed. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()
@admin_bp.route("/system-settings", methods=["GET"])
@login_required
@admin_action_required
def system_settings():
    active_tab = (request.args.get("tab") or "General").strip()
    if active_tab not in {"General", "Security", "Notifications", "Integrations", "Appearance"}:
        active_tab = "General"

    conn = None
    cursor = None
    db_connected = False
    settings_by_cat = {
        "General": {},
        "Security": {},
        "Notifications": {},
        "Integrations": {},
        "Appearance": {},
    }
    stats = {
        "total_keys": "Unavailable",
        "categories_count": "Unavailable",
        "last_updated": "Unavailable",
        "active_tab_count": "Unavailable",
    }

    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        db_connected = True

        cursor.execute(
            """
            SELECT setting_key, category, setting_label, setting_value, updated_at
            FROM system_settings
            ORDER BY id ASC
            """
        )
        rows = cursor.fetchall() or []
        latest_ts = None
        for r in rows:
            cat = r.get("category") if r.get("category") in settings_by_cat else "General"
            settings_by_cat[cat][r["setting_key"]] = r.get("setting_value") or ""
            if r.get("updated_at") and (latest_ts is None or r["updated_at"] > latest_ts):
                latest_ts = r["updated_at"]

        stats = {
            "total_keys": len(rows),
            "categories_count": 5,
            "last_updated": str(latest_ts)[:16] if latest_ts else "Never",
            "active_tab_count": len(settings_by_cat.get(active_tab, {})),
        }
    except Exception as exc:
        current_app.logger.exception("Administrator route operation failed.")
        flash("Unable to load system settings. Please try again.", "danger")
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()

    company = get_company_settings()
    return render_template(
        "admin/system_settings.html",
        company=company,
        active_tab=active_tab,
        settings_by_cat=settings_by_cat,
        stats=stats,
        db_connected=db_connected,
    )


@admin_bp.route("/api/system-settings", methods=["POST"])
@login_required
@admin_action_required
def save_system_settings_api():
    data = request.get_json(silent=True) or {}
    category = (data.get("category") or "General").strip()
    items = data.get("settings") or {}

    if category not in {"General", "Security", "Notifications", "Integrations", "Appearance"}:
        return jsonify({"ok": False, "error": "Invalid settings category."}), 400
    if not isinstance(items, dict) or not items:
        return jsonify({"ok": False, "error": "No settings provided."}), 400

    updated_by = (session.get("username") or session.get("full_name") or "admin").strip()
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        saved_count = 0
        for key, val in items.items():
            clean_key = " ".join(str(key or "").strip().split())
            if not clean_key:
                continue
            clean_val = str(val if val is not None else "").strip()
            label = clean_key.replace("_", " ").title()
            cursor.execute(
                """
                INSERT INTO system_settings (setting_key, category, setting_label, setting_value, updated_by)
                VALUES (%s, %s, %s, %s, %s)
                ON DUPLICATE KEY UPDATE
                    category = VALUES(category),
                    setting_value = VALUES(setting_value),
                    updated_by = VALUES(updated_by)
                """,
                (clean_key, category, label, clean_val, updated_by),
            )
            saved_count += 1
        conn.commit()
        try:
            log_audit_event(
                action="UPDATE_SYSTEM_SETTINGS",
                module_name="System Settings",
                target_record=category,
                details=f"Saved {saved_count} setting(s) in {category}",
            )
        except Exception:
            current_app.logger.exception("Administrator route operation failed.")
            pass
        return jsonify({"ok": True, "saved": saved_count})
    except Exception as exc:
        current_app.logger.exception("Administrator route operation failed.")
        if conn:
            try:
                conn.rollback()
            except Exception:
                current_app.logger.exception("Administrator route operation failed.")
                pass
        return jsonify({"ok": False, "error": "The operation could not be completed. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()
