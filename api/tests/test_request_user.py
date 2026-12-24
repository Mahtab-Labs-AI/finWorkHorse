"""Until sign-in exists (#31), the per-request user dependency refuses every request."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.db.request import TenantConnection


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
