"""Signing in, from the button to the session, for both providers (#213, ADR-0007, ADR-0012)."""

import asyncio
import json
import logging
import os
import socket
import subprocess
import sys
import time
import urllib.request
from typing import Any
from urllib.error import HTTPError, URLError
from uuid import UUID

import pytest
from fakeredis import FakeRedis, FakeServer
from sqlalchemy.exc import IntegrityError

from api.auth import routes
from api.auth.id_token import VerifiedIdentity
from api.auth.session import COOKIE
from api.db import request
from api.tests.auth.browser import Browser
from api.tests.auth.mock_issuer import CLIENT_SECRET, EMAIL, GOOGLE, KEYS, PUBLIC_URL, MockIssuer
from api.tests.conftest import USER_ID

SESSION = "/api/v1/auth/session"
SIGN_IN_COOKIE = "__Host-fwh_sign_in"


@pytest.fixture
def resolved(monkeypatch: pytest.MonkeyPatch) -> list[VerifiedIdentity]:
    """What reached the resolver, in place of the database."""
    seen: list[VerifiedIdentity] = []

    def record(identity: VerifiedIdentity) -> UUID:
        seen.append(identity)
        return USER_ID

    monkeypatch.setattr(routes, "resolve_user", record)
    return seen


@pytest.fixture
def browser(
    issuer: MockIssuer,
    redis: Any,
    monkeypatch: pytest.MonkeyPatch,
    resolved: list[VerifiedIdentity],
) -> Browser:
    return Browser(issuer, redis, monkeypatch)


def failure(response: Any) -> str:
    """The error code of a failed sign-in, which must leave nobody signed in."""
    assert response.status_code == 303
    assert COOKIE not in response.headers.get("Set-Cookie", "")
    page, _, code = response.headers["Location"].partition("?error=")
    assert page == f"{PUBLIC_URL}/sign-in"
    return str(code)


def test_an_invited_person_signs_in(browser: Browser, resolved: list[VerifiedIdentity]) -> None:
    response = browser.sign_in()

    assert (response.status_code, response.headers["Location"]) == (303, f"{PUBLIC_URL}/")
    [identity] = resolved
    assert (identity.issuer, identity.email) == (browser.issuer.issuer, EMAIL)
    session = browser.client.get(SESSION)
    assert session.status_code == 200
    assert session.json()["amr"] == browser.issuer.shape["amr"]
    assert session.json()["provider"] == browser.name


def test_the_session_keeps_amr_and_auth_time(browser: Browser, redis: Any) -> None:
    browser.issuer.changes = {"auth_time": 1_800_000_000}
    browser.sign_in()

    stored = json.loads(redis.get(redis.keys("session:*")[0]))
    assert (stored["amr"], stored["auth_time"]) == (browser.issuer.shape["amr"], 1_800_000_000)
    assert stored["user_id"] == str(USER_ID)


def test_the_cookies_and_what_the_browser_gets(browser: Browser) -> None:
    start = browser.start()
    [pending] = start.headers.get_list("Set-Cookie")
    done = browser.sign_in()
    cookies = done.headers.get_list("Set-Cookie")
    [session] = [cookie for cookie in cookies if cookie.startswith(COOKIE)]
    [cleared] = [cookie for cookie in cookies if cookie.startswith(SIGN_IN_COOKIE)]

    for cookie in (pending, session, cleared):
        for part in ("Path=/", "Secure", "HttpOnly", "SameSite=lax"):
            assert part in cookie
        assert "Domain" not in cookie
    assert "Max-Age=600" in pending
    assert "Max-Age=0" in cleared
    assert "Max-Age" not in session
    for response in (start, done):
        assert response.headers["Cache-Control"] == "no-store"
        assert response.headers["Referrer-Policy"] == "no-referrer"
    everything = f"{done.headers} {done.text}"
    for hidden in ("eyJ", "provider-access-token", EMAIL, browser.issuer.shape["sub"]):
        assert hidden not in everything


@pytest.mark.parametrize("name", ["next", "return_to", "redirect_uri"])
def test_no_parameter_leads_to_another_site(browser: Browser, name: str) -> None:
    evil = {name: "https://evil.example"}
    start = browser.start(f"?{name}=https://evil.example")
    assert "evil" not in start.headers["Location"]

    assert browser.callback(browser.approve() | evil).headers["Location"] == f"{PUBLIC_URL}/"
    assert browser.callback(evil).headers["Location"] == f"{PUBLIC_URL}/sign-in?error=try_again"


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"key": KEYS["k2"]}, "try_again"),
        ({"iss": "https://evil.example"}, "try_again"),
        ({"iss": "one slash away"}, "try_again"),
        ({"aud": "someone-else"}, "try_again"),
        ({"exp": 1_700_000_000}, "try_again"),
        ({"nonce": "another"}, "try_again"),
        ({"email_verified": False}, "not_allowed"),
        ({"email": "stranger@example.com"}, "not_allowed"),
        ({"email": f"x{EMAIL}"}, "not_allowed"),
        ({"email": f" {EMAIL}"}, "not_allowed"),
        ({"amr": ["pwd"]}, "mfa_required"),
        ({"amr": None}, "mfa_required"),
    ],
)
def test_a_refused_person_never_reaches_the_resolver(
    issuer: MockIssuer,
    redis: Any,
    monkeypatch: pytest.MonkeyPatch,
    resolved: list[VerifiedIdentity],
    changes: dict[str, Any],
    code: str,
) -> None:
    browser = Browser(issuer, redis, monkeypatch, require_mfa=True)
    if changes.get("iss") == "one slash away":
        slash = issuer.issuer.endswith("/")
        changes = {"iss": issuer.issuer.rstrip("/") if slash else issuer.issuer + "/"}
    issuer.changes = changes

    assert failure(browser.sign_in()) == code
    assert resolved == []
    assert redis.keys() == []


def test_the_allowlist_ignores_case_but_not_look_alikes(
    issuer: MockIssuer, redis: Any, monkeypatch: pytest.MonkeyPatch, resolved: list[Any]
) -> None:
    browser = Browser(issuer, redis, monkeypatch, allowed="kim@example.com")
    issuer.changes = {"email": "Kim@Example.com"}
    assert browser.sign_in().headers["Location"] == f"{PUBLIC_URL}/"

    issuer.changes = {"email": "\u212aim@example.com"}  # the Kelvin sign, whose lower case is k
    assert failure(browser.sign_in()) == "not_allowed"


def test_googles_bare_issuer_is_resolved_in_one_spelling(
    redis: Any, monkeypatch: pytest.MonkeyPatch, resolved: list[VerifiedIdentity]
) -> None:
    google = MockIssuer("google", monkeypatch)
    google.changes = {"iss": "accounts.google.com"}

    Browser(google, redis, monkeypatch).sign_in()

    assert [identity.issuer for identity in resolved] == [GOOGLE]


def test_a_callback_we_did_not_start_is_refused_before_the_exchange(browser: Browser) -> None:
    good = browser.approve()
    for state in (None, "", "another"):
        answer = {"code": good["code"]} | ({} if state is None else {"state": state})
        assert failure(browser.callback(answer)) == "try_again"
        good = browser.approve()
    assert failure(browser.callback(good, provider="another")) == "try_again"

    good, first = browser.approve(), browser.client
    browser.client = browser.another_browser()
    assert failure(browser.callback(good)) == "try_again"
    browser.client = first
    assert browser.issuer.fetches["/token"] == 0
    assert browser.callback(good).headers["Location"] == f"{PUBLIC_URL}/"


def test_a_callback_works_once(browser: Browser) -> None:
    answer = browser.approve()
    pending = browser.client.cookies[SIGN_IN_COOKIE]
    browser.callback(answer)

    replay = browser.another_browser()
    replay.cookies.set(SIGN_IN_COOKIE, pending)
    browser.client = replay
    assert failure(browser.callback(answer)) == "try_again"
    assert browser.issuer.fetches["/token"] == 1


def test_a_started_sign_in_expires_after_ten_minutes(browser: Browser, redis: Any) -> None:
    browser.start()
    [key] = redis.keys()

    assert 590 < redis.ttl(key) <= 600
    assert browser.client.cookies[SIGN_IN_COOKIE] not in key.decode()


@pytest.mark.parametrize(
    ("error", "code"),
    [
        ("access_denied", "cancelled"),
        ("server_error", "unavailable"),
        ("<script>secret-text</script>", "unavailable"),
    ],
)
def test_the_providers_error_text_goes_nowhere(
    browser: Browser, caplog: pytest.LogCaptureFixture, error: str, code: str
) -> None:
    state = browser.approve()["state"]
    answer = {"error": error, "error_description": "secret-text", "state": state}

    response = browser.callback(answer)

    assert failure(response) == code
    assert "secret-text" not in f"{response.headers} {response.text} {own_logs(caplog)}"
    assert browser.issuer.fetches["/token"] == 0


def test_a_new_sign_in_replaces_this_browsers_session(browser: Browser, redis: Any) -> None:
    browser.client.cookies.set(COOKIE, "planted", domain="app.example.com")
    browser.sign_in()
    old = browser.client.cookies[COOKIE]
    assert old != "planted"
    browser.sign_in()

    assert browser.client.cookies[COOKIE] != old
    assert len(redis.keys("session:*")) == 1
    stale = browser.another_browser()
    stale.cookies.set(COOKIE, old)
    assert stale.get(SESSION).status_code == 401


def test_a_failed_sign_in_keeps_the_session_there_was(browser: Browser) -> None:
    browser.sign_in()
    assert failure(browser.callback({"error": "access_denied"})) == "try_again"

    assert browser.client.get(SESSION).status_code == 200


def test_redis_down_is_an_outage_at_every_step(
    issuer: MockIssuer, monkeypatch: pytest.MonkeyPatch, resolved: list[VerifiedIdentity]
) -> None:
    server = FakeServer()
    redis: Any = FakeRedis(server=server)
    browser = Browser(issuer, redis, monkeypatch)

    server.connected = False
    start = browser.start()
    assert failure(start) == "unavailable"
    assert f"{SIGN_IN_COOKIE}=" not in start.headers.get("Set-Cookie", "").replace('=""', "")

    server.connected = True
    answer = browser.approve()
    server.connected = False
    assert failure(browser.callback(answer)) == "unavailable"
    assert (issuer.fetches["/token"], resolved) == (0, [])

    def lose_redis(_: VerifiedIdentity) -> UUID:
        server.connected = False
        return USER_ID

    server.connected = True
    answer = browser.approve()
    monkeypatch.setattr(routes, "resolve_user", lose_redis)
    assert failure(browser.callback(answer)) == "unavailable"
    server.connected = True
    assert redis.keys("session:*") == []


def test_a_provider_outage_is_reported(browser: Browser) -> None:
    answer = browser.approve()
    browser.issuer.responses["/token"] = URLError("down")
    assert failure(browser.callback(answer)) == "unavailable"

    browser.issuer.responses["/.well-known/openid-configuration"] = URLError("down")
    assert failure(browser.start()) == "unavailable"


def test_a_busy_database_is_an_outage(browser: Browser, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(request, "_free_connections", asyncio.Semaphore(0))
    monkeypatch.setattr(request, "SLOT_WAIT_SECONDS", 0.05)

    assert failure(browser.sign_in()) == "unavailable"


def test_the_providers_are_listed_and_others_do_not_exist(browser: Browser) -> None:
    assert browser.client.get("/api/v1/auth/providers").json() == {
        "providers": [browser.name, "another"]
    }
    for step in ("sign-in", "callback"):
        assert browser.client.get(f"/api/v1/auth/unknown/{step}").status_code == 404


def own_logs(caplog: pytest.LogCaptureFixture) -> str:
    """Everything logged, except by the test client, which logs the addresses it opens."""
    return "\n".join(
        caplog.handler.format(record)
        for record in caplog.records
        if not record.name.startswith(("httpx", "httpcore"))
    )


def test_nothing_secret_is_logged(
    issuer: MockIssuer,
    redis: Any,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    browser = Browser(issuer, redis, monkeypatch)
    row = Exception(f"DETAIL: Failing row contains ({issuer.shape['sub']}, {EMAIL}).")

    def quote_the_row() -> None:
        raise IntegrityError("SELECT auth_resolve_user(...)", None, row)

    monkeypatch.setattr(routes, "app_database", quote_the_row)
    secrets = [CLIENT_SECRET, EMAIL, issuer.shape["sub"], "eyJ", "provider-access-token"]
    for changes, code in (
        ({}, "unavailable"),
        ({"email": f"other.{EMAIL}"}, "not_allowed"),
        ({"aud": "someone-else"}, "try_again"),
    ):
        issuer.changes = changes
        answer = browser.approve()
        asked = issuer.codes[answer["code"]]
        secrets += [*answer.values(), asked["nonce"], browser.client.cookies[SIGN_IN_COOKIE]]
        assert failure(browser.callback(answer)) == code

    monkeypatch.setattr(routes, "resolve_user", lambda _: USER_ID)
    issuer.changes = {}
    answer = browser.approve()
    browser.callback(answer)
    secrets += [*answer.values(), browser.client.cookies[COOKIE]]

    logged = own_logs(caplog)
    assert "IntegrityError" in logged
    assert "reason=not_allowed" in logged
    assert [secret for secret in secrets if secret in logged] == []


def test_the_real_servers_access_log_has_no_code_or_state() -> None:
    with socket.create_server(("127.0.0.1", 0)) as free:
        port = free.getsockname()[1]
    command = [sys.executable, "-m", "uvicorn", "api.main:app", "--port", str(port)]
    env = {**os.environ, "AUTH_PROVIDERS": ""}
    with subprocess.Popen(
        command, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
    ) as server:
        try:
            base = f"http://127.0.0.1:{port}"
            for _ in range(100):
                try:
                    urllib.request.urlopen(f"{base}/health?kept=yes").close()
                    break
                except URLError:
                    time.sleep(0.1)
            for path in ("/api/v1/auth/google/callback", "/api/v1/%61uth/google/callback"):
                with pytest.raises(HTTPError):
                    urllib.request.urlopen(f"{base}{path}?code=secret-code&state=secret-state")
        finally:
            server.terminate()
        assert server.stdout is not None
        log = server.stdout.read()

    assert log.count('uth/google/callback HTTP/1.1" 404') == 2
    assert "/health?kept=yes" in log
    assert "secret" not in log
