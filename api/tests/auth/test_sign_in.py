"""Starting a sign-in, for both providers (#213, ADR-0007)."""

import asyncio
import logging
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
from fakeredis import FakeRedis, FakeServer
from fastapi.testclient import TestClient

from api.auth import routes
from api.auth.session import SessionStore
from api.main import app
from api.tests.auth.browser import Browser
from api.tests.auth.mock_issuer import CLIENT_SECRET, PUBLIC_URL, MockIssuer
from api.tests.auth.test_startup import VALID

SIGN_IN_COOKIE = "__Host-fwh_sign_in"


@pytest.fixture
def browser(issuer: MockIssuer, redis: Any, monkeypatch: pytest.MonkeyPatch) -> Browser:
    return Browser(issuer, redis, monkeypatch)


def failure(response: Any) -> str:
    """The error code of a sign-in that didn't start, which must leave nothing to finish."""
    assert response.status_code == 303
    assert "Set-Cookie" not in response.headers
    page, _, code = response.headers["Location"].partition("?error=")
    assert page == f"{PUBLIC_URL}/sign-in"
    return str(code)


def take(browser: Browser, response: Any) -> dict[str, str]:
    """The one-time entry behind a start."""
    [state] = parse_qs(urlsplit(response.headers["Location"]).query)["state"]
    cookie = browser.client.cookies[SIGN_IN_COOKIE]
    entry: dict[str, str] = app.state.sessions.take(cookie, f"{browser.name}:{state}")
    return entry


def test_the_browser_goes_to_the_provider(browser: Browser) -> None:
    response = browser.start()

    assert response.status_code == 303
    page, _, query = response.headers["Location"].partition("?")
    assert page == browser.issuer.issuer.rstrip("/") + "/authorize"
    [pending] = app.state.sessions._redis.keys()
    entry = take(browser, response)
    asked = parse_qs(query)
    assert (asked["state"], asked["nonce"]) == ([entry["state"]], [entry["nonce"]])
    assert entry["verifier"] not in response.headers["Location"]
    assert pending.startswith(b"sign-in:")


def test_the_cookie_and_headers(browser: Browser) -> None:
    response = browser.start()

    [cookie] = response.headers.get_list("Set-Cookie")
    assert cookie.startswith(f"{SIGN_IN_COOKIE}=")
    for part in ("Path=/", "Secure", "HttpOnly", "SameSite=lax", "Max-Age=600"):
        assert part in cookie
    assert "Domain" not in cookie
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["Referrer-Policy"] == "no-referrer"


def test_each_start_is_new_and_expires(browser: Browser, redis: Any) -> None:
    first, second = (take(browser, browser.start()) for _ in range(2))
    assert not set(first.values()) & set(second.values())

    browser.start()
    [key] = redis.keys()
    assert 590 < redis.ttl(key) <= 600
    stored = key + redis.get(key)
    assert browser.client.cookies[SIGN_IN_COOKIE].encode() not in stored  # only its hash


def test_a_started_sign_in_can_be_taken_only_once(redis: Any) -> None:
    store = SessionStore(redis, "settings")
    cookie = store.remember("google:s", {"state": "s"}, 600)

    assert store.read(cookie) is None  # it is not a session
    assert store.take("another", "google:s") is None
    assert store.take(cookie, "another:s") is None
    assert store.take(cookie, "google:s") == {"state": "s"}
    assert store.take(cookie, "google:s") is None


@pytest.mark.parametrize("name", ["next", "return_to", "redirect_uri"])
def test_no_parameter_leads_to_another_site(browser: Browser, name: str) -> None:
    location = browser.start(f"?{name}=https://evil.example").headers["Location"]

    assert "evil" not in location
    [callback] = parse_qs(urlsplit(location).query)["redirect_uri"]
    assert callback == f"{PUBLIC_URL}/api/v1/auth/{browser.name}/callback"


def test_redis_down_is_an_outage(issuer: MockIssuer, monkeypatch: pytest.MonkeyPatch) -> None:
    server = FakeServer()
    browser = Browser(issuer, FakeRedis(server=server), monkeypatch)
    server.connected = False

    assert failure(browser.start()) == "unavailable"


def test_a_provider_outage_is_reported(browser: Browser, redis: Any) -> None:
    browser.issuer.responses["/.well-known/openid-configuration"] = URLError("down")

    assert failure(browser.start()) == "unavailable"
    assert redis.keys() == []


def test_a_silent_provider_leaves_threads_for_everyone_else(
    browser: Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    answered = threading.Event()

    def wait_for_the_provider(_: object) -> str:
        answered.wait(10)
        return "https://provider.example"

    client = app.state.providers[browser.name]
    monkeypatch.setattr(client, "authorization_url", wait_for_the_provider)
    # A semaphore belongs to one event loop, and each run of this test has its own.
    threads = asyncio.Semaphore(routes.PROVIDER_THREADS)
    monkeypatch.setattr(routes, "_start_threads", threads)

    async def burst() -> tuple[int, set[int]]:
        transport = httpx2.ASGITransport(app=app)
        async with httpx2.AsyncClient(transport=transport, base_url=PUBLIC_URL) as http:
            # Twice the 40 worker threads that every sync route shares.
            start = f"/api/v1/auth/{browser.name}/sign-in"
            waiting = [asyncio.create_task(http.get(start)) for _ in range(80)]
            await asyncio.sleep(0.3)
            try:
                other = await asyncio.wait_for(http.get("/api/v1/auth/session"), timeout=1)
            finally:
                answered.set()
            return other.status_code, {done.status_code for done in await asyncio.gather(*waiting)}

    assert asyncio.run(burst()) == (401, {303})


def test_the_providers_are_listed_and_others_do_not_exist(browser: Browser) -> None:
    assert browser.client.get("/api/v1/auth/providers").json() == {
        "providers": [browser.name, "another"]
    }
    assert browser.client.get("/api/v1/auth/unknown/sign-in").status_code == 404


def test_the_app_starts_with_the_configured_providers(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in VALID.items():
        monkeypatch.setenv(name, value)
    with TestClient(app) as client:
        listed = client.get("/api/v1/auth/providers").json()
        redirect_uri = app.state.providers["google"]._redirect_uri

    assert listed == {"providers": ["google", "auth0"]}
    assert redirect_uri == f"{VALID['AUTH_PUBLIC_URL']}/api/v1/auth/google/callback"


def test_nothing_secret_is_logged(browser: Browser, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    entry = take(browser, browser.start())
    cookie = browser.client.cookies[SIGN_IN_COOKIE]
    browser.issuer.responses["/.well-known/openid-configuration"] = URLError("down")
    app.state.providers[browser.name]._discovery.forget()
    browser.start()

    # The test client logs the addresses that it opens itself.
    logged = "\n".join(
        caplog.handler.format(record)
        for record in caplog.records
        if not record.name.startswith(("httpx", "httpcore"))
    )
    assert "reason=unavailable" in logged
    hidden = [CLIENT_SECRET, cookie, entry["state"], entry["nonce"], entry["verifier"]]
    assert [secret for secret in hidden if secret in logged] == []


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
