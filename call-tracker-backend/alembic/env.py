"""Alembic environment: uses the app's DATABASE_URL and model metadata.

The URL comes from app.core.config, i.e. the DATABASE_URL env var, falling back
to .env — which holds the PRODUCTION URL. Set DATABASE_URL explicitly when
running alembic on your machine, or run it inside the compose api container.

Guard: alembic refuses any non-local database host unless ALLOW_PROD_MIGRATIONS=1
is set. The check runs before any connection is opened.
"""
import os
import sys

from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool
from sqlalchemy.engine import make_url

from app import models  # noqa: F401  (registers every table on Base.metadata)
from app.core.config import settings
from app.db.session import Base

# This machine, or the compose `db` service.
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "db", "host.docker.internal"}

_host = make_url(settings.database_url).host
if _host not in LOCAL_HOSTS and os.getenv("ALLOW_PROD_MIGRATIONS") != "1":
    sys.exit(
        f"Refusing to run migrations against non-local host {_host!r}. "
        "Set DATABASE_URL to a local database, or set ALLOW_PROD_MIGRATIONS=1 "
        "if you really mean to migrate this server."
    )

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=settings.database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(settings.database_url, poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
