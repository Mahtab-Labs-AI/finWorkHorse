"""The app refuses to run as the table owner, whose policies see every user's identities."""

import os

import pytest

from api.db.session import app_database

pytestmark = pytest.mark.owner


def test_the_app_refuses_any_role_but_fwh_app(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", os.environ["TEST_OWNER_DATABASE_URL"])
    app_database.cache_clear()
    engine = app_database()
    try:
        with pytest.raises(RuntimeError, match="must connect as fwh_app"):
            engine.connect()
    finally:
        engine.dispose()
        app_database.cache_clear()
