"""Each answer names the session it is for, so an old tab can refuse another person's (#277)."""

import logging
import re
from typing import Any

import pytest
from fakeredis import FakeRedis, FakeServer
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.auth.session import COOKIE, CSRF_HEADER, MARK_HEADER, SessionStore
from api.main import app
from api.tests.conftest import USER_ID, sign_in
from api.tests.test_every_route import PUBLIC, mark_of, requests

LOTS, SESSION = "/api/v1/lots", "/api/v1/auth/session"


def unmarked(app: FastAPI, sessions: SessionStore) -> list[str]:
    """The routes that need a session, but don't name it exactly once."""
    found = []
    for method, path, url in requests(app):
        cookie = sessions.create(USER_ID, "google", (), None)  # a sign-out ends the last one
        client = TestClient(app, "https://testserver", raise_server_exceptions=False)
        answer = client.request(method, url, headers={"Cookie": f"{COOKIE}={cookie}"})
        if path not in PUBLIC and answer.headers.get_list(MARK_HEADER) != [mark_of(cookie)]:
            found.append(f"{method} {path}")
    return found


def test_every_route_that_needs_a_session_names_it(sessions: SessionStore) -> None:
    assert unmarked(app, sessions) == []


def test_a_route_that_does_not_is_found(sessions: SessionStore) -> None:
    other = type(app)(openapi_url=None)
    other.add_api_route("/outside/{id}", lambda: 1)
    other.add_api_route("/api/v1/inside", lambda: 1)

    assert unmarked(other, sessions) == ["GET /outside/{id}"]


@pytest.mark.parametrize(
    ("sent", "status"),
    [
        ("{0}={1}; {0}=other", None),
        ("{0}=other; {0}={1}", None),
        ('{0}="{1}"', None),
        ("a=b; {0}={1}; {0}2=c", None),
        ("{0}=", 401),
        ("{0}", 401),
        ("{0}=é\\351\x01;;=", 401),
        ("{0}=" + "é" * 9000, 401),
        ("", 401),
    ],
)
def test_the_mark_is_of_the_cookie_that_the_check_reads(
    sessions: SessionStore, sent: str, status: int | None
) -> None:
    cookie = sessions.create(USER_ID, "google", (), None)
    header = sent.format(COOKIE, cookie).encode("latin-1")

    answer = TestClient(app, "https://testserver").get(SESSION, headers=[(b"Cookie", header)])

    marks = answer.headers.get_list(MARK_HEADER)
    assert answer.status_code == status or (status is None and answer.status_code in (200, 401))
    assert (answer.status_code == 200) == (marks == [mark_of(cookie)])
    assert len(marks) <= 1


def test_it_gives_nothing_away(sessions: SessionStore, redis: Any) -> None:
    client, again = sign_in(sessions), sign_in(sessions)
    answer = client.get(SESSION)
    mark = answer.headers[MARK_HEADER]

    assert re.fullmatch("[0-9a-f]{64}", mark)
    assert mark != again.get(SESSION).headers[MARK_HEADER]  # the same person, another session
    kept = b" ".join(key + redis.get(key) for key in redis.scan_iter()).decode()
    assert mark not in kept + answer.text + client.cookies[COOKIE]
    # And it opens nothing.
    assert client.post(LOTS, headers={CSRF_HEADER: mark}).status_code in (403, 405)
    assert client.post("/api/v1/auth/sign-out", headers={CSRF_HEADER: mark}).status_code == 403
    thief = TestClient(app, "https://testserver", cookies={COOKIE: mark})
    assert thief.get(SESSION).status_code == 401


def test_stored_sessions_stay_as_they_were(sessions: SessionStore, redis: Any) -> None:
    """Another field would sign everyone out, because an unknown one is refused."""
    sign_in(sessions)
    [key] = redis.keys()

    fields = set(re.findall(r'"(\w+)":', redis.get(key).decode()))
    assert fields == {
        *("user_id", "provider", "amr", "auth_time", "csrf_token", "started_at", "settings")
    }


def test_an_outage_of_redis_is_named_and_nothing_is_logged(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    server = FakeServer()
    store = SessionStore(FakeRedis(server=server), "settings")
    monkeypatch.setattr(app.state, "sessions", store, raising=False)
    client = sign_in(store)
    server.connected = False

    answer = client.get(LOTS)

    mark = mark_of(client.cookies[COOKIE])
    assert (answer.status_code, answer.headers[MARK_HEADER]) == (503, mark)
    assert caplog.text
    assert mark not in caplog.text
