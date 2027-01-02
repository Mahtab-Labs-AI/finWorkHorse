"""Comparing a file with the saved rows (#51). Conventions: fixtures/imports/compare/README.md."""

import cProfile
import json
import re
from collections import Counter
from collections.abc import Callable, Collection
from dataclasses import asdict
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from api.importers.compare import Comparison, SavedRow, compare
from api.importers.rows import Facts, ParsedFile
from api.importers.schwab import WORDS, read_schwab
from api.tests.importers.test_schwab import file

FIXTURES = Path(__file__).parents[2] / "fixtures" / "imports" / "compare"
CASES = [f"C{n:02d}" for n in range(1, 11)]
MATCHED = {"Bought": "Buy"}
BOTH = MATCHED | {"Purchased": "Buy"}


def parse(case: str, name: str) -> ParsedFile:
    data = (FIXTURES / case / f"{name}.csv").read_bytes()
    return read_schwab(data, words=MATCHED if (case, name) == ("C03", "second") else None)


def saved(parsed: ParsedFile, lines: Collection[int] | None = None) -> list[SavedRow]:
    """The rows of a file as the database gives them back, or only those that start on `lines`."""
    rows = {}
    for item in parsed.transactions:
        hashed = {"qty_before": item.qty_before, "row_hash": item.row_hash}
        rows[item.lines[0]] = SavedRow(**asdict(item.facts), **hashed)
    for row in parsed.review:
        if row.can_save and row.facts and row.row_hash:
            # An action that the app doesn't know could be private text, so it isn't saved (#297)
            facts = asdict(row.facts)
            if facts["label"] not in WORDS.known:
                facts["label"] = None
            rows[row.line] = SavedRow(**facts, qty_before=None, row_hash=row.row_hash)
    return [row for line, row in rows.items() if lines is None or line in lines]


def asked(found: Comparison) -> list[list[object]]:
    return [
        [item.kind, item.saved, item.new, list(item.lines)] + ["both in the file"] * item.in_file
        for item in found.questions
    ]


@pytest.mark.parametrize("case", CASES)
def test_compare_golden(case: str) -> None:
    for order, expected in json.loads((FIXTURES / case / "expected.json").read_text()).items():
        name, before = order.split(" after ")
        found = compare(parse(case, name), saved(parse(case, before)))
        result = json.loads(json.dumps(asdict(found))) | {"questions": asked(found)}
        assert result == {"questions": []} | expected, order


@pytest.mark.parametrize("name", ["first", "second"])
@pytest.mark.parametrize("case", CASES)
def test_the_same_file_twice_changes_nothing(case: str, name: str) -> None:
    parsed = parse(case, name)
    first, again = compare(parsed, []), compare(parsed, saved(parsed))
    assert (first.known, first.questions, first.missing) == ((), (), 0)
    assert (again.known, again.new, again.questions, again.missing) == (first.new, (), (), 0)


def buy(action: str, day: str = "06/10/2026") -> list[str]:
    return [day, action, "ALDX", "X", "10", "$5.00", "", "-$50.00"]


def cells(symbol: str, qty: str = "10") -> list[str]:
    return ["06/10/2026", "Buy", symbol, "X", qty, "$5.00", "", f"-${int(qty) * 5}.00"]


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
    before = saved(read_schwab(file(buy("Sell", "06/11/2026 as of 06/10/2026"))))
    for day, missing in (("06/10/2026", 0), ("06/11/2026", 1)):
        assert compare(read_schwab(file(buy("Buy", day))), before).missing == missing


def test_a_row_saved_without_its_action_is_asked_about() -> None:
    """Nobody knows which action it had, so also if its ticker or posted date is another one."""
    late, row = "06/11/2026 as of 06/10/2026", buy("Bought")
    before = saved(read_schwab(file(row)))
    for new, question in (
        (buy("Buy"), ["action", None, "Buy"]),
        ([*row[:2], "BIRX", *row[3:]], ["ticker", "ALDX", "BIRX"]),
        ([late, *row[1:]], ["posted_date", "2026-06-10", "2026-06-11"]),
    ):
        found = compare(read_schwab(file(new)), before)
        assert (asked(found), found.new) == ([[*question, [2]]], ())


def test_a_match_that_the_user_removed_is_asked_about() -> None:
    before = saved(read_schwab(file(buy("Bought")), words=MATCHED))
    found = compare(read_schwab(file(buy("Bought"))), before)
    assert (asked(found), found.new) == ([["hidden", None, None, [2]]], ())
    found = compare(read_schwab(file(cells("BIRX"))), before)  # Nobody knows what it meant
    assert (asked(found), found.new) == ([["ticker", "ALDX", "BIRX", [2]]], ())


def test_another_spelling_of_a_matched_word_is_another_action() -> None:
    parsed = read_schwab(file(buy("BOUGHT"), buy("Buy")), words=MATCHED)
    found = compare(parsed, saved(read_schwab(file(buy("Buy")))))
    assert asked(found) == [["action", "Buy", "BOUGHT", [2], "both in the file"]]
    rows = (
        [row[0], action, *row[2:]] for row in [cells("BIRX")] for action in ("Bought", "BOUGHT")
    )
    found = compare(read_schwab(file(*rows), words=MATCHED), saved(read_schwab(file(buy("Buy")))))
    assert (asked(found), found.new) == ([["ticker", "ALDX", "BIRX", [2]]], (3,))
    parsed = read_schwab(file(buy("Other Action"), buy("Example Action")))
    found = compare(parsed, saved(read_schwab(file(buy("Example Action")))))
    assert asked(found) == [["action", "Example Action", "Other Action", [2], "both in the file"]]


def test_a_matched_word_counts_as_the_known_one() -> None:
    """The saved row has its file's word, and here only its ticker is another one."""
    before = saved(read_schwab(file(buy("Bought")), words=MATCHED))
    found = compare(read_schwab(file(cells("BIRX")), words=MATCHED), before)
    assert (asked(found), found.new) == ([["ticker", "ALDX", "BIRX", [2]]], ())


def test_a_row_is_asked_about_each_saved_row_that_it_could_be() -> None:
    before = saved(read_schwab(file(cells("ALDX"), cells("GUMX"), buy("Sell"))))
    one, two = [["ticker", "GUMX"], ["ticker", "ALDX"]], ["action", "Sell", "Buy"]
    found = compare(read_schwab(file(cells("BIRX"))), before)
    assert asked(found) == [[*name, "BIRX", [2]] for name in one]
    # Two equal rows could be one each
    found = compare(read_schwab(file(cells("BIRX"), cells("BIRX"))), before)
    assert asked(found) == [[*one[0], "BIRX", [3]], [*one[1], "BIRX", [2]]]
    found = compare(read_schwab(file(buy("Buy"))), before[:1] + before[2:])
    assert asked(found) == [["ticker", "GUMX", "ALDX", [2]], [*two, [2]]]


def test_rows_share_a_question_only_if_it_shows_what_differs() -> None:
    def bonds(*names: str) -> ParsedFile:
        return read_schwab(file(*(cells(name, str(n)) for n, name in enumerate(names, start=1))))

    found = compare(bonds("000000CC3", "000000DD4"), saved(bonds("000000AA1", "000000BB2")))
    assert asked(found) == [["hidden", None, None, [3]], ["hidden", None, None, [2]]]


def test_one_more_row_than_was_saved_is_new() -> None:
    old, new = cells("ALDX"), cells("BIRX")
    found = compare(read_schwab(file(new, new)), saved(read_schwab(file(old))))
    assert (asked(found), found.new) == ([["ticker", "ALDX", "BIRX", [3]]], (2,))


def test_a_saved_sale_is_compared_with_a_row_in_review() -> None:
    """Saved with a sign, and as OAK.B. In review it has the file's numbers and OAK/B."""
    sale = ["06/10/2026", "Sell", "OAK/B", "X", "10", "$5.00", "", "$50.00"]
    parsed = read_schwab(file([sale[0], "Sold", *sale[2:]]))
    found = compare(parsed, saved(read_schwab(file(sale))))
    assert asked(found) == [["action", "Sell", "Sold", [2]]]


def test_two_cusips_are_asked_about_without_showing_them() -> None:
    before = saved(read_schwab(file(cells("000000AA1"))))
    found = compare(read_schwab(file(cells("000000BB2"))), before)
    assert asked(found) == [["hidden", None, None, [2]]]
    assert "000000" not in repr(found)


@pytest.mark.parametrize("amount", ["-$50.00", "$50.00"])  # The second can't be a purchase
def test_a_question_shows_the_words_of_the_files_but_nothing_private(amount: str) -> None:
    before = saved(read_schwab(file([*buy("Sell")[:-1], amount])))
    for action, shown in (("Bought", "Bought"), ("Payee Jane Example", None)):
        row = [*buy(action)[:-1], amount]
        found = compare(read_schwab(file(row), words=MATCHED), before)
        assert asked(found) == [["action", "Sell", shown, [2]]]


def test_another_row_of_as_many_shares_on_the_day_of_a_split_is_new() -> None:
    expired = ["06/11/2026", "Expired", "ELMX 06/05/2026 20.00 P", "X", "30", "", "", ""]
    bought = ["06/11/2026", "Example Action", "BIRX", "X", "30", "$5.00", "", ""]
    paid = ["06/11/2026", "Example Action", "BIRX", "X", "30", "", "", "-$150.00"]
    for row in (expired, bought, paid):
        assert compare(read_schwab(file(row)), saved(parse("C08", "first"))).new == (2,)


def test_halves_of_two_splits_are_two_questions() -> None:
    top, new, old = (FIXTURES / "C08" / "first.csv").read_text().splitlines()
    other = [new.replace("ALDX", "BIRX"), old.replace("CC3", "DD4")]
    other = [line.replace("ALDER", "BIRCH").replace("30", "60") for line in other]
    both = read_schwab("\n".join([top, new, old, *other]).encode())
    found = compare(read_schwab("\n".join([top, new, other[0]]).encode()), saved(both))
    assert asked(found) == [["split", None, None, [3]], ["split", None, None, [2]]]


def test_half_a_split_gets_no_other_question() -> None:
    """A split of another ticker with the same numbers is saved too."""
    data = (FIXTURES / "C08" / "first.csv").read_bytes()
    half = saved(read_schwab(b"\n".join(data.splitlines()[:2])))
    found = compare(read_schwab(data), half + saved(read_schwab(data.replace(b"ALDX", b"GUMX"))))
    assert asked(found) == [["split", None, None, [2]]]


def test_half_a_split_is_found_if_its_posted_date_changed() -> None:
    data = (FIXTURES / "C08" / "first.csv").read_bytes()
    late = b"\n".join(data.splitlines()[:2]).replace(b"2026", b"2026 as of 06/11/2026")
    found = compare(
        read_schwab(late.replace(b"06/11/2026 as", b"06/12/2026 as")), saved(read_schwab(data))
    )
    assert asked(found) == [["split", None, None, [2]]]


def test_a_whole_split_under_another_ticker_is_not_half_a_split() -> None:
    top, new, old = (FIXTURES / "C08" / "first.csv").read_text().splitlines()
    rows = [new.replace("Reverse Split", "Stock Split").replace('"30"', '"600"')]
    rows += [old.replace('"Reverse Split"', '"Stock Split Adj"').replace("XXXREVERSE", " FORWARD")]
    before = saved(read_schwab("\n".join([top, *rows]).encode()))
    data = "\n".join([top, *rows]).replace("ALDX", "GUMX").encode()
    assert asked(compare(read_schwab(data), before)) == [["ticker", "ALDX", "GUMX", [2]]]


def test_rows_have_their_own_question_if_a_name_or_the_symbol_is_hidden() -> None:
    for name, action in (("ALDX", "Example Action"), ("000000AA1", "Sell")):
        rows = [cells(name), cells(name, "20")]
        before = saved(read_schwab(file(*([row[0], action, *row[2:]] for row in rows))))
        found = compare(read_schwab(file(*rows)), before)
        assert [item.lines for item in found.questions] == [(3,), (2,)]


def test_two_cusips_with_the_same_numbers_are_not_equal_rows() -> None:
    """Either of them could be the saved one."""
    before = saved(read_schwab(file(cells("000000AA1"))))
    found = compare(read_schwab(file(cells("000000BB2"), cells("000000CC3"))), before)
    assert asked(found) == [["hidden", None, None, [3]], ["hidden", None, None, [2]]]
    # A word or date that can be shown doesn't tell the two apart either
    late = [
        ["06/11/2026 as of 06/10/2026", *cells(name)[1:]] for name in ("000000AA1", "000000CC3")
    ]
    question = ["posted_date", "2026-06-10", "2026-06-11"]
    found = compare(read_schwab(file(*late)), before)
    assert asked(found) == [[*question, [3]], [*question, [2]]]


def test_rows_that_could_be_the_same_saved_row_do_not_share_a_question() -> None:
    before = saved(read_schwab(file(buy("Example Action"))))
    found = compare(
        read_schwab(file(cells("BIRX"), [*buy("Sell")[:2], *cells("BIRX")[2:]])), before
    )
    assert asked(found) == [["ticker", "ALDX", "BIRX", [3]], ["ticker", "ALDX", "BIRX", [2]]]
    # Two spellings of a ticker, and one saved row
    found = compare(
        read_schwab(file(cells("OAK/B"), cells("OAK.B"))), saved(read_schwab(file(cells("ALDX"))))
    )
    assert [item.lines for item in found.questions] == [(3,), (2,)]
    # The action of the first saved row isn't known, so it isn't the same question either
    before = saved(read_schwab(file(buy("Example Action"), cells("ALDX", "20"))))
    found = compare(read_schwab(file(cells("BIRX"), cells("BIRX", "20"))), before)
    assert [item.lines for item in found.questions] == [(3,), (2,)]


def test_a_word_that_is_matched_to_a_type_keeps_its_meaning() -> None:
    words = {"Example Buy": "buy"}
    before = saved(read_schwab(file(buy("Example Buy")), words=words))
    sold = [*buy("Sell")[:2], *cells("BIRX")[2:]]
    assert compare(read_schwab(file(sold), words=words), before).new == (2,)


def test_each_saved_row_counts_for_another_one_of_equal_rows() -> None:
    before = saved(read_schwab(file(cells("GUMX"), buy("Buy"), buy("Example Action"))))
    found = compare(read_schwab(file(cells("BIRX"), cells("BIRX"))), before)
    names = [(item.saved, item.lines) for item in found.questions]
    assert names == [("ALDX", (3,)), ("GUMX", (2,)), ("ALDX", (3,))]  # The last has no action
    # Many equal saved rows are one question, and don't use up the limit
    before = saved(read_schwab(file(cells("GUMX"), *[buy("Buy")] * 12)))
    found = compare(read_schwab(file(cells("BIRX"), cells("BIRX"))), before)
    assert asked(found) == [["ticker", "ALDX", "BIRX", [3, 2]], ["ticker", "GUMX", "BIRX", [3]]]


def test_the_limit_never_hides_another_kind_of_question() -> None:
    before = saved(
        read_schwab(file(buy("Sell"), *(cells(f"GUM{letter}") for letter in "ABCDEFGHIJKL")))
    )
    kinds = [item.kind for item in compare(read_schwab(file(buy("Buy"))), before).questions]
    assert (kinds.count("ticker"), kinds.count("action")) == (11, 1)


def test_a_saved_split_whose_match_was_removed_is_asked_about() -> None:
    data = (FIXTURES / "C08" / "first.csv").read_bytes().replace(b"Reverse Split", b"Rev Split")
    before = saved(read_schwab(data, words={"Rev Split": "Reverse Split"}))
    found = compare(read_schwab(data), before)
    assert (asked(found), found.new) == ([["split", None, None, [n]] for n in (3, 2)], ())


def test_a_split_is_asked_about_if_its_lines_were_saved_with_an_unknown_action() -> None:
    data = (FIXTURES / "C08" / "first.csv").read_bytes()
    before = saved(read_schwab(data.replace(b"Reverse Split", b"Rev Split")))
    for rows in (before, before[:1], before[1:]):
        found = compare(read_schwab(data), rows)
        assert (asked(found), found.new) == ([["split", None, None, [2]]], ())


def test_a_split_and_an_equal_single_line_are_not_equal_rows() -> None:
    top, new, old = (
        (FIXTURES / "C08" / "first.csv").read_text().replace("ALDX", "GUMX").splitlines()
    )
    between = ",".join(f'"{cell}"' for cell in buy("Buy", "06/11/2026"))
    data = "\n".join([top, new, old, between, new]).encode()
    found = compare(read_schwab(data), saved(parse("C08", "first")))
    assert asked(found) == [["split", None, None, [5]], ["ticker", "ALDX", "GUMX", [2]]]


def test_a_row_with_another_number_is_new() -> None:
    row = ["06/10/2026", "Example Action", "ALDX", "X", "30", "$5.00", "$1.00", "$9.00"]
    before = saved(read_schwab(file(row)))
    for place, other in enumerate(("40", "$6.00", "$2.00", "$8.00"), start=4):
        new = [*row[:place], other, *row[place + 1 :]]
        assert compare(read_schwab(file(new)), before).new == (2,)


def test_another_trade_date_is_asked_about_like_another_ticker() -> None:
    late = "06/10/2026 as of 06/09/2026"
    dates = ["trade_date", "2026-06-10", "2026-06-09"]
    # As many of the equal rows as were saved, also if the action wasn't
    for action in ("Buy", "Example Action"):
        before = saved(read_schwab(file(buy(action), buy(action))))
        found = compare(read_schwab(file(*[buy("Buy", late)] * 3)), before)
        assert (asked(found), found.new) == ([[*dates, [4, 3]]], (2,))
    # Another posted date or ticker too is more than one difference
    for other in (buy("Buy", "06/11/2026"), [late, *cells("BIRX")[1:]]):
        assert compare(read_schwab(file(other)), before).new == (2,)
    # Many similar tickers don't hide it
    names = [f"A{letter}" for letter in "ABCDEFGHIJKLMNO"]
    before = saved(read_schwab(file(*map(cells, names), [late, *cells("ALDX")[1:]])))
    found = compare(read_schwab(file(cells("ALDX"))), before)
    assert Counter(item.kind for item in found.questions) == {"ticker": 11, "trade_date": 1}


def test_splits_of_other_numbers_of_shares_are_not_almost_equal() -> None:
    data = (FIXTURES / "C08" / "first.csv").read_bytes()  # 300 shares become 30
    other = (
        data.replace(b'"300"', b'"400"').replace(b'"-300"', b'"-400"').replace(b'"30"', b'"130"')
    )
    assert other.count(b"400") == other.count(b"130") == 1
    for new in (other, other.replace(b"ALDX", b"GUMX")):  # As many shares fewer
        found = compare(read_schwab(new), saved(read_schwab(data)))
        assert (asked(found), found.new) == ([], (2,))


def test_as_many_shares_as_a_split_never_hide_the_real_question() -> None:
    moved = ["06/11/2026", "Example Action", "BIRX", "X", "30", "", "", ""]
    data = (FIXTURES / "C08" / "first.csv").read_bytes()
    before = saved(read_schwab(data)) + saved(read_schwab(file(moved)))
    found = compare(read_schwab(data.replace(b"ALDX", b"GUMX")), before)
    assert asked(found) == [["split", None, None, [2]], ["ticker", "ALDX", "GUMX", [2]]]


def test_a_split_that_the_user_added_next_to_its_half_is_known() -> None:
    half, whole = parse("C08", "second"), parse("C08", "first")
    found = compare(whole, saved(half) + saved(whole))
    assert (found.new, found.known, asked(found), found.missing) == ((), (2,), [], 0)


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
        assert (len(found.questions), len(found.known), found.missing) == (new, 2 - new, 0)
    # The new one is the one whose own hash isn't saved, because the database refuses a second one
    found = compare(parsed, saved(read_schwab(file(buy("Bought")))))
    assert asked(found) == [["action", "BOUGHT", "Bought", [3], "both in the file"]]


def test_the_known_row_is_the_one_with_the_saved_word() -> None:
    before = saved(read_schwab(file(buy("Bought"))))
    found = compare(read_schwab(file(buy("Bought"), buy("Buy")), words=MATCHED), before)
    assert (found.new, found.known) == ((3,), (2,))


def test_what_a_row_in_review_says() -> None:
    """A number that can't be read and a CUSIP stay out, and the word is the file's own."""
    days = "06/11/2026 as of 06/10/2026"
    rows = [
        [days, "Bought", "OAK/B", "X", "10", "5.00", "$x", "$50.00"],  # A purchase never pays
        [days, "Example Action", "000000CC3", "X", "", "", "", ""],
    ]
    parsed = read_schwab(file(*rows), words=MATCHED)
    traded, posted = date(2026, 6, 10), date(2026, 6, 11)
    numbers = Decimal(10), Decimal(5), None, Decimal(50)
    assert [row.facts for row in parsed.review] == [
        Facts("Bought", "OAK/B", traded, posted, *numbers),
        Facts("Example Action", None, traded, posted, None, None, None, None),
    ]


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
        # Each question is answered with "It is another one, add it"
        new = {*found.new, *(place for item in found.questions for place in item.lines)}
        assert len(new) + len(found.known) == len(exported)
        stored += saved(parsed, new)
        added += [exported[place - 2] for place in new]
    assert counted(added) == counted(rows)
    assert len({row.row_hash for row in stored}) == len(stored)  # The database refuses a second one
