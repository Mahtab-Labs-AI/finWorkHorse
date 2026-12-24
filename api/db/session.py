"""The app's engine, and the per-transaction tenant scope for row-level security (ADR-0011)."""

import os
from functools import lru_cache
from uuid import UUID

from psycopg import Connection as PsycopgConnection
from sqlalchemy import Connection, Engine, create_engine, event, text

# Connections per process. api/db/request.py admits this many requests at a time.
POOL_SIZE = 15
# A stalled database must fail requests, not hold their connections forever. A job that needs longer
# can SET LOCAL statement_timeout.
CONNECT_TIMEOUT_SECONDS = 5
STATEMENT_TIMEOUT_SECONDS = 15
# Well below the 10 seconds that requests queue for a connection (request.py), so statements stuck
# on one user's locked rows give their connections back before other users get a 503.
LOCK_TIMEOUT_SECONDS = 3


@lru_cache(maxsize=1)
def app_database() -> Engine:
    """The process's one engine, signed in as fwh_app. Created on first use, so /health and the
    unit tests need no database."""
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is not set")
    # hide_parameters: SQLAlchemy would otherwise put values such as an email into error text.
    engine = create_engine(
        url,
        hide_parameters=True,
        pool_pre_ping=True,
        pool_size=POOL_SIZE,
        max_overflow=0,
        connect_args={
            "connect_timeout": CONNECT_TIMEOUT_SECONDS,
            "options": f"-c statement_timeout={STATEMENT_TIMEOUT_SECONDS}s"
            f" -c lock_timeout={LOCK_TIMEOUT_SECONDS}s",
            # statement_timeout is the server's. These notice, within about 15 seconds, that an open
            # connection's network is gone; Linux alone would keep trying for many minutes.
            "tcp_user_timeout": 15_000,  # Milliseconds
            "keepalives_idle": 5,
            "keepalives_interval": 5,
            "keepalives_count": 2,
        },
    )
    event.listen(engine, "connect", _require_app_role)
    return engine


def _require_app_role(connection: PsycopgConnection, _record: object) -> None:
    # Row-level security doesn't hold back a superuser, and fwh_owner has policies of its own.
    if connection.info.user != "fwh_app":
        connection.close()
        raise RuntimeError("The app must connect as fwh_app (ADR-0011): check DATABASE_URL.")


def set_current_user(conn: Connection, user_id: UUID) -> None:
    """Scope the current transaction to one user: the bindable form of SET LOCAL app.user_id."""
    conn.execute(text("SELECT set_config('app.user_id', :uid, true)"), {"uid": str(user_id)})
