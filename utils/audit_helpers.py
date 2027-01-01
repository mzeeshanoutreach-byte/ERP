
from flask import request, session
from db import get_db_connection


def log_audit_event(
    action: str,
    module_name: str,
    target_record: str = "",
    details: str = "",
) -> None:
    conn = None
    cursor = None
    try:
        user_id = session.get("user_id")
        ip_address = request.remote_addr if request else ""

        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO audit_logs (
                actor_user_id, action, module_name, target_record, details, ip_address
            )
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (
                user_id,
                action,
                module_name,
                target_record,
                details,
                ip_address,
            ),
        )
        conn.commit()
    except Exception:
        if conn:
            conn.rollback()
    finally:
        if cursor:
            cursor.close()
        if conn:
            conn.close()
