import os

import mysql.connector
from dotenv import load_dotenv

load_dotenv()


def get_db_connection():
    password = os.getenv("DB_PASSWORD")
    if not password:
        raise RuntimeError(
            "DB_PASSWORD is not configured. Copy .env.example to .env and set database credentials."
        )

    return mysql.connector.connect(
        host=os.getenv("DB_HOST", "127.0.0.1"),
        port=int(os.getenv("DB_PORT", "3306")),
        user=os.getenv("DB_USER", "erp_app"),
        password=password,
        database=os.getenv("DB_NAME", "integrated_erp"),
        connection_timeout=int(os.getenv("DB_CONNECT_TIMEOUT", "10")),
        charset="utf8mb4",
        collation="utf8mb4_unicode_ci",
    )
