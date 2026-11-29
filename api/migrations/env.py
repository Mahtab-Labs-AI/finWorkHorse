"""Alembic environment: online migrations only, connected as fwh_owner (ADR-0011)."""

import os

from alembic import context
from sqlalchemy import create_engine, pool

from api.db.naming import metadata


def run_migrations_online() -> None:
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise SystemExit("DATABASE_URL is not set; use make db-migrate or make migrations-check.")
    engine = create_engine(url, poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    raise SystemExit("Offline (--sql) migrations are not supported.")
run_migrations_online()
