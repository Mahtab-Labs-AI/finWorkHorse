"""security_for_ticker against rows that only fwh_owner can write, as market data will (#176)."""

from collections.abc import Iterator
from datetime import date
from typing import Any

import pytest
from sqlalchemy import Connection, Engine

from api.tests.owner.holders import insert
from api.tests.ticker_calls import DAY, assert_needs_review, find, new_ticker

pytestmark = pytest.mark.owner


@pytest.fixture
def owner(owner_engine: Engine) -> Iterator[Connection]:
    """fwh_owner, in a transaction that is always rolled back."""
    with owner_engine.connect() as conn, conn.begin() as transaction:
        yield conn
        transaction.rollback()


def add(conn: Connection, ticker: str, asset_type: str = "stock", **values: Any) -> Any:
    security = {"name": "T", "asset_type": asset_type, "multiplier": 1}
    security_id = insert(conn, "securities", security)
    row = {"security_id": security_id, "id_type": "TICKER", "value": ticker}
    insert(conn, "security_identifiers", row | {"source": "market_data"} | values)
    return security_id


def test_a_ticker_known_only_for_other_dates_needs_review(owner: Connection) -> None:
    ticker = new_ticker()
    security_id = add(owner, ticker, valid_from=date(2020, 1, 1), valid_to=DAY)
    assert find(owner, ticker, None, "stock", date(2026, 1, 1)) == security_id
    assert_needs_review(owner, ticker, None, "stock", DAY)  # valid_to is the first day without it
    assert_needs_review(owner, ticker, None, "stock", date(2019, 12, 31))


def test_a_reused_ticker_goes_by_the_trade_date(owner: Connection) -> None:
    ticker = new_ticker()
    old = add(owner, ticker, valid_to=date(2020, 1, 1))
    new = add(owner, ticker, valid_from=date(2020, 1, 1))
    assert find(owner, ticker, None, "stock", date(2019, 12, 31)) == old
    assert find(owner, ticker, None, "stock", date(2020, 1, 1)) == new


def test_several_matches_need_an_exact_exchange(owner: Connection) -> None:
    ticker = new_ticker()
    add(owner, ticker)
    nasdaq = add(owner, ticker, exchange="XNAS")
    assert find(owner, ticker, "XNAS") == nasdaq
    assert_needs_review(owner, ticker, "XNYS")
    assert_needs_review(owner, ticker, None)


def test_an_exchange_that_was_another_securitys_needs_review(owner: Connection) -> None:
    # The undated row matches today, but XNAS can't be added to it: that was another company's.
    ticker = new_ticker()
    add(owner, ticker)
    add(owner, ticker, exchange="XNAS", valid_to=date(2020, 1, 1))
    assert_needs_review(owner, ticker, "XNAS")


def test_a_securitys_own_older_exchange_row_is_no_conflict(owner: Connection) -> None:
    ticker = new_ticker()
    security_id = add(owner, ticker)
    row = {"security_id": security_id, "id_type": "TICKER", "value": ticker, "exchange": "XNAS"}
    old = {"source": "market_data", "valid_to": date(2020, 1, 1)}
    insert(owner, "security_identifiers", row | old)
    assert find(owner, ticker, "XNAS") == security_id
    assert_needs_review(owner, ticker, "XNYS")


def test_an_exchange_must_agree_with_every_date(owner: Connection) -> None:
    # Remembering XNYS here would also make it an exact match for the 2019 trade.
    ticker, earlier = new_ticker(), date(2019, 6, 1)
    first = add(owner, ticker)
    add(owner, ticker, exchange="XNAS", valid_to=date(2020, 1, 1))
    assert_needs_review(owner, ticker, "XNYS")
    assert_needs_review(owner, ticker, "XNYS", "stock", earlier)
    assert find(owner, ticker) == first


@pytest.mark.parametrize("old_exchange", ["XNAS", "XNYS"])
def test_an_earlier_companys_exchange_is_no_conflict(owner: Connection, old_exchange: str) -> None:
    ticker, change = new_ticker(), date(2020, 1, 1)
    old = add(owner, ticker, exchange=old_exchange, valid_to=change)
    new = add(owner, ticker, valid_from=change)
    assert find(owner, ticker, "XNAS") == new
    assert_needs_review(owner, ticker, "ARCX")
    assert find(owner, ticker, old_exchange, "stock", date(2019, 1, 2)) == old


def test_the_securitys_own_exchange_must_agree(owner: Connection) -> None:
    ticker = new_ticker()
    security = {"name": "T", "asset_type": "stock", "multiplier": 1, "exchange": "XNYS"}
    security_id = insert(owner, "securities", security)
    row = {"security_id": security_id, "id_type": "TICKER", "value": ticker}
    insert(owner, "security_identifiers", row | {"source": "market_data"})
    assert_needs_review(owner, ticker, "XNAS")
    assert find(owner, ticker, "XNYS") == security_id


@pytest.mark.parametrize("exchange", [None, "XNYS"])
def test_an_index_does_not_hide_a_stock(owner: Connection, exchange: str | None) -> None:
    ticker = new_ticker()
    add(owner, ticker, "index")
    stock = add(owner, ticker, exchange="XNYS")
    assert find(owner, ticker, exchange) == stock


def test_an_indexs_exchange_is_not_a_stocks(owner: Connection) -> None:
    ticker = new_ticker()
    add(owner, ticker, "index", exchange="XNAS")
    stock = add(owner, ticker)
    # A stock can't also have XNAS while the index does, so it could not be remembered.
    assert_needs_review(owner, ticker, "XNAS")
    assert find(owner, ticker, "XNYS") == stock
    assert_needs_review(owner, ticker, "ARCX")
    assert [find(owner, ticker, exchange) for exchange in ("XNYS", None)] == [stock] * 2


def test_an_index_is_never_returned(owner: Connection) -> None:
    ticker = new_ticker()
    add(owner, ticker, "index")
    assert_needs_review(owner, ticker)
    assert_needs_review(owner, ticker, "XNAS")
