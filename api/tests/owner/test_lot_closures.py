"""lot_closures and lot_flags: isolated per user, and only results the lot rules can give (FR-05,
ADR-0010, ADR-0014)."""

import csv
from datetime import date
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from api.db.session import set_current_user
from api.tests.owner.holders import Holder, create_account, insert
from api.tests.owner.test_lots import as_text, lot, open_txn

pytestmark = pytest.mark.owner

GOLDEN = sorted(Path("fixtures/lots/fifo").glob("*/expected.closures.csv"))
NO_AMOUNTS = {"qty_unmatched": None, "proceeds_unmatched": None}
TABLES = ["lot_closures", "lot_flags"]


def add_sale(conn: Connection, holder: Holder, **changes: object) -> UUID:
    """A sale of all 10 shares for 299.00 after a 1.00 fee."""
    sale = {"type": "sell", "trade_date": date(2026, 2, 2), "qty": Decimal(-10)}
    return insert(
        conn, "transactions", holder.buy(**sale | {"amount": Decimal(299), "seq": 9} | changes)
    )


def closure(holder: Holder, lot_id: UUID, txn_id: UUID, **changes: object) -> dict[str, object]:
    return {
        "user_id": holder.user_id,
        "account_id": holder.account_id,
        "lot_id": lot_id,
        "close_txn_id": txn_id,
        "close_date": date(2026, 2, 2),
        "qty": Decimal(10),
        "proceeds": Decimal(299),
        "cost": Decimal(256),
        "premium_carried": Decimal(0),
        "realized_pnl": Decimal(43),
        "term": "short",
        "basis_status": "known",
        "calc_version": 1,
    } | changes


def flag(holder: Holder, txn_id: UUID, **changes: object) -> dict[str, object]:
    """An oversell: 4 of the 10 shares sold weren't held."""
    return {
        "user_id": holder.user_id,
        "account_id": holder.account_id,
        "security_id": holder.security_id,
        "txn_id": txn_id,
        "reason": "insufficient_lots",
        "row_type": "sell",
        "qty_unmatched": Decimal(4),
        "proceeds_unmatched": Decimal("119.6"),
        "calc_version": 1,
    } | changes


def saved(conn: Connection, holder: Holder) -> dict[str, dict[str, object]]:
    """Save a sold lot, its closure and a flag, as the user that `conn` is scoped to."""
    lot_id, txn_id = insert(conn, "lots", lot(holder, open_txn(conn))), add_sale(conn, holder)
    rows = {"lot_closures": closure(holder, lot_id, txn_id), "lot_flags": flag(holder, txn_id)}
    for table, row in rows.items():
        insert(conn, table, row)
    return rows


@pytest.fixture
def sold(conn: Connection, a: Holder) -> tuple[UUID, UUID]:
    """User A's lot, and the sale that closed it."""
    return insert(conn, "lots", lot(a, open_txn(conn))), add_sale(conn, a)


@pytest.mark.parametrize("table", TABLES)
def test_users_are_isolated(conn: Connection, a_and_b: tuple[Holder, Holder], table: str) -> None:
    a, b = a_and_b
    set_current_user(conn, b.user_id)
    theirs = saved(conn, b)[table]
    before = conn.execute(text(f"SELECT * FROM {table}")).all()
    assert len(before) == 1

    set_current_user(conn, a.user_id)
    assert conn.execute(text(f"SELECT id FROM {table}")).all() == []
    for write in (f"UPDATE {table} SET calc_version = 2", f"DELETE FROM {table}"):
        assert conn.execute(text(write)).rowcount == 0
    with pytest.raises(DBAPIError, match="row-level security policy"), conn.begin_nested():
        insert(conn, table, theirs)
    saved(conn, a)
    with pytest.raises(DBAPIError, match="row-level security policy"), conn.begin_nested():
        conn.execute(text(f"UPDATE {table} SET user_id = :b"), {"b": b.user_id})

    set_current_user(conn, b.user_id)
    assert conn.execute(text(f"SELECT * FROM {table}")).all() == before


def test_parents_must_belong_to_the_user(
    conn: Connection, a_and_b: tuple[Holder, Holder], sold: tuple[UUID, UUID]
) -> None:
    a, b = a_and_b
    set_current_user(conn, b.user_id)
    their_buy = open_txn(conn)
    their_lot = insert(conn, "lots", lot(b, their_buy))
    set_current_user(conn, a.user_id)
    for lot_id, txn_id in ((their_lot, their_buy), (uuid4(), uuid4())):
        for table, row, key in (
            ("lot_closures", closure(a, *sold) | {"lot_id": lot_id}, "lot_id_account_id"),
            (
                "lot_closures",
                closure(a, *sold) | {"close_txn_id": txn_id},
                "close_txn_id_account_id",
            ),
            ("lot_flags", flag(a, sold[1]) | {"txn_id": txn_id}, "txn_id_account_id"),
        ):
            with (
                pytest.raises(DBAPIError, match=f'"{table}_{key}_user_id_fk"'),
                conn.begin_nested(),
            ):
                insert(conn, table, row)


def test_results_stay_in_one_account(conn: Connection, a: Holder, sold: tuple[UUID, UUID]) -> None:
    other = create_account(conn, a.user_id)
    sale = add_sale(conn, a, account_id=other, import_batch_id=None)
    for changes, key in (
        ({"close_txn_id": sale}, "close_txn_id"),
        ({"account_id": other}, "lot_id"),
    ):
        name = f'"lot_closures_{key}_account_id_user_id_fk"'
        with pytest.raises(DBAPIError, match=name), conn.begin_nested():
            insert(conn, "lot_closures", closure(a, *sold) | changes)
    with pytest.raises(DBAPIError, match='"lot_flags_txn_id_account_id_user_id_fk"'):
        insert(conn, "lot_flags", flag(a, sold[1], account_id=other))


@pytest.mark.parametrize("path", GOLDEN, ids=lambda path: path.parent.name)
def test_every_golden_closure_can_be_stored_exactly(
    conn: Connection, a: Holder, sold: tuple[UUID, UUID], path: Path
) -> None:
    with path.open() as file:
        expected = list(csv.DictReader(file))
    for seq, row in enumerate(expected, start=10):
        values = {column: value for column, value in row.items() if "txn_id" not in column}
        new = closure(a, sold[0], add_sale(conn, a, seq=seq), **values)
        sql = text("SELECT * FROM lot_closures WHERE id = :id")
        stored = conn.execute(sql, {"id": insert(conn, "lot_closures", new)}).one()
        assert {column: as_text(getattr(stored, column)) for column in values} == values


def test_golden_closures_exist() -> None:
    assert len(GOLDEN) >= 16


def amounts(proceeds: str, cost: str, premium: str, pnl: str) -> dict[str, object]:
    names = ("proceeds", "cost", "premium_carried", "realized_pnl")
    return dict(zip(names, map(Decimal, (proceeds, cost, premium, pnl)), strict=True))


NO_PNL = {"basis_status": "unknown", "realized_pnl": None}


@pytest.mark.parametrize(
    "changes",
    [
        {"qty": Decimal(-40), **amounts("1999.60", "1801", "0", "198.60")},
        {"qty": Decimal(-1), **amounts("199.35", "0", "0", "199.35")},
        {"qty": Decimal(-1), "term": None, **amounts("199.35", "0", "199.35", "0")},
        {"qty": Decimal(1), "term": None, **amounts("0", "300.65", "-300.65", "0")},
        {"qty": Decimal(-1), **amounts("-0.30", "0", "0", "-0.30")},
        {**NO_PNL, "cost": None, "premium_carried": None},
        {**NO_PNL, "qty": Decimal(-1), "proceeds": None},
        NO_PNL,
    ],
    ids=[
        "short covered (SH01)",
        "written put expired (OP01)",
        "written put assigned (OP02)",
        "bought call exercised",
        "fees above the premium",
        "long, unknown basis",
        "short, unknown basis",
        "unpaired assignment",
    ],
)
def test_shorts_options_and_unknown_basis_are_accepted(
    conn: Connection, a: Holder, sold: tuple[UUID, UUID], changes: dict[str, object]
) -> None:
    """The cases of #62 and #190, so that neither needs another migration."""
    insert(conn, "lot_closures", closure(a, *sold) | changes)


def test_an_assignment_closes_on_the_date_of_its_stock_trade(
    conn: Connection, a: Holder, sold: tuple[UUID, UUID]
) -> None:
    """The broker can report the two rows on different days (ADR-0014 section 3)."""
    dates = {"trade_date": date(2026, 2, 20), "seq": 10}
    assigned = add_sale(conn, a, type="option_assignment", amount=Decimal(0), **dates)
    changes = {"close_date": date(2026, 2, 23), "qty": Decimal(-1), "term": None}
    row = closure(a, sold[0], assigned, **changes, **amounts("199.35", "0", "199.35", "0"))
    insert(conn, "lot_closures", row)
    sql = """SELECT close_date, trade_date FROM lot_closures
             JOIN transactions ON transactions.id = close_txn_id"""
    assert tuple(conn.execute(text(sql)).one()) == (date(2026, 2, 23), date(2026, 2, 20))


def test_one_assignment_can_close_a_lot_on_two_dates(
    conn: Connection, a: Holder, sold: tuple[UUID, UUID]
) -> None:
    """Its stock trades can have different dates; each part closes on its own (ADR-0014)."""
    for day, qty in ((20, 1), (23, 2)):
        part = closure(a, *sold, close_date=date(2026, 2, day), qty=Decimal(-qty))
        insert(conn, "lot_closures", part)
    with pytest.raises(DBAPIError, match='"lot_closures_lot_id_close_txn_id_close_date_uq"'):
        insert(conn, "lot_closures", part)


def test_a_closure_needs_a_date(conn: Connection, a: Holder, sold: tuple[UUID, UUID]) -> None:
    with pytest.raises(DBAPIError, match='null value in column "close_date"'):
        insert(conn, "lot_closures", closure(a, *sold, close_date=None))


@pytest.mark.parametrize(
    "changes",
    [
        {"proceeds_unmatched": None},
        {"row_type": "buy_to_close", "proceeds_unmatched": Decimal("-120.4")},
    ],
    ids=["unknown amount", "money paid"],
)
def test_the_unmatched_amount_can_be_unknown_or_negative(
    conn: Connection, a: Holder, sold: tuple[UUID, UUID], changes: dict[str, object]
) -> None:
    insert(conn, "lot_flags", flag(a, sold[1]) | changes)


def test_other_flags_have_no_amounts(conn: Connection, a: Holder, sold: tuple[UUID, UUID]) -> None:
    """One row can have several reasons, such as an oversell whose holding period is unclear."""
    insert(conn, "lot_flags", flag(a, sold[1]))
    for reason, row_type, security_id in (
        ("unsupported_type", "split", a.security_id),
        ("unsupported_type", "other", None),  # The import couldn't tell which security it is
        ("unsupported_asset", "buy", a.security_id),
        ("unpaired_event", "option_assignment", a.security_id),
        ("unclear_term", "buy_to_close", a.security_id),
        ("needs_review", "return_of_capital", a.security_id),
    ):
        names = {"reason": reason, "row_type": row_type, "security_id": security_id}
        insert(conn, "lot_flags", flag(a, sold[1], **names, **NO_AMOUNTS))


NAN = Decimal("NaN")
UNNAMED = {"security_id": None, "reason": "unsupported_type", **NO_AMOUNTS}


@pytest.mark.parametrize(
    ("table", "changes", "constraint"),
    [
        ("lot_closures", {"realized_pnl": Decimal("43.000001")}, "realized_pnl"),
        ("lot_closures", {"premium_carried": Decimal(1)}, "realized_pnl"),
        ("lot_closures", {"realized_pnl": None}, "realized_pnl"),
        ("lot_closures", {"proceeds": None}, "realized_pnl"),
        ("lot_closures", {"cost": None}, "realized_pnl"),
        ("lot_closures", {"premium_carried": None}, "realized_pnl"),
        ("lot_closures", {"basis_status": "unknown"}, "realized_pnl"),
        ("lot_closures", {"qty": Decimal(0)}, "qty_not_zero"),
        ("lot_closures", amounts("299", "-1", "0", "300"), "cost_not_negative"),
        ("lot_closures", {"qty": NAN}, "no_nan"),
        ("lot_closures", {"proceeds": NAN, "realized_pnl": NAN}, "no_nan"),
        ("lot_closures", {"term": "other"}, "term"),
        ("lot_closures", {"basis_status": "other"}, "basis_status"),
        ("lot_closures", {"currency": "EUR"}, "currency_usd_only"),
        ("lot_closures", {"calc_version": 0}, "calc_version_positive"),
        ("lot_flags", {"reason": "other"}, "reason"),
        ("lot_flags", {"security_id": None}, "security_known"),
        ("lot_flags", {"row_type": " "}, "row_type_not_blank"),
        ("lot_flags", NO_AMOUNTS, "unmatched"),
        ("lot_flags", {"qty_unmatched": None}, "unmatched"),
        ("lot_flags", {"qty_unmatched": Decimal(0)}, "unmatched"),
        ("lot_flags", {"reason": "unsupported_type"}, "unmatched"),
        ("lot_flags", {"proceeds_unmatched": NAN}, "no_nan"),
        ("lot_flags", {"qty_unmatched": NAN}, "no_nan"),
        ("lot_flags", {"currency": "EUR"}, "currency_usd_only"),
        ("lot_flags", {"calc_version": 0}, "calc_version_positive"),
    ],
)
def test_bad_rows_are_refused(
    conn: Connection,
    a: Holder,
    sold: tuple[UUID, UUID],
    table: str,
    changes: dict[str, object],
    constraint: str,
) -> None:
    row = closure(a, *sold) if table == "lot_closures" else flag(a, sold[1])
    with pytest.raises(DBAPIError, match=f'"{table}_{constraint}_ck"'):
        insert(conn, table, row | changes)


@pytest.mark.parametrize(
    ("table", "key", "changes"),
    [
        ("lot_closures", "lot_id_close_txn_id_close_date", {}),
        ("lot_flags", "txn_id_security_id_reason", {}),
        ("lot_flags", "txn_id_security_id_reason", UNNAMED),
    ],
)
def test_a_result_is_saved_once(
    conn: Connection, a: Holder, table: str, key: str, changes: dict[str, object]
) -> None:
    row = saved(conn, a)[table] | changes
    if changes:
        insert(conn, table, row)
    with pytest.raises(DBAPIError, match=f'"{table}_{key}_uq"'):
        insert(conn, table, row)


@pytest.mark.parametrize("deleted", ["buy", "sell"])
def test_undoing_an_import_removes_its_results(conn: Connection, a: Holder, deleted: str) -> None:
    saved(conn, a)
    undo = text("DELETE FROM transactions WHERE type = :type")
    assert conn.execute(undo, {"type": deleted}).rowcount == 1

    assert conn.execute(text("SELECT id FROM lot_closures")).all() == []
    flags = conn.execute(text("SELECT id FROM lot_flags")).all()
    assert len(flags) == (1 if deleted == "buy" else 0)  # The flag belongs to the sale
