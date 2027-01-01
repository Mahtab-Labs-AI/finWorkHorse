"""Comparing a file with the saved rows (#51). Conventions: fixtures/imports/compare/README.md."""

import cProfile
import json
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict
from datetime import date, timedelta
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from api.importers.compare import SavedRow, compare
from api.importers.rows import ParsedFile
from api.importers.schwab import WORDS, read_schwab
from api.tests.importers.test_schwab import file

FIXTURES = Path(__file__).parents[2] / "fixtures" / "imports" / "compare"
CASES = [f"C{n:02d}" for n in range(1, 6)]
MATCHED = {"Bought": "Buy"}
BOTH = MATCHED | {"Purchased": "Buy"}


def parse(case: str, name: str) -> ParsedFile:
    data = (FIXTURES / case / f"{name}.csv").read_bytes()
    return read_schwab(data, words=MATCHED if (case, name) == ("C03", "second") else None)


def saved(parsed: ParsedFile, lines: tuple[int, ...] | None = None) -> list[SavedRow]:
    """The rows of a file as the database gives them back, or only those that start on `lines`."""
    rows = {}
    for item in parsed.transactions:
        days = item.trade_date, item.posted_date
        rows[item.lines[0]] = SavedRow(item.row_hash, item.broker_label, *days)
    for row in parsed.review:
        if row.can_save and row.posted_date and row.row_hash:
            # An action that the app doesn't know could be private text, so it isn't saved (#297)
            label = row.cells[1] if row.cells[1] in WORDS.known else None
            rows[row.line] = SavedRow(row.row_hash, label, row.posted_date, row.posted_date)
    return [row for line, row in rows.items() if lines is None or line in lines]


@pytest.mark.parametrize("case", CASES)
def test_compare_golden(case: str) -> None:
    for order, expected in json.loads((FIXTURES / case / "expected.json").read_text()).items():
        name, before = order.split(" after ")
        found = compare(parse(case, name), saved(parse(case, before)))
        assert json.loads(json.dumps(asdict(found))) == expected, order


@pytest.mark.parametrize("name", ["first", "second"])
@pytest.mark.parametrize("case", CASES)
def test_the_same_file_twice_changes_nothing(case: str, name: str) -> None:
    parsed = parse(case, name)
    first, again = compare(parsed, []), compare(parsed, saved(parsed))
    assert (first.known, first.missing) == ((), 0)
    assert (again.known, again.new, again.missing) == (first.new, (), 0)


def buy(action: str, day: str = "06/10/2026") -> list[str]:
    return [day, action, "ALDX", "X", "10", "$5.00", "", "-$50.00"]


@pytest.mark.parametrize("before", [[], ["Buy"], ["Buy", "Bought"]])
@pytest.mark.parametrize("after", [[], ["Buy"]])
def test_a_row_saved_without_its_action_is_found_again(before: list[str], after: list[str]) -> None:
    """Also after the user matched the action, and next to an equal row that always had it."""
    actions = [*after, "Bought", *before]
    data = file(*map(buy, actions))
    rows = saved(read_schwab(data))
    assert [row.label for row in rows].count(None) == actions.count("Bought")
    for words in (None, MATCHED):
        found = compare(read_schwab(data, words=words), rows)
        assert (found.new, len(found.known), found.missing) == ((), len(actions), 0)
    # One more purchase on that day is still new
    more = read_schwab(file(buy("Buy"), *map(buy, actions)), words=MATCHED)
    assert (len(compare(more, rows).new), len(compare(more, rows).known)) == (1, len(actions))


def test_two_words_that_are_matched_at_different_times() -> None:
    old, new = buy("Purchased"), buy("Bought")
    before = saved(read_schwab(file(old)))
    before += saved(read_schwab(file(new, old), words=MATCHED), (2,))
    found = compare(read_schwab(file(new, old), words=BOTH), before)
    assert (found.new, found.known, found.missing) == ((), (2, 3), 0)


def test_a_row_is_missing_on_its_posted_date() -> None:
    """Or on its trade date, if it was saved before there were posted dates."""
    trade, posted = date(2026, 6, 10), date(2026, 6, 11)
    rows = [SavedRow("a", "Buy", trade, posted), SavedRow("b", "Buy", trade, None)]
    for day, missing in (("06/10/2026", rows[1:]), ("06/11/2026", rows[:1])):
        parsed = read_schwab(file(buy("Buy", day)))
        assert [compare(parsed, [row]).missing for row in rows] == [row in missing for row in rows]


@pytest.mark.parametrize("meaning", ["dividend", "Cash Dividend"])
def test_a_payment_without_an_amount_stops_the_file_unless_it_is_saved(meaning: str) -> None:
    data = file(["06/10/2026", "Example Dividend", "ALDX", "X", "", "", "", ""])
    unknown, matched = read_schwab(data), read_schwab(data, words={"Example Dividend": meaning})
    assert compare(unknown, []).new == compare(matched, []).stops == (2,)
    found = compare(matched, saved(unknown))
    assert (found.new, found.known, found.missing, found.stops) == ((), (2,), 0, ())


@pytest.mark.parametrize("change", [str, str.upper])
def test_a_saved_split_is_found_when_its_lines_are_apart(change: Callable[[str], str]) -> None:
    top, new, old = (FIXTURES / "C02" / "first.csv").read_text().splitlines()
    apart = "\n".join([top, new, new.replace("ALDX", "GUMX"), old])
    data = apart.replace("Reverse Split", change("Reverse Split")).encode()
    found = compare(read_schwab(data), saved(parse("C02", "first")))
    assert (found.new, found.known, found.missing) == ((3,), (2, 4), 0)


def test_two_spellings_of_which_one_is_matched_are_two_rows() -> None:
    both = file(buy("BOUGHT"), buy("Bought"))
    parsed = read_schwab(both, words=MATCHED)
    for before, new in ((file(buy("Bought")), 1), (both, 0)):
        found = compare(parsed, saved(read_schwab(before)))
        assert (len(found.new), len(found.known), found.missing) == (new, 2 - new, 0)


def test_nothing_private_is_printed() -> None:
    row = [*buy("Wire to Jane Example")[:3], "PRIVATE TEXT", *buy("")[4:]]
    parsed = read_schwab(file(row))
    shown = repr((compare(parsed, saved(parsed)), saved(parsed), parsed)).lower()
    assert not re.search("example|private|wire", shown)


def test_the_work_grows_with_the_rows_and_not_with_their_square() -> None:
    """Counts calls and not seconds, so that a busy computer can't fail it."""
    data = file(*[buy("Buy")] * 1500, buy("Bought"))
    parsed, before = read_schwab(data, words=MATCHED), saved(read_schwab(data))
    with cProfile.Profile() as profile:
        found = compare(parsed, before)
    assert (len(found.new), len(found.known)) == (0, 1501)
    assert sum(entry.callcount for entry in profile.getstats()) < 100 * 1501


# Day posted, days since the trade, action, ticker, quantity: few values, so many rows are equal
type Row = tuple[int, int, str, str, int]
ACTIONS = ["Buy", "Bought", "Purchased", "Cash Dividend", "Qualified Dividend", "Example Action"]
ROWS = st.lists(
    st.tuples(
        *(st.integers(0, 3), st.integers(0, 1), st.sampled_from(ACTIONS)),
        *(st.sampled_from(["ALDX", "BIRX"]), st.integers(1, 2)),
    ),
    max_size=14,
)


def line(row: Row) -> list[str]:
    posted, late, action, symbol, qty = row
    day = date(2026, 6, 1) + timedelta(posted)
    text = f"{day:%m/%d/%Y}" + (f" as of {day - timedelta(1):%m/%d/%Y}" if late else "")
    if action in ("Buy", *BOTH):
        return [text, action, symbol, "X", str(qty), "$5.00", "", f"-${qty * 5}.00"]
    return [text, action, symbol, "X", "", "", "", f"${qty}.00"]


def counted(rows: list[Row]) -> Counter[Row]:
    return Counter((*row[:2], BOTH.get(row[2], row[2]), *row[3:]) for row in rows)


@settings(max_examples=300, deadline=None)
@given(
    ROWS,
    st.lists(st.tuples(st.integers(0, 3), st.integers(0, 14)), max_size=5),
    st.permutations(range(3)),
)
def test_overlapping_files_in_any_order_give_the_same_rows_as_one(
    rows: list[Row], cuts: list[tuple[int, int]], order: list[int]
) -> None:
    """An export starts at the start of a day, and ends when it was made: also within a day. Between
    the files the user matches one word, and later the other."""
    matched, later = sorted(BOTH, reverse=order[0] == 0), order[1:]
    rows.sort(key=lambda row: row[0])
    stored: list[SavedRow] = []
    added: list[Row] = []
    for number, (first_day, end) in enumerate([*cuts, (0, len(rows))]):
        start = sum(row[0] < first_day for row in rows)
        exported = rows[start:end][::-1]  # Newest first
        if not exported:
            continue
        words = [{}, {matched[0]: "Buy"}, BOTH][sum(number >= at for at in later)]
        parsed = read_schwab(file(*map(line, exported)), words=words)
        found = compare(parsed, stored)
        assert len(found.new) + len(found.known) == len(exported)
        stored += saved(parsed, found.new)
        added += [exported[place - 2] for place in found.new]
    assert counted(added) == counted(rows)
    assert len({row.row_hash for row in stored}) == len(stored)  # The database refuses a second one
