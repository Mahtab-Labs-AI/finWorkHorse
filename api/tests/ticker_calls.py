"""Calls to security_for_ticker and security_for_option, for the db and owner tests."""

import random
import string
from datetime import date
from functools import partial
from typing import Any

from sqlalchemy import Connection, text

DAY = date(2026, 1, 2)
TRADED, EXPIRY = date(2025, 1, 2), date(2025, 6, 20)  # Of an option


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


def find_option(conn: Connection, root: str | None, **terms: Any) -> Any:
    call = "SELECT public.security_for_option(:root, :expiry, :strike, :option_right, :trade_date)"
    values = {"root": root, "expiry": EXPIRY, "strike": 50, "option_right": "C"}
    return conn.execute(text(call), values | {"trade_date": TRADED} | terms).scalar_one()


def assert_needs_review(
    conn: Connection, ticker: str | None, *args: Any, call: Any = find, **terms: Any
) -> None:
    """Returns nothing and adds nothing."""
    count = text(
        "SELECT (SELECT count(*) FROM securities), (SELECT count(*) FROM security_identifiers)"
    )
    before = conn.execute(count).one()
    assert call(conn, ticker, *args, **terms) is None
    assert conn.execute(count).one() == before


assert_unclear = partial(assert_needs_review, call=find_option)
