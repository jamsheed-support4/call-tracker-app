"""DATABASE_URL driver normalisation (app/core/config.py).

Render gives a plain postgresql:// URL; SQLAlchemy 2.1 maps that to psycopg
(v3), which isn't installed. The app must always end up on psycopg2.
"""
import pytest
from sqlalchemy import create_engine

from app.core.config import Settings, normalize_database_url

PG2 = "postgresql+psycopg2"


@pytest.mark.parametrize("url, expected", [
    # postgres:// (Heroku/Render style)
    ("postgres://u:pw@db.example.com:5432/app",
     f"{PG2}://u:pw@db.example.com:5432/app"),
    ("postgres://u@db.example.com/app",
     f"{PG2}://u@db.example.com/app"),
    ("postgres://u:pw@db.example.com/app?sslmode=require",
     f"{PG2}://u:pw@db.example.com/app?sslmode=require"),
    ("postgres://u@db.example.com/app?sslmode=require&connect_timeout=10",
     f"{PG2}://u@db.example.com/app?sslmode=require&connect_timeout=10"),
    # postgresql:// with no driver
    ("postgresql://u:pw@db.example.com:5432/app",
     f"{PG2}://u:pw@db.example.com:5432/app"),
    ("postgresql://u@db.example.com/app",
     f"{PG2}://u@db.example.com/app"),
    ("postgresql://u:pw@db.example.com/app?sslmode=require",
     f"{PG2}://u:pw@db.example.com/app?sslmode=require"),
    ("postgresql://u@db.example.com/app?sslmode=require&connect_timeout=10",
     f"{PG2}://u@db.example.com/app?sslmode=require&connect_timeout=10"),
    # Scheme case doesn't matter
    ("PostgreSQL://u:pw@h/app", f"{PG2}://u:pw@h/app"),
])
def test_driverless_postgres_urls_get_psycopg2(url, expected):
    assert normalize_database_url(url) == expected


@pytest.mark.parametrize("url", [
    # Already psycopg2
    f"{PG2}://u:pw@db.example.com:5432/app",
    f"{PG2}://u@db.example.com/app",
    f"{PG2}://u:pw@db.example.com/app?sslmode=require",
    f"{PG2}://u@db.example.com/app?sslmode=require&connect_timeout=10",
    # Another driver named explicitly: left alone
    "postgresql+psycopg://u:pw@h/app",
    "postgresql+asyncpg://u:pw@h/app?ssl=require",
    # Not Postgres / not a URL
    "sqlite:///./local.db",
    "sqlite://",
    "not a url",
])
def test_urls_that_name_a_driver_are_unchanged(url):
    assert normalize_database_url(url) == url


def test_password_with_special_characters_is_untouched():
    # Percent-encoded @ and : in the password, plus a query string.
    url = "postgres://u:p%40ss%3Aw0rd@h:6543/app?sslmode=require"
    assert normalize_database_url(url) == f"{PG2}://u:p%40ss%3Aw0rd@h:6543/app?sslmode=require"


def test_idempotent():
    once = normalize_database_url("postgresql://u:pw@h/app?sslmode=require")
    assert normalize_database_url(once) == once


@pytest.mark.parametrize("env_url", [
    "postgres://u:pw@h/app",
    "postgresql://u:pw@h/app?sslmode=require",
    f"{PG2}://u:pw@h/app",
])
def test_settings_normalises_database_url(monkeypatch, env_url):
    monkeypatch.setenv("DATABASE_URL", env_url)
    url = Settings(_env_file=None).database_url
    assert url.startswith(f"{PG2}://")


@pytest.mark.parametrize("env_url", [
    "postgres://u:pw@h/app",
    "postgresql://u@h/app?sslmode=require",
])
def test_engine_uses_psycopg2(monkeypatch, env_url):
    """The deploy blocker itself: building an engine from a plain Postgres URL
    must not try to import psycopg (v3). create_engine doesn't connect."""
    monkeypatch.setenv("DATABASE_URL", env_url)
    engine = create_engine(Settings(_env_file=None).database_url)
    try:
        assert engine.dialect.driver == "psycopg2"
    finally:
        engine.dispose()


def test_app_engine_uses_psycopg2():
    from app.db.session import engine
    assert engine.dialect.driver == "psycopg2"
