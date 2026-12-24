"""Each request runs in one transaction, scoped to its own user (#38, ADR-0009 rule 3)."""

import asyncio
import os
from collections.abc import Iterator
from contextlib import nullcontext, suppress
from typing import Annotated
from uuid import UUID

import httpx2
import pytest
from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from api.db.request import TenantConnection, current_user_id
from api.db.session import app_database
from api.tests.identities import create_person, resolve

pytestmark = pytest.mark.db


def user_from_header(x_test_user: Annotated[UUID, Header()]) -> UUID:
    """Test only: the app itself never takes the user from a header."""
    return x_test_user


@pytest.fixture
def database(monkeypatch: pytest.MonkeyPatch, app_engine: Engine) -> Iterator[Engine]:
    """The app's own engine, pointed at the test database."""
    monkeypatch.setenv("DATABASE_URL", os.environ["TEST_APP_DATABASE_URL"])
    app_database.cache_clear()
    yield app_database()
    app_database().dispose()
    app_database.cache_clear()


@pytest.fixture
def client(database: Engine) -> TestClient:
    app = FastAPI()
    app.dependency_overrides[current_user_id] = user_from_header

    @app.get("/users")
    def users(conn: TenantConnection) -> dict[str, object]:
        rows = conn.execute(text("SELECT id, settings, pg_backend_pid() AS pid FROM users")).all()
        return {
            "ids": [str(row.id) for row in rows],
            "settings": [row.settings for row in rows],
            "session": rows[0].pid,
        }

    @app.post("/theme")
    def theme(conn: TenantConnection, fail: bool = False) -> None:
        conn.execute(text("""UPDATE users SET settings = '{"theme": "dark"}'"""))
        if fail:
            raise HTTPException(status_code=409)

    @app.post("/commit-fails")
    def commit_fails(conn: TenantConnection) -> str:
        # A deferred constraint is checked only at commit, after the handler has returned.
        conn.execute(text("SET CONSTRAINTS transactions_account_id_trade_date_seq_uq DEFERRED"))
        conn.execute(
            text("""
                WITH account AS (INSERT INTO accounts (user_id, name, broker, type)
                                 SELECT id, 'Main', 'X', 'ira' FROM users RETURNING id, user_id)
                INSERT INTO transactions
                       (user_id, account_id, type, trade_date, seq, amount, row_hash)
                SELECT user_id, id, 'deposit', '2026-01-02', 1, 1, hash
                FROM account, unnest(ARRAY['first', 'second']) AS hash
            """)
        )
        return "saved"

    @app.post("/caught-error")
    def caught_error(conn: TenantConnection, savepoint: bool) -> str:
        conn.execute(text("""UPDATE users SET settings = '{"theme": "dark"}'"""))
        with suppress(DBAPIError), conn.begin_nested() if savepoint else nullcontext():
            conn.execute(text("SELECT 1 / 0"))
        return "saved"

    @app.post("/own-rollback")
    def own_rollback(conn: TenantConnection) -> str:
        conn.execute(text("""UPDATE users SET settings = '{"theme": "dark"}'"""))
        conn.rollback()
        return "saved"

    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def a_and_b(app_engine: Engine) -> tuple[dict[str, str], dict[str, str]]:
    """The request headers of two users."""
    with app_engine.begin() as conn:
        a, b = create_person(conn).user_id, create_person(conn).user_id
    return {"X-Test-User": str(a)}, {"X-Test-User": str(b)}


Headers = tuple[dict[str, str], dict[str, str]]


def test_requests_on_one_connection_never_mix_users(client: TestClient, a_and_b: Headers) -> None:
    a, b = a_and_b
    seen = [client.get("/users", headers=user).json() for user in (a, b, a)]
    assert [response["ids"] for response in seen] == [[user["X-Test-User"]] for user in (a, b, a)]
    assert len({response["session"] for response in seen}) == 1, "the pool reused no connection"


def test_a_request_commits(client: TestClient, a_and_b: Headers) -> None:
    a, b = a_and_b
    assert client.post("/theme", headers=a).status_code == 200
    assert client.get("/users", headers=a).json()["settings"] == [{"theme": "dark"}]
    assert client.get("/users", headers=b).json()["settings"] == [{}]


def test_an_error_rolls_the_request_back(client: TestClient, a_and_b: Headers) -> None:
    a, _ = a_and_b
    assert client.post("/theme?fail=true", headers=a).status_code == 409
    assert client.get("/users", headers=a).json()["settings"] == [{}]


def test_a_failed_commit_is_never_reported_as_success(client: TestClient, a_and_b: Headers) -> None:
    a, _ = a_and_b
    assert client.post("/commit-fails", headers=a).status_code == 500


def test_a_caught_error_that_lost_the_writes_is_not_a_success(
    client: TestClient, a_and_b: Headers
) -> None:
    # PostgreSQL answers COMMIT on an aborted transaction with a rollback and no error.
    a, _ = a_and_b
    assert client.post("/caught-error?savepoint=false", headers=a).status_code == 500
    assert client.get("/users", headers=a).json()["settings"] == [{}]


def test_a_handler_that_rolls_back_itself_is_not_a_success(
    client: TestClient, a_and_b: Headers
) -> None:
    assert client.post("/own-rollback", headers=a_and_b[0]).status_code == 500


def test_a_savepoint_keeps_the_writes_around_a_caught_error(
    client: TestClient, a_and_b: Headers
) -> None:
    a, _ = a_and_b
    assert client.post("/caught-error?savepoint=true", headers=a).status_code == 200
    assert client.get("/users", headers=a).json()["settings"] == [{"theme": "dark"}]


def test_a_burst_of_requests_waits_instead_of_failing(client: TestClient, a_and_b: Headers) -> None:
    # Well above both the pool size and the 40 worker threads that sync handlers share.
    async def burst() -> list[httpx2.Response]:
        transport = httpx2.ASGITransport(app=client.app, raise_app_exceptions=False)
        async with httpx2.AsyncClient(transport=transport, base_url="http://test") as http:
            return await asyncio.gather(
                *(http.get("/users", headers=a_and_b[0]) for _ in range(120))
            )

    assert {response.status_code for response in asyncio.run(burst())} == {200}


def test_database_errors_do_not_contain_parameters(database: Engine) -> None:
    claims = ("http://idp.example.test", "secret-subject", "secret@example.test")
    with database.connect() as conn, pytest.raises(DBAPIError) as error:
        resolve(conn, *claims)
    assert "auth_resolve_user: issuer must" in str(error.value)
    assert not [claim for claim in claims if claim in str(error.value)]


@pytest.mark.parametrize(
    ("setting", "value"), [("statement_timeout", "15s"), ("lock_timeout", "3s")]
)
def test_a_statement_cannot_wait_forever(database: Engine, setting: str, value: str) -> None:
    with database.connect() as conn:
        assert conn.execute(text(f"SHOW {setting}")).scalar_one() == value


def test_a_dropped_network_is_noticed_on_an_open_connection(database: Engine) -> None:
    # statement_timeout is the server's, so it can't help when the server is unreachable.
    with database.connect() as conn:
        driver = conn.connection.driver_connection
        assert driver is not None
        parameters = driver.info.get_parameters()
    wanted = {"tcp_user_timeout", "keepalives_idle", "keepalives_interval", "keepalives_count"}
    assert {name: parameters.get(name) for name in wanted} == {
        "tcp_user_timeout": "15000",
        "keepalives_idle": "5",
        "keepalives_interval": "5",
        "keepalives_count": "2",
    }
