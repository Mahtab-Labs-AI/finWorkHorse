"""Sign-in sessions: how long they last, and what Redis holds (ADR-0007 decision 2)."""

import json
import re
import socket
import sys
import time
from collections.abc import Callable
from typing import Any
from uuid import UUID

import pytest
from fakeredis import FakeRedis, FakeServer
from fastapi import HTTPException
from redis import ResponseError

from api.auth import session
from api.auth.session import SessionStore
from api.tests.auth.mock_issuer import SHAPES

USER_ID = UUID("0193f3a0-0000-7000-8000-00000000000a")
HOUR = 3600


@pytest.fixture
def redis() -> Any:  # redis-py types every answer as possibly awaitable
    return FakeRedis()


@pytest.fixture
def sessions(redis: Any) -> SessionStore:
    return SessionStore(redis, "settings")


@pytest.fixture
def cookie(sessions: SessionStore) -> str:
    return sessions.create(USER_ID, "google", ("mfa",), None)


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

    found = sessions.read(sessions.create(USER_ID, shape, amr, 1_800_000_000))

    assert found is not None
    assert (found.user_id, found.provider, found.amr) == (USER_ID, shape, amr)
    assert found.auth_time == 1_800_000_000


@pytest.mark.parametrize("cookie", ["", "made-up", "\ud800" * 9000])
def test_an_unknown_cookie_has_no_session(sessions: SessionStore, cookie: str) -> None:
    assert sessions.read(cookie) is None


def test_a_session_ends_an_hour_after_the_last_request(
    sessions: SessionStore, cookie: str, redis: Any, later: Callable[[int], None]
) -> None:
    assert 0 < redis.ttl(redis.keys()[0]) <= HOUR  # also when no request ever follows
    for _ in range(3):
        later(HOUR - 60)
        assert sessions.read(cookie)
    later(HOUR + 1)
    assert sessions.read(cookie) is None


def test_a_session_in_use_still_ends_after_twelve_hours(
    sessions: SessionStore, cookie: str, redis: Any, later: Callable[[int], None]
) -> None:
    for _ in range(23):
        later(HOUR // 2)
        assert sessions.read(cookie)
    later(HOUR // 2 - 60)
    assert sessions.read(cookie)
    assert redis.ttl(redis.keys()[0]) <= 60  # Redis drops it on time too
    redis.persist(redis.keys()[0])  # the app's own check, without help from Redis
    later(60)
    assert sessions.read(cookie) is None


def test_changed_settings_end_every_session(
    sessions: SessionStore, redis: Any, cookie: str
) -> None:
    changed = SessionStore(redis, "someone left the allowlist")

    assert changed.read(cookie) is None
    # During a deploy, old and new servers share Redis and must not end each other's sessions.
    assert sessions.read(cookie)


@pytest.mark.parametrize(
    "rewrite",
    [
        lambda stored: stored.replace(b'"amr"', b'"renamed"'),
        lambda stored: stored.replace(b"{", b'{"added_later": 1, ', 1),
        lambda stored: re.sub(rb'"started_at": [0-9]+', b'"started_at": "2026"', stored),
        lambda stored: re.sub(rb'"user_id": "[^"]+"', b'"user_id": 7', stored),
        lambda stored: b"not json",
    ],
    ids=["a field missing", "a field added", "another time", "another user ID", "not json"],
)
def test_a_session_stored_by_another_version_has_ended(
    sessions: SessionStore, cookie: str, redis: Any, rewrite: Callable[[bytes], bytes]
) -> None:
    [key] = redis.keys()
    redis.set(key, rewrite(redis.get(key)))

    assert sessions.read(cookie) is None
    assert redis.keys() == [key]  # the other version may still be running


def test_a_deleted_session_ends_at_once_and_alone(sessions: SessionStore, cookie: str) -> None:
    another = sessions.create(USER_ID, "google", (), None)

    sessions.delete(cookie)

    assert sessions.read(cookie) is None
    assert sessions.read(another)


def test_a_sign_out_during_a_request_is_not_undone(
    sessions: SessionStore, cookie: str, redis: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    expire = redis.expire

    def signed_out_meanwhile(key: str, seconds: int) -> object:
        redis.delete(key)
        return expire(key, seconds)

    monkeypatch.setattr(redis, "expire", signed_out_meanwhile)
    sessions.read(cookie)
    assert sessions.read(cookie) is None


def test_redis_holds_no_cookie_and_nothing_that_names_the_person(redis: Any, cookie: str) -> None:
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


def test_redis_down_is_an_outage_not_a_sign_out() -> None:
    server = FakeServer()
    sessions = SessionStore(FakeRedis(server=server), "settings")
    cookie = sessions.create(USER_ID, "google", (), None)

    server.connected = False
    for use in (
        lambda: sessions.read(cookie),
        lambda: sessions.delete(cookie),
        lambda: sessions.create(USER_ID, "google", (), None),
    ):
        with pytest.raises(HTTPException) as caught:
            use()
        assert (caught.value.status_code, caught.value.headers) == (503, {"Retry-After": "5"})

    server.connected = True
    assert sessions.read(cookie)


@pytest.mark.parametrize(
    ("answer", "names_the_setting"),
    [("DB index is out of range", True), ("unknown command, with args: 'a-secret'", False)],
)
def test_the_log_explains_a_wrong_database_number_and_quotes_nothing(
    sessions: SessionStore,
    redis: Any,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    answer: str,
    names_the_setting: bool,
) -> None:
    def refuse(key: str) -> None:
        raise ResponseError(answer)

    monkeypatch.setattr(redis, "get", refuse)
    with pytest.raises(HTTPException, match="503"):
        sessions.read("x")

    assert ("REDIS_URL" in caplog.text) is names_the_setting
    assert "ResponseError" in caplog.text
    assert answer not in caplog.text


def test_an_encrypted_connection_checks_the_host_name() -> None:
    def connection(url: str) -> Any:
        store: Any = SessionStore.connect(url, "settings")
        return store._redis.connection_pool.make_connection()

    assert connection("rediss://redis.example.com").check_hostname is True
    assert connection("redis://redis.example.com")  # which refuses the TLS setting


@pytest.mark.skipif(sys.platform != "linux", reason="Linux names for the options")
def test_an_idle_connection_is_kept_alive() -> None:
    with socket.create_server(("127.0.0.1", 0)) as server:
        store: Any = SessionStore.connect(f"redis://127.0.0.1:{server.getsockname()[1]}", "s")
        connected = store._redis.connection_pool.make_connection()._connect()
        with connected:
            assert connected.getsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE)
            assert connected.getsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPIDLE) == 60


def test_a_silent_redis_does_not_hold_the_request(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(session, "REDIS_TIMEOUT_SECONDS", 1)
    with socket.create_server(("127.0.0.1", 0)) as silent:  # accepts, then never answers
        sessions = SessionStore.connect(f"redis://127.0.0.1:{silent.getsockname()[1]}/0", "s")
        started = time.monotonic()
        with pytest.raises(HTTPException, match="503"):
            sessions.read("x")
        assert time.monotonic() - started < 5
        sessions.close()
