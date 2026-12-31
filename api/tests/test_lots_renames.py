"""Ticker changes beyond the golden files T01-T18 (tests/golden/test_lots_renames.py)."""

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from analytics.lots import TickerChange
from api.lots.stored import StoredTransaction, build_lots
from api.tests.test_lots_stored import row, split

type Rows = list[StoredTransaction]
DAY = date(2025, 6, 2)
TO_B, B_TO_C = TickerChange("A", "B", DAY), TickerChange("B", "C", date(2025, 7, 1))
BOUGHT = row("buy", security_id="A")


def on(day: date, kind: str, security_id: str, **other: Any) -> StoredTransaction:
    return row(kind, trade_date=day, security_id=security_id, **other)


def flags(rows: Rows, *changes: TickerChange) -> list[tuple[str | None, str]]:
    return [(flag.security_id, flag.reason) for flag in build_lots(rows, changes).flags]


@pytest.mark.parametrize("kind", ["reorganization", "return_of_capital", "transfer_out", "other"])
def test_a_row_that_cannot_be_placed_on_the_first_day_withholds_the_new_ticker(kind: str) -> None:
    rows = [BOUGHT, on(DAY, kind, "A")]
    assert build_lots(rows, [TO_B]).lots == []
    assert flags(rows, TO_B) == [("A", "unsupported_type"), ("B", "ticker_change")]
    # In a chain, the shares are under the last ticker by now
    assert flags(rows, TO_B, B_TO_C) == [("A", "unsupported_type"), ("C", "ticker_change")]


@pytest.mark.parametrize("kind", ["dividend", "interest", "fee"])
@pytest.mark.parametrize(("day", "ticker"), [(DAY, "A"), (date(2025, 5, 1), "B")])
def test_cash_never_withholds_a_ticker(kind: str, day: date, ticker: str) -> None:
    results = build_lots([BOUGHT, on(day, kind, ticker, qty=None)], [TO_B])
    assert ([lot.security_id for lot in results.lots], results.flags) == (["B"], [])


def test_every_row_that_does_not_fit_is_flagged_once() -> None:
    """The user needs to see all of them, whatever else is wrong with one."""
    early = on(date(2025, 5, 1), "buy", "B", txn_id="early")
    results = build_lots([BOUGHT, early, on(date(2025, 5, 2), "transfer_in", "B")], [TO_B])
    assert results.lots == []
    assert [(flag.txn_id, flag.reason) for flag in results.flags] == [
        ("transfer_in-1", "unsupported_type"),
        ("early", "ticker_change"),
        ("transfer_in-1", "ticker_change"),
    ]


CHAIN = [
    TickerChange(old, new, date(2025, month, 1))
    for old, new, month in (("A", "B", 3), ("B", "C", 5), ("C", "D", 7))
]


@pytest.mark.parametrize(("ticker", "month"), [("B", 2), ("C", 2), ("C", 4), ("D", 6)])
def test_another_company_is_noticed_at_every_ticker_of_a_chain(ticker: str, month: int) -> None:
    other = on(date(2025, month, 1), "buy", ticker, txn_id="other")
    assert build_lots([BOUGHT, other], CHAIN).lots == []
    assert flags([BOUGHT, other], *CHAIN) == [("D", "ticker_change")]


OTHER = row("buy", txn_id="other", seq=2, security_id="X")


def test_a_merger_is_noticed_even_if_the_ticker_changes_again() -> None:
    merged = TickerChange("X", "C", date(2025, 6, 1))
    assert flags([BOUGHT, OTHER], *CHAIN, merged) == [("D", "ticker_change")]


def test_two_companies_can_have_a_ticker_one_after_the_other() -> None:
    """X takes B on the day that the first company gives it up, and gives it up later too."""
    second = [TickerChange("X", "B", date(2025, 5, 1)), TickerChange("B", "E", date(2025, 9, 1))]
    results = build_lots([BOUGHT, OTHER], [*second, *CHAIN])
    assert ([lot.security_id for lot in results.lots], results.flags) == (["D", "E"], [])


def test_the_stock_of_an_assigned_option_is_renamed_too() -> None:
    option = {"asset_type": "option", "underlying_id": "A"}
    before = on(date(2025, 5, 1), "option_assignment", "PUT", **option)
    assert flags([BOUGHT, before], TO_B) == [
        ("PUT", "unsupported_type"),
        ("B", "unsupported_type"),
    ]


@pytest.mark.parametrize("day", [DAY, date(2025, 9, 1)], ids=["first day", "later"])
def test_a_split_that_does_not_fit_withholds_the_last_ticker_and_no_other(day: date) -> None:
    """The shares of A are under C by now. D and E have nothing to do with it."""
    other = TickerChange("D", "E", DAY)
    rows = [
        BOUGHT,
        row("buy", txn_id="other", seq=2, security_id="D"),
        split(security_id="A", trade_date=day),
    ]
    results = build_lots(rows, [other, B_TO_C, TO_B])
    assert [lot.security_id for lot in results.lots] == ["E"]
    assert [(flag.security_id, flag.reason) for flag in results.flags] == [
        ("C", "ticker_change"),
        ("A", "needs_review"),
    ]


LATER = date(2025, 9, 1)
NEW_COMPANY = on(date(2025, 8, 1), "buy", "A", txn_id="new", qty=Decimal(20))


@pytest.mark.parametrize(("before", "withheld"), [(20, False), (10, True), (30, True)])
def test_a_later_split_must_find_the_shares_of_the_new_company(before: int, withheld: bool) -> None:
    """10 are the shares that moved, and 30 are both together."""
    rows = [BOUGHT, NEW_COMPANY, split(before, 5, security_id="A", trade_date=LATER)]
    assert (("B", "ticker_change") in flags(rows, TO_B)) == withheld
    assert ("B" in {lot.security_id for lot in build_lots(rows, [TO_B]).lots}) != withheld


@pytest.mark.parametrize("bought_before", [True, False])
def test_a_later_action_fits_if_the_old_ticker_has_shares_then(bought_before: bool) -> None:
    """One bought on the same day doesn't count: an action comes before the trades of its day."""
    new = NEW_COMPANY if bought_before else replace(NEW_COMPANY, trade_date=LATER, seq=1)
    rows = [BOUGHT, new, on(LATER, "return_of_capital", "A", seq=2)]
    expected = [("A", "unsupported_type")]
    assert flags(rows, TO_B) == expected + ([] if bought_before else [("B", "ticker_change")])


def test_the_new_company_can_change_its_ticker_too() -> None:
    """Its 20 shares fit. That D was a third company until then is no reason to doubt B."""
    third = on(date(2025, 8, 4), "buy", "D", txn_id="third")
    rows = [BOUGHT, NEW_COMPANY, third, split(20, 5, security_id="A", trade_date=LATER)]
    results = build_lots(rows, [TO_B, TickerChange("A", "D", date(2025, 12, 1))])
    assert [lot.security_id for lot in results.lots] == ["B"]
    assert [(flag.txn_id, flag.security_id) for flag in results.flags] == [("third", "D")]


@pytest.mark.parametrize("kind", ["buy_to_open", "sell_to_close", "sell_to_open", "buy_to_close"])
def test_every_kind_of_purchase_and_sale_can_be_the_new_company(kind: str) -> None:
    trade = on(date(2025, 8, 1), kind, "A", qty=Decimal(20 if kind.startswith("buy") else -20))
    assert flags([BOUGHT, trade], TO_B) == [("A", "unsupported_type")]
    # Only a purchase that opens gives shares that a later action can be about
    rows = [BOUGHT, trade, on(LATER, "return_of_capital", "A")]
    assert (("B", "ticker_change") in flags(rows, TO_B)) == (kind != "buy_to_open")


def test_the_shares_are_counted_in_the_order_of_the_lots() -> None:
    """The times say 20 bought, then 5 sold. An option without a time must not undo that."""
    at = datetime(2025, 8, 1, 14, tzinfo=UTC)
    bought = replace(NEW_COMPANY, seq=2, executed_at=at)
    sold = replace(bought, txn_id="sold", type="sell", seq=1, qty=Decimal(-5))
    sold = replace(sold, executed_at=at + timedelta(hours=1))
    option = on(at.date(), "buy_to_open", "PUT", seq=3, asset_type="option")
    rows = [BOUGHT, sold, bought, option, split(15, 15, security_id="A", trade_date=LATER)]
    assert flags(rows, TO_B) == [("PUT", "unsupported_type")]


@pytest.mark.parametrize("stock", ["A", "B"])
@pytest.mark.parametrize("day", [date(2025, 5, 1), DAY, LATER])
def test_an_option_on_either_ticker_of_a_change_gets_no_lots(stock: str, day: date) -> None:
    """Also one written under the old ticker after the change. It can be another company's."""
    put = {"asset_type": "option", "underlying_id": stock, "underlying_type": "stock"}
    written = on(day, "sell_to_open", "PUT", qty=Decimal(-1), amount=Decimal(150), seq=3, **put)
    results = build_lots([BOUGHT, written], [TO_B])
    assert [lot.security_id for lot in results.lots] == ["B"]
    assert flags([BOUGHT, written], TO_B) == [("PUT", "ticker_change")]


def test_an_old_ticker_that_was_given_up_twice_can_mean_the_shares_of_either_change() -> None:
    again = TickerChange("A", "D", date(2025, 8, 1))
    late = split(security_id="A", trade_date=LATER)
    assert build_lots([BOUGHT, late], [TO_B, again]).lots == []
    assert flags([BOUGHT, late], TO_B, again) == [
        ("B", "ticker_change"),
        ("D", "ticker_change"),
        ("A", "needs_review"),
    ]


@pytest.mark.parametrize("kind", ["transfer_out", "reorganization"])
@pytest.mark.parametrize(("qty", "withheld"), [(-20, False), (-30, True)])
def test_no_more_shares_can_leave_than_the_new_company_has(
    kind: str, qty: int, withheld: bool
) -> None:
    """30 are those of both companies."""
    rows = [BOUGHT, NEW_COMPANY, on(LATER, kind, "A", qty=Decimal(qty))]
    assert (("B", "ticker_change") in flags(rows, TO_B)) == withheld


def test_an_assignment_can_name_the_stock_itself() -> None:
    rows = [BOUGHT, on(LATER, "option_assignment", "A")]
    assert flags(rows, TO_B) == [("A", "unsupported_type"), ("B", "ticker_change")]


@pytest.mark.parametrize("new_company", [True, False])
def test_an_assigned_option_on_the_old_ticker_needs_shares_there(new_company: bool) -> None:
    put = on(LATER, "option_assignment", "PUT", asset_type="option", underlying_id="A")
    booked = on(LATER, "buy", "A", txn_id="booked", seq=2)
    found = flags([BOUGHT, *[NEW_COMPANY][:new_company], put, booked], TO_B)
    expected = [("PUT", "unsupported_type"), ("A", "unsupported_type")]
    assert found == expected + ([] if new_company else [("B", "ticker_change")])


@pytest.mark.parametrize(("before", "withheld"), [(20, False), (15, True)])
def test_shares_that_were_never_held_do_not_count(before: int, withheld: bool) -> None:
    """5 are sold without a purchase. The new company starts at none, not at -5."""
    sold = on(date(2025, 7, 1), "sell", "A", qty=Decimal(-5), amount=Decimal(50))
    rows = [BOUGHT, sold, NEW_COMPANY, split(before, 5, security_id="A", trade_date=LATER)]
    results = build_lots(rows, [TO_B])
    assert ("B" not in {lot.security_id for lot in results.lots}) == withheld
    assert ("A", "insufficient_lots") in flags(rows, TO_B) or withheld


@pytest.mark.parametrize(("before", "withheld"), [(21, False), (20, True)])
def test_a_withheld_old_ticker_still_counts_its_shares(before: int, withheld: bool) -> None:
    """A has no lots because of the reinvested dividend, but the share it brought is known."""
    reinvested = on(date(2025, 8, 15), "dividend_reinvestment", "A", qty=Decimal(1))
    rows = [BOUGHT, NEW_COMPANY, reinvested, split(before, 5, security_id="A", trade_date=LATER)]
    results = build_lots(rows, [TO_B])
    assert [lot.security_id for lot in results.lots] == ([] if withheld else ["B"])
    assert (("B", "ticker_change") in flags(rows, TO_B)) == withheld


PUT = {"asset_type": "option", "underlying_id": "A"}


@pytest.mark.parametrize(("qty", "withheld"), [(20, False), (0, True), (-20, True), (None, True)])
def test_shares_that_are_transferred_in_are_a_purchase(qty: int | None, withheld: bool) -> None:
    """The new company starts with them, so its next split fits too."""
    came = on(date(2025, 8, 1), "transfer_in", "A", qty=None if qty is None else Decimal(qty))
    after = split(20, 5, security_id="A", trade_date=LATER)
    found = build_lots([BOUGHT, came, after], [TO_B]).flags
    flagged = [flag.txn_id for flag in found if flag.reason == "ticker_change"]
    assert flagged == ([came.txn_id, after.txn_id] if withheld else [])


@pytest.mark.parametrize("new_company", [True, False])
def test_a_reinvested_dividend_needs_shares_that_paid_it(new_company: bool) -> None:
    """Without any under the old ticker, those that moved may have paid it, and got the new ones."""
    reinvested = on(LATER, "dividend_reinvestment", "A", qty=Decimal("0.5"))
    found = flags([BOUGHT, *[NEW_COMPANY][:new_company], reinvested], TO_B)
    assert found == [("A", "unsupported_type"), ("B", "ticker_change")][: 1 if new_company else 2]


BRINGS, TAKES = {("buy", True), ("buy", False)}, {("sell", True)}


@pytest.mark.parametrize("held", [True, False])
@pytest.mark.parametrize(
    ("kind", "right", "fitting"),
    [
        ("option_assignment", "P", BRINGS),
        ("option_exercise", "C", BRINGS),
        ("option_assignment", "C", TAKES),
        ("option_exercise", "P", TAKES),
        ("option_assignment", None, {("buy", True), ("sell", True)}),
    ],
)
def test_an_option_belongs_to_the_ticker_that_its_shares_are_booked_under(
    kind: str, right: str | None, fitting: set[tuple[str, bool]], held: bool
) -> None:
    """Whether another company's shares are held under the old ticker says nothing about whose
    option it was. They are only needed if shares are taken away."""
    option = on(LATER, kind, "OPTION", **PUT, option_right=right)

    def withheld(*shares: StoredTransaction) -> bool:
        rows = [BOUGHT, *[NEW_COMPANY][:held], option, *shares]
        return ("B", "ticker_change") in flags(rows, TO_B)

    assert withheld()
    for side in ("buy", "sell"):
        booked = on(LATER, side, "A", txn_id="booked", seq=2)
        assert withheld(booked) != ((side, held) in fitting)
        assert withheld(replace(booked, security_id="B"))
        assert withheld(replace(booked, trade_date=LATER + timedelta(days=1)))


def test_the_users_word_counts_only_for_its_own_change_and_row() -> None:
    again = TickerChange("A", "D", date(2025, 8, 1))
    late, later = (
        on(date(2025, month, 1), "return_of_capital", "A", txn_id=f"paid-{month}", qty=None)
        for month in (9, 10)
    )
    confirmed = replace(TO_B, other_company=frozenset({late.txn_id}))
    assert flags([BOUGHT, late], confirmed, again)[1:] == [("D", "ticker_change")]
    assert flags([BOUGHT, late, later], confirmed)[2:] == [("B", "ticker_change")]


def test_the_users_word_changes_nothing_if_the_row_does_not_need_it() -> None:
    """Neither for a trade, a row that fits or one before the first day, nor for an unknown row."""
    early = on(date(2025, 5, 2), "buy", "B", txn_id="early")
    fitting = split(20, 5, security_id="A", trade_date=LATER)
    rows = [BOUGHT, NEW_COMPANY, fitting]
    every = replace(TO_B, other_company=frozenset({*(x.txn_id for x in rows), "early", "gone"}))
    assert build_lots(rows, [every]) == build_lots(rows, [TO_B])
    assert build_lots([*rows, early], [every]) == build_lots([*rows, early], [TO_B])
    assert flags([*rows, early], every) == [("B", "ticker_change")]


@pytest.mark.parametrize("order", [1, -1])
def test_on_a_day_with_two_changes_all_shares_leave_before_any_arrive(order: int) -> None:
    """A becomes B on the day that B becomes C. The split finds the 10 of A, not all 30 or none."""
    rows = [
        BOUGHT,
        row("buy", txn_id="other", seq=2, security_id="B", qty=Decimal(20)),
        split(10, 5, security_id="B", trade_date=LATER),
    ]
    results = build_lots(rows, [TO_B, TickerChange("B", "C", DAY)][::order])
    assert [(lot.security_id, int(lot.qty_remaining)) for lot in results.lots] == [
        ("B", 15),
        ("C", 20),
    ]
    assert results.flags == []


def test_an_option_assigned_on_the_new_ticker_before_the_first_day_does_not_fit() -> None:
    option = on(date(2025, 5, 1), "option_assignment", "OPTION", **PUT | {"underlying_id": "B"})
    assert flags([BOUGHT, option], TO_B)[2:] == [("B", "ticker_change")]


def test_a_ticker_that_comes_back_is_one_security() -> None:
    """Its split is checked against all its shares, and is about no other ticker."""
    back = TickerChange("B", "A", date(2025, 7, 1))
    fitting = split(security_id="A", trade_date=LATER)
    assert flags([BOUGHT, fitting], TO_B, back) == []
    assert flags([BOUGHT, replace(fitting, qty_before=Decimal(5))], TO_B, back) == [
        ("A", "needs_review")
    ]


@pytest.mark.parametrize(
    "other",
    [TickerChange("A", "C", DAY), TickerChange("C", "B", DAY)],
    ids=["one ticker becomes two", "two tickers become one"],
)
def test_two_changes_that_contradict_each_other_are_refused(other: TickerChange) -> None:
    with pytest.raises(ValueError, match="on the same day"):
        build_lots([BOUGHT], [TO_B, other])


def test_a_ticker_cannot_change_into_itself() -> None:
    with pytest.raises(ValueError, match="itself"):
        TickerChange("A", "A", DAY)


KINDS = st.sampled_from(["buy", "sell", "split", "new company"])
STEPS = st.lists(st.tuples(st.integers(0, 45), KINDS, st.integers(1, 50)))


@st.composite
def renamed_histories(draw: st.DrawFn) -> tuple[Rows, Rows, list[TickerChange]]:
    """One security under up to four tickers in a row, the same rows under the last ticker from the
    start, and the changes in any order. Another company takes over each old ticker."""
    first = sorted(draw(st.sets(st.integers(1, 40), max_size=3)))
    names = [f"N{number}" for number in range(len(first) + 1)]
    days = [date(2024, 1, 1) + timedelta(days=30 * number) for number in range(46)]
    shown, expected, held = list[StoredTransaction](), list[StoredTransaction](), 0
    steps = sorted(draw(STEPS), key=lambda step: (step[0], step[1] != "split"))  # Splits first
    for seq, (number, kind, size) in enumerate(steps, 1):
        past = sum(each <= number for each in first)
        when: dict[str, Any] = {"txn_id": f"t{seq}", "trade_date": days[number], "seq": seq}
        if kind == "new company":
            if past:
                other = row("buy", security_id=names[size % past], **when)
                shown.append(other)
                expected.append(other)
            continue
        if kind == "split":
            if held in (0, size):
                continue
            made, held = split(held, size - held, **when), size
        else:
            qty = size if kind == "buy" else -size
            made = row(kind, qty=Decimal(qty), amount=Decimal(-7 * qty), **when)
            held = max(held + qty, 0)
        shown.append(replace(made, security_id=names[past]))
        expected.append(replace(made, security_id=names[-1]))
    changes = [TickerChange(names[n], names[n + 1], days[each]) for n, each in enumerate(first)]
    return shown, expected, draw(st.permutations(changes))


@given(renamed_histories())
def test_the_lots_are_those_of_a_ticker_that_never_changed(
    history: tuple[Rows, Rows, list[TickerChange]],
) -> None:
    shown, expected, changes = history
    assert build_lots(shown, changes) == build_lots(expected)
