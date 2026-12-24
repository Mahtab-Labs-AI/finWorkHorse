"""FastAPI dependencies that give a request one transaction, scoped to the signed-in user."""

from collections.abc import Iterator
from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException
from sqlalchemy import Connection

from api.db.session import app_database, set_current_user


def current_user_id() -> UUID:
    """The signed-in user. Refuses everyone until #31 reads it from the session (ADR-0007)."""
    raise HTTPException(status_code=401, detail="Not signed in")


def tenant_connection(user_id: Annotated[UUID, Depends(current_user_id)]) -> Iterator[Connection]:
    with app_database().begin() as conn:
        set_current_user(conn, user_id)
        yield conn


# scope="function" ends the transaction before the response is sent. FastAPI's default ends it
# afterwards, so a commit that failed would already have been reported as a success.
TenantConnection = Annotated[Connection, Depends(tenant_connection, scope="function")]
