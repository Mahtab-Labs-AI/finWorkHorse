"""A mock OIDC issuer: answers discovery, JWKS and token requests, with no network."""

import hashlib
import hmac
import io
import json
import time
import urllib.request
from base64 import urlsafe_b64encode
from collections import Counter
from email.message import Message
from typing import Any
from urllib.error import HTTPError
from urllib.parse import parse_qsl, urlsplit

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey, generate_private_key
from jwt.algorithms import RSAAlgorithm

from api.auth.config import Provider

CLIENT_ID = "our-client-id"
CLIENT_SECRET = "our-client-secret"
PUBLIC_URL = "https://app.example.com"
NONCE = "nonce-from-our-request"
EMAIL = "person@example.com"
GOOGLE = "https://accounts.google.com"
AUTH0 = "https://tenant.example.auth0.com/"
SHAPES: dict[str, dict[str, Any]] = {
    "google": {
        "iss": GOOGLE,
        "sub": "110169484474386276334",
        "azp": CLIENT_ID,
        "amr": ["pwd", "mfa"],
    },
    "auth0": {"iss": AUTH0, "sub": "auth0|507f1f77bcf86cd799439011", "sid": "s1", "amr": ["mfa"]},
}
KEYS = {name: generate_private_key(public_exponent=65537, key_size=2048) for name in ("k1", "k2")}


class MockIssuer:
    def __init__(self, shape: str, monkeypatch: pytest.MonkeyPatch) -> None:
        self.issuer: str = SHAPES[shape]["iss"]
        self.provider = Provider(shape, self.issuer, CLIENT_ID, CLIENT_SECRET, mfa_capable=True)
        self.shape = SHAPES[shape]
        self.published = ["k1"]
        self.jwks_path = "/jwks"
        self.fetches: Counter[str] = Counter()
        self.codes: dict[str, dict[str, str]] = {}  # the authorization request behind each code
        self.responses: dict[str, bytes | Exception] = {}  # overrides by path
        self.changes: dict[str, Any] = {}  # to the ID token that the code buys
        monkeypatch.setattr(urllib.request.OpenerDirector, "open", self._open)

    def _open(self, request: str | urllib.request.Request, *_: Any, **__: Any) -> io.BytesIO:
        url = request if isinstance(request, str) else request.full_url
        base = self.issuer.rstrip("/")
        documents = {
            "/.well-known/openid-configuration": {
                "issuer": self.issuer,
                "authorization_endpoint": f"{base}/authorize",
                "token_endpoint": f"{base}/token",
                "jwks_uri": f"{base}{self.jwks_path}",
            },
            self.jwks_path: {"keys": [self._jwk(kid) for kid in self.published]},
        }
        path = url.removeprefix(base)
        known = path in documents or path in self.responses or path == "/token"
        assert known, f"unexpected request to {url}"
        self.fetches[path] += 1
        body = self.responses.get(path)
        if body is None and path == "/token":
            assert isinstance(request, urllib.request.Request)
            body = self._exchange(request)
        elif body is None:
            body = json.dumps(documents[path]).encode()
        if isinstance(body, Exception):
            raise body
        return io.BytesIO(body)

    def authorize(self, url: str) -> str:
        """The person signs in at the authorization URL. Returns the code sent back to us."""
        endpoint, _, query = url.partition("?")
        assert endpoint == self.issuer.rstrip("/") + "/authorize"
        code = f"code-{len(self.codes)}"
        self.codes[code] = dict(parse_qsl(query, strict_parsing=True))
        return code

    def _exchange(self, request: urllib.request.Request) -> bytes | Exception:
        assert request.get_method() == "POST"
        assert not urlsplit(request.full_url).query, "secrets belong in the body"
        assert isinstance(request.data, bytes)
        form = dict(parse_qsl(request.data.decode(), strict_parsing=True))
        if (form["client_id"], form["client_secret"]) != (CLIENT_ID, CLIENT_SECRET):
            return self.oauth_error("invalid_client", 401)
        asked = self.codes.pop(form["code"], None)
        digest = hashlib.sha256(form["code_verifier"].encode()).digest()
        challenge = urlsafe_b64encode(digest).rstrip(b"=").decode()
        if (
            asked is None
            or form["grant_type"] != "authorization_code"
            or form["redirect_uri"] != asked["redirect_uri"]
            or not hmac.compare_digest(challenge, asked["code_challenge"])
        ):
            return self.oauth_error("invalid_grant")
        token = self.token(**{"nonce": asked["nonce"], **self.changes})
        return json.dumps({"id_token": token, "access_token": "provider-access-token"}).encode()

    def oauth_error(self, error: str, status: int = 400) -> HTTPError:
        body = io.BytesIO(json.dumps({"error": error}).encode())
        return HTTPError(self.issuer + "token", status, "refused", Message(), body)

    @staticmethod
    def _jwk(kid: str) -> dict[str, Any]:
        public = RSAAlgorithm.to_jwk(KEYS[kid].public_key(), as_dict=True)
        return {**public, "kid": kid, "use": "sig", "alg": "RS256"}

    def token(self, *, kid: str = "k1", key: RSAPrivateKey | None = None, **changes: Any) -> str:
        """A signed ID token. A claim changed to None is left out."""
        now = int(time.time())
        claims = {
            **self.shape,
            "aud": CLIENT_ID,
            "iat": now,
            "exp": now + 3600,
            "auth_time": now - 5,
            "nonce": NONCE,
            "email": EMAIL,
            "email_verified": True,
            **changes,
        }
        claims = {name: value for name, value in claims.items() if value is not None}
        return jwt.encode(claims, key or KEYS[kid], algorithm="RS256", headers={"kid": kid})
