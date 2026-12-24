"""FastAPI dependencies that give a request one transaction, scoped to the signed-in user."""

import asyncio
from collections.abc import AsyncIterator, Iterator
from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException
from psycopg.pq import TransactionStatus
from sqlalchemy import Connection

from api.db.session import POOL_SIZE, app_database, set_current_user

# After this long a request gets a 503. The pool's own timeout never applies, because only as many
# requests as it has connections get past the queue.
SLOT_WAIT_SECONDS = 10.0
_free_connections = asyncio.Semaphore(POOL_SIZE)


def current_user_id() -> UUID:
    """The signed-in user. Refuses everyone until #31 reads it from the session (ADR-0007)."""
    raise HTTPException(status_code=401, detail="Not signed in")


async def connection_slot() -> AsyncIterator[None]:
    """Wait here, on the event loop, until the pool has a connection free.

    Waiting inside the pool would hold a worker thread. A burst could then take every thread, and
    the requests that hold the connections could never run and give them back.
    """
    try:
        async with asyncio.timeout(SLOT_WAIT_SECONDS):
            await _free_connections.acquire()
    except TimeoutError:
        raise HTTPException(
            status_code=503, detail="The database is busy", headers={"Retry-After": "5"}
        ) from None
    try:
        yield
    finally:
        _free_connections.release()


def tenant_connection(
    # The user comes first, so a refused request never waits for a connection.
    user_id: Annotated[UUID, Depends(current_user_id)],
    _slot: Annotated[None, Depends(connection_slot, scope="function")],
) -> Iterator[Connection]:
    with app_database().begin() as conn:
        set_current_user(conn, user_id)
        yield conn
        _refuse_lost_writes(conn)


def _refuse_lost_writes(conn: Connection) -> None:
    """Fail a request whose handler caught a database error, or ended the transaction itself.

    An error aborts the transaction, and PostgreSQL answers its COMMIT with a rollback and no
    error, so the writes would be lost behind a 200. Wrap a statement that may fail in
    `with conn.begin_nested():`, which keeps the rest of the transaction. A handler's own
    `conn.rollback()` would lose them the same way.
    """
    driver = conn.connection.driver_connection
    if driver is None or driver.info.transaction_status != TransactionStatus.INTRANS:
        raise RuntimeError("The request's transaction was aborted or ended: use begin_nested()")


# scope="function" ends the transaction before the response is sent. FastAPI's default ends it
# afterwards, so a commit that failed would already have been reported as a success.
TenantConnection = Annotated[Connection, Depends(tenant_connection, scope="function")]
