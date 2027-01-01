# utils/user_admin_helpers.py
from flask import session, flash, redirect, url_for
from db import get_db_connection
from utils.auth_helpers import ADMIN_ROLES

SYSTEM_ADMIN_ROLE = "system administrator"


def _normalize_role(value):
    return (value or "").strip().lower().replace("_", " ")


def is_current_user_admin():
    role_norm = _normalize_role(
        session.get("role") or session.get("role_name") or session.get("user_role")
    )
    return role_norm in {r.lower() for r in ADMIN_ROLES} or bool(session.get("is_admin"))


def count_active_system_admins(exclude_user_id=None):
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        sql = """
            SELECT COUNT(*) AS cnt
            FROM users
            WHERE LOWER(TRIM(REPLACE(role, '_', ' '))) = %s
              AND COALESCE(is_active, 1) = 1
        """
        params = [SYSTEM_ADMIN_ROLE]
        if exclude_user_id is not None:
            sql += " AND id != %s"
            params.append(exclude_user_id)
        cursor.execute(sql, params)
        row = cursor.fetchone() or {}
        return int(row.get("cnt", 0))
    finally:
        if cursor:
            cursor.close()
        if conn:
            conn.close()


def can_modify_admin_privilege(target_user_id, target_role, new_role, new_active):
    target_is_sys_admin = _normalize_role(target_role) == SYSTEM_ADMIN_ROLE
    new_is_sys_admin = _normalize_role(new_role) == SYSTEM_ADMIN_ROLE
    if target_is_sys_admin and (not new_is_sys_admin or not new_active):
        if count_active_system_admins(exclude_user_id=target_user_id) == 0:
            return False, "Cannot deactivate or demote the last active System Administrator."
    return True, ""
