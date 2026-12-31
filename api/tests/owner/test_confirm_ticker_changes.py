"""Confirming and undoing a ticker change, with the lots of the affected accounts (#285)."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta, tzinfo
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Connection, Engine, text

from api.db.session import set_current_user
from api.lots import ticker_changes
from api.lots.rebuild import rebuild_lots
from api.lots.ticker_changes import Change, RefusedError, confirm, undo
from api.tests.owner.holders import Holder, create_account, insert
from api.tests.owner.test_log_pnl_changes import Ids, assert_saved, load
from api.tests.owner.test_rebuild_lots import add, saved, sell
from api.tests.owner.test_rebuild_ticker_changes import tickers
from api.tests.owner.test_ticker_changes import DAY, new_id
from tests.golden import test_lots_renames as renames

pytestmark = pytest.mark.owner
__all__ = ["new_id"]  # A fixture

# The rows under an old ticker from the first day on, which may be another company's
LEFT_BEHIND: dict[str, set[str]] = {
    **{"T01": set(), "T02": set(), "T03": set(), "T05": set(), "T10": set(), "T19": set()},
    **{"T04": {"t5"}, "T12": {"t2", "t3"}, "T14": {"t2"}, "T15": {"t2", "t3"}},
}
REFUSED = {
    **{"T06": {"t1"}, "T07": {"t2"}, "T08": {"t1"}, "T09": {"t3"}, "T11": {"t3"}, "T13": {"t1"}},
    **{"T16": {"t4"}, "T17": {"t3"}, "T18": {"t4"}},
}


def read(owner_engine: Engine, case: str, ids: Ids) -> list[Change]:
    """The case's changes. A ticker without transactions has no security yet."""
    changes = []
    for change in renames.read_changes(case):
        for name in (change.old_security_id, change.new_security_id):
            if name not in ids:
                ids[name] = security(owner_engine)
        old, new = ids[change.old_security_id], ids[change.new_security_id]
        changes.append(Change(old, new, change.first_day))
    return changes


def security(owner_engine: Engine, **values: object) -> UUID:
    with owner_engine.begin() as owner:
        stock: dict[str, object] = {"name": "T", "asset_type": "stock", "multiplier": 1}
        return insert(owner, "securities", stock | values)


SALE = {"type": "sell_to_open", "qty": Decimal(-1), "amount": Decimal(150), "price": None}


def put(owner_engine: Engine, stock: UUID) -> UUID:
    option = {"underlying_id": stock, "strike": 9, "expiry": date(2027, 1, 15), "multiplier": 100}
    option |= {"occ_symbol": str(uuid4()), "option_right": "P"}
    return security(owner_engine, asset_type="option", **option)


def state(conn: Connection, account_id: UUID) -> object:
    changes = conn.execute(text("SELECT * FROM ticker_changes ORDER BY id")).all()
    return saved(conn, account_id), changes, audited(conn)


def audited(conn: Connection) -> list[tuple[object, ...]]:
    sql = "SELECT action, entity, entity_id, before, after FROM audit_log ORDER BY at"
    return [tuple(row) for row in conn.execute(text(sql))]


@pytest.mark.parametrize("case", LEFT_BEHIND)
def test_golden_cases_are_confirmed(
    conn: Connection, owner_engine: Engine, a: Holder, case: str
) -> None:
    account_id, ids = load(conn, owner_engine, a, case, renames.FIXTURES)
    confirmed = confirm(conn, a.user_id, read(owner_engine, case, ids))
    assert_saved(conn, account_id, ids, case, renames.FIXTURES, renames.EXPECTED_COLUMNS)
    assert set(confirmed.left_behind) == {ids[name] for name in LEFT_BEHIND[case]}


@pytest.mark.parametrize(
    ("case", "part"),
    [*((case, slice(None)) for case in REFUSED), ("T04", slice(1)), ("T04", slice(1, 2))],
)
def test_a_change_that_causes_a_new_flag_is_refused(
    conn: Connection, owner_engine: Engine, a: Holder, case: str, part: slice
) -> None:
    account_id, ids = load(conn, owner_engine, a, case, renames.FIXTURES)
    changes = read(owner_engine, case, ids)[part]
    before = state(conn, account_id)
    with pytest.raises(RefusedError) as error:
        confirm(conn, a.user_id, changes)
    assert error.value.txn_ids
    if case in REFUSED:
        assert set(error.value.txn_ids) == {ids[name] for name in REFUSED[case]}
    assert state(conn, account_id) == before  # Without a rollback by the caller


@pytest.mark.parametrize("side", ["old", "new"])
@pytest.mark.parametrize("kind", ["option", "bond", "index", None])
def test_only_two_different_shares_can_be_joined(
    conn: Connection, owner_engine: Engine, a: Holder, side: str, kind: str | None
) -> None:
    other = uuid4() if kind is None else a.security_id  # None: there is no such security
    if kind == "option":
        other = put(owner_engine, a.security_id)
    elif kind:
        other = security(owner_engine, asset_type=kind)
    pair = (other, a.security_id) if side == "old" else (a.security_id, other)
    for old, new in (pair, (a.security_id, a.security_id)):
        with pytest.raises(RefusedError, match="stock, ETF or fund"):
            confirm(conn, a.user_id, [Change(old, new, DAY)])


def test_a_change_can_be_confirmed_from_its_first_day_in_new_york(
    conn: Connection, a: Holder, new_id: UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    midnight = datetime(DAY.year, DAY.month, DAY.day, 5, tzinfo=UTC)  # In New York, in winter

    class Clock(datetime):
        @classmethod
        def now(cls, tz: tzinfo | None = None) -> datetime:  # type: ignore[override]
            return moment.astimezone(tz)

    monkeypatch.setattr(ticker_changes, "datetime", Clock)
    moment = midnight - timedelta(seconds=1)
    with pytest.raises(RefusedError, match="first day"):
        confirm(conn, a.user_id, [Change(a.security_id, new_id, DAY)])
    moment = midnight
    confirm(conn, a.user_id, [Change(a.security_id, new_id, DAY)])


def test_a_change_that_contradicts_a_saved_one_is_refused(
    conn: Connection, owner_engine: Engine, a: Holder, new_id: UUID
) -> None:
    confirm(conn, a.user_id, [Change(a.security_id, new_id, DAY)])
    before = state(conn, a.account_id)
    other = security(owner_engine)
    for change in (Change(a.security_id, other, DAY), Change(other, new_id, DAY)):
        with pytest.raises(RefusedError, match="on that day"):
            confirm(conn, a.user_id, [change])
    assert state(conn, a.account_id) == before


def test_only_a_larger_oversell_is_a_new_flag(conn: Connection, a: Holder, new_id: UUID) -> None:
    """14 of 10 are sold. From that day on under the new ticker, the sale finds none of the 10."""
    sell(conn, a, qty=14, trade_date=DAY)
    rebuild_lots(conn, a.account_id)
    with pytest.raises(RefusedError):
        confirm(conn, a.user_id, [Change(a.security_id, new_id, DAY)])
    confirm(conn, a.user_id, [Change(a.security_id, new_id, DAY + timedelta(days=1))])
    [flag] = saved(conn, a.account_id)["lot_flags"]
    assert (flag.security_id, flag.qty_unmatched) == (new_id, 4)


def test_a_ticker_that_other_shares_take_over_that_day_leaves_nothing_behind(
    conn: Connection, owner_engine: Engine, a: Holder, new_id: UUID
) -> None:
    first = security(owner_engine)
    add(conn, a, security_id=first, seq=2)
    sell(conn, a, trade_date=DAY + timedelta(days=9))  # Of the shares that were called `first`
    changes = [Change(a.security_id, new_id, DAY), Change(first, a.security_id, DAY)]
    assert confirm(conn, a.user_id, changes).left_behind == []


def test_an_old_ticker_that_comes_back_leaves_nothing_behind(
    conn: Connection, a: Holder, new_id: UUID
) -> None:
    back = DAY + timedelta(days=30)
    late, own = (add(conn, a, seq=2, trade_date=day) for day in (DAY, back))
    changes = [Change(a.security_id, new_id, DAY), Change(new_id, a.security_id, back)]
    with pytest.raises(RefusedError) as error:  # `late` was another company's
        confirm(conn, a.user_id, changes)
    assert error.value.txn_ids == [late]
    conn.execute(text("DELETE FROM transactions WHERE id = :id"), {"id": late})
    assert confirm(conn, a.user_id, changes).left_behind == []
    assert own in {row.open_txn_id for row in saved(conn, a.account_id)["lots"]}


def test_a_second_flag_of_the_same_kind_is_new(
    conn: Connection, owner_engine: Engine, a: Holder, new_id: UUID
) -> None:
    """A payment imported after the first change is flagged for it, and doesn't fit another one."""
    confirm(conn, a.user_id, [Change(a.security_id, new_id, DAY)])
    late = {"type": "return_of_capital", "trade_date": DAY + timedelta(days=60), "qty": None}
    paid = add(conn, a, **late, price=None)
    rebuild_lots(conn, a.account_id)
    again = Change(a.security_id, security(owner_engine), DAY + timedelta(days=30))
    with pytest.raises(RefusedError) as error:
        confirm(conn, a.user_id, [again])
    assert error.value.txn_ids == [paid]


def test_a_row_that_is_flagged_already_can_refuse_another_change(
    conn: Connection, owner_engine: Engine, a: Holder, new_id: UUID
) -> None:
    """An old purchase under the new ticker, imported after the first change, fits neither."""
    confirm(conn, a.user_id, [Change(security(owner_engine), new_id, DAY)])
    early = add(conn, a, security_id=new_id, seq=2)
    rebuild_lots(conn, a.account_id)
    before = state(conn, a.account_id)
    with pytest.raises(RefusedError) as error:
        confirm(conn, a.user_id, [Change(a.security_id, new_id, DAY + timedelta(days=30))])
    assert error.value.txn_ids == [early]
    assert state(conn, a.account_id) == before
    # It has nothing to do with a change that fits
    confirm(conn, a.user_id, [Change(new_id, security(owner_engine), DAY + timedelta(days=30))])


def test_a_flag_about_another_change_is_new_even_if_an_old_one_goes(
    conn: Connection, owner_engine: Engine, a: Holder, new_id: UUID
) -> None:
    """`paid` contradicts the first change. The next two free it from that, but it is left behind
    by one of them."""
    confirm(conn, a.user_id, [Change(security(owner_engine), new_id, date(2026, 5, 1))])
    add(conn, a, security_id=new_id, seq=2)
    late = {"type": "return_of_capital", "trade_date": date(2026, 3, 20), "qty": None}
    paid = add(conn, a, security_id=new_id, **late, price=None)
    rebuild_lots(conn, a.account_id)
    changes = [
        Change(new_id, security(owner_engine), date(2026, 3, 1)),
        Change(new_id, security(owner_engine), date(2026, 4, 1)),
    ]
    with pytest.raises(RefusedError) as error:
        confirm(conn, a.user_id, changes)
    assert error.value.txn_ids == [paid]


@pytest.mark.parametrize("written", [False, True])
def test_a_split_that_no_longer_fits_refuses_the_change(
    conn: Connection, owner_engine: Engine, a: Holder, new_id: UUID, written: bool
) -> None:
    """The broker split the 10 new shares only, so the older 10 aren't the same holding. The flag of
    an option that was open then is on the same row, and must not hide this."""
    add(conn, a, security_id=new_id, trade_date=DAY, seq=1)
    if written:
        add(conn, a, security_id=put(owner_engine, new_id), trade_date=DAY, seq=2, **SALE)
    split = {"type": "split", "qty_before": Decimal(10), "price": None, "amount": Decimal(0)}
    day = DAY + timedelta(days=1)
    txn_id = add(conn, a, security_id=new_id, trade_date=day, fees=Decimal(0), **split)
    rebuild_lots(conn, a.account_id)
    assert len(saved(conn, a.account_id)["lot_flags"]) == written
    with pytest.raises(RefusedError) as error:
        confirm(conn, a.user_id, [Change(a.security_id, new_id, DAY)])
    assert error.value.txn_ids == [txn_id]


def test_a_change_that_withholds_an_option_on_another_stock_is_refused(
    conn: Connection, owner_engine: Engine, a: Holder, new_id: UUID
) -> None:
    """In a merger, an open put on the first ticker can have become the one on the other stock."""
    other, day = security(owner_engine), DAY + timedelta(days=1)
    add(conn, a, security_id=put(owner_engine, a.security_id), seq=4, **SALE)
    merger = {"type": "reorganization", "price": None, "trade_date": day}
    add(conn, a, security_id=new_id, **merger)
    txn_id = add(conn, a, security_id=other, seq=2, **merger)
    add(conn, a, security_id=put(owner_engine, other), trade_date=day, seq=3, **SALE)
    rebuild_lots(conn, a.account_id)
    with pytest.raises(RefusedError) as error:
        confirm(conn, a.user_id, [Change(a.security_id, new_id, DAY)])
    assert error.value.txn_ids == [txn_id]


def test_every_affected_account_is_rebuilt_and_no_other(
    conn: Connection, owner_engine: Engine, a_and_b: tuple[Holder, Holder], new_id: UUID
) -> None:
    """The second account holds only the first ticker of a chain, whose first change is saved."""
    a, b = a_and_b
    first, other = security(owner_engine), security(owner_engine)
    chained, alone = create_account(conn, a.user_id), create_account(conn, a.user_id)
    for account_id, security_id in ((chained, first), (alone, other)):
        early = {"trade_date": date(2025, 12, 1), "import_batch_id": None}
        add(conn, a, account_id=account_id, security_id=security_id, **early)
        rebuild_lots(conn, account_id)
    rebuild_lots(conn, a.account_id)
    confirm(conn, a.user_id, [Change(first, a.security_id, date(2025, 12, 15))])
    untouched = saved(conn, alone)
    confirm(conn, a.user_id, [Change(a.security_id, new_id, DAY)])
    assert tickers(conn, a.account_id) == tickers(conn, chained) == {new_id}
    assert saved(conn, alone) == untouched
    set_current_user(conn, b.user_id)
    rebuild_lots(conn, b.account_id)
    assert tickers(conn, b.account_id) == {b.security_id}


def test_an_account_with_only_an_option_on_the_old_ticker_is_affected(
    conn: Connection, owner_engine: Engine, a: Holder, new_id: UUID
) -> None:
    only, option = create_account(conn, a.user_id), put(owner_engine, a.security_id)
    given = {"type": "option_assignment", "import_batch_id": None}
    add(conn, a, account_id=only, security_id=option, **given)
    rebuild_lots(conn, only)
    confirm(conn, a.user_id, [Change(a.security_id, new_id, DAY)])
    assert {row.security_id for row in saved(conn, only)["lot_flags"]} == {option, new_id}


def test_undoing_gives_back_the_same_lots_and_both_are_audited(
    conn: Connection, a_and_b: tuple[Holder, Holder], new_id: UUID
) -> None:
    a, b = a_and_b
    sell(conn, a)
    rebuild_lots(conn, a.account_id)
    before = saved(conn, a.account_id)["lots"]
    day = DAY + timedelta(days=1)
    [change_id] = confirm(conn, a.user_id, [Change(a.security_id, new_id, day)]).change_ids
    set_current_user(conn, b.user_id)
    with pytest.raises(LookupError):
        undo(conn, b.user_id, change_id)
    set_current_user(conn, a.user_id)
    assert tickers(conn, a.account_id) == {new_id}
    undo(conn, a.user_id, change_id)
    assert saved(conn, a.account_id)["lots"] == before
    ids = {"old_security_id": str(a.security_id), "new_security_id": str(new_id)}
    values = ids | {"first_day": day.isoformat()}
    assert audited(conn) == [
        ("created", "ticker_change", change_id, None, values),
        ("deleted", "ticker_change", change_id, values, None),
    ]


type Step = Callable[[Connection], object]


@pytest.fixture
def one_waits(app_engine: Engine, a: Holder) -> Callable[[Step, Step], None]:
    """Run the second step while the first one's transaction is open. It must wait."""

    def run(step: Step) -> None:
        with app_engine.begin() as conn:
            set_current_user(conn, a.user_id)
            step(conn)

    def both(first: Step, second: Step) -> None:
        with ThreadPoolExecutor(1) as pool:
            with app_engine.begin() as conn:
                set_current_user(conn, a.user_id)
                first(conn)
                other = pool.submit(run, second)
                with pytest.raises(TimeoutError):
                    other.result(timeout=0.5)
            other.result(timeout=10)

    return both


@pytest.mark.parametrize("change_first", [True, False])
def test_an_account_created_at_the_same_moment_does_not_miss_the_change(
    app_engine: Engine,
    a: Holder,
    new_id: UUID,
    one_waits: Callable[[Step, Step], None],
    change_first: bool,
) -> None:
    accounts = []

    def import_into_a_new_account(conn: Connection) -> None:
        accounts.append(create_account(conn, a.user_id))
        add(conn, a, account_id=accounts[0], import_batch_id=None)
        rebuild_lots(conn, accounts[0])

    def change(conn: Connection) -> None:
        confirm(conn, a.user_id, [Change(a.security_id, new_id, DAY)])

    steps: list[Step] = [change, import_into_a_new_account]
    one_waits(*steps if change_first else steps[::-1])
    with app_engine.begin() as conn:
        set_current_user(conn, a.user_id)
        assert tickers(conn, accounts[0]) == {new_id}


def test_two_changes_saved_at_the_same_moment_both_count(
    app_engine: Engine,
    owner_engine: Engine,
    a: Holder,
    new_id: UUID,
    one_waits: Callable[[Step, Step], None],
) -> None:
    last = security(owner_engine)
    chain = [Change(a.security_id, new_id, DAY), Change(new_id, last, DAY + timedelta(days=30))]
    one_waits(*[lambda conn, each=each: confirm(conn, a.user_id, [each]) for each in chain])
    with app_engine.begin() as conn:
        set_current_user(conn, a.user_id)
        assert tickers(conn, a.account_id) == {last}


def test_two_imports_of_one_user_do_not_wait_for_each_other(app_engine: Engine, a: Holder) -> None:
    with app_engine.begin() as first, app_engine.begin() as second:
        for conn in (first, second):
            set_current_user(conn, a.user_id)
            conn.execute(text("SET LOCAL lock_timeout = '3s'"))  # Fail rather than wait forever
        rebuild_lots(first, a.account_id)
        rebuild_lots(second, create_account(second, a.user_id))
