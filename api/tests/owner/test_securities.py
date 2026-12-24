"""Constraints on securities, tested as fwh_owner because the app can only read the table."""

from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from uuid import UUID

import pytest
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import DBAPIError

pytestmark = pytest.mark.owner


@pytest.fixture
def conn(owner_engine: Engine) -> Iterator[Connection]:
    """A transaction that is always rolled back."""
    with owner_engine.connect() as connection, connection.begin() as transaction:
        yield connection
        transaction.rollback()


def add(conn: Connection, **values: object) -> UUID:
    row = {"name": "Test", "asset_type": "stock", "multiplier": 1} | values
    columns, params = ", ".join(row), ", ".join(f":{column}" for column in row)
    statement = text(f"INSERT INTO securities ({columns}) VALUES ({params}) RETURNING id")
    return UUID(str(conn.execute(statement, row).scalar_one()))


def option_fields(conn: Connection) -> dict[str, object]:
    return {
        "occ_symbol": "TEST  270115C00110500",
        "underlying_id": add(conn),
        "strike": Decimal("110.5"),
        "expiry": date(2027, 1, 15),
        "option_right": "C",
    }


def test_a_stock_gets_the_documented_defaults(conn: Connection) -> None:
    security_id = add(conn, ticker="TEST")
    assert security_id.version == 7
    sql = text("SELECT currency FROM securities WHERE id = :id")
    assert conn.execute(sql, {"id": security_id}).scalar_one() == "USD"


def test_the_multiplier_has_no_default(conn: Connection) -> None:
    # A default of 1 would value an option at a hundredth of its worth without an error.
    with pytest.raises(DBAPIError, match='null value in column "multiplier"'):
        conn.execute(text("INSERT INTO securities (name, asset_type) VALUES ('X', 'stock')"))


def test_a_complete_option_is_accepted(conn: Connection) -> None:
    option = option_fields(conn)
    security_id = add(conn, asset_type="option", multiplier=100, **option)
    strike = conn.execute(
        text("SELECT strike FROM securities WHERE id = :id"), {"id": security_id}
    ).scalar_one()
    assert str(strike) == "110.50000000"


def test_an_index_can_be_the_underlying_of_an_option(conn: Connection) -> None:
    # SPX options settle in cash on an index, which is not a stock or an ETF.
    index_id = add(conn, name="Test index", asset_type="index", ticker="TESTX")
    option = option_fields(conn) | {"underlying_id": index_id}
    add(conn, asset_type="option", multiplier=100, **option)


FIELDS = ["occ_symbol", "underlying_id", "strike", "expiry", "option_right"]


@pytest.mark.parametrize("missing", FIELDS)
def test_an_option_needs_every_option_field(conn: Connection, missing: str) -> None:
    option = option_fields(conn) | {missing: None}
    with pytest.raises(DBAPIError, match='"securities_option_fields_ck"'):
        add(conn, asset_type="option", **option)


@pytest.mark.parametrize("field", FIELDS)
def test_only_an_option_has_option_fields(conn: Connection, field: str) -> None:
    value = option_fields(conn)[field]
    with pytest.raises(DBAPIError, match='"securities_option_fields_ck"'):
        add(conn, **{field: value})


@pytest.mark.parametrize(
    ("column", "value", "constraint"),
    [
        ("asset_type", "other", "asset_type"),
        ("name", " ", "name_not_blank"),
        ("ticker", "", "ticker_not_blank"),
        ("figi", "", "figi_not_blank"),
        ("occ_symbol", "", "occ_symbol_not_blank"),
        ("multiplier", 100, "multiplier_one_unless_option"),
        ("multiplier", 0, "multiplier_positive"),
        ("multiplier", Decimal("NaN"), "multiplier_positive"),
        ("strike", 0, "strike_positive"),
        ("strike", Decimal("NaN"), "strike_positive"),
        ("currency", "usd", "currency_format"),
        ("currency", "EUR", "currency_usd_only"),
    ],
)
def test_bad_values_are_refused(
    conn: Connection, column: str, value: object, constraint: str
) -> None:
    with pytest.raises(DBAPIError, match=f'"securities_{constraint}_ck"'):
        # A stock's multiplier can only be 1, so its lower bound is tested on an option.
        on_option = column in FIELDS or constraint == "multiplier_positive"
        option = option_fields(conn) if on_option else {}
        add(conn, **{"asset_type": "option" if option else "stock", **option, column: value})
