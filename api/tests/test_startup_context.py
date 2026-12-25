"""The API pins decimal's behaviour when it starts (ADR-0010 section 3)."""

import decimal
from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.main import app


def probe() -> bool:
    try:
        Decimal(0.1)  # noqa: RUF032
    except decimal.FloatOperation:
        return True
    return False


@pytest.mark.usefixtures("unpinned_context")
def test_a_request_cannot_build_a_decimal_from_a_float() -> None:
    # The app's own startup, with a sync route, which runs in a worker thread as the real ones do.
    probe_app = FastAPI(lifespan=app.router.lifespan_context)
    probe_app.get("/probe")(probe)
    assert probe() is False
    with TestClient(probe_app) as client:
        assert client.get("/probe").json() is True
