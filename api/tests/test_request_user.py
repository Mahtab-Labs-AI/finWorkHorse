"""The per-request user dependency, as far as it can be tested without a database (#38)."""

import asyncio
import socket
from uuid import uuid4

import httpx2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from api.db import request, session
from api.db.request import TenantConnection, current_user_id


def test_a_request_without_a_user_is_refused_before_the_database_is_used(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    app = FastAPI()

    @app.get("/probe")
    def probe(conn: TenantConnection) -> None:
        raise AssertionError("the handler must not run")

    response = TestClient(app).get("/probe")
    assert (response.status_code, response.json()) == (401, {"detail": "Not signed in"})


def test_a_request_gives_up_when_no_connection_comes_free(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(request, "_free_connections", asyncio.Semaphore(0))
    monkeypatch.setattr(request, "SLOT_WAIT_SECONDS", 0.05, raising=False)
    app = FastAPI()
    app.dependency_overrides[current_user_id] = uuid4

    @app.get("/probe")
    def probe(conn: TenantConnection) -> None:
        raise AssertionError("the handler must not run")

    async def get() -> httpx2.Response:
        transport = httpx2.ASGITransport(app=app)
        async with httpx2.AsyncClient(transport=transport, base_url="http://test") as http:
            return await asyncio.wait_for(http.get("/probe"), timeout=5)

    response = asyncio.run(get())
    assert response.status_code == 503
    assert response.headers["Retry-After"] == "5"


def test_connecting_to_a_silent_server_gives_up(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(session, "CONNECT_TIMEOUT_SECONDS", 2, raising=False)
    with socket.create_server(("127.0.0.1", 0)) as silent:  # Accepts, then never answers
        port = silent.getsockname()[1]
        monkeypatch.setenv("DATABASE_URL", f"postgresql+psycopg://fwh_app:x@127.0.0.1:{port}/x")
        session.app_database.cache_clear()
        try:
            with pytest.raises(OperationalError, match="timeout"):
                session.app_database().connect()
        finally:
            session.app_database.cache_clear()
