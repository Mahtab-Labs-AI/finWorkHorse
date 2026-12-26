"""Sign-in sessions: who gets in, for how long, and what Redis holds (ADR-0007 decision 2)."""

import json
import socket
import time
from collections.abc import Callable
from typing import Any

import pytest
from fakeredis import FakeRedis, FakeServer
from fastapi.testclient import TestClient

from api.auth import session
from api.auth.session import COOKIE, SessionStore
from api.db.request import current_user_id
from api.main import app
from api.tests.auth.mock_issuer import SHAPES
from api.tests.conftest import USER_ID, sign_in

SESSION = "/api/v1/auth/session"
SIGN_OUT = "/api/v1/auth/sign-out"
HOUR = 3600


@pytest.fixture
def later(monkeypatch: pytest.MonkeyPatch) -> Callable[[int], None]:
    """Move the clock of the app and of Redis forward."""
    real, moved = time.time, 0

    def move(seconds: int) -> None:
        nonlocal moved
        moved += seconds
        monkeypatch.setattr(time, "time", lambda: real() + moved)

    return move


@pytest.mark.parametrize("shape", SHAPES)
def test_a_session_keeps_what_the_provider_reported(sessions: SessionStore, shape: str) -> None:
    amr = tuple(SHAPES[shape]["amr"])
    cookie = sessions.create(USER_ID, shape, amr, 1_800_000_000)

    found = sessions.read(cookie)

    assert found is not None
    assert (found.user_id, found.provider, found.amr) == (USER_ID, shape, amr)
    assert found.auth_time == 1_800_000_000


def test_the_web_app_sees_only_what_it_needs(sessions: SessionStore) -> None:
    for amr, reported in (((), False), (("pwd", "mfa"), True)):
        response = sign_in(sessions, amr=amr).get(SESSION)

        assert response.headers["Cache-Control"] == "no-store"
        body = response.json()
        assert len(body.pop("csrf_token")) >= 43
        assert body == {"provider": "google", "amr": list(amr), "mfa_reported": reported}


@pytest.mark.parametrize("cookie", [None, "", "made-up", "é" * 9000])
def test_no_valid_cookie_is_not_signed_in(sessions: SessionStore, cookie: str | None) -> None:
    client = TestClient(app, base_url="https://testserver")
    headers = [] if cookie is None else [(b"Cookie", f"{COOKIE}={cookie}".encode("latin-1"))]

    response = client.get(SESSION, headers=headers)

    assert (response.status_code, response.json()) == (401, {"detail": "Not signed in"})


def test_nobody_is_signed_in_without_a_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AUTH_PROVIDERS", "")
    with TestClient(app, base_url="https://testserver", cookies={COOKIE: "x"}) as client:
        assert client.get(SESSION).status_code == 401


def test_a_session_ends_an_hour_after_the_last_request(
    signed_in: TestClient, later: Callable[[int], None]
) -> None:
    for _ in range(3):
        later(HOUR - 60)
        assert signed_in.get(SESSION).status_code == 200
    later(HOUR + 1)
    assert signed_in.get(SESSION).status_code == 401


def test_a_session_in_use_still_ends_after_twelve_hours(
    signed_in: TestClient, redis: Any, later: Callable[[int], None]
) -> None:
    for _ in range(23):
        later(HOUR // 2)
        assert signed_in.get(SESSION).status_code == 200
    later(HOUR // 2 - 60)
    assert signed_in.get(SESSION).status_code == 200
    assert redis.ttl(redis.keys()[0]) <= 60  # Redis drops it on time too
    later(60)
    assert signed_in.get(SESSION).status_code == 401


def test_changed_settings_end_every_session(sessions: SessionStore, redis: Any) -> None:
    cookie = sessions.create(USER_ID, "google", (), None)
    changed = SessionStore(redis, "someone left the allowlist")

    assert changed.read(cookie) is None
    assert redis.keys() == []


def test_sign_out_takes_effect_at_once(sessions: SessionStore) -> None:
    client, other = sign_in(sessions), sign_in(sessions)
    old = client.cookies[COOKIE]
    token = client.get(SESSION).json()["csrf_token"]

    response = client.post(SIGN_OUT, headers={"X-CSRF-Token": token})

    assert response.status_code == 204
    cleared = response.headers["Set-Cookie"]
    for part in ("Path=/", "Secure", "HttpOnly", "SameSite=lax", "Max-Age=0"):
        assert part in cleared
    client.cookies.set(COOKIE, old)
    assert client.get(SESSION).status_code == 401
    assert other.get(SESSION).status_code == 200  # another browser stays signed in


def test_sign_out_during_a_request_is_not_undone(
    sessions: SessionStore, redis: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    cookie = sessions.create(USER_ID, "google", (), None)
    expire = redis.expire

    def signed_out_meanwhile(key: bytes, seconds: int) -> object:
        redis.delete(key)
        return expire(key, seconds)

    monkeypatch.setattr(redis, "expire", signed_out_meanwhile)
    sessions.read(cookie)
    assert sessions.read(cookie) is None


def test_a_change_needs_this_sessions_csrf_token(sessions: SessionStore) -> None:
    client = sign_in(sessions)
    anothers = sign_in(sessions).get(SESSION).json()["csrf_token"]

    for headers in ({}, {"X-CSRF-Token": ""}, {"X-CSRF-Token": anothers}):
        assert client.post(SIGN_OUT, headers=headers).status_code == 403
    assert client.get(SESSION).status_code == 200


def test_redis_holds_no_cookie_and_nothing_that_names_the_person(redis: Any) -> None:
    cookie = SessionStore(redis, "settings").create(USER_ID, "google", ("mfa",), None)

    [key] = redis.keys()
    value = redis.get(key)
    assert cookie not in f"{key!r} {value!r}"
    assert set(json.loads(value)) == {
        *("user_id", "provider", "amr", "auth_time", "csrf_token", "started_at", "settings"),
    }


def test_every_session_gets_its_own_secrets(sessions: SessionStore) -> None:
    cookies = [sessions.create(USER_ID, "google", (), None) for _ in range(3)]
    found = [sessions.read(cookie) for cookie in cookies]

    secrets = [*cookies, *(session.csrf_token for session in found if session)]
    assert len(set(secrets)) == 6
    assert all(len(secret) >= 43 for secret in secrets)  # 256 bits
    assert not [secret for secret in secrets if secret in repr(found)]


def test_redis_down_is_an_outage_not_a_sign_out(monkeypatch: pytest.MonkeyPatch) -> None:
    server = FakeServer()
    store = SessionStore(FakeRedis(server=server), "settings")
    monkeypatch.setattr(app.state, "sessions", store, raising=False)
    client = sign_in(store)
    server.connected = False

    response = client.get(SESSION)

    assert (response.status_code, response.headers["Retry-After"]) == (503, "5")
    server.connected = True
    assert client.get(SESSION).status_code == 200


def test_a_silent_redis_does_not_hold_the_request(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(session, "REDIS_TIMEOUT_SECONDS", 1)
    with socket.create_server(("127.0.0.1", 0)) as silent:  # accepts, then never answers
        store = SessionStore.connect(f"redis://127.0.0.1:{silent.getsockname()[1]}/0", "s")
        monkeypatch.setattr(app.state, "sessions", store, raising=False)
        client = TestClient(app, base_url="https://testserver", cookies={COOKIE: "x"})
        started = time.monotonic()
        assert client.get(SESSION).status_code == 503
        assert time.monotonic() - started < 5


def test_the_user_of_a_request_is_the_sessions(sessions: SessionStore) -> None:
    found = sessions.read(sessions.create(USER_ID, "google", (), None))
    assert found is not None
    assert current_user_id(found) == USER_ID
