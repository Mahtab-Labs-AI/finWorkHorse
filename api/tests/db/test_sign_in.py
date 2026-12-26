"""The callback against the real resolver and row-level security (#213, ADR-0012)."""

from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, text

from api.auth.session import COOKIE
from api.db.session import set_current_user
from api.main import app
from api.tests.auth.browser import Browser
from api.tests.auth.mock_issuer import EMAIL, PUBLIC_URL, SHAPES, MockIssuer
from api.tests.identities import resolve

pytestmark = pytest.mark.db


@pytest.fixture(params=SHAPES)
def browser(
    request: pytest.FixtureRequest, database: Engine, redis: Any, monkeypatch: pytest.MonkeyPatch
) -> Browser:
    issuer = MockIssuer(request.param, monkeypatch)
    # The db tests commit their rows, so every test needs a person of its own.
    issuer.shape = {**issuer.shape, "sub": str(uuid4())}
    return Browser(issuer, redis, monkeypatch)


def signed_in_user(browser: Browser) -> UUID:
    session = app.state.sessions.read(browser.client.cookies[COOKIE])
    return UUID(str(session.user_id))


def test_the_first_sign_in_creates_the_user_and_the_next_finds_it(
    browser: Browser, database: Engine
) -> None:
    assert browser.sign_in().headers["Location"] == f"{PUBLIC_URL}/"
    first = signed_in_user(browser)
    browser.sign_in()
    assert signed_in_user(browser) == first

    with database.begin() as conn:
        set_current_user(conn, first)
        assert conn.execute(text("SELECT id FROM users")).scalars().all() == [first]


@pytest.mark.parametrize(
    "changes",
    [{"email": "stranger@example.com"}, {"email_verified": False}, {"aud": "someone-else"}],
)
def test_a_refused_sign_in_adds_no_row(
    browser: Browser, database: Engine, changes: dict[str, Any]
) -> None:
    browser.issuer.changes = changes
    assert "/sign-in?error=" in browser.sign_in().headers["Location"]

    # fwh_app can't look for another user's row. But a row made now shows that there was none.
    with database.begin() as conn:
        shape = browser.issuer.shape
        set_current_user(conn, resolve(conn, shape["iss"], shape["sub"], EMAIL))
        assert conn.execute(text("SELECT created_at = now() FROM users")).scalar_one() is True
