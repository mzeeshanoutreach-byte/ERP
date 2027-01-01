# ==============================================================================
# FILE: utils/dashboard_metrics.py
# PURPOSE: Safely read counts, charts, alerts, audit logs, and reset requests
#          from MySQL without crashing if optional ERP tables do not exist yet.
# ==============================================================================

from datetime import datetime


def _table_exists(cursor, table_name: str) -> bool:
    """Return True if table_name exists in the currently connected MySQL database."""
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


def _columns(cursor, table_name: str) -> set:
    """Return lowercase column names for a table so optional queries stay safe."""
    cursor.execute(
        """
        SELECT column_name
        FROM information_schema.columns
        WHERE table_schema = DATABASE() AND table_name = %s
        """,
        (table_name,),
    )
    rows = cursor.fetchall()
    cols = set()
    for r in rows:
        val = r.get("column_name") if isinstance(r, dict) else r[0]
        if val:
            cols.add(str(val).lower())
    return cols


def _safe_count(cursor, table_name: str, where_sql: str = "", params: tuple = ()):
    """Return integer row count, or None if the table does not exist yet."""
    if not _table_exists(cursor, table_name):
        return None
    sql = f"SELECT COUNT(*) AS cnt FROM `{table_name}`"
    if where_sql:
        sql += f" WHERE {where_sql}"
    cursor.execute(sql, params)
    row = cursor.fetchone()
    if not row:
        return 0
    return int(row["cnt"] if isinstance(row, dict) else row[0])


def build_admin_dashboard_payload(conn) -> dict:
    """Build the complete dictionary consumed by templates/dashboard.html."""
    cursor = conn.cursor(dictionary=True)

    payload = {
        "generated_at": datetime.now().strftime("%b %d, %Y | %I:%M %p"),
        "system_online": True,
        "summary": {
            "total_users": None,
            "active_users": None,
            "total_employees": None,
            "total_projects": None,
            "total_departments": None,
            "total_roles": None,
        },
        "org_overview": {
            "clients": None,
            "consultants": None,
            "contractors_suppliers": None,
            "contracts": None,
            "active_projects": None,
            "completed_projects": None,
            "delayed_projects": None,
        },
        "departments": {
            "hr": {"employees": None, "active": None, "attendance_today": None},
            "finance": {"invoices": None, "expenses": None, "revenue": None},
            "procurement": {"purchase_orders": None, "pending_requests": None},
            "store": {"items": None, "low_stock": None},
            "projects": {"total": None, "active": None, "delayed": None, "completed": None},
        },
        "financial_kpis": {
            "total_contract_value": None,
            "total_billing": None,
            "total_expenditure": None,
            "profit": None,
            "profit_margin": None,
            "avg_completion_pct": None,
        },
        "analytics": {
            "users_by_role": {"labels": [], "values": []},
            "employees_by_dept": {"labels": [], "values": []},
            "account_status": {"labels": ["Active", "Inactive"], "values": [0, 0]},
            "projects_by_status": {"labels": [], "values": []},
            "planned_vs_actual": {"labels": [], "planned": [], "actual": []},
        },
        "recent_activities": [],
        "alerts": [],
        "pending_requests": [],
        "db_warnings": [],
    }

    try:
        if _table_exists(cursor, "users"):
            u_cols = _columns(cursor, "users")
            payload["summary"]["total_users"] = _safe_count(cursor, "users")

            if "is_active" in u_cols:
                active_cnt = _safe_count(cursor, "users", "is_active = 1") or 0
                total_cnt = payload["summary"]["total_users"] or 0
                payload["summary"]["active_users"] = active_cnt
                payload["analytics"]["account_status"]["values"] = [
                    active_cnt,
                    max(total_cnt - active_cnt, 0),
                ]
            elif "status" in u_cols:
                active_cnt = _safe_count(cursor, "users", "LOWER(status) = 'active'") or 0
                total_cnt = payload["summary"]["total_users"] or 0
                payload["summary"]["active_users"] = active_cnt
                payload["analytics"]["account_status"]["values"] = [
                    active_cnt,
                    max(total_cnt - active_cnt, 0),
                ]

            role_col = (
                "role_name"
                if "role_name" in u_cols
                else ("role" if "role" in u_cols else None)
            )
            if role_col:
                cursor.execute(
                    f"""
                    SELECT COALESCE(NULLIF(TRIM(`{role_col}`), ''), 'Unassigned') AS label, COUNT(*) AS cnt
                    FROM `users`
                    GROUP BY label
                    ORDER BY cnt DESC
                    """
                )
                rows = cursor.fetchall()
                payload["analytics"]["users_by_role"]["labels"] = [r["label"] for r in rows]
                payload["analytics"]["users_by_role"]["values"] = [int(r["cnt"]) for r in rows]

        payload["summary"]["total_roles"] = _safe_count(cursor, "roles")
        payload["summary"]["total_departments"] = _safe_count(cursor, "departments")

        if _table_exists(cursor, "employees"):
            e_cols = _columns(cursor, "employees")
            emp_total = _safe_count(cursor, "employees")
            payload["summary"]["total_employees"] = emp_total
            payload["departments"]["hr"]["employees"] = emp_total

            if "status" in e_cols:
                payload["departments"]["hr"]["active"] = _safe_count(
                    cursor, "employees", "LOWER(status) = 'active'"
                )

            if "department_id" in e_cols and _table_exists(cursor, "departments"):
                d_cols = _columns(cursor, "departments")
                d_name = (
                    "name"
                    if "name" in d_cols
                    else ("department_name" if "department_name" in d_cols else "id")
                )
                cursor.execute(
                    f"""
                    SELECT COALESCE(d.`{d_name}`, 'Unassigned') AS label, COUNT(e.id) AS cnt
                    FROM `employees` e
                    LEFT JOIN `departments` d ON e.department_id = d.id
                    GROUP BY label
                    ORDER BY cnt DESC
                    """
                )
                rows = cursor.fetchall()
                payload["analytics"]["employees_by_dept"]["labels"] = [r["label"] for r in rows]
                payload["analytics"]["employees_by_dept"]["values"] = [int(r["cnt"]) for r in rows]

        if _table_exists(cursor, "attendance"):
            a_cols = _columns(cursor, "attendance")
            if "attendance_date" in a_cols:
                payload["departments"]["hr"]["attendance_today"] = _safe_count(
                    cursor, "attendance", "attendance_date = CURDATE()"
                )

        # Map the dashboard to the real tables in database/schema.sql. The
        # original dashboard expected older, non-existent table names.
        if _table_exists(cursor, "clients_consultants"):
            payload["org_overview"]["clients"] = _safe_count(
                cursor, "clients_consultants", "type = 'Client'"
            )
            payload["org_overview"]["consultants"] = _safe_count(
                cursor, "clients_consultants", "type = 'Consultant'"
            )

        payload["org_overview"]["contractors_suppliers"] = _safe_count(
            cursor, "contractors_suppliers"
        )
        payload["org_overview"]["contracts"] = _safe_count(cursor, "ops_contracts")

        project_table = "ops_overview_projects" if _table_exists(cursor, "ops_overview_projects") else None
        if project_table:
            p_cols = _columns(cursor, project_table)
            total_p = _safe_count(cursor, project_table)
            payload["summary"]["total_projects"] = total_p
            payload["departments"]["projects"]["total"] = total_p
            status_col = "status_label" if "status_label" in p_cols else ("status" if "status" in p_cols else None)
            if status_col:
                cursor.execute(
                    f"""
                    SELECT COALESCE(NULLIF(TRIM(`{status_col}`), ''), 'Unspecified') AS status_key,
                           COUNT(*) AS cnt
                    FROM `{project_table}`
                    GROUP BY status_key
                    """
                )
                rows = cursor.fetchall()
                status_map = {r["status_key"].lower(): int(r["cnt"]) for r in rows}
                active_p = (
                    status_map.get("active", 0)
                    + status_map.get("in progress", 0)
                    + status_map.get("on track", 0)
                )
                completed_p = status_map.get("completed", 0)
                delayed_p = status_map.get("delayed", 0) + status_map.get("overdue", 0)
                payload["org_overview"].update({
                    "active_projects": active_p,
                    "completed_projects": completed_p,
                    "delayed_projects": delayed_p,
                })
                payload["departments"]["projects"].update(
                    {"active": active_p, "completed": completed_p, "delayed": delayed_p}
                )
                payload["analytics"]["projects_by_status"]["labels"] = [r["status_key"] for r in rows]
                payload["analytics"]["projects_by_status"]["values"] = [int(r["cnt"]) for r in rows]

            if {"project_name", "planned_pct", "actual_pct"}.issubset(p_cols):
                cursor.execute(
                    f"""
                    SELECT project_name AS label, planned_pct AS planned, actual_pct AS actual
                    FROM `{project_table}`
                    ORDER BY project_code
                    LIMIT 12
                    """
                )
                rows = cursor.fetchall()
                payload["analytics"]["planned_vs_actual"] = {
                    "labels": [r["label"] for r in rows],
                    "planned": [float(r["planned"] or 0) for r in rows],
                    "actual": [float(r["actual"] or 0) for r in rows],
                }
                cursor.execute(f"SELECT COALESCE(AVG(actual_pct), 0) AS avg_pct FROM `{project_table}`")
                payload["financial_kpis"]["avg_completion_pct"] = float(cursor.fetchone()["avg_pct"] or 0)

        payload["departments"]["finance"]["invoices"] = _safe_count(cursor, "invoices_billing")
        payload["departments"]["finance"]["expenses"] = _safe_count(
            cursor, "finance_transactions", "entry_type = 'Expense'"
        )
        if _table_exists(cursor, "finance_transactions"):
            cursor.execute(
                """SELECT COALESCE(SUM(CASE WHEN entry_type = 'Revenue' THEN amount ELSE 0 END), 0) AS revenue,
                          COALESCE(SUM(CASE WHEN entry_type = 'Expense' THEN amount ELSE 0 END), 0) AS expenditure
                   FROM finance_transactions"""
            )
            finance_row = cursor.fetchone() or {}
            revenue = float(finance_row.get("revenue") or 0)
            expenditure = float(finance_row.get("expenditure") or 0)
            profit = revenue - expenditure
            payload["departments"]["finance"]["revenue"] = revenue
            payload["financial_kpis"].update({
                "total_billing": revenue,
                "total_expenditure": expenditure,
                "profit": profit,
                "profit_margin": (profit / revenue * 100) if revenue else 0,
            })
        if _table_exists(cursor, "ops_contracts"):
            cursor.execute("SELECT COALESCE(SUM(contract_value), 0) AS total_value FROM ops_contracts")
            payload["financial_kpis"]["total_contract_value"] = float(cursor.fetchone()["total_value"] or 0)

        # The current schema has requests, not a purchase-order register.
        # Keep the PO KPI blank until an actual PO entity exists.
        pending_procurement = _safe_count(cursor, "procurement_requests", "status = 'Pending'") or 0
        pending_material = _safe_count(cursor, "ops_material_requests", "status = 'Pending'") or 0
        if _table_exists(cursor, "procurement_requests") or _table_exists(cursor, "ops_material_requests"):
            payload["departments"]["procurement"]["pending_requests"] = pending_procurement + pending_material

        inventory_table = "ops_inventory_items" if _table_exists(cursor, "ops_inventory_items") else (
            "store_inventory" if _table_exists(cursor, "store_inventory") else None
        )
        if inventory_table:
            inv_cols = _columns(cursor, inventory_table)
            payload["departments"]["store"]["items"] = _safe_count(cursor, inventory_table)
            qty_col = "stock_qty" if "stock_qty" in inv_cols else ("quantity" if "quantity" in inv_cols else None)
            if qty_col and "reorder_level" in inv_cols:
                payload["departments"]["store"]["low_stock"] = _safe_count(
                    cursor, inventory_table, f"`{qty_col}` <= `reorder_level`"
                )

        if _table_exists(cursor, "audit_logs"):
            al_cols = _columns(cursor, "audit_logs")
            entity_expr = (
                "entity_type"
                if "entity_type" in al_cols
                else ("module_name" if "module_name" in al_cols else "'System'")
            )
            action_expr = "action" if "action" in al_cols else "'EVENT'"
            details_expr = "details" if "details" in al_cols else "''"
            created_expr = "created_at" if "created_at" in al_cols else "NULL"
            user_expr = "actor_user_id" if "actor_user_id" in al_cols else ("user_id" if "user_id" in al_cols else "NULL")
            entity_id_expr = "target_record" if "target_record" in al_cols else ("entity_id" if "entity_id" in al_cols else "NULL")

            cursor.execute(
                f"""
                SELECT id,
                       {user_expr} AS user_id,
                       {entity_expr} AS entity_type,
                       {action_expr} AS action,
                       {entity_id_expr} AS entity_id,
                       {details_expr} AS details,
                       {created_expr} AS created_at
                FROM `audit_logs`
                ORDER BY id DESC
                LIMIT 15
                """
            )
            payload["recent_activities"] = cursor.fetchall()

        if _table_exists(cursor, "password_reset_requests"):
            cursor.execute(
                """
                SELECT id, user_id, email, reason, requested_at AS created_at
                FROM `password_reset_requests`
                WHERE LOWER(COALESCE(status, 'pending')) = 'pending'
                ORDER BY id DESC
                LIMIT 20
                """
            )
            payload["pending_requests"] = cursor.fetchall()

        if _table_exists(cursor, "login_attempts"):
            l_cols = _columns(cursor, "login_attempts")
            if "success" in l_cols and "created_at" in l_cols:
                failed = (
                    _safe_count(
                        cursor,
                        "login_attempts",
                        "success = 0 AND created_at >= NOW() - INTERVAL 24 HOUR",
                    )
                    or 0
                )
                if failed > 0:
                    payload["alerts"].append(
                        {
                            "severity": "warning",
                            "title": f"{failed} failed login attempt(s) in last 24h",
                            "time": "Live",
                        }
                    )

        if _table_exists(cursor, "system_alerts"):
            cursor.execute(
                """
                SELECT COALESCE(severity, 'info') AS severity, message AS title, created_at AS time
                FROM `system_alerts`
                WHERE COALESCE(is_resolved, 0) = 0
                ORDER BY id DESC
                LIMIT 10
                """
            )
            payload["alerts"].extend(cursor.fetchall())

    except Exception as exc:
        payload["system_online"] = False
        payload["db_warnings"].append(type(exc).__name__)
        payload["alerts"].append(
            {
                "severity": "danger",
                "title": "Some dashboard metrics could not be loaded. Check the server logs.",
                "time": "Now",
            }
        )
    finally:
        try:
            cursor.close()
        except Exception:
            pass

    return payload
