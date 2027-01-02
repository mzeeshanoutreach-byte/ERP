import hashlib
import os
from datetime import datetime, timedelta
import smtplib
from email.message import EmailMessage
from functools import wraps
from flask import Blueprint, render_template, request, redirect, url_for, session, flash, jsonify, current_app
from werkzeug.security import check_password_hash, generate_password_hash
from db import get_db_connection
from utils.auth_helpers import login_required, get_company_settings
from utils.dashboard_metrics import build_admin_dashboard_payload

try:
    from utils.auth_helpers import count_active_system_admins, can_modify_system_admin
except ImportError:
    count_active_system_admins = None
    can_modify_system_admin = None

auth_bp = Blueprint("auth", __name__)

SYSTEM_ADMIN_ROLE = "System Administrator"
ADMIN_ROLES = ("Admin", "System Administrator")
OPS_ROLES = (
    "Project Manager",
    "Operations Manager",
    "Site Engineer",
    "Planning Engineer",
    "Procurement Officer",
    "Store Officer",
)
MAX_FAILED_LOGIN_ATTEMPTS = 5
LOCK_DURATION_MINUTES = 30
DUMMY_PASSWORD_HASH = generate_password_hash("constant-time-invalid-account-password")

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


def _is_admin_role(role_name):
    return (role_name or "").strip().lower() in {r.lower() for r in ADMIN_ROLES}


def _is_ops_role(role_name):
    return (role_name or "").strip().lower() in {r.lower() for r in OPS_ROLES}


def _safe_audit_log(cursor, actor_id, action, entity_type, entity_id, details):
    if not cursor:
        return
    try:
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
                entity_type,
                str(entity_id or ""),
                details,
                request.remote_addr or "",
            ),
        )
    except Exception:
        pass


def _record_standalone_audit(actor_id, action, entity_type, entity_id, details):
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        _safe_audit_log(cursor, actor_id, action, entity_type, entity_id, details)
        conn.commit()
    except Exception:
        pass
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()


def _safe_table_count(cursor, table_name, where_sql="", params=()):
    try:
        sql = f"SELECT COUNT(*) AS cnt FROM {table_name}"
        if where_sql:
            sql += f" WHERE {where_sql}"
        cursor.execute(sql, params)
        row = cursor.fetchone() or {}
        return int(row.get("cnt", 0) if isinstance(row, dict) else row[0])
    except Exception:
        return None


def _fallback_can_modify_admin(cursor, target_user, new_role=None, new_active=None):
    current_role = (target_user.get("role") or "").strip().lower()
    is_active_admin = bool(target_user.get("is_active")) and current_role == SYSTEM_ADMIN_ROLE.lower()
    if not is_active_admin:
        return True, ""

    demoting = new_role is not None and new_role.strip().lower() != SYSTEM_ADMIN_ROLE.lower()
    deactivating = new_active is not None and int(new_active) == 0
    if not (demoting or deactivating):
        return True, ""

    cursor.execute(
        """
        SELECT COUNT(*) AS cnt
        FROM users
        WHERE is_active = 1 AND LOWER(TRIM(role)) = %s
        """,
        (SYSTEM_ADMIN_ROLE.lower(),),
    )
    row = cursor.fetchone() or {}
    active_count = int(row.get("cnt", 0) if isinstance(row, dict) else row[0])
    if active_count <= 1:
        return False, "You cannot deactivate or demote the last active System Administrator."
    return True, ""


def _wants_json_response():
    return (
        request.is_json
        or request.path.startswith(("/api/", "/admin/api/"))
        or "application/json" in (request.headers.get("Accept") or "").lower()
    )


def roles_required(*allowed_roles):
    normalized_roles = {r.strip().lower() for r in allowed_roles if r}

    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if "user_id" not in session:
                if _wants_json_response():
                    return jsonify({"ok": False, "message": "Authentication required."}), 401
                flash("Please log in to continue.")
                return redirect(url_for("auth.login"))

            current_role = (session.get("role") or "").strip().lower()
            if current_role not in normalized_roles:
                if _wants_json_response():
                    return jsonify({"ok": False, "message": "Access denied for your role."}), 403
                flash("You do not have permission to access this page.")
                if _is_ops_role(session.get("role")):
                    return redirect(url_for("ops_overview.operational_overview"))
                return redirect(url_for("auth.dashboard"))

            return f(*args, **kwargs)

        return decorated_function

    return decorator


@auth_bp.route("/password-reset-requests", methods=["POST"])
def create_password_reset_request():
    """Queue a reset request for administrator review without revealing account existence."""
    data = request.get_json(silent=True) or request.form
    email = (data.get("email") or "").strip().lower()
    reason = " ".join((data.get("reason") or "Forgot password").strip().split())[:255]
    if not email or "@" not in email:
        return jsonify({"ok": False, "message": "Enter a valid email address."}), 400

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            "SELECT id FROM users WHERE LOWER(email) = %s AND is_active = 1 LIMIT 1",
            (email,),
        )
        account = cursor.fetchone()
        if account:
            cursor.execute(
                """SELECT id FROM password_reset_requests
                   WHERE user_id = %s AND status = 'pending'
                   ORDER BY id DESC LIMIT 1""",
                (account["id"],),
            )
            if not cursor.fetchone():
                cursor.execute(
                    """INSERT INTO password_reset_requests (user_id, email, reason, status)
                       VALUES (%s, %s, %s, 'pending')""",
                    (account["id"], email, reason or "Forgot password"),
                )
            conn.commit()
        # Same response for known and unknown addresses to reduce account enumeration.
        return jsonify({
            "ok": True,
            "message": "If an active account matches that address, the reset request has been queued for administrator review.",
        })
    except Exception:
        if conn:
            conn.rollback()
        return jsonify({"ok": False, "message": "The request could not be processed. Try again later."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()


@auth_bp.route("/admin/password-reset-requests/<int:req_id>/approve", methods=["POST"])
@login_required
@roles_required(*ADMIN_ROLES)
def approve_password_reset_request(req_id):
    """Approve a pending request and issue a single-use password setup link."""
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            "SELECT id, user_id, email, status FROM password_reset_requests WHERE id = %s FOR UPDATE",
            (req_id,),
        )
        record = cursor.fetchone()
        if not record:
            return jsonify({"ok": False, "message": "Reset request not found."}), 404
        if record["status"] != "pending":
            return jsonify({"ok": False, "message": "This request is no longer pending."}), 409

        raw_token, expires_at = _issue_password_setup_token(
            cursor, record["user_id"], session.get("user_id"), hours=24
        )
        cursor.execute(
            """UPDATE password_reset_requests
               SET status = 'approved', approved_at = NOW(), approved_by = %s, expires_at = %s
               WHERE id = %s""",
            (session.get("user_id"), expires_at, req_id),
        )
        cursor.execute(
            "UPDATE users SET must_set_password = 1, session_version = session_version + 1 WHERE id = %s",
            (record["user_id"],),
        )
        _safe_audit_log(
            cursor, session.get("user_id"), "PASSWORD_RESET_APPROVED", "user",
            record["user_id"], f"Approved password reset request #{req_id} for {record['email']}",
        )
        conn.commit()
        setup_url = url_for("auth.set_password_with_token", token=raw_token, _external=True)
        return jsonify({
            "ok": True,
            "message": "Request approved. Share this one-time link with the account holder through a trusted channel.",
            "setup_url": setup_url,
            "expires_at": expires_at.isoformat(),
        })
    except Exception:
        if conn:
            conn.rollback()
        return jsonify({"ok": False, "message": "The request could not be approved. Check server logs."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()


def _send_verification_email(to_email, code, company_name):
    smtp_host = os.environ.get("MAIL_SERVER") or os.environ.get("SMTP_HOST")
    smtp_port = int(os.environ.get("MAIL_PORT") or os.environ.get("SMTP_PORT") or 587)
    smtp_user = os.environ.get("MAIL_USERNAME") or os.environ.get("SMTP_USER")
    smtp_pass = os.environ.get("MAIL_PASSWORD") or os.environ.get("SMTP_PASSWORD")
    sender = os.environ.get("MAIL_DEFAULT_SENDER") or smtp_user

    if not smtp_host or not smtp_user or not smtp_pass:
        return False

    msg = EmailMessage()
    msg["Subject"] = f"{company_name} - Password Reset Verification Code"
    msg["From"] = sender
    msg["To"] = to_email
    msg.set_content(
        f"Your password reset verification code for {company_name} is: {code}\n"
        f"Enter this code to set your new password."
    )

    with smtplib.SMTP(smtp_host, smtp_port, timeout=10) as server:
        server.starttls()
        server.login(smtp_user, smtp_pass)
        server.send_message(msg)

    return True


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    company = get_company_settings()
    if "user_id" in session:
        if _is_ops_role(session.get("role")):
            return redirect(url_for("ops_overview.operational_overview"))
        return redirect(url_for("auth.dashboard"))

    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        if not email or not password:
            flash("Please enter both email and password.")
            return render_template("login.html", company=company)

        conn = None
        cursor = None
        try:
            conn = get_db_connection()
            cursor = conn.cursor(dictionary=True)
            cursor.execute(
                """
                SELECT id, full_name, email, password_hash, role, is_active,
                       account_status, failed_login_attempts, locked_until, must_set_password,
                       session_version
                FROM users
                WHERE email = %s
                FOR UPDATE
                """,
                (email,),
            )
            user = cursor.fetchone()

            if not user:
                check_password_hash(DUMMY_PASSWORD_HASH, password)
                flash("Unable to sign in with those credentials or the account is temporarily unavailable.")
                return render_template("login.html", company=company)

            now = datetime.now()
            account_status = (user.get("account_status") or "").strip()
            locked_until = user.get("locked_until")

            if account_status == "Locked" and (locked_until is None or now < locked_until):
                flash("Unable to sign in with those credentials or the account is temporarily unavailable.")
                return render_template("login.html", company=company)

            if not user.get("is_active") or account_status in ("Inactive", "Disabled"):
                flash("Unable to sign in with those credentials or the account is temporarily unavailable.")
                return render_template("login.html", company=company)

            if not check_password_hash(user["password_hash"], password):
                attempts = int(user.get("failed_login_attempts") or 0) + 1
                if attempts >= MAX_FAILED_LOGIN_ATTEMPTS:
                    lock_until = now + timedelta(minutes=LOCK_DURATION_MINUTES)
                    cursor.execute(
                        """
                        UPDATE users
                        SET failed_login_attempts = %s,
                            locked_until = %s,
                            account_status = 'Locked',
                            session_version = session_version + 1
                        WHERE id = %s
                        """,
                        (attempts, lock_until, user["id"]),
                    )
                    _safe_audit_log(
                        cursor,
                        user["id"],
                        "ACCOUNT_LOCKED",
                        "user",
                        user["id"],
                        f"Locked after {attempts} failed login attempts",
                    )
                    conn.commit()
                    flash("Too many failed attempts. Account locked for 30 minutes.")
                else:
                    cursor.execute(
                        """
                        UPDATE users
                        SET failed_login_attempts = %s
                        WHERE id = %s
                        """,
                        (attempts, user["id"]),
                    )
                    conn.commit()
                    flash("Unable to sign in with those credentials or the account is temporarily unavailable.")
                return render_template("login.html", company=company)

            cursor.execute(
                """
                UPDATE users
                SET failed_login_attempts = 0,
                    locked_until = NULL,
                    account_status = COALESCE(NULLIF(account_status, 'Locked'), 'Active'),
                    last_login_at = %s
                WHERE id = %s
                """,
                (now, user["id"]),
            )

            # Rotate the signed session payload at login and expose the email as
            # the stable username used by project-assignment checks.
            session.clear()
            session["user_id"] = user["id"]
            session["full_name"] = user["full_name"]
            session["email"] = user["email"]
            session["username"] = user["email"]
            session["role"] = user["role"]
            session["session_version"] = int(user.get("session_version") or 0)

            if request.form.get("remember_me"):
                session.permanent = True

            _safe_audit_log(
                cursor,
                user["id"],
                "LOGIN",
                "user",
                user["id"],
                f"User {user['email']} logged in ({user['role']})",
            )
            conn.commit()

            if _is_ops_role(user["role"]):
                return redirect(url_for("ops_overview.operational_overview"))
            return redirect(url_for("auth.dashboard"))

        except Exception:
            current_app.logger.exception("Login request failed.")
            flash("Unable to sign in at this time. Please try again.")
            return render_template("login.html", company=company)

        finally:
            if cursor:
                cursor.close()
            if conn and conn.is_connected():
                conn.close()

    return render_template("login.html", company=company)


@auth_bp.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    user_id = session.get("user_id")
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)

        if request.method == "POST":
            full_name = (request.form.get("full_name") or "").strip()
            phone = (request.form.get("phone") or "").strip()
            emergency_contact = (request.form.get("emergency_contact") or "").strip()
            address = (request.form.get("address") or "").strip()

            if not full_name or not phone or not emergency_contact:
                flash("Full name, phone number, and emergency contact are required.")
                return redirect(url_for("auth.profile"))

            try:
                cursor.execute(
                    """
                    UPDATE users
                    SET full_name = %s,
                        phone = %s,
                        emergency_contact = %s,
                        address = %s,
                        profile_completed_at = COALESCE(profile_completed_at, %s)
                    WHERE id = %s
                    """,
                    (full_name, phone, emergency_contact, address, datetime.now(), user_id),
                )
            except Exception:
                cursor.execute(
                    "UPDATE users SET full_name = %s WHERE id = %s",
                    (full_name, user_id),
                )

            _safe_audit_log(
                cursor,
                user_id,
                "PROFILE_COMPLETED",
                "user",
                user_id,
                "User completed/updated self-service profile",
            )
            conn.commit()
            session["full_name"] = full_name
            flash("Profile saved successfully.")
            return redirect(url_for("auth.profile"))

        try:
            cursor.execute(
                """
                SELECT id, full_name, email, role, is_active, phone, emergency_contact, address, profile_completed_at
                FROM users
                WHERE id = %s
                """,
                (user_id,),
            )
        except Exception:
            cursor.execute(
                "SELECT id, full_name, email, role, is_active FROM users WHERE id = %s",
                (user_id,),
            )
        user = cursor.fetchone()
        if not user:
            session.clear()
            return redirect(url_for("auth.login"))

        company = get_company_settings()
        return render_template("profile.html", company=company, user=user)

    except Exception as err:
        current_app.logger.exception("Authentication or user-administration operation failed.")
        flash("The operation could not be completed. Please try again.")
        return redirect(url_for("auth.dashboard"))

    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()


@auth_bp.route("/change-password", methods=["GET", "POST"])
@login_required
def change_password():
    company = get_company_settings()
    if request.method == "POST":
        current_password = request.form.get("current_password", "")
        new_password = request.form.get("new_password", "")
        confirm_password = request.form.get("confirm_password", "")
        if len(new_password) < 12:
            flash("Use a password with at least 12 characters.", "danger")
            return render_template("change_password.html", company=company)
        if new_password != confirm_password:
            flash("The new passwords do not match.", "danger")
            return render_template("change_password.html", company=company)

        conn = None
        cursor = None
        try:
            conn = get_db_connection()
            cursor = conn.cursor(dictionary=True)
            cursor.execute(
                "SELECT password_hash FROM users WHERE id = %s LIMIT 1",
                (session.get("user_id"),),
            )
            account = cursor.fetchone()
            if not account or not check_password_hash(account["password_hash"], current_password):
                flash("Current password is incorrect.", "danger")
                return render_template("change_password.html", company=company)

            cursor.execute(
                """
                UPDATE users
                SET password_hash = %s, must_change_password = 0, must_set_password = 0,
                    session_version = session_version + 1
                WHERE id = %s
                """,
                (generate_password_hash(new_password), session.get("user_id")),
            )
            _safe_audit_log(
                cursor,
                session.get("user_id"),
                "PASSWORD_CHANGED",
                "user",
                session.get("user_id"),
                "User changed their password.",
            )
            conn.commit()
            session["session_version"] = int(session.get("session_version") or 0) + 1
            flash("Your password has been updated.", "success")
            return redirect(url_for("auth.dashboard"))
        except Exception:
            if conn:
                conn.rollback()
            flash("Unable to update your password. Please try again or contact an administrator.", "danger")
            return render_template("change_password.html", company=company)
        finally:
            if cursor:
                cursor.close()
            if conn and conn.is_connected():
                conn.close()

    return render_template("change_password.html", company=company)


@auth_bp.route("/set-password/<token>", methods=["GET", "POST"])
def set_password_with_token(token):
    company = get_company_settings()
    token_hash = hashlib.sha256((token or "").encode("utf-8")).hexdigest()

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            """
            SELECT pst.id, pst.user_id, pst.expires_at, pst.used_at,
                   u.email, u.full_name, u.is_active, u.account_status
            FROM password_setup_tokens pst
            JOIN users u ON u.id = pst.user_id
            WHERE pst.token_hash = %s
            ORDER BY pst.id DESC
            LIMIT 1
            FOR UPDATE
            """,
            (token_hash,),
        )
        record = cursor.fetchone()

        if (
            not record
            or record.get("used_at") is not None
            or not record.get("is_active")
            or (record.get("account_status") or "").strip() in {"Inactive", "Disabled", "Locked"}
        ):
            flash("This password setup link is invalid or has already been used.")
            return redirect(url_for("auth.login"))

        if record.get("expires_at") and datetime.now() > record["expires_at"]:
            flash("This password setup link has expired. Ask an Administrator to resend an invite.")
            return redirect(url_for("auth.login"))

        if request.method == "POST":
            password = request.form.get("password") or ""
            confirm_password = request.form.get("confirm_password") or ""

            if len(password) < 12:
                flash("Password must be at least 12 characters long.")
                return render_template("set_password.html", company=company, user=record)

            if password != confirm_password:
                flash("Passwords do not match.")
                return render_template("set_password.html", company=company, user=record)

            now = datetime.now()
            cursor.execute(
                """
                UPDATE password_setup_tokens
                SET used_at = %s
                WHERE id = %s AND used_at IS NULL AND expires_at >= %s
                """,
                (now, record["id"], now),
            )
            if cursor.rowcount != 1:
                conn.rollback()
                flash("This password setup link is invalid or has expired.")
                return redirect(url_for("auth.login"))

            cursor.execute(
                """
                UPDATE users
                SET password_hash = %s,
                    must_set_password = 0,
                    must_change_password = 0,
                    session_version = session_version + 1
                WHERE id = %s AND is_active = 1
                """,
                (generate_password_hash(password), record["user_id"]),
            )
            if cursor.rowcount != 1:
                conn.rollback()
                flash("This account is no longer available. Contact an Administrator.")
                return redirect(url_for("auth.login"))
            _safe_audit_log(
                cursor,
                record["user_id"],
                "PASSWORD_SET",
                "user",
                record["user_id"],
                f"Password set via invite token for {record['email']}",
            )
            conn.commit()
            flash("Password set successfully. You can now sign in.")
            return redirect(url_for("auth.login"))

        return render_template("set_password.html", company=company, user=record)

    except Exception:
        current_app.logger.exception("Password setup link processing failed.")
        flash("Unable to process this setup link. Request a new link from an Administrator.")
        return redirect(url_for("auth.login"))

    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()


@auth_bp.route("/dashboard")
@login_required
def dashboard():
    role_name = " ".join(
        str(session.get("role") or "").lower().replace("_", " ").replace("-", " ").split()
    )

    # Each non-administrator role should land on a module it is authorized to
    # use, not an empty administrator dashboard with unavailable KPIs.
    if _is_ops_role(session.get("role")) or role_name == "managing director":
        return redirect(url_for("ops_overview.operational_overview"))

    role_home = {
        "finance officer": "admin.finance_management",
        "accounts officer": "admin.invoices_billing",
        "accountant": "admin.invoices_billing",
        "executive": "admin.reports_analytics",
        "hr/admin": "admin.user_management",
    }
    home_endpoint = role_home.get(role_name)
    if home_endpoint:
        return redirect(url_for(home_endpoint))

    company = get_company_settings()
    pending_requests = []
    recent_activities = []
    role_distribution = []
    system_alerts = []
    health = {
        "app_status": "Online",
        "db_connected": False,
        "db_latency_ms": None,
        "backup_status": "Not configured / unverified",
    }
    dash_payload = None
    merged_alerts = []
    query_failed = False
    security_summary = {
        "failed_logins": None,
        "lockouts": None,
        "pending_access_requests": 0,
        "recent_permission_changes": 0,
    }
    dashboard_stats = {
        "total_users": None,
        "active_users": None,
        "inactive_users": None,
        "pending_resets": 0,
        "roles_count": len(ALLOWED_ROLES),
        "employees_count": None,
        "active_employees": None,
        "inactive_employees": None,
        "linked_employees": None,
        "incomplete_employee_profiles": None,
        "departments_count": None,
        "clients_count": None,
        "consultants_count": None,
        "contractors_count": None,
        "projects_count": None,
        "contracts_count": None,
        "audit_logs_count": None,
    }
    try:
        users_module_url = url_for("admin.user_management")
    except Exception:
        users_module_url = url_for("admin.user_management")

    modules_summary = {
        "overview": {"status": "Live", "count": None, "url": url_for("auth.dashboard")},
        "users": {"status": "Live", "count": None, "url": users_module_url},
        "roles": {"status": "Setup", "count": len(ALLOWED_ROLES), "url": "/admin/roles"},
        "employees": {"status": "Live", "count": None, "url": url_for("admin.employees_management")},
        "departments": {"status": "Pending", "count": None, "url": "#module-departments"},
        "clients": {"status": "Pending", "count": None, "url": "#module-clients"},
        "contractors": {"status": "Pending", "count": None, "url": "#module-contractors"},
        "projects": {"status": "Pending", "count": None, "url": "#module-projects"},
        "reports": {"status": "Pending", "count": None, "url": "#module-reports"},
        "notifications": {"status": "Pending", "count": None, "url": "#module-notifications"},
        "audit": {"status": "Pending", "count": None, "url": "#module-audit"},
        "settings": {"status": "Pending", "count": None, "url": "#module-settings"},
    }

    if _is_admin_role(session.get("role")):
        conn = None
        cursor = None
        try:
            t0 = datetime.now()
            conn = get_db_connection()
            cursor = conn.cursor(dictionary=True)
            cursor.execute("SELECT 1 AS ok")
            cursor.fetchone()
            health["db_connected"] = True
            health["db_latency_ms"] = int((datetime.now() - t0).total_seconds() * 1000)

            cursor.execute(
                """
                SELECT r.id, r.user_id, r.email, r.reason, r.status, u.full_name
                FROM password_reset_requests r
                LEFT JOIN users u ON u.id = r.user_id
                WHERE r.status = 'pending'
                ORDER BY r.id DESC
                """
            )
            pending_requests = cursor.fetchall()

            total_users = _safe_table_count(cursor, "users")
            active_users = _safe_table_count(cursor, "users", "is_active = 1")
            inactive_users = (
                (total_users - active_users)
                if total_users is not None and active_users is not None
                else None
            )
            custom_roles_count = _safe_table_count(cursor, "roles")

            employees_count = _safe_table_count(cursor, "employees")
            active_employees = _safe_table_count(cursor, "employees", "status = 'Active'")
            inactive_employees = (
                (employees_count - active_employees)
                if employees_count is not None and active_employees is not None
                else None
            )
            linked_employees = _safe_table_count(cursor, "employees", "user_id IS NOT NULL")

            departments_count = _safe_table_count(cursor, "departments")
            clients_count = _safe_table_count(cursor, "clients_consultants", "type = 'Client'")
            consultants_count = _safe_table_count(cursor, "clients_consultants", "type = 'Consultant'")
            contractors_count = _safe_table_count(cursor, "contractors_suppliers", "type = 'Contractor'")
            projects_count = _safe_table_count(cursor, "ops_overview_projects")
            contracts_count = _safe_table_count(cursor, "ops_contracts")
            audit_logs_count = _safe_table_count(cursor, "audit_logs")

            try:
                cursor.execute(
                    """
                    SELECT COALESCE(NULLIF(TRIM(role), ''), 'Unassigned') AS role_label, COUNT(*) AS cnt
                    FROM users
                    GROUP BY role_label
                    ORDER BY cnt DESC
                    """
                )
                role_distribution = cursor.fetchall()
            except Exception:
                role_distribution = []

            if employees_count is not None:
                try:
                    cursor.execute(
                        """
                        SELECT COUNT(*) AS cnt
                        FROM employees
                        WHERE email IS NULL OR TRIM(email) = ''
                           OR phone IS NULL OR TRIM(phone) = ''
                           OR department IS NULL OR TRIM(department) = ''
                        """
                    )
                    row = cursor.fetchone() or {}
                    dashboard_stats["incomplete_employee_profiles"] = int(row.get("cnt") or 0)
                except Exception:
                    dashboard_stats["incomplete_employee_profiles"] = None

            try:
                cursor.execute(
                    """
                    SELECT id, actor_user_id AS user_id, action, module_name AS entity_type,
                           target_record AS entity_id, details
                    FROM audit_logs
                    ORDER BY id DESC
                    LIMIT 8
                    """
                )
                recent_activities = cursor.fetchall()
            except Exception:
                recent_activities = []

            try:
                cursor.execute(
                    """
                    SELECT COUNT(*) AS cnt
                    FROM audit_logs
                    WHERE UPPER(action) LIKE '%ROLE%' OR UPPER(action) LIKE '%PERMISSION%'
                    """
                )
                row = cursor.fetchone() or {}
                security_summary["recent_permission_changes"] = int(row.get("cnt") or 0)
            except Exception:
                security_summary["recent_permission_changes"] = 0

            security_summary["pending_access_requests"] = len(pending_requests)

            if len(pending_requests) > 0:
                system_alerts.append({
                    "severity": "Info",
                    "title": f"{len(pending_requests)} pending password reset request(s)",
                    "target_url": "#resetRequestsPanel",
                })
            inc_emp = dashboard_stats["incomplete_employee_profiles"]
            if inc_emp and inc_emp > 0:
                system_alerts.append({
                    "severity": "Warning",
                    "title": f"{inc_emp} employee record(s) missing email, phone, or department",
                    "target_url": url_for("admin.employees_management"),
                })
            if contracts_count is not None:
                try:
                    cursor.execute(
                        """
                        SELECT COUNT(*) AS cnt
                        FROM ops_contracts
                        WHERE end_date IS NOT NULL
                          AND end_date BETWEEN CURDATE() AND DATE_ADD(CURDATE(), INTERVAL 30 DAY)
                        """
                    )
                    row = cursor.fetchone() or {}
                    expiring_cnt = int(row.get("cnt") or 0)
                    if expiring_cnt > 0:
                        system_alerts.append({
                            "severity": "High",
                            "title": f"{expiring_cnt} contract(s) expiring within 30 days",
                            "target_url": "#module-projects",
                        })
                except Exception:
                    pass

            dashboard_stats.update({
                "total_users": total_users,
                "active_users": active_users,
                "inactive_users": inactive_users,
                "pending_resets": len(pending_requests),
                "roles_count": custom_roles_count if custom_roles_count is not None else len(ALLOWED_ROLES),
                "employees_count": employees_count,
                "active_employees": active_employees,
                "inactive_employees": inactive_employees,
                "linked_employees": linked_employees,
                "departments_count": departments_count,
                "clients_count": clients_count,
                "consultants_count": consultants_count,
                "contractors_count": contractors_count,
                "projects_count": projects_count,
                "contracts_count": contracts_count,
                "audit_logs_count": audit_logs_count,
            })

            modules_summary["overview"]["count"] = len(pending_requests)
            modules_summary["users"]["count"] = total_users
            modules_summary["roles"]["count"] = dashboard_stats["roles_count"]
            modules_summary["employees"]["count"] = employees_count
            modules_summary["departments"]["count"] = departments_count
            modules_summary["clients"]["count"] = clients_count
            modules_summary["contractors"]["count"] = contractors_count
            modules_summary["projects"]["count"] = projects_count
            modules_summary["audit"]["count"] = audit_logs_count
            if audit_logs_count is not None:
                modules_summary["audit"]["status"] = "Ready"
                try:
                    dash_payload = build_admin_dashboard_payload(conn)
                    if not dash_payload or dash_payload.get("system_online") is False:
                        query_failed = True
                except Exception:
                    dash_payload = None
                    query_failed = True

        except Exception as err:
            query_failed = True
            current_app.logger.exception("Could not load dashboard metrics.")
            flash("Could not load dashboard metrics. Please try again.")
        finally:
            if cursor:
                cursor.close()
            if conn and conn.is_connected():
                conn.close()

    current_date_str = datetime.now().strftime("%b %d, %Y")
    current_datetime_str = datetime.now().strftime("%b %d, %Y | %I:%M %p")
    merged_alerts = list(system_alerts)
    if dash_payload and dash_payload.get("alerts"):
        for a in dash_payload["alerts"]:
            merged_alerts.append({
                "severity": str(a.get("severity", "Info")).title(),
                "title": a.get("title", ""),
                "target_url": "#module-notifications",
            })

    empty_label = "Unavailable" if (query_failed or not health["db_connected"]) else "No data yet"

    return render_template(
        "dashboard.html",
        company=company,
        pending_requests=pending_requests,
        dashboard_stats=dashboard_stats,
        modules_summary=modules_summary,
        role_distribution=role_distribution,
        recent_activities=recent_activities,
        system_alerts=system_alerts,
        alerts=merged_alerts,
        dash=dash_payload,
        empty_label=empty_label,
        health=health,
        security_summary=security_summary,
        current_date_str=current_date_str,
        current_datetime_str=current_datetime_str,
    )


@auth_bp.route("/logout", methods=["POST"])
@login_required
def logout():
    actor_id = session.get("user_id")
    actor_email = session.get("email") or "user"
    _record_standalone_audit(actor_id, "LOGOUT", "user", actor_id, f"User {actor_email} logged out")
    session.clear()
    flash("You have been logged out.")
    return redirect(url_for("auth.login"))


@auth_bp.route("/admin/users", methods=["GET", "POST"])
@login_required
@roles_required(*ADMIN_ROLES)
def admin_users():
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)

        if request.method == "POST":
            full_name = (request.form.get("full_name") or "").strip()
            email = (request.form.get("email") or "").strip().lower()
            role = (request.form.get("role") or "").strip()
            password = request.form.get("password") or ""
            is_active = 1 if request.form.get("is_active") in ("1", "on", "true", "True") else 0

            if not full_name or not email or not role or not password:
                flash("Full name, email, role, and password are required.")
                return redirect(url_for("auth.admin_users"))

            if role not in ALLOWED_ROLES:
                flash("Invalid role selected.")
                return redirect(url_for("auth.admin_users"))

            if len(password) < 12:
                flash("Password must be at least 12 characters long.")
                return redirect(url_for("auth.admin_users"))

            cursor.execute("SELECT id FROM users WHERE email = %s", (email,))
            if cursor.fetchone():
                flash("A user with this email already exists.")
                return redirect(url_for("auth.admin_users"))

            password_hash = generate_password_hash(password)
            cursor.execute(
                """
                INSERT INTO users (full_name, email, password_hash, role, is_active)
                VALUES (%s, %s, %s, %s, %s)
                """,
                (full_name, email, password_hash, role, is_active),
            )
            new_user_id = cursor.lastrowid
            _safe_audit_log(
                cursor,
                session.get("user_id"),
                "CREATE_USER",
                "user",
                new_user_id,
                f"Created user {email} with role {role}",
            )
            conn.commit()
            flash(f"User '{full_name}' ({role}) created successfully.")
            return redirect(url_for("auth.admin_users"))

        try:
            cursor.execute(
                """
                SELECT id, full_name, email, role, is_active, phone, emergency_contact, address, profile_completed_at
                FROM users
                ORDER BY id DESC
                """
            )
        except Exception:
            cursor.execute(
                """
                SELECT id, full_name, email, role, is_active
                FROM users
                ORDER BY id DESC
                """
            )
        users = cursor.fetchall()
        company = get_company_settings()
        return render_template(
            "admin_users.html",
            company=company,
            users=users,
            roles=ALLOWED_ROLES,
        )

    except Exception as err:
        current_app.logger.exception("Authentication or user-administration operation failed.")
        flash("The operation could not be completed. Please try again.")
        return redirect(url_for("auth.dashboard"))

    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()


@auth_bp.route("/admin/users/<int:user_id>/role", methods=["POST"])
@login_required
@roles_required(*ADMIN_ROLES)
def update_user_role(user_id):
    role = (request.form.get("role") or "").strip()
    if role not in ALLOWED_ROLES:
        flash("Invalid role selected.")
        return redirect(url_for("auth.admin_users"))

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)

        cursor.execute("SELECT id, email, role, is_active FROM users WHERE id = %s", (user_id,))
        target_user = cursor.fetchone()
        if not target_user:
            flash("User not found.")
            return redirect(url_for("auth.admin_users"))

        if can_modify_system_admin:
            allowed, msg = can_modify_system_admin(target_user, new_role=role, cursor=cursor)
        else:
            allowed, msg = _fallback_can_modify_admin(cursor, target_user, new_role=role)

        if not allowed:
            flash(msg)
            return redirect(url_for("auth.admin_users"))

        cursor.execute(
            "UPDATE users SET role = %s, session_version = session_version + 1 WHERE id = %s",
            (role, user_id),
        )
        _safe_audit_log(
            cursor,
            session.get("user_id"),
            "UPDATE_USER_ROLE",
            "user",
            user_id,
            f"Changed role of {target_user['email']} from {target_user['role']} to {role}",
        )
        conn.commit()
        flash("User role updated successfully.")
    except Exception as err:
        current_app.logger.exception("Could not update user role.")
        flash("Could not update role. Please try again.")
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()

    return redirect(url_for("auth.admin_users"))


@auth_bp.route("/admin/users/<int:user_id>/toggle-status", methods=["POST"])
@login_required
@roles_required(*ADMIN_ROLES)
def toggle_user_status(user_id):
    if int(session.get("user_id") or 0) == user_id:
        flash("You cannot deactivate your own active Admin account.")
        return redirect(url_for("auth.admin_users"))

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT id, email, role, is_active FROM users WHERE id = %s", (user_id,))
        row = cursor.fetchone()
        if not row:
            flash("User not found.")
            return redirect(url_for("auth.admin_users"))

        new_status = 0 if row["is_active"] else 1
        if new_status == 0:
            if can_modify_system_admin:
                allowed, msg = can_modify_system_admin(row, new_active=0, cursor=cursor)
            else:
                allowed, msg = _fallback_can_modify_admin(cursor, row, new_active=0)
            if not allowed:
                flash(msg)
                return redirect(url_for("auth.admin_users"))

        try:
            cursor.execute(
                """
                UPDATE users
                SET is_active = %s,
                    account_status = CASE WHEN %s = 1 THEN 'Active' ELSE 'Inactive' END,
                    locked_until = CASE WHEN %s = 1 THEN NULL ELSE locked_until END,
                    failed_login_attempts = CASE WHEN %s = 1 THEN 0 ELSE failed_login_attempts END,
                    session_version = session_version + 1
                WHERE id = %s
                """,
                (new_status, new_status, new_status, new_status, user_id),
            )
        except Exception:
            cursor.execute(
                "UPDATE users SET is_active = %s, session_version = session_version + 1 WHERE id = %s",
                (new_status, user_id),
            )
        _safe_audit_log(
            cursor,
            session.get("user_id"),
            "TOGGLE_USER_STATUS",
            "user",
            user_id,
            f"Set is_active={new_status} for {row['email']}",
        )
        conn.commit()
        flash("User status updated.")
    except Exception as err:
        current_app.logger.exception("Could not update account status.")
        flash("Could not update status. Please try again.")
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()

    return redirect(url_for("auth.admin_users"))


@auth_bp.route("/admin/users/<int:user_id>/edit", methods=["POST"])
@login_required
@roles_required(*ADMIN_ROLES)
def edit_user(user_id):
    full_name = (request.form.get("full_name") or "").strip()
    email = (request.form.get("email") or "").strip().lower()
    role = (request.form.get("role") or "").strip()
    phone = (request.form.get("phone") or "").strip()
    emergency_contact = (request.form.get("emergency_contact") or "").strip()
    address = (request.form.get("address") or "").strip()

    if not full_name or not email or role not in ALLOWED_ROLES:
        flash("Valid full name, email, and role are required.")
        return redirect(url_for("auth.admin_users"))

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)

        cursor.execute("SELECT id, email, role, is_active FROM users WHERE id = %s", (user_id,))
        target_user = cursor.fetchone()
        if not target_user:
            flash("User not found.")
            return redirect(url_for("auth.admin_users"))

        if can_modify_system_admin:
            allowed, msg = can_modify_system_admin(target_user, new_role=role, cursor=cursor)
        else:
            allowed, msg = _fallback_can_modify_admin(cursor, target_user, new_role=role)

        if not allowed:
            flash(msg)
            return redirect(url_for("auth.admin_users"))

        try:
            cursor.execute(
                """
                UPDATE users
                SET full_name = %s, email = %s, role = %s, phone = %s, emergency_contact = %s, address = %s,
                    session_version = session_version + 1
                WHERE id = %s
                """,
                (full_name, email, role, phone, emergency_contact, address, user_id),
            )
        except Exception:
            cursor.execute(
                """
                UPDATE users
                SET full_name = %s, email = %s, role = %s,
                    session_version = session_version + 1
                WHERE id = %s
                """,
                (full_name, email, role, user_id),
            )

        _safe_audit_log(
            cursor,
            session.get("user_id"),
            "EDIT_USER",
            "user",
            user_id,
            f"Updated user {email} ({role})",
        )
        conn.commit()
        flash("User details updated successfully.")
    except Exception as err:
        current_app.logger.exception("Could not update user profile.")
        flash("Could not update user. Please try again.")
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()

    return redirect(url_for("auth.admin_users"))
