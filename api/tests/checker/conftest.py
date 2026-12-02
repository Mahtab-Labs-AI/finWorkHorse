"""Fixtures for the checker tests (marker checker), run by make migrations-check after downgrade."""

import os

import pytest
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError

from api.db.check import guarded_url, libpq


@pytest.fixture(scope="session")
def superuser_url() -> URL:
    """The superuser URL of the empty, disposable *_test database."""
    raw = os.environ.get("TEST_SUPERUSER_DATABASE_URL")
    if not raw:
        # A failure, not a skip: a checker test that silently doesn't run proves nothing.
        pytest.fail(
            "TEST_SUPERUSER_DATABASE_URL is not set; run make migrations-check.", pytrace=False
        )
    return guarded_url(raw)


@pytest.fixture(scope="session")
def superuser_conninfo(superuser_url: URL) -> str:
    return libpq(superuser_url)


@pytest.fixture(scope="session")
def owner_url() -> URL:
    """fwh_owner on the same database, built by the checker; never in .env.example or CI."""
    raw = os.environ.get("TEST_OWNER_DATABASE_URL")
    if not raw:
        pytest.fail("TEST_OWNER_DATABASE_URL is not set; run make migrations-check.", pytrace=False)
    try:
        return make_url(raw)
    except ArgumentError:
        pytest.fail("TEST_OWNER_DATABASE_URL is not a database URL.", pytrace=False)
