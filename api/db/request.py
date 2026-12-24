"""FastAPI dependencies that give a request one transaction, scoped to the signed-in user."""

import asyncio
from collections.abc import AsyncIterator, Iterator
from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException
from sqlalchemy import Connection

from api.db.session import POOL_SIZE, app_database, set_current_user

_free_connections = asyncio.Semaphore(POOL_SIZE)


def current_user_id() -> UUID:
    """The signed-in user. Refuses everyone until #31 reads it from the session (ADR-0007)."""
    raise HTTPException(status_code=401, detail="Not signed in")


async def connection_slot() -> AsyncIterator[None]:
    """Wait here, on the event loop, until the pool has a connection free.

    Waiting inside the pool would hold a worker thread. A burst could then take every thread, and
    the requests that hold the connections could never run and give them back.
    """
    async with _free_connections:
        yield


def tenant_connection(
    # The user comes first, so a refused request never waits for a connection.
    user_id: Annotated[UUID, Depends(current_user_id)],
    _slot: Annotated[None, Depends(connection_slot, scope="function")],
) -> Iterator[Connection]:
    with app_database().begin() as conn:
        set_current_user(conn, user_id)
        yield conn


# scope="function" ends the transaction before the response is sent. FastAPI's default ends it
# afterwards, so a commit that failed would already have been reported as a success.
TenantConnection = Annotated[Connection, Depends(tenant_connection, scope="function")]
