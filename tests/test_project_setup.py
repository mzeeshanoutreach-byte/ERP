import ast
import json
import re
import sys
from pathlib import Path

from jinja2 import Environment

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from utils.admin_access import resolve_admin_permission


def python_files():
    for folder in ("routes", "utils", "scripts", "tests"):
        yield from (ROOT / folder).rglob("*.py")
    yield ROOT / "app.py"
    yield ROOT / "db.py"
    yield ROOT / "wsgi.py"


def declared_endpoints():
    endpoints = {"static"}
    for path in python_files():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        blueprint_names = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
                call = node.value
                if isinstance(call.func, ast.Name) and call.func.id == "Blueprint" and call.args:
                    if isinstance(call.args[0], ast.Constant):
                        for target in node.targets:
                            if isinstance(target, ast.Name):
                                blueprint_names[target.id] = call.args[0].value
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for decorator in node.decorator_list:
                if not isinstance(decorator, ast.Call) or not isinstance(decorator.func, ast.Attribute):
                    continue
                if decorator.func.attr != "route" or not isinstance(decorator.func.value, ast.Name):
                    continue
                owner = decorator.func.value.id
                if owner == "app":
                    endpoints.add(node.name)
                elif owner in blueprint_names:
                    endpoints.add(f"{blueprint_names[owner]}.{node.name}")
    return endpoints


def test_all_python_sources_parse():
    for path in python_files():
        ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def test_schema_is_schema_only_and_has_expected_tables():
    schema = (ROOT / "database" / "schema.sql").read_text(encoding="utf-8")
    assert len(re.findall(r"CREATE TABLE `", schema, re.IGNORECASE)) >= 30
    assert not re.search(r"\bINSERT\s+INTO\b", schema, re.IGNORECASE)
    assert "scrypt:" not in schema
    assert "DROP TABLE" not in schema.upper()
    assert not re.search(r"^\s*(CREATE\s+DATABASE|USE\s+integrated_erp)", schema, re.IGNORECASE | re.MULTILINE)


def test_all_rendered_templates_exist():
    missing = []
    for path in python_files():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if isinstance(node.func, ast.Name) and node.func.id == "render_template" and node.args:
                first = node.args[0]
                if isinstance(first, ast.Constant) and isinstance(first.value, str):
                    if not (ROOT / "templates" / first.value).is_file():
                        missing.append(f"{path.relative_to(ROOT)}:{first.value}")
    assert not missing, "Missing templates: " + ", ".join(missing)


def test_template_url_for_endpoints_are_registered():
    endpoints = declared_endpoints()
    missing = set()
    for path in (ROOT / "templates").rglob("*.html"):
        content = path.read_text(encoding="utf-8")
        for endpoint in re.findall(r"url_for\(\s*['\"]([^'\"]+)", content):
            if endpoint not in endpoints:
                missing.add(f"{path.relative_to(ROOT)} -> {endpoint}")
    assert not missing, "Unregistered template endpoints: " + ", ".join(sorted(missing))


def test_secret_and_dependency_defaults_are_not_hard_coded():
    app_source = (ROOT / "app.py").read_text(encoding="utf-8")
    db_source = (ROOT / "db.py").read_text(encoding="utf-8")
    assert "dev-secret-key-change-me" not in app_source
    assert 'os.getenv("DB_PASSWORD", "123456!")' not in db_source
    assert (ROOT / ".env.example").is_file()
    assert (ROOT / "requirements.txt").is_file()


def test_all_jinja_templates_parse():
    env = Environment()
    for path in (ROOT / "templates").rglob("*.html"):
        env.parse(path.read_text(encoding="utf-8"))


def test_audit_queries_use_the_schema_column_contract():
    admin = (ROOT / "routes" / "admin_routes.py").read_text(encoding="utf-8")
    auth = (ROOT / "routes" / "auth_routes.py").read_text(encoding="utf-8")
    schema = (ROOT / "database" / "schema.sql").read_text(encoding="utf-8")
    assert re.search(
        r"actor_user_id` int[^,]*,\s*`action` varchar[^,]*,\s*`module_name` varchar[^,]*,\s*`target_record` varchar[^,]*,\s*`details` text,\s*`ip_address` varchar",
        schema, re.IGNORECASE
    )
    assert "INSERT INTO audit_logs (actor_user_id, username" not in admin
    assert "SELECT id, user_id, action, entity_type, entity_id, details" not in auth


def test_password_reset_endpoints_back_the_visible_flow():
    auth = (ROOT / "routes" / "auth_routes.py").read_text(encoding="utf-8")
    login_template = (ROOT / "templates" / "login.html").read_text(encoding="utf-8")
    dashboard_template = (ROOT / "templates" / "dashboard.html").read_text(encoding="utf-8")
    assert '@auth_bp.route("/password-reset-requests", methods=["POST"])' in auth
    assert '@auth_bp.route("/admin/password-reset-requests/<int:req_id>/approve", methods=["POST"])' in auth
    assert 'fetch("/password-reset-requests"' in login_template
    assert 'fetch(`/admin/password-reset-requests/${reqId}/approve`' in dashboard_template
    assert "/auth/send-reset-code" not in login_template


def test_database_dashboard_uses_actual_schema_tables():
    metrics = (ROOT / "utils" / "dashboard_metrics.py").read_text(encoding="utf-8")
    assert "requested_at AS created_at" in metrics
    assert '"ops_overview_projects"' in metrics
    assert '"clients_consultants"' in metrics


def test_authenticated_requests_revalidate_account_state():
    helpers = (ROOT / "utils" / "auth_helpers.py").read_text(encoding="utf-8")
    assert "SELECT id, full_name, email, role, is_active, account_status, locked_until, session_version" in helpers
    assert "session.clear()" in helpers
    assert 'status in {"Inactive", "Disabled"}' in helpers


def test_operational_dashboard_scopes_projects_and_uses_real_schedule_data():
    routes = (ROOT / "routes" / "operational_overview_routes.py").read_text(encoding="utf-8")
    template = (ROOT / "templates" / "operations" / "dashboard.html").read_text(encoding="utf-8")
    assert "get_allowed_projects(cursor)" in routes
    assert "allowed_project_codes=allowed_codes" in routes
    assert "abort(403)" in routes
    assert "FROM ops_schedule_tasks" in routes
    assert "FROM ops_inventory_items" in routes
    assert "Site inspection — Project A" not in template
    assert "Material request approval" not in template
    assert "trend_series = []" in routes


def test_project_scope_limitations_are_explicitly_documented():
    security = (ROOT / "docs" / "SECURITY_REVIEW.md").read_text(encoding="utf-8")
    assert "Project isolation" in security
    assert "two non-admin users assigned to distinct projects" in security
    assert "record" in security.lower()



def test_vercel_deployment_config_targets_the_flask_app():
    config = json.loads((ROOT / "vercel.json").read_text(encoding="utf-8"))
    assert "app.py" in config["functions"]
    assert config["git"]["deploymentEnabled"] == {"*": False, "**": False, "main": True, "vercel-preview": True}
    assert config["functions"]["app.py"]["maxDuration"] == 60
    assert (ROOT / ".python-version").read_text(encoding="utf-8").strip() == "3.12"
    app_source = (ROOT / "app.py").read_text(encoding="utf-8")
    assert "app = Flask(__name__)" in app_source
    assert '@app.get("/healthz")' in app_source
    assert '@app.get("/readyz")' in app_source


def test_production_database_connection_requires_tls_and_explicit_host():
    db_source = (ROOT / "db.py").read_text(encoding="utf-8")
    assert 'required = ("DB_HOST", "DB_USER", "DB_PASSWORD", "DB_NAME")' in db_source
    assert '"DB_SSL_ENABLED"' in db_source
    assert '"DB_SSL_VERIFY_CERT"' in db_source
    assert '"DB_SSL_VERIFY_IDENTITY"' in db_source


def test_backup_create_and_restore_are_not_reported_as_successful():
    admin = (ROOT / "routes" / "admin_routes.py").read_text(encoding="utf-8")
    assert "Backup creation is disabled until an external backup provider is configured." in admin
    assert "Backup restore is disabled until a tested external backup provider is configured." in admin


def test_vercel_static_asset_is_available_under_flask_static_url():
    assert (ROOT / "public" / "static" / "css" / "styles.css").is_file()



def test_backup_ui_warns_historical_rows_are_metadata_only():
    template = (ROOT / "templates" / "admin" / "backup_restore.html").read_text(encoding="utf-8")
    assert "Historical entries on this page are metadata records" in template
    assert "Backup Unavailable" in template
    assert "Restore unavailable" in template


def _load_test_app(monkeypatch):
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("FLASK_SECRET_KEY", "test-only-secret-that-is-never-used-in-production")
    import app as app_module
    app_module.app.config.update(TESTING=True)
    return app_module


def test_healthz_does_not_require_database(monkeypatch):
    app_module = _load_test_app(monkeypatch)
    def fail_if_called():
        raise AssertionError("liveness probe must not touch the database")
    monkeypatch.setattr(app_module, "get_db_connection", fail_if_called)
    response = app_module.app.test_client().get("/healthz")
    assert response.status_code == 200
    assert response.get_json() == {"status": "ok"}
    assert response.headers["Cache-Control"] == "no-store"


def test_readyz_checks_database_and_closes_connection(monkeypatch):
    from unittest.mock import Mock
    app_module = _load_test_app(monkeypatch)
    cursor = Mock()
    connection = Mock()
    connection.cursor.return_value = cursor
    monkeypatch.setattr(app_module, "get_db_connection", Mock(return_value=connection))
    response = app_module.app.test_client().get("/readyz")
    assert response.status_code == 200
    assert response.get_json() == {"status": "ready", "database": "available", "schema": "compatible"}
    assert [call.args[0] for call in cursor.execute.call_args_list] == [
        "SELECT 1",
        "SELECT session_version FROM users LIMIT 0",
        "SELECT id FROM ops_inventory_movements LIMIT 0",
        "SELECT id FROM ops_purchase_orders LIMIT 0",
        "SELECT id FROM ops_supplier_invoices LIMIT 0",
    ]
    cursor.close.assert_called_once()
    connection.close.assert_called_once()


def test_readyz_returns_generic_unavailable_response(monkeypatch):
    app_module = _load_test_app(monkeypatch)
    def fail_connection():
        raise RuntimeError("sensitive database detail")
    monkeypatch.setattr(app_module, "get_db_connection", fail_connection)
    response = app_module.app.test_client().get("/readyz")
    assert response.status_code == 503
    assert response.get_json() == {"status": "not_ready"}
    assert "sensitive database detail" not in response.get_data(as_text=True)


def test_vercel_bundle_keeps_runtime_templates():
    config = json.loads((ROOT / "vercel.json").read_text(encoding="utf-8"))
    assert config["functions"]["app.py"]["includeFiles"] == "templates/**"
    assert "static/**" in config["functions"]["app.py"]["excludeFiles"]


def test_csrf_guard_rejects_state_changes_without_a_session_token(monkeypatch):
    app_module = _load_test_app(monkeypatch)
    response = app_module.app.test_client().post(
        "/password-reset-requests",
        json={"email": "tester@example.invalid"},
    )
    assert response.status_code == 400
    assert response.get_json()["error"] == "CSRF validation failed. Refresh the page and try again."


def test_csrf_guard_accepts_the_session_token_for_ajax(monkeypatch):
    from unittest.mock import Mock
    import routes.auth_routes as auth_module

    app_module = _load_test_app(monkeypatch)
    cursor = Mock()
    cursor.fetchone.return_value = None
    connection = Mock()
    connection.cursor.return_value = cursor
    connection.is_connected.return_value = True
    monkeypatch.setattr(auth_module, "get_db_connection", Mock(return_value=connection))

    client = app_module.app.test_client()
    page = client.get("/login")
    assert page.status_code == 200
    with client.session_transaction() as flask_session:
        token = flask_session.get("_csrf_token")
    assert token

    accepted = client.post(
        "/password-reset-requests",
        json={"email": "tester@example.invalid"},
        headers={"X-CSRFToken": token},
    )
    assert accepted.status_code == 200
    assert accepted.get_json()["ok"] is True
    cursor.execute.assert_called_once()
    cursor.close.assert_called_once()
    connection.close.assert_called_once()

def test_dashboard_copy_and_role_shortcuts_are_not_hardcoded_to_administrators():
    dashboard = (ROOT / "templates" / "dashboard.html").read_text(encoding="utf-8")
    assert "<title>Dashboard | Integrated ERP</title>" in dashboard
    assert "Welcome back, {{ full_name }}" in dashboard
    assert "Welcome back, System Administrator" not in dashboard
    sidebar = (ROOT / "templates" / "partials" / "_sidebar.html").read_text(encoding="utf-8")
    assert "url_for('admin.user_management')" in sidebar
    assert "url_for('auth.admin_users')" not in sidebar
    assert "'users.view' in granted" in sidebar
    quick_actions_marker = dashboard.index("<!-- === [MODULE: QUICK ACTIONS] === -->")
    quick_actions_start = dashboard.rfind("{% if is_admin_user %}", 0, quick_actions_marker)
    quick_actions_end = dashboard.index("<!-- === [MODULE: DEPARTMENT OVERVIEW CARDS] === -->")
    quick_actions = dashboard[quick_actions_start:quick_actions_end]
    assert "{% if is_admin_user %}" in quick_actions
    assert "{% endif %}" in quick_actions


def test_legacy_user_admin_routes_delegate_to_the_governed_directory():
    auth = (ROOT / "routes" / "auth_routes.py").read_text(encoding="utf-8")
    for name in ("admin_users", "update_user_role", "toggle_user_status"):
        start = auth.index(f"def {name}(")
        next_route = auth.find("@auth_bp.route", start)
        body = auth[start:next_route if next_route >= 0 else len(auth)]
        assert 'url_for("admin.user_management")' in body
        assert "INSERT INTO users" not in body
        assert "UPDATE users" not in body
    admin = (ROOT / "routes" / "admin_routes.py").read_text(encoding="utf-8")
    start = admin.index("def user_management(")
    assert "SELECT role_name FROM roles ORDER BY role_name ASC" in admin[start:start + 15000]


def test_post_forms_and_pages_wire_the_csrf_token():
    for path in (ROOT / "templates").rglob("*.html"):
        if "partials" in path.parts:
            continue
        source = path.read_text(encoding="utf-8")
        assert 'name="csrf-token"' in source, f"Missing CSRF meta tag: {path}"
        assert "filename='js/csrf.js'" in source, f"Missing CSRF fetch helper: {path}"
        for match in re.finditer(r"<form\b(?=[^>]*\bmethod\s*=\s*[^>]*post)[^>]*>", source, re.IGNORECASE):
            following = source[match.end():match.end() + 240]
            assert (
                "csrf_field()" in following
                or ('name="csrf_token"' in following and "{{ csrf_token() }}" in following)
            ), f"Missing CSRF field in POST form: {path}"


def test_logout_is_not_a_state_changing_get():
    auth = (ROOT / "routes" / "auth_routes.py").read_text(encoding="utf-8")
    assert '@auth_bp.route("/logout", methods=["POST"])' in auth
    assert '@auth_bp.route("/logout")' not in auth
    for path in (ROOT / "templates").rglob("*.html"):
        source = path.read_text(encoding="utf-8")
        if "url_for('auth.logout')" in source:
            assert "method=\"POST\"" in source
            assert "csrf_field()" in source
            assert not re.search(r"<a\b(?=[^>]*auth\.logout)", source), f"GET logout link remains: {path}"


def test_cached_session_permissions_and_admin_flags_are_not_authoritative():
    helpers = (ROOT / "utils" / "auth_helpers.py").read_text(encoding="utf-8")
    admin = (ROOT / "routes" / "admin_routes.py").read_text(encoding="utf-8")
    ops_guard = (ROOT / "utils" / "ops_access_guard.py").read_text(encoding="utf-8")
    assert 'session.get("permissions")' not in helpers
    assert 'session.get("is_admin") is True' not in admin
    assert 'bool(session.get("is_admin"))' not in ops_guard


def test_operational_pages_and_mutations_enforce_project_scope():
    routes = (ROOT / "routes" / "operational_overview_routes.py").read_text(encoding="utf-8")
    for record_kind in (
        "variation_order",
        "schedule_task",
        "material_request",
        "inventory_item",
        "quality_safety_log",
    ):
        assert f'"{record_kind}"' in routes
    for fn in (
        "ops_vo_status_api",
        "ops_schedule_task_progress_api",
        "ops_mr_status_api",
        "ops_inventory_adjust_api",
        "ops_qs_status_api",
    ):
        start = routes.index(f"def {fn}(")
        next_route = routes.find("@ops_overview_bp.route(", start + 1)
        block = routes[start:next_route if next_route != -1 else len(routes)]
        assert "_require_record_project" in block, f"{fn} is missing record-level project authorization"
    for fn in (
        "ops_contracts_page",
        "ops_scheduling_page",
        "ops_procurement_page",
        "ops_inventory_page",
        "ops_quality_safety_page",
    ):
        start = routes.index(f"def {fn}(")
        next_route = routes.find("@ops_overview_bp.route(", start + 1)
        block = routes[start:next_route if next_route != -1 else len(routes)]
        assert "_project_scope(cursor, selected_project)" in block, f"{fn} is missing assignment filtering"


def test_operation_routes_use_module_specific_role_policies():
    routes = (ROOT / "routes" / "operational_overview_routes.py").read_text(encoding="utf-8")
    guard = (ROOT / "utils" / "ops_access_guard.py").read_text(encoding="utf-8")
    sidebar = (ROOT / "templates" / "partials" / "_ops_sidebar.html").read_text(encoding="utf-8")
    assert '"overview": "operations.view"' in guard
    assert '"contracts": "contracts.view"' in guard
    assert '"ops_overview.ops_inventory_adjust_api": "inventory.edit"' in guard
    assert "OPS_ACTION_PERMISSIONS" in guard
    assert "g.admin_permissions = permissions" in guard
    assert "g.admin_permissions" in sidebar
    for condition in (
        "can_overview",
        "can_work_dashboard",
        "can_contracts",
        "can_schedule",
        "can_procurement_page",
        "can_inventory_page",
        "can_quality_page",
    ):
        assert f"{{% if {condition} %}}" in sidebar
    assert "Executive oversight" in sidebar
    assert 'from utils.ops_access_guard import get_allowed_projects, module_required' in routes
    assert '@module_required("contracts")' in routes
    assert '@module_required("schedule")' in routes
    assert '@module_required("procurement")' in routes
    assert '@module_required("store")' in routes
    assert '@module_required("quality_safety")' in routes


def test_operational_api_errors_do_not_return_database_exception_details():
    routes = (ROOT / "routes" / "operational_overview_routes.py").read_text(encoding="utf-8")
    assert 'jsonify({"ok": False, "error": str(exc)}), 500' not in routes
    assert 'jsonify({"ok": False, "error": "The operation could not be completed. Please try again."}), 500' in routes
    assert "Operational database operation failed." in routes


def test_project_scope_helper_rejects_unassigned_codes(monkeypatch):
    import pytest
    import routes.operational_overview_routes as ops
    app_module = _load_test_app(monkeypatch)
    monkeypatch.setattr(
        ops,
        "get_allowed_projects",
        lambda cursor: ([{"project_code": "PRJ-ALLOWED"}], False),
    )
    with app_module.app.test_request_context("/operations/api/test"):
        assert ops._require_project_code(object(), "PRJ-ALLOWED") == "PRJ-ALLOWED"
        with pytest.raises(Exception) as exc:
            ops._require_project_code(object(), "PRJ-OTHER")
        assert getattr(exc.value, "code", None) == 403


def test_record_scope_checks_the_database_project_before_mutation(monkeypatch):
    import pytest
    import routes.operational_overview_routes as ops
    app_module = _load_test_app(monkeypatch)
    class Cursor:
        def __init__(self, row):
            self.row = row
            self.query = None
        def execute(self, query, params):
            self.query = (query, params)
        def fetchone(self):
            return self.row

    monkeypatch.setattr(
        ops,
        "get_allowed_projects",
        lambda cursor: ([{"project_code": "PRJ-A"}], False),
    )
    with app_module.app.test_request_context("/operations/api/test"):
        cursor = Cursor({"project_code": "PRJ-A"})
        assert ops._require_record_project(cursor, "schedule_task", 17) == "PRJ-A"
        assert cursor.query[1] == (17,)
        denied = Cursor({"project_code": "PRJ-B"})
        with pytest.raises(Exception) as exc:
            ops._require_record_project(denied, "schedule_task", 18)
        assert getattr(exc.value, "code", None) == 403


def test_all_project_creating_operational_apis_validate_assignments():
    routes = (ROOT / "routes" / "operational_overview_routes.py").read_text(encoding="utf-8")
    project_creators = (
        "ops_contracts_create_api",
        "ops_schedule_task_create_api",
        "ops_mr_create_api",
        "ops_inventory_create_api",
        "ops_qs_create_api",
    )
    for name in project_creators:
        start = routes.index(f"def {name}(")
        end = routes.find("@ops_overview_bp.route(", start + 1)
        block = routes[start:end if end >= 0 else len(routes)]
        assert "_require_project_code(cursor, project_code)" in block, f"{name} does not validate assigned project"


def test_variation_order_creation_checks_contract_project_scope():
    routes = (ROOT / "routes" / "operational_overview_routes.py").read_text(encoding="utf-8")
    start = routes.index("def ops_vo_create_api(")
    end = routes.find("@ops_overview_bp.route(", start + 1)
    block = routes[start:end]
    assert '_require_record_project(cursor, "contract", contract_id)' in block


def test_scoped_forbidden_errors_are_not_converted_to_internal_server_errors():
    routes = (ROOT / "routes" / "operational_overview_routes.py").read_text(encoding="utf-8")
    assert "except HTTPException:\n        raise\n    except Exception:" in routes
    assert "except HTTPException:\n        raise\n    except Exception as exc:" in routes


def test_inventory_adjustment_is_transactionally_locked_and_rejects_over_issue():
    routes = (ROOT / "routes" / "operational_overview_routes.py").read_text(encoding="utf-8")
    assert "WHERE id = %s FOR UPDATE" in routes
    assert "Issued quantity exceeds available stock." in routes
    assert 'mode not in {"set", "issue", "receive"}' in routes


def test_project_and_financial_inputs_reject_non_finite_values():
    routes = (ROOT / "routes" / "operational_overview_routes.py").read_text(encoding="utf-8")
    assert "math.isfinite(contract_value)" in routes
    assert "planned_pct_decimal = _parse_percentage(data.get(\"planned_pct\")" in routes
    assert "actual_pct_decimal = _parse_percentage(data.get(\"actual_pct\")" in routes
    assert "def _parse_percentage(" in routes
    assert "math.isfinite(estimated_cost)" in routes
    assert "_inventory_decimal(data.get(\"stock_qty\")" in routes
    assert "_inventory_decimal(data.get(\"reorder_level\")" in routes


def test_password_setup_token_redemption_is_single_use_and_locked():
    auth = (ROOT / "routes" / "auth_routes.py").read_text(encoding="utf-8")
    assert "LIMIT 1\n            FOR UPDATE" in auth
    assert "SET used_at = %s" in auth
    assert "if cursor.rowcount != 1:" in auth
    assert "must_change_password = 0" in auth


def test_local_app_runner_is_registered_after_security_hooks():
    app_source = (ROOT / "app.py").read_text(encoding="utf-8")
    runner = app_source.index('if __name__ == "__main__":')
    csrf = app_source.index("@app.before_request")
    headers = app_source.index("@app.after_request")
    assert csrf < headers < runner


def test_admin_and_auth_api_errors_do_not_return_database_exceptions():
    admin = (ROOT / "routes" / "admin_routes.py").read_text(encoding="utf-8")
    auth = (ROOT / "routes" / "auth_routes.py").read_text(encoding="utf-8")
    assert 'jsonify({"ok": False, "error": str(exc)})' not in admin
    assert "Database error: {err}" not in auth
    assert "Could not update role: {err}" not in auth


def test_user_password_fields_preserve_whitespace():
    auth = (ROOT / "routes" / "auth_routes.py").read_text(encoding="utf-8")
    admin = (ROOT / "routes" / "admin_routes.py").read_text(encoding="utf-8")
    assert 'password = request.form.get("password") or ""' in auth or 'password = request.form.get("password", "")' in auth
    assert 'password = request.form.get("password") or ""' in admin


def test_vercel_runtime_forces_production_database_tls(monkeypatch):
    import pytest
    import db

    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("VERCEL_ENV", "preview")
    monkeypatch.setenv("DB_HOST", "mysql.example.invalid")
    monkeypatch.setenv("DB_USER", "erp_app")
    monkeypatch.setenv("DB_PASSWORD", "not-a-real-password")
    monkeypatch.setenv("DB_NAME", "integrated_erp")
    monkeypatch.setenv("DB_SSL_ENABLED", "false")

    with pytest.raises(RuntimeError, match="DB_SSL_ENABLED must be true in production"):
        db.get_db_connection()


def test_vercel_environment_markers_are_documented():
    guide = (ROOT / "docs" / "VERCEL_DEPLOYMENT.md").read_text(encoding="utf-8")
    assert "VERCEL_ENV" in guide
    assert "Enable Vercel System Environment Variables" in guide
    assert "separate database" in guide.lower()


def test_security_and_architecture_audit_documents_match_review_branch():
    security = (ROOT / "docs" / "SECURITY_REVIEW.md").read_text(encoding="utf-8")
    audit = (ROOT / "docs" / "PRODUCTION_AUDIT.md").read_text(encoding="utf-8")
    traceability = (ROOT / "docs" / "REQUIREMENTS_TRACEABILITY.md").read_text(encoding="utf-8")
    assert "Project isolation" in security
    assert "Do not expose the application" in security
    assert "cross-project" in audit.lower()
    assert "weighted" in traceability.lower()


def test_operational_http_exceptions_return_json(monkeypatch):
    app_module = _load_test_app(monkeypatch)
    response = app_module.app.test_client().get("/operations/api/not-a-real-route")
    assert response.status_code == 404
    assert response.is_json
    assert response.get_json()["ok"] is False


def test_authenticated_responses_are_not_cached(monkeypatch):
    app_module = _load_test_app(monkeypatch)
    client = app_module.app.test_client()
    with client.session_transaction() as flask_session:
        flask_session["user_id"] = 123
    response = client.get("/healthz")
    assert response.headers["Cache-Control"] == "no-store"


def test_csrf_fetch_helper_does_not_send_tokens_to_external_origins():
    script = (ROOT / "static" / "js" / "csrf.js").read_text(encoding="utf-8")
    assert "url.origin !== window.location.origin" in script
    assert "X-CSRFToken" in script


def test_compose_stack_uses_local_mode_with_local_mysql():
    compose = (ROOT / "compose.yaml").read_text(encoding="utf-8")
    env_example = (ROOT / ".env.example").read_text(encoding="utf-8")
    assert "APP_ENV: development" in compose
    assert "DB_SSL_ENABLED=false" in env_example


def test_admin_api_not_found_uses_json_error_response(monkeypatch):
    app_module = _load_test_app(monkeypatch)
    response = app_module.app.test_client().get("/admin/api/not-a-real-route")
    assert response.status_code == 404
    assert response.is_json
    assert response.get_json()["ok"] is False


def test_auth_helper_and_admin_guards_recognize_bodyless_api_requests():
    helper = (ROOT / "utils" / "auth_helpers.py").read_text(encoding="utf-8")
    admin = (ROOT / "routes" / "admin_routes.py").read_text(encoding="utf-8")
    assert '"/admin/api/"' in helper
    assert '"/admin/api/"' in admin


def test_vercel_cli_development_mode_does_not_force_production_tls(monkeypatch):
    from unittest.mock import Mock
    import db

    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("VERCEL_ENV", "development")
    monkeypatch.setenv("DB_HOST", "localhost")
    monkeypatch.setenv("DB_USER", "erp_app")
    monkeypatch.setenv("DB_PASSWORD", "local-password")
    monkeypatch.setenv("DB_NAME", "integrated_erp")
    monkeypatch.setenv("DB_SSL_ENABLED", "false")
    connector = Mock(return_value=object())
    monkeypatch.setattr(db.mysql.connector, "connect", connector)

    db.get_db_connection()
    config = connector.call_args.kwargs
    assert "ssl_verify_cert" not in config


def test_schema_import_does_not_switch_away_from_the_selected_database():
    schema = (ROOT / "database" / "schema.sql").read_text(encoding="utf-8")
    assert not re.search(r"^\s*USE\s+", schema, re.IGNORECASE | re.MULTILINE)
    assert not re.search(r"^\s*CREATE\s+DATABASE\b", schema, re.IGNORECASE | re.MULTILINE)


def test_docker_mysql_init_imports_schema_into_configured_database():
    compose = (ROOT / "compose.yaml").read_text(encoding="utf-8")
    init_script = (ROOT / "database" / "init_schema.sh").read_text(encoding="utf-8")
    assert "./database/schema.sql:/tmp/erp-schema.sql:ro" in compose
    assert "./database/init_schema.sh:/docker-entrypoint-initdb.d/001-schema.sh:ro" in compose
    assert '"${MYSQL_DATABASE}" < /tmp/erp-schema.sql' in init_script


def test_shared_visual_refinement_is_loaded_by_every_full_page_template():
    css = (ROOT / "static" / "css" / "erp-refinement.css").read_text(encoding="utf-8")
    public_css = (ROOT / "public" / "static" / "css" / "erp-refinement.css").read_text(encoding="utf-8")
    assert css == public_css
    assert ":focus-visible" in css
    assert "prefers-reduced-motion" in css
    for path in (ROOT / "templates").rglob("*.html"):
        if "partials" in path.parts:
            continue
        source = path.read_text(encoding="utf-8")
        assert "css/erp-refinement.css" in source, f"Missing shared refinement layer: {path}"


def test_project_register_updates_operational_register_transactionally():
    routes = (ROOT / "routes" / "admin_routes.py").read_text(encoding="utf-8")
    start = routes.index("def save_project_contract_api(")
    end = routes.find("@admin_bp.route(", start + 1)
    block = routes[start:end]
    assert "INSERT INTO ops_overview_projects" in block
    assert "UPDATE ops_overview_projects" in block
    assert "conn.commit()" in block
    assert "status_map" in block


def test_report_export_is_real_csv_and_protects_spreadsheet_formulas():
    routes = (ROOT / "routes" / "admin_routes.py").read_text(encoding="utf-8")
    start = routes.index("def track_report_download_api(")
    end = routes.find("@admin_bp.route(", start + 1)
    block = routes[start:end]
    assert "csv.writer" in block
    assert "text/csv" in block
    assert "Content-Disposition" in block
    assert "X-Export-Row-Count" in block
    assert 'startswith(("=", "+", "-", "@", "\\t", "\\r"))' in block
    assert "downloads_count = downloads_count + 1" in block
    assert "def delete_report_analytics_api" in routes


def test_audit_and_security_histories_are_not_deletable():
    routes = (ROOT / "routes" / "admin_routes.py").read_text(encoding="utf-8")
    audit_start = routes.index("def delete_audit_log_api(")
    audit_end = routes.find("@admin_bp.route(", audit_start + 1)
    audit_block = routes[audit_start:audit_end]
    security_start = routes.index("def delete_security_event_api(")
    security_end = routes.find("@admin_bp.route(", security_start + 1)
    security_block = routes[security_start:security_end]
    assert "return jsonify" in audit_block and "), 405" in audit_block
    assert "return jsonify" in security_block and "), 405" in security_block
    assert "DELETE FROM audit_logs" not in audit_block
    assert "DELETE FROM security_monitoring_events" not in security_block


def test_security_interface_does_not_claim_to_enforce_firewall_rules():
    template = (ROOT / "templates" / "admin" / "security_access.html").read_text(encoding="utf-8")
    routes = (ROOT / "routes" / "admin_routes.py").read_text(encoding="utf-8")
    assert "does not enforce firewall rules" in template
    assert "Mark for Monitoring" in template
    assert "deleteSecurityEvent" not in template
    assert "/api/security-access/<int:rec_id>/flag" in routes
    assert '"network_enforced": False' in routes


def test_system_settings_page_discloses_preferences_that_are_not_live_controls():
    template = (ROOT / "templates" / "admin" / "system_settings.html").read_text(encoding="utf-8")
    assert "not live deployment controls" in template
    assert "not enforced" in template
    assert "delivery not connected" in template


def test_project_status_migration_matches_clean_install_schema():
    schema = (ROOT / "database" / "schema.sql").read_text(encoding="utf-8")
    migration = (ROOT / "database" / "migrations" / "0002_ops_project_statuses.sql").read_text(encoding="utf-8")
    assert re.search(
        r"ENUM\(\s*'Planned'\s*,\s*'On Track'\s*,\s*'Delayed'\s*,\s*'In Progress'\s*,\s*'On Hold'\s*,\s*'Completed'\s*\)",
        schema,
        re.IGNORECASE,
    )
    assert "ALTER TABLE ops_overview_projects" in migration
    assert "'On Hold'" in migration


def test_ci_uses_mysql_8_for_real_database_acceptance_tests():
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "image: mysql:8.0" in workflow
    assert "Load clean MySQL schema" in workflow
    assert "ERP_MYSQL_TESTS: \"1\"" in workflow
    acceptance = (ROOT / "tests" / "test_mysql_acceptance.py").read_text(encoding="utf-8")
    assert "ThreadPoolExecutor" in acceptance
    assert "cross_project" in acceptance
    assert "export_returns_real_csv" in acceptance


def test_security_and_backup_pages_have_live_read_handlers():
    admin = (ROOT / "routes" / "admin_routes.py").read_text(encoding="utf-8")
    assert '@admin_bp.route("/security-access", methods=["GET"])' in admin
    assert '@admin_bp.route("/backup-restore", methods=["GET"])' in admin
    assert "def security_access():" in admin
    assert "def backup_restore():" in admin


def test_finance_kpis_use_cleared_dated_transactions_and_have_pagination():
    admin = (ROOT / "routes" / "admin_routes.py").read_text(encoding="utf-8")
    template = (ROOT / "templates" / "admin" / "finance_management.html").read_text(encoding="utf-8")
    assert "WHERE status = 'Cleared'" in admin
    assert "DATE_FORMAT(entry_date, '%Y-%m')" in admin
    assert "LIMIT %s OFFSET %s" in admin
    assert "Profit Margin" in template
    assert "growth_pct" not in template


def test_legacy_admin_store_status_is_derived_from_inventory_quantities():
    admin = (ROOT / "routes" / "admin_routes.py").read_text(encoding="utf-8")
    start = admin.index("def save_store_item_api(")
    end = admin.find("@admin_bp.route(", start + 1)
    block = admin[start:end]
    assert 'if quantity <= 0:' in block
    assert 'elif quantity <= reorder_level:' in block
    assert 'status = "In Stock"' in block
    assert 'data.get("status")' not in block


def test_invoice_procurement_and_store_inputs_reject_non_finite_amounts():
    admin = (ROOT / "routes" / "admin_routes.py").read_text(encoding="utf-8")
    invoice_start = admin.index("def save_invoice_billing_api(")
    invoice_end = admin.find("@admin_bp.route(", invoice_start + 1)
    procurement_start = admin.index("def save_procurement_api(")
    procurement_end = admin.find("@admin_bp.route(", procurement_start + 1)
    store_start = admin.index("def save_store_item_api(")
    store_end = admin.find("@admin_bp.route(", store_start + 1)
    assert "amount.is_finite()" in admin[invoice_start:invoice_end]
    assert "quantity.is_finite()" in admin[procurement_start:procurement_end]
    assert "reorder_level.is_finite()" in admin[store_start:store_end]


def test_audit_interface_is_read_only_and_system_generated():
    template = (ROOT / "templates" / "admin" / "audit_logs.html").read_text(encoding="utf-8")
    routes = (ROOT / "routes" / "admin_routes.py").read_text(encoding="utf-8")
    assert "System-generated · Read only" in template
    assert "Record Manual Audit Log" not in template
    assert "deleteAuditLog" not in template
    assert "def create_audit_log_api" in routes
    start = routes.index("def create_audit_log_api")
    end = routes.find("@admin_bp.route(", start + 1)
    assert "), 405" in routes[start:end]
    assert "Audit entries are generated automatically" in routes[start:end]


def test_backup_restore_ui_has_no_fake_create_or_restore_forms():
    template = (ROOT / "templates" / "admin" / "backup_restore.html").read_text(encoding="utf-8")
    assert "Backup and restore are unavailable until a verified external backup provider is connected." in template
    assert "backupModal" not in template
    assert "restoreModal" not in template
    assert "submitCreateBackup" not in template
    assert "submitRestoreBackup" not in template
    assert "Restore unavailable" in template
    assert "Remove metadata" in template


def test_admin_project_master_table_is_synchronized_with_operational_register():
    routes = (ROOT / "routes" / "admin_routes.py").read_text(encoding="utf-8")
    start = routes.index("def save_project_contract_api(")
    end = routes.find("@admin_bp.route(", start + 1)
    block = routes[start:end]
    assert "projects_contracts" in block
    assert "ops_overview_projects" in block
    assert "INSERT INTO ops_overview_projects" in block
    assert "UPDATE ops_overview_projects" in block
    assert "Project codes are permanent identifiers" in block


def test_admin_delete_protects_projects_with_operational_dependants():
    routes = (ROOT / "routes" / "admin_routes.py").read_text(encoding="utf-8")
    start = routes.index("def delete_project_contract_api(")
    end = routes.find("@admin_bp.route(", start + 1)
    block = routes[start:end]
    assert "ops_schedule_tasks" in block
    assert "ops_inventory_items" in block
    assert "ops_project_assignments" in block
    assert "), 409" in block


def test_system_status_preferences_are_not_mislabelled_as_live_security_controls():
    template = (ROOT / "templates" / "admin" / "system_settings.html").read_text(encoding="utf-8")
    assert "These are saved preferences, not live deployment controls." in template
    assert "Two-Factor Policy Preference (not enforced)" in template
    assert "Backup Destination Preference (not connected)" in template



def test_operational_inventory_ledger_and_atomic_audit_are_wired_end_to_end():
    routes = (ROOT / "routes" / "operational_overview_routes.py").read_text(encoding="utf-8")
    schema = (ROOT / "database" / "schema.sql").read_text(encoding="utf-8")
    template = (ROOT / "templates" / "operations" / "inventory.html").read_text(encoding="utf-8")
    assert "CREATE TABLE `ops_inventory_movements`" in schema
    assert "INSERT INTO ops_inventory_movements" in routes
    assert "Recent Stock Movements" in template
    assert "reference_no" in routes
    assert "_write_ops_audit(cursor" in routes
    assert "log_audit_event(" not in routes
    assert "WHERE id = %s FOR UPDATE" in routes
    assert 'mode not in {"set", "issue", "receive"}' in routes



def test_schedule_and_workflow_statuses_are_server_controlled_and_transition_guarded():
    routes = (ROOT / "routes" / "operational_overview_routes.py").read_text(encoding="utf-8")
    scheduling = (ROOT / "templates" / "operations" / "scheduling.html").read_text(encoding="utf-8")
    procurement = (ROOT / "templates" / "operations" / "procurement.html").read_text(encoding="utf-8")
    contracts = (ROOT / "templates" / "operations" / "contracts.html").read_text(encoding="utf-8")
    assert "_derive_schedule_status(actual_pct" in routes
    assert "transitions" not in routes or "allowed =" in routes
    assert 'if record["status"] != "Pending"' in routes
    assert 'id="tStatus"' not in scheduling
    assert 'id="pStatus"' not in scheduling
    assert "elif st == 'approved'" in procurement
    assert "vst == 'pending'" in contracts



def test_session_version_revocation_is_checked_and_updated_for_security_events():
    helpers = (ROOT / "utils" / "auth_helpers.py").read_text(encoding="utf-8")
    auth = (ROOT / "routes" / "auth_routes.py").read_text(encoding="utf-8")
    admin = (ROOT / "routes" / "admin_routes.py").read_text(encoding="utf-8")
    schema = (ROOT / "database" / "schema.sql").read_text(encoding="utf-8")
    assert "database_version" in helpers and "cookie_version" in helpers
    assert "session_version = session_version + 1" in auth
    assert "session_version = session_version + 1" in admin
    assert "`session_version` int unsigned NOT NULL DEFAULT '0'" in schema



def test_operational_templates_do_not_prefill_stale_demo_dates_or_kpi_counts():
    contracts = (ROOT / "templates" / "operations" / "contracts.html").read_text(encoding="utf-8")
    quality_safety = (ROOT / "templates" / "operations" / "quality_safety.html").read_text(encoding="utf-8")
    departments = (ROOT / "templates" / "admin" / "departments.html").read_text(encoding="utf-8")
    assert "value=\"2026-12-01\"" not in contracts
    assert "value=\"2027-06-30\"" not in contracts
    assert "value=\"2026-12-27\"" not in quality_safety
    assert "100% operational" not in departments
    assert "dept_stats.total_depts if dept_stats else 6" not in departments


def test_admin_routes_resolve_least_privilege_module_and_action_permissions():
    assert resolve_admin_permission("admin.employees_management", "GET") == "employees.view"
    assert resolve_admin_permission(
        "admin.employees_management", "POST", form={"form_type": "create_employee"}
    ) == "employees.create"
    assert resolve_admin_permission(
        "admin.employees_management", "POST", form={"form_type": "update_employee"}
    ) == "employees.edit"
    assert resolve_admin_permission(
        "admin.employees_management", "POST", form={"form_type": "link_user"}
    ) is None
    assert resolve_admin_permission("admin.invoices_billing", "GET") == "accounts.view"
    assert resolve_admin_permission("admin.projects_contracts", "GET") is None
    assert resolve_admin_permission("admin.store_management", "GET") is None
    assert resolve_admin_permission("admin.procurement_management", "GET") is None
    assert resolve_admin_permission(
        "admin.procurement_management", "GET", role="Project Manager"
    ) is None
    assert resolve_admin_permission(
        "admin.save_invoice_billing_api", "POST", json_data={"id": 23}
    ) == "accounts.edit"
    assert resolve_admin_permission(
        "admin.delete_invoice_billing_api", "DELETE"
    ) == "accounts.delete"
    assert resolve_admin_permission(
        "admin.save_invoice_billing_api", "POST", json_data={"status": "Paid"}
    ) == "accounts.create"
    assert resolve_admin_permission(
        "admin.transition_invoice_api", "POST", json_data={"status": "Paid"}
    ) == "accounts.approve"
    assert resolve_admin_permission(
        "admin.save_procurement_api", "POST", json_data={"id": 11, "status": "Pending"}
    ) is None
    assert resolve_admin_permission(
        "admin.transition_procurement_api", "POST", json_data={"status": "Approved"}
    ) is None
    assert resolve_admin_permission(
        "admin.roles_permissions", "POST", form={"form_type": "edit_role"}
    ) == "roles.edit"
    assert resolve_admin_permission(
        "admin.roles_permissions", "POST", form={"form_type": "delete_role"}
    ) == "roles.delete"
    assert resolve_admin_permission(
        "admin.roles_permissions", "POST", form={"form_type": "seed_default_roles"}
    ) is None
    assert resolve_admin_permission(
        "admin.roles_permissions", "POST", form={"form_type": "create_role"}
    ) == "roles.create"
    assert resolve_admin_permission(
        "admin.roles_permissions", "POST", form={"form_type": "unknown_role_action"}
    ) is None
    assert resolve_admin_permission(
        "admin.roles_permissions", "POST", form={}
    ) == "roles.create"
    assert resolve_admin_permission(
        "admin.departments_management", "POST",
        form={"form_type": "save_department"}
    ) == "departments.create"
    assert resolve_admin_permission(
        "admin.departments_management", "POST",
        form={"form_type": "save_department", "dept_id": "17"}
    ) == "departments.edit"
    assert resolve_admin_permission(
        "admin.departments_management", "POST",
        form={"form_type": "unknown"}
    ) is None
    assert resolve_admin_permission("admin.delete_department_api", "DELETE") == "departments.delete"
    assert resolve_admin_permission(
        "admin.save_procurement_api", "POST", json_data={"status": "Pending"}
    ) is None
    assert resolve_admin_permission(
        "admin.save_finance_transaction_api", "POST", json_data={"status": "Draft"}
    ) == "finance.create"
    assert resolve_admin_permission(
        "admin.save_finance_transaction_api", "POST", json_data={"status": "Cleared"}
    ) == "finance.create"
    assert resolve_admin_permission(
        "admin.clear_finance_transaction_api", "POST", json_data={}
    ) == "finance.approve"
    assert resolve_admin_permission("admin.user_management", "GET") == "users.view"
    assert resolve_admin_permission("admin.user_management", "POST", form={"action_type": "create"}) is None
    assert resolve_admin_permission("admin.save_store_item_api", "POST", json_data={}) is None
    assert resolve_admin_permission("admin.unknown_endpoint", "GET") is None


def test_admin_routes_use_action_level_guard_and_not_legacy_users_manage_gate():
    admin = (ROOT / "routes" / "admin_routes.py").read_text(encoding="utf-8")
    assert "def admin_action_required(" in admin
    assert "resolve_admin_permission(" in admin
    assert "permission_required" not in admin
    assert "users.manage" not in admin
    assert "@admin_required" not in admin


def test_finance_create_permission_is_seeded_for_finance_officer():
    rbac = (ROOT / "utils" / "rbac_setup.py").read_text(encoding="utf-8")
    migration = (ROOT / "database" / "migrations" / "0005_finance_create_permission.sql").read_text(encoding="utf-8")
    assert '"Financial Management": ["view", "create", "view_reports", "approve", "export"]' in rbac
    assert '"Accountant": [' in rbac
    assert '"Executive": [' in rbac
    assert '"Financial Management": "finance"' in rbac
    assert '"Financial Management": ["view", "create", "view_reports", "approve", "export"]' in rbac
    assert "Finance Officer" in rbac
    assert '("User Management", ["view"])' in rbac[rbac.index('"HR/Admin":'):]
    assert "finance.create" in migration
    assert "INSERT IGNORE INTO role_permissions" in migration



def test_shared_erp_design_system_is_mirrored_and_used_by_all_full_pages():
    local_css = (ROOT / "static" / "css" / "erp-refinement.css").read_text(encoding="utf-8")
    vercel_css = (ROOT / "public" / "static" / "css" / "erp-refinement.css").read_text(encoding="utf-8")
    assert local_css == vercel_css
    assert local_css.count("{") == local_css.count("}")

    full_pages = (
        "admin/accounts_management.html", "admin/audit_logs.html",
        "admin/backup_restore.html", "admin/clients_consultants.html",
        "admin/contractors_suppliers.html", "admin/departments.html",
        "admin/employees.html", "admin/finance_management.html",
        "admin/invoices_billing.html", "admin/procurement.html",
        "admin/projects_contracts.html", "admin/reports_analytics.html",
        "admin/roles.html", "admin/security_access.html",
        "admin/store_management.html", "admin/system_settings.html",
        "admin/user_management.html", "admin_users.html",
        "change_password.html", "dashboard.html", "login.html", "profile.html",
        "set_password.html", "operations/contracts.html",
        "operations/dashboard.html", "operations/inventory.html",
        "operations/no_access.html", "operations/overview.html",
        "operations/procurement.html", "operations/quality_safety.html",
        "operations/scheduling.html",
    )
    for relative_path in full_pages:
        page = (ROOT / "templates" / relative_path).read_text(encoding="utf-8")
        assert "erp-refinement.css" in page, f"Shared design system is missing from {relative_path}"




def test_vercel_public_static_assets_are_complete_and_byte_identical():
    local_root = ROOT / "static"
    public_root = ROOT / "public" / "static"
    local_files = {
        path.relative_to(local_root).as_posix()
        for path in local_root.rglob("*") if path.is_file()
    }
    public_files = {
        path.relative_to(public_root).as_posix()
        for path in public_root.rglob("*") if path.is_file()
    }

    assert local_files, "The local static asset directory must not be empty."
    assert local_files == public_files, (
        f"Local/Vercel asset paths differ. Missing in public: {sorted(local_files - public_files)}; "
        f"extra in public: {sorted(public_files - local_files)}"
    )

    for relative_path in sorted(local_files):
        local_file = local_root / relative_path
        public_file = public_root / relative_path
        assert local_file.read_bytes() == public_file.read_bytes(), (
            f"Vercel asset is stale or differs from local: {relative_path}"
        )


def test_every_template_static_asset_reference_exists_in_vercel_public():
    public_root = ROOT / "public" / "static"
    patterns = (
        re.compile(r"""url_for\(\s*['"]static['"]\s*,\s*filename\s*=\s*['"]([^'"]+)['"]"""),
        re.compile(r"""(?:src|href)\s*=\s*['"]/static/([^'"]+)"""),
        re.compile(r"""url\(\s*['"]?/static/([^)'"]+)"""),
    )
    missing = []
    for template in (ROOT / "templates").rglob("*.html"):
        source = template.read_text(encoding="utf-8")
        for pattern in patterns:
            for match in pattern.finditer(source):
                relative_path = match.group(1).split("?", 1)[0].split("#", 1)[0]
                asset_path = (public_root / relative_path).resolve()
                if not asset_path.is_relative_to(public_root.resolve()) or not asset_path.is_file():
                    missing.append(f"{template.relative_to(ROOT)} -> /static/{relative_path}")
    assert not missing, "Missing Vercel public assets: " + "; ".join(sorted(set(missing)))


def test_login_and_vercel_static_url_smoke_paths(monkeypatch):
    app_module = _load_test_app(monkeypatch)
    client = app_module.app.test_client()

    login = client.get("/login")
    assert login.status_code == 200
    assert b"/static/css/erp-refinement.css" in login.data
    assert b"/static/js/csrf.js" in login.data

    for asset_path in (
        "/static/css/styles.css",
        "/static/css/erp-refinement.css",
        "/static/js/csrf.js",
    ):
        response = client.get(asset_path)
        assert response.status_code == 200, asset_path
        assert response.data, asset_path


def test_vercel_function_bundle_keeps_application_code_and_templates():
    config = json.loads((ROOT / "vercel.json").read_text(encoding="utf-8"))
    function = config["functions"]["app.py"]
    assert function["includeFiles"] == "templates/**"
    excluded = function["excludeFiles"]
    for development_only in ("tests/**", "docs/**", "database/**", "scripts/**", "static/**"):
        assert development_only in excluded
    for runtime_path in (
        "app.py", "db.py", "routes/auth_routes.py",
        "routes/admin_routes.py", "routes/operational_overview_routes.py",
        "utils/auth_helpers.py", "utils/admin_access.py",
        "utils/ops_access_guard.py", "templates/login.html",
    ):
        assert (ROOT / runtime_path).is_file(), runtime_path


def test_migration_runner_tracks_checksums_and_uses_a_mysql_lock():
    runner = (ROOT / "scripts" / "migrate.py").read_text(encoding="utf-8")
    assert "GET_LOCK" in runner
    assert "RELEASE_LOCK" in runner
    assert "hashlib.sha256" in runner
    assert "schema_migrations" in runner
    assert "Create a new numbered migration" in runner
    assert "seed_rbac(apply_default_role_templates=True)" in runner
    assert (ROOT / "database" / "migrations" / "0009_supplier_invoice_finance_match.sql").is_file()
    assert (ROOT / "database" / "migrations" / "0010_wbs_hierarchy_weighted_progress.sql").is_file()
    assert (ROOT / "database" / "migrations" / "0011_project_scoped_wbs_foreign_keys.sql").is_file()


def test_clean_schema_contains_procurement_finance_reconciliation_tables():
    schema = (ROOT / "database" / "schema.sql").read_text(encoding="utf-8")
    for table in (
        "schema_migrations",
        "ops_procurement_rfqs",
        "ops_supplier_quotations",
        "ops_purchase_orders",
        "ops_purchase_order_items",
        "ops_goods_receipts",
        "ops_goods_receipt_items",
        "ops_supplier_invoices",
        "ops_wbs_nodes",
    ):
        assert f"CREATE TABLE `{table}`" in schema or f"CREATE TABLE {table} (" in schema
    assert "finance_transaction_id" in schema
    assert "wbs_node_id" in schema
    assert "predecessor_task_id" in schema
    assert "FOREIGN KEY (`parent_id`,`project_code`)" in schema
    assert "FOREIGN KEY (`wbs_node_id`,`project_code`)" in schema
    assert "FOREIGN KEY (`predecessor_task_id`,`project_code`)" in schema


def test_weighted_wbs_rollup_and_action_permissions_are_integrated():
    routes = (ROOT / "routes" / "operational_overview_routes.py").read_text(encoding="utf-8")
    guard = (ROOT / "utils" / "ops_access_guard.py").read_text(encoding="utf-8")
    assert "def _weighted_progress_by_project" in routes
    assert "weighted_progress = _weighted_progress_by_project" in routes
    assert "ops_wbs_node_create_api" in routes
    assert "ops_wbs_node_update_api" in routes
    assert "ops_wbs_node_delete_api" in routes
    assert '"ops_overview.ops_wbs_node_create_api": "wbs.create"' in guard
    assert '"ops_overview.ops_wbs_node_update_api": "wbs.edit"' in guard
    assert '"ops_overview.ops_wbs_node_delete_api": "wbs.delete"' in guard
    assert '"ops_overview.ops_schedule_task_assign_wbs_api": "schedules.edit"' in guard
