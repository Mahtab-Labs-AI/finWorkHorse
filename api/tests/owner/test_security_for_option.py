"""security_for_option against rows that only fwh_owner can write, and through the lots (#292)."""

from datetime import date
from decimal import Decimal
from importlib import import_module
from typing import Any

import pytest
from sqlalchemy import Connection, text

from api.lots.rebuild import rebuild_lots
from api.tests.owner.holders import Holder, insert
from api.tests.owner.test_security_for_ticker import add, owner
from api.tests.ticker_calls import EXPIRY, TRADED, assert_unclear, find, find_option, new_ticker

__all__ = ["owner"]  # A fixture

pytestmark = pytest.mark.owner

MIGRATION = import_module("api.migrations.versions.0018_security_for_option")


def add_contract(conn: Connection, root: str, stock: object, **changes: Any) -> Any:
    """A contract with another multiplier or other dates, which the function never makes."""
    occ = f"{root} 250620C00050000"
    values = {"name": "T", "asset_type": "option", "multiplier": 100, "occ_symbol": occ}
    values |= {"underlying_id": stock, "strike": 50, "expiry": EXPIRY, "option_right": "C"}
    valid_to = changes.pop("valid_to", None)
    contract = insert(conn, "securities", values | changes)
    identifier = {"security_id": contract, "id_type": "OCC", "value": occ, "source": "market_data"}
    insert(conn, "security_identifiers", identifier | {"valid_to": valid_to})
    return contract


def test_only_a_contract_for_100_shares_on_that_day_is_found(owner: Connection) -> None:
    root, adjusted, ended = new_ticker(), new_ticker(), new_ticker()
    assert add_contract(owner, root, add(owner, root)) == find_option(owner, root)
    add_contract(owner, adjusted, add(owner, adjusted), multiplier=150)
    add_contract(owner, ended, add(owner, ended), valid_to=TRADED)
    assert_unclear(owner, adjusted)
    assert_unclear(owner, ended)


def test_the_underlying_is_the_one_on_the_trade_date(owner: Connection) -> None:
    root, change = new_ticker(), date(2024, 6, 3)
    old, new = add(owner, root, valid_to=change), add(owner, root, valid_from=change)
    before = find_option(owner, root, trade_date=date(2024, 1, 2), expiry=date(2024, 5, 17))
    after = find_option(owner, root)
    sql = text("SELECT underlying_id FROM securities WHERE id = :id")
    found = [owner.execute(sql, {"id": each}).scalar_one() for each in (before, after)]
    assert found == [old, new]


def test_an_underlying_that_is_not_clear_needs_review(owner: Connection) -> None:
    two, bond, digit = new_ticker(), new_ticker(), new_ticker()[:4] + "1"
    add(owner, two)
    add(owner, two, exchange="XNAS")
    add(owner, bond, "bond")
    add(owner, digit)  # An adjusted contract, such as ABC1
    for root in (two, bond, digit):
        assert_unclear(owner, root)


def test_an_upgrade_after_a_downgrade_adds_no_index_twice(owner: Connection) -> None:
    count = text("SELECT count(*) FROM securities s, security_identifiers WHERE security_id = s.id")
    before = owner.execute(count).scalar_one()
    MIGRATION.add_indexes(owner)
    assert owner.execute(count).scalar_one() == before


def test_the_migration_stops_if_a_symbol_is_taken(owner: Connection) -> None:
    sql = "UPDATE security_identifiers SET security_id = :id WHERE value = 'SPXW'"
    owner.execute(text(sql), {"id": add(owner, new_ticker())})
    with pytest.raises(RuntimeError, match="SPXW"):
        MIGRATION.add_indexes(owner)


@pytest.mark.parametrize(("root", "term"), [("SPXW", None), ("stock", "short")])
def test_a_new_contract_through_the_lots(
    conn: Connection, a: Holder, root: str, term: str | None
) -> None:
    """The trades of golden case OP19. Only an option on an index has no term."""
    if root == "stock":
        root = new_ticker()
        find(conn, root)
    contract = find_option(conn, root)
    trade = {"security_id": contract, "price": None, "fees": 0, "import_batch_id": None}
    for kind, day, qty, amount in (
        ("buy_to_open", TRADED, 1, "-200.65"),
        ("sell_to_close", date(2025, 1, 3), -1, "299.35"),
    ):
        row = a.buy(type=kind, trade_date=day, qty=qty, amount=Decimal(amount), **trade)
        insert(conn, "transactions", row)
    rebuild_lots(conn, a.account_id)
    closures = conn.execute(text("SELECT realized_pnl, term FROM lot_closures")).all()
    assert closures == [(Decimal("98.70"), term)]
    flags = conn.execute(text("SELECT reason FROM lot_flags")).scalars().all()
    assert flags == ([] if term else ["unclear_term"])
