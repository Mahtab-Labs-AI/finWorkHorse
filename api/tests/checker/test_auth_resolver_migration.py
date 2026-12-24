"""Migration 0004's start check on existing user_identities rows (ADR-0012 decision 4)."""

from collections.abc import Iterator
from uuid import UUID, uuid4

import psycopg
import pytest
from sqlalchemy.engine import URL

from api.db.check import catalog_changes, catalog_snapshot
from api.tests.checker.test_default_privileges import run_alembic

pytestmark = pytest.mark.checker

IDENTITIES = "SELECT id, user_id, issuer, subject FROM user_identities"


@pytest.fixture
def at_0003(superuser_conninfo: str, owner_url: URL) -> Iterator[psycopg.Connection]:
    assert run_alembic(owner_url, "upgrade", "0003").returncode == 0
    try:
        with psycopg.connect(superuser_conninfo, autocommit=True) as conn:
            yield conn
    finally:
        assert run_alembic(owner_url, "downgrade", "base").returncode == 0


def add_identity(conn: psycopg.Connection, issuer: str) -> UUID:
    user_id = uuid4()
    conn.execute("INSERT INTO users (id, email) VALUES (%s, 'a@example.test')", (user_id,))
    conn.execute(
        "INSERT INTO user_identities (user_id, issuer, subject) VALUES (%s, %s, 'subject')",
        (user_id, issuer),
    )
    return user_id


@pytest.mark.parametrize("issuer", ["accounts.example.test", "http://idp.example.test"])
def test_0004_refuses_an_existing_bad_issuer(
    at_0003: psycopg.Connection, owner_url: URL, issuer: str
) -> None:
    add_identity(at_0003, issuer)
    catalog, rows = catalog_snapshot(at_0003), at_0003.execute(IDENTITIES).fetchall()
    result = run_alembic(owner_url, "upgrade", "0004")
    # Booleans only, so a failure never prints alembic's own output.
    refused = "0004: 1 user_identities row(s) have an issuer" in result.stderr
    echoed = issuer in result.stderr
    assert (result.returncode != 0, refused, echoed) == (True, True, False)
    assert catalog_changes(catalog, catalog_snapshot(at_0003)) == []
    assert at_0003.execute(IDENTITIES).fetchall() == rows
    assert at_0003.execute("SELECT version_num FROM alembic_version").fetchall() == [("0003",)]


def test_0004_keeps_an_existing_valid_identity(at_0003: psycopg.Connection, owner_url: URL) -> None:
    user_id = add_identity(at_0003, "https://idp.example.test")
    assert run_alembic(owner_url, "upgrade", "0004").returncode == 0
    resolved = at_0003.execute(
        "SELECT public.auth_resolve_user('https://idp.example.test', 'subject', 'b@example.test')"
    ).fetchone()
    assert resolved == (user_id,)
