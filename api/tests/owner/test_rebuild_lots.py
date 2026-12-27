"""rebuild_lots saves an account's lots, closures and flags, all or nothing (#185)."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from time import monotonic, sleep
from uuid import UUID

import pytest
from sqlalchemy import Connection, Engine, Row, text
from sqlalchemy.exc import DBAPIError

from analytics.lots import CALC_VERSION
from api.db.session import set_current_user
from api.lots import rebuild
from api.lots.rebuild import lock_account, rebuild_lots
from api.tests.owner.holders import Holder, create_account, insert
from api.tests.owner.test_lots import as_text
from tests.golden import test_lots_fifo as fifo

pytestmark = pytest.mark.owner

TABLES = ("lots", "lot_closures", "lot_flags")
RESULTS = {
    "lots": "SELECT * FROM lots WHERE account_id = :id",
    "closures": """SELECT c.*, l.open_txn_id FROM lot_closures c JOIN lots l ON l.id = lot_id
                   WHERE c.account_id = :id""",
    "flags": "SELECT *, reason AS flag FROM lot_flags WHERE account_id = :id",
}
SOLD = {"type": "sell", "trade_date": date(2026, 2, 2)}


def saved(conn: Connection, account_id: UUID) -> dict[str, list[Row[tuple[object, ...]]]]:
    """Every saved row of the account, with ids and times."""
    return {
        table: list(
            conn.execute(
                text(f"SELECT * FROM {table} WHERE account_id = :id ORDER BY id"),
                {"id": account_id},
            )
        )
        for table in TABLES
    }


def values(rows: list[Row[tuple[object, ...]]]) -> list[dict[str, object]]:
    """The rows without what a rebuild gives anew."""
    return [
        {name: value for name, value in row._mapping.items() if name not in ("id", "created_at")}
        for row in rows
    ]


def add(conn: Connection, holder: Holder, **changes: object) -> UUID:
    return insert(conn, "transactions", holder.buy(**changes))


def sell(conn: Connection, holder: Holder, qty: int = 4, **changes: object) -> UUID:
    sale = {"qty": Decimal(-qty), "amount": Decimal(qty * 30), **SOLD}
    return add(conn, holder, **sale | changes)


def lots_deleted(conn: Connection) -> int:
    """A running count: compare two calls in one transaction. It can start above zero, because
    PostgreSQL may still count earlier transactions on the same pooled connection."""
    sql = "SELECT n_tup_del FROM pg_stat_xact_user_tables WHERE relname = 'lots'"
    return int(conn.execute(text(sql)).scalar_one())


@pytest.fixture
def broken(monkeypatch: pytest.MonkeyPatch) -> Callable[[], None]:
    """Make the next rebuild fail in the database, after it has deleted the old rows."""
    refused = rebuild.SAVE_LOT.replace(":calc_version)", "0)")
    return lambda: monkeypatch.setattr(rebuild, "SAVE_LOT", refused)


@pytest.mark.parametrize("case", fifo.CASES)
def test_golden_cases_are_saved_exactly(
    conn: Connection, owner_engine: Engine, a: Holder, case: str
) -> None:
    transactions, expected = fifo.read_transactions(case), fifo.read_expected(case)
    stock = {"name": "T", "asset_type": "stock", "multiplier": 1}
    with owner_engine.begin() as owner:
        symbols = {row["symbol"]: insert(owner, "securities", stock) for row in transactions}
    account_id = create_account(conn, a.user_id)
    names = {}
    for row in transactions:
        sign = 1 if row["type"] == "buy" else -1
        txn_id = add(
            conn,
            a,
            account_id=account_id,
            import_batch_id=None,
            security_id=symbols[row["symbol"]],
            type=row["type"],
            trade_date=date.fromisoformat(row["trade_date"]),
            seq=int(row["seq"]),
            qty=sign * Decimal(row["qty"]),
            price=Decimal(row["price"]),
            amount=-sign * Decimal(row["amount"]),
            fees=Decimal(row["fees"]),
        )
        names[txn_id] = row["txn_id"]

    rebuild_lots(conn, account_id)

    for name, sql in RESULTS.items():
        found = conn.execute(text(sql), {"id": account_id}).mappings().all()
        assert {row["calc_version"] for row in found} <= {CALC_VERSION}
        actual = [
            {
                column: names[row[column]] if "txn_id" in column else as_text(row[column])
                for column in fifo.EXPECTED_COLUMNS[name].split(",")
            }
            for row in found
        ]
        assert fifo.by_key(name, actual) == fifo.by_key(name, expected[name])

    # What the database doesn't check: a lot's closures have its sign and security, and add up.
    sql = """
        SELECT l.qty_open - l.qty_remaining = coalesce(sum(c.qty), 0),
               coalesce(bool_and(sign(c.qty) = sign(l.qty_open)), true),
               coalesce(bool_and(t.security_id = l.security_id), true),
               coalesce(bool_and(c.close_date = t.trade_date AND c.premium_carried = 0), true)
        FROM lots l LEFT JOIN lot_closures c ON c.lot_id = l.id
        LEFT JOIN transactions t ON t.id = c.close_txn_id
        WHERE l.account_id = :id GROUP BY l.id
    """
    checks = conn.execute(text(sql), {"id": account_id}).all()
    assert len(checks) == len(expected["lots"])
    assert {tuple(row) for row in checks} == {(True, True, True, True)}


def test_running_it_twice_gives_the_same_rows(conn: Connection, a: Holder) -> None:
    sell(conn, a, qty=14)  # 4 more than the account holds
    rebuild_lots(conn, a.account_id)
    first = saved(conn, a.account_id)
    assert [len(rows) for rows in first.values()] == [1, 1, 1]

    rebuild_lots(conn, a.account_id)
    second = saved(conn, a.account_id)
    assert second["lots"] == first["lots"]  # The ids too
    assert {name: values(rows) for name, rows in second.items()} == {
        name: values(rows) for name, rows in first.items()
    }


def test_a_lot_that_still_exists_is_never_deleted(conn: Connection, a: Holder) -> None:
    """Other tables will point at lots, so putting one back with its old id isn't enough."""
    rebuild_lots(conn, a.account_id)
    [before] = saved(conn, a.account_id)["lots"]
    sell(conn, a)
    add(conn, a, seq=2)
    deleted = lots_deleted(conn)
    rebuild_lots(conn, a.account_id)
    assert lots_deleted(conn) - deleted == 0

    after = {row.open_txn_id: row for row in saved(conn, a.account_id)["lots"]}
    assert len(after) == 2
    changed = after[before.open_txn_id]
    assert (changed.id, changed.created_at) == (before.id, before.created_at)
    assert (before.qty_remaining, changed.qty_remaining) == (10, 6)


def test_a_split_without_the_quantity_before_it_is_flagged_and_its_lots_are_deleted(
    conn: Connection, a: Holder
) -> None:
    sell(conn, a)
    rebuild_lots(conn, a.account_id)
    split = {"type": "split", "price": None, "amount": Decimal(0), "fees": Decimal(0)}
    txn_id = add(conn, a, trade_date=date(2026, 3, 2), **split)
    deleted = lots_deleted(conn)
    rebuild_lots(conn, a.account_id)
    assert lots_deleted(conn) - deleted == 1

    rows = saved(conn, a.account_id)
    assert (rows["lots"], rows["lot_closures"]) == ([], [])
    [flag] = rows["lot_flags"]
    assert (flag.txn_id, flag.security_id) == (txn_id, a.security_id)
    assert (flag.reason, flag.row_type) == ("needs_review", "split")
    assert (flag.qty_unmatched, flag.proceeds_unmatched) == (None, None)  # Unknown, so not zero


def test_a_failure_keeps_the_old_rows(
    app_engine: Engine, a: Holder, broken: Callable[[], None]
) -> None:
    with app_engine.begin() as conn:
        set_current_user(conn, a.user_id)
        sell(conn, a, qty=14)
        rebuild_lots(conn, a.account_id)
        before = saved(conn, a.account_id)
    broken()
    with pytest.raises(DBAPIError, match="calc_version_positive"), app_engine.begin() as conn:
        set_current_user(conn, a.user_id)
        sell(conn, a, qty=1, seq=2)
        rebuild_lots(conn, a.account_id)
    with app_engine.begin() as conn:
        set_current_user(conn, a.user_id)
        assert saved(conn, a.account_id) == before


def test_two_rebuilds_take_turns(app_engine: Engine, owner_engine: Engine, a: Holder) -> None:
    def second() -> None:
        with app_engine.begin() as conn:
            set_current_user(conn, a.user_id)
            rebuild_lots(conn, a.account_id)

    waiting = text("""SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock'
                      AND datname = current_database() AND query LIKE '%FOR NO KEY UPDATE%'""")
    with ThreadPoolExecutor(1) as pool:
        with app_engine.begin() as conn:
            set_current_user(conn, a.user_id)
            rebuild_lots(conn, a.account_id)
            sell(conn, a)  # Not committed, so the second rebuild would miss it if it didn't wait
            other = pool.submit(second)
            deadline = monotonic() + 10
            with app_engine.connect() as watcher:
                watcher = watcher.execution_options(isolation_level="AUTOCOMMIT")
                while not watcher.execute(waiting).scalar_one():
                    assert not other.done(), "the second rebuild didn't wait"
                    assert monotonic() < deadline
                    sleep(0.02)
        other.result(timeout=10)

    with app_engine.begin() as conn:
        set_current_user(conn, a.user_id)
        rows = saved(conn, a.account_id)
    assert [len(rows[table]) for table in TABLES] == [1, 1, 0]
    assert rows["lots"][0].qty_remaining == 6


def test_only_the_accounts_own_rows_are_used(conn: Connection, a: Holder) -> None:
    """Both accounts have the same security, dates and seq; row-level security shows both."""
    other = create_account(conn, a.user_id)
    elsewhere = {"account_id": other, "import_batch_id": None}
    add(conn, a, qty=Decimal(3), **elsewhere)
    sell(conn, a, qty=2, **elsewhere)
    rebuild_lots(conn, other)
    before = saved(conn, other)
    assert [row.qty_remaining for row in before["lots"]] == [1]

    rebuild_lots(conn, a.account_id)
    mine = saved(conn, a.account_id)
    assert [(row.qty_open, row.qty_remaining) for row in mine["lots"]] == [(10, 10)]
    assert (mine["lot_closures"], mine["lot_flags"]) == ([], [])
    assert saved(conn, other) == before


def test_another_users_account_cannot_be_rebuilt(
    conn: Connection, a_and_b: tuple[Holder, Holder]
) -> None:
    a, b = a_and_b
    set_current_user(conn, b.user_id)
    sell(conn, b, qty=14)
    rebuild_lots(conn, b.account_id)
    before = saved(conn, b.account_id)

    set_current_user(conn, a.user_id)
    rebuild_lots(conn, a.account_id)
    with pytest.raises(LookupError):
        rebuild_lots(conn, b.account_id)

    set_current_user(conn, b.user_id)
    assert saved(conn, b.account_id) == before


def undo(conn: Connection, holder: Holder, batch_id: UUID) -> None:
    """What #51 will do, in the caller's transaction."""
    lock_account(conn, holder.account_id)
    delete = text("DELETE FROM transactions WHERE import_batch_id = :id")
    conn.execute(delete, {"id": batch_id})
    rebuild_lots(conn, holder.account_id)


def test_undoing_an_import_rebuilds_the_lots(conn: Connection, a: Holder) -> None:
    second = insert(conn, "import_batches", a.batch())
    sell(conn, a, import_batch_id=second)
    add(conn, a, seq=2, import_batch_id=second)
    rebuild_lots(conn, a.account_id)
    assert len(saved(conn, a.account_id)["lots"]) == 2

    undo(conn, a, second)
    rows = saved(conn, a.account_id)
    assert [(row.qty_remaining, row.cost_remaining) for row in rows["lots"]] == [(10, 256)]
    assert (rows["lot_closures"], rows["lot_flags"]) == ([], [])

    undo(conn, a, a.batch_id)
    assert saved(conn, a.account_id) == {table: [] for table in TABLES}


def test_an_undo_whose_rebuild_fails_changes_nothing(
    app_engine: Engine, a: Holder, broken: Callable[[], None]
) -> None:
    imported = text("SELECT id FROM transactions ORDER BY id")
    with app_engine.begin() as conn:
        set_current_user(conn, a.user_id)
        second = insert(conn, "import_batches", a.batch())
        sell(conn, a, import_batch_id=second)
        rebuild_lots(conn, a.account_id)
        before = saved(conn, a.account_id), conn.execute(imported).all()
    broken()
    with pytest.raises(DBAPIError, match="calc_version_positive"), app_engine.begin() as conn:
        set_current_user(conn, a.user_id)
        undo(conn, a, second)
    with app_engine.begin() as conn:
        set_current_user(conn, a.user_id)
        assert (saved(conn, a.account_id), conn.execute(imported).all()) == before


def test_other_lot_methods_are_refused(conn: Connection, a: Holder) -> None:
    rebuild_lots(conn, a.account_id)
    before = saved(conn, a.account_id)
    conn.execute(text("UPDATE accounts SET lot_method = 'LIFO'"))
    with pytest.raises(ValueError, match="LIFO"):
        rebuild_lots(conn, a.account_id)
    assert saved(conn, a.account_id) == before
