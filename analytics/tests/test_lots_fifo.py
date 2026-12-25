"""The FIFO engine beyond the golden files F01-F16 (tests/golden/test_lots_fifo.py)."""

import random
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from analytics.lots import LotFlag, Trade, match_fifo
from analytics.money import Money, Qty, quantize_money

ZERO = Decimal(0)


def trade(number: int, kind: str, size: str, amount: str, **other: Any) -> Trade:
    values: dict[str, Any] = {
        "txn_id": f"t{number}",
        "security_id": "TEST",
        "trade_date": date(2025, 1, 2),
        "seq": number,
        "side": kind,
        "qty": Qty(Decimal(size)),
        "net_amount": Money(Decimal(amount)),
    }
    return Trade(**(values | other))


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
        {"side": "split"},
        {"qty": Decimal(0)},
        {"qty": Decimal(-1)},
        {"qty": Decimal("NaN")},
        {"qty": Decimal("Infinity")},
        {"qty": Decimal("0.000000001")},  # more digits than the database stores
        {"net_amount": Decimal("NaN")},
        {"net_amount": Decimal("0.0000001")},
        {"net_amount": Decimal(-1)},  # a buy can't have a negative cost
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
    sides = draw(st.lists(st.sampled_from(["buy", "sell", "sell"]), max_size=25))
    return [
        trade(
            seq,
            side,
            str(Decimal(draw(SIZES)).scaleb(-8)),
            str(Decimal(draw(AMOUNTS)).scaleb(-6)),
            security_id=draw(st.sampled_from(["AAA", "BBB"])),
            trade_date=date(2024, 1, 1) + timedelta(days=30 * (seq // 2)),
        )
        for seq, side in enumerate(sides, 1)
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

    assert {lot.open_txn_id for lot in book.lots} == {x.txn_id for x in trades if x.side == "buy"}
    for lot in book.lots:
        closed, bought = of_lot[lot.open_txn_id], by_id[lot.open_txn_id]
        assert sum((c.qty for c in closed), lot.qty_remaining) == lot.qty_open == bought.qty
        assert sum((c.cost for c in closed), lot.cost_remaining) == lot.cost_total
        assert lot.cost_total == bought.net_amount
        assert lot.qty_remaining >= 0
        assert 0 <= lot.cost_remaining <= lot.cost_total
        if lot.status == "closed":
            assert lot.qty_remaining == lot.cost_remaining == 0

    flags = {flag.txn_id: flag for flag in book.flags}
    for sell in (item for item in trades if item.side == "sell"):
        matched = sum((c.qty for c in of_sell[sell.txn_id]), ZERO)
        booked = sum((c.proceeds for c in of_sell[sell.txn_id]), ZERO)
        assert booked == quantize_money(sell.net_amount * matched / sell.qty)
        if flag := flags.get(sell.txn_id):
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
    flagged = sum((flag.proceeds_unmatched for flag in book.flags), ZERO)
    assert sum((c.proceeds for c in book.closures), flagged) == sell.net_amount
