import os
import secrets
import warnings
import hmac
from datetime import timedelta

from dotenv import load_dotenv
from flask import Flask, jsonify, redirect, render_template, request, session, url_for
from jinja2 import TemplateNotFound
from werkzeug.exceptions import HTTPException
from markupsafe import Markup, escape

from db import get_db_connection

from routes.admin_routes import admin_bp
from routes.auth_routes import auth_bp
from routes.operational_overview_routes import ops_overview_bp

load_dotenv(".env.local")
load_dotenv()


def _env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


app = Flask(__name__)
vercel_env = os.getenv("VERCEL_ENV", "").strip().lower()
is_vercel_deployment = vercel_env in {"production", "preview"} or (
    os.getenv("VERCEL") == "1" and vercel_env != "development"
)
app_env = "production" if is_vercel_deployment else os.getenv("APP_ENV", "development").strip().lower()
secret_key = os.getenv("FLASK_SECRET_KEY")
if not secret_key:
    if app_env == "production":
        raise RuntimeError("FLASK_SECRET_KEY must be set when APP_ENV=production.")
    secret_key = secrets.token_hex(32)
    warnings.warn(
        "FLASK_SECRET_KEY is unset; a temporary development key is being used. "
        "Set it in .env to keep sessions valid across restarts.",
        RuntimeWarning,
    )

app.config.update(
    SECRET_KEY=secret_key,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=_env_bool("SESSION_COOKIE_SECURE", app_env == "production"),
    PERMANENT_SESSION_LIFETIME=timedelta(hours=int(os.getenv("SESSION_LIFETIME_HOURS", "8"))),
    MAX_CONTENT_LENGTH=int(os.getenv("MAX_CONTENT_LENGTH", str(16 * 1024 * 1024))),
)

app.register_blueprint(auth_bp)
app.register_blueprint(admin_bp)
app.register_blueprint(ops_overview_bp)


@app.errorhandler(403)
def handle_forbidden(err):
    message = getattr(err, "description", None) or "You have no access to this page."
    if request.path.startswith(("/operations/api/", "/admin/api/")) or request.is_json:
        return jsonify({"ok": False, "error": message}), 403
    try:
        return render_template("operations/no_access.html", message=message), 403
    except TemplateNotFound:
        return message, 403


@app.errorhandler(HTTPException)
def handle_http_exception(err):
    """Return stable JSON errors for operational APIs without exposing internals."""
    if request.path.startswith(("/operations/api/", "/admin/api/")) or request.is_json:
        return jsonify({
            "ok": False,
            "error": getattr(err, "description", None) or "The request could not be completed.",
        }), err.code
    return err


@app.get("/healthz")
def healthz():
    """Platform liveness probe; deliberately does not depend on MySQL."""
    response = jsonify({"status": "ok"})
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/readyz")
def readyz():
    """Readiness probe that checks the configured MySQL connection."""
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT 1")
        cursor.fetchone()
        # Refuse traffic when required schema migrations have not been applied.
        cursor.execute("SELECT session_version FROM users LIMIT 0")
        cursor.fetchall()
        cursor.execute("SELECT id FROM ops_inventory_movements LIMIT 0")
        cursor.fetchall()
        cursor.execute("SELECT id FROM ops_purchase_orders LIMIT 0")
        cursor.fetchall()
        cursor.execute("SELECT id FROM ops_supplier_invoices LIMIT 0")
        cursor.fetchall()
        response = jsonify({"status": "ready", "database": "available", "schema": "compatible"})
        response.headers["Cache-Control"] = "no-store"
        return response, 200
    except Exception:
        app.logger.exception("Database readiness check failed.")
        response = jsonify({"status": "not_ready"})
        response.headers["Cache-Control"] = "no-store"
        return response, 503
    finally:
        if cursor:
            cursor.close()
        if conn:
            conn.close()


@app.route("/")
def index():
    return redirect(url_for("auth.login"))


@app.route("/clients")
def clients_page():
    # Keep the legacy URL, but route through the authenticated admin endpoint.
    return redirect(url_for("admin.clients_consultants"))





def _csrf_session_token():
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


@app.context_processor
def inject_security_context():
    def csrf_field():
        return Markup(
            '<input type="hidden" name="csrf_token" value="'
            + escape(_csrf_session_token())
            + '">'
        )

    return {
        "csrf_token": _csrf_session_token,
        "csrf_field": csrf_field,
    }


@app.before_request
def protect_state_changing_requests():
    """Synchronizer-token CSRF defence for form posts and browser AJAX."""
    if request.method in {"GET", "HEAD", "OPTIONS", "TRACE"}:
        return None

    expected = session.get("_csrf_token")
    supplied = request.headers.get("X-CSRFToken") or request.form.get("csrf_token")
    if not expected or not supplied or not hmac.compare_digest(str(expected), str(supplied)):
        return jsonify({"ok": False, "error": "CSRF validation failed. Refresh the page and try again."}), 400
    return None


@app.after_request
def add_security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if request.path in {"/login", "/healthz", "/readyz"} or session.get("user_id"):
        response.headers.setdefault("Cache-Control", "no-store")
    if app_env == "production":
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return response

if __name__ == "__main__":
    app.run(
        host=os.getenv("FLASK_HOST", "127.0.0.1"),
        port=int(os.getenv("FLASK_PORT", "5000")),
        debug=_env_bool("FLASK_DEBUG", False),
    )
