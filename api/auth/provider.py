"""The Authorization Code flow with PKCE against one provider (ADR-0007 decision 2)."""

import json
import logging
import secrets
from base64 import urlsafe_b64encode
from dataclasses import dataclass, field
from decimal import Decimal
from hashlib import sha256
from typing import Self
from urllib.error import HTTPError
from urllib.parse import urlencode

from api.auth.config import GOOGLE_ISSUER, Provider
from api.auth.discovery import FETCH_ERRORS, Discovery, ProviderUnavailable, fetch_json
from api.auth.id_token import IdTokenValidator, VerifiedIdentity

logger = logging.getLogger(__name__)

# Google sends these only when asked, and only for an app that has them turned on (#34).
CLAIMS = {"id_token": {"amr": {"essential": True}, "auth_time": {"essential": True}}}
# The errors a token endpoint may name (RFC 6749 section 5.2). Any other text is never logged.
OAUTH_ERRORS = {
    *("invalid_request", "invalid_client", "invalid_grant", "invalid_scope"),
    *("unauthorized_client", "unsupported_grant_type"),
}


class CodeRejected(Exception):
    """The provider refused the code: expired, used before, or from another sign-in."""


@dataclass(frozen=True)
class SignInSecrets:
    """What ties a callback to the sign-in that we started. Used once."""

    state: str = field(repr=False)
    nonce: str = field(repr=False)
    verifier: str = field(repr=False)

    @classmethod
    def new(cls) -> Self:
        return cls(*(secrets.token_urlsafe(32) for _ in range(3)))


class ProviderClient:
    """Keep one per provider: it holds the discovery and key caches."""

    def __init__(self, provider: Provider, *, public_url: str, require_mfa: bool) -> None:
        self._provider = provider
        # Each provider has its own address, so one provider's code is never sent to another.
        self._redirect_uri = f"{public_url}/api/v1/auth/{provider.name}/callback"
        self._discovery = Discovery(provider.issuer)
        self._validator = IdTokenValidator(
            provider, require_mfa=require_mfa, discovery=self._discovery
        )

    def authorization_url(self, sign_in: SignInSecrets) -> str:
        """The provider's page to send the browser to."""
        try:
            endpoint = self._discovery.endpoints().authorization
        except FETCH_ERRORS:
            endpoint = None
        if endpoint is None:
            raise self._unavailable("discovery")
        challenge = urlsafe_b64encode(sha256(sign_in.verifier.encode()).digest()).rstrip(b"=")
        query = {
            "response_type": "code",
            "client_id": self._provider.client_id,
            "redirect_uri": self._redirect_uri,
            "scope": "openid email",
            "state": sign_in.state,
            "nonce": sign_in.nonce,
            "code_challenge": challenge.decode(),
            "code_challenge_method": "S256",
            "claims": json.dumps(CLAIMS, separators=(",", ":")),
        }
        if self._provider.issuer == GOOGLE_ISSUER:
            # Otherwise Google may go on with the account that is signed in there, even after a
            # sign-out or a refusal. Not for others until their documentation confirms it.
            query["prompt"] = "select_account"
        return f"{endpoint}{'&' if '?' in endpoint else '?'}{urlencode(query)}"

    def identity(self, code: str, sign_in: SignInSecrets) -> VerifiedIdentity:
        """Exchange the callback's code and check the ID token. Any other token is dropped."""
        token, reason = self._exchange(code, sign_in.verifier)
        # Raised here, outside any except block, so no library error is chained to it.
        if token is None:
            if reason == "invalid_grant":
                logger.warning("Code refused: provider=%s reason=%s", self._provider.name, reason)
                raise CodeRejected(self._provider.name)
            raise self._unavailable(reason)
        return self._validator.validate(token, sign_in.nonce)

    def _exchange(self, code: str, verifier: str) -> tuple[str | None, str]:
        """The ID token, or None and the reason code."""
        form = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": self._redirect_uri,
            "client_id": self._provider.client_id,
            "client_secret": self._provider.client_secret,
            "code_verifier": verifier,
        }
        try:
            answer = fetch_json(self._discovery.endpoints().token, form)
        except HTTPError as error:
            reason = _refusal(error)
            if reason not in OAUTH_ERRORS:
                self._discovery.forget()  # not a token endpoint's answer: it may have moved
            return None, reason
        except FETCH_ERRORS:
            self._discovery.forget()
            return None, "no_answer"
        token = answer.get("id_token") if isinstance(answer, dict) else None
        return (token, "") if isinstance(token, str) else (None, "no_id_token")

    def _unavailable(self, reason: str) -> ProviderUnavailable:
        logger.error("Sign-in provider: provider=%s reason=%s", self._provider.name, reason)
        return ProviderUnavailable(self._provider.name)


def _refusal(error: HTTPError) -> str:
    """The OAuth error code if it is a standard one, else the HTTP status."""
    try:
        with error:
            body = json.load(error, parse_float=Decimal)
        code = body.get("error") if isinstance(body, dict) else None
    except FETCH_ERRORS:
        code = None
    return code if isinstance(code, str) and code in OAUTH_ERRORS else f"http_{error.code}"
