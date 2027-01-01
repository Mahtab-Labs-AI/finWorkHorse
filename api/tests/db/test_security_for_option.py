"""security_for_option (#292, ADR-0012 decision 10): how an import adds an option contract."""

from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from api.db.session import set_current_user
from api.tests.db.test_security_for_ticker import conn, filled, rows
from api.tests.identities import create_person
from api.tests.ticker_calls import EXPIRY, assert_unclear, find, find_option, new_ticker

__all__ = ["conn"]  # A fixture

pytestmark = pytest.mark.db


@pytest.fixture
def root(conn: Connection) -> str:
    """The ticker of a stock in the list."""
    ticker = new_ticker()
    assert find(conn, ticker) is not None
    return ticker


def test_a_new_contract_has_only_what_its_terms_say(conn: Connection, root: str) -> None:
    conn.execute(text("SET LOCAL datestyle = 'SQL, DMY'"))  # Must not change the name
    created = find_option(conn, root, strike=Decimal("52.500"))
    conn.execute(text("SET LOCAL datestyle = 'ISO'"))
    security, identifier = map(filled, rows(conn, created))
    occ_symbol = f"{root} 250620C00052500"
    assert security == {
        **{"name": f"{root} 2025-06-20 52.5 C", "asset_type": "option", "currency": "USD"},
        **{"multiplier": 100, "occ_symbol": occ_symbol, "underlying_id": find(conn, root)},
        **{"strike": Decimal("52.5"), "expiry": EXPIRY, "option_right": "C"},
    }
    source = {"source": "broker_file", "verified": False}
    assert identifier == {"security_id": created, "id_type": "OCC", "value": occ_symbol} | source


def test_another_user_gets_the_same_contract_unchanged(conn: Connection, root: str) -> None:
    created = find_option(conn, root)
    before = rows(conn, created)
    set_current_user(conn, create_person(conn).user_id)
    assert find_option(conn, root, strike=Decimal("50.00000000")) == created
    assert rows(conn, created) == before


def test_each_term_makes_another_contract(conn: Connection, root: str) -> None:
    terms: list[dict[str, Any]] = [{}, {"strike": Decimal("50.5")}, {"option_right": "P"}]
    terms.append({"expiry": date(2025, 6, 27)})
    assert len({find_option(conn, root, **each) for each in terms} - {None}) == 4


INDEXES = {
    **{"SPX": "SPX SPXO SPXPM SPXW", "XSP": "XSP", "NDX": "NDX NDXP", "XND": "XND"},
    **{"RUT": "RUT RUTW", "MRUT": "MRUT", "DJX": "DJX DJXW", "OEX": "OEX XEO", "VIX": "VIX VIXW"},
}


@pytest.mark.parametrize("index", INDEXES)
def test_an_option_on_an_index_points_to_the_index(conn: Connection, index: str) -> None:
    sql = """SELECT u.ticker, u.asset_type FROM securities s JOIN securities u
             ON u.id = s.underlying_id WHERE s.id = :id"""
    roots = INDEXES[index].split()
    contracts = {find_option(conn, root) for root in roots}
    assert len(contracts) == len(roots)  # SPX and SPXW are two contracts
    for contract in contracts:
        assert conn.execute(text(sql), {"id": contract}).one() == (index, "index")
    for root in roots:  # And nobody can add one as a stock
        assert find(conn, root) is None


@pytest.mark.parametrize(
    "terms",
    [
        *({"strike": strike} for strike in (None, 0, -5, "NaN", "Infinity", 100_000, "50.0001")),
        *({"option_right": right} for right in (None, "", "X", "c", "CALL")),
        *({"expiry": expiry} for expiry in (None, "infinity", "-infinity")),
        {"trade_date": "infinity"},
        {"expiry": date(2025, 6, 22)},  # A Sunday
        {"trade_date": date(2018, 1, 2), "expiry": date(2018, 1, 6)},  # A Saturday
        {"expiry": date(2029, 1, 3)},  # Over 4 years
        {"trade_date": date(2025, 7, 1)},  # 11 days late
        {"trade_date": date(2999, 1, 2), "expiry": date(2999, 6, 18)},
    ],
)
def test_terms_that_are_not_clear_need_review(
    conn: Connection, root: str, terms: dict[str, Any]
) -> None:
    assert_unclear(conn, root, **terms)


def test_text_that_is_not_a_known_symbol_needs_review(conn: Connection) -> None:
    known = ("spx", " SPX", "SPX\n", "SPX   250620C00050000", "1SPX", "S.P.X")
    for root in (new_ticker(), *known, "037833100", "US0378331005", "BRK/B", "ABCpA", "", None):
        assert_unclear(conn, root)


@pytest.mark.parametrize(
    "terms",
    [
        {"trade_date": date(2025, 6, 30)},  # An expiry that is booked 10 days late
        {"expiry": date(2029, 1, 2)},
        {"trade_date": date(2017, 1, 3), "expiry": date(2017, 12, 30)},  # A Saturday, as then
        {"strike": Decimal("99999.999")},
    ],
)
def test_the_limits_themselves_are_accepted(
    conn: Connection, root: str, terms: dict[str, Any]
) -> None:
    assert find_option(conn, root, **terms) is not None


def test_an_index_can_have_15_years(conn: Connection, root: str) -> None:
    assert find_option(conn, "SPX", expiry=date(2040, 1, 2)) is not None
    assert_unclear(conn, "SPX", expiry=date(2040, 1, 3))
    assert_unclear(conn, root, expiry=date(2040, 1, 2))


def test_a_very_late_expiry_finds_its_contract_but_creates_none(
    conn: Connection, root: str
) -> None:
    """The limits on dates are only for a new contract."""
    late = {"trade_date": date(2025, 12, 1)}
    assert_unclear(conn, root, **late)
    created = find_option(conn, root)
    assert created is not None
    assert find_option(conn, root, **late) == created


def test_two_contracts_with_one_occ_symbol_need_review(conn: Connection) -> None:
    """BRK.B and a made-up BRKB both give BRKB, and the symbol has two digits for the year."""
    letters = new_ticker()[:4]
    find(conn, f"{letters}.B", None, "etf")
    find(conn, f"{letters}B", None, "fund")
    created = find_option(conn, f"{letters}.B")
    assert rows(conn, created)[0]["occ_symbol"] == f"{letters}B 250620C00050000"
    assert_unclear(conn, f"{letters}B")
    assert find_option(conn, f"{letters}B", strike=51) is not None
    assert_unclear(conn, f"{letters}.B", expiry=date(2125, 6, 20))


def test_a_call_without_a_trade_date_is_refused(conn: Connection) -> None:
    with pytest.raises(DBAPIError, match="security_for_option: trade_date must"):
        find_option(conn, "SPX", trade_date=None)
