"""Calls to security_for_ticker, for the db and owner tests."""

import random
import string
from datetime import date
from typing import Any

from sqlalchemy import Connection, text

DAY = date(2026, 1, 2)


def new_ticker() -> str:
    """Committed rows outlive a test, so each one uses a ticker of its own."""
    return "".join(random.choices(string.ascii_uppercase, k=5))


def find(
    conn: Connection,
    ticker: str | None,
    exchange: str | None = None,
    asset_type: str | None = "stock",
    trade_date: date | None = DAY,
) -> Any:
    call = text("SELECT public.security_for_ticker(:ticker, :exchange, :asset_type, :trade_date)")
    values = {"ticker": ticker, "exchange": exchange, "asset_type": asset_type}
    return conn.execute(call, values | {"trade_date": trade_date}).scalar_one()


def assert_needs_review(conn: Connection, ticker: str | None, *args: Any) -> None:
    """Returns nothing and adds nothing."""
    count = text(
        "SELECT (SELECT count(*) FROM securities), (SELECT count(*) FROM security_identifiers)"
    )
    before = conn.execute(count).one()
    assert find(conn, ticker, *args) is None
    assert conn.execute(count).one() == before
