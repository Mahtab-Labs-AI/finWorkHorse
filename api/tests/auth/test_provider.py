"""The authorization request and the code exchange, for both providers (ADR-0007 decision 2)."""

import dataclasses
import io
import json
import logging
import time
import traceback
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.client import IncompleteRead
from typing import Any
from urllib.error import URLError
from urllib.parse import parse_qs, urlsplit

import pytest

from api.auth.discovery import ProviderUnavailable
from api.auth.id_token import TokenRejected
from api.auth.provider import CodeRejected, ProviderClient, SignInSecrets
from api.tests.auth.mock_issuer import (
    CLIENT_ID,
    CLIENT_SECRET,
    EMAIL,
    GOOGLE,
    PUBLIC_URL,
    MockIssuer,
)

DISCOVERY = "/.well-known/openid-configuration"


@pytest.fixture
def client(issuer: MockIssuer) -> ProviderClient:
    return ProviderClient(issuer.provider, public_url=PUBLIC_URL, require_mfa=False)


@pytest.fixture
def secrets() -> SignInSecrets:
    return SignInSecrets.new()


def test_authorization_url_asks_for_what_the_callback_checks(
    issuer: MockIssuer, client: ProviderClient, secrets: SignInSecrets
) -> None:
    url = urlsplit(client.authorization_url(secrets))
    query = parse_qs(url.query, strict_parsing=True)

    assert f"{url.scheme}://{url.netloc}/" == issuer.issuer.rstrip("/") + "/"
    challenge = query.pop("code_challenge")
    assert query.pop("claims") == [
        '{"id_token":{"amr":{"essential":true},"auth_time":{"essential":true}}}'
    ]
    # Only Google is known to support it (test_only_google_is_asked_for_the_account below).
    prompt = {"prompt": ["select_account"]} if issuer.provider.name == "google" else {}
    assert query == prompt | {
        "response_type": ["code"],
        "client_id": [CLIENT_ID],
        "redirect_uri": [f"{PUBLIC_URL}/api/v1/auth/{issuer.provider.name}/callback"],
        "scope": ["openid email"],
        "state": [secrets.state],
        "nonce": [secrets.nonce],
        "code_challenge_method": ["S256"],
    }
    assert len(challenge[0]) == 43  # a SHA-256 in base64url without padding (RFC 7636)
    assert secrets.verifier not in url.query


@pytest.mark.parametrize("name", ["google", "auth0", "work"])
def test_only_google_is_asked_for_the_account(
    issuer: MockIssuer, secrets: SignInSecrets, name: str
) -> None:
    provider = dataclasses.replace(issuer.provider, name=name)
    client = ProviderClient(provider, public_url=PUBLIC_URL, require_mfa=False)

    asked = "prompt=select_account" in client.authorization_url(secrets)

    assert asked is (issuer.issuer == GOOGLE)  # by its address, whatever the provider is called


def test_every_sign_in_gets_its_own_secrets() -> None:
    values = [value for _ in range(3) for value in dataclasses.astuple(SignInSecrets.new())]

    assert len(set(values)) == 9
    assert all(len(value) >= 43 for value in values)  # 256 bits; RFC 7636 wants 43 characters
    assert not any(value in repr(SignInSecrets(*values[:3])) for value in values)


def test_a_code_becomes_the_identity(
    issuer: MockIssuer, client: ProviderClient, secrets: SignInSecrets
) -> None:
    code = issuer.authorize(client.authorization_url(secrets))

    identity = client.identity(code, secrets)

    assert (identity.issuer, identity.email) == (issuer.issuer, EMAIL)
    assert issuer.fetches[DISCOVERY] == 1  # shared by the URL, the exchange and the keys


def test_a_token_for_another_sign_in_is_refused(
    issuer: MockIssuer, client: ProviderClient, secrets: SignInSecrets
) -> None:
    code = issuer.authorize(client.authorization_url(secrets))

    with pytest.raises(TokenRejected, match="nonce"):
        client.identity(code, dataclasses.replace(secrets, nonce="another"))


def test_a_wrong_verifier_or_a_used_code_is_refused(
    issuer: MockIssuer, client: ProviderClient, secrets: SignInSecrets
) -> None:
    url = client.authorization_url(secrets)
    with pytest.raises(CodeRejected):
        client.identity(issuer.authorize(url), dataclasses.replace(secrets, verifier="v" * 43))

    code = issuer.authorize(url)
    client.identity(code, secrets)
    with pytest.raises(CodeRejected):
        client.identity(code, secrets)


def test_a_wrong_client_secret_is_our_fault_and_is_logged(
    issuer: MockIssuer, secrets: SignInSecrets, caplog: pytest.LogCaptureFixture
) -> None:
    provider = dataclasses.replace(issuer.provider, client_secret="mistyped-secret")
    client = ProviderClient(provider, public_url=PUBLIC_URL, require_mfa=False)
    code = issuer.authorize(client.authorization_url(secrets))

    with pytest.raises(ProviderUnavailable):
        client.identity(code, secrets)
    assert "reason=invalid_client" in caplog.text


FAILURES: list[bytes | Exception] = [
    *(URLError("down"), IncompleteRead(b""), TimeoutError()),
    *(b"<html>", b"[]", b"{}", b'{"id_token": 7}', b"\xff"),
]


@pytest.mark.parametrize("body", FAILURES)
def test_an_unusable_answer_is_an_outage(
    issuer: MockIssuer, client: ProviderClient, secrets: SignInSecrets, body: bytes | Exception
) -> None:
    code = issuer.authorize(client.authorization_url(secrets))
    issuer.responses["/token"] = body

    with pytest.raises(ProviderUnavailable):
        client.identity(code, secrets)


@pytest.mark.parametrize("status", [302, 429, 500])
def test_an_error_status_is_an_outage(
    issuer: MockIssuer, client: ProviderClient, secrets: SignInSecrets, status: int
) -> None:
    code = issuer.authorize(client.authorization_url(secrets))
    issuer.responses["/token"] = issuer.oauth_error("busy", status)

    with pytest.raises(ProviderUnavailable):
        client.identity(code, secrets)


@pytest.mark.parametrize("endpoint", ["authorization_endpoint", "token_endpoint", "jwks_uri"])
@pytest.mark.parametrize("value", [None, "http://plain.example.com/x"])
def test_discovery_must_name_https_endpoints(
    issuer: MockIssuer,
    client: ProviderClient,
    secrets: SignInSecrets,
    endpoint: str,
    value: str | None,
) -> None:
    names = ("authorization_endpoint", "token_endpoint", "jwks_uri")
    document = dict.fromkeys(names, "https://idp.example.com/x") | {"issuer": issuer.issuer}
    issuer.responses[DISCOVERY] = json.dumps(document | {endpoint: value}).encode()

    with pytest.raises(ProviderUnavailable):
        client.authorization_url(secrets)


@pytest.mark.parametrize("named", ["https://evil.example", "one slash away", None])
def test_a_discovery_document_for_another_issuer_is_refused(
    issuer: MockIssuer, client: ProviderClient, secrets: SignInSecrets, named: str | None
) -> None:
    if named == "one slash away":
        named = issuer.issuer.rstrip("/") + ("" if issuer.issuer.endswith("/") else "/")
    names = ("authorization_endpoint", "token_endpoint", "jwks_uri")
    document = dict.fromkeys(names, "https://idp.example.com/x") | {"issuer": named}
    issuer.responses[DISCOVERY] = json.dumps(document).encode()

    with pytest.raises(ProviderUnavailable):
        client.authorization_url(secrets)


def test_discovery_is_cached_and_refreshed(
    issuer: MockIssuer,
    client: ProviderClient,
    secrets: SignInSecrets,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client.authorization_url(secrets)
    client.authorization_url(secrets)
    assert issuer.fetches[DISCOVERY] == 1

    real = time.monotonic
    monkeypatch.setattr(time, "monotonic", lambda: real() + 3601)
    client.authorization_url(secrets)
    assert issuer.fetches[DISCOVERY] == 2


@pytest.mark.parametrize("status", [308, 404])
def test_a_moved_token_endpoint_is_found_without_a_restart(
    issuer: MockIssuer, client: ProviderClient, secrets: SignInSecrets, status: int
) -> None:
    url = client.authorization_url(secrets)
    issuer.responses["/token"] = issuer.oauth_error("gone", status)
    with pytest.raises(ProviderUnavailable):
        client.identity(issuer.authorize(url), secrets)
    client.authorization_url(secrets)
    assert issuer.fetches[DISCOVERY] == 2

    issuer.responses["/token"] = issuer.oauth_error("invalid_grant")
    with pytest.raises(CodeRejected):  # a bad code says nothing about the endpoint
        client.identity(issuer.authorize(url), secrets)
    client.authorization_url(secrets)
    assert issuer.fetches[DISCOVERY] == 2


def test_an_outage_costs_one_wait_not_one_per_visitor(
    issuer: MockIssuer,
    client: ProviderClient,
    secrets: SignInSecrets,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def slow(*args: Any, **kwargs: Any) -> io.BytesIO:
        time.sleep(0.05)
        return issuer._open(*args, **kwargs)

    def visit(_: int) -> bool:
        try:
            return bool(client.authorization_url(secrets))
        except ProviderUnavailable:
            return False

    monkeypatch.setattr(urllib.request.OpenerDirector, "open", lambda _, *a, **k: slow(*a, **k))
    issuer.responses[DISCOVERY] = URLError("down")
    with ThreadPoolExecutor(8) as pool:
        assert not any(pool.map(visit, range(8)))
    assert issuer.fetches[DISCOVERY] == 1

    del issuer.responses[DISCOVERY]
    real = time.monotonic
    monkeypatch.setattr(time, "monotonic", lambda: real() + 6)
    with ThreadPoolExecutor(8) as pool:
        assert all(pool.map(visit, range(8)))
    assert issuer.fetches[DISCOVERY] == 2


def test_no_secret_reaches_logs_or_errors(
    issuer: MockIssuer,
    client: ProviderClient,
    secrets: SignInSecrets,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    code = issuer.authorize(client.authorization_url(secrets))
    quoted = f"{code} {CLIENT_SECRET} {secrets.verifier}"
    answers: list[bytes | Exception] = [
        URLError(quoted),
        issuer.oauth_error("invalid_grant"),
        issuer.oauth_error(quoted),
        quoted.encode(),
        json.dumps({"id_token": quoted}).encode(),
    ]
    for answer in answers:
        issuer.responses["/token"] = answer
        with pytest.raises(Exception) as caught:
            client.identity(code, secrets)
        output = caplog.text + "".join(traceback.format_exception(caught.value))

        assert caught.value.__context__ is None
        assert "reason=" in caplog.text
        for secret in (code, CLIENT_SECRET, *dataclasses.astuple(secrets)):
            assert secret not in output
