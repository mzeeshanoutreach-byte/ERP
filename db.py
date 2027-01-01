"""MySQL connection factory for local, Docker and Vercel runtimes.

Connections are intentionally request/operation scoped. Vercel can scale the
application across function instances, so production should use a database
provider's serverless connection proxy/pool where available.
"""
import os

import mysql.connector
from dotenv import load_dotenv

# Vercel CLI writes .env.local. Load it before .env so local Vercel settings win;
# values already exported by the shell still take priority.
load_dotenv(".env.local")
load_dotenv()


def _env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def get_db_connection():
    vercel_env = os.getenv("VERCEL_ENV", "").strip().lower()
    is_vercel_deployment = vercel_env in {"production", "preview"} or (
        os.getenv("VERCEL") == "1" and vercel_env != "development"
    )
    app_env = "production" if is_vercel_deployment else os.getenv("APP_ENV", "development").strip().lower()
    required = ("DB_HOST", "DB_USER", "DB_PASSWORD", "DB_NAME")
    missing = [name for name in required if not os.getenv(name)]

    if app_env == "production":
        if missing:
            raise RuntimeError(
                "Production database configuration is incomplete. Set: "
                + ", ".join(missing)
            )
        if not _env_bool("DB_SSL_ENABLED", True):
            raise RuntimeError("DB_SSL_ENABLED must be true in production.")
        if not _env_bool("DB_SSL_VERIFY_CERT", True) or not _env_bool(
            "DB_SSL_VERIFY_IDENTITY", True
        ):
            raise RuntimeError(
                "Production database TLS must verify both the certificate and hostname."
            )

    password = os.getenv("DB_PASSWORD")
    if not password:
        raise RuntimeError(
            "DB_PASSWORD is not configured. Copy .env.example to .env and set database credentials."
        )

    config = {
        "host": os.getenv("DB_HOST", "127.0.0.1"),
        "port": int(os.getenv("DB_PORT", "3306")),
        "user": os.getenv("DB_USER", "erp_app"),
        "password": password,
        "database": os.getenv("DB_NAME", "integrated_erp"),
        "connection_timeout": max(1, int(os.getenv("DB_CONNECT_TIMEOUT", "10"))),
        "charset": "utf8mb4",
        "collation": "utf8mb4_unicode_ci",
    }

    ssl_enabled = _env_bool("DB_SSL_ENABLED", app_env == "production")
    if ssl_enabled:
        config["ssl_verify_cert"] = _env_bool("DB_SSL_VERIFY_CERT", True)
        config["ssl_verify_identity"] = _env_bool("DB_SSL_VERIFY_IDENTITY", True)
        ssl_ca = os.getenv("DB_SSL_CA")
        if ssl_ca:
            config["ssl_ca"] = ssl_ca

    return mysql.connector.connect(**config)
