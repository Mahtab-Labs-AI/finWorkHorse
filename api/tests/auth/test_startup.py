"""The app refuses to start on an unsafe sign-in configuration (ADR-0007, MFA)."""

import os

import pytest
from fastapi.testclient import TestClient

from api.auth.config import AuthConfigError, load_settings
from api.main import app

VALID = {
    "AUTH_PROVIDERS": "google, auth0",
    "AUTH_GOOGLE_ISSUER": "https://accounts.google.com",
    "AUTH_GOOGLE_CLIENT_ID": "google-client",
    "AUTH_GOOGLE_CLIENT_SECRET": "google-secret",
    "AUTH_AUTH0_ISSUER": "https://tenant.example.auth0.com/",
    "AUTH_AUTH0_CLIENT_ID": "auth0-client",
    "AUTH_AUTH0_CLIENT_SECRET": "auth0-secret",
    "AUTH_AUTH0_MFA_CAPABLE": "true",
    "AUTH_PUBLIC_URL": "https://app.example.com",
    "AUTH_ALLOWED_EMAILS": "Person@Example.com, second@example.com",
    "REDIS_URL": "redis://:redis-password@redis.example.com:6379/0",
}


def start(monkeypatch: pytest.MonkeyPatch, env: dict[str, str]) -> int:
    for name in [name for name in os.environ if name.startswith("AUTH_") or name == "REDIS_URL"]:
        monkeypatch.delenv(name)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    with TestClient(app) as client:
        return client.get("/health").status_code


def test_refuses_to_start_if_any_provider_is_not_mfa_capable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(AuthConfigError, match="google"):
        start(monkeypatch, {**VALID, "AUTH_REQUIRE_MFA": "true"})


@pytest.mark.parametrize(
    "env",
    [
        {},
        VALID,
        {**VALID, "AUTH_REQUIRE_MFA": "true", "AUTH_GOOGLE_MFA_CAPABLE": "true"},
        {**VALID, "AUTH_PUBLIC_URL": "http://localhost:5173"},
        {**VALID, "AUTH_PUBLIC_URL": "https://app.example.com:8443"},
        {**VALID, "AUTH_PUBLIC_URL": "https://[2001:db8::1]:8443"},
        # What compose passes when .env sets none of them.
        {"AUTH_PROVIDERS": "", "AUTH_ALLOWED_EMAILS": "", "AUTH_GOOGLE_CLIENT_SECRET": ""},
    ],
    ids=[
        "no sign-in",
        "MFA optional",
        "all capable",
        "local http",
        "https port",
        "IPv6",
        "blank values",
    ],
)
def test_starts_with_a_safe_configuration(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, str]
) -> None:
    assert start(monkeypatch, env) == 200


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("AUTH_REQUIRE_MFA", "yes-please"),
        ("AUTH_GOOGLE_MFA_CAPABLE", "1"),
        ("AUTH_GOOGLE_CLIENT_ID", " "),
        ("AUTH_GOOGLE_CLIENT_SECRET", " "),
        ("AUTH_GOOGLE_ISSUER", "http://accounts.google.com"),
        ("AUTH_PUBLIC_URL", ""),
        ("AUTH_PUBLIC_URL", "http://app.example.com"),
        ("AUTH_PUBLIC_URL", "http://localhost.example.com"),
        ("AUTH_PUBLIC_URL", "https://app.example.com/"),
        ("AUTH_PUBLIC_URL", "https://user@app.example.com"),
        ("AUTH_PUBLIC_URL", "https://app.example.com:abc"),
        ("AUTH_PUBLIC_URL", "https://app.example.com:99999"),
        ("AUTH_PUBLIC_URL", "https://app.example.com:0"),
        ("AUTH_PUBLIC_URL", "https://app.example.com:"),
        ("AUTH_PUBLIC_URL", "http://localhost:99999"),
        ("AUTH_ALLOWED_EMAILS", " , "),
        ("REDIS_URL", ""),
        ("REDIS_URL", "http://redis.example.com"),
        ("REDIS_URL", "REDIS://redis.example.com:6379/0"),  # redis-py wants lower case
        ("REDIS_URL", "redis://:pass/word@redis.example.com:6379/0"),
        ("REDIS_URL", "redis://:12?34@redis.example.com:6379/0"),
        ("REDIS_URL", "redis://:12#34@redis.example.com:6379/0"),
        ("REDIS_URL", "redis:///0"),
        ("REDIS_URL", "redis://redis.example.com:abc/0"),
        ("REDIS_URL", "redis://redis.example.com:0/0"),
        ("REDIS_URL", "redis://redis..example.com/0"),
        ("REDIS_URL", "redis://redis.example.com/not-a-number"),
        ("REDIS_URL", "redis://redis.example.com/9999999999"),  # too big for any Redis
        ("REDIS_URL", "redis://[::1/0"),
        ("REDIS_URL", "redis://redis%2e%2eexample.com/0"),  # redis-py decodes the host
        ("REDIS_URL", "redis://:pass\udcff@redis.example.com/0"),  # not UTF-8
        ("AUTH_ALLOWED_EMAILS", "a@example.com;b@example.com"),
        ("AUTH_ALLOWED_EMAILS", "example.com"),
        ("AUTH_PROVIDERS", "google,bad-name"),
        ("AUTH_PROVIDERS", "google,auth0,google"),
    ],
)
def test_bad_setting_is_named_without_its_value(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    with pytest.raises(AuthConfigError, match=name) as caught:
        start(monkeypatch, {**VALID, name: value})

    if value.strip():
        assert value not in str(caught.value)
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__ or caught.value.__context__ is None


def test_settings_never_print_a_secret_or_an_address() -> None:
    settings = load_settings(VALID)

    assert settings.allowed_emails == {"person@example.com", "second@example.com"}
    assert settings.providers[0].client_secret == "google-secret"
    for hidden in (
        "google-secret",
        "auth0-secret",
        "redis-password",
        "example.com, ",
        "person@",
        "second@",
    ):
        assert hidden not in repr(settings)


@pytest.mark.parametrize(
    ("name", "value", "same"),
    [
        ("AUTH_PROVIDERS", "google", False),
        ("AUTH_GOOGLE_CLIENT_ID", "another-client", False),
        ("AUTH_GOOGLE_ISSUER", "https://another.example.com", False),
        ("AUTH_ALLOWED_EMAILS", "person@example.com", False),
        ("AUTH_REQUIRE_MFA", "true", False),
        ("AUTH_ALLOWED_EMAILS", "second@example.com,person@example.com", True),
        # The key: without it, a copy of Redis could confirm a guessed address.
        ("AUTH_GOOGLE_CLIENT_SECRET", "rotated-secret", False),
    ],
)
def test_the_fingerprint_changes_with_who_may_sign_in(name: str, value: str, same: bool) -> None:
    env = {**VALID, "AUTH_GOOGLE_MFA_CAPABLE": "true"}
    before, after = load_settings(env), load_settings({**env, name: value})

    assert (before.fingerprint() == after.fingerprint()) is same


@pytest.mark.parametrize("env", [{}, VALID], ids=["no sign-in", "sign-in"])
def test_sessions_exist_only_with_a_provider(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, str]
) -> None:
    start(monkeypatch, env)

    assert (app.state.sessions is not None) is bool(env)
    if env:  # or changed settings would not end a session
        assert app.state.sessions._settings == app.state.auth.fingerprint()
