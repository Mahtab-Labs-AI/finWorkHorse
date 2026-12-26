"""Column mappings with something wrong in them (#50). Whole files: tests/golden."""

from collections.abc import Mapping

import pytest

from api.importers.mapping import (
    ColumnMap,
    MappingError,
    MappingNeededError,
    fingerprint,
    suggest,
)
from api.importers.reader import ImportFileError
from api.importers.rows import ParsedFile
from api.importers.schwab import COLUMNS, LAYOUT, read_schwab

SAME: dict[str, str | None] = {column: column for column in COLUMNS}
RENAMED = {**SAME, "Amount": "Net Amount"}
WITHOUT = {column: name for column, name in SAME.items() if column != "Description"}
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
    kept: Mapping[str, str] | None = None,
) -> ParsedFile:
    return read_schwab(file(headings, *rows), ColumnMap(fingerprint(headings), columns, kept or {}))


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
        (renamed(description="Mystery"), ("Description",)),  # The user must say so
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
        (renamed(description="Text"), WITHOUT, "Say which column is Description"),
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


BOND = [*BUY[:2], "000000AA1", *BUY[3:5], "$98.50", "", "-$1.97"]


@pytest.mark.parametrize(
    ("row", "reason"),
    [
        (BOND, "symbol"),
        ([*BUY[:2], "", *BUY[3:]], "missing"),
        (["03/02/2026 as of 03/03/2026", *BUY[1:]], "unreadable"),
    ],
)
def test_only_the_numbers_count_against_the_mapping(row: list[str], reason: str) -> None:
    parsed = read(renamed(amount="Net Amount"), BUY, row, row, columns=RENAMED)
    assert [row.reason for row in parsed.review] == [reason, reason]


def test_trades_that_cannot_be_checked_are_not_called_no_trades() -> None:
    with pytest.raises(MappingError, match="column for Symbol"):
        read(renamed(amount="Net Amount"), BOND, columns=RENAMED)


@pytest.mark.parametrize(
    ("headings", "columns", "fees", "amount", "last"),
    [
        (
            ["Commission", "Amount", "Reg Fee"],
            {"Fees & Comm": "Commission"},
            "$0.00",
            "$99.99",
            "$0.01",
        ),
        (["Fees & Comm", "Gross", "Net"], {"Amount": "Gross"}, "$0.01", "$100.00", "$99.99"),
        (["Fees & Comm", "Amount", "Reg Fee"], {}, "", "$99.99", "$0.01"),
    ],
)
def test_a_fee_of_one_cent_is_never_lost(
    headings: list[str], columns: dict[str, str], fees: str, amount: str, last: str
) -> None:
    sell = ["03/02/2026", "Sell", "ALDX", "ALDER INC", "5", "$20.00", fees, amount, last]
    if columns:
        with pytest.raises(MappingError, match="Too few"):
            read([*COLUMNS[:6], *headings], sell, columns={**SAME, **columns})
    else:
        parsed = read([*COLUMNS[:6], *headings], sell)
        assert [row.reason for row in parsed.review] == ["amount_mismatch"]


@pytest.mark.parametrize("headings", [[*COLUMNS, "Description"], renamed(description="Text")])
def test_a_file_without_one_clear_description_is_read(headings: list[str]) -> None:
    row = [*BUY, "x"][: len(headings)]
    assert suggest(LAYOUT, headings).missing == ("Description",)
    (item,) = read(headings, row, columns={**SAME, "Description": None}).transactions
    assert item.description == ""


def test_a_trade_date_is_not_suggested_as_the_posted_date() -> None:
    headings = [*renamed(date="Trade Date"), "Posted Date"]
    assert suggest(LAYOUT, headings).suggested["Date"] == "Posted Date"
    rows = [["07/02/2026", *BUY[1:], "07/07/2026"], ["07/06/2026", *BUY[1:], "07/06/2026"]]
    with pytest.raises(MappingError, match="column for Date"):
        read(headings, *rows, columns={**SAME, "Date": "Trade Date"})


def test_a_row_of_the_wrong_length_does_not_decide_the_order() -> None:
    headings = ["Settled", *COLUMNS]
    good, shifted = ["03/03/2026", *BUY], ["x", "03/01/2026", *BUY]
    parsed = read(headings, good, shifted, good)
    assert len(parsed.transactions) == 2
    assert [row.reason for row in parsed.review] == ["columns"]


def test_a_split_row_of_the_wrong_length_keeps_its_day_in_review() -> None:
    def split(symbol: str, name: str, qty: str) -> list[str]:
        return ["03/02/2026", "Reverse Split", symbol, name, qty, "", "", "", ""]

    alder = [split("ALDX", "ALDER INC", "3"), split("000000AA1", "ALDER XXXREVERSE SPLIT", "-30")]
    birch = [split("BIRX", "BIRCH INC", "3"), split("000000BB2", "BIRCH XXXREVERSE SPLIT", "-30")]
    headings = [*COLUMNS, "Venue"]
    assert len(read(headings, *alder, *birch).transactions) == 2
    parsed = read(headings, *alder, birch[0][:-1], birch[1])
    assert not parsed.transactions
    assert [row.reason for row in parsed.review] == ["split", "split", "columns", "split"]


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
    mapping = ColumnMap(fingerprint(headings), SAME, {"Venue": "My label"})
    parsed = read_schwab(file(headings, [*BUY, "", "HIDDEN"], [*BAD, "", "HIDDEN"]), mapping)
    shown = repr((error.value, error.value.question, mapping, parsed))
    assert not any(text in shown for text in (SECRET, "HIDDEN", "My label"))


REFUSED = [
    *("person@example.test", "ref 1234567", "1234-5678", "1234/5678", "1234  5678", "12345678"),
    *("555.123.4567", "(555) 123-4567", "123.45.6789", "555.1234567", "12345678.0", "1234-56-78"),
    *(
        "12/34/5678",
        "1234_5678",
        "1234\u20135678",
        "1234\u00a05678",
        "Brokerage ...123",
        "XXXX-1234",
    ),
    *("x1234", "*1234", "####1234", "\u2022\u20221234", "Ending in 1234", "\u0661\u0662\u0663 x"),
    *("00000A107", "00000a107", "CUSIP 00000A107", "US00000A1079", "B0XXXX7", "x" * 101),
]


@pytest.mark.parametrize(
    ("name", "label", "value"),
    [
        *((name, "Text", "x") for name in ("Security Description", "Desc", "Account", "Acct")),
        *((name, "Text", "x") for name in ("Remarks", "Owner", "CUSIP_No", "ISINCode")),
        *((name, "Text", "x") for name in ("SSN", "Tax ID", "Security", "Issuer")),
        *((name, "Text", "03/02/1970") for name in ("Date of Birth", "DOB", "Passport")),
        *((name, "Text", "1234") for name in ("Social Security", "Taxpayer ID", "IBAN")),
        *((name, "Text", "x") for name in ("Security ID", "Security Number", "BondISIN")),
        ("Venue", "My notes", "x"),
        ("Venue", " ", "x"),
        *(("Venue", "Venue", value) for value in REFUSED),
    ],
)
def test_a_column_that_may_hold_personal_details_is_not_kept(
    name: str, label: str, value: str
) -> None:
    with pytest.raises(MappingError, match="Column 9 can't be kept") as error:
        read([*COLUMNS, name], [*BUY, "x"], [*BUY, value], kept={name: label})
    assert value == "x" or value not in str(error.value)


@pytest.mark.parametrize(
    "value",
    [
        *("2026-03-02", "03/02/2026", "3/12/2026", "2026-03-02T10:15:00", "03/02/2026 10:15:00"),
        *(
            "$0.01",
            "-$1234567.89",
            "($1,234,567.89)",
            "1,010.50",
            "12.345678%",
            "-1.2345",
            "123456",
        ),
        *("XNYS", "T+1", "Good Til Cancel"),
    ],
)
def test_an_ordinary_value_is_kept(value: str) -> None:
    (item,) = read([*COLUMNS, "Venue"], [*BUY, value], kept={"Venue": "Place"}).transactions
    assert item.extra == (("Place", value),)


@pytest.mark.parametrize(
    ("headings", "kept", "message"),
    [
        (["Venue"], {"Price": "Price"}, "A kept column"),  # Already matched
        (["Venue"], {"Other": "Other"}, "A kept column"),  # Not in the file
        (["Venue", "Venue"], {"Venue": "Venue"}, "A kept column"),  # There twice
        (["A", "B"], {"A": "Same", "B": "same "}, "same label"),
        (["Trade Date"], {"Trade Date": "Traded"}, "separate Trade Date"),  # Text isn't enough
    ],
)
def test_a_column_that_does_not_fit_is_not_kept(
    headings: list[str], kept: dict[str, str], message: str
) -> None:
    with pytest.raises(MappingError, match=message):
        read([*COLUMNS, *headings], [*BUY, *("x" for _ in headings)], kept=kept)


def test_a_split_keeps_the_new_shares_text() -> None:
    new = ["03/02/2026", "Reverse Split", "ALDX", "ALDER INC", "3", "", "", "", "new"]
    old = [*new[:2], "000000AA1", "ALDER XXXREVERSE SPLIT", "-30", "", "", "", "old"]
    (item,) = read([*COLUMNS, "Venue"], new, old, kept={"Venue": "Place"}).transactions
    assert item.extra == (("Place", "new"),)


def test_a_row_of_the_wrong_length_does_not_decide_what_is_kept() -> None:
    parsed = read([*COLUMNS, "Venue"], [*BUY, "XNYS"], [*BUY, "1234567", "x"], kept={"Venue": "V"})
    assert parsed.transactions[0].extra == (("V", "XNYS"),)
    assert [row.reason for row in parsed.review] == ["columns"]


@pytest.mark.parametrize("name", ["Rising", "Security Type", "Settle Date", "Reg Fee"])
def test_an_ordinary_name_is_kept(name: str) -> None:
    (item,) = read([*COLUMNS, name], [*BUY, "x"], kept={name: name}).transactions
    assert item.extra == ((name, "x"),)


def test_a_long_text_is_checked_quickly() -> None:
    text = "x" * 100_000
    with pytest.raises(MappingNeededError):
        read_schwab(file([*COLUMNS, text], [*BUY, ""]))
    with pytest.raises(MappingError, match="Column 9"):
        read([*COLUMNS, "Venue"], [*BUY, text], kept={"Venue": "Venue"})


def test_a_field_may_have_a_number_in_its_name() -> None:
    headings = renamed(quantity="Quantity (x100)")
    columns = {**SAME, "Quantity": "Quantity (x100)"}
    assert read(headings, BUY, columns=columns).transactions


ACCOUNTS, NOT_USD, STATUS = "more than one account", "clearly USD", "completed trade"
SETTLEMENT, ACCOUNT_TYPE = "settlement status", "account type"


@pytest.mark.parametrize(
    ("name", "values", "message"),
    [
        *((name, ("HIDDEN1", "HIDDEN2"), ACCOUNTS) for name in ("Account", "ACCT", "Account #")),
        *((name, ("HIDDEN1", "HIDDEN2"), ACCOUNTS) for name in ("Account Name", "Acct. No.")),
        *((name, ("USD", "CAD"), NOT_USD) for name in ("Currency", "currency_code", "CCY")),
        *(("Currency", (value, ""), NOT_USD) for value in ("--", "$", "Dollar", "USD CAD")),
        *((name, ("", "Cancelled"), STATUS) for name in ("Status", "Trade Status", "ORDER STATUS")),
        *(("Status", (value, "Filled"), STATUS) for value in ("Pending", "Received", "HIDDEN")),
        *(
            ("Settlement Status", ("Open", v), SETTLEMENT)
            for v in ("Cancelled", "Failed", "HIDDEN")
        ),
        *((n, ("", "Rejected"), SETTLEMENT) for n in ("Settle Status", "SETTLEMENT_STATE")),
        *(
            ("Account Type", ("Cash", v), ACCOUNT_TYPE)
            for v in ("Roth IRA", "Individual", "HIDDEN")
        ),
        *((n, ("IRA", "Roth IRA"), ACCOUNT_TYPE) for n in ("Acct Type", "A/C Type")),
        *((n, ("HIDDEN1", "HIDDEN2"), ACCOUNTS) for n in ("Sub Account", "Account Title")),
        *((n, ("HIDDEN1", "HIDDEN2"), ACCOUNTS) for n in ("Account Registration", "Sub-Acct No")),
        ("Account Name/Number", ("HIDDEN1", "HIDDEN2"), ACCOUNTS),
        *((n, ("Filled", "Cancelled"), STATUS) for n in ("Trade State", "Status Description")),
        ("Currency Type", ("USD", "CAD"), NOT_USD),
        *((n, ("HIDDEN1", "HIDDEN2"), ACCOUNTS) for n in ("Acc No", "Account Holder")),
        *((n, ("HIDDEN1", "HIDDEN2"), ACCOUNTS) for n in ("Account Owner", "Account No. (last 4)")),
        *((n, ("Paid", "Cancelled"), STATUS) for n in ("Payment Status", "Fill Status")),
        *((n, ("Filled", "Cancelled"), STATUS) for n in ("Trans Status", "Txn Status")),
        *((n, ("USD", "CAD"), NOT_USD) for n in ("Trans Currency", "Original Currency")),
        *((n, ("USD", "CAD"), NOT_USD) for n in ("Security Currency", "Net CCY", "Currency Name")),
        ("Account Type Description", ("Cash", "Roth IRA"), ACCOUNT_TYPE),
        ("Type of Account", ("Cash", "Roth IRA"), ACCOUNT_TYPE),
        ("Account Type", ("Individual", "Roth IRA"), ACCOUNT_TYPE),
        ("Account Type Name", ("Cash", "Roth IRA"), ACCOUNT_TYPE),
        *((n, ("HIDDEN1", "HIDDEN2"), ACCOUNTS) for n in ("Account Description", "Account Ref")),
        *((n, ("HIDDEN1", "HIDDEN2"), ACCOUNTS) for n in ("Account Name & Number", "IRA Account")),
        *((n, ("HIDDEN1", "HIDDEN2"), ACCOUNTS) for n in ("Trading Account", "Account Ending In")),
        ("Account Registration Type", ("Individual", "Roth IRA"), ACCOUNTS),
        *(
            (n, ("Filled", "Cancelled"), STATUS)
            for n in ("Order Execution Status", "Trade Order State")
        ),
        ("Trade Settlement Status", ("Pending", "Cancelled"), SETTLEMENT),
        *((n, ("USD", "CAD"), NOT_USD) for n in ("ISO Currency", "Fee Currency", "Commission CCY")),
    ],
)
def test_a_column_that_changes_the_result_stops_the_file(
    name: str, values: tuple[str, str], message: str
) -> None:
    first, last = ([*BUY, value] for value in values)
    without = {**SAME, "Description": None}
    renamed_description = [*COLUMNS[:3], name, *COLUMNS[4:]]
    as_description = ([*BUY[:3], value, *BUY[4:]] for value in values)
    twice = ([*BUY, "", value] for value in values)
    for headings, rows, columns, kept in (
        ([*COLUMNS, name], (first, last), SAME, {}),
        ([*COLUMNS, name], (first, last), SAME, {name: "Label"}),
        ([*COLUMNS, name, name], twice, SAME, {}),
        (renamed_description, as_description, without, {}),
    ):
        with pytest.raises(MappingError, match=message) as error:
            read(headings, *rows, columns=columns, kept=kept)
        assert not any(
            text in str(error.value)
            for text in (*filter(None, values), "Label")
            if text not in ("USD", "Cash")
        )


@pytest.mark.parametrize("name", ["A/C No", "AC No", "A.C. No", "A/C_No", "Acc No"])
def test_one_account_is_read_but_not_kept(name: str) -> None:
    headings, row = [*COLUMNS, name], [*BUY, "1234"]
    assert read(headings, row).transactions
    with pytest.raises(MappingError, match="Column 9 can't be kept"):
        read(headings, row, kept={name: "Place"})
    with pytest.raises(MappingError, match="Column 9 can't be kept"):
        read([*COLUMNS, "Venue"], row, kept={"Venue": name})


def test_currency_and_status_are_also_checked_as_description() -> None:
    for name, value, message in (("Currency", "CAD", NOT_USD), ("Status", "Pending", STATUS)):
        row = [*BUY[:3], value, *BUY[4:]]
        with pytest.raises(MappingError, match=message):
            read(renamed(description=name), row, columns={**SAME, "Description": name})


@pytest.mark.parametrize(
    "name",
    [
        "Account",
        "Acct Name",
        "A/C No",
        "Brokerage Account Number",
        "AC No",
        "A.C. No",
        "A/C_No",
        "Acc No",
    ],
)
def test_an_account_is_never_the_description(name: str) -> None:
    with pytest.raises(MappingError, match="account can't be matched to Description") as error:
        read(renamed(description=name), BUY, columns={**SAME, "Description": name})
    assert name not in str(error.value).replace("an account", "")


@pytest.mark.parametrize(
    ("name", "values"),
    [
        ("Account", ("One", "", "One")),
        ("Account", ("One", "ONE", "one")),
        ("Account Registration Type", ("Individual", "Individual", "")),
        ("Trade Settlement Status", ("Settled", "Pending", "")),
        ("Account Status", ("Active", "Closed", "")),  # Not about the trade
        ("To Account", ("One", "Two", "")),  # The other side of a transfer
        ("Currency", ("USD", "", "usd")),
        ("Currency", ("US Dollar", "US DOLLARS", "U.S. Dollar")),
        ("Currency Name", ("United States Dollar", "US$", "USD")),
        ("Status", ("Completed", "", "EXECUTED")),
        ("Status", ("Filled", "Paid", "Cleared")),
        ("Settlement Status", ("Settled", "Pending", "")),  # The trade itself is done
        ("Settlement Status", ("Unsettled", "OPEN", "Completed")),
        ("Account Type", ("Cash", "MARGIN", "")),  # One account can have both
        ("Acct Type", ("Short", "Margin", "Cash")),
        ("Account Type", ("Individual", "", "INDIVIDUAL")),  # Only one type
        ("A/C Type", ("IRA", "IRA", "IRA")),
        ("State", ("NY", "NJ", "")),  # Could be a place
        ("Mystery", ("One", "CAD", "Cancelled")),  # An unknown name isn't caught
    ],
)
def test_a_column_that_changes_nothing_is_read(name: str, values: tuple[str, ...]) -> None:
    parsed = read([*COLUMNS, name], *([*BUY, value] for value in values))
    assert (len(parsed.transactions), parsed.review) == (3, [])


@pytest.mark.parametrize("name", ["Account", "Currency", "Status"])
def test_a_row_of_the_wrong_length_does_not_stop_the_file(name: str) -> None:
    good, shifted = [*BUY, "USD" if name == "Currency" else "Filled"], [*BUY, "x", "y"]
    parsed = read([*COLUMNS, name], good, shifted)
    assert [row.reason for row in parsed.review] == ["columns"]
