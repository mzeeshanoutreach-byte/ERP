import os
import secrets
import warnings
from datetime import timedelta

from dotenv import load_dotenv
from flask import Flask, jsonify, redirect, render_template, request, url_for
from jinja2 import TemplateNotFound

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
app_env = os.getenv("APP_ENV", "development").strip().lower()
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
    if request.path.startswith("/operations/api/") or request.is_json:
        return jsonify({"ok": False, "error": message}), 403
    try:
        return render_template("operations/no_access.html", message=message), 403
    except TemplateNotFound:
        return message, 403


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
        response = jsonify({"status": "ready", "database": "available"})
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


if __name__ == "__main__":
    app.run(
        host=os.getenv("FLASK_HOST", "127.0.0.1"),
        port=int(os.getenv("FLASK_PORT", "5000")),
        debug=_env_bool("FLASK_DEBUG", False),
    )
