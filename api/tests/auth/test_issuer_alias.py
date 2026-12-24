"""Google's bare issuer is stored in one spelling (ADR-0012 decision 4)."""

import pytest

from api.auth.id_token import IdTokenValidator, TokenRejected
from api.tests.auth.mock_issuer import GOOGLE, NONCE, MockIssuer


def test_googles_bare_issuer_becomes_the_https_one(monkeypatch: pytest.MonkeyPatch) -> None:
    google = MockIssuer("google", monkeypatch)
    validator = IdTokenValidator(google.provider, require_mfa=False)

    assert validator.validate(google.token(iss="accounts.google.com"), NONCE).issuer == GOOGLE


@pytest.mark.parametrize("bare", ["tenant.example.auth0.com/", "accounts.google.com"])
def test_no_other_provider_gets_an_alias(monkeypatch: pytest.MonkeyPatch, bare: str) -> None:
    auth0 = MockIssuer("auth0", monkeypatch)
    validator = IdTokenValidator(auth0.provider, require_mfa=False)

    with pytest.raises(TokenRejected, match="issuer"):
        validator.validate(auth0.token(iss=bare), NONCE)
