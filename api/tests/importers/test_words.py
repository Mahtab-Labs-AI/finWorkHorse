"""New words for kinds of rows (#50, part 1b). Whole files: tests/golden."""

from collections.abc import Mapping

import pytest

from api.importers.mapping import ColumnMap, MappingError, WordsNeededError, fingerprint
from api.importers.rows import ParsedFile
from api.importers.schwab import COLUMNS, read_schwab
from api.tests.importers.test_mapping import BAD, BUY, RENAMED, file, renamed

CASH = ["03/02/2026", "New Word", "", "Example text", "", "", "", "$1.00"]


def read(*rows: list[str], words: Mapping[str, str]) -> ParsedFile:
    return read_schwab(file(list(COLUMNS), *rows), words=words)


def row(action: str, *, symbol: str = "", amount: str = "$1.00") -> list[str]:
    return [CASH[0], action, symbol, *CASH[3:7], amount]


@pytest.mark.parametrize(
    ("word", "meaning"),
    [
        ("Buy", "Sell"),
        ("Buy", "buy"),
        ("Sell to Open", "sell"),
        ("SELL TO OPEN", "sell"),
        ("Sell-to-Open", "Sell"),
        ("journal", "deposit"),
    ],
)
def test_a_known_word_keeps_its_meaning(word: str, meaning: str) -> None:
    with pytest.raises(MappingError, match="always keeps its meaning") as error:
        read(BUY, words={word: meaning})
    assert word not in str(error.value)


def test_a_known_word_in_another_case_can_be_matched_to_itself() -> None:
    parsed = read([BUY[0], "SELL TO OPEN", *BUY[2:]], words={"SELL TO OPEN": "Sell to Open"})
    assert [item.reason for item in parsed.review] == ["option"]
    (item,) = read([BUY[0], "BUY", *BUY[2:]], words={"BUY": "Buy"}).transactions
    assert (item.type, item.broker_label, item.hash_label) == ("buy", "BUY", "Buy")


def test_two_spellings_of_a_word_cannot_have_two_meanings() -> None:
    with pytest.raises(MappingError, match="two meanings"):
        read(BUY, words={"Bought": "Buy", "BOUGHT ": "Sell"})


@pytest.mark.parametrize("meaning", ["split", "sell_to_open", "transfer", "Bought", "HIDDEN", ""])
def test_a_type_that_the_reader_cannot_check_is_refused(meaning: str) -> None:
    with pytest.raises(MappingError, match="can't be read") as error:
        read(BUY, words={"New Word": meaning})
    assert "HIDDEN" not in str(error.value)


@pytest.mark.parametrize(
    "word",
    [
        *("", "--", "12", "$5.00", "03/02/2026", "x" * 101, "person@example.test"),
        *("Bou\0ght", "Bought\x1b", "=Bought", "+Bought"),  # Can't be saved, or could be a formula
        *("Transfer 1234567", "Transfer ...123", "Transfer 1234-5678", "Transfer x1234"),
        *("Name of payer", "To account", "Memo", "Description", "Home address"),
        *("Wire to beneficiary Jane Example", "Payee Jane Example", "Owner Jane Example"),
        *("Holder Jane Example", "Client Jane Example", "Customer Jane Example", "Remarks"),
        *("Phone", "IBAN", "SSN", "Passport", "Date of birth", "Tax ID", "Taxpayer"),
    ],
)
def test_a_word_that_may_hold_personal_details_is_refused(word: str) -> None:
    with pytest.raises(MappingError, match="can't be matched") as error:
        read(BUY, words={word: "deposit"})
    assert not word or word not in str(error.value)


@pytest.mark.parametrize(
    "word", ["Shareholder Distribution", "Security Transfer", "Company Dividend", "Check Mailed"]
)
def test_a_word_for_a_kind_of_row_is_not_taken_for_personal_details(word: str) -> None:
    (item,) = read(row(word), words={word: "deposit"}).transactions
    assert item.broker_label == word


@pytest.mark.parametrize(
    ("meaning", "symbol", "amount", "reason"),
    [
        ("deposit", "", "-$1.00", "sign"),
        ("deposit", "", "$0.00", "sign"),
        ("withdrawal", "", "$1.00", "sign"),
        ("deposit", "ALDX", "$1.00", "unexpected_value"),
        ("withdrawal", "ALDX", "-$1.00", "unexpected_value"),
        ("dividend", "", "$1.00", "missing"),
        ("return_of_capital", "", "$1.00", "missing"),
        ("interest", "000000AA1", "$1.00", "symbol"),
        ("fee", "", "", "missing"),
        ("buy", "ALDX", "-$1.00", "missing"),
        ("interest", "", "-$1.00", "sign"),  # A charge would be a fee
        ("deposit", "", "$1.00", None),
        ("withdrawal", "", "-$1.00", None),
        ("dividend", "ALDX", "-$1.00", None),  # Tax withheld is a negative dividend
        ("return_of_capital", "ALDX", "$1.00", None),
        ("interest", "", "$1.00", None),
        ("interest", "ALDX", "$1.00", None),
        ("fee", "", "-$1.00", None),
        ("fee", "ALDX", "-$1.00", None),
    ],
)
def test_a_new_kind_of_row_is_checked(
    meaning: str, symbol: str, amount: str, reason: str | None
) -> None:
    parsed = read(row("New Word", symbol=symbol, amount=amount), words={"New Word": meaning})
    assert [item.reason for item in parsed.review] == ([reason] if reason else [])
    assert [
        (item.type, item.broker_label, item.hash_label, item.symbol) for item in parsed.transactions
    ] == ([] if reason else [(meaning, "New Word", "New Word", symbol or None)])


def test_a_reviewed_row_shows_the_word_as_it_came() -> None:
    bad = [BAD[0], "Bought", *BAD[2:]]
    (review,) = read(bad, words={"Bought": "Buy"}).review
    assert (review.reason, review.cells) == ("amount_mismatch", tuple(bad))


def test_a_word_is_only_matched_exactly_and_the_rest_stays_in_review() -> None:
    parsed = read(row("New Words"), row("new word"), words={"New Word": "fee", "Other": "fee"})
    assert [item.reason for item in parsed.review] == ["unknown_action"] * 2


def test_a_split_row_of_the_wrong_length_keeps_its_day_in_review() -> None:
    new = ["03/02/2026", "Regrouped", "ALDX", "ALDER EXAMPLE INC", "3", "", "", ""]
    old = [*new[:2], "000000AA1", "ALDER EXAMPLE XXXREVERSE SPLIT", "-30", "", "", ""]
    words = {"Regrouped": "Reverse Split"}
    assert len(read(new, old, words=words).transactions) == 1
    parsed = read(new, old, [*new, "x"], words=words)
    assert [item.reason for item in parsed.review] == ["split", "split", "columns"]


@pytest.mark.parametrize("meaning", ["Buy", "buy"])
def test_trades_with_new_words_prove_a_renamed_column(meaning: str) -> None:
    headings = renamed(amount="Net Amount")
    mapping = ColumnMap(fingerprint(headings), RENAMED)
    good, bad = ([cells[0], "Bought", *cells[2:]] for cells in (BUY, BAD))
    words = {"Bought": meaning}
    assert read_schwab(file(headings, good), mapping, words).transactions
    with pytest.raises(MappingError, match="Too few"):
        read_schwab(file(headings, bad), mapping, words)


def test_new_words_are_asked_for_when_no_trade_is_known() -> None:
    headings = renamed(amount="Net Amount")
    mapping = ColumnMap(fingerprint(headings), RENAMED)
    rows = [[BUY[0], word, *BUY[2:]] for word in ("HIDDEN", "HIDDEN", "Cash Dividend", "HIDDEN2")]
    with pytest.raises(WordsNeededError, match="Match the new words") as error:
        read_schwab(file(headings, *rows), mapping)
    assert error.value.words == ("HIDDEN", "HIDDEN2")
    assert "HIDDEN" not in repr(error.value) + str(error.value)
    # A trade that is known is enough
    assert len(read_schwab(file(headings, *rows, BUY), mapping).transactions) == 1


def test_a_wrong_column_is_named_and_words_that_would_be_refused_are_not_asked_for() -> None:
    headings = renamed(amount="Net Amount")
    mapping = ColumnMap(fingerprint(headings), RENAMED)
    bond = [*BUY[:2], "000000AA1", *BUY[3:]]
    rows = [[BUY[0], word, *BUY[2:]] for word in ("To account 1234567", "Wire Funds")]
    with pytest.raises(WordsNeededError, match="the columns for Action and Symbol") as error:
        read_schwab(file(headings, bond, *rows), mapping)
    assert error.value.words == ("Wire Funds",)


@pytest.mark.parametrize(
    "word", ["Sell Short", "SHORT SALE", "Buy to Cover", "Sold to Open", "Bought-to-Close"]
)
@pytest.mark.parametrize("meaning", ["Buy", "sell"])
def test_a_short_sale_is_never_a_plain_trade(word: str, meaning: str) -> None:
    with pytest.raises(MappingError, match="opens or closes a short position") as error:
        read(BUY, words={word: meaning})
    assert word not in str(error.value)


def test_a_word_with_short_can_be_something_else() -> None:
    words = {"Short Term Cap Gain": "dividend", "Sold to Open": "Sell to Open"}
    parsed = read(row("Short Term Cap Gain", symbol="ALDX"), row("Sold to Open"), words=words)
    assert [item.type for item in parsed.transactions] == ["dividend"]
    assert [item.reason for item in parsed.review] == ["option"]


def test_known_columns_keep_the_allowance_of_one_cent() -> None:
    cent_off = [*BUY[:7], "-$20.01"]
    words = {"Bought": "Buy"}
    assert len(read(cent_off, [BUY[0], "Bought", *cent_off[2:]], words=words).transactions) == 2


def test_no_repr_shows_a_word() -> None:
    parsed = read(row("HIDDEN"), [BUY[0], "HIDDEN2", *BUY[2:]], words={"HIDDEN2": "Buy"})
    assert (len(parsed.transactions), len(parsed.review)) == (1, 1)
    assert "HIDDEN" not in repr(parsed)
