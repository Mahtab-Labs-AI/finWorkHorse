"""A browser that signs in through the mock issuer, against the real app."""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response

from api.auth.config import AuthSettings, _allowed_emails
from api.auth.provider import ProviderClient
from api.auth.session import SessionStore
from api.main import app
from api.tests.auth.mock_issuer import EMAIL, PUBLIC_URL, MockIssuer


class Browser:
    def __init__(
        self,
        issuer: MockIssuer,
        redis: Any,
        monkeypatch: pytest.MonkeyPatch,
        *,
        require_mfa: bool = False,
        allowed: str = EMAIL,
    ) -> None:
        self.issuer = issuer
        self.name = issuer.provider.name
        emails = _allowed_emails({"AUTH_ALLOWED_EMAILS": allowed})
        settings = AuthSettings((issuer.provider,), require_mfa, PUBLIC_URL, emails)
        client = ProviderClient(issuer.provider, public_url=PUBLIC_URL, require_mfa=require_mfa)
        state = {
            "auth": settings,
            "providers": {self.name: client, "another": client},
            "sessions": SessionStore(redis, settings.fingerprint()),
        }
        for name, value in state.items():
            monkeypatch.setattr(app.state, name, value, raising=False)
        self.client = self.another_browser()

    def another_browser(self) -> TestClient:
        return TestClient(app, PUBLIC_URL, follow_redirects=False, raise_server_exceptions=False)

    def start(self, query: str = "") -> Response:
        return self.client.get(f"/api/v1/auth/{self.name}/sign-in{query}")

    def approve(self) -> dict[str, str]:
        """Start, and sign in at the provider. Returns what it sends back to the callback."""
        code = self.issuer.authorize(self.start().headers["Location"])
        return {"code": code, "state": self.issuer.codes[code]["state"]}

    def callback(self, answer: dict[str, str], provider: str = "") -> Response:
        return self.client.get(f"/api/v1/auth/{provider or self.name}/callback", params=answer)

    def sign_in(self) -> Response:
        return self.callback(self.approve())
