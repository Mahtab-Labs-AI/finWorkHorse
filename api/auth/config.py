"""Sign-in settings from the environment, checked when the app starts (ADR-0007).

AUTH_PROVIDERS lists provider names. Each NAME needs AUTH_NAME_ISSUER, AUTH_NAME_CLIENT_ID and
AUTH_NAME_CLIENT_SECRET. With any provider, AUTH_PUBLIC_URL (the address people open the app at),
AUTH_ALLOWED_EMAILS (who may sign in) and REDIS_URL are required too. AUTH_NAME_MFA_CAPABLE and
AUTH_REQUIRE_MFA default to false.
"""

import hmac
import json
import os
import re
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from hashlib import sha256
from urllib.parse import urlsplit

from fastapi import FastAPI

from api.auth.session import SessionStore


class AuthConfigError(Exception):
    """An unsafe or incomplete setting. Names the variable, never its value."""


@dataclass(frozen=True)
class Provider:
    name: str
    issuer: str
    client_id: str
    client_secret: str = field(repr=False)
    mfa_capable: bool


@dataclass(frozen=True)
class AuthSettings:
    providers: tuple[Provider, ...]
    require_mfa: bool
    public_url: str = ""
    allowed_emails: frozenset[str] = field(default=frozenset(), repr=False)  # lower case
    redis_url: str = field(default="", repr=False)

    def fingerprint(self) -> str:
        """Changes with the sign-in rules or a client secret, which ends every session."""
        providers = sorted([p.name, p.issuer, p.client_id] for p in self.providers)
        rules = [providers, sorted(self.allowed_emails), self.require_mfa]
        # Keyed, because sessions store it: a copy of Redis can't confirm a guessed address.
        key = json.dumps(sorted(p.client_secret for p in self.providers))
        return hmac.new(key.encode(), json.dumps(rules).encode(), sha256).hexdigest()


def _flag(env: Mapping[str, str], name: str) -> bool:
    # Strict, so a typo can't silently turn MFA off.
    value = env.get(name, "false")
    if value not in ("true", "false"):
        raise AuthConfigError(f"{name} must be true or false")
    return value == "true"


def _provider(env: Mapping[str, str], name: str) -> Provider:
    if not re.fullmatch(r"[a-z][a-z0-9_]*", name):
        raise AuthConfigError("AUTH_PROVIDERS names may use only a-z, 0-9 and _")
    prefix = f"AUTH_{name.upper()}"
    issuer = env.get(f"{prefix}_ISSUER", "")
    if not re.fullmatch(r"https://\S+", issuer):
        raise AuthConfigError(f"{prefix}_ISSUER must be an https:// URL")
    client_id = _required(env, f"{prefix}_CLIENT_ID")
    client_secret = _required(env, f"{prefix}_CLIENT_SECRET")
    return Provider(name, issuer, client_id, client_secret, _flag(env, f"{prefix}_MFA_CAPABLE"))


def _required(env: Mapping[str, str], name: str) -> str:
    value = env.get(name, "").strip()
    if not value:
        raise AuthConfigError(f"{name} is missing")
    return value


def _public_url(env: Mapping[str, str]) -> str:
    # The session cookie is Secure. Browsers accept that over plain http only for this machine.
    url = env.get("AUTH_PUBLIC_URL", "")
    host = r"(?:https://(?:\[[0-9A-Fa-f:.]+\]|[^\s/?#@:\[\]]+)|http://(?:localhost|127\.0\.0\.1))"
    match = re.fullmatch(host + r"(?::([0-9]{1,5}))?", url)
    if not match or (match[1] and not 0 < int(match[1]) < 65536):
        raise AuthConfigError(
            "AUTH_PUBLIC_URL must be https://host or http://localhost, with a valid port or none,"
            " and nothing after it"
        )
    return url


def _allowed_emails(env: Mapping[str, str]) -> frozenset[str]:
    entries = [entry.strip() for entry in env.get("AUTH_ALLOWED_EMAILS", "").split(",")]
    emails = frozenset(entry.lower() for entry in entries if entry)
    if not emails:
        raise AuthConfigError("AUTH_ALLOWED_EMAILS is empty, so nobody could sign in")
    if not all(re.fullmatch(r"[^\s@;]+@[^\s@;]+", email) for email in emails):
        raise AuthConfigError("AUTH_ALLOWED_EMAILS must be addresses separated by commas")
    return emails


def _redis_url(env: Mapping[str, str]) -> str:
    # Checked in full: redis-py would quote part of a password it can't parse, or quietly use
    # localhost or database 0.
    url = env.get("REDIS_URL", "")
    try:
        url.encode()  # fails for a password that isn't UTF-8, which redis-py can't send
        parts = urlsplit(url)
        valid = (
            url.startswith(("redis://", "rediss://"))  # redis-py wants lower case too
            and bool((parts.hostname or "").encode("idna"))
            and "%" not in (parts.hostname or "")  # redis-py would decode it after this check
            and parts.port != 0
            and re.fullmatch(r"(/[0-9]{0,9})?", parts.path) is not None
            and not (parts.query or parts.fragment or re.search(r"\s", url))
        )
    except ValueError:
        valid = False
    if not valid:
        raise AuthConfigError(
            "REDIS_URL must be redis://host:port/number, or rediss://. Percent-encode special"
            " characters in its password"
        )
    return url


def load_settings(env: Mapping[str, str]) -> AuthSettings:
    names = [name.strip() for name in env.get("AUTH_PROVIDERS", "").split(",") if name.strip()]
    if len(set(names)) != len(names):
        raise AuthConfigError("AUTH_PROVIDERS lists a provider twice")
    providers = tuple(_provider(env, name) for name in names)
    require_mfa = _flag(env, "AUTH_REQUIRE_MFA")
    if not providers:
        return AuthSettings(providers, require_mfa)
    settings = AuthSettings(
        providers, require_mfa, _public_url(env), _allowed_emails(env), _redis_url(env)
    )
    incapable = [provider.name for provider in settings.providers if not provider.mfa_capable]
    if settings.require_mfa and incapable:
        raise AuthConfigError(
            f"AUTH_REQUIRE_MFA is on, but not MFA-capable: {', '.join(incapable)}"
        )
    return settings


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = app.state.auth = load_settings(os.environ)
    sessions = (
        SessionStore.connect(settings.redis_url, settings.fingerprint())
        if settings.providers
        else None
    )
    app.state.sessions = sessions
    try:
        yield
    finally:
        if sessions:
            sessions.close()
