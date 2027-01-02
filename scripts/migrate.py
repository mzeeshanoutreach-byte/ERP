"""Apply versioned MySQL migrations in order.

Run once as a deployment/bootstrap operation, not from a web request:
    python -m scripts.migrate

Migrations use an advisory MySQL lock and a checksum ledger. DDL may auto-commit
on MySQL; every repository migration is therefore written to be safe to retry.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

from db import get_db_connection
from utils.rbac_setup import seed_rbac


MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "database" / "migrations"
MIGRATION_RE = re.compile(r"^(?P<version>\\d{4})_(?P<name>[a-z0-9_]+)\\.sql$")
LOCK_NAME = "integrated_erp_schema_migrations"


def _statements(sql: str):
    """Split the repository's simple, semicolon-terminated MySQL migration files."""
    content = "\\n".join(
        line for line in sql.splitlines()
        if not line.lstrip().startswith("--")
    )
    for raw in content.split(";"):
        statement = raw.strip()
        if statement:
            yield statement


def _execute_script(cursor: Any, path: Path) -> None:
    sql = path.read_text(encoding="utf-8")
    for statement in _statements(sql):
        cursor.execute(statement)
        if getattr(cursor, "with_rows", False):
            cursor.fetchall()


def apply_migrations() -> dict[str, Any]:
    if not MIGRATIONS_DIR.is_dir():
        raise RuntimeError(f"Migration directory does not exist: {MIGRATIONS_DIR}")

    files = []
    for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
        match = MIGRATION_RE.match(path.name)
        if match:
            files.append((match.group("version"), path))

    if not files:
        return {"applied": [], "skipped": [], "roles_total": 0, "permissions_total": 0}

    connection = None
    cursor = None
    acquired = False
    applied: list[str] = []
    skipped: list[str] = []
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version VARCHAR(40) NOT NULL,
                migration_name VARCHAR(180) NOT NULL,
                checksum CHAR(64) NOT NULL,
                applied_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (version)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
            """
        )
        cursor.execute("SELECT GET_LOCK(%s, 30) AS acquired", (LOCK_NAME,))
        lock_row = cursor.fetchone() or {}
        acquired = lock_row.get("acquired") == 1
        if not acquired:
            raise RuntimeError("Could not acquire the database migration lock within 30 seconds.")

        # Ensure the permission catalogue and built-in role definitions exist
        # before permission data migrations attempt to backfill reviewed grants.
        rbac_summary = seed_rbac(apply_default_role_templates=True)

        for version, path in files:
            content = path.read_bytes()
            checksum = hashlib.sha256(content).hexdigest()
            cursor.execute(
                "SELECT migration_name, checksum FROM schema_migrations WHERE version = %s",
                (version,),
            )
            existing = cursor.fetchone()
            if existing:
                if existing.get("checksum") != checksum:
                    raise RuntimeError(
                        f"Migration {version} has changed since it was applied. "
                        "Create a new numbered migration instead of editing an applied file."
                    )
                skipped.append(path.name)
                continue

            _execute_script(cursor, path)
            cursor.execute(
                """
                INSERT INTO schema_migrations (version, migration_name, checksum)
                VALUES (%s, %s, %s)
                """,
                (version, path.name, checksum),
            )
            connection.commit()
            applied.append(path.name)

        return {
            "applied": applied,
            "skipped": skipped,
            "roles_total": rbac_summary.get("roles_total", 0),
            "permissions_total": rbac_summary.get("permissions_total", 0),
        }
    except Exception:
        if connection:
            try:
                connection.rollback()
            except Exception:
                pass
        raise
    finally:
        if cursor:
            if acquired:
                try:
                    cursor.execute("SELECT RELEASE_LOCK(%s)", (LOCK_NAME,))
                    cursor.fetchone()
                except Exception:
                    pass
            cursor.close()
        if connection:
            connection.close()


def main() -> int:
    summary = apply_migrations()
    print(
        "Migration run complete: "
        f"{len(summary['applied'])} applied, {len(summary['skipped'])} already applied; "
        f"{summary['roles_total']} roles and {summary['permissions_total']} permissions available."
    )
    for name in summary["applied"]:
        print(f"  APPLIED  {name}")
    for name in summary["skipped"]:
        print(f"  SKIPPED  {name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
