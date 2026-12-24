"""A mock OIDC issuer: signs ID tokens and answers discovery and JWKS requests, with no network."""

import io
import json
import time
import urllib.request
from collections import Counter
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey, generate_private_key
from jwt.algorithms import RSAAlgorithm

from api.auth.config import Provider

CLIENT_ID = "our-client-id"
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
        self.provider = Provider(shape, self.issuer, CLIENT_ID, mfa_capable=True)
        self.shape = SHAPES[shape]
        self.published = ["k1"]
        self.jwks_path = "/jwks"
        self.fetches: Counter[str] = Counter()
        self.responses: dict[str, bytes | Exception] = {}  # overrides by path
        monkeypatch.setattr(urllib.request.OpenerDirector, "open", self._open)

    def _open(self, request: str | urllib.request.Request, *_: Any, **__: Any) -> io.BytesIO:
        url = request if isinstance(request, str) else request.full_url
        base = self.issuer.rstrip("/")
        documents = {
            "/.well-known/openid-configuration": {
                "issuer": self.issuer,
                "jwks_uri": f"{base}{self.jwks_path}",
            },
            self.jwks_path: {"keys": [self._jwk(kid) for kid in self.published]},
        }
        path = url.removeprefix(base)
        assert path in documents or path in self.responses, f"unexpected request to {url}"
        self.fetches[path] += 1
        body = self.responses.get(path) or json.dumps(documents[path]).encode()
        if isinstance(body, Exception):
            raise body
        return io.BytesIO(body)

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
