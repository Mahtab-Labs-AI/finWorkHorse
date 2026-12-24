"""lots: isolated per user, and only states the lot engine can produce (FR-05, ADR-0010)."""

import csv
import re
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import get_args
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from api.schemas.activity import Lot
from api.tests.owner.holders import Holder, create_account, insert

pytestmark = pytest.mark.owner

GOLDEN = sorted(Path("fixtures/lots/fifo").glob("*/expected.lots.csv"))


def as_text(value: object) -> str:
    # str() would write an exact zero as 0E-8.
    return f"{value:f}" if isinstance(value, Decimal) else str(value)


def open_txn(conn: Connection) -> UUID:
    return UUID(str(conn.execute(text("SELECT id FROM transactions")).scalar_one()))


def lot(holder: Holder, txn_id: UUID | None, **changes: object) -> dict[str, object]:
    """An open lot of 10 shares that cost 256."""
    return {
        "user_id": holder.user_id,
        "account_id": holder.account_id,
        "security_id": holder.security_id,
        "open_txn_id": txn_id,
        "open_date": date(2026, 1, 2),
        "qty_open": Decimal(10),
        "qty_remaining": Decimal(10),
        "cost_total": Decimal(256),
        "cost_remaining": Decimal(256),
        "basis_status": "known",
        "status": "open",
        "calc_version": 1,
    } | changes


def test_users_are_isolated(conn: Connection, a_and_b: tuple[Holder, Holder]) -> None:
    a, b = a_and_b
    insert(conn, "lots", lot(a, open_txn(conn)))
    with pytest.raises(DBAPIError, match="row-level security policy"), conn.begin_nested():
        insert(conn, "lots", lot(b, None, basis_status="unknown"))
    conn.execute(text("SELECT set_config('app.user_id', :b, true)"), {"b": str(b.user_id)})
    assert conn.execute(text("SELECT id FROM lots")).all() == []
    for write in ("UPDATE lots SET calc_version = 2", "DELETE FROM lots"):
        assert conn.execute(text(write)).rowcount == 0


def test_parents_must_belong_to_the_user(conn: Connection, a_and_b: tuple[Holder, Holder]) -> None:
    a, b = a_and_b
    mine = open_txn(conn)
    conn.execute(text("SELECT set_config('app.user_id', :b, true)"), {"b": str(b.user_id)})
    theirs = open_txn(conn)
    conn.execute(text("SELECT set_config('app.user_id', :a, true)"), {"a": str(a.user_id)})
    for row, key in (
        (lot(a, mine, account_id=b.account_id), "account_id"),
        (lot(a, theirs), "open_txn_id"),
        (lot(a, uuid4()), "open_txn_id"),
    ):
        with pytest.raises(DBAPIError, match=f'"lots_{key}_.*user_id_fk"'), conn.begin_nested():
            insert(conn, "lots", row)


@pytest.mark.parametrize("path", GOLDEN, ids=lambda path: path.parent.name)
def test_every_golden_lot_can_be_stored_exactly(conn: Connection, a: Holder, path: Path) -> None:
    with path.open() as file:
        expected = list(csv.DictReader(file))
    assert expected
    for seq, row in enumerate(expected, start=2):
        txn_id = insert(conn, "transactions", a.buy(seq=seq))
        values = {column: value for column, value in row.items() if column != "open_txn_id"}
        lot_id = insert(conn, "lots", lot(a, txn_id, **values))
        saved = conn.execute(text("SELECT * FROM lots WHERE id = :id"), {"id": lot_id}).one()
        assert {column: as_text(getattr(saved, column)) for column in values} == values


def test_a_lot_and_its_opening_transaction_share_an_account(conn: Connection, a: Holder) -> None:
    other = create_account(conn, a.user_id)
    with pytest.raises(DBAPIError, match='"lots_open_txn_id_account_id_user_id_fk"'):
        insert(conn, "lots", lot(a, open_txn(conn), account_id=other))


def test_a_transaction_opens_one_lot(conn: Connection, a: Holder) -> None:
    # Two rebuilds that overlap would otherwise store every lot twice.
    insert(conn, "lots", lot(a, open_txn(conn)))
    with pytest.raises(DBAPIError, match='"lots_open_txn_id_uq"'):
        insert(conn, "lots", lot(a, open_txn(conn)))


def test_undoing_an_import_removes_the_lots_it_opened(conn: Connection, a: Holder) -> None:
    insert(conn, "lots", lot(a, open_txn(conn)))
    undo = text("DELETE FROM transactions WHERE import_batch_id = :batch")
    assert conn.execute(undo, {"batch": a.batch_id}).rowcount == 1
    assert conn.execute(text("SELECT id FROM lots")).all() == []


def test_golden_lots_exist() -> None:
    assert len(GOLDEN) >= 13


@pytest.mark.parametrize("field", ["basis_status", "status"])
def test_closed_sets_match_the_api_contract(conn: Connection, field: str) -> None:
    sql = "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = :name"
    definition = conn.execute(text(sql), {"name": f"lots_{field}_ck"}).scalar_one()
    contract = get_args(Lot.model_fields[field].annotation)
    assert set(re.findall(r"'([^']+)'", definition)) == set(contract)


NOTHING = {"qty_open": Decimal(0), "qty_remaining": Decimal(0), "cost_remaining": Decimal(0)}
NO_COST = {"cost_total": None, "cost_remaining": None}
SHORT = {"qty_open": Decimal(-2), "qty_remaining": Decimal(-2)}


@pytest.mark.parametrize(
    "changes",
    [
        {**SHORT, "cost_total": Decimal(-600), "cost_remaining": Decimal(-600)},
        # Fees can be more than a cheap option brings in, so a short lot's cost can be positive.
        {**SHORT, "cost_total": Decimal("0.30"), "cost_remaining": Decimal("0.30")},
        {"basis_status": "unknown", **NO_COST},
        {"basis_status": "seeded_from_snapshot", "open_txn_id": None, "open_date": None},
    ],
    ids=["short", "short at a loss", "unknown basis", "seeded"],
)
def test_valid_lots_are_accepted(conn: Connection, a: Holder, changes: dict[str, object]) -> None:
    insert(conn, "lots", lot(a, open_txn(conn)) | changes)


@pytest.mark.parametrize(
    ("changes", "constraint"),
    [
        ({"basis_status": "other"}, "basis_status"),
        ({"calc_version": 0}, "calc_version_positive"),
        ({"currency": "EUR"}, "currency_usd_only"),
        (NO_COST, "cost_known"),
        ({"basis_status": "seeded_from_snapshot", **NO_COST}, "cost_known"),
        ({"cost_remaining": None}, "cost_known"),
        ({"basis_status": "unknown", "cost_remaining": None}, "cost_known"),
        ({"cost_remaining": Decimal(257)}, "costs"),
        ({"cost_remaining": Decimal(-1)}, "costs"),
        ({**SHORT, "cost_total": Decimal(-600), "cost_remaining": Decimal(-601)}, "costs"),
        # A buy's stored amount is negative, but the lot's cost is not.
        ({"cost_total": Decimal(-256), "cost_remaining": Decimal(-256)}, "costs"),
        ({"open_txn_id": None}, "opening_known"),
        ({"open_date": None}, "opening_known"),
        ({**NOTHING, "status": "closed"}, "quantities"),
        ({"qty_remaining": Decimal(11)}, "quantities"),
        ({"qty_remaining": Decimal(-1)}, "quantities"),
        ({**SHORT, "qty_remaining": Decimal(1)}, "quantities"),
        ({**SHORT, "qty_remaining": Decimal(-3)}, "quantities"),
        ({"status": "closed"}, "closed"),
        ({"qty_remaining": Decimal(0), "cost_remaining": Decimal(0)}, "closed"),
        ({"qty_remaining": Decimal(0), "status": "closed"}, "closed"),  # Cost left over
        ({"cost_total": Decimal("NaN")}, "no_nan"),
        ({"cost_total": Decimal("NaN"), "cost_remaining": Decimal("NaN")}, "no_nan"),
        ({"qty_open": Decimal("NaN")}, "no_nan"),
    ],
)
def test_bad_lots_are_refused(
    conn: Connection, a: Holder, changes: dict[str, object], constraint: str
) -> None:
    with pytest.raises(DBAPIError, match=f'"lots_{constraint}_ck"'):
        insert(conn, "lots", lot(a, open_txn(conn)) | changes)
