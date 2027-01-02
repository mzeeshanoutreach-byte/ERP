"""Initialize RBAC and interactively create the first System Administrator."""
from getpass import getpass
import re
import sys

from werkzeug.security import generate_password_hash

from db import get_db_connection
from scripts.migrate import apply_migrations


EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


def main() -> int:
    print("Applying database migrations and initializing built-in ERP roles and permissions...")
    summary = apply_migrations()
    print(
        f"Database ready: {len(summary['applied'])} migrations applied, "
        f"{len(summary['skipped'])} already applied; "
        f"{summary['roles_total']} roles and {summary['permissions_total']} permissions available."
    )

    full_name = input("Administrator full name: ").strip()
    email = input("Administrator email: ").strip().lower()
    if not full_name or not EMAIL_RE.match(email):
        print("A name and valid email address are required.", file=sys.stderr)
        return 2

    password = getpass("Administrator password (minimum 12 characters): ")
    confirmation = getpass("Confirm password: ")
    if len(password) < 12:
        print("The password must contain at least 12 characters.", file=sys.stderr)
        return 2
    if password != confirmation:
        print("The passwords do not match.", file=sys.stderr)
        return 2

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT id FROM users WHERE LOWER(email) = %s LIMIT 1", (email,))
        if cursor.fetchone():
            print("That email already has a user account; no changes were made.", file=sys.stderr)
            return 2

        cursor.execute("SELECT id FROM users WHERE role = 'System Administrator' LIMIT 1")
        if cursor.fetchone():
            print(
                "A System Administrator already exists. Use the normal user-management workflow; "
                "this bootstrap command will not create another one.",
                file=sys.stderr,
            )
            return 2

        cursor.execute(
            """
            INSERT INTO users (
                full_name, email, password_hash, role, is_active,
                must_change_password, account_status, failed_login_attempts,
                must_set_password
            )
            VALUES (%s, %s, %s, 'System Administrator', 1, 0, 'Active', 0, 0)
            """,
            (full_name, email, generate_password_hash(password)),
        )
        cursor.execute("SELECT id FROM company_settings LIMIT 1")
        if not cursor.fetchone():
            cursor.execute(
                """
                INSERT INTO company_settings (company_name, tagline, short_code)
                VALUES ('Integrated ERP', 'Engineering & Construction Management', 'ERP')
                """
            )
        conn.commit()
        print(f"System Administrator created for {email}.")
        print("Sign in through the web application. No default password is created or stored.")
        return 0
    except Exception as exc:
        if conn:
            conn.rollback()
        print(f"Bootstrap failed: {exc}", file=sys.stderr)
        return 1
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
