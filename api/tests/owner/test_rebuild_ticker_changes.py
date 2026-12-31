"""A rebuild applies the ticker changes that the user confirmed (#269, ADR-0015)."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from functools import partial
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import Connection, Engine, text

from analytics.lots import CALC_VERSION
from api.db.session import set_current_user
from api.lots import rebuild
from api.lots.rebuild import lock_account, rebuild_lots
from api.tests.owner.holders import Holder, create_account, insert
from api.tests.owner.test_log_pnl_changes import assert_saved, load, logged
from api.tests.owner.test_rebuild_lots import add, saved, values
from api.tests.owner.test_ticker_changes import DAY, confirm_row, new_id
from tests.golden import changed_rules
from tests.golden import test_lots_changes as changed
from tests.golden import test_lots_renames as renames
from tests.golden import test_lots_splits as splits
from tests.golden import test_lots_stored as stored

pytestmark = pytest.mark.owner
__all__ = ["new_id"]  # A fixture

UNCHANGED = [
    *((stored.FIXTURES, case) for case in stored.CASES),
    *((splits.FIXTURES, case) for case in splits.CASES),
    *((changed.FIXTURES, case) for case in changed_rules.CASES),
    *((renames.FIXTURES, case) for case in renames.CASES),
]


@pytest.mark.parametrize("case", renames.CASES)
def test_golden_cases_are_saved_exactly(
    conn: Connection, owner_engine: Engine, a: Holder, case: str
) -> None:
    changes = renames.read_changes(case)
    account_id, ids = load(conn, owner_engine, a, case, renames.FIXTURES, changes)
    assert_saved(conn, account_id, ids, case, renames.FIXTURES, renames.EXPECTED_COLUMNS)


@pytest.mark.parametrize(("folder", "case"), UNCHANGED, ids=[case for _, case in UNCHANGED])
def test_without_a_change_only_the_version_is_new(
    conn: Connection,
    owner_engine: Engine,
    a: Holder,
    monkeypatch: pytest.MonkeyPatch,
    folder: Path,
    case: str,
) -> None:
    with monkeypatch.context() as older:
        older.setattr(rebuild, "CALC_VERSION", 2)
        account_id, _ = load(conn, owner_engine, a, case, folder)
    before = saved(conn, account_id)
    lock_account(conn, account_id)
    for table, rows in saved(conn, account_id).items():
        assert {row.calc_version for row in before[table]} <= {2}
        updated = [row | {"calc_version": CALC_VERSION} for row in values(before[table])]
        assert sorted(map(str, values(rows))) == sorted(map(str, updated)), table
    assert logged(conn, account_id) == []


def tickers(conn: Connection, account_id: UUID) -> set[UUID]:
    return {row.security_id for row in saved(conn, account_id)["lots"]}


def confirm(conn: Connection, holder: Holder, new_id: UUID, day: date = DAY) -> UUID:
    keys = {"user_id": holder.user_id, "old_security_id": holder.security_id}
    return insert(conn, "ticker_changes", keys | {"new_security_id": new_id, "first_day": day})


def test_the_users_word_is_read_with_its_own_change(
    conn: Connection, owner_engine: Engine, a: Holder, new_id: UUID
) -> None:
    """The old ticker was given up twice, and the user confirmed the row for one change only."""
    with owner_engine.begin() as owner:
        stock = {"name": "S", "asset_type": "stock", "multiplier": 1}
        second_id = insert(owner, "securities", stock)
    first = confirm(conn, a, new_id)
    confirm(conn, a, second_id, date(2026, 3, 2))
    paid = {"type": "return_of_capital", "trade_date": date(2026, 4, 1), "qty": None}
    txn_id = add(conn, a, **paid, amount=Decimal(5), price=None)
    confirm_row(conn, a, first, txn_id=txn_id)
    rebuild_lots(conn, a.account_id)
    flags = {(row.security_id, row.reason) for row in saved(conn, a.account_id)["lot_flags"]}
    assert flags == {(a.security_id, "unsupported_type"), (second_id, "ticker_change")}
    assert tickers(conn, a.account_id) == {new_id}


def test_a_change_is_for_all_accounts_of_its_user_and_for_nobody_else(
    conn: Connection, a_and_b: tuple[Holder, Holder], new_id: UUID
) -> None:
    a, b = a_and_b
    second = create_account(conn, a.user_id)
    add(conn, a, account_id=second, import_batch_id=None)
    confirm(conn, a, new_id)
    for account_id in (a.account_id, second):
        rebuild_lots(conn, account_id)
        assert tickers(conn, account_id) == {new_id}
    set_current_user(conn, b.user_id)
    rebuild_lots(conn, b.account_id)
    assert tickers(conn, b.account_id) == {a.security_id}  # Both hold the same stock


@pytest.mark.parametrize("undo", [False, True], ids=["added", "deleted"])
@pytest.mark.parametrize("rebuild_first", [False, True])
def test_the_lots_always_end_up_with_the_changes_that_are_saved(
    app_engine: Engine, a: Holder, new_id: UUID, undo: bool, rebuild_first: bool
) -> None:
    """A rebuild and a change to the user's ticker changes at the same moment. Whichever locks the
    account first, the other one waits for it and reads what it saved."""

    only_rebuild = partial(rebuild_lots, account_id=a.account_id)

    def change(conn: Connection) -> None:
        lock_account(conn, a.account_id)
        if undo:
            conn.execute(text("DELETE FROM ticker_changes"))
        else:
            confirm(conn, a, new_id)
        rebuild_lots(conn, a.account_id)

    def second(step: Callable[[Connection], object]) -> None:
        with app_engine.begin() as conn:
            set_current_user(conn, a.user_id)
            step(conn)

    if undo:
        second(lambda conn: confirm(conn, a, new_id))
    second(only_rebuild)
    steps: list[Callable[[Connection], None]] = [only_rebuild, change]
    steps = steps if rebuild_first else steps[::-1]
    with ThreadPoolExecutor(1) as pool:
        with app_engine.begin() as conn:
            set_current_user(conn, a.user_id)
            assert tickers(conn, a.account_id) == {new_id if undo else a.security_id}
            steps[0](conn)
            other = pool.submit(second, steps[1])
            with pytest.raises(TimeoutError):
                other.result(timeout=0.5)
        other.result(timeout=10)
    with app_engine.begin() as conn:
        set_current_user(conn, a.user_id)
        assert tickers(conn, a.account_id) == {a.security_id if undo else new_id}
        assert logged(conn, a.account_id) == []
