"""New lot rules log each realized P&L they change, in the rebuild's own transaction (#202)."""

from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Connection, Engine, text

from analytics.lots import CALC_VERSION, TickerChange
from analytics.money import Qty
from api.audit import Entry, record
from api.db.session import set_current_user
from api.lots import rebuild
from api.lots.rebuild import NewerRulesError, lock_account, rebuild_lots
from api.lots.stored import LotRows, StoredTransaction, build_lots
from api.tests.owner.holders import Holder, create_account, insert
from api.tests.owner.test_rebuild_lots import RESULTS, add, saved, sell
from api.tests.owner.test_ticker_changes import confirm_row
from tests.golden import test_lots_changes as golden
from tests.golden import test_lots_options as options
from tests.golden import test_lots_splits as splits
from tests.golden import test_lots_stored as stored
from tests.golden.changed_rules import CASES, Rule, last_first, withhold_options, withhold_splits

pytestmark = pytest.mark.owner

type Ids = dict[str, UUID]
type Log = list[dict[str, Any]]
type UseRules = Callable[[int, Rule], None]


@pytest.fixture
def use_rules(monkeypatch: pytest.MonkeyPatch) -> UseRules:
    def use(version: int, rule: Rule) -> None:
        monkeypatch.setattr(rebuild, "CALC_VERSION", version)
        # No ticker changed here, so a made-up rule needs to know nothing about it
        monkeypatch.setattr(rebuild, "build_lots", lambda rows, changes: rule(rows))

    return use


@pytest.fixture(autouse=True)
def start_at_version_1(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rebuild, "CALC_VERSION", 1)


def load(
    conn: Connection,
    owner_engine: Engine,
    holder: Holder,
    case: str,
    folder: Path = golden.FIXTURES,
    changes: Iterable[TickerChange] = (),
) -> tuple[UUID, Ids]:
    """A new account with the case's transactions and the lots of the rules in use, and the ids of
    its transactions and securities by name."""
    account_id = create_account(conn, holder.user_id)
    ids: Ids = {}

    def security(name: str | None, asset_type: str | None, **option: object) -> UUID | None:
        if name is not None and name not in ids:
            values = {"name": "T", "asset_type": asset_type, "multiplier": 100 if option else 1}
            with owner_engine.begin() as owner:
                ids[name] = insert(owner, "securities", values | option)
        return None if name is None else ids[name]

    for row in stored.read_transactions(case, folder):
        option: dict[str, object] = {}
        if row.underlying_id:
            option = {"underlying_id": security(row.underlying_id, row.underlying_type)}
            option |= {"occ_symbol": str(uuid4()), "expiry": row.expiry or date(2027, 1, 15)}
            option |= {"strike": 9}
            option |= {"option_right": row.option_right or "P"}
        security_id = security(row.security_id, row.asset_type, **option)
        columns = ("trade_date", "seq", "type", "qty", "qty_before", "amount", "accrued_interest")
        values = {name: value for name, value in asdict(row).items() if name in columns}
        keys = {"account_id": account_id, "security_id": security_id}
        # The database allows a sale to cost money only if its fees say so
        fees = max(-row.amount, Decimal(0)) if row.type == "sell_to_open" else Decimal(0)
        unset = {"import_batch_id": None, "price": None, "fees": fees}
        ids[row.txn_id] = add(conn, holder, **values | keys | unset)
    for change in changes:
        tickers = {
            name: security(getattr(change, name), "stock")
            for name in ("old_security_id", "new_security_id")
        }
        user = {"user_id": holder.user_id, "first_day": change.first_day}
        change_id = insert(conn, "ticker_changes", user | tickers)
        for name in change.other_company:
            confirm_row(conn, holder, change_id, account_id=account_id, txn_id=ids[name])
    rebuild_lots(conn, account_id)
    return account_id, ids


def assert_saved(
    conn: Connection,
    account_id: UUID,
    ids: Ids,
    case: str,
    folder: Path,
    expected_columns: dict[str, str] = stored.EXPECTED_COLUMNS,
) -> None:
    names = {id: name for name, id in ids.items()}
    golden_rows = stored.read_expected(case, folder, expected_columns)
    for name, sql in RESULTS.items():
        found = conn.execute(text(sql), {"id": account_id}).mappings().all()
        assert {row["calc_version"] for row in found} <= {CALC_VERSION}
        columns = expected_columns[name].split(",")
        actual = [
            {each: splits.as_text(names.get(x[each], x[each])) for each in columns} for x in found
        ]
        assert stored.in_order(actual) == stored.in_order(golden_rows[name]), name


def expected(case: str, ids: Ids, old: int = 1, new: int = 2) -> Log:
    """The entries of a golden case. Going back to the old rules swaps the two amounts."""
    rows = golden.read_log(case)
    if old > 1:
        rows = [row | {"before": row["after"], "after": row["before"]} for row in rows]
    return entries(rows, ids, old, new)


def entries(rows: list[dict[str, str]], ids: Ids, old: int, new: int) -> Log:

    def side(row: dict[str, str], amount: str, other: str, versions: tuple[int, int]) -> object:
        if amount == "none":
            return None
        values = {
            "open_txn_id": str(ids[row["open_txn_id"]]),
            "close_txn_id": str(ids[row["close_txn_id"]]),
            "close_date": row["close_date"],
            "security_id": str(ids[row["security_id"]]),
            "realized_pnl": None if amount == "unknown" else amount,
            "currency": "USD",
            "calc_version": versions[0],
        }
        return values | ({"other_calc_version": versions[1]} if other == "none" else {})

    log = []
    for row in rows:
        was, now = row["before"], row["after"]
        before, after = side(row, was, now, (old, new)), side(row, now, was, (new, old))
        log.append({"before": before, "after": after})
    return in_order(log)


def logged(conn: Connection, account_id: UUID) -> Log:
    sql = """SELECT action, entity, before, after FROM audit_log WHERE entity_id = :id"""
    rows = conn.execute(text(sql), {"id": account_id}).mappings().all()
    assert {(row["action"], row["entity"]) for row in rows} <= {
        ("realized_pnl_recalculated", "account")
    }
    return in_order([{"before": row["before"], "after": row["after"]} for row in rows])


def in_order(log: Iterable[dict[str, Any]]) -> Log:
    return sorted(log, key=lambda entry: str(sorted((entry["before"] or entry["after"]).items())))


@pytest.mark.parametrize("case", CASES)
def test_golden_changes_are_logged_there_and_back(
    conn: Connection, owner_engine: Engine, a: Holder, case: str, use_rules: UseRules
) -> None:
    account_id, ids = load(conn, owner_engine, a, case)
    assert logged(conn, account_id) == []
    use_rules(2, CASES[case])
    rebuild_lots(conn, account_id)
    there = expected(case, ids)
    assert logged(conn, account_id) == there
    rebuild_lots(conn, account_id)  # The same version again
    assert logged(conn, account_id) == there

    use_rules(3, build_lots)
    rebuild_lots(conn, account_id)
    back = expected(case, ids, old=2, new=3)
    assert logged(conn, account_id) == in_order(there + back)


@pytest.mark.parametrize("case", [*splits.CASES, "L03", *options.CASES, "C06"])
def test_the_real_rules_build_what_older_ones_withheld_and_log_each_closure_once(
    conn: Connection, owner_engine: Engine, a: Holder, case: str, use_rules: UseRules
) -> None:
    """Every closure of these cases needs a split, which version 1 withheld, or an option, which
    version 3 did. Version 4 still did in OP19 to OP21. L03's split has no quantity before
    it, as if saved before the column existed."""
    folders = {"L": stored.FIXTURES, "P": splits.FIXTURES, "O": options.FIXTURES}
    folder = folders.get(case[0], golden.FIXTURES)
    version, rule = (3, withhold_options) if case[0] in "OC" else (1, withhold_splits)
    if case in ("OP19", "OP20", "OP21"):
        version = 4
    use_rules(version, rule)
    account_id, ids = load(conn, owner_engine, a, case, folder)
    assert saved(conn, account_id)["lot_closures"] == []
    use_rules(CALC_VERSION, build_lots)
    lock_account(conn, account_id)

    assert_saved(conn, account_id, ids, case, folder)
    security = {row.txn_id: row.security_id or "" for row in stored.read_transactions(case, folder)}
    appeared = [
        row
        | {"security_id": security[row["open_txn_id"]]}
        | {"before": "none", "after": row["realized_pnl"]}
        for row in stored.read_expected(case, folder)["closures"]
    ]
    log = entries(appeared, ids, old=version, new=CALC_VERSION)
    assert logged(conn, account_id) == log
    rebuild_lots(conn, account_id)
    assert logged(conn, account_id) == log


def test_an_import_logs_only_what_the_rules_changed(
    conn: Connection, owner_engine: Engine, a: Holder, use_rules: UseRules
) -> None:
    account_id, ids = load(conn, owner_engine, a, "C01")
    use_rules(2, last_first)
    lock_account(conn, account_id)
    early = {"trade_date": date(2025, 2, 1), "import_batch_id": None}  # Moves every later closure
    sale = sell(conn, a, qty=5, account_id=account_id, security_id=ids["AAA"], **early)
    rebuild_lots(conn, account_id)
    assert sale in {row.close_txn_id for row in saved(conn, account_id)["lot_closures"]}
    assert logged(conn, account_id) == expected("C01", ids)


def test_an_undo_logs_only_what_the_rules_changed(
    conn: Connection, owner_engine: Engine, a: Holder, use_rules: UseRules
) -> None:
    account_id, ids = load(conn, owner_engine, a, "C01")
    use_rules(2, last_first)
    lock_account(conn, account_id)
    conn.execute(text("DELETE FROM transactions WHERE id = :id"), {"id": ids["t4"]})
    rebuild_lots(conn, account_id)
    assert ids["t4"] not in {row.close_txn_id for row in saved(conn, account_id)["lot_closures"]}
    assert logged(conn, account_id) == expected("C01", ids)


def test_locking_an_account_that_is_up_to_date_changes_nothing(
    conn: Connection, owner_engine: Engine, a: Holder
) -> None:
    account_id, _ = load(conn, owner_engine, a, "C01")
    before = saved(conn, account_id)
    lock_account(conn, account_id)
    assert saved(conn, account_id) == before  # The ids too
    assert logged(conn, account_id) == []


@pytest.mark.parametrize("step", ["saving", "logging", "importing"])
def test_a_failure_logs_nothing_and_keeps_the_old_rows(
    app_engine: Engine,
    owner_engine: Engine,
    a: Holder,
    use_rules: UseRules,
    monkeypatch: pytest.MonkeyPatch,
    step: str,
) -> None:
    def refused(transactions: Iterable[StoredTransaction]) -> LotRows:
        rows = last_first(transactions)
        return replace(rows, closures=[replace(x, qty=Qty(x.qty * 0)) for x in rows.closures])

    def record_and_fail(conn: Connection, user_id: UUID, *entries: Entry) -> None:
        record(conn, user_id, *entries)
        assert logged(conn, account_id) == expected("C01", ids)
        raise RuntimeError("logging")

    def state(conn: Connection) -> object:
        set_current_user(conn, a.user_id)
        transactions = conn.execute(text("SELECT id FROM transactions ORDER BY id")).all()
        return saved(conn, account_id), transactions, logged(conn, account_id)

    with app_engine.begin() as conn:
        set_current_user(conn, a.user_id)
        account_id, ids = load(conn, owner_engine, a, "C01")
        before = state(conn)
    use_rules(2, refused if step == "saving" else last_first)
    if step == "logging":
        monkeypatch.setattr(rebuild, "record", record_and_fail)
    message = "qty_not_zero" if step == "saving" else step
    with pytest.raises(Exception, match=message), app_engine.begin() as conn:
        set_current_user(conn, a.user_id)
        lock_account(conn, account_id)
        assert logged(conn, account_id) == expected("C01", ids)
        sell(conn, a, account_id=account_id, import_batch_id=None)
        raise RuntimeError("importing")
    with app_engine.begin() as conn:
        assert state(conn) == before


def test_two_rebuilds_at_once_log_once(
    app_engine: Engine, owner_engine: Engine, a: Holder, use_rules: UseRules
) -> None:
    def second() -> None:
        with app_engine.begin() as conn:
            set_current_user(conn, a.user_id)
            rebuild_lots(conn, account_id)

    with app_engine.begin() as conn:
        set_current_user(conn, a.user_id)
        account_id, ids = load(conn, owner_engine, a, "C01")
    use_rules(2, last_first)
    with ThreadPoolExecutor(1) as pool:
        with app_engine.begin() as conn:
            set_current_user(conn, a.user_id)
            rebuild_lots(conn, account_id)
            other = pool.submit(second)
            with pytest.raises(TimeoutError):  # It waits for this transaction to end
                other.result(timeout=0.5)
        other.result(timeout=10)
    with app_engine.begin() as conn:
        set_current_user(conn, a.user_id)
        assert logged(conn, account_id) == expected("C01", ids)


def test_only_the_rebuilt_account_and_its_user_see_the_log(
    conn: Connection, owner_engine: Engine, a_and_b: tuple[Holder, Holder], use_rules: UseRules
) -> None:
    a, b = a_and_b
    sell(conn, a)
    rebuild_lots(conn, a.account_id)
    other = saved(conn, a.account_id)
    account_id, ids = load(conn, owner_engine, a, "C01")
    use_rules(2, last_first)
    rebuild_lots(conn, account_id)
    assert logged(conn, account_id) == expected("C01", ids)
    assert (saved(conn, a.account_id), logged(conn, a.account_id)) == (other, [])

    set_current_user(conn, b.user_id)
    assert logged(conn, account_id) == []


@pytest.mark.parametrize("change", [lock_account, rebuild_lots])
@pytest.mark.parametrize("newer", ["lots", "lot_closures", "lot_flags", "all"])
def test_older_rules_never_replace_newer_rows(
    conn: Connection,
    a: Holder,
    use_rules: UseRules,
    change: Callable[[Connection, UUID], object],
    newer: str,
) -> None:
    """In one table the rows are newer than the code's version 2, and in the others older."""
    sell(conn, a, qty=14)  # A closure, and a flag for the 4 that weren't held
    rebuild_lots(conn, a.account_id)
    tables = ["lots", "lot_closures", "lot_flags"] if newer == "all" else [newer]
    for table in tables:
        updated = conn.execute(text(f"UPDATE {table} SET calc_version = 3"))
        assert updated.rowcount == 1
    before = saved(conn, a.account_id)
    use_rules(2, last_first)
    with pytest.raises(NewerRulesError) as error:
        change(conn, a.account_id)
    assert str(error.value) == "the saved lots have rules version 3; this code has only 2"
    assert saved(conn, a.account_id) == before
    assert logged(conn, a.account_id) == []


def test_old_rows_of_an_unsupported_lot_method_stay(
    conn: Connection, owner_engine: Engine, a: Holder, use_rules: UseRules
) -> None:
    """The old rows can't be compared, so an import must not go on and change the transactions."""
    account_id, _ = load(conn, owner_engine, a, "C01")
    before = saved(conn, account_id)
    conn.execute(text("UPDATE accounts SET lot_method = 'LIFO'"))
    lock_account(conn, account_id)  # Nothing to update yet
    use_rules(2, last_first)
    with pytest.raises(ValueError, match="LIFO"):
        lock_account(conn, account_id)
    assert (saved(conn, account_id), logged(conn, account_id)) == (before, [])
