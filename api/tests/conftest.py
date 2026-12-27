"""A signed-in client for every test, and fwh_app's engine for the db and owner tests."""

import os
from collections.abc import Iterator
from uuid import UUID

import pytest
from fakeredis import FakeRedis
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine

from api.auth.session import COOKIE, SessionStore
from api.main import app

USER_ID = UUID("0193f3a0-0000-7000-8000-00000000000a")


@pytest.fixture(autouse=True)
def _unredacted_logs(monkeypatch: pytest.MonkeyPatch) -> None:
    """Redaction would also hide a leak from the tests that look for one in what we log.

    Its own tests start a real server.
    """
    monkeypatch.setattr("api.main.install_redaction", lambda: None)


@pytest.fixture
def redis() -> FakeRedis:
    return FakeRedis()


@pytest.fixture
def sessions(redis: FakeRedis, monkeypatch: pytest.MonkeyPatch) -> SessionStore:
    """The app's session store, on a Redis of this test's own."""
    store = SessionStore(redis, "settings")
    monkeypatch.setattr(app.state, "sessions", store, raising=False)
    return store


def sign_in(sessions: SessionStore, amr: tuple[str, ...] = ()) -> TestClient:
    cookie = sessions.create(USER_ID, "google", amr, None)
    return TestClient(app, base_url="https://testserver", cookies={COOKIE: cookie})


@pytest.fixture
def signed_in(sessions: SessionStore) -> TestClient:
    return sign_in(sessions)


# The db and owner tests run only inside make migrations-check.
@pytest.fixture(scope="session")
def app_engine() -> Iterator[Engine]:
    """An engine signed in as fwh_app, the role the API and workers use."""
    url = os.environ.get("TEST_APP_DATABASE_URL")
    if not url:
        # A failure, not a skip: a database test that silently doesn't run proves nothing.
        pytest.fail("TEST_APP_DATABASE_URL is not set; run make migrations-check.", pytrace=False)
    engine = create_engine(url)
    yield engine
    engine.dispose()
