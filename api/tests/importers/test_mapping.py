"""Column mappings with something wrong in them (#50). Whole files: tests/golden."""

from collections.abc import Mapping

import pytest

from api.importers.mapping import ColumnMap, MappingError, MappingNeededError, fingerprint, suggest
from api.importers.reader import ImportFileError
from api.importers.rows import ParsedFile
from api.importers.schwab import COLUMNS, LAYOUT, read_schwab

SAME: dict[str, str | None] = {column: column for column in COLUMNS}
RENAMED = {**SAME, "Amount": "Net Amount"}
SECRET = "SECRET12345678"
BUY = ["03/02/2026", "Buy", "ALDX", "ALDER EXAMPLE INC", "2", "$10.00", "", "-$20.00"]
BAD = [*BUY[:7], "-$25.00"]
DIVIDEND = ["03/02/2026", "Cash Dividend", "ALDX", "ALDER EXAMPLE INC", "", "", "", "$1.00"]


def file(headings: list[str], *rows: list[str]) -> bytes:
    lines = (",".join(f'"{cell}"' for cell in row) for row in (headings, *rows))
    return ("\r\n".join(lines) + "\r\n").encode()


def read(
    headings: list[str],
    *rows: list[str],
    columns: Mapping[str, str | None] = SAME,
) -> ParsedFile:
    return read_schwab(file(headings, *rows), ColumnMap(fingerprint(headings), columns))


def renamed(**names: str) -> list[str]:
    return [names.get(column.split()[0].lower(), column) for column in COLUMNS]


def test_a_suggestion_ignores_case_spaces_and_punctuation() -> None:
    question = suggest(LAYOUT, renamed(fees="FEES  and-comm", action="action", quantity="QTY"))
    assert question.suggested == {**SAME, "Action": "action", "Quantity": "QTY"} | {
        "Fees & Comm": "FEES  and-comm"
    }


@pytest.mark.parametrize(
    ("headings", "missing"),
    [
        ([*renamed(fees="Fees"), "Commission"], ("Fees & Comm",)),  # Two could match
        ([*COLUMNS, "Price"], ("Price",)),  # Twice in the file
        (renamed(amount="Mystery"), ("Amount",)),
        (renamed(description="Mystery"), ()),  # It may be missing
    ],
)
def test_nothing_is_guessed(headings: list[str], missing: tuple[str, ...]) -> None:
    question = suggest(LAYOUT, headings)
    assert question.missing == missing
    assert "Mystery" not in question.suggested.values()


def test_no_name_is_suggested_for_two_columns() -> None:
    for column in COLUMNS:
        for name in LAYOUT.other_names.get(column, ()):
            assert suggest(LAYOUT, [name]).suggested == {column: name}


@pytest.mark.parametrize(
    ("headings", "columns", "message"),
    [
        (renamed(amount="Net"), SAME, "The column for Amount"),
        ([*COLUMNS, "Net"], RENAMED | {"Amount": "Net"}, "Amount always means Amount"),
        (renamed(amount="Net"), {**SAME, "Amount": "Price"}, "two fields"),
        ([*renamed(amount="Net"), "Net"], {**SAME, "Amount": "Net"}, "The column for Amount"),
        (renamed(amount=""), {**SAME, "Amount": ""}, "Amount is missing"),
        (renamed(amount="Net"), {**SAME, "Amount": None}, "Amount is missing"),
        (renamed(amount=SECRET), {**SAME, "Amount": SECRET}, "personal details"),
        ([*COLUMNS, "Venue"], {**SAME, "Venue": "Venue"}, "field that doesn't exist"),
    ],
)
def test_a_mapping_that_does_not_fit_is_refused(
    headings: list[str], columns: dict[str, str | None], message: str
) -> None:
    row = [*BUY, *("x" for _ in headings[8:])]
    with pytest.raises(MappingError, match=message) as error:
        read(headings, row, columns=columns)
    assert SECRET not in str(error.value)


@pytest.mark.parametrize(
    ("passed", "failed", "stops"),
    [
        *((0, 0, True), (1, 0, False), (0, 1, True), (2, 1, True), (3, 1, False)),
        *((7, 2, True), (8, 1, False), (9, 1, False), (8, 2, True), (18, 2, False)),
    ],
)
def test_the_trades_must_prove_a_renamed_number_column(
    passed: int, failed: int, stops: bool
) -> None:
    rows = [*[BUY] * passed, *[BAD] * failed, DIVIDEND]
    if stops:
        with pytest.raises(MappingError, match="no trades" if not passed + failed else "Too few"):
            read(renamed(amount="Net Amount"), *rows, columns=RENAMED)
    else:
        parsed = read(renamed(amount="Net Amount"), *rows, columns=RENAMED)
        assert (len(parsed.transactions), len(parsed.review)) == (passed + 1, failed)
    # Without a renamed number column, a bad trade only goes to review
    assert len(read([*COLUMNS, "Venue"], *([*row, ""] for row in rows)).review) == failed


def test_a_bond_does_not_count_against_the_mapping() -> None:
    bond = [*BUY[:2], "000000AA1", *BUY[3:]]
    parsed = read(renamed(amount="Net Amount"), BUY, bond, bond, columns=RENAMED)
    assert [row.reason for row in parsed.review] == ["symbol", "symbol"]


def test_a_sell_with_fees_above_its_amount_needs_review() -> None:
    sell = ["03/03/2026", "Sell", "ALDX", "ALDER EXAMPLE INC", "1", "$1.00", "$0.60", "$0.40"]
    assert read_schwab(file(list(COLUMNS), sell)).transactions
    parsed = read([*COLUMNS, "Venue"], [*sell, ""])
    assert [row.reason for row in parsed.review] == ["sign"]


def test_a_mapping_for_another_layout_is_never_applied() -> None:
    headings = [*COLUMNS, "Venue"]
    with pytest.raises(MappingNeededError) as error:
        read_schwab(file(headings, [*BUY, ""]), ColumnMap(fingerprint(COLUMNS), SAME))
    assert error.value.question.suggested == SAME


def test_a_name_that_looks_personal_does_not_change_the_fingerprint() -> None:
    assert fingerprint(["Date", "1234-5678"]) == fingerprint(["Date", "8765-4321"])
    assert fingerprint(["Date", "Venue"]) != fingerprint(["Venue", "Date"])


def test_a_row_of_the_wrong_length_needs_review() -> None:
    headings, short = [*COLUMNS, "A", "B"], [*BUY]  # As long as a row of the known layout
    parsed = read(headings, [*BUY, "", ""], short)
    assert [(row.reason, row.cells) for row in parsed.review] == [("columns", tuple(short))]


def test_a_reviewed_row_shows_the_files_own_cells() -> None:
    row = ["XNYS", *BUY[:2], "", *BUY[3:]]
    (review,) = read(["Venue", *COLUMNS], row).review
    assert (review.reason, review.cells) == ("missing", tuple(row))


def test_a_file_with_too_few_columns_gets_no_question() -> None:
    title = file([f"Transactions for account {SECRET}", "", "", "", "", "", "", ""], BUY)
    for data in (title, b"Symbol,Description,Quantity,Price\r\n"):
        with pytest.raises(ImportFileError, match="not a Schwab") as error:
            read_schwab(data)
        assert not isinstance(error.value, MappingNeededError)


def test_nothing_shows_text_from_the_file() -> None:
    headings = [*COLUMNS, SECRET, "Venue"]
    with pytest.raises(MappingNeededError) as error:
        read_schwab(file(headings, [*BUY, "", ""]))
    mapping = ColumnMap(fingerprint(headings), SAME)
    parsed = read_schwab(file(headings, [*BUY, "", "HIDDEN"], [*BAD, "", "HIDDEN"]), mapping)
    shown = repr((error.value, error.value.question, mapping, parsed))
    assert not any(text in shown for text in (SECRET, "HIDDEN"))
