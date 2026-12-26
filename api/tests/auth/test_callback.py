"""Coming back from the provider: the callback and the new session (#234, ADR-0007, ADR-0012)."""

import asyncio
import json
import logging
import threading
from typing import Any
from urllib.error import URLError
from uuid import UUID

import httpx2
import pytest
from fakeredis import FakeRedis, FakeServer
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError

from api.auth import routes
from api.auth.discovery import ProviderUnavailable
from api.auth.id_token import VerifiedIdentity
from api.auth.routes import SIGN_IN_COOKIE
from api.auth.session import COOKIE
from api.db import request
from api.main import app
from api.tests.auth.browser import Browser
from api.tests.auth.mock_issuer import CLIENT_SECRET, EMAIL, GOOGLE, KEYS, PUBLIC_URL, MockIssuer
from api.tests.conftest import USER_ID

SESSION = "/api/v1/auth/session"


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


def test_an_invited_person_signs_in(
    browser: Browser, redis: Any, resolved: list[VerifiedIdentity]
) -> None:
    browser.issuer.changes = {"auth_time": 1_800_000_000}
    response = browser.sign_in()

    assert (response.status_code, response.headers["Location"]) == (303, f"{PUBLIC_URL}/")
    [identity] = resolved
    assert (identity.issuer, identity.email) == (browser.issuer.issuer, EMAIL)
    [key] = redis.keys()
    stored = json.loads(redis.get(key))
    assert (stored["user_id"], stored["provider"]) == (str(USER_ID), browser.name)
    assert (stored["amr"], stored["auth_time"]) == (browser.issuer.shape["amr"], 1_800_000_000)
    assert browser.client.get(SESSION).status_code == 200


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


KELVIN = "\u212a"  # the Kelvin sign, whose lower case is an ordinary k


@pytest.mark.parametrize(
    ("allowed", "email", "location"),
    [
        ("KIM@example.COM", "Kim@Example.com", "/"),
        ("ÉMILE@example.com", "ÉMILE@example.com", "/"),
        ("kim@example.com", f"{KELVIN}im@example.com", "/sign-in?error=not_allowed"),
        (f"{KELVIN}im@example.com", "kim@example.com", "/sign-in?error=not_allowed"),
    ],
)
def test_the_allowlist_ignores_case_but_not_look_alikes(
    issuer: MockIssuer,
    redis: Any,
    monkeypatch: pytest.MonkeyPatch,
    resolved: list[VerifiedIdentity],
    allowed: str,
    email: str,
    location: str,
) -> None:
    browser = Browser(issuer, redis, monkeypatch, allowed=allowed)
    issuer.changes = {"email": email}

    assert browser.sign_in().headers["Location"] == PUBLIC_URL + location


def test_googles_bare_issuer_is_resolved_in_one_spelling(
    redis: Any, monkeypatch: pytest.MonkeyPatch, resolved: list[VerifiedIdentity]
) -> None:
    google = MockIssuer("google", monkeypatch)
    google.changes = {"iss": "accounts.google.com"}

    Browser(google, redis, monkeypatch).sign_in()

    assert [identity.issuer for identity in resolved] == [GOOGLE]


def test_a_callback_we_did_not_start_is_refused_before_the_exchange(browser: Browser) -> None:
    good, first = browser.approve(), browser.client
    for wrong in ({"state": ""}, {"state": "another"}):
        assert failure(browser.callback(good | wrong)) == "try_again"
    assert failure(browser.callback(good, provider="another")) == "try_again"
    browser.client = browser.another_browser()
    assert failure(browser.callback(good)) == "try_again"

    assert browser.issuer.fetches["/token"] == 0
    browser.client = first  # whose sign-in none of those used up
    assert browser.callback(good).headers["Location"] == f"{PUBLIC_URL}/"


def test_the_newer_of_two_tabs_can_finish(browser: Browser) -> None:
    older, newer = browser.approve(), browser.approve()

    assert failure(browser.callback(older)) == "try_again"
    assert browser.callback(newer).headers["Location"] == f"{PUBLIC_URL}/"


def test_a_callback_works_once(browser: Browser) -> None:
    answer = browser.approve()
    pending = browser.client.cookies[SIGN_IN_COOKIE]
    browser.callback(answer)

    replay = browser.another_browser()
    replay.cookies.set(SIGN_IN_COOKIE, pending)
    browser.client = replay
    assert failure(browser.callback(answer)) == "try_again"
    assert browser.issuer.fetches["/token"] == 1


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


def test_no_parameter_leads_to_another_site(browser: Browser) -> None:
    evil = dict.fromkeys(("next", "return_to", "redirect_uri"), "https://evil.example")

    assert browser.callback(browser.approve() | evil).headers["Location"] == f"{PUBLIC_URL}/"
    assert failure(browser.callback(evil)) == "try_again"


def test_a_failed_sign_in_keeps_the_session_there_was(browser: Browser) -> None:
    browser.sign_in()
    browser.issuer.changes = {"email_verified": False}
    assert failure(browser.sign_in()) == "not_allowed"

    assert browser.client.get(SESSION).status_code == 200


def test_redis_going_down_between_the_steps(
    issuer: MockIssuer, monkeypatch: pytest.MonkeyPatch, resolved: list[VerifiedIdentity]
) -> None:
    server = FakeServer()
    browser = Browser(issuer, FakeRedis(server=server), monkeypatch)
    browser.sign_in()
    answer = browser.approve()
    server.connected = False
    assert failure(browser.callback(answer)) == "unavailable"
    assert (issuer.fetches["/token"], len(resolved)) == (1, 1)

    def lose_redis(_: VerifiedIdentity) -> UUID:
        server.connected = False
        return USER_ID

    server.connected = True
    answer = browser.approve()
    with monkeypatch.context() as patch:
        patch.setattr(routes, "resolve_user", lose_redis)
        assert failure(browser.callback(answer)) == "unavailable"

    server.connected = True
    assert browser.client.get(SESSION).status_code == 200  # the session there was
    assert browser.sign_in().headers["Location"] == f"{PUBLIC_URL}/"


def test_the_database_down_or_busy(
    issuer: MockIssuer, redis: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    browser = Browser(issuer, redis, monkeypatch)
    nobody_listens = create_engine("postgresql+psycopg://fwh_app@127.0.0.1:1/none")
    monkeypatch.setattr(routes, "app_database", lambda: nobody_listens)
    assert failure(browser.sign_in()) == "unavailable"

    monkeypatch.setattr(routes, "resolve_user", lambda _: USER_ID)
    with monkeypatch.context() as patch:
        patch.setattr(request, "_free_connections", asyncio.Semaphore(0))
        patch.setattr(request, "SLOT_WAIT_SECONDS", 0.05)
        assert failure(browser.sign_in()) == "unavailable"

    assert redis.keys() == []
    assert browser.sign_in().headers["Location"] == f"{PUBLIC_URL}/"


def test_a_provider_outage_is_reported(browser: Browser) -> None:
    answer = browser.approve()
    browser.issuer.responses["/token"] = URLError("down")

    assert failure(browser.callback(answer)) == "unavailable"


def test_a_silent_provider_blocks_neither_callbacks_nor_other_routes(
    browser: Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A semaphore belongs to one event loop, and each run of this test has its own.
    for name in ("_start_threads", "_callback_threads"):
        monkeypatch.setattr(routes, name, asyncio.Semaphore(routes.PROVIDER_THREADS))
    client, answered = app.state.providers[browser.name], threading.Event()

    def wait_for_the_provider(*_: object) -> str:
        answered.wait(10)
        raise ProviderUnavailable

    def callback(http: httpx2.AsyncClient) -> Any:
        entry = {"state": "s", "nonce": "n", "verifier": "v"}
        cookie = app.state.sessions.remember(f"{browser.name}:s", entry, 60)
        headers = {"Cookie": f"{SIGN_IN_COOKIE}={cookie}"}
        return http.get(f"/api/v1/auth/{browser.name}/callback?code=c&state=s", headers=headers)

    async def burst() -> None:
        transport = httpx2.ASGITransport(app=app)
        async with httpx2.AsyncClient(transport=transport, base_url=PUBLIC_URL) as http:
            # Twice the 40 worker threads that every sync route shares.
            start = f"/api/v1/auth/{browser.name}/sign-in"
            waiting = [asyncio.create_task(http.get(start)) for _ in range(80)]
            await asyncio.sleep(0.2)
            try:
                back = await asyncio.wait_for(callback(http), timeout=1)
                assert failure(back) == "try_again"  # answered: "c" is not a code it knows
                monkeypatch.setattr(client, "identity", wait_for_the_provider)
                waiting += [asyncio.create_task(callback(http)) for _ in range(80)]
                await asyncio.sleep(0.2)
                other = await asyncio.wait_for(http.get(SESSION), timeout=1)
                assert other.status_code == 401
            finally:
                answered.set()
                await asyncio.gather(*waiting)

    monkeypatch.setattr(client, "authorization_url", wait_for_the_provider)
    asyncio.run(burst())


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
