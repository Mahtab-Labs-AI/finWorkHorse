"""A browser that signs in through the mock issuer, against the real app."""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response

from api.auth.config import AuthSettings
from api.auth.provider import ProviderClient
from api.auth.session import SessionStore
from api.main import app
from api.tests.auth.mock_issuer import EMAIL, PUBLIC_URL, MockIssuer


class Browser:
    def __init__(self, issuer: MockIssuer, redis: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        self.issuer = issuer
        self.name = issuer.provider.name
        settings = AuthSettings((issuer.provider,), False, PUBLIC_URL, frozenset({EMAIL}))
        client = ProviderClient(issuer.provider, public_url=PUBLIC_URL, require_mfa=False)
        state = {
            "auth": settings,
            "providers": {self.name: client, "another": client},
            "sessions": SessionStore(redis, settings.fingerprint()),
        }
        for name, value in state.items():
            monkeypatch.setattr(app.state, name, value, raising=False)
        self.client = TestClient(
            app, PUBLIC_URL, follow_redirects=False, raise_server_exceptions=False
        )

    def start(self, query: str = "") -> Response:
        return self.client.get(f"/api/v1/auth/{self.name}/sign-in{query}")
