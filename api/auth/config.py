"""Sign-in settings from the environment, checked when the app starts (ADR-0007).

AUTH_PROVIDERS lists provider names. Each NAME needs AUTH_NAME_ISSUER and AUTH_NAME_CLIENT_ID.
AUTH_NAME_MFA_CAPABLE and AUTH_REQUIRE_MFA default to false.
"""

import os
import re
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass

from fastapi import FastAPI


class AuthConfigError(Exception):
    """An unsafe or incomplete setting. Names the variable, never its value."""


@dataclass(frozen=True)
class Provider:
    name: str
    issuer: str
    client_id: str
    mfa_capable: bool


@dataclass(frozen=True)
class AuthSettings:
    providers: tuple[Provider, ...]
    require_mfa: bool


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
    client_id = env.get(f"{prefix}_CLIENT_ID", "").strip()
    if not client_id:
        raise AuthConfigError(f"{prefix}_CLIENT_ID is missing")
    return Provider(name, issuer, client_id, _flag(env, f"{prefix}_MFA_CAPABLE"))


def load_settings(env: Mapping[str, str]) -> AuthSettings:
    names = [name.strip() for name in env.get("AUTH_PROVIDERS", "").split(",") if name.strip()]
    if len(set(names)) != len(names):
        raise AuthConfigError("AUTH_PROVIDERS lists a provider twice")
    settings = AuthSettings(
        tuple(_provider(env, name) for name in names), _flag(env, "AUTH_REQUIRE_MFA")
    )
    incapable = [provider.name for provider in settings.providers if not provider.mfa_capable]
    if settings.require_mfa and incapable:
        raise AuthConfigError(
            f"AUTH_REQUIRE_MFA is on, but not MFA-capable: {', '.join(incapable)}"
        )
    return settings


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    app.state.auth = load_settings(os.environ)
    yield
