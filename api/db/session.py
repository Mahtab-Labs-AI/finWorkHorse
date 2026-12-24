"""The app's engine, and the per-transaction tenant scope for row-level security (ADR-0011)."""

import os
from functools import lru_cache
from uuid import UUID

from sqlalchemy import Connection, Engine, create_engine, text


@lru_cache(maxsize=1)
def app_database() -> Engine:
    """The process's one engine, signed in as fwh_app. Created on first use, so /health and the
    unit tests need no database."""
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is not set")
    # hide_parameters: SQLAlchemy would otherwise put values such as an email into error text.
    return create_engine(url, hide_parameters=True, pool_pre_ping=True)


def set_current_user(conn: Connection, user_id: UUID) -> None:
    """Scope the current transaction to one user: the bindable form of SET LOCAL app.user_id."""
    conn.execute(text("SELECT set_config('app.user_id', :uid, true)"), {"uid": str(user_id)})
