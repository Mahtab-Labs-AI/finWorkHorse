"""Every stored transaction is matched, plainly cash or flagged, never skipped silently (#196)."""

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, get_args

import pytest

from analytics.lots import Closure, Lot, LotBook, Side, TickerChange
from analytics.money import Money, Qty
from api.lots import stored
from api.lots.stored import FlagRow, LotRows, StoredTransaction, build_lots, to_row
from api.schemas.activity import TransactionType

CASH = {"dividend", "interest", "fee", "deposit", "withdrawal"}
TRANSFERS = {"transfer_in", "transfer_out"}
ZERO, ONE = Decimal(0), Decimal(1)


def row(kind: str, **other: Any) -> StoredTransaction:
    values: dict[str, Any] = {
        "txn_id": f"{kind}-1",
        "trade_date": date(2025, 1, 2),
        "executed_at": None,
        "seq": 1,
        "type": kind,
        "security_id": "TEST",
        "asset_type": "stock",
        "underlying_id": None,
        "qty": Decimal(10),
        "qty_before": None,
        "amount": Decimal(-100),
        "accrued_interest": None,
    }
    return StoredTransaction(**(values | other))


NO_SECURITY = {"security_id": None, "asset_type": None}


@pytest.mark.parametrize(
    ("changes", "unflagged"),
    [
        ({"qty": Decimal(10)}, set[str]()),
        ({"qty": None}, CASH),
        ({"qty": None, **NO_SECURITY}, CASH | TRANSFERS),
        ({"qty": Decimal(10), **NO_SECURITY}, set[str]()),
    ],
    ids=["security and quantity", "security", "neither", "quantity"],
)
def test_every_type_is_handled(changes: dict[str, Any], unflagged: set[str]) -> None:
    for kind in set(get_args(TransactionType)) - {"buy", "sell"}:
        flags = build_lots([row(kind, **changes)]).flags
        assert [flag.row_type for flag in flags] == ([] if kind in unflagged else [kind]), kind
        assert all(flag.security_id == changes.get("security_id", "TEST") for flag in flags)
        reason = "needs_review" if kind == "split" and "security_id" not in changes else None
        assert all(flag.reason == (reason or "unsupported_type") for flag in flags)


@pytest.mark.parametrize("kind", ["option", "bond", "cash", "crypto", "index"])
def test_only_shares_get_lots(kind: str) -> None:
    results = build_lots([row("buy", asset_type=kind)])
    assert results.lots == []
    assert [flag.reason for flag in results.flags] == ["unsupported_asset"]


def test_accrued_interest_is_never_dropped() -> None:
    results = build_lots([row("buy", accrued_interest=Decimal(-5))])
    assert [flag.reason for flag in results.flags] == ["unsupported_asset"]


def test_a_withheld_trade_without_a_time_still_counts_for_the_order() -> None:
    """Execution times would put the sale first, and flag it as an oversell."""
    late, early = (datetime(2025, 1, 2, hour, tzinfo=UTC) for hour in (20, 15))
    trades = [
        row("buy", executed_at=late),
        row("sell", seq=2, executed_at=early, qty=Decimal(-10), amount=Decimal(100)),
    ]
    bond = row("buy", txn_id="bond", seq=3, security_id="BOND", asset_type="bond")
    assert [flag.reason for flag in build_lots(trades).flags] == ["insufficient_lots"]
    assert [flag.reason for flag in build_lots([*trades, bond]).flags] == ["unsupported_asset"]


def test_a_sale_that_costs_more_than_it_brings_in_keeps_its_sign() -> None:
    sale = row("sell", seq=2, qty=Decimal(-10), amount=Decimal("-4.95"))
    [closure] = build_lots([row("buy"), sale]).closures
    assert (closure.proceeds, closure.realized_pnl) == (Decimal("-4.95"), Decimal("-104.95"))


def test_rows_whose_order_is_unknown_are_refused() -> None:
    """`seq` is unique per account and date, so a tie means rows of two accounts, or one twice."""
    with pytest.raises(ValueError, match="same date and seq"):
        build_lots([row("buy"), row("deposit", txn_id="other", security_id=None, qty=None)])


def at(hour: int) -> datetime:
    return datetime(2025, 1, 3, hour, tzinfo=UTC)


def split(before: int | None = 10, change: int | None = 10, **other: Any) -> StoredTransaction:
    sizes = {"qty_before": before, "qty": change}
    values = {name: size and Decimal(size) for name, size in sizes.items()}
    return row("split", **({"trade_date": date(2025, 1, 3), "amount": Decimal(0)} | values | other))


def sale(qty: int, **other: Any) -> StoredTransaction:
    values = {"trade_date": date(2025, 1, 3), "qty": Decimal(-qty), "amount": Decimal(100)}
    return row("sell", **(values | other))


@pytest.mark.parametrize(
    ("unusable", "reason"),
    [
        (split(before=None), "needs_review"),
        (split(change=None), "needs_review"),
        (split(amount=Decimal(5)), "needs_review"),  # Its money would be in no lot or closure
        (split(before=-10, change=-10), "unsupported_type"),  # A short position
        (split(asset_type="option"), "unsupported_type"),
        (split(before=None, asset_type="option"), "unsupported_type"),
    ],
    ids=[
        "no quantity before",
        "no quantity",
        "money",
        "short",
        "option",
        "option, no quantity before",
    ],
)
def test_a_split_that_cannot_be_used_withholds_its_security(
    unusable: StoredTransaction, reason: str
) -> None:
    other = row("buy", txn_id="other", seq=2, security_id="OTHER")
    results = build_lots([row("buy"), unusable, sale(5, seq=2), other])
    assert [lot.open_txn_id for lot in results.lots] == ["other"]
    assert results.closures == []
    [flag] = results.flags
    assert (flag.txn_id, flag.security_id, flag.reason) == ("split-1", "TEST", reason)
    assert (flag.qty_unmatched, flag.proceeds_unmatched) == (None, None)


def test_a_split_without_a_security_only_warns() -> None:
    results = build_lots([row("buy"), split(**NO_SECURITY)])
    assert [lot.qty_remaining for lot in results.lots] == [10]
    assert [(f.security_id, f.reason) for f in results.flags] == [(None, "unsupported_type")]


def test_a_withheld_security_has_no_flag_for_a_split_that_does_not_fit() -> None:
    """The transferred shares are missing from the lots, so of course the split doesn't fit."""
    transfer = row("transfer_in", seq=2)
    assert [flag.row_type for flag in build_lots([row("buy"), transfer, split(20, 20)]).flags] == [
        "transfer_in"
    ]


@pytest.mark.parametrize("split_at", [None, at(20)])
def test_a_split_comes_before_the_trades_of_its_date_and_leaves_their_order(
    split_at: datetime | None,
) -> None:
    """By time, the sale of 25 comes before the purchase, and 5 of its shares aren't held."""
    trades = [
        row("buy"),
        row("buy", txn_id="late", trade_date=date(2025, 1, 3), executed_at=at(18)),
        sale(25, seq=2, executed_at=at(15)),
    ]
    results = build_lots([*trades, split(seq=3, executed_at=split_at)])
    assert [(x.open_txn_id, x.qty) for x in results.closures] == [("buy-1", Decimal(20))]
    assert [(x.reason, x.qty_unmatched) for x in results.flags] == [
        ("insufficient_lots", Decimal(5))
    ]


def test_a_split_with_a_time_does_not_order_trades_without_one() -> None:
    """One trade has no time, so `seq` orders both, and the purchase comes first."""
    bought = row("buy", trade_date=date(2025, 1, 3), executed_at=at(18))
    elsewhere = split(seq=3, executed_at=at(10), security_id="OTHER")
    results = build_lots([sale(10, seq=2), bought, elsewhere])
    assert [closure.qty for closure in results.closures] == [10]


def test_two_splits_of_one_date_are_applied_by_seq() -> None:
    """Rows arrive in any order: the database gives none."""
    second = split(20, 40, txn_id="second", seq=2)
    results = build_lots([second, split(), row("buy")])
    assert results.flags == []
    assert [lot.qty_remaining for lot in results.lots] == [60]


def lot(side: Side, opening: str, left: str, qty_left: int = 1) -> Lot:
    """3 contracts or shares, as the engine has them: with a side and positive quantities."""
    return Lot(
        open_txn_id="t1",
        security_id="TEST",
        open_date=date(2025, 1, 2),
        qty_open=Qty(Decimal(3)),
        qty_remaining=Qty(Decimal(qty_left)),
        cost_total=Money(Decimal(opening)),
        cost_remaining=Money(Decimal(left)),
        side=side,
    )


@pytest.mark.parametrize(
    ("side", "opening", "left", "expected"),
    [
        ("long", "601.96", "200.65", ("3", "1", "601.96", "200.65")),
        ("short", "598.05", "199.35", ("-3", "-1", "-598.05", "-199.35")),
        # The fees were higher than the premium, so the stored cost is positive (OP13 in ADR-0014)
        ("short", "-0.30", "-0.10", ("-3", "-1", "0.30", "0.10")),
    ],
    ids=["long", "short", "short with negative opening proceeds"],
)
def test_a_short_lot_is_stored_with_the_opposite_signs(
    side: Side, opening: str, left: str, expected: tuple[str, ...]
) -> None:
    row = to_row(lot(side, opening, left))
    assert (row.qty_open, row.qty_remaining, row.cost_total, row.cost_remaining) == tuple(
        map(Decimal, expected)
    )
    assert (row.open_txn_id, row.security_id, row.open_date) == ("t1", "TEST", date(2025, 1, 2))
    assert (row.basis_status, row.status) == ("known", "open")


def test_a_closed_short_lot_has_plain_zeros() -> None:
    """Not -0, which PostgreSQL doesn't have."""
    row = to_row(lot("short", "598.05", "0.000000", qty_left=0))
    assert row.status == "closed"
    assert [f"{each:f}" for each in (row.qty_remaining, row.cost_remaining)] == ["0", "0.000000"]


@pytest.mark.parametrize(("side", "sign"), [("long", 1), ("short", -1)])
def test_a_closure_has_the_sign_of_its_lot_and_keeps_its_amounts(
    monkeypatch: pytest.MonkeyPatch, side: Side, sign: int
) -> None:
    """The engine's result is made up here, so that only the side differs."""
    received, paid, pnl = (Money(Decimal(each)) for each in ("199.35", "50.65", "148.70"))
    closure = Closure("t1", "sell-1", Qty(Decimal(2)), received, paid, pnl, "short")
    book = LotBook([lot(side, "598.05", "199.35")], [closure], [])
    monkeypatch.setattr(stored, "match_fifo", lambda _: book)
    results = build_lots([row("sell", qty=Decimal(-2), amount=Decimal("50.65"))])
    [saved] = results.closures
    assert [saved.qty, results.lots[0].qty_open] == [2 * sign, 3 * sign]
    assert (saved.proceeds, saved.cost, saved.realized_pnl) == (received, paid, pnl)


def test_selling_more_shares_than_are_held_never_opens_a_short_lot() -> None:
    """Shorting shares is #190. What was sold too much is flagged, as before short option lots."""
    sale = row("sell", qty=Decimal(-3), amount=Decimal(30), seq=2)
    for held, closed in ([], 0), ([row("buy", qty=Decimal(2), amount=Decimal(-10))], 2):
        results = build_lots([*held, sale])
        assert [each.qty_open for each in results.lots] == [each.qty for each in held]
        assert sum(each.qty for each in results.closures) == closed
        assert [each.qty_unmatched for each in results.flags] == [3 - closed]


def option(kind: str, seq: int, **other: Any) -> StoredTransaction:
    """A row of a put on a stock. Its quantity and amount fit a sale that opens it."""
    put = {"security_id": "PUT", "asset_type": "option", "underlying_id": "STOCK"}
    values = {"txn_id": f"o{seq}", "underlying_type": "stock", "qty": Decimal(-1)}
    return row(kind, **(put | values | {"seq": seq, "amount": Decimal(100)} | other))


@pytest.mark.parametrize(
    ("kind", "changes", "reason"),
    [
        ("option_expiration", {"qty": None}, "needs_review"),
        ("option_expiration", {"qty": Decimal(0)}, "needs_review"),
        ("option_expiration", {"amount": Decimal(-30)}, "needs_review"),  # Settled in cash
        ("buy", {}, "unsupported_asset"),  # Doesn't say whether it opens or closes
        ("sell", {}, "unsupported_asset"),
        ("buy_to_close", {"accrued_interest": Decimal(-5)}, "unsupported_type"),
        ("buy_to_close", {"underlying_type": "bond"}, "unsupported_type"),
        ("option_expiration", {"underlying_type": "index", "amount": Decimal(9)}, "needs_review"),
        ("buy_to_close", {"underlying_type": None}, "unsupported_type"),
        ("split", {}, "unsupported_type"),
        ("transfer_in", {}, "unsupported_type"),
        ("other", {}, "unsupported_type"),  # An import can rely on this one (#50)
    ],
)
def test_an_option_row_that_cannot_be_used_withholds_its_contract(
    kind: str, changes: dict[str, Any], reason: str
) -> None:
    values = {"qty": Decimal(1), "amount": Decimal(0)} | changes
    other_put = option("sell_to_open", 3, security_id="OTHER")
    results = build_lots([option("sell_to_open", 1), option(kind, 2, **values), other_put])
    assert [(flag.txn_id, flag.reason) for flag in results.flags] == [("o2", reason)]
    assert [each.security_id for each in results.lots] == ["OTHER"]


@pytest.mark.parametrize("day", [1, 2, 3])
def test_an_unknown_row_of_a_stock_withholds_all_its_options(day: int) -> None:
    """It can be an assignment of any of them, and it doesn't say which (#50)."""
    unknown = row("other", security_id="STOCK", trade_date=date(2025, 1, day), seq=9)
    other_put = option("sell_to_open", 2, security_id="OTHER", underlying_id="STOCK 2")
    results = build_lots([option("sell_to_open", 1), other_put, unknown])
    assert [(flag.security_id, flag.reason) for flag in results.flags] == [
        ("PUT", "unsupported_type"),
        ("STOCK", "unsupported_type"),
    ]
    assert [each.security_id for each in results.lots] == ["OTHER"]


SPLIT_DAY = date(2025, 3, 3)
BEFORE, AFTER = SPLIT_DAY - timedelta(days=1), SPLIT_DAY + timedelta(days=1)


@pytest.mark.parametrize("event", ["split", "reorganization"])
@pytest.mark.parametrize(
    ("opened", "closes", "withheld"),
    [
        (BEFORE, [], True),
        (SPLIT_DAY, [], False),  # The market opens after the split
        (AFTER, [], False),
        (BEFORE, [("buy_to_close", BEFORE, 2)], False),
        (BEFORE, [("option_expiration", BEFORE, 2)], False),
        (BEFORE, [("buy_to_close", SPLIT_DAY, 2)], True),
        (BEFORE, [("option_expiration", SPLIT_DAY, 2)], True),
        (BEFORE, [("buy_to_close", BEFORE, 1)], True),  # One of two is left
        (BEFORE, [("buy_to_close", BEFORE, 1), ("buy_to_close", BEFORE, 1)], False),
        (BEFORE, [("buy_to_close", BEFORE, 1), ("option_expiration", AFTER, 1)], True),
        (BEFORE, [("buy_to_close", BEFORE, 3)], False),  # One too many: flagged for that only
        (BEFORE, [("buy_to_close", AFTER, 3)], True),
        (SPLIT_DAY, [("option_expiration", SPLIT_DAY, 2)], False),
    ],
)
def test_only_a_contract_that_was_open_before_the_split_is_withheld(
    event: str, opened: date, closes: list[tuple[str, date, int]], withheld: bool
) -> None:
    rows = [option("sell_to_open", 1, trade_date=opened, qty=Decimal(-2))]
    for seq, (kind, day, qty) in enumerate(closes, 2):
        paid = Decimal(0 if kind == "option_expiration" else -20)
        rows.append(option(kind, seq, trade_date=day, qty=Decimal(qty), amount=paid))
    change = row(event, txn_id="event", security_id="STOCK", trade_date=SPLIT_DAY, seq=9)
    alone, both = build_lots(rows), build_lots([*rows, change])
    if withheld:
        alone = LotRows([], [], [FlagRow("event", "PUT", "needs_review", change.type)])
    assert (both.lots, both.closures) == (alone.lots, alone.closures)
    assert [flag for flag in both.flags if flag.security_id == "PUT"] == alone.flags


CALL: dict[str, Any] = {"option_right": "C", "expiry": date(2025, 6, 20)}


@pytest.mark.parametrize(
    ("first", "opened", "traded", "withheld"),
    [
        ({}, BEFORE, AFTER, True),
        ({}, BEFORE, SPLIT_DAY, True),
        ({}, BEFORE, BEFORE, False),  # Opened and closed before, so it can't be the new contract
        ({}, SPLIT_DAY, AFTER, False),  # Nothing was open, so the exchange changed nothing
        ({"option_right": "P"}, BEFORE, AFTER, False),
        ({"expiry": date(2025, 9, 19)}, BEFORE, AFTER, False),
        ({"type": "transfer_in"}, BEFORE, AFTER, True),  # Withheld anyway, but it was there
    ],
)
def test_a_contract_that_an_open_one_can_have_become_is_withheld_too(
    first: dict[str, Any], opened: date, traded: date, withheld: bool
) -> None:
    """1 call at 60 becomes 2 at 30 in a 2:1 split. If the user also trades that contract, its first
    sale closes the older ones, which our rows don't show."""
    kind = str(first.get("type", "buy_to_open"))
    changes = {name: value for name, value in first.items() if name != "type"}
    buy = {"qty": ONE, "amount": Decimal(-200)}
    old = option(kind, 1, security_id="C60", trade_date=opened, **(CALL | buy | changes))
    call = {"security_id": "C30", "trade_date": traded, **CALL}
    trades = [option("buy_to_open", 2, **call, **buy), option("sell_to_close", 3, **call)]
    change = row("split", security_id="STOCK", trade_date=SPLIT_DAY, seq=9)
    results = build_lots([old, *trades, change])
    assert ("C30" in {each.security_id for each in results.lots}) != withheld
    flags = [flag.reason for flag in results.flags if flag.security_id == "C30"]
    assert flags == (["needs_review"] if withheld else [])
    assert kind != "transfer_in" or [x.reason for x in results.flags if x.security_id == "C60"] == [
        "unsupported_type"  # Not flagged a second time
    ]


def round_trip(day: date, seq: int = 2, **other: Any) -> list[StoredTransaction]:
    """The 30 call, bought and sold on one day."""
    call = {"security_id": "C30", "trade_date": day, **CALL, **other}
    buy = option("buy_to_open", seq, qty=ONE, amount=Decimal(-200), **call)
    return [buy, option("sell_to_close", seq + 1, **call)]


def withheld_by_event(rows: list[StoredTransaction]) -> set[str | None]:
    found = build_lots(rows).flags
    return {x.security_id for x in found if x.reason == "needs_review" and x.security_id != "STOCK"}


SPLIT = row("split", txn_id="event", security_id="STOCK", trade_date=SPLIT_DAY, seq=9)
OLD_CALL = option("buy_to_open", 1, security_id="C60", qty=ONE, amount=Decimal(-200), **CALL)


@pytest.mark.parametrize(("day", "withheld"), [(SPLIT_DAY, {"C30", "C60"}), (AFTER, {"C60"})])
def test_a_merger_can_move_an_open_contract_to_the_other_stock(
    day: date, withheld: set[str]
) -> None:
    """Both stocks have a row on the day of the merger, and each option names that of its stock."""
    merger = replace(SPLIT, type="reorganization")
    other = replace(merger, txn_id="other", security_id="STOCK 2", trade_date=day, seq=8)
    trades = round_trip(AFTER, underlying_id="STOCK 2")
    rows = [OLD_CALL, *trades, merger, other]
    assert withheld_by_event(rows) == withheld
    named = {x.security_id: x.txn_id for x in build_lots(rows).flags if x.reason == "needs_review"}
    assert named == {name: "other" if name == "C30" else "event" for name in withheld}


@pytest.mark.parametrize(("expiry", "withheld"), [(BEFORE, set()), (SPLIT_DAY, {"C60"})])
def test_a_contract_that_expired_before_the_split_keeps_its_lots(
    expiry: date, withheld: set[str]
) -> None:
    """Even if the broker books the expiry later: the exchange couldn't change it any more."""
    old = replace(OLD_CALL, expiry=expiry)
    end = replace(old, txn_id="end", type="option_expiration", trade_date=AFTER, seq=2)
    assert withheld_by_event([old, replace(end, qty=-ONE, amount=ZERO), SPLIT]) == withheld


@pytest.mark.parametrize(("day", "withheld"), [(BEFORE, set()), (SPLIT_DAY, {"C30", "C60"})])
def test_a_sale_without_a_lot_shows_that_the_contract_was_open(
    day: date, withheld: set[str]
) -> None:
    """The file starts after the purchase."""
    sale = option("sell_to_close", 1, security_id="C60", trade_date=day, **CALL)
    assert withheld_by_event([sale, *round_trip(AFTER), SPLIT]) == withheld


@pytest.mark.parametrize("kind", ["option_assignment", "sell_to_close"])
def test_a_withheld_contract_without_a_purchase_was_open(kind: str) -> None:
    end = option(kind, 1, security_id="C60", trade_date=AFTER, amount=ZERO, **CALL)
    away = option("transfer_out", 5, security_id="C60", trade_date=AFTER, **CALL)
    assert withheld_by_event([end, away, *round_trip(AFTER), SPLIT]) == {"C30"}


@pytest.mark.parametrize("kind", ["buy_to_open", "transfer_in"])
def test_a_contract_that_is_new_after_the_split_is_no_older_one(kind: str) -> None:
    """One purchase is missing, but nothing says that it was before the split."""
    new = option(kind, 1, security_id="C60", trade_date=AFTER, qty=ONE, amount=-ONE, **CALL)
    sale = option("sell_to_close", 5, security_id="C60", trade_date=AFTER, qty=-ONE - ONE, **CALL)
    assert withheld_by_event([new, sale, *round_trip(AFTER), SPLIT]) == set()


@pytest.mark.parametrize(
    ("sold", "end", "withheld"),
    [
        (True, None, set()),
        (True, "fee", set()),
        (True, "option_expiration", {"C30"}),  # Without a quantity, so nobody knows
        (False, None, {"C30"}),
    ],
)
def test_a_contract_withheld_by_a_ticker_change_can_be_closed(
    sold: bool, end: str | None, withheld: set[str]
) -> None:
    """Its rows still tell. Else confirming the change would take the lots of the other stock."""
    change = TickerChange("W", "STOCK", date(2025, 1, 10))
    merger = replace(SPLIT, type="reorganization")
    other = replace(merger, txn_id="other", security_id="STOCK 2", seq=8)
    old = [replace(x, security_id="C60") for x in round_trip(BEFORE, 5)][: 1 + sold]
    if end:
        old.append(replace(option(end, 7), security_id="C60", trade_date=BEFORE, qty=None, **CALL))
    rows = [*old, *round_trip(AFTER, underlying_id="STOCK 2"), merger, other]
    flags = build_lots(rows, [change]).flags
    assert {x.security_id for x in flags if x.security_id in ("C30", "C60")} == withheld | {"C60"}


def test_a_fee_after_the_split_is_no_trade() -> None:
    fee = option("fee", 5, security_id="C30", trade_date=AFTER, amount=-ONE, **CALL)
    rows = [OLD_CALL, *round_trip(BEFORE), replace(fee, qty=None), SPLIT]
    assert withheld_by_event(rows) == {"C60"}


def test_every_split_that_found_the_contract_open_is_named_once() -> None:
    lots = [option("sell_to_open", 1), option("buy_to_open", 2, qty=Decimal(1), amount=-ONE)]
    days = [date(2025, 1, 2), date(2025, 2, 3), date(2025, 3, 3)]
    splits = [
        row("split", txn_id=f"s{n}", security_id="STOCK", trade_date=day, seq=9)
        for n, day in enumerate(days)
    ]
    flags = [x.txn_id for x in build_lots([*splits, *lots]).flags if x.security_id == "PUT"]
    assert flags == ["s1", "s2"]


def test_the_term_of_an_index_option_is_unclear_once_per_closing_row() -> None:
    """Two lots closed by one expiry. An open lot has no term yet, so no flag."""
    index = {"underlying_type": "index", "underlying_id": "IDX"}
    opens = [option("sell_to_open", seq, **index) for seq in (1, 2, 3)]
    closing = {"trade_date": AFTER, "qty": Decimal(2), "amount": Decimal(0)}
    results = build_lots([*opens, option("option_expiration", 4, **closing, **index)])
    assert [each.term for each in results.closures] == [None, None]
    assert [each.realized_pnl for each in results.closures] == [100, 100]
    assert results.flags == [FlagRow("o4", "PUT", "unclear_term", "option_expiration")]
    assert [each.status for each in results.lots] == ["closed", "closed", "open"]


def test_an_option_without_a_time_does_not_change_the_order_of_shares() -> None:
    """The times say bought, then sold. By `seq` the sale would come first."""
    at = datetime(2025, 1, 2, 15, tzinfo=UTC)
    sale = row("sell", qty=Decimal(-4), amount=Decimal(50), seq=1, executed_at=at.replace(hour=16))
    shares = [sale, row("buy", seq=2, executed_at=at)]
    alone, both = build_lots(shares), build_lots([option("sell_to_open", 3), *shares])
    assert (len(alone.closures), alone.flags) == (1, [])
    assert (both.lots[:1], both.closures, both.flags) == (alone.lots, alone.closures, [])


def test_expiries_of_one_day_are_taken_in_the_order_of_seq() -> None:
    opens = [option("sell_to_open", 1), option("sell_to_open", 2, amount=Decimal(70))]
    gone = {"trade_date": date(2025, 2, 21), "qty": Decimal(1), "amount": Decimal(0)}
    expiries = [option("option_expiration", 4, **gone), option("option_expiration", 3, **gone)]
    closures = build_lots([*expiries, *opens]).closures
    assert [(x.open_txn_id, x.close_txn_id) for x in closures] == [("o1", "o3"), ("o2", "o4")]
