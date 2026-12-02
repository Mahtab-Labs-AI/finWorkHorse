"""Fixtures for the owner tests (marker owner), run by make migrations-check as fwh_owner at head.

The fwh_owner URL is built inside the checker and given only to this pass and the checker pass.
It is never in .env.example, compose or CI configuration, so the app never starts as fwh_owner.
"""

import os
from collections.abc import Iterator

import pytest
from sqlalchemy import Engine, create_engine


@pytest.fixture(scope="session")
def owner_engine() -> Iterator[Engine]:
    url = os.environ.get("TEST_OWNER_DATABASE_URL")
    if not url:
        # A failure, not a skip: a test that silently doesn't run proves nothing.
        pytest.fail("TEST_OWNER_DATABASE_URL is not set; run make migrations-check.", pytrace=False)
    engine = create_engine(url)
    yield engine
    engine.dispose()
