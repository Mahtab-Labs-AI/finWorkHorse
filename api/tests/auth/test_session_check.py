"""The check that every request passes, and the two endpoints on it (ADR-0007 decision 2)."""

import asyncio
import socket
import time
from typing import Any

import httpx2
import pytest
from fakeredis import FakeRedis, FakeServer
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.auth import session
from api.auth.session import COOKIE, CurrentSession, SessionStore
from api.db.request import current_user_id
from api.main import app
from api.tests.conftest import USER_ID, sign_in

SESSION = "/api/v1/auth/session"
SIGN_OUT = "/api/v1/auth/sign-out"


def test_the_web_app_sees_only_what_it_needs(sessions: SessionStore) -> None:
    for amr, reported in (((), False), (("pwd", "mfa"), True)):
        response = sign_in(sessions, amr=amr).get(SESSION)

        assert response.headers["Cache-Control"] == "no-store"
        body = response.json()
        assert len(body.pop("csrf_token")) >= 43
        assert 12 * 3600 - 5 <= body.pop("seconds_left") <= 12 * 3600
        assert body == {
            "provider": "google",
            "amr": list(amr),
            "mfa_reported": reported,
            "idle_seconds": 3600,
        }


def test_seconds_left_counts_down_and_never_extends_the_session(
    sessions: SessionStore, redis: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, clock = sign_in(sessions), [int(time.time())]
    start = clock[0]
    monkeypatch.setattr(time, "time", lambda: float(clock[0]))
    [key] = redis.keys()
    left: list[int] = []
    for passed in (*range(0, 12 * 3600, 1800), 12 * 3600 - 60, 12 * 3600 - 1):
        clock[0] = start + passed
        body = client.get(SESSION).json()
        left.append(body["seconds_left"])
        assert body["idle_seconds"] == 3600  # also near the end, when less than an hour is left
        # What the contract says: it ends after the smaller of the two.
        assert redis.ttl(key) <= min(body["idle_seconds"], body["seconds_left"])

    assert left == [*range(12 * 3600, 0, -1800), 60, 1]
    clock[0] = start + 12 * 3600
    assert client.get(SESSION).status_code == 401


def test_seconds_left_is_never_below_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    ended = session.Session(USER_ID, "google", (), None, "token", int(time.time()) - 13 * 3600, "s")

    assert ended.seconds_left() == 0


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


def test_an_expired_session_is_not_signed_in(
    signed_in: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert signed_in.get(SESSION).status_code == 200
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 3601)
    assert signed_in.get(SESSION).status_code == 401


def test_changed_settings_sign_everyone_out(sessions: SessionStore, redis: Any) -> None:
    before = SessionStore(redis, "before someone left the allowlist")

    assert sign_in(before).get(SESSION).status_code == 401
    assert sign_in(sessions).get(SESSION).status_code == 200


def test_sign_out_takes_effect_at_once(sessions: SessionStore) -> None:
    client, other = sign_in(sessions), sign_in(sessions)
    token = client.get(SESSION).json()["csrf_token"]

    response = client.post(SIGN_OUT, headers={"X-CSRF-Token": token})

    assert response.status_code == 204
    cleared = response.headers["Set-Cookie"]
    assert cleared.startswith(f'{COOKIE}="";')
    for part in ("Path=/", "Secure", "HttpOnly", "SameSite=lax", "Max-Age=0"):
        assert part in cleared
    assert client.get(SESSION).status_code == 401  # this client still sends the old cookie
    assert other.get(SESSION).status_code == 200  # another browser stays signed in


@pytest.fixture
def refused(sessions: SessionStore, redis: Any) -> tuple[TestClient, str]:
    """A browser whose session is refused since the sign-in settings changed, and its token."""
    before = SessionStore(redis, "before someone left the allowlist")
    client = sign_in(before)
    found = before.read(client.cookies[COOKIE])
    assert found and client.get(SESSION).status_code == 401
    return client, found.csrf_token


def test_sign_out_also_ends_a_session_refused_since_the_settings_changed(
    refused: tuple[TestClient, str], redis: Any
) -> None:
    client, token = refused

    response = client.post(SIGN_OUT, headers={"X-CSRF-Token": token})

    assert (response.status_code, redis.keys()) == (204, [])
    assert "Max-Age=0" in response.headers["Set-Cookie"]


@pytest.mark.parametrize("token", [None, "", "another"])
def test_no_other_website_can_end_a_refused_session(
    refused: tuple[TestClient, str], sessions: SessionStore, redis: Any, token: str | None
) -> None:
    client, _ = refused
    [key] = redis.keys()
    redis.expire(key, 100)
    if token == "another":  # a valid token, but of someone else's session
        another = sessions.read(sessions.create(USER_ID, "google", (), None))
        token = another.csrf_token if another else ""

    response = client.post(SIGN_OUT, headers={} if token is None else {"X-CSRF-Token": token})

    assert response.status_code == 403
    assert "Set-Cookie" not in response.headers
    assert 0 < redis.ttl(key) <= 100  # still there, and not extended


def test_sign_out_without_a_session_is_not_signed_in(sessions: SessionStore, redis: Any) -> None:
    client = sign_in(sessions)
    redis.flushall()

    assert client.post(SIGN_OUT, headers={"X-CSRF-Token": "x"}).status_code == 401


def test_a_change_needs_this_sessions_csrf_token(sessions: SessionStore) -> None:
    small, ran = FastAPI(), []
    small.state.sessions = sessions

    @small.api_route("/change", methods=["POST", "PUT", "PATCH", "DELETE"])
    def change(session: CurrentSession) -> None:
        ran.append(session.user_id)

    cookie, another = (sessions.create(USER_ID, "google", (), None) for _ in range(2))
    client = TestClient(small, base_url="https://testserver", cookies={COOKIE: cookie})
    mine, theirs = (sessions.read(value) for value in (cookie, another))
    assert mine and theirs

    for method in ("POST", "PUT", "PATCH", "DELETE"):
        for token in (None, "", "é", theirs.csrf_token):
            headers = [] if token is None else [(b"X-CSRF-Token", token.encode("latin-1"))]
            assert client.request(method, "/change", headers=headers).status_code == 403
    assert ran == []
    assert client.post("/change", headers={"X-CSRF-Token": mine.csrf_token}).status_code == 200
    assert ran == [USER_ID]


def test_redis_down_is_an_outage_not_a_sign_out(monkeypatch: pytest.MonkeyPatch) -> None:
    server = FakeServer()
    store = SessionStore(FakeRedis(server=server), "settings")
    monkeypatch.setattr(app.state, "sessions", store, raising=False)
    client = sign_in(store)
    server.connected = False

    for response in (client.get(SESSION), client.post(SIGN_OUT)):
        assert (response.status_code, response.headers["Retry-After"]) == (503, "5")
    server.connected = True
    assert client.get(SESSION).status_code == 200


def test_health_answers_while_requests_wait_for_a_silent_redis(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(session, "REDIS_TIMEOUT_SECONDS", 1)

    async def burst(store: SessionStore) -> tuple[httpx2.Response, set[int]]:
        monkeypatch.setattr(app.state, "sessions", store, raising=False)
        transport = httpx2.ASGITransport(app=app)
        async with httpx2.AsyncClient(
            transport=transport, base_url="https://testserver", cookies={COOKIE: "x"}, timeout=30
        ) as http:
            # Twice the 40 worker threads that every sync route and dependency shares.
            waiting = [asyncio.create_task(http.get(SESSION)) for _ in range(80)]
            await asyncio.sleep(0.3)
            health = await asyncio.wait_for(http.get("/health"), timeout=0.5)
            assert not any(task.done() for task in waiting), "nothing was waiting"
            return health, {response.status_code for response in await asyncio.gather(*waiting)}

    with socket.create_server(("127.0.0.1", 0)) as silent:  # accepts, then never answers
        store = SessionStore.connect(f"redis://127.0.0.1:{silent.getsockname()[1]}/0", "s")
        health, answers = asyncio.run(burst(store))
        store.close()

    assert health.status_code == 200
    assert answers == {503}


def test_the_user_of_a_request_is_the_sessions(sessions: SessionStore) -> None:
    found = sessions.read(sessions.create(USER_ID, "google", (), None))

    assert found is not None
    assert current_user_id(found) == USER_ID
