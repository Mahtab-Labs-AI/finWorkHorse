"""Ticker changes beyond the golden files T01-T10 (tests/golden/test_lots_renames.py)."""

from dataclasses import replace
from datetime import date, timedelta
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
TO_B = TickerChange("A", "B", DAY)
BOUGHT = row("buy", security_id="A")


def on(day: date, kind: str, security_id: str, **other: Any) -> StoredTransaction:
    return row(kind, trade_date=day, security_id=security_id, **other)


def flags(rows: Rows, *changes: TickerChange) -> list[tuple[str | None, str]]:
    return [(flag.security_id, flag.reason) for flag in build_lots(rows, changes).flags]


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
