"""Comparing a file with the saved rows (#51). Conventions: fixtures/imports/compare/README.md."""

import json
from collections import Counter
from dataclasses import astuple
from datetime import date, timedelta
from pathlib import Path
from time import perf_counter

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from api.importers.compare import Comparison, SavedRow, compare
from api.importers.mapping import can_match
from api.importers.rows import ParsedFile
from api.importers.schwab import read_schwab
from api.tests.importers.test_schwab import file

FIXTURES = Path(__file__).parents[2] / "fixtures" / "imports" / "compare"
CASES = [f"C{n:02d}" for n in range(1, 7)]


def parse(case: str, name: str) -> ParsedFile:
    words = FIXTURES / case / "words.json"
    matched = json.loads(words.read_text()) if name == "second" and words.exists() else None
    return read_schwab((FIXTURES / case / f"{name}.csv").read_bytes(), words=matched)


def saved(parsed: ParsedFile, lines: set[int] | None = None) -> list[SavedRow]:
    """The rows of a file as the database gives them back, or only those that start on `lines`."""
    rows = []
    for item in parsed.transactions:
        if lines is None or item.lines[0] in lines:
            days, numbers = (item.trade_date, item.posted_date), (item.qty, item.price, item.fees)
            row = SavedRow(
                item.row_hash, item.broker_label, item.symbol, *days, *numbers, item.amount
            )
            rows.append(row)
    for line in parsed.review:
        if (lines is None or line.line in lines) and (facts := line.facts) and line.row_hash:
            label = line.cells[1] if can_match(line.cells[1]) else None
            days, numbers = (facts.trade_date, facts.posted_date), (facts.qty, facts.price)
            amount = facts.amount or 0
            rows.append(
                SavedRow(line.row_hash, label, facts.symbol, *days, *numbers, facts.fees, amount)
            )
    return rows


def as_json(found: Comparison) -> dict[str, object]:
    return {
        "new": list(found.new),
        "known": list(found.known),
        "questions": [[*astuple(item)[:3], list(item.lines)] for item in found.questions],
        "missing": found.missing,
        "stops": list(found.stops),
    }


@pytest.mark.parametrize("case", CASES)
def test_compare_golden(case: str) -> None:
    for order, expected in json.loads((FIXTURES / case / "expected.json").read_text()).items():
        name, before = order.split(" after ")
        found = compare(parse(case, name), saved(parse(case, before)))
        assert as_json(found) == expected, order


@pytest.mark.parametrize("name", ["first", "second"])
@pytest.mark.parametrize("case", CASES)
def test_the_same_file_twice_changes_nothing(case: str, name: str) -> None:
    parsed = parse(case, name)
    first, again = compare(parsed, []), compare(parsed, saved(parsed))
    assert (first.known, first.questions, first.missing) == ((), (), 0)
    assert (again.known, again.new, again.questions, again.missing) == (first.new, (), (), 0)


def test_nothing_private_is_in_a_result() -> None:
    row = ["06/10/2026", "Payee Jane Example", "", "PRIVATE TEXT", "", "", "", "$1.00"]
    before = saved(read_schwab(file([*row[:1], "Payee John Example", *row[2:]])))
    parsed = read_schwab(file(row))
    found = compare(parsed, before)
    assert as_json(found)["questions"] == [["hidden", None, None, [2]]]
    shown = repr((found, before, parsed.review)).lower()
    assert "example" not in shown
    assert "private" not in shown


def cash(action: str) -> list[str]:
    return ["06/10/2026", action, "ALDX", "X", "", "", "", "$1.00"]


def test_one_more_equal_row_than_was_saved_is_new() -> None:
    old, new = cash("Cash Dividend"), cash("Qualified Dividend")
    found = compare(read_schwab(file(new, new)), saved(read_schwab(file(old))))
    assert as_json(found)["questions"] == [["action", "Cash Dividend", "Qualified Dividend", [3]]]
    assert found.new == (2,)


def test_a_saved_sale_is_compared_with_a_row_in_review() -> None:
    """Saved with a sign, and as OAK.B. In review it has the file's numbers and OAK/B."""
    sale = ["06/10/2026 as of 06/09/2026", "Sell", "OAK/B", "X", "10", "$5.00", "", "$50.00"]
    parsed = read_schwab(file([sale[0], "Sold", *sale[2:]]))
    found = compare(parsed, saved(read_schwab(file(sale))))
    assert as_json(found)["questions"] == [["action", "Sell", "Sold", [2]]]


def test_two_words_that_cannot_be_shown_are_never_taken_as_equal() -> None:
    old, new = cash("Payee Jane Example"), cash("Payee John Example")
    found = compare(read_schwab(file(new, old)), saved(read_schwab(file(old))))
    assert (as_json(found)["questions"], found.known) == ([["action", None, None, [2]]], (3,))


def test_thousands_of_equal_rows_are_compared_at_once() -> None:
    parsed = read_schwab(
        file(*[["06/10/2026", "Cash Dividend", "ALDX", "X", "", "", "", "$1"]] * 3000)
    )
    start = perf_counter()
    found = compare(parsed, saved(parsed)[:1500])
    assert (len(found.new), len(found.known), found.questions) == (1500, 1500, ())
    assert perf_counter() - start < 5


DAY = date(2026, 6, 1)
# Few values, so that equal rows and rows that differ in one value are common
ROWS = st.lists(
    st.tuples(
        st.integers(0, 3),  # Posted on this day
        st.integers(0, 1),  # Days from the trade to the posting
        st.sampled_from(["Buy", "Cash Dividend", "Qualified Dividend", "Example Action"]),
        st.sampled_from(["ALDX", "BIRX"]),
        st.integers(1, 2),
    ),
    max_size=14,
)


def line(row: tuple[int, int, str, str, int]) -> list[str]:
    posted, late, action, symbol, qty = row
    day = DAY + timedelta(posted)
    text = f"{day:%m/%d/%Y}" + (f" as of {day - timedelta(1):%m/%d/%Y}" if late else "")
    if action == "Buy":
        return [text, action, symbol, "X", str(qty), "$5.00", "", f"-${qty * 5}.00"]
    return [text, action, symbol, "X", "", "", "", f"${qty}.00"]


@settings(max_examples=300, deadline=None)
@given(ROWS, st.lists(st.tuples(st.integers(0, 3), st.integers(0, 14)), max_size=5))
def test_overlapping_files_in_any_order_give_the_same_rows_as_one(
    rows: list[tuple[int, int, str, str, int]], cuts: list[tuple[int, int]]
) -> None:
    """An export starts at the start of a day, and ends when it was made: also within a day. Every
    row here is real, so each question's answer is "another one, add it"."""
    history = [line(row) for row in sorted(rows, key=lambda row: row[0])]
    stored: list[SavedRow] = []
    for first_day, end in [*cuts, (0, len(rows))]:
        start = sum(row[0] < first_day for row in rows)
        if start >= min(end, len(rows)):
            continue
        parsed = read_schwab(file(*reversed(history[start:end])))
        found = compare(parsed, stored)
        added = {*found.new, *(row for item in found.questions for row in item.lines)}
        assert len(added) + len(found.known) == min(end, len(rows)) - start
        stored += saved(parsed, added)
    whole = saved(read_schwab(file(*reversed(history)))) if rows else []
    assert Counter(stored) == Counter(whole)
