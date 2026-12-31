"""The FIFO engine beyond the golden files F01-F16 (tests/golden/test_lots_fifo.py)."""

import random
from collections import defaultdict
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from hypothesis import assume, example, given
from hypothesis import strategies as st

from analytics.lots import Action, LotBook, LotFlag, Split, Trade, match_fifo
from analytics.money import Money, Qty, quantize_money

ZERO = Decimal(0)


def trade(number: int, kind: str, size: str, amount: str, **other: Any) -> Trade:
    values: dict[str, Any] = {
        "txn_id": f"t{number}",
        "security_id": "TEST",
        "trade_date": date(2025, 1, 2),
        "seq": number,
        "action": kind,
        "qty": Qty(Decimal(size)),
        "net_amount": Money(Decimal(amount)),
    }
    return Trade(**(values | other))


def split(number: int, before: str, after: str, **other: Any) -> Split:
    values: dict[str, Any] = {"security_id": "TEST", "trade_date": date(2025, 1, 2), "seq": number}
    sizes = Qty(Decimal(before)), Qty(Decimal(after))
    return Split(f"t{number}", qty_before=sizes[0], qty_after=sizes[1], **(values | other))


def test_a_sell_with_no_lot_is_only_flagged() -> None:
    book = match_fifo([trade(1, "sell", "5", "50")])

    assert (book.lots, book.closures) == ([], [])
    assert book.flags == [LotFlag("t1", Qty(Decimal(5)), Money(Decimal(50)))]


def test_an_oversell_flags_the_unmatched_quantity_and_its_proceeds() -> None:
    """As F13: the matched 66.666667 and the flagged 33.333333 add up to the net amount."""
    book = match_fifo([trade(1, "buy", "2", "61"), trade(2, "sell", "3", "100")])

    assert book.flags == [LotFlag("t2", Qty(Decimal(1)), Money(Decimal("33.333333")))]
    assert [lot.qty_remaining for lot in book.lots] == [0]  # never a short lot


def test_the_proceeds_cap_also_works_when_fees_exceed_the_price() -> None:
    buys = [trade(n, "buy", q, "1") for n, q in enumerate(["1", "1", "0.99999999", "1E-8"], 1)]
    book = match_fifo([*buys, trade(5, "sell", "3", "-2")])

    shares = [Decimal(x) for x in ("-0.666667", "-0.666667", "-0.666666", "0")]
    assert [closure.proceeds for closure in book.closures] == shares


def test_a_sell_can_cost_more_in_fees_than_it_brings_in() -> None:
    book = match_fifo([trade(1, "buy", "10", "100"), trade(2, "sell", "10", "-4.95")])

    assert book.closures[0].proceeds == Decimal("-4.95")
    assert book.closures[0].realized_pnl == Decimal("-104.95")


def test_the_largest_stored_values_keep_every_digit() -> None:
    qty, cost = "999999999999.99999999", "99999999999999.999999"
    book = match_fifo(
        [
            trade(1, "buy", qty, cost),
            trade(2, "sell", "0.00000001", "0.01"),
            trade(3, "sell", "999999999999.99999998", cost),
        ]
    )

    costs = [Decimal("0.000001"), Decimal("99999999999999.999998")]
    assert [closure.cost for closure in book.closures] == costs
    assert book.lots[0].qty_remaining == book.lots[0].cost_remaining == 0


def test_a_close_of_almost_the_whole_lot_leaves_no_negative_cost() -> None:
    """2.00 x 0.99999999 / 3 rounds up to 0.666667, but only 0.666666 is left."""
    sells = [trade(n, "sell", qty, "1") for n, qty in [(2, "1"), (3, "1"), (4, "0.99999999")]]
    book = match_fifo([trade(1, "buy", "3", "2"), *sells])

    costs = [Decimal("0.666667"), Decimal("0.666667"), Decimal("0.666666")]
    assert [closure.cost for closure in book.closures] == costs
    assert book.lots[0].qty_remaining == Decimal("0.00000001")
    assert book.lots[0].cost_remaining == 0


@pytest.mark.parametrize(
    "bad",
    [
        {"action": "split"},
        {"qty": Decimal(0)},
        {"qty": Decimal(-1)},
        {"qty": Decimal("NaN")},
        {"qty": Decimal("Infinity")},
        {"qty": Decimal("0.000000001")},  # more digits than the database stores
        {"net_amount": Decimal("NaN")},
        {"net_amount": Decimal("0.0000001")},
        {"net_amount": Decimal(-1)},  # a buy can't have a negative cost
        {"net_amount": Decimal(-1), "action": "buy_to_open"},
        {"net_amount": Decimal(-1), "action": "buy_to_close"},
    ],
    ids=str,
)
def test_bad_input_is_refused(bad: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        trade(1, "buy", "1", "1", **bad)


@pytest.mark.parametrize("same", [{"seq": 1}, {"txn_id": "t1"}], ids=str)
def test_trades_that_cannot_be_told_apart_are_refused(same: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        match_fifo([trade(1, "buy", "1", "1"), trade(2, "buy", "1", "1", **same)])


@pytest.mark.parametrize(
    ("sizes", "after"),
    [
        (["1", "0.00000001"], "0.1"),  # The last lot gets the remainder, which is nothing
        (["0.00000001", "1"], "0.1"),
        (["0.00000001"] * 5, "0.00000003"),  # Four round up, so the last would get -0.00000001
    ],
)
def test_a_split_that_leaves_a_lot_without_shares_is_flagged(sizes: list[str], after: str) -> None:
    buys = [trade(n, "buy", size, "1") for n, size in enumerate(sizes, 1)]
    whole = str(sum(map(Decimal, sizes)))
    book = match_fifo([*buys, split(9, whole, after, trade_date=date(2025, 1, 3))])

    assert book == LotBook([], [], [LotFlag("t9", None, None, "needs_review")])


@pytest.mark.parametrize("before", ["1.00000001", "0.99999999"])  # A purchase or a sale is missing
def test_a_difference_in_the_last_decimal_is_flagged(before: str) -> None:
    later = {"trade_date": date(2025, 1, 3)}
    book = match_fifo([trade(1, "buy", "1", "1"), split(2, before, "2", **later)])

    assert book == LotBook([], [], [LotFlag("t2", None, None, "needs_review")])


def test_only_the_first_split_that_does_not_fit_is_flagged() -> None:
    """The oversell before it and the split after it have no flag: nothing is known by then."""
    days = [{"trade_date": date(2025, 1, day)} for day in (3, 4)]
    splits = [split(2, "5", "10", **days[0]), split(3, "10", "20", **days[1])]

    assert [flag.txn_id for flag in match_fifo([trade(1, "sell", "5", "5"), *splits]).flags] == [
        "t2"
    ]


def test_the_cost_cap_also_works_after_splits() -> None:
    """The 0.00000004 sold rounds to nothing in the first split, so the lot looks unsold. 0.99999999
    of its cost is 999.99999, but only 999.99996 is left."""
    days = [{"trade_date": date(2025, 1, day)} for day in (3, 4, 5)]
    book = match_fifo(
        [
            trade(1, "buy", "1.00000004", "1000"),
            trade(2, "sell", "0.00000004", "1"),
            split(3, "1", "0.1", **days[0]),
            split(4, "0.1", "1", **days[1]),
            trade(5, "sell", "0.99999999", "1000", **days[2]),
        ]
    )

    costs = [Decimal("0.000040"), Decimal("999.999960")]
    assert [closure.cost for closure in book.closures] == costs
    assert book.lots[0].qty_remaining == Decimal("0.00000001")
    assert book.lots[0].cost_remaining == 0


def test_a_split_of_the_largest_quantities_keeps_every_digit() -> None:
    sizes = ["333333333333.33333333", "666666666666.66666666"]
    buys = [trade(n, "buy", size, "1") for n, size in enumerate(sizes, 1)]
    after = "99999999999.99999999"
    whole = "999999999999.99999999"
    book = match_fifo([*buys, split(3, whole, after, trade_date=date(2025, 1, 3))])

    shares = [Decimal("33333333333.33333333"), Decimal("66666666666.66666666")]
    assert [lot.qty_remaining for lot in book.lots] == shares


@pytest.mark.parametrize("bad", ["0", "-1", "NaN", "Infinity", "0.000000001"])
def test_a_split_with_a_bad_quantity_is_refused(bad: str) -> None:
    for sizes in ((bad, "1"), ("1", bad)):
        with pytest.raises(ValueError):
            split(1, *sizes)


# In the smallest stored units: small numbers make rounding, full closes and oversells common.
SIZES = st.integers(1, 30) | st.integers(1, 10**12)
AMOUNTS = st.integers(0, 30) | st.integers(0, 10**12)


@given(AMOUNTS, st.lists(st.integers(1, 20), min_size=3, max_size=12), st.integers(0, 5))
@example(cost=2, parts=[3, 3, 3], kept=1)
def test_one_lot_sold_in_parts_never_has_a_negative_cost(
    cost: int, parts: list[int], kept: int
) -> None:
    bought = trade(0, "buy", str(sum(parts) + kept), str(Decimal(cost).scaleb(-6)))
    sells = [trade(n, "sell", str(part), "1") for n, part in enumerate(parts, 1)]

    for count in range(len(sells) + 1):
        book = match_fifo([bought, *sells[:count]])
        [lot] = book.lots
        assert 0 <= lot.cost_remaining <= lot.cost_total
        assert all(closure.cost >= 0 for closure in book.closures)
        assert sum((c.cost for c in book.closures), lot.cost_remaining) == lot.cost_total
        assert sum((c.qty for c in book.closures), lot.qty_remaining) == lot.qty_open
        if lot.status == "closed":
            assert lot.cost_remaining == 0


@st.composite
def histories(draw: st.DrawFn) -> list[Trade]:
    actions = draw(st.lists(st.sampled_from(["buy", "sell", "sell"]), max_size=25))
    return [
        trade(
            seq,
            action,
            str(Decimal(draw(SIZES)).scaleb(-8)),
            str(Decimal(draw(AMOUNTS)).scaleb(-6)),
            security_id=draw(st.sampled_from(["AAA", "BBB"])),
            trade_date=date(2024, 1, 1) + timedelta(days=30 * (seq // 2)),
        )
        for seq, action in enumerate(actions, 1)
    ]


@given(histories(), st.randoms(use_true_random=False))
def test_quantity_and_cost_are_conserved(trades: list[Trade], shuffle: random.Random) -> None:
    book = match_fifo(trades)
    by_id = {item.txn_id: item for item in trades}
    of_lot, of_sell = defaultdict(list), defaultdict(list)
    for closure in book.closures:
        of_lot[closure.open_txn_id].append(closure)
        of_sell[closure.close_txn_id].append(closure)
        assert closure.qty > 0
        assert closure.cost >= 0
        assert closure.proceeds >= 0
        assert closure.realized_pnl == closure.proceeds - closure.cost
        opened, sold = by_id[closure.open_txn_id], by_id[closure.close_txn_id]
        assert opened.security_id == sold.security_id
        assert opened.seq < sold.seq

    assert {lot.open_txn_id for lot in book.lots} == {x.txn_id for x in trades if x.action == "buy"}
    for lot in book.lots:
        closed, bought = of_lot[lot.open_txn_id], by_id[lot.open_txn_id]
        assert sum((c.qty for c in closed), lot.qty_remaining) == lot.qty_open == bought.qty
        assert sum((c.cost for c in closed), lot.cost_remaining) == lot.cost_total
        assert lot.cost_total == bought.net_amount
        assert lot.side == "long"  # However many shares were sold
        assert lot.qty_remaining >= 0
        assert 0 <= lot.cost_remaining <= lot.cost_total
        if lot.status == "closed":
            assert lot.qty_remaining == lot.cost_remaining == 0

    flags = {flag.txn_id: flag for flag in book.flags}
    for sell in (item for item in trades if item.action == "sell"):
        matched = sum((c.qty for c in of_sell[sell.txn_id]), ZERO)
        booked = sum((c.proceeds for c in of_sell[sell.txn_id]), ZERO)
        assert booked == quantize_money(sell.net_amount * matched / sell.qty)
        if flag := flags.get(sell.txn_id):
            assert flag.qty_unmatched is not None and flag.proceeds_unmatched is not None
            assert flag.qty_unmatched > 0
            matched, booked = matched + flag.qty_unmatched, booked + flag.proceeds_unmatched
        assert (matched, booked) == (sell.qty, sell.net_amount)

    shuffled = list(trades)
    shuffle.shuffle(shuffled)
    assert match_fifo(shuffled) == book


@given(AMOUNTS, st.lists(st.integers(1, 20), min_size=3, max_size=12), st.integers(0, 5))
@example(net=2, sizes=[3, 3, 3, 1], oversold=0)
def test_a_sell_over_many_lots_never_gives_one_negative_proceeds(
    net: int, sizes: list[int], oversold: int
) -> None:
    buys = [trade(n, "buy", str(size), "1") for n, size in enumerate(sizes, 1)]
    sell = trade(99, "sell", str(sum(sizes) + oversold), str(Decimal(net).scaleb(-6)))
    book = match_fifo([*buys, sell])

    assert all(closure.proceeds >= 0 for closure in book.closures)
    flagged = sum((flag.proceeds_unmatched or ZERO for flag in book.flags), ZERO)
    assert sum((c.proceeds for c in book.closures), flagged) == sell.net_amount


@st.composite
def split_histories(draw: st.DrawFn) -> tuple[list[Trade | Split], int]:
    """Trades and splits that fit, and the shares held at the end, in the smallest stored units."""
    events, held = list[Trade | Split](), 0
    for seq, kind in enumerate(draw(st.lists(st.sampled_from(["buy", "sell", "split"]))), 1):
        size, day = draw(SIZES), date(2024, 1, 1) + timedelta(days=30 * seq)
        qty = str(Decimal(size).scaleb(-8))
        if kind == "split" and held:
            events.append(split(seq, str(Decimal(held).scaleb(-8)), qty, trade_date=day))
            held = size
        elif kind != "split":
            amount = str(Decimal(draw(AMOUNTS)).scaleb(-6))
            events.append(trade(seq, kind, qty, amount, trade_date=day))
            held = held + size if kind == "buy" else max(held - size, 0)
    return events, held


@given(split_histories())
def test_a_split_changes_quantities_and_nothing_else(
    history: tuple[list[Trade | Split], int],
) -> None:
    events, held = history
    book = match_fifo(events)
    if any(flag.flag == "needs_review" for flag in book.flags):  # A lot had no shares left
        assert (book.lots, book.closures, len(book.flags)) == ([], [], 1)
        return
    assert sum((lot.qty_remaining for lot in book.lots), ZERO) == Decimal(held).scaleb(-8)
    buys = {event.txn_id: event for event in events if getattr(event, "action", "") == "buy"}
    assert {lot.open_txn_id for lot in book.lots} == set(buys)
    for lot in book.lots:
        bought = buys[lot.open_txn_id]
        assert isinstance(bought, Trade)
        assert (lot.open_date, lot.cost_total) == (bought.trade_date, bought.net_amount)
        costs = [c.cost for c in book.closures if c.open_txn_id == lot.open_txn_id]
        assert all(cost >= 0 for cost in [*costs, lot.cost_remaining])
        assert sum(costs, lot.cost_remaining) == lot.cost_total
        assert 0 <= lot.qty_remaining <= lot.qty_open
        assert lot.qty_remaining or not lot.cost_remaining


@given(histories(), st.integers(0, 25))
def test_a_split_gives_what_twice_the_shares_would_have_given(trades: list[Trade], at: int) -> None:
    trades = [replace(each, security_id="TEST", seq=2 * each.seq) for each in trades]
    before, after = trades[:at], trades[at:]
    then = match_fifo(before).lots
    held = sum((lot.qty_remaining for lot in then), ZERO)
    assume(held and (not after or before[-1].trade_date < after[0].trade_date))
    day = {"trade_date": before[-1].trade_date + timedelta(days=1), "seq": 1}
    book = match_fifo([*before, split(99, str(held), str(2 * held), **day), *after])
    expected = match_fifo([*(replace(x, qty=Qty(2 * x.qty)) for x in before), *after])

    # What was closed or flagged before the split keeps its old quantity
    early = {each.txn_id for each in before}
    gone = {lot.open_txn_id for lot in then if not lot.qty_remaining}

    def doubled(item: Any, field: str, was_before: bool) -> Any:
        return replace(item, **{field: getattr(item, field) * 2}) if was_before else item

    lots = [doubled(x, "qty_open", x.open_txn_id in gone) for x in book.lots]
    closures = [doubled(x, "qty", x.close_txn_id in early) for x in book.closures]
    flags = [doubled(x, "qty_unmatched", x.txn_id in early) for x in book.flags]
    assert LotBook(lots, closures, flags) == expected


def test_each_partial_close_takes_its_share_of_negative_opening_proceeds() -> None:
    """OP13: the first close takes 0.10 of the 0.30, not all of it."""
    events = [trade(1, "sell_to_open", "3", "-0.30")]
    events += [trade(n, "buy_to_close", "1", "1") for n in (2, 3, 4)]
    left = [match_fifo(events[:count]).lots[0].cost_remaining for count in (1, 2, 3, 4)]

    assert left == [Decimal(each) for each in ("-0.30", "-0.20", "-0.10", "0")]


@pytest.mark.parametrize("sign", [1, -1])
def test_the_cap_on_opening_proceeds_compares_sizes(sign: int) -> None:
    """2.00 x 0.99999999 / 3 rounds to 0.666667, but only 0.666666 is left. The same below zero."""
    sizes = [(2, "1"), (3, "1"), (4, "0.99999999")]
    closes = [trade(n, "buy_to_close", size, "1") for n, size in sizes]
    book = match_fifo([trade(1, "sell_to_open", "3", str(2 * sign)), *closes])

    parts = [sign * Decimal(each) for each in ("0.666667", "0.666667", "0.666666")]
    assert [closure.proceeds for closure in book.closures] == parts
    assert book.lots[0].qty_remaining == Decimal("0.00000001")
    assert book.lots[0].cost_remaining == 0


def test_a_short_lot_is_short_term_however_long_it_was_open() -> None:
    later = {"trade_date": date(2027, 1, 4)}
    trades = [trade(1, "sell_to_open", "1", "5"), trade(2, "buy_to_close", "1", "3", **later)]
    mirrored = [trade(1, "buy_to_open", "1", "5"), trade(2, "sell_to_close", "1", "3", **later)]

    assert [match_fifo(each).closures[0].term for each in (trades, mirrored)] == ["short", "long"]


def test_a_split_with_an_open_short_lot_is_flagged() -> None:
    """Until #190. The long lot alone would fit the split."""
    opens = [trade(1, "buy_to_open", "5", "50"), trade(2, "sell_to_open", "1", "9")]
    book = match_fifo([*opens, split(3, "5", "10", trade_date=date(2025, 1, 3))])

    assert book == LotBook([], [], [LotFlag("t3", None, None, "needs_review")])


MIRROR: dict[Action, Action] = {"sell_to_open": "buy_to_open", "buy_to_close": "sell_to_close"}


@st.composite
def short_histories(draw: st.DrawFn) -> list[Trade]:
    """Short lots opened and closed, with opening proceeds on both sides of zero."""
    kinds = st.sampled_from([("sell", 1), ("sell", -1), ("buy", 1), ("buy", 1)])
    trades = []
    for seq, (kind, sign) in enumerate(draw(st.lists(kinds, max_size=25)), 1):
        size, amount = str(Decimal(draw(SIZES)).scaleb(-8)), Decimal(draw(AMOUNTS)).scaleb(-6)
        action = "sell_to_open" if kind == "sell" else "buy_to_close"
        trades.append(trade(seq, action, size, str(sign * amount)))
    return trades


@given(short_histories())
def test_short_lots_add_up(trades: list[Trade]) -> None:
    book = match_fifo(trades)
    opens = {each.txn_id: each for each in trades if each.action == "sell_to_open"}
    assert {lot.open_txn_id for lot in book.lots} == set(opens)
    for lot in book.lots:
        closed = [each for each in book.closures if each.open_txn_id == lot.open_txn_id]
        opened, total = opens[lot.open_txn_id], lot.cost_total
        assert (lot.side, lot.qty_open, total) == ("short", opened.qty, opened.net_amount)
        assert sum((each.qty for each in closed), lot.qty_remaining) == lot.qty_open
        assert sum((each.proceeds for each in closed), lot.cost_remaining) == total
        for part in [lot.cost_remaining, *(each.proceeds for each in closed)]:
            assert min(total, ZERO) <= part <= max(total, ZERO)
        assert lot.qty_remaining >= 0
        assert lot.qty_remaining or not lot.cost_remaining

    for close in (each for each in trades if each.action == "buy_to_close"):
        parts = [each for each in book.closures if each.close_txn_id == close.txn_id]
        assert all(each.cost >= 0 and each.qty > 0 for each in parts)
        qty, paid = sum((x.qty for x in parts), ZERO), sum((x.cost for x in parts), ZERO)
        for flag in (each for each in book.flags if each.txn_id == close.txn_id):
            assert flag.qty_unmatched and flag.proceeds_unmatched is not None
            qty, paid = qty + flag.qty_unmatched, paid + flag.proceeds_unmatched
        assert (qty, paid) == (close.qty, close.net_amount)
    assert all(x.realized_pnl == x.proceeds - x.cost for x in book.closures)


@given(short_histories())
def test_a_short_lot_earns_what_the_same_trades_lose_on_the_long_side(trades: list[Trade]) -> None:
    """To the last digit. A buy can't have a negative cost, so the long side opens with the size of
    the amount, and the sign goes back on the opening part."""
    signs = {each.txn_id: -1 if each.net_amount < 0 else 1 for each in trades}
    mirrored = [
        replace(x, action=MIRROR[x.action], net_amount=Money(abs(x.net_amount))) for x in trades
    ]
    short, long = match_fifo(trades), match_fifo(mirrored)

    assert short.flags == long.flags
    expected = [(x.qty, signs[x.open_txn_id] * x.cost - x.proceeds) for x in long.closures]
    assert [(x.qty, x.realized_pnl) for x in short.closures] == expected


@given(short_histories(), short_histories(), st.randoms(use_true_random=False))
def test_long_and_short_lots_never_close_each_other(
    short: list[Trade], others: list[Trade], shuffle: random.Random
) -> None:
    """Both sides of one contract together give what each gives alone."""
    long = [
        replace(x, action=MIRROR[x.action], net_amount=Money(abs(x.net_amount)), txn_id=f"l{x.seq}")
        for x in others
    ]
    places = shuffle.sample(range(100), len(short) + len(long))
    seqs = [*sorted(places[: len(short)]), *sorted(places[len(short) :])]
    trades = [replace(x, seq=seq) for x, seq in zip([*short, *long], seqs, strict=True)]
    both, alone = match_fifo(trades), [match_fifo(short), match_fifo(long)]

    for name in ("lots", "closures", "flags"):
        parts = [each for book in alone for each in getattr(book, name)]
        assert sorted(getattr(both, name), key=repr) == sorted(parts, key=repr)
