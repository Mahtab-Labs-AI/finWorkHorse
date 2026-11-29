"""The liveness endpoint that docker compose and the CI smoke test (#27) call."""

from fastapi.testclient import TestClient

from api.main import app


def test_health_returns_ok() -> None:
    response = TestClient(app).get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
