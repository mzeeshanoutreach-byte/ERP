from functools import wraps
from flask import current_app, flash, jsonify, redirect, request, session, url_for
from db import get_db_connection

ADMIN_ROLES = {"super_admin", "admin", "administrator", "system administrator"}



def _expects_json_response() -> bool:
    return (
        request.is_json
        or request.path.startswith(("/api/", "/admin/api/", "/operations/api/"))
        or "application/json" in (request.headers.get("Accept") or "").lower()
    )


def _normalize_role(value: str) -> str:
    return (value or "").strip().lower().replace("_", " ")


def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        user_id = session.get("user_id")
        if not user_id:
            if _expects_json_response():
                return jsonify({"ok": False, "error": "Authentication required."}), 401
            flash("Please sign in first.", "warning")
            return redirect(url_for("auth.login"))

        # Revalidate the account on each authenticated request so a disabled,
        # deleted or locked user cannot keep using an old signed session.
        conn = None
        cursor = None
        try:
            conn = get_db_connection()
            cursor = conn.cursor(dictionary=True)
            cursor.execute(
                "SELECT id, full_name, email, role, is_active, account_status, locked_until, session_version "
                "FROM users WHERE id = %s LIMIT 1",
                (user_id,),
            )
            user = cursor.fetchone()
            status = (user or {}).get("account_status") or "Active"
            locked_until = (user or {}).get("locked_until")
            from datetime import datetime
            if (
                not user
                or not user.get("is_active")
                or status in {"Inactive", "Disabled"}
                or (status == "Locked" and (not locked_until or datetime.now() < locked_until))
            ):
                session.clear()
                flash("Your account is inactive or locked. Contact an Administrator if you need help.", "warning")
                return redirect(url_for("auth.login"))

            try:
                database_version = int(user.get("session_version"))
                cookie_version = int(session.get("session_version"))
            except (TypeError, ValueError):
                database_version = None
                cookie_version = None
            if database_version is None or cookie_version != database_version:
                session.clear()
                if _expects_json_response():
                    return jsonify({"ok": False, "error": "Your session is no longer valid. Please sign in again."}), 401
                flash("Your session has expired because your account security details changed. Please sign in again.", "warning")
                return redirect(url_for("auth.login"))

            # Refresh role and identity from the database so privilege changes
            # take effect without waiting for the user's browser session to expire.
            session["full_name"] = user.get("full_name") or session.get("full_name")
            session["email"] = user.get("email") or session.get("email")
            session["username"] = user.get("email") or session.get("username")
            session["role"] = user.get("role") or session.get("role")
        except Exception:
            current_app.logger.exception("Could not revalidate authenticated account.")
            if _expects_json_response():
                return jsonify({"ok": False, "error": "Account verification is temporarily unavailable."}), 503
            flash("Your account could not be verified. Please try again.", "danger")
            return redirect(url_for("auth.login"))
        finally:
            if cursor:
                cursor.close()
            if conn and conn.is_connected():
                conn.close()

        return f(*args, **kwargs)

    return decorated_function


def permission_required(perm_key):
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if "user_id" not in session:
                if _expects_json_response():
                    return jsonify({"ok": False, "error": "Authentication required."}), 401
                flash("Please sign in first.", "warning")
                return redirect(url_for("auth.login"))

            admin_set = {_normalize_role(r) for r in ADMIN_ROLES}

            session_role = _normalize_role(
                session.get("role")
                or session.get("role_name")
                or session.get("user_role")
                or ""
            )
            if session_role in admin_set:
                return f(*args, **kwargs)

            # Never trust cached permission keys from the browser session.
            # Role/permission changes must apply on the next request.
            user_id = session.get("user_id")
            conn = None
            cursor = None
            try:
                conn = get_db_connection()
                cursor = conn.cursor(dictionary=True)

                cursor.execute(
                    "SELECT role FROM users WHERE id = %s LIMIT 1",
                    (user_id,),
                )
                user_row = cursor.fetchone()
                db_role = _normalize_role((user_row or {}).get("role") or "")
                if db_role in admin_set:
                    return f(*args, **kwargs)

                if db_role:
                    lookup_role = "admin" if db_role == "system administrator" else db_role
                    cursor.execute(
                        """
                        SELECT 1
                        FROM roles r
                        JOIN role_permissions rp ON rp.role_id = r.id
                        JOIN permissions p ON p.id = rp.permission_id
                        WHERE LOWER(TRIM(r.role_name)) = %s
                          AND p.perm_key = %s
                        LIMIT 1
                        """,
                        (lookup_role, perm_key),
                    )
                    if cursor.fetchone():
                        return f(*args, **kwargs)
            except Exception:
                pass
            finally:
                if cursor:
                    cursor.close()
                if conn:
                    conn.close()

            if _expects_json_response():
                return jsonify({"ok": False, "error": "You do not have permission to perform this action."}), 403
            flash("You do not have permission to access this page.", "danger")
            return redirect(url_for("auth.login"))

        return decorated_function

    return decorator


def get_company_settings():
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT * FROM company_settings LIMIT 1")
        row = cursor.fetchone()
        return row or {}
    except Exception:
        return {}
    finally:
        if cursor:
            cursor.close()
        if conn:
            conn.close()
