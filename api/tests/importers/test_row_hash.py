"""What tells two rows apart (#51). The exact hashes: tests/golden/test_row_hash.py."""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from api.importers.row_hash import row_text
from api.importers.schwab import read_schwab
from api.tests.importers.test_schwab import BUY, DIVIDEND, changed, file


def hashes(*rows: list[str]) -> list[str | None]:
    """The hash of each row, in the file's order."""
    parsed = read_schwab(file(*rows))
    found: dict[int, str | None] = {row.line: row.row_hash for row in parsed.review}
    found |= {item.lines[0]: item.row_hash for item in parsed.transactions}
    return [found[line] for line in sorted(found)]


@pytest.mark.parametrize(
    "cells",
    [
        {"date": "03/03/2026"},
        {"date": "03/03/2026 as of 03/02/2026"},  # The same trade date
        {"action": "Buy to Open"},
        {"symbol": "BIRX"},
        {"symbol": "aldx"},
        {"symbol": ""},
        {"quantity": "10", "price": "$2.00"},  # The two swapped
        {"quantity": "-2"},
        {"quantity": "0"},
        {"quantity": ""},
        {"price": "$10.00000001"},
        {"price": ""},
        {"fees": "$0.01"},
        {"fees": "$20.00", "amount": ""},  # A value in another column
        {"amount": "$20.00"},
        {"amount": "-$20.01"},
        {"amount": "-$2,0.00"},
        {"amount": "$-20.00"},
        {"amount": "0"},
        {"amount": ""},
    ],
)
def test_another_value_gives_another_hash(cells: dict[str, str]) -> None:
    (one,), (other,) = hashes(BUY), hashes(changed(BUY, **cells))
    assert None not in (one, other)
    assert one != other


@pytest.mark.parametrize(
    "cells",
    [
        {"date": "03/02/2026 as of 03/02/2026"},
        {"action": "BUY"},
        {"description": "ANOTHER TEXT"},
        {"quantity": "2.00000000"},
        {"quantity": "002"},
        {"price": "10"},
        {"fees": "$0.00"},
        {"fees": "-0"},
        {"amount": "-20"},
        {"amount": "-$20.000000000000"},  # More places than we can store: this row goes to review
    ],
)
def test_the_same_values_written_another_way_give_the_same_hash(cells: dict[str, str]) -> None:
    assert hashes(changed(BUY, **cells)) == hashes(BUY)


def test_extra_spaces_do_not_count() -> None:
    spaced = changed(DIVIDEND, action="\u00a0Cash \t\u00a0 Dividend ")
    assert hashes(spaced) == hashes(DIVIDEND)


def test_only_a_to_z_ignore_case() -> None:
    """The rules for other letters change with Python's Unicode tables, and a hash can't."""
    upper, lower = (changed(DIVIDEND, action=word) for word in ("CRÉDIT", "crédit"))
    assert hashes(upper) != hashes(lower)


def test_equal_rows_are_counted_from_the_oldest() -> None:
    """So a row added later on the same day gets a new number, and the saved one keeps its own."""
    noon = hashes(DIVIDEND, changed(BUY, description="FIRST"))
    evening = hashes(changed(BUY, description="SECOND"), DIVIDEND, BUY)
    assert evening[1:] == noon
    assert len(set(evening)) == 3


def test_equal_rows_are_counted_together_whether_they_can_be_read_or_not() -> None:
    assert hashes(BUY, changed(BUY, action="BUY")) == hashes(BUY, BUY)
    assert len(set(hashes(BUY, changed(BUY, action="BUY")))) == 2


@pytest.mark.parametrize(
    "row", [changed(BUY, date="02/30/2026"), changed(BUY, date=""), BUY[:-1], [*BUY, ""]]
)
def test_a_row_without_a_date_or_with_other_columns_has_none(row: list[str]) -> None:
    assert hashes(row) == [None]


def test_a_hash_is_never_printed() -> None:
    """Someone could guess the values until the hash fits."""
    parsed = read_schwab(file(BUY, changed(BUY, action="Unknown")))
    (item,), (row,) = parsed.transactions, parsed.review
    assert item.row_hash not in repr(item)
    assert str(row.row_hash) not in repr(row)


CELL = st.text(alphabet='",[]\\né\u0301\u2028x-', max_size=4)
CELLS = st.tuples(*[CELL] * 8)


@given(CELLS, CELLS)
def test_different_rows_never_give_the_same_text(
    one: tuple[str, ...], other: tuple[str, ...]
) -> None:
    assert (row_text("schwab", one, 1) == row_text("schwab", other, 1)) == (one == other)
