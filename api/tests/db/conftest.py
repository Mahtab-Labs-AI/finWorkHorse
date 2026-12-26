"""The app's own engine, for the tests of code that opens its connections itself."""

import os
from collections.abc import Iterator

import pytest
from sqlalchemy import Engine

from api.db.session import app_database


@pytest.fixture
def database(monkeypatch: pytest.MonkeyPatch, app_engine: Engine) -> Iterator[Engine]:
    """The app's own engine, pointed at the test database."""
    monkeypatch.setenv("DATABASE_URL", os.environ["TEST_APP_DATABASE_URL"])
    app_database.cache_clear()
    yield app_database()
    app_database().dispose()
    app_database.cache_clear()
