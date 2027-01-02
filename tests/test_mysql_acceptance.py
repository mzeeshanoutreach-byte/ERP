"""MySQL-backed CRUD, isolation and concurrency acceptance tests.

These tests run in CI against a real MySQL 8 service. They are skipped in
source-only/local runs unless ERP_MYSQL_TESTS=1 is explicitly enabled.
"""
from __future__ import annotations

import importlib
import os
import secrets
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta

import pytest
from werkzeug.security import generate_password_hash


pytestmark = pytest.mark.skipif(
    os.getenv("ERP_MYSQL_TESTS") != "1",
    reason="Requires the isolated MySQL acceptance database.",
)


def _connect():
    from db import get_db_connection
    return get_db_connection()


@pytest.fixture
def mysql_case(monkeypatch):
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("FLASK_SECRET_KEY", "ci-mysql-acceptance-secret-not-for-production")
    monkeypatch.setenv("DB_SSL_ENABLED", "false")

    app_module = importlib.import_module("app")
    app_module.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)

    suffix = uuid.uuid4().hex[:12]
    identities = []
    project_codes = [f"IT-A-{suffix}", f"IT-B-{suffix}"]
    conn = _connect()
    cursor = conn.cursor(dictionary=True)
    try:
        users = {}
        for key, role in (
            ("admin", "System Administrator"),
            ("pm_a", "Project Manager"),
            ("pm_b", "Project Manager"),
        ):
            email = f"{key}-{suffix}@example.invalid"
            cursor.execute(
                """
                INSERT INTO users
                    (full_name, email, password_hash, role, is_active,
                     account_status, must_change_password, must_set_password)
                VALUES (%s, %s, %s, %s, 1, 'Active', 0, 0)
                """,
                (
                    f"Acceptance {key}",
                    email,
                    generate_password_hash("Acceptance-test-password-2027!"),
                    role,
                ),
            )
            user = {"id": cursor.lastrowid, "email": email, "role": role, "session_version": 0}
            users[key] = user
            identities.append(user["id"])

        projects = {}
        for key, code in zip(("pm_a", "pm_b"), project_codes):
            cursor.execute(
                """
                INSERT INTO ops_overview_projects
                    (project_code, project_name, discipline, project_manager,
                     contract_value, planned_pct, actual_pct, status_label,
                     record_date, pm_username, pm_name)
                VALUES (%s, %s, 'Civil', 'Acceptance PM', 100000, 0, 0,
                        'In Progress', CURDATE(), %s, 'Acceptance PM')
                """,
                (code, f"Acceptance Project {key}", users[key]["email"]),
            )
            project_id = cursor.lastrowid
            cursor.execute(
                """
                INSERT INTO user_project_assignments (user_id, project_id)
                VALUES (%s, %s)
                """,
                (users[key]["id"], project_id),
            )
            projects[key] = {"id": project_id, "code": code}
        conn.commit()
    finally:
        cursor.close()
        conn.close()

    case = {
        "app": app_module.app,
        "users": users,
        "projects": projects,
        "suffix": suffix,
    }
    try:
        yield case
    finally:
        cleanup = _connect()
        clean = cleanup.cursor()
        try:
            codes = tuple(project_codes)
            # Isolated department lifecycle fixture data is not tied to the
            # project rows created below; remove employee references first.
            clean.execute(
                "DELETE FROM employees WHERE employee_code = %s",
                (f"DEPT-{case['suffix']}",),
            )
            clean.execute(
                "DELETE FROM departments WHERE department_name LIKE %s",
                (f"%{case['suffix']}",),
            )
            # Delete children before their parent records so the fixture is safe
            # even when a test stops halfway through a workflow.
            clean.execute(
                """
                DELETE FROM ops_variation_orders
                WHERE contract_id IN (
                    SELECT id FROM ops_contracts WHERE project_code IN (%s, %s)
                )
                """,
                codes,
            )
            clean.execute(
                """
                DELETE FROM ops_goods_receipt_items
                WHERE receipt_id IN (
                    SELECT id FROM ops_goods_receipts WHERE project_code IN (%s, %s)
                )
                """,
                codes,
            )
            clean.execute("DELETE FROM ops_goods_receipts WHERE project_code IN (%s, %s)", codes)
            clean.execute("DELETE FROM ops_supplier_invoices WHERE project_code IN (%s, %s)", codes)
            clean.execute(
                "DELETE FROM finance_transactions WHERE title LIKE %s",
                (f"%Supplier invoice SUPINV-{case['suffix']}%",),
            )
            clean.execute(
                """
                DELETE FROM ops_purchase_order_items
                WHERE po_id IN (
                    SELECT id FROM ops_purchase_orders WHERE project_code IN (%s, %s)
                )
                """,
                codes,
            )
            clean.execute("DELETE FROM ops_purchase_orders WHERE project_code IN (%s, %s)", codes)
            clean.execute(
                """
                DELETE FROM ops_supplier_quotations
                WHERE rfq_id IN (
                    SELECT id FROM ops_procurement_rfqs WHERE project_code IN (%s, %s)
                )
                """,
                codes,
            )
            clean.execute("DELETE FROM ops_procurement_rfqs WHERE project_code IN (%s, %s)", codes)
            clean.execute("DELETE FROM ops_contracts WHERE project_code IN (%s, %s)", codes)
            clean.execute(
                "DELETE FROM ops_inventory_movements WHERE project_code IN (%s, %s)",
                codes,
            )
            # Break self-referential task links before fixture deletion.
            clean.execute(
                "UPDATE ops_schedule_tasks SET predecessor_task_id = NULL WHERE project_code IN (%s, %s)",
                codes,
            )
            for table in (
                "ops_schedule_tasks",
                "ops_material_requests",
                "ops_inventory_items",
                "ops_quality_safety_logs",
                "ops_overview_activities",
                "ops_overview_requests",
                "ops_project_assignments",
            ):
                clean.execute(
                    f"DELETE FROM `{table}` WHERE project_code IN (%s, %s)",
                    codes,
                )
            # Remove WBS leaf-to-root so the self-referencing parent FK remains valid.
            while True:
                clean.execute(
                    """
                    DELETE node
                    FROM ops_wbs_nodes node
                    LEFT JOIN ops_wbs_nodes child ON child.parent_id = node.id
                    WHERE node.project_code IN (%s, %s) AND child.id IS NULL
                    """,
                    codes,
                )
                if clean.rowcount == 0:
                    break
            clean.execute(
                "DELETE FROM user_project_assignments WHERE user_id IN (%s, %s, %s)",
                tuple(identities),
            )
            clean.execute(
                "DELETE FROM ops_overview_projects WHERE project_code IN (%s, %s)",
                codes,
            )
            clean.execute(
                "DELETE FROM projects_contracts WHERE project_code IN (%s, %s)",
                codes,
            )
            clean.execute(
                "DELETE FROM invoices_billing WHERE project_code IN (%s, %s)",
                codes,
            )
            clean.execute(
                "DELETE FROM clients_consultants WHERE email LIKE %s",
                (f"%{case['suffix']}%",),
            )
            clean.execute(
                "DELETE FROM contractors_suppliers WHERE email LIKE %s",
                (f"%{case['suffix']}%",),
            )
            clean.execute(
                "DELETE FROM invoices_billing WHERE invoice_no LIKE %s",
                (f"IT-{case['suffix']}%",),
            )
            clean.execute(
                "DELETE FROM procurement_requests WHERE request_no LIKE %s",
                (f"IT-{case['suffix']}%",),
            )
            clean.execute(
                "DELETE FROM store_inventory WHERE item_code LIKE %s",
                (f"IT-{case['suffix']}%",),
            )
            clean.execute(
                "DELETE FROM reports_analytics WHERE report_code LIKE %s",
                (f"IT-{case['suffix']}%",),
            )
            clean.execute(
                "DELETE FROM finance_transactions WHERE title LIKE %s",
                (f"IT-{case['suffix']}%",),
            )
            clean.execute(
                "DELETE FROM ops_overview_projects WHERE project_code = %s",
                (f"IT-{case['suffix']}",),
            )
            clean.execute(
                "DELETE FROM projects_contracts WHERE project_code = %s",
                (f"IT-{case['suffix']}",),
            )
            clean.execute(
                "DELETE FROM audit_logs WHERE target_record = %s",
                (f"IT-AUDIT-{case['suffix']}",),
            )
            clean.execute(
                "DELETE FROM security_monitoring_events WHERE event_code = %s",
                (f"IT-{case['suffix']}",),
            )
            clean.execute(
                "DELETE FROM audit_logs WHERE actor_user_id IN (%s, %s, %s)",
                tuple(identities),
            )
            clean.execute(
                "DELETE FROM users WHERE id IN (%s, %s, %s)",
                tuple(identities),
            )
            cleanup.commit()
        finally:
            clean.close()
            cleanup.close()


def _client(case, user_key):
    client = case["app"].test_client()
    token = secrets.token_urlsafe(32)
    user = case["users"][user_key]
    with client.session_transaction() as flask_session:
        flask_session["user_id"] = user["id"]
        flask_session["email"] = user["email"]
        flask_session["username"] = user["email"]
        flask_session["full_name"] = f"Acceptance {user_key}"
        flask_session["role"] = user["role"]
        flask_session["session_version"] = user["session_version"]
        flask_session["_csrf_token"] = token
    return client, {"X-CSRFToken": token}


def _db_row(query, params=()):
    conn = _connect()
    cursor = conn.cursor(dictionary=True)
    try:
        cursor.execute(query, params)
        return cursor.fetchone()
    finally:
        cursor.close()
        conn.close()


def test_admin_master_data_create_update_read_delete_round_trip(mysql_case):
    client, headers = _client(mysql_case, "admin")
    suffix = mysql_case["suffix"]

    # Clients and consultants.
    response = client.post(
        "/admin/api/clients-consultants",
        json={
            "name": f"IT Client {suffix}", "type": "Client", "contact": "03000000000",
            "email": f"client-{suffix}@example.invalid", "status": "Active",
        },
        headers=headers,
    )
    assert response.status_code == 200, response.get_data(as_text=True)
    client_id = response.get_json()["id"]
    response = client.post(
        "/admin/api/clients-consultants",
        json={
            "id": client_id, "name": f"IT Client Updated {suffix}", "type": "Consultant",
            "contact": "03000000001", "email": f"client-{suffix}@example.invalid",
            "status": "Inactive",
        },
        headers=headers,
    )
    assert response.status_code == 200
    page = client.get("/admin/clients-consultants")
    assert page.status_code == 200
    assert f"IT Client Updated {suffix}" in page.get_data(as_text=True)
    assert client.delete(f"/admin/api/clients-consultants/{client_id}", headers=headers).status_code == 200
    assert _db_row("SELECT id FROM clients_consultants WHERE id = %s", (client_id,)) is None

    # Contractors and suppliers.
    response = client.post(
        "/admin/api/contractors-suppliers",
        json={
            "name": f"IT Supplier {suffix}", "type": "Supplier", "contact": "03111111111",
            "email": f"supplier-{suffix}@example.invalid", "status": "Active",
        },
        headers=headers,
    )
    assert response.status_code == 200, response.get_data(as_text=True)
    supplier_id = response.get_json()["id"]
    response = client.post(
        "/admin/api/contractors-suppliers",
        json={
            "id": supplier_id, "name": f"IT Supplier Updated {suffix}", "type": "Contractor",
            "contact": "03111111112", "email": f"supplier-{suffix}@example.invalid",
            "status": "Inactive",
        },
        headers=headers,
    )
    assert response.status_code == 200
    assert client.get("/admin/contractors-suppliers").status_code == 200
    assert client.delete(f"/admin/api/contractors-suppliers/{supplier_id}", headers=headers).status_code == 200
    assert _db_row("SELECT id FROM contractors_suppliers WHERE id = %s", (supplier_id,)) is None

    # Invoice register.
    invoice_no = f"IT-{suffix}"
    invoice_payload = {
        "invoice_no": invoice_no, "client_name": "Acceptance Client",
        "project_code": mysql_case["projects"]["pm_a"]["code"],
        "issue_date": date.today().isoformat(), "due_date": date.today().isoformat(),
        "amount": 1250.50, "status": "Draft", "notes": "Acceptance test",
    }
    response = client.post("/admin/api/invoices-billing", json=invoice_payload, headers=headers)
    assert response.status_code == 200, response.get_data(as_text=True)
    invoice_id = response.get_json()["id"]
    invoice_payload.update({"id": invoice_id, "amount": 1350.75, "status": "Draft"})
    edited = client.post("/admin/api/invoices-billing", json=invoice_payload, headers=headers)
    assert edited.status_code == 200, edited.get_data(as_text=True)
    saved = _db_row("SELECT amount, status FROM invoices_billing WHERE id=%s", (invoice_id,))
    assert float(saved["amount"]) == 1350.75 and saved["status"] == "Draft"

    direct_paid = client.post(
        "/admin/api/invoices-billing",
        json={**invoice_payload, "status": "Paid"},
        headers=headers,
    )
    assert direct_paid.status_code == 400

    issued = client.post(
        f"/admin/api/invoices-billing/{invoice_id}/transition",
        json={"status": "Pending"},
        headers=headers,
    )
    assert issued.status_code == 200, issued.get_data(as_text=True)
    assert _db_row("SELECT status FROM invoices_billing WHERE id=%s", (invoice_id,))["status"] == "Pending"

    blocked_issued_edit = client.post(
        "/admin/api/invoices-billing",
        json={**invoice_payload, "amount": 1500.00, "status": "Draft"},
        headers=headers,
    )
    assert blocked_issued_edit.status_code == 409, blocked_issued_edit.get_data(as_text=True)

    paid = client.post(
        f"/admin/api/invoices-billing/{invoice_id}/transition",
        json={"status": "Paid"},
        headers=headers,
    )
    assert paid.status_code == 200, paid.get_data(as_text=True)
    assert _db_row("SELECT status FROM invoices_billing WHERE id=%s", (invoice_id,))["status"] == "Paid"
    retained = client.delete(f"/admin/api/invoices-billing/{invoice_id}", headers=headers)
    assert retained.status_code == 409, retained.get_data(as_text=True)

    overdue_payload = {
        **invoice_payload,
        "invoice_no": f"IT-OVERDUE-{suffix}",
        "issue_date": date.fromordinal(date.today().toordinal() - 14).isoformat(),
        "due_date": date.fromordinal(date.today().toordinal() - 7).isoformat(),
        "amount": 250.00,
        "status": "Draft",
    }
    overdue_payload.pop("id", None)
    overdue_created = client.post("/admin/api/invoices-billing", json=overdue_payload, headers=headers)
    assert overdue_created.status_code == 200, overdue_created.get_data(as_text=True)
    overdue_id = overdue_created.get_json()["id"]
    overdue_issued = client.post(
        f"/admin/api/invoices-billing/{overdue_id}/transition",
        json={"status": "Pending"},
        headers=headers,
    )
    assert overdue_issued.status_code == 200, overdue_issued.get_data(as_text=True)
    overdue_page = client.get("/admin/invoices-billing?status=Overdue")
    assert overdue_page.status_code == 200
    assert b"IT-OVERDUE-" in overdue_page.data
    assert b"Overdue" in overdue_page.data

    # Procurement register.
    request_no = f"IT-{suffix}"
    procurement_payload = {
        "request_no": request_no, "item_name": "Acceptance cement",
        "quantity": 10, "unit": "bags", "supplier_name": "IT Supplier",
        "estimated_cost": 5000, "status": "Pending", "notes": "Acceptance",
    }
    response = client.post("/admin/api/procurement", json=procurement_payload, headers=headers)
    assert response.status_code == 200, response.get_data(as_text=True)
    procurement_id = response.get_json()["id"]
    procurement_payload.update({"id": procurement_id, "quantity": 12, "status": "Pending"})
    edit_pending = client.post("/admin/api/procurement", json=procurement_payload, headers=headers)
    assert edit_pending.status_code == 200, edit_pending.get_data(as_text=True)
    direct_approval = client.post(
        "/admin/api/procurement",
        json={**procurement_payload, "status": "Approved"},
        headers=headers,
    )
    assert direct_approval.status_code == 400

    approved = client.post(
        f"/admin/api/procurement/{procurement_id}/transition",
        json={"status": "Approved"},
        headers=headers,
    )
    assert approved.status_code == 200, approved.get_data(as_text=True)
    blocked_edit = client.post(
        "/admin/api/procurement",
        json={**procurement_payload, "quantity": 15},
        headers=headers,
    )
    assert blocked_edit.status_code == 409

    ordered = client.post(
        f"/admin/api/procurement/{procurement_id}/transition",
        json={"status": "Ordered"},
        headers=headers,
    )
    assert ordered.status_code == 200, ordered.get_data(as_text=True)
    record = _db_row("SELECT quantity, status FROM procurement_requests WHERE id=%s", (procurement_id,))
    assert record["quantity"] == 12 and record["status"] == "Ordered"
    assert client.get("/admin/procurement").status_code == 200
    assert client.delete(f"/admin/api/procurement/{procurement_id}", headers=headers).status_code == 409

    # Legacy store inventory CRUD.
    item_code = f"IT-{suffix}"
    store_payload = {
        "item_code": item_code, "item_name": "Acceptance aggregate",
        "category": "Material", "quantity": 20, "reorder_level": 5,
        "unit": "m3", "warehouse_location": "Test Store", "status": "In Stock",
    }
    response = client.post("/admin/api/store-management", json=store_payload, headers=headers)
    assert response.status_code == 200, response.get_data(as_text=True)
    store_id = response.get_json()["id"]
    store_payload.update({"id": store_id, "quantity": 3, "reorder_level": 5, "status": "In Stock"})
    assert client.post("/admin/api/store-management", json=store_payload, headers=headers).status_code == 200
    store_row = _db_row("SELECT quantity, status FROM store_inventory WHERE id=%s", (store_id,))
    assert store_row["quantity"] == 3
    assert store_row["status"] == "Low Stock"
    assert client.get("/admin/store-management").status_code == 200
    assert client.delete(f"/admin/api/store-management/{store_id}", headers=headers).status_code == 200


def test_project_crud_syncs_admin_and_operations_registers_and_protects_references(mysql_case):
    client, headers = _client(mysql_case, "admin")
    code = f"IT-{mysql_case['suffix']}"
    payload = {
        "project_code": code, "name": f"Integration project {code}",
        "client_name": "Acceptance Client", "status": "Active",
        "progress": 20, "contract_value": 250000.25, "notes": "Round-trip test",
    }
    response = client.post("/admin/api/projects-contracts", json=payload, headers=headers)
    assert response.status_code == 200, response.get_data(as_text=True)
    project_id = response.get_json()["id"]

    project = _db_row("SELECT * FROM projects_contracts WHERE id=%s", (project_id,))
    operational = _db_row("SELECT * FROM ops_overview_projects WHERE project_code=%s", (code,))
    assert project is not None and operational is not None
    assert operational["project_name"] == project["name"]
    assert float(operational["contract_value"]) == float(project["contract_value"])
    assert float(operational["actual_pct"]) == 20

    payload.update({"id": project_id, "name": f"Updated project {code}", "status": "On Hold", "progress": 45})
    response = client.post("/admin/api/projects-contracts", json=payload, headers=headers)
    assert response.status_code == 200, response.get_data(as_text=True)
    operational = _db_row("SELECT * FROM ops_overview_projects WHERE project_code=%s", (code,))
    assert operational["project_name"] == payload["name"]
    assert operational["status_label"] == "On Hold"
    assert float(operational["actual_pct"]) == 45

    # A linked operational task prevents a destructive project deletion.
    conn = _connect()
    cursor = conn.cursor()
    cursor.execute(
        """
        INSERT INTO ops_schedule_tasks
            (task_code, project_code, wbs_code, task_title, owner_role, start_date, due_date)
        VALUES (%s, %s, '1.0', 'Linked task', 'Planning Engineer', CURDATE(), CURDATE())
        """,
        (f"T-{mysql_case['suffix']}", code),
    )
    conn.commit()
    cursor.close()
    conn.close()
    response = client.delete(f"/admin/api/projects-contracts/{project_id}", headers=headers)
    assert response.status_code == 409

    conn = _connect()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM ops_schedule_tasks WHERE project_code=%s", (code,))
    conn.commit()
    cursor.close()
    conn.close()
    assert client.delete(f"/admin/api/projects-contracts/{project_id}", headers=headers).status_code == 200
    assert _db_row("SELECT id FROM ops_overview_projects WHERE project_code=%s", (code,)) is None
    assert _db_row("SELECT id FROM projects_contracts WHERE project_code=%s", (code,)) is None


def test_finance_ledger_validates_amounts_and_only_cleared_entries_affect_kpis(mysql_case):
    client, headers = _client(mysql_case, "admin")
    prefix = f"IT-{mysql_case['suffix']}"
    invalid = client.post(
        "/admin/api/finance-transactions",
        json={"entry_date": date.today().isoformat(), "entry_type": "Revenue", "title": prefix, "amount": "Infinity"},
        headers=headers,
    )
    assert invalid.status_code == 400

    base = {
        "entry_date": date.today().isoformat(),
        "category": "Acceptance",
        "title": prefix,
    }
    direct_clear = client.post(
        "/admin/api/finance-transactions",
        json={**base, "entry_type": "Revenue", "amount": "100.00", "status": "Cleared"},
        headers=headers,
    )
    assert direct_clear.status_code == 400, direct_clear.get_data(as_text=True)

    awaiting_clear = client.post(
        "/admin/api/finance-transactions",
        json={**base, "entry_type": "Revenue", "amount": "100.00", "status": "Pending"},
        headers=headers,
    )
    pending = client.post(
        "/admin/api/finance-transactions",
        json={**base, "title": prefix + " pending", "entry_type": "Expense", "amount": "900.00", "status": "Pending"},
        headers=headers,
    )
    assert awaiting_clear.status_code == 200, awaiting_clear.get_data(as_text=True)
    assert pending.status_code == 200, pending.get_data(as_text=True)

    entry_id = awaiting_clear.get_json()["id"]
    clear_response = client.post(
        f"/admin/api/finance-transactions/{entry_id}/clear",
        json={},
        headers=headers,
    )
    assert clear_response.status_code == 200, clear_response.get_data(as_text=True)
    assert clear_response.get_json()["status"] == "Cleared"

    page = client.get("/admin/finance-management")
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    kpis = html.split('<div class="kpi-grid">', 1)[1].split('<div class="panel-card">', 1)[0]
    assert "PKR 100" in kpis
    assert "PKR 900" not in kpis
    assert "Profit Margin" in kpis


def test_report_export_returns_real_csv_and_audit_history_is_immutable(mysql_case):
    client, headers = _client(mysql_case, "admin")
    suffix = mysql_case["suffix"]
    code = f"IT-{suffix}"
    conn = _connect()
    cursor = conn.cursor()
    cursor.execute(
        """
        INSERT INTO projects_contracts
            (project_code, name, client_name, status, progress, contract_value)
        VALUES (%s, %s, 'Acceptance Client', 'Active', 30, 10000)
        """,
        (code, f"CSV project {code}"),
    )
    cursor.execute(
        """
        INSERT INTO reports_analytics
            (report_code, report_title, category, generated_date, status, summary_notes)
        VALUES (%s, 'Acceptance project export', 'Project', CURDATE(), 'Ready', 'Generated by MySQL acceptance test')
        """,
        (code, ),
    )
    report_id = cursor.lastrowid
    cursor.execute(
        """
        INSERT INTO audit_logs (actor_user_id, action, module_name, target_record, details, ip_address)
        VALUES (%s, 'ACCEPTANCE', 'Test', %s, 'Immutable audit row', '127.0.0.1')
        """,
        (mysql_case["users"]["admin"]["id"], f"IT-AUDIT-{suffix}"),
    )
    audit_id = cursor.lastrowid
    conn.commit()
    cursor.close()
    conn.close()

    exported = client.post(f"/admin/api/reports-analytics/{report_id}/download", headers=headers)
    assert exported.status_code == 200
    assert "text/csv" in exported.content_type
    assert "attachment;" in exported.headers.get("Content-Disposition", "")
    assert "project_code" in exported.get_data(as_text=True)
    assert code in exported.get_data(as_text=True)
    assert _db_row("SELECT downloads_count FROM reports_analytics WHERE id=%s", (report_id,))["downloads_count"] == 1

    deleted = client.delete(f"/admin/api/audit-logs/{audit_id}", headers=headers)
    assert deleted.status_code == 405
    assert _db_row("SELECT id FROM audit_logs WHERE id=%s", (audit_id,)) is not None


def test_project_isolation_blocks_cross_project_create_and_record_updates(mysql_case):
    pm_a, headers_a = _client(mysql_case, "pm_a")
    pm_b, headers_b = _client(mysql_case, "pm_b")
    code_a = mysql_case["projects"]["pm_a"]["code"]
    code_b = mysql_case["projects"]["pm_b"]["code"]
    own_task_code = f"OWN-{mysql_case['suffix']}"

    own_create = pm_a.post(
        "/operations/api/schedule-tasks",
        json={
            "task_code": own_task_code, "project_code": code_a,
            "task_title": "Assigned project task",
            "start_date": date.today().isoformat(), "due_date": date.today().isoformat(),
            "planned_pct": 25, "actual_pct": 10,
        },
        headers=headers_a,
    )
    assert own_create.status_code == 200, own_create.get_data(as_text=True)
    own_task = _db_row("SELECT id FROM ops_schedule_tasks WHERE task_code=%s", (own_task_code,))
    own_task_id = own_task["id"]
    assert pm_a.get(f"/operations/scheduling?project={code_a}").status_code == 200
    assert pm_a.get(f"/operations/scheduling?project={code_b}").status_code == 403

    own_update = pm_a.post(
        f"/operations/api/schedule-tasks/{own_task_id}/progress",
        json={"actual_pct": 35, "status": "In Progress"},
        headers=headers_a,
    )
    assert own_update.status_code == 200
    assert float(_db_row("SELECT actual_pct FROM ops_schedule_tasks WHERE id=%s", (own_task_id,))["actual_pct"]) == 35

    foreign_code = f"FOR-{mysql_case['suffix']}"
    conn = _connect()
    cursor = conn.cursor()
    cursor.execute(
        """
        INSERT INTO ops_schedule_tasks
            (task_code, project_code, wbs_code, task_title, owner_role, start_date, due_date)
        VALUES (%s, %s, '1.0', 'Foreign task', 'Planning Engineer', CURDATE(), CURDATE())
        """,
        (foreign_code, code_b),
    )
    foreign_task_id = cursor.lastrowid
    conn.commit()
    cursor.close()
    conn.close()

    blocked_create = pm_a.post(
        "/operations/api/schedule-tasks",
        json={
            "task_code": f"X-{mysql_case['suffix']}", "project_code": code_b,
            "task_title": "Attempted cross-project task",
            "start_date": date.today().isoformat(), "due_date": date.today().isoformat(),
            "planned_pct": 0, "actual_pct": 0,
        },
        headers=headers_a,
    )
    assert blocked_create.status_code == 403

    blocked_update = pm_a.post(
        f"/operations/api/schedule-tasks/{foreign_task_id}/progress",
        json={"actual_pct": 50, "status": "In Progress"},
        headers=headers_a,
    )
    assert blocked_update.status_code == 403

    allowed = pm_b.post(
        f"/operations/api/schedule-tasks/{foreign_task_id}/progress",
        json={"actual_pct": 50, "status": "In Progress"},
        headers=headers_b,
    )
    assert allowed.status_code == 200, allowed.get_data(as_text=True)
    assert float(_db_row("SELECT actual_pct FROM ops_schedule_tasks WHERE id=%s", (foreign_task_id,))["actual_pct"]) == 50


def test_material_request_quality_log_and_variation_workflows(mysql_case):
    client, headers = _client(mysql_case, "pm_a")
    project_code = mysql_case["projects"]["pm_a"]["code"]
    suffix = mysql_case["suffix"]

    material = client.post(
        "/operations/api/material-requests",
        json={
            "mr_no": f"MR-{suffix}", "project_code": project_code,
            "item_name": "Acceptance reinforcement", "unit": "tonnes",
            "qty": 2.5, "estimated_cost": 25000, "priority": "Normal",
        },
        headers=headers,
    )
    assert material.status_code == 200, material.get_data(as_text=True)
    mr = _db_row("SELECT id FROM ops_material_requests WHERE mr_no=%s", (f"MR-{suffix}",))
    bypass_po_issue = client.post(
        f"/operations/api/material-requests/{mr['id']}/status",
        json={"status": "PO Issued", "po_ref": f"PO-{suffix}"},
        headers=headers,
    )
    assert bypass_po_issue.status_code == 400

    mr_status = client.post(
        f"/operations/api/material-requests/{mr['id']}/status",
        json={"status": "Approved"},
        headers=headers,
    )
    assert mr_status.status_code == 200
    assert _db_row("SELECT status FROM ops_material_requests WHERE id=%s", (mr["id"],))["status"] == "Approved"
    reopen = client.post(
        f"/operations/api/material-requests/{mr['id']}/status",
        json={"status": "Pending"},
        headers=headers,
    )
    assert reopen.status_code == 400

    quality = client.post(
        "/operations/api/quality-safety",
        json={
            "log_no": f"QA-{suffix}", "project_code": project_code,
            "log_type": "Quality Check", "title": "Acceptance concrete cube test",
            "details": "Recorded in CI acceptance test.", "severity": "Low",
            "log_date": date.today().isoformat(),
        },
        headers=headers,
    )
    assert quality.status_code == 200, quality.get_data(as_text=True)
    log = _db_row("SELECT id FROM ops_quality_safety_logs WHERE log_no=%s", (f"QA-{suffix}",))
    quality_update = client.post(
        f"/operations/api/quality-safety/{log['id']}/status",
        json={"status": "In Progress"},
        headers=headers,
    )
    assert quality_update.status_code == 200
    assert _db_row("SELECT status FROM ops_quality_safety_logs WHERE id=%s", (log["id"],))["status"] == "In Progress"

    contract = client.post(
        "/operations/api/contracts",
        json={
            "contract_no": f"CT-{suffix}", "project_code": project_code,
            "contractor_name": "Acceptance Contractor", "scope_title": "Test scope",
            "contract_value": 100000, "start_date": date.today().isoformat(),
            "end_date": date.today().isoformat(), "status": "Active",
        },
        headers=headers,
    )
    assert contract.status_code == 200, contract.get_data(as_text=True)
    contract_id = _db_row("SELECT id FROM ops_contracts WHERE contract_no=%s", (f"CT-{suffix}",))["id"]
    vo = client.post(
        "/operations/api/vos",
        json={
            "vo_no": f"VO-{suffix}", "contract_id": contract_id,
            "title": "Acceptance variation", "reason": "CI workflow test",
            "amount_impact": 1000, "days_impact": 2,
        },
        headers=headers,
    )
    assert vo.status_code == 200, vo.get_data(as_text=True)
    vo_id = _db_row("SELECT id FROM ops_variation_orders WHERE vo_no=%s", (f"VO-{suffix}",))["id"]
    approved = client.post(
        f"/operations/api/vos/{vo_id}/status",
        json={"status": "Approved"},
        headers=headers,
    )
    assert approved.status_code == 200
    assert _db_row("SELECT status FROM ops_variation_orders WHERE id=%s", (vo_id,))["status"] == "Approved"
    reopen_vo = client.post(
        f"/operations/api/vos/{vo_id}/status",
        json={"status": "Pending"},
        headers=headers,
    )
    assert reopen_vo.status_code == 400
    reverse_decision = client.post(
        f"/operations/api/vos/{vo_id}/status",
        json={"status": "Rejected"},
        headers=headers,
    )
    assert reverse_decision.status_code == 409




def test_procurement_rfq_competitive_quotes_po_and_partial_goods_receipt(mysql_case):
    client, headers = _client(mysql_case, "pm_a")
    project_code = mysql_case["projects"]["pm_a"]["code"]
    suffix = mysql_case["suffix"]
    due_date = date.today() + timedelta(days=14)
    valid_until = date.today() + timedelta(days=30)

    connection = _connect()
    cursor = connection.cursor()
    suppliers = []
    try:
        for label in ("A", "B"):
            cursor.execute(
                """
                INSERT INTO contractors_suppliers
                    (name, type, contact, email, status, notes)
                VALUES (%s, 'Supplier', %s, %s, 'Active', %s)
                """,
                (
                    f"Acceptance Supplier {label} {suffix}",
                    f"0300000{len(suppliers):04d}",
                    f"supplier-{label}-{suffix}@example.invalid",
                    "Created by the procurement workflow acceptance test.",
                ),
            )
            suppliers.append(cursor.lastrowid)
        connection.commit()
    finally:
        cursor.close()
        connection.close()

    material = client.post(
        "/operations/api/material-requests",
        json={
            "mr_no": f"MR-SUP-{suffix}",
            "project_code": project_code,
            "item_name": "Acceptance reinforcement bar",
            "unit": "tonnes",
            "qty": "10.00",
            "estimated_cost": "125000.00",
            "priority": "Urgent",
        },
        headers=headers,
    )
    assert material.status_code == 200, material.get_data(as_text=True)
    mr_id = _db_row(
        "SELECT id FROM ops_material_requests WHERE mr_no = %s",
        (f"MR-SUP-{suffix}",),
    )["id"]

    approval = client.post(
        f"/operations/api/material-requests/{mr_id}/status",
        json={"status": "Approved"},
        headers=headers,
    )
    assert approval.status_code == 200, approval.get_data(as_text=True)

    # A rejected/unapproved request cannot enter competitive sourcing.
    other_mr = client.post(
        "/operations/api/material-requests",
        json={
            "mr_no": f"MR-NOAPPROVE-{suffix}", "project_code": project_code,
            "item_name": "Unapproved item", "unit": "Nos", "qty": 1,
            "estimated_cost": 100, "priority": "Normal",
        },
        headers=headers,
    )
    assert other_mr.status_code == 200
    other_id = _db_row("SELECT id FROM ops_material_requests WHERE mr_no=%s", (f"MR-NOAPPROVE-{suffix}",))["id"]
    premature_rfq = client.post(
        f"/operations/api/material-requests/{other_id}/rfq",
        json={"rfq_no": f"RFQ-BLOCK-{suffix}", "quote_due_date": due_date.isoformat()},
        headers=headers,
    )
    assert premature_rfq.status_code == 409

    rfq = client.post(
        f"/operations/api/material-requests/{mr_id}/rfq",
        json={"rfq_no": f"RFQ-{suffix}", "quote_due_date": due_date.isoformat()},
        headers=headers,
    )
    assert rfq.status_code == 200, rfq.get_data(as_text=True)
    rfq_id = rfq.get_json()["id"]
    assert _db_row("SELECT status FROM ops_material_requests WHERE id=%s", (mr_id,))["status"] == "RFQ Issued"

    quote_a = client.post(
        f"/operations/api/rfqs/{rfq_id}/quotations",
        json={
            "quote_no": f"Q-A-{suffix}", "supplier_id": suppliers[0],
            "quoted_qty": "10.00", "unit_price": "12000.00", "tax_percent": "17.00",
            "delivery_days": 6, "valid_until": valid_until.isoformat(),
            "payment_terms": "30 days", "notes": "Higher evaluated price.",
        },
        headers=headers,
    )
    assert quote_a.status_code == 200, quote_a.get_data(as_text=True)
    quote_b = client.post(
        f"/operations/api/rfqs/{rfq_id}/quotations",
        json={
            "quote_no": f"Q-B-{suffix}", "supplier_id": suppliers[1],
            "quoted_qty": "10.00", "unit_price": "10000.00", "tax_percent": "17.00",
            "delivery_days": 8, "valid_until": valid_until.isoformat(),
            "payment_terms": "15 days", "notes": "Best evaluated price.",
        },
        headers=headers,
    )
    assert quote_b.status_code == 200, quote_b.get_data(as_text=True)
    quote_b_id = quote_b.get_json()["id"]

    too_small = client.post(
        f"/operations/api/rfqs/{rfq_id}/quotations",
        json={
            "quote_no": f"Q-SHORT-{suffix}", "supplier_id": suppliers[0],
            "quoted_qty": "9.00", "unit_price": "9000.00", "tax_percent": "0",
            "delivery_days": 2, "valid_until": valid_until.isoformat(),
        },
        headers=headers,
    )
    assert too_small.status_code == 400

    awarded = client.post(
        f"/operations/api/rfqs/{rfq_id}/award",
        json={"quotation_id": quote_b_id, "po_no": f"PO-{suffix}"},
        headers=headers,
    )
    assert awarded.status_code == 200, awarded.get_data(as_text=True)
    po_id = awarded.get_json()["id"]
    assert awarded.get_json()["total_amount"] == "117000.00"
    assert _db_row("SELECT status FROM ops_procurement_rfqs WHERE id=%s", (rfq_id,))["status"] == "Awarded"
    assert _db_row("SELECT status FROM ops_supplier_quotations WHERE id=%s", (quote_b_id,))["status"] == "Selected"
    quote_a_id = quote_a.get_json()["id"]
    assert _db_row("SELECT status FROM ops_supplier_quotations WHERE id=%s", (quote_a_id,))["status"] == "Not Selected"
    assert _db_row("SELECT status, po_ref FROM ops_material_requests WHERE id=%s", (mr_id,))["status"] == "PO Issued"

    late_quote = client.post(
        f"/operations/api/rfqs/{rfq_id}/quotations",
        json={
            "quote_no": f"Q-LATE-{suffix}", "supplier_id": suppliers[0],
            "quoted_qty": "10", "unit_price": "9000", "tax_percent": "0",
            "delivery_days": 3, "valid_until": valid_until.isoformat(),
        },
        headers=headers,
    )
    assert late_quote.status_code == 409

    first_receipt = client.post(
        f"/operations/api/purchase-orders/{po_id}/goods-receipts",
        json={
            "grn_no": f"GRN-1-{suffix}", "delivery_note": f"DN-1-{suffix}",
            "quantity_received": "6.00", "quantity_accepted": "5.00",
            "quantity_rejected": "1.00", "notes": "One tonne rejected during inspection.",
        },
        headers=headers,
    )
    assert first_receipt.status_code == 200, first_receipt.get_data(as_text=True)
    assert first_receipt.get_json()["purchase_order_status"] == "Partially Received"

    po_item = _db_row(
        "SELECT id, inventory_item_id, received_qty FROM ops_purchase_order_items WHERE po_id=%s",
        (po_id,),
    )
    assert float(po_item["received_qty"]) == 5.0
    stock = _db_row(
        "SELECT stock_qty, project_code FROM ops_inventory_items WHERE id=%s",
        (po_item["inventory_item_id"],),
    )
    assert float(stock["stock_qty"]) == 5.0
    assert stock["project_code"] == project_code
    assert _db_row(
        "SELECT COUNT(*) AS movements FROM ops_inventory_movements WHERE item_id=%s AND movement_type='Receipt'",
        (po_item["inventory_item_id"],),
    )["movements"] == 1

    second_receipt = client.post(
        f"/operations/api/purchase-orders/{po_id}/goods-receipts",
        json={
            "grn_no": f"GRN-2-{suffix}", "delivery_note": f"DN-2-{suffix}",
            "quantity_received": "5.00", "quantity_accepted": "5.00",
            "quantity_rejected": "0.00", "notes": "Replacement delivery accepted.",
        },
        headers=headers,
    )
    assert second_receipt.status_code == 200, second_receipt.get_data(as_text=True)
    assert second_receipt.get_json()["purchase_order_status"] == "Received"
    assert float(_db_row("SELECT stock_qty FROM ops_inventory_items WHERE id=%s", (po_item["inventory_item_id"],))["stock_qty"]) == 10.0
    assert float(_db_row("SELECT received_qty FROM ops_purchase_order_items WHERE id=%s", (po_item["id"],))["received_qty"]) == 10.0
    assert _db_row("SELECT status FROM ops_material_requests WHERE id=%s", (mr_id,))["status"] == "Received"
    assert _db_row("SELECT status FROM ops_purchase_orders WHERE id=%s", (po_id,))["status"] == "Received"
    assert _db_row(
        "SELECT COUNT(*) AS movements FROM ops_inventory_movements WHERE item_id=%s AND movement_type='Receipt'",
        (po_item["inventory_item_id"],),
    )["movements"] == 2

    excess = client.post(
        f"/operations/api/purchase-orders/{po_id}/goods-receipts",
        json={
            "grn_no": f"GRN-EXCESS-{suffix}", "quantity_received": "0.01",
            "quantity_accepted": "0.01", "quantity_rejected": "0",
        },
        headers=headers,
    )
    assert excess.status_code == 409

    invoice_payload = {
        "supplier_invoice_no": f"SUPINV-{suffix}",
        "invoice_amount": "117000.00",
        "invoice_date": date.today().isoformat(),
        "due_date": (date.today() + timedelta(days=30)).isoformat(),
        "notes": "Supplier invoice matched to the fully accepted purchase order.",
    }
    # Procurement Managers cannot self-authorize invoice matching; the
    # dedicated invoice-match permission belongs to Procurement Officers.
    forbidden_match = client.post(
        f"/operations/api/purchase-orders/{po_id}/supplier-invoice",
        json=invoice_payload,
        headers=headers,
    )
    assert forbidden_match.status_code == 403

    admin_client, admin_headers = _client(mysql_case, "admin")
    matched = admin_client.post(
        f"/operations/api/purchase-orders/{po_id}/supplier-invoice",
        json=invoice_payload,
        headers=admin_headers,
    )
    assert matched.status_code == 200, matched.get_data(as_text=True)
    invoice_id = matched.get_json()["id"]
    finance_id = matched.get_json()["finance_transaction_id"]
    assert matched.get_json()["status"] == "Matched"
    finance_entry = _db_row(
        "SELECT entry_type, category, amount, status FROM finance_transactions WHERE id=%s",
        (finance_id,),
    )
    assert finance_entry["entry_type"] == "Expense"
    assert finance_entry["category"] == "Materials Procurement"
    assert float(finance_entry["amount"]) == 117000.0
    assert finance_entry["status"] == "Pending"
    assert _db_row(
        "SELECT status, finance_transaction_id FROM ops_supplier_invoices WHERE id=%s",
        (invoice_id,),
    )["status"] == "Matched"

    duplicate_match = admin_client.post(
        f"/operations/api/purchase-orders/{po_id}/supplier-invoice",
        json={**invoice_payload, "supplier_invoice_no": f"SUPINV-DUP-{suffix}"},
        headers=admin_headers,
    )
    assert duplicate_match.status_code == 409

    cleared = admin_client.post(
        f"/admin/api/finance-transactions/{finance_id}/clear",
        headers=admin_headers,
    )
    assert cleared.status_code == 200, cleared.get_data(as_text=True)
    assert cleared.get_json()["supplier_invoice_paid"] is True
    assert _db_row("SELECT status FROM finance_transactions WHERE id=%s", (finance_id,))["status"] == "Cleared"
    assert _db_row("SELECT status FROM ops_supplier_invoices WHERE id=%s", (invoice_id,))["status"] == "Paid"




def test_weighted_wbs_hierarchy_and_predecessor_controls(mysql_case):
    client_a, headers_a = _client(mysql_case, "pm_a")
    client_b, headers_b = _client(mysql_case, "pm_b")
    code_a = mysql_case["projects"]["pm_a"]["code"]
    code_b = mysql_case["projects"]["pm_b"]["code"]
    suffix = mysql_case["suffix"]
    today = date.today()
    tomorrow = today + timedelta(days=1)

    root_a = client_a.post(
        "/operations/api/wbs-nodes",
        json={
            "project_code": code_a, "wbs_code": "1",
            "node_name": "Substructure", "weight_percent": "60",
        },
        headers=headers_a,
    )
    assert root_a.status_code == 200, root_a.get_data(as_text=True)
    root_a_id = root_a.get_json()["id"]

    root_b = client_a.post(
        "/operations/api/wbs-nodes",
        json={
            "project_code": code_a, "wbs_code": "2",
            "node_name": "Superstructure", "weight_percent": "40",
        },
        headers=headers_a,
    )
    assert root_b.status_code == 200, root_b.get_data(as_text=True)
    root_b_id = root_b.get_json()["id"]

    over_allocated_root = client_a.post(
        "/operations/api/wbs-nodes",
        json={
            "project_code": code_a, "wbs_code": "3",
            "node_name": "External Works", "weight_percent": "0.01",
        },
        headers=headers_a,
    )
    assert over_allocated_root.status_code == 409

    foreign_node = client_a.post(
        "/operations/api/wbs-nodes",
        json={
            "project_code": code_b, "wbs_code": "1",
            "node_name": "Foreign WBS", "weight_percent": "100",
        },
        headers=headers_a,
    )
    assert foreign_node.status_code == 403

    child_a = client_a.post(
        "/operations/api/wbs-nodes",
        json={
            "project_code": code_a, "parent_id": root_a_id, "wbs_code": "1.1",
            "node_name": "Foundations", "weight_percent": "100",
        },
        headers=headers_a,
    )
    assert child_a.status_code == 200, child_a.get_data(as_text=True)
    child_a_id = child_a.get_json()["id"]

    child_b = client_a.post(
        "/operations/api/wbs-nodes",
        json={
            "project_code": code_a, "parent_id": root_b_id, "wbs_code": "2.1",
            "node_name": "Frame", "weight_percent": "100",
        },
        headers=headers_a,
    )
    assert child_b.status_code == 200, child_b.get_data(as_text=True)
    child_b_id = child_b.get_json()["id"]

    over_allocated_child = client_a.post(
        "/operations/api/wbs-nodes",
        json={
            "project_code": code_a, "parent_id": root_a_id, "wbs_code": "1.2",
            "node_name": "Ground Beams", "weight_percent": "0.01",
        },
        headers=headers_a,
    )
    assert over_allocated_child.status_code == 409

    invalid_parent_update = client_a.post(
        f"/operations/api/wbs-nodes/{root_a_id}/update",
        json={"node_name": "Substructure", "weight_percent": "61", "sort_order": 0},
        headers=headers_a,
    )
    assert invalid_parent_update.status_code == 409

    parent_task = client_a.post(
        "/operations/api/schedule-tasks",
        json={
            "task_code": f"WBS-PARENT-{suffix}", "project_code": code_a,
            "wbs_node_id": root_a_id, "weight_percent": "100",
            "task_title": "Invalid parent-level assignment",
            "start_date": today.isoformat(), "due_date": tomorrow.isoformat(),
        },
        headers=headers_a,
    )
    assert parent_task.status_code == 409

    task_a = client_a.post(
        "/operations/api/schedule-tasks",
        json={
            "task_code": f"WBS-TASK-A-{suffix}", "project_code": code_a,
            "wbs_node_id": child_a_id, "weight_percent": "100",
            "task_title": "Foundation works", "owner_role": "Site Engineer",
            "start_date": today.isoformat(), "due_date": tomorrow.isoformat(),
            "planned_pct": "80", "actual_pct": "50",
        },
        headers=headers_a,
    )
    assert task_a.status_code == 200, task_a.get_data(as_text=True)
    task_a_id = task_a.get_json()["id"]

    over_weighted_task = client_a.post(
        "/operations/api/schedule-tasks",
        json={
            "task_code": f"WBS-TASK-A2-{suffix}", "project_code": code_a,
            "wbs_node_id": child_a_id, "weight_percent": "0.01",
            "task_title": "Over-weighted second activity",
            "start_date": today.isoformat(), "due_date": tomorrow.isoformat(),
            "planned_pct": "0", "actual_pct": "0",
        },
        headers=headers_a,
    )
    assert over_weighted_task.status_code == 409

    task_b = client_a.post(
        "/operations/api/schedule-tasks",
        json={
            "task_code": f"WBS-TASK-B-{suffix}", "project_code": code_a,
            "wbs_node_id": child_b_id, "weight_percent": "100",
            "predecessor_task_id": task_a_id,
            "task_title": "Superstructure frame", "owner_role": "Site Engineer",
            "start_date": tomorrow.isoformat(), "due_date": (tomorrow + timedelta(days=2)).isoformat(),
            "planned_pct": "60", "actual_pct": "0",
        },
        headers=headers_a,
    )
    assert task_b.status_code == 200, task_b.get_data(as_text=True)
    task_b_id = task_b.get_json()["id"]

    # A WBS node in project B cannot be edited through project A's session.
    foreign_root = client_b.post(
        "/operations/api/wbs-nodes",
        json={
            "project_code": code_b, "wbs_code": "9",
            "node_name": "Project B WBS", "weight_percent": "100",
        },
        headers=headers_b,
    )
    assert foreign_root.status_code == 200, foreign_root.get_data(as_text=True)
    blocked_foreign_update = client_a.post(
        f"/operations/api/wbs-nodes/{foreign_root.get_json()['id']}/update",
        json={"node_name": "Tampered", "weight_percent": "100", "sort_order": 0},
        headers=headers_a,
    )
    assert blocked_foreign_update.status_code == 403

    foreign_root_id = foreign_root.get_json()["id"]

    # The database independently rejects cross-project references, even if a
    # future application route accidentally omits the project-scope predicate.
    def assert_project_fk_rejects(sql, parameters):
        connection = _connect()
        cursor = connection.cursor()
        try:
            with pytest.raises(Exception) as raised:
                cursor.execute(sql, parameters)
            assert getattr(raised.value, "errno", None) == 1452
            connection.rollback()
        finally:
            cursor.close()
            connection.close()

    assert_project_fk_rejects(
        """
        INSERT INTO ops_wbs_nodes
            (project_code, wbs_code, node_name, parent_id, weight_percent)
        VALUES (%s, %s, 'Cross-project child', %s, 100)
        """,
        (code_a, f"99-{suffix}", foreign_root_id),
    )
    assert_project_fk_rejects(
        """
        UPDATE ops_schedule_tasks
        SET wbs_node_id = %s
        WHERE id = %s AND project_code = %s
        """,
        (foreign_root_id, task_a_id, code_a),
    )

    foreign_task = client_b.post(
        "/operations/api/schedule-tasks",
        json={
            "task_code": f"FOREIGN-PREDECESSOR-{suffix}",
            "project_code": code_b,
            "wbs_node_id": foreign_root_id,
            "weight_percent": "100",
            "task_title": "Project B predecessor fixture",
            "owner_role": "Planning Engineer",
            "start_date": today.isoformat(),
            "due_date": tomorrow.isoformat(),
            "planned_pct": "100",
            "actual_pct": "100",
        },
        headers=headers_b,
    )
    assert foreign_task.status_code == 200, foreign_task.get_data(as_text=True)
    assert_project_fk_rejects(
        """
        UPDATE ops_schedule_tasks
        SET predecessor_task_id = %s
        WHERE id = %s AND project_code = %s
        """,
        (foreign_task.get_json()["id"], task_b_id, code_a),
    )

    blocked_successor_progress = client_a.post(
        f"/operations/api/schedule-tasks/{task_b_id}/progress",
        json={"actual_pct": "25"},
        headers=headers_a,
    )
    assert blocked_successor_progress.status_code == 409

    predecessor_complete = client_a.post(
        f"/operations/api/schedule-tasks/{task_a_id}/progress",
        json={"actual_pct": "100"},
        headers=headers_a,
    )
    assert predecessor_complete.status_code == 200, predecessor_complete.get_data(as_text=True)

    successor_progress = client_a.post(
        f"/operations/api/schedule-tasks/{task_b_id}/progress",
        json={"actual_pct": "25"},
        headers=headers_a,
    )
    assert successor_progress.status_code == 200, successor_progress.get_data(as_text=True)

    # A completed predecessor cannot be reopened while a dependent successor
    # has started; this prevents an internally inconsistent schedule.
    reopen_predecessor = client_a.post(
        f"/operations/api/schedule-tasks/{task_a_id}/progress",
        json={"actual_pct": "90"},
        headers=headers_a,
    )
    assert reopen_predecessor.status_code == 409

    blocked_parent_delete = client_a.delete(
        f"/operations/api/wbs-nodes/{root_a_id}",
        headers=headers_a,
    )
    assert blocked_parent_delete.status_code == 409

    # 60% * 100% + 40% * 25% = 70% actual.
    # 60% * 80% + 40% * 60% = 72% planned.
    page = client_a.get(f"/operations/scheduling?project={code_a}")
    assert page.status_code == 200
    body = page.get_data(as_text=True)
    assert "Foundations" in body and "Superstructure" in body
    assert "72.0%" in body and "70.0%" in body

    dashboard = client_a.get(f"/operations/dashboard?project={code_a}")
    assert dashboard.status_code == 200




def test_legacy_schedule_tasks_are_preserved_until_mapped_to_wbs(mysql_case):
    client, headers = _client(mysql_case, "pm_a")
    project_code = mysql_case["projects"]["pm_a"]["code"]
    suffix = mysql_case["suffix"]
    today = date.today()
    due = today + timedelta(days=3)

    legacy = client.post(
        "/operations/api/schedule-tasks",
        json={
            "task_code": f"LEGACY-WBS-{suffix}", "project_code": project_code,
            "wbs_code": "1.0", "task_title": "Existing legacy schedule task",
            "start_date": today.isoformat(), "due_date": due.isoformat(),
            "planned_pct": "45", "actual_pct": "30",
        },
        headers=headers,
    )
    assert legacy.status_code == 200, legacy.get_data(as_text=True)
    legacy_task_id = legacy.get_json()["id"]

    root = client.post(
        "/operations/api/wbs-nodes",
        json={
            "project_code": project_code, "wbs_code": "1",
            "node_name": "Main Works", "weight_percent": "100",
        },
        headers=headers,
    )
    assert root.status_code == 200, root.get_data(as_text=True)

    leaf = client.post(
        "/operations/api/wbs-nodes",
        json={
            "project_code": project_code, "parent_id": root.get_json()["id"],
            "wbs_code": "1.1", "node_name": "Existing Work Package",
            "weight_percent": "100",
        },
        headers=headers,
    )
    assert leaf.status_code == 200, leaf.get_data(as_text=True)

    before_assignment = client.get(f"/operations/scheduling?project={project_code}")
    assert before_assignment.status_code == 200
    before_body = before_assignment.get_data(as_text=True)
    assert "existing schedule task(s) still need WBS assignment" in before_body
    assert "WBS Baseline Projects</div><div class=\"kpi-val\">0</div>" in before_body

    blocked_parent_assignment = client.post(
        f"/operations/api/schedule-tasks/{legacy_task_id}/assign-wbs",
        json={"wbs_node_id": root.get_json()["id"], "weight_percent": "100"},
        headers=headers,
    )
    assert blocked_parent_assignment.status_code == 409

    assigned = client.post(
        f"/operations/api/schedule-tasks/{legacy_task_id}/assign-wbs",
        json={"wbs_node_id": leaf.get_json()["id"], "weight_percent": "100"},
        headers=headers,
    )
    assert assigned.status_code == 200, assigned.get_data(as_text=True)

    stored = _db_row(
        "SELECT wbs_node_id, wbs_code, weight_percent FROM ops_schedule_tasks WHERE id=%s",
        (legacy_task_id,),
    )
    assert stored["wbs_node_id"] == leaf.get_json()["id"]
    assert stored["wbs_code"] == "1.1"
    assert float(stored["weight_percent"]) == 100.0

    after_assignment = client.get(f"/operations/scheduling?project={project_code}")
    assert after_assignment.status_code == 200
    after_body = after_assignment.get_data(as_text=True)
    assert "45.0%" in after_body and "30.0%" in after_body
    assert "still need WBS assignment" not in after_body




def test_department_crud_protects_employee_references_and_writes_audit(mysql_case):
    client, headers = _client(mysql_case, "admin")
    suffix = mysql_case["suffix"]
    original_name = f"Acceptance Department {suffix}"
    renamed_name = f"Acceptance Dept Renamed {suffix}"
    employee_code = f"DEPT-{suffix}"

    created = client.post(
        "/admin/departments",
        data={
            "form_type": "save_department",
            "department_name": original_name,
            "department_head": "Acceptance Department Lead",
            "description": "Created by department lifecycle acceptance test.",
            "is_active": "on",
        },
        headers=headers,
    )
    assert created.status_code == 302
    department = _db_row(
        "SELECT id, department_name, status FROM departments WHERE department_name=%s",
        (original_name,),
    )
    assert department and department["status"] == "Active"
    department_id = department["id"]

    connection = _connect()
    cursor = connection.cursor()
    try:
        cursor.execute(
            """
            INSERT INTO employees
                (employee_code, full_name, department, designation, status)
            VALUES (%s, %s, %s, %s, 'Active')
            """,
            (employee_code, f"Acceptance Department Employee {suffix}", original_name, "Coordinator"),
        )
        connection.commit()
    finally:
        cursor.close()
        connection.close()

    blocked_delete = client.delete(
        f"/admin/api/departments/{department_id}",
        headers={**headers, "Accept": "application/json"},
    )
    assert blocked_delete.status_code == 409
    assert blocked_delete.get_json()["ok"] is False
    assert _db_row("SELECT id FROM departments WHERE id=%s", (department_id,)) is not None

    updated = client.post(
        "/admin/departments",
        data={
            "form_type": "save_department",
            "dept_id": str(department_id),
            "department_name": renamed_name,
            "department_head": "Acceptance Department Lead",
            "description": "Renamed with employee reference migration.",
            "is_active": "on",
        },
        headers=headers,
    )
    assert updated.status_code == 302
    assert _db_row(
        "SELECT department FROM employees WHERE employee_code=%s",
        (employee_code,),
    )["department"] == renamed_name
    assert _db_row(
        "SELECT department_name FROM departments WHERE id=%s",
        (department_id,),
    )["department_name"] == renamed_name

    audit = _db_row(
        """
        SELECT COUNT(*) AS total
        FROM audit_logs
        WHERE target_record = %s
          AND action IN ('CREATE_DEPARTMENT', 'UPDATE_DEPARTMENT')
        """,
        (str(department_id),),
    )
    assert int(audit["total"]) >= 2

    connection = _connect()
    cursor = connection.cursor()
    try:
        cursor.execute(
            "UPDATE employees SET department = 'General' WHERE employee_code = %s",
            (employee_code,),
        )
        connection.commit()
    finally:
        cursor.close()
        connection.close()

    deleted = client.delete(
        f"/admin/api/departments/{department_id}",
        headers={**headers, "Accept": "application/json"},
    )
    assert deleted.status_code == 200, deleted.get_data(as_text=True)
    assert deleted.get_json()["ok"] is True
    assert _db_row("SELECT id FROM departments WHERE id=%s", (department_id,)) is None

    delete_audit = _db_row(
        "SELECT COUNT(*) AS total FROM audit_logs WHERE target_record=%s AND action='DELETE_DEPARTMENT'",
        (str(department_id),),
    )
    assert int(delete_audit["total"]) == 1


def test_concurrent_inventory_issues_are_serialized_and_never_go_negative(mysql_case):
    project_code = mysql_case["projects"]["pm_a"]["code"]
    sku_code = f"SKU-{mysql_case['suffix']}"
    owner_client, owner_headers = _client(mysql_case, "pm_a")
    created = owner_client.post(
        "/operations/api/inventory",
        json={
            "sku_code": sku_code, "project_code": project_code,
            "item_name": "Concurrent test stock", "category": "Material",
            "unit": "Nos", "stock_qty": 12, "reorder_level": 0,
            "warehouse_loc": "Acceptance store",
        },
        headers=owner_headers,
    )
    assert created.status_code == 200, created.get_data(as_text=True)
    item_id = _db_row("SELECT id FROM ops_inventory_items WHERE sku_code=%s", (sku_code,))["id"]
    assert owner_client.get(f"/operations/inventory?project={project_code}").status_code == 200
    assert owner_client.get(f"/operations/inventory?project={mysql_case['projects']['pm_b']['code']}").status_code == 403

    def issue_once(_):
        client, headers = _client(mysql_case, "pm_a")
        return client.post(
            f"/operations/api/inventory/{item_id}/adjust",
            json={"mode": "issue", "qty": 1},
            headers=headers,
        )

    with ThreadPoolExecutor(max_workers=12) as pool:
        responses = list(pool.map(issue_once, range(12)))
    assert all(response.status_code == 200 for response in responses), [
        (response.status_code, response.get_data(as_text=True)) for response in responses
    ]
    opening = _db_row(
        "SELECT movement_type, quantity, quantity_before, quantity_after FROM ops_inventory_movements WHERE item_id=%s ORDER BY id LIMIT 1",
        (item_id,),
    )
    assert opening["movement_type"] == "Opening"
    assert float(opening["quantity"]) == 12
    assert float(opening["quantity_before"]) == 0
    assert float(opening["quantity_after"]) == 12

    final_stock = _db_row("SELECT stock_qty FROM ops_inventory_items WHERE id=%s", (item_id,))["stock_qty"]
    assert float(final_stock) == 0

    client, headers = _client(mysql_case, "pm_a")
    over_issue = client.post(
        f"/operations/api/inventory/{item_id}/adjust",
        json={"mode": "issue", "qty": 1},
        headers=headers,
    )
    assert over_issue.status_code == 409
    assert float(_db_row("SELECT stock_qty FROM ops_inventory_items WHERE id=%s", (item_id,))["stock_qty"]) == 0
    movement_summary = _db_row(
        """
        SELECT COUNT(*) AS movement_count,
               SUM(CASE WHEN movement_type='Issue' THEN 1 ELSE 0 END) AS issue_count
        FROM ops_inventory_movements WHERE item_id=%s
        """,
        (item_id,),
    )
    last_issue = _db_row(
        "SELECT quantity_after FROM ops_inventory_movements WHERE item_id=%s AND movement_type='Issue' ORDER BY id DESC LIMIT 1",
        (item_id,),
    )
    assert movement_summary["movement_count"] == 13
    assert movement_summary["issue_count"] == 12
    assert float(last_issue["quantity_after"]) == 0
    audit_count = _db_row(
        "SELECT COUNT(*) AS cnt FROM audit_logs WHERE target_record=%s AND action IN ('OPS_INV_CREATE','OPS_INV_ADJUST')",
        (sku_code,),
    )["cnt"]
    assert audit_count == 13


def test_inventory_count_adjustment_requires_reason_and_is_audited(mysql_case):
    client, headers = _client(mysql_case, "pm_a")
    suffix = mysql_case["suffix"]
    project_code = mysql_case["projects"]["pm_a"]["code"]
    sku_code = f"COUNT-{suffix}"
    create = client.post(
        "/operations/api/inventory",
        json={
            "sku_code": sku_code, "project_code": project_code,
            "item_name": "Count adjustment material", "stock_qty": "10.00",
            "reorder_level": "1.00",
        },
        headers=headers,
    )
    assert create.status_code == 200, create.get_data(as_text=True)
    item_id = create.get_json()["item_id"]

    missing_reason = client.post(
        f"/operations/api/inventory/{item_id}/adjust",
        json={"mode": "set", "qty": "8.00"},
        headers=headers,
    )
    assert missing_reason.status_code == 400

    adjustment = client.post(
        f"/operations/api/inventory/{item_id}/adjust",
        json={
            "mode": "set", "qty": "8.00",
            "reason": "Physical cycle count confirmed by the store officer",
            "reference_no": f"CC-{suffix}",
        },
        headers=headers,
    )
    assert adjustment.status_code == 200, adjustment.get_data(as_text=True)
    ledger = _db_row(
        "SELECT movement_type, quantity, quantity_before, quantity_after, reason, reference_no "
        "FROM ops_inventory_movements WHERE item_id=%s ORDER BY id DESC LIMIT 1",
        (item_id,),
    )
    assert ledger["movement_type"] == "Adjustment"
    assert float(ledger["quantity"]) == 2
    assert float(ledger["quantity_before"]) == 10
    assert float(ledger["quantity_after"]) == 8
    assert ledger["reference_no"] == f"CC-{suffix}"
    assert ledger["reason"].startswith("Physical cycle count")
    page = client.get(f"/operations/inventory?project={project_code}")
    assert page.status_code == 200
    assert "Recent Stock Movements" in page.get_data(as_text=True)
    assert sku_code in page.get_data(as_text=True)


def test_security_flag_is_a_review_state_not_a_network_block(mysql_case):
    client, headers = _client(mysql_case, "admin")
    suffix = mysql_case["suffix"]
    conn = _connect()
    cursor = conn.cursor()
    cursor.execute(
        """
        INSERT INTO security_monitoring_events
            (event_code, event_type, username, ip_address, description, severity, status)
        VALUES (%s, 'Suspicious Activity', 'tester', '192.0.2.10',
                'Acceptance security event', 'Medium', 'Open')
        """,
        (f"IT-{suffix}",),
    )
    event_id = cursor.lastrowid
    conn.commit()
    cursor.close()
    conn.close()

    response = client.post(f"/admin/api/security-access/{event_id}/flag", headers=headers)
    assert response.status_code == 200
    assert response.get_json()["network_enforced"] is False
    assert _db_row("SELECT status FROM security_monitoring_events WHERE id=%s", (event_id,))["status"] == "Monitoring"


def test_audit_create_api_is_disabled_and_backup_provider_endpoints_are_explicitly_unavailable(mysql_case):
    client, headers = _client(mysql_case, "admin")
    manual_audit = client.post(
        "/admin/api/audit-logs",
        json={
            "module_name": "Acceptance", "action": "Manual",
            "target_record": "manual", "description": "Should be rejected.",
        },
        headers=headers,
    )
    assert manual_audit.status_code == 405

    create_backup = client.post(
        "/admin/api/backup-restore/create",
        json={"backup_type": "Full Database", "storage_target": "S3 Vault"},
        headers=headers,
    )
    restore_backup = client.post(
        "/admin/api/backup-restore/restore",
        json={"id": 1, "confirm_text": "RESTORE"},
        headers=headers,
    )
    assert create_backup.status_code == 501
    assert restore_backup.status_code == 501

    assert client.get("/admin/audit-logs").status_code == 200
    backup_page = client.get("/admin/backup-restore")
    assert backup_page.status_code == 200
    html = backup_page.get_data(as_text=True)
    assert "Restore unavailable" in html or "Restore Unavailable" in html
    assert "backupModal" not in html


def test_parallel_schedule_page_reads_preserve_project_isolation(mysql_case):
    code_a = mysql_case["projects"]["pm_a"]["code"]
    code_b = mysql_case["projects"]["pm_b"]["code"]

    def read_as(user_key, own_code, foreign_code):
        client, _ = _client(mysql_case, user_key)
        response = client.get(f"/operations/scheduling?project={own_code}")
        return response.status_code, response.get_data(as_text=True), foreign_code

    jobs = [("pm_a", code_a, code_b)] * 12 + [("pm_b", code_b, code_a)] * 12
    with ThreadPoolExecutor(max_workers=24) as pool:
        results = list(pool.map(lambda args: read_as(*args), jobs))

    for status_code, html, foreign_code in results:
        assert status_code == 200
        assert foreign_code not in html



def test_schedule_status_is_derived_from_progress_and_due_date(mysql_case):
    client, headers = _client(mysql_case, "pm_a")
    suffix = mysql_case["suffix"]
    project_code = mysql_case["projects"]["pm_a"]["code"]
    today = date.today().isoformat()

    created = client.post(
        "/operations/api/schedule-tasks",
        json={
            "task_code": f"SCH-C-{suffix}", "project_code": project_code,
            "task_title": "Completed task status check", "start_date": today,
            "due_date": today, "planned_pct": 80, "actual_pct": 100,
            "status": "Not Started",
        },
        headers=headers,
    )
    assert created.status_code == 200, created.get_data(as_text=True)
    assert created.get_json()["status"] == "Completed"
    task = _db_row("SELECT id, status FROM ops_schedule_tasks WHERE task_code=%s", (f"SCH-C-{suffix}",))
    assert task["status"] == "Completed"

    updated = client.post(
        f"/operations/api/schedule-tasks/{task['id']}/progress",
        json={"actual_pct": 50, "status": "Completed"},
        headers=headers,
    )
    assert updated.status_code == 200, updated.get_data(as_text=True)
    assert updated.get_json()["status"] == "In Progress"
    assert _db_row("SELECT status FROM ops_schedule_tasks WHERE id=%s", (task["id"],))["status"] == "In Progress"



def test_administrator_role_change_revokes_existing_user_session(mysql_case):
    admin_client, admin_headers = _client(mysql_case, "admin")
    old_user_client, _ = _client(mysql_case, "pm_a")
    target_id = mysql_case["users"]["pm_a"]["id"]

    changed = admin_client.post(
        "/admin/user-management",
        data={
            "action_type": "update",
            "user_id": str(target_id),
            "full_name": "Acceptance pm_a",
            "email": mysql_case["users"]["pm_a"]["email"],
            "role": "Planning Engineer",
            "account_status": "Active",
            "department": "",
            "designation": "",
            "assigned_projects": [str(mysql_case["projects"]["pm_a"]["id"])],
        },
        headers=admin_headers,
    )
    assert changed.status_code == 302
    assert _db_row(
        "SELECT role, session_version FROM users WHERE id=%s", (target_id,)
    ) == {"role": "Planning Engineer", "session_version": 1}

    stale_request = old_user_client.get("/operations/scheduling")
    assert stale_request.status_code == 302
    assert "/login" in stale_request.headers["Location"]



def test_live_health_and_readiness_probes_against_mysql(mysql_case):
    client, _ = _client(mysql_case, "admin")

    health = client.get("/healthz")
    assert health.status_code == 200
    assert health.get_json() == {"status": "ok"}
    assert health.headers["Cache-Control"] == "no-store"

    readiness = client.get("/readyz")
    assert readiness.status_code == 200, readiness.get_data(as_text=True)
    assert readiness.get_json() == {
        "status": "ready",
        "database": "available",
        "schema": "compatible",
    }
    assert readiness.headers["Cache-Control"] == "no-store"



def test_real_chromium_login_csrf_dashboard_logout_and_mobile_layout(mysql_case):
    """Exercise the rendered app over HTTP in Chromium with the real MySQL service."""
    import threading

    from playwright.sync_api import sync_playwright
    from werkzeug.serving import make_server

    app = mysql_case["app"]
    previous_testing = app.config.get("TESTING")
    app.config.update(TESTING=False, WTF_CSRF_ENABLED=True)

    server = make_server("127.0.0.1", 0, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_port}"

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            try:
                context = browser.new_context(viewport={"width": 1440, "height": 900})
                page = context.new_page()

                response = page.goto(f"{base_url}/login", wait_until="domcontentloaded")
                assert response is not None and response.status == 200
                assert page.title().startswith("Sign In |")
                assert page.locator("#email").is_visible()
                assert page.locator("#password").is_visible()

                # Verify the synchronizer token is rendered in both the form and
                # page metadata, and that the browser retained the signed session.
                meta_token = page.locator('meta[name="csrf-token"]').get_attribute("content")
                form_token = page.locator('#loginForm input[name="csrf_token"]').get_attribute("value")
                assert meta_token and form_token and form_token == meta_token
                assert any(cookie["name"] == "session" for cookie in context.cookies(base_url))

                # Invalid credentials must keep the user on the login page and
                # return the same generic message used for unknown accounts.
                page.locator("#email").fill(mysql_case["users"]["admin"]["email"])
                page.get_by_label("Password").fill("Incorrect-browser-test-password")
                with page.expect_response(
                    lambda response: response.url.endswith("/login")
                    and response.request.method == "POST"
                ) as invalid_login_info:
                    page.get_by_role("button", name="Sign In").click()
                invalid_login_response = invalid_login_info.value
                assert invalid_login_response.status == 200, invalid_login_response.text()
                generic_error = "Unable to sign in with those credentials or the account is temporarily unavailable."
                page.get_by_text(generic_error).wait_for(state="visible")
                assert page.url.endswith("/login")

                # A correct credential must create a real signed browser session.
                page.get_by_label("Password").fill("Acceptance-test-password-2027!")
                page.get_by_role("button", name="Sign In").click()
                page.wait_for_url("**/dashboard")
                dashboard_response = page.goto(f"{base_url}/dashboard", wait_until="domcontentloaded")
                assert dashboard_response is not None and dashboard_response.status == 200
                assert page.title() == "Dashboard | Integrated ERP"
                assert page.get_by_text("Welcome back, Acceptance admin").first.is_visible()
                assert dashboard_response.headers.get("cache-control") == "no-store"
                assert dashboard_response.headers.get("x-frame-options") == "DENY"
                assert dashboard_response.headers.get("x-content-type-options") == "nosniff"

                # A direct HTTP request without the synchronizer token must not
                # clear the authenticated browser session.
                rejected_logout = context.request.post(f"{base_url}/logout")
                assert rejected_logout.status == 400
                still_authenticated = page.goto(f"{base_url}/dashboard", wait_until="domcontentloaded")
                assert still_authenticated is not None and still_authenticated.status == 200

                # The same operation with the real page token succeeds.
                csrf_token = page.locator('meta[name="csrf-token"]').get_attribute("content")
                assert csrf_token
                logout = page.evaluate(
                    """async (token) => {
                        const response = await fetch("/logout", {
                            method: "POST",
                            headers: { "X-CSRFToken": token }
                        });
                        return { status: response.status, url: response.url };
                    }""",
                    csrf_token,
                )
                assert logout["status"] == 200
                assert logout["url"].endswith("/login")

                expired_session = page.goto(f"{base_url}/dashboard", wait_until="domcontentloaded")
                assert expired_session is not None and expired_session.status == 200
                assert page.url.endswith("/login")

                # Recheck the login screen at a narrow mobile viewport.
                page.set_viewport_size({"width": 390, "height": 844})
                mobile_response = page.goto(f"{base_url}/login", wait_until="domcontentloaded")
                assert mobile_response is not None and mobile_response.status == 200
                assert page.locator("#email").is_visible()
                assert page.locator("#password").is_visible()
                has_horizontal_overflow = page.evaluate(
                    "document.documentElement.scrollWidth > window.innerWidth"
                )
                assert not has_horizontal_overflow
                context.close()
            finally:
                browser.close()
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
        if previous_testing is not None:
            app.config["TESTING"] = previous_testing


def test_dashboard_routes_each_business_role_to_its_authorized_home(mysql_case):
    client, _headers = _client(mysql_case, "pm_a")
    user_id = mysql_case["users"]["pm_a"]["id"]
    connection = _connect()
    cursor = connection.cursor()
    try:
        cases = (
            ("Managing Director", "/operations/dashboard"),
            ("Finance Officer", "/admin/finance-management"),
            ("Accounts Officer", "/admin/invoices-billing"),
            ("Accountant", "/admin/invoices-billing"),
            ("Executive", "/admin/reports-analytics"),
            ("HR/Admin", "/admin/user-management"),
        )
        for role, expected_path in cases:
            cursor.execute("UPDATE users SET role = %s WHERE id = %s", (role, user_id))
            connection.commit()
            response = client.get("/dashboard", follow_redirects=False)
            assert response.status_code == 302, (role, response.status_code, response.get_data(as_text=True))
            assert response.headers["Location"].endswith(expected_path), (
                role,
                response.headers["Location"],
                expected_path,
            )
    finally:
        cursor.close()
        connection.close()



def test_role_management_custom_role_create_edit_assign_and_safe_delete(mysql_case):
    client, headers = _client(mysql_case, "admin")
    suffix = mysql_case["suffix"]
    original_role = mysql_case["users"]["pm_a"]["role"]
    initial_name = f"IT Custom Role {suffix}"
    updated_name = f"IT Custom Role Updated {suffix}"

    created = client.post(
        "/admin/roles/create",
        data={"role_name": initial_name, "description": "Acceptance test role"},
        headers=headers,
        follow_redirects=False,
    )
    assert created.status_code == 302, created.get_data(as_text=True)
    role_row = _db_row("SELECT id, is_system_role FROM roles WHERE role_name = %s", (initial_name,))
    assert role_row and role_row["is_system_role"] == 0
    role_id = role_row["id"]

    try:
        connection = _connect()
        cursor = connection.cursor()
        try:
            cursor.execute(
                "UPDATE users SET role = %s WHERE id = %s",
                (initial_name, mysql_case["users"]["pm_a"]["id"]),
            )
            connection.commit()
        finally:
            cursor.close()
            connection.close()

        edited = client.post(
            "/admin/roles",
            data={
                "form_type": "edit_role",
                "role_id": str(role_id),
                "role_name": updated_name,
                "description": "Updated acceptance role",
            },
            headers=headers,
            follow_redirects=False,
        )
        assert edited.status_code == 302
        assert _db_row(
            "SELECT id FROM roles WHERE id = %s AND role_name = %s",
            (role_id, updated_name),
        )
        assert _db_row(
            "SELECT id FROM users WHERE id = %s AND role = %s",
            (mysql_case["users"]["pm_a"]["id"], updated_name),
        ), "Renaming a custom role must preserve user account assignments"

        permission = _db_row("SELECT id FROM permissions WHERE perm_key = 'employees.view'")
        assert permission, "RBAC employee view permission must be seeded"
        assigned = client.post(
            f"/admin/roles/{role_id}/permissions",
            data={"permission_ids": [str(permission["id"])]},
            headers=headers,
            follow_redirects=False,
        )
        assert assigned.status_code == 302
        assert _db_row(
            "SELECT role_id FROM role_permissions WHERE role_id = %s AND permission_id = %s",
            (role_id, permission["id"]),
        )

        # Deleting a role assigned to an account must fail closed.
        blocked = client.post(
            "/admin/roles",
            data={"form_type": "delete_role", "role_id": str(role_id)},
            headers=headers,
            follow_redirects=False,
        )
        assert blocked.status_code == 302
        assert _db_row("SELECT id FROM roles WHERE id = %s", (role_id,))

        connection = _connect()
        cursor = connection.cursor()
        try:
            cursor.execute(
                "UPDATE users SET role = %s WHERE id = %s",
                (original_role, mysql_case["users"]["pm_a"]["id"]),
            )
            connection.commit()
        finally:
            cursor.close()
            connection.close()

        deleted = client.post(
            "/admin/roles",
            data={"form_type": "delete_role", "role_id": str(role_id)},
            headers=headers,
            follow_redirects=False,
        )
        assert deleted.status_code == 302
        assert _db_row("SELECT id FROM roles WHERE id = %s", (role_id,)) is None
        assert _db_row("SELECT role_id FROM role_permissions WHERE role_id = %s", (role_id,)) is None

        protected = _db_row("SELECT id FROM roles WHERE role_name = 'System Administrator'")
        assert protected
        built_in_delete = client.post(
            "/admin/roles",
            data={"form_type": "delete_role", "role_id": str(protected["id"])},
            headers=headers,
            follow_redirects=False,
        )
        assert built_in_delete.status_code == 302
        assert _db_row("SELECT id FROM roles WHERE id = %s", (protected["id"],))
    finally:
        connection = _connect()
        cursor = connection.cursor()
        try:
            cursor.execute(
                "UPDATE users SET role = %s WHERE id = %s",
                (original_role, mysql_case["users"]["pm_a"]["id"]),
            )
            cursor.execute("DELETE FROM role_permissions WHERE role_id = %s", (role_id,))
            cursor.execute("DELETE FROM roles WHERE id = %s AND is_system_role = 0", (role_id,))
            connection.commit()
        finally:
            cursor.close()
            connection.close()



def test_role_view_permission_does_not_allow_role_mutations(mysql_case):
    client, headers = _client(mysql_case, "pm_a")
    user = mysql_case["users"]["pm_a"]
    original_role = user["role"]
    role_name = f"IT Read Only Role Viewer {mysql_case['suffix']}"

    connection = _connect()
    cursor = connection.cursor()
    try:
        cursor.execute(
            "INSERT INTO roles (role_name, description, is_system_role) VALUES (%s, %s, 0)",
            (role_name, "Read-only RBAC acceptance role"),
        )
        role_id = cursor.lastrowid
        cursor.execute("SELECT id FROM permissions WHERE perm_key = 'roles.view'")
        permission = cursor.fetchone()
        assert permission, "RBAC roles.view permission must be seeded"
        cursor.execute(
            "INSERT INTO role_permissions (role_id, permission_id) VALUES (%s, %s)",
            (role_id, permission[0]),
        )
        cursor.execute("UPDATE users SET role = %s WHERE id = %s", (role_name, user["id"]))
        connection.commit()
    finally:
        cursor.close()
        connection.close()

    try:
        page = client.get("/admin/roles")
        assert page.status_code == 200, page.get_data(as_text=True)
        html = page.get_data(as_text=True)
        assert "Read-only permission matrix" in html
        assert "Save permissions" not in html
        assert "Add Role" not in html

        update_denied = client.post(
            f"/admin/roles/{role_id}/permissions",
            data={"permission_ids": []},
            headers={**headers, "Accept": "application/json"},
            follow_redirects=False,
        )
        assert update_denied.status_code == 403

        create_denied = client.post(
            "/admin/roles/create",
            data={"role_name": f"Forbidden Role {mysql_case['suffix']}"},
            headers={**headers, "Accept": "application/json"},
            follow_redirects=False,
        )
        assert create_denied.status_code == 403
    finally:
        connection = _connect()
        cursor = connection.cursor()
        try:
            cursor.execute("UPDATE users SET role = %s WHERE id = %s", (original_role, user["id"]))
            cursor.execute("DELETE FROM role_permissions WHERE role_id = %s", (role_id,))
            cursor.execute("DELETE FROM roles WHERE id = %s AND is_system_role = 0", (role_id,))
            connection.commit()
        finally:
            cursor.close()
            connection.close()

def test_operations_permissions_are_action_level_and_support_custom_roles(mysql_case):
    client, headers = _client(mysql_case, "pm_a")
    user = mysql_case["users"]["pm_a"]
    original_role = user["role"]
    role_name = f"IT Contracts Read Only {mysql_case['suffix']}"

    connection = _connect()
    cursor = connection.cursor()
    role_id = None
    try:
        cursor.execute(
            "INSERT INTO roles (role_name, description, is_system_role) VALUES (%s, %s, 0)",
            (role_name, "Custom read-only operations role"),
        )
        role_id = cursor.lastrowid
        for perm_key in ("operations.view", "contracts.view"):
            cursor.execute("SELECT id FROM permissions WHERE perm_key = %s", (perm_key,))
            permission = cursor.fetchone()
            assert permission, f"RBAC permission {perm_key} must be seeded"
            cursor.execute(
                "INSERT INTO role_permissions (role_id, permission_id) VALUES (%s, %s)",
                (role_id, permission[0]),
            )
        cursor.execute(
            "UPDATE users SET role = %s WHERE id = %s",
            (role_name, user["id"]),
        )
        connection.commit()
    finally:
        cursor.close()
        connection.close()

    try:
        # Custom roles are allowed by their database grants; they are not
        # blocked by the former hard-coded operations role allow-list.
        page = client.get("/operations/contracts")
        assert page.status_code == 200, page.get_data(as_text=True)

        # A view-only grant must not authorize contract creation or approval.
        create_denied = client.post(
            "/operations/api/contracts",
            json={
                "contract_no": f"IT-CONTRACT-{mysql_case['suffix']}",
                "project_code": mysql_case["projects"]["pm_a"]["code"],
                "title": "Permission boundary test",
            },
            headers=headers,
        )
        assert create_denied.status_code == 403
        assert create_denied.get_json()["ok"] is False

        approve_denied = client.post(
            "/operations/api/vos/999999/status",
            json={"status": "Approved"},
            headers=headers,
        )
        assert approve_denied.status_code == 403
    finally:
        connection = _connect()
        cursor = connection.cursor()
        try:
            cursor.execute(
                "UPDATE users SET role = %s WHERE id = %s",
                (original_role, user["id"]),
            )
            if role_id is not None:
                cursor.execute("DELETE FROM role_permissions WHERE role_id = %s", (role_id,))
                cursor.execute("DELETE FROM roles WHERE id = %s AND is_system_role = 0", (role_id,))
            connection.commit()
        finally:
            cursor.close()
            connection.close()


def test_role_delegates_cannot_grant_permissions_they_do_not_hold(mysql_case):
    client, headers = _client(mysql_case, "pm_a")
    user = mysql_case["users"]["pm_a"]
    original_role = user["role"]
    delegated_role = f"IT Delegated RBAC {mysql_case['suffix']}"
    role_id = None

    connection = _connect()
    cursor = connection.cursor()
    try:
        cursor.execute(
            "INSERT INTO roles (role_name, description, is_system_role) VALUES (%s, %s, 0)",
            (delegated_role, "Limited permission-matrix delegate"),
        )
        role_id = cursor.lastrowid
        cursor.execute(
            "SELECT id FROM permissions WHERE perm_key IN ('roles.assign', 'employees.view')"
        )
        allowed_rows = cursor.fetchall()
        assert len(allowed_rows) == 2
        cursor.executemany(
            "INSERT INTO role_permissions (role_id, permission_id) VALUES (%s, %s)",
            [(role_id, row[0]) for row in allowed_rows],
        )
        cursor.execute("UPDATE users SET role = %s WHERE id = %s", (delegated_role, user["id"]))
        connection.commit()
    finally:
        cursor.close()
        connection.close()

    try:
        forbidden = _db_row("SELECT id FROM permissions WHERE perm_key = 'finance.approve'")
        assert forbidden, "RBAC finance.approve permission must be seeded"
        response = client.post(
            f"/admin/roles/{role_id}/permissions",
            data={"permission_ids": [str(forbidden["id"])]},
            headers={**headers, "Accept": "application/json"},
            follow_redirects=False,
        )
        assert response.status_code == 403, response.get_data(as_text=True)
        assert _db_row(
            "SELECT role_id FROM role_permissions WHERE role_id = %s AND permission_id = %s",
            (role_id, forbidden["id"]),
        ) is None
    finally:
        connection = _connect()
        cursor = connection.cursor()
        try:
            cursor.execute("UPDATE users SET role = %s WHERE id = %s", (original_role, user["id"]))
            if role_id is not None:
                cursor.execute("DELETE FROM role_permissions WHERE role_id = %s", (role_id,))
                cursor.execute("DELETE FROM roles WHERE id = %s AND is_system_role = 0", (role_id,))
            connection.commit()
        finally:
            cursor.close()
            connection.close()

