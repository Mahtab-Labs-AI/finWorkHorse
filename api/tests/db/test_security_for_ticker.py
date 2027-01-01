"""security_for_ticker (#176, ADR-0012 decision 9): how an import adds to the shared list."""

import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import Any

import pytest
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import DBAPIError

from api.db.session import set_current_user
from api.tests.identities import create_person
from api.tests.ticker_calls import DAY, assert_needs_review, find, find_option, new_ticker

pytestmark = pytest.mark.db


@pytest.fixture
def conn(app_engine: Engine) -> Iterator[Connection]:
    """fwh_app, in a transaction that is always rolled back."""
    with app_engine.connect() as connection, connection.begin() as transaction:
        yield connection
        transaction.rollback()


def rows(conn: Connection, security_id: object) -> tuple[dict[str, Any], dict[str, Any]]:
    """The security and its one identifier."""
    found = [
        dict(conn.execute(text(sql), {"id": security_id}).mappings().one())
        for sql in (
            "SELECT * FROM securities WHERE id = :id",
            "SELECT * FROM security_identifiers WHERE security_id = :id",
        )
    ]
    return found[0], found[1]


def filled(row: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in row.items() if v is not None and k not in ("id", "created_at")}


@pytest.mark.parametrize("asset_type", ["stock", "etf", "fund"])
@pytest.mark.parametrize("suffix", ["", "pA", ".B"])
def test_a_new_ticker_creates_one_unverified_security(
    conn: Connection, asset_type: str, suffix: str
) -> None:
    ticker = new_ticker() + suffix
    set_current_user(conn, create_person(conn).user_id)
    security_id = find(conn, ticker, "XNAS", asset_type)
    security, identifier = rows(conn, security_id)
    # Every column with a value is listed, so nothing can say which user added the row.
    assert filled(security) == {
        **{"ticker": ticker, "name": ticker, "exchange": "XNAS", "asset_type": asset_type},
        **{"currency": "USD", "multiplier": 1},
    }
    assert filled(identifier) == {
        **{"security_id": security_id, "id_type": "TICKER", "value": ticker, "exchange": "XNAS"},
        **{"source": "broker_file", "verified": False},
    }


def test_another_user_gets_the_same_security(conn: Connection) -> None:
    ticker, found = new_ticker(), set()
    for _ in range(2):
        set_current_user(conn, create_person(conn).user_id)
        found.add(find(conn, ticker))
    assert len(found) == 1
    assert None not in found


def wait_for_the_lock(engine: Engine, lock_class: int) -> None:
    waiting = text(f"""
        SELECT count(*) FROM pg_locks l JOIN pg_database d ON d.oid = l.database
        WHERE d.datname = current_database() AND l.locktype = 'advisory'
          AND l.classid = {lock_class} AND l.objsubid = 2 AND NOT l.granted
    """)
    deadline = time.monotonic() + 10
    with engine.connect() as conn:
        while not conn.execute(waiting).scalar_one():
            assert time.monotonic() < deadline, "the second import never waited for the lock"
            time.sleep(0.02)


@pytest.mark.parametrize(("lock_class", "call"), [(2, find), (4, find_option)])
def test_two_imports_at_once_create_one_security(
    app_engine: Engine, lock_class: int, call: Any
) -> None:
    ticker = new_ticker()
    if call is find_option:
        with app_engine.begin() as conn:
            find(conn, ticker)

    def second_import() -> Any:
        with app_engine.begin() as conn:
            return call(conn, ticker)

    # Leaving the inner block commits the first import, which lets the second one go on.
    with ThreadPoolExecutor(1) as pool:
        with app_engine.begin() as conn:
            first = call(conn, ticker)
            second = pool.submit(second_import)
            wait_for_the_lock(app_engine, lock_class)
        assert first and second.result(timeout=30) == first


@pytest.mark.parametrize(("stored", "in_file"), [("XNAS", None), (None, "XNAS")])
def test_a_missing_exchange_uses_the_only_match(
    conn: Connection, stored: str | None, in_file: str | None
) -> None:
    ticker = new_ticker()
    created = find(conn, ticker, stored)
    assert created is not None
    assert find(conn, ticker, in_file) == created


def test_an_existing_security_is_never_changed(conn: Connection) -> None:
    ticker = new_ticker()
    created = find(conn, ticker, "XNAS")
    before = rows(conn, created)
    assert find(conn, ticker, "XNAS", "etf", date(2020, 1, 2)) == created
    assert rows(conn, created) == before


def test_a_different_exchange_needs_review(conn: Connection) -> None:
    ticker = new_ticker()
    assert find(conn, ticker, "XNAS") is not None
    assert_needs_review(conn, ticker, "XNYS")


@pytest.mark.parametrize(
    "ticker",
    [
        *("037833100", "US0378331005", "AAPL1", "AAPL  260116C00200000"),
        *("aapl", "BRK/B", "BRK B", "ABCDEF", " AAPL", "AAPL\n", "", None),
    ],
)
def test_text_that_is_not_a_us_ticker_needs_review(conn: Connection, ticker: str | None) -> None:
    assert_needs_review(conn, ticker)


def test_the_first_exchange_named_is_remembered(conn: Connection) -> None:
    ticker = new_ticker()
    created = find(conn, ticker)
    assert find(conn, ticker, "XNAS") == created
    assert_needs_review(conn, ticker, "XNYS")
    assert [find(conn, ticker, exchange) for exchange in ("XNAS", None)] == [created] * 2


@pytest.mark.parametrize("exchange", ["037833100", "US0378331005", "NASDAQ", "NYSE", "xnas", ""])
def test_anything_but_a_known_exchange_code_needs_review(conn: Connection, exchange: str) -> None:
    assert_needs_review(conn, new_ticker(), exchange)


@pytest.mark.parametrize(
    ("asset_type", "trade_date", "rule"),
    [
        ("option", DAY, "asset_type must"),
        (None, DAY, "asset_type must"),
        ("stock", None, "trade_date must"),
    ],
)
def test_a_wrong_call_is_refused(
    conn: Connection, asset_type: str | None, trade_date: date | None, rule: str
) -> None:
    with pytest.raises(DBAPIError, match=f"security_for_ticker: {rule}"):
        find(conn, new_ticker(), None, asset_type, trade_date)


@pytest.mark.parametrize("level", ["REPEATABLE READ", "SERIALIZABLE"])
@pytest.mark.parametrize("call", [find, find_option])
def test_other_isolation_levels_are_refused(app_engine: Engine, level: str, call: Any) -> None:
    with (
        app_engine.connect().execution_options(isolation_level=level) as conn,
        pytest.raises(DBAPIError, match="must be READ COMMITTED"),
    ):
        call(conn, new_ticker())


@pytest.mark.parametrize(
    ("statement", "error"),
    [
        (
            "INSERT INTO securities (name, asset_type, multiplier) VALUES ('T', 'stock', 1)",
            "permission denied for table securities",
        ),
        ("UPDATE securities SET name = 'T'", "permission denied for table securities"),
        (
            "INSERT INTO security_identifiers (security_id, id_type, value, source)"
            " VALUES (:id, 'TICKER', 'OTHER', 'user')",
            "violates row-level security policy",
        ),
    ],
)
def test_the_app_still_cannot_write_public_rows(
    conn: Connection, statement: str, error: str
) -> None:
    security_id = find(conn, new_ticker())
    with pytest.raises(DBAPIError, match=error):
        conn.execute(text(statement), {"id": security_id} if ":id" in statement else {})
