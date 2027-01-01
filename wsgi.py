"""WSGI entry point for Gunicorn and production hosting."""
from app import app

__all__ = ["app"]
