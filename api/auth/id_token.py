"""ID-token validation at the sign-in callback (ADR-0007 decisions 4 and 6, ADR-0012 decision 4)."""

import hmac
import json
import logging
import time
import urllib.request
from dataclasses import dataclass
from http.client import HTTPException
from typing import Any

import jwt

from api.auth.config import Provider

logger = logging.getLogger(__name__)

CLOCK_SKEW_SECONDS = 60
FETCH_TIMEOUT_SECONDS = 5
FETCH_RETRY_SECONDS = 5
FETCH_ERRORS = (OSError, HTTPException, ValueError)  # unreachable, cut off or not JSON
REQUIRED_CLAIMS = ["exp", "iat", "iss", "aud", "sub", "nonce", "email"]
# Google sends either spelling. We store one, so a person can't end up with two users.
ISSUER_ALIASES = {"https://accounts.google.com": "accounts.google.com"}
REASONS: dict[type[Exception], str] = {
    jwt.ExpiredSignatureError: "expired",
    jwt.ImmatureSignatureError: "not_yet_valid",
    jwt.InvalidAlgorithmError: "algorithm",
    jwt.InvalidAudienceError: "audience",
    jwt.InvalidIssuerError: "issuer",
    jwt.InvalidSignatureError: "signature",
    jwt.MissingRequiredClaimError: "missing_claim",
}


class TokenRejected(Exception):
    """The token failed a check. Carries a fixed reason code and nothing from the token."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class ProviderUnavailable(Exception):
    """The provider's discovery document or keys can't be read, so no token can be checked."""


@dataclass(frozen=True)
class VerifiedIdentity:
    issuer: str  # as configured, never as the token spelled it
    subject: str
    email: str
    amr: tuple[str, ...]
    auth_time: int | None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_: Any) -> None:
        return None


def fetch_json(url: str) -> Any:
    """GET a JSON document, refusing redirects: one could lead to plain http or another host."""
    with urllib.request.build_opener(_NoRedirect).open(
        url, timeout=FETCH_TIMEOUT_SECONDS
    ) as response:
        return json.load(response)


class _KeyClient(jwt.PyJWKClient):
    """PyJWT's key client, with provider faults kept apart from unknown keys."""

    _failed_at: float | None = None

    def fetch_data(self) -> Any:
        # PyJWT refetches under a lock. Fail fast after a failure, or everyone waiting for the
        # lock would sit through a timeout of their own, one after another.
        failed_at = self._failed_at
        if failed_at is not None and time.monotonic() - failed_at < FETCH_RETRY_SECONDS:
            raise jwt.PyJWKClientConnectionError("the last key fetch just failed")
        try:
            data = super().fetch_data()
        except Exception:
            self._failed_at = time.monotonic()
            raise
        self._failed_at = None
        return data

    def get_signing_keys(self, refresh: bool = False) -> list[jwt.PyJWK]:
        try:
            return super().get_signing_keys(refresh)
        except jwt.PyJWKClientError as error:
            # PyJWT raises the same error for a key set it can't use and for an unknown kid.
            raise jwt.PyJWKClientConnectionError("no usable key set") from error


class IdTokenValidator:
    """Checks one provider's ID tokens. Keep one per provider: it holds the key cache."""

    def __init__(self, provider: Provider, *, require_mfa: bool) -> None:
        self._provider = provider
        self._require_mfa = require_mfa
        self._keys: _KeyClient | None = None

    def validate(self, token: str, nonce: str) -> VerifiedIdentity:
        # Raised here, outside any except block: a PyJWT error can quote the token, and
        # chaining would carry it into tracebacks and error reports.
        result = self._check(token, nonce)
        if isinstance(result, VerifiedIdentity):
            return result
        logger.warning("ID token refused: provider=%s reason=%s", self._provider.name, result)
        if result == "provider_unavailable":
            raise ProviderUnavailable(self._provider.name)
        raise TokenRejected(result)

    def _check(self, token: str, nonce: str) -> VerifiedIdentity | str:
        """The identity, or the reason code for refusing it."""
        issuer = self._provider.issuer
        try:
            kid = jwt.get_unverified_header(token).get("kid")
        except (jwt.PyJWTError, ValueError):
            return "malformed"
        if not kid:
            return "unknown_key"
        try:
            keys = self._key_client()
            # Look in the cache first: get_signing_key holds a lock while it refetches.
            key = keys.match_kid(keys.get_signing_keys(), kid)
        except (jwt.PyJWTError, *FETCH_ERRORS):
            self._keys = None  # run discovery again next time: the key endpoint may have moved
            return "provider_unavailable"
        try:
            key = key or keys.get_signing_key(kid)
        except (jwt.PyJWKClientConnectionError, jwt.PyJWKSetError, *FETCH_ERRORS):
            return "provider_unavailable"
        except jwt.PyJWKClientError:
            return "unknown_key"
        try:
            claims = jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                audience=self._provider.client_id,
                issuer={issuer, ISSUER_ALIASES.get(issuer, issuer)},
                leeway=CLOCK_SKEW_SECONDS,
                options={"require": REQUIRED_CLAIMS, "strict_aud": True},
            )
        except (jwt.PyJWTError, ValueError) as error:
            return REASONS.get(type(error), "malformed")
        return self._check_claims(claims, nonce)

    def _check_claims(self, claims: dict[str, Any], nonce: str) -> VerifiedIdentity | str:
        sent = claims["nonce"]
        if not nonce or not isinstance(sent, str):
            return "nonce"
        if not hmac.compare_digest(sent.encode(errors="surrogatepass"), nonce.encode()):
            return "nonce"
        subject, email = claims["sub"], claims["email"]
        if not subject.strip():
            return "subject"
        if not isinstance(email, str) or not email.strip():
            return "email"
        if claims.get("email_verified") is not True:
            return "email_unverified"
        amr = claims.get("amr")
        methods = tuple(str(method) for method in amr) if isinstance(amr, list) else ()
        if self._require_mfa and "mfa" not in methods:
            return "mfa_required"
        auth_time = claims.get("auth_time")
        return VerifiedIdentity(
            issuer=self._provider.issuer,
            subject=subject,
            email=email,
            amr=methods,
            auth_time=auth_time if type(auth_time) is int else None,
        )

    def _key_client(self) -> _KeyClient:
        """The provider's key client, from OIDC discovery on first use or after a failure."""
        keys = self._keys  # a local copy, because another thread may clear the attribute
        if keys is None:
            url = self._provider.issuer.rstrip("/") + "/.well-known/openid-configuration"
            document = fetch_json(url)
            if not isinstance(document, dict) or document.get("issuer") != self._provider.issuer:
                raise ValueError("the discovery document is for another issuer")
            jwks_uri = document.get("jwks_uri")
            if not isinstance(jwks_uri, str) or not jwks_uri.startswith("https://"):
                raise ValueError("the discovery document has no https:// jwks_uri")
            # Caches the key set, and refetches it once for an unknown kid, at most every 30 s.
            keys = self._keys = _KeyClient(jwks_uri, timeout=FETCH_TIMEOUT_SECONDS)
        return keys
