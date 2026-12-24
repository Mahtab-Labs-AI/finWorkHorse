"""fwh_app's engine, for the db and owner tests, which run only inside make migrations-check."""

import os
from collections.abc import Iterator

import pytest
from sqlalchemy import Engine, create_engine


@pytest.fixture(scope="session")
def app_engine() -> Iterator[Engine]:
    """An engine signed in as fwh_app, the role the API and workers use."""
    url = os.environ.get("TEST_APP_DATABASE_URL")
    if not url:
        # A failure, not a skip: a database test that silently doesn't run proves nothing.
        pytest.fail("TEST_APP_DATABASE_URL is not set; run make migrations-check.", pytrace=False)
    engine = create_engine(url)
    yield engine
    engine.dispose()
