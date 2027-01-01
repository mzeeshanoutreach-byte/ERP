import ast
import json
import re
import sys
from pathlib import Path

from jinja2 import Environment

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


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
    assert "SELECT id, full_name, email, role, is_active, account_status, locked_until" in helpers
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
    assert "Release blocker — project-level authorization is incomplete" in security
    assert "record IDs" in security



def test_vercel_deployment_config_targets_the_flask_app():
    config = json.loads((ROOT / "vercel.json").read_text(encoding="utf-8"))
    assert "app.py" in config["functions"]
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
    assert response.get_json() == {"status": "ready", "database": "available"}
    cursor.execute.assert_called_once_with("SELECT 1")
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
