"""Every test that uses `issuer` runs with Google-shaped and Auth0-shaped claims (ADR-0007)."""

import pytest

from api.tests.auth.mock_issuer import MockIssuer


@pytest.fixture(params=["google", "auth0"])
def issuer(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> MockIssuer:
    return MockIssuer(request.param, monkeypatch)
