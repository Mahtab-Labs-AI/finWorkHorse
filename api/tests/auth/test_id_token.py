"""ID-token validation (ADR-0007). Every test runs with Google-shaped and Auth0-shaped claims."""

import json
import logging
import time
import traceback
from http.client import IncompleteRead
from typing import Any
from urllib.error import URLError

import jwt
import pytest

from api.auth.discovery import ProviderUnavailable
from api.auth.id_token import IdTokenValidator, TokenRejected
from api.tests.auth.mock_issuer import AUTH0, CLIENT_ID, EMAIL, GOOGLE, KEYS, NONCE, MockIssuer


@pytest.fixture
def validator(issuer: MockIssuer) -> IdTokenValidator:
    return IdTokenValidator(issuer.provider, require_mfa=False)


def rejection(validator: IdTokenValidator, token: str, nonce: str = NONCE) -> str:
    with pytest.raises(TokenRejected) as caught:
        validator.validate(token, nonce)
    return caught.value.reason


def test_valid_token_returns_the_identity(issuer: MockIssuer, validator: IdTokenValidator) -> None:
    identity = validator.validate(issuer.token(auth_time=1_800_000_000), NONCE)

    assert identity.issuer == issuer.issuer
    assert identity.subject == issuer.shape["sub"]
    assert identity.email == EMAIL
    assert identity.amr == tuple(issuer.shape["amr"])
    assert identity.auth_time == 1_800_000_000


def pass_refresh_cooldown(monkeypatch: pytest.MonkeyPatch) -> None:
    """PyJWT refetches on an unknown kid only 30 s after its last fetch (CVE-2026-101917)."""
    real = time.monotonic
    monkeypatch.setattr(time, "monotonic", lambda: real() + 31)


def test_rotated_key_validates_after_one_refresh(
    issuer: MockIssuer, validator: IdTokenValidator, monkeypatch: pytest.MonkeyPatch
) -> None:
    validator.validate(issuer.token(), NONCE)
    validator.validate(issuer.token(), NONCE)
    assert issuer.fetches["/jwks"] == 1  # cached

    issuer.published = ["k2"]
    pass_refresh_cooldown(monkeypatch)

    assert validator.validate(issuer.token(kid="k2"), NONCE).email == EMAIL
    assert issuer.fetches["/jwks"] == 2


def test_unknown_key_is_rejected_after_one_refresh(
    issuer: MockIssuer, validator: IdTokenValidator, monkeypatch: pytest.MonkeyPatch
) -> None:
    validator.validate(issuer.token(), NONCE)
    pass_refresh_cooldown(monkeypatch)

    assert rejection(validator, issuer.token(kid="k2")) == "unknown_key"
    assert issuer.fetches["/jwks"] == 2


def test_another_keys_signature_is_rejected(
    issuer: MockIssuer, validator: IdTokenValidator
) -> None:
    assert rejection(validator, issuer.token(kid="k1", key=KEYS["k2"])) == "signature"


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"aud": "someone-else"}, "audience"),
        ({"aud": [CLIENT_ID, "someone-else"]}, "audience"),
        ({"iss": "https://evil.example"}, "issuer"),
        ({"exp": 1_700_000_000}, "expired"),
        ({"nbf": 4_000_000_000}, "not_yet_valid"),
        ({"iat": 4_000_000_000}, "not_yet_valid"),
        ({"nonce": "another-nonce"}, "nonce"),
        ({"nonce": None}, "missing_claim"),
        ({"nonce": "\ud800"}, "nonce"),
        ({"nonce": 7}, "nonce"),
        ({"email": " "}, "email"),
        ({"email_verified": False}, "email_unverified"),
        ({"email_verified": None}, "email_unverified"),
        ({"email_verified": "true"}, "email_unverified"),
    ],
)
def test_bad_claim_is_rejected(
    issuer: MockIssuer, validator: IdTokenValidator, changes: dict[str, Any], reason: str
) -> None:
    assert rejection(validator, issuer.token(**changes)) == reason


def test_issuer_must_match_to_the_slash(issuer: MockIssuer, validator: IdTokenValidator) -> None:
    variant = {GOOGLE: GOOGLE + "/", AUTH0: AUTH0.rstrip("/")}[issuer.issuer]

    assert rejection(validator, issuer.token(iss=variant)) == "issuer"


def test_empty_expected_nonce_is_refused(issuer: MockIssuer, validator: IdTokenValidator) -> None:
    assert rejection(validator, issuer.token(nonce=""), nonce="") == "nonce"


def test_small_clock_skew_is_allowed(issuer: MockIssuer, validator: IdTokenValidator) -> None:
    now = int(time.time())

    assert validator.validate(issuer.token(exp=now - 30), NONCE).email == EMAIL
    assert rejection(validator, issuer.token(exp=now - 90)) == "expired"


@pytest.mark.parametrize(("algorithm", "key"), [("none", ""), ("HS256", "x" * 32)])
def test_only_rs256_is_accepted(
    issuer: MockIssuer, validator: IdTokenValidator, algorithm: str, key: str
) -> None:
    claims = jwt.decode(issuer.token(), options={"verify_signature": False})
    token = jwt.encode(claims, key, algorithm=algorithm, headers={"kid": "k1"})

    assert rejection(validator, token) == "algorithm"


@pytest.mark.parametrize("amr", [None, ["pwd"], "mfa"])
def test_required_mfa_refuses_a_token_without_it(issuer: MockIssuer, amr: Any) -> None:
    strict = IdTokenValidator(issuer.provider, require_mfa=True)

    assert "mfa" in strict.validate(issuer.token(), NONCE).amr
    assert rejection(strict, issuer.token(amr=amr)) == "mfa_required"


def test_missing_amr_is_fine_when_mfa_is_optional(
    issuer: MockIssuer, validator: IdTokenValidator
) -> None:
    assert validator.validate(issuer.token(amr=None), NONCE).amr == ()


@pytest.mark.parametrize("path", ["/jwks", "/.well-known/openid-configuration"])
@pytest.mark.parametrize("body", [URLError("down"), IncompleteRead(b""), b"<html>", b"[]", b"{}"])
def test_provider_outage_is_not_a_bad_token(
    issuer: MockIssuer, validator: IdTokenValidator, path: str, body: bytes | Exception
) -> None:
    issuer.responses[path] = body

    with pytest.raises(ProviderUnavailable):
        validator.validate(issuer.token(), NONCE)


@pytest.mark.parametrize("body", [URLError("down"), IncompleteRead(b""), b"<html>", b"[]", b"{}"])
def test_outage_during_rotation_spares_cached_keys(
    issuer: MockIssuer,
    validator: IdTokenValidator,
    monkeypatch: pytest.MonkeyPatch,
    body: bytes | Exception,
) -> None:
    validator.validate(issuer.token(), NONCE)
    issuer.responses["/jwks"] = body
    pass_refresh_cooldown(monkeypatch)

    with pytest.raises(ProviderUnavailable):
        validator.validate(issuer.token(kid="k2"), NONCE)
    assert validator.validate(issuer.token(), NONCE).email == EMAIL


def test_failed_refresh_is_not_repeated_at_once(
    issuer: MockIssuer, validator: IdTokenValidator, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sign-ins waiting on PyJWT's lock would otherwise each sit through their own timeout."""
    validator.validate(issuer.token(), NONCE)
    issuer.published = ["k2"]
    issuer.responses["/jwks"] = URLError("down")
    pass_refresh_cooldown(monkeypatch)

    for _ in range(3):
        with pytest.raises(ProviderUnavailable):
            validator.validate(issuer.token(kid="k2"), NONCE)
    assert issuer.fetches["/jwks"] == 2  # the first fetch and one failed refresh

    del issuer.responses["/jwks"]
    pass_refresh_cooldown(monkeypatch)
    assert validator.validate(issuer.token(kid="k2"), NONCE).email == EMAIL


def test_moved_key_endpoint_is_found_without_a_restart(
    issuer: MockIssuer, validator: IdTokenValidator, monkeypatch: pytest.MonkeyPatch
) -> None:
    validator.validate(issuer.token(), NONCE)
    issuer.jwks_path = "/new-jwks"
    issuer.responses["/jwks"] = URLError("gone")
    real = time.monotonic
    monkeypatch.setattr(time, "monotonic", lambda: real() + 301)  # PyJWT's key cache expires

    with pytest.raises(ProviderUnavailable):
        validator.validate(issuer.token(), NONCE)
    assert validator.validate(issuer.token(), NONCE).email == EMAIL


def move_keys(issuer: MockIssuer) -> None:
    """New keys at a new address, while the old address still answers with the old ones."""
    issuer.responses["/jwks"] = json.dumps({"keys": [issuer._jwk("k1")]}).encode()
    issuer.jwks_path, issuer.published = "/new-jwks", ["k2"]


def test_moved_keys_are_found_when_discovery_refreshes(
    issuer: MockIssuer, validator: IdTokenValidator, monkeypatch: pytest.MonkeyPatch
) -> None:
    validator.validate(issuer.token(), NONCE)
    move_keys(issuer)
    real = time.monotonic
    monkeypatch.setattr(time, "monotonic", lambda: real() + 3601)  # the discovery cache expires

    assert validator.validate(issuer.token(kid="k2"), NONCE).email == EMAIL


def test_an_unknown_key_makes_the_next_sign_in_look_for_moved_keys(
    issuer: MockIssuer, validator: IdTokenValidator
) -> None:
    validator.validate(issuer.token(), NONCE)
    move_keys(issuer)

    assert rejection(validator, issuer.token(kid="k2")) == "unknown_key"
    assert validator.validate(issuer.token(kid="k2"), NONCE).email == EMAIL


def test_a_discovery_outage_spares_cached_keys(
    issuer: MockIssuer, validator: IdTokenValidator
) -> None:
    validator.validate(issuer.token(), NONCE)
    assert rejection(validator, issuer.token(kid="k2")) == "unknown_key"  # forgets discovery
    issuer.responses["/.well-known/openid-configuration"] = URLError("down")

    assert validator.validate(issuer.token(), NONCE).email == EMAIL
    assert validator.validate(issuer.token(), NONCE).email == EMAIL


def test_cached_key_does_not_wait_for_a_hanging_refresh(
    issuer: MockIssuer, validator: IdTokenValidator, monkeypatch: pytest.MonkeyPatch
) -> None:
    validator.validate(issuer.token(), NONCE)
    # PyJWKClient.get_signing_key holds a lock while it fetches, so a cached key must not need it.
    monkeypatch.setattr(jwt.PyJWKClient, "get_signing_key", lambda *_: pytest.fail("would wait"))

    assert validator.validate(issuer.token(), NONCE).email == EMAIL


def test_rejected_token_never_reaches_logs_or_errors(
    issuer: MockIssuer, validator: IdTokenValidator, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    rejected = [
        issuer.token(key=KEYS["k2"]),
        issuer.token(aud="someone-else"),
        issuer.token(email_verified=False),
        issuer.token(kid="k2"),
        issuer.token().replace(".", "!"),
    ]
    for token in rejected:
        caplog.clear()
        with pytest.raises(TokenRejected) as caught:
            validator.validate(token, NONCE)
        output = caplog.text + "".join(traceback.format_exception(caught.value))

        assert f"reason={caught.value.reason}" in caplog.text
        assert caught.value.__context__ is None  # PyJWT's error can quote the token
        for secret in (token, *token.split("."), EMAIL, issuer.shape["sub"], NONCE):
            assert secret not in output
