"""Schwab files with something wrong in them (#181). Good files: tests/golden."""

from decimal import Decimal

import pytest

from api.importers.reader import MAX_BYTES, ImportFileError
from api.importers.schwab import COLUMNS, read_schwab

HEADER = ",".join(COLUMNS)
BUY = ["03/02/2026", "Buy", "ALDX", "ALDER EXAMPLE INC", "2", "$10.00", "", "-$20.00"]
DIVIDEND = ["03/02/2026", "Cash Dividend", "ALDX", "ALDER EXAMPLE INC", "", "", "", "$1.00"]


def file(*rows: list[str]) -> bytes:
    lines = [HEADER, *(",".join(f'"{cell}"' for cell in row) for row in rows)]
    return ("\r\n".join(lines) + "\r\n").encode()


def changed(row: list[str], **cells: str) -> list[str]:
    names = ["date", "action", "symbol", "description", "quantity", "price", "fees", "amount"]
    return [cells.get(name, cell) for name, cell in zip(names, row, strict=True)]


def reasons(*rows: list[str]) -> list[str]:
    parsed = read_schwab(file(*rows))
    assert not parsed.transactions
    return [row.reason for row in parsed.review]


@pytest.mark.parametrize(
    ("cells", "reason"),
    [
        ({"date": "2026-03-02"}, "unreadable"),
        ({"date": "02/30/2026"}, "unreadable"),
        ({"date": "03/02/2026 as of "}, "unreadable"),
        ({"date": "03/02/2026 as of 03/03/2026"}, "unreadable"),
        ({"quantity": "two"}, "unreadable"),
        ({"quantity": "NaN"}, "unreadable"),
        ({"quantity": ""}, "missing"),
        ({"price": "$1,00"}, "unreadable"),
        ({"price": "1e3"}, "unreadable"),
        ({"price": "$0.123456789"}, "unreadable"),
        ({"price": ""}, "missing"),
        ({"fees": "free"}, "unreadable"),
        ({"amount": "($20.00)"}, "unreadable"),
        ({"amount": "-$1234567890123456"}, "unreadable"),
        ({"amount": ""}, "missing"),
        ({"symbol": ""}, "missing"),
        ({"symbol": "aldx"}, "symbol"),
    ],
)
def test_an_unreadable_value_needs_review(cells: dict[str, str], reason: str) -> None:
    assert reasons(changed(BUY, **cells)) == [reason]


@pytest.mark.parametrize(
    "row",
    [
        changed(BUY, amount="$20.00"),
        changed(BUY, quantity="-2"),
        changed(BUY, quantity="0"),
        changed(BUY, price="-$10.00"),
        changed(BUY, fees="-$1.00"),
        changed(BUY, fees="$21.00"),
        changed(BUY, action="Sell"),
        changed(DIVIDEND, action="Bank Interest", amount="-$1.00"),
    ],
)
def test_a_sign_that_contradicts_the_type_needs_review(row: list[str]) -> None:
    assert reasons(row) == ["sign"]


@pytest.mark.parametrize(
    "cells",
    [
        {"amount": "-$0.20"},
        {"amount": "$0.00"},
        {"amount": "-$2000.00"},
        {"fees": "$1.00"},  # Left out of the amount
        {"fees": "$1.00", "amount": "-$19.00"},  # Counted the wrong way
        {"action": "Sell", "fees": "$1.00", "amount": "$21.00"},
    ],
)
def test_an_amount_that_does_not_match_needs_review(cells: dict[str, str]) -> None:
    assert reasons(changed(BUY, **cells)) == ["amount_mismatch"]


@pytest.mark.parametrize("amount", ["-$20.01", "-$19.99"])
def test_the_brokers_amount_is_kept(amount: str) -> None:
    (item,) = read_schwab(file(changed(BUY, amount=amount))).transactions
    assert f"{item.amount:f}" == amount.replace("$", "")


@pytest.mark.parametrize("cells", [{"quantity": "1"}, {"price": "$1.00"}, {"fees": "$1.00"}])
def test_a_cash_row_with_trade_values_needs_review(cells: dict[str, str]) -> None:
    assert reasons(changed(DIVIDEND, **cells)) == ["unexpected_value"]


def test_the_label_is_the_action_and_never_the_description() -> None:
    parsed = read_schwab(file(changed(DIVIDEND, description="SECRET12345678")))
    assert [item.broker_label for item in parsed.transactions] == ["Cash Dividend"]
    assert "SECRET12345678" not in repr(parsed)


def test_tax_is_never_netted_into_the_dividend() -> None:
    tax = changed(DIVIDEND, action="NRA Tax Adj", amount="-$0.15")
    parsed = read_schwab(file(tax, DIVIDEND))
    assert [item.amount for item in parsed.transactions] == [Decimal("1.00")]
    assert [(row.reason, row.cells) for row in parsed.review] == [("unknown_action", tuple(tax))]


def test_a_journal_that_moves_shares_needs_review() -> None:
    assert reasons(changed(DIVIDEND, action="Journal")) == ["unexpected_value"]


def test_a_row_with_missing_or_extra_cells_needs_review() -> None:
    assert reasons(BUY[:-1], [*BUY, "x"]) == ["columns", "columns"]


NEW = ["03/02/2026", "Reverse Split", "ALDX", "ALDER EXAMPLE INC", "3", "", "", ""]
OLD = ["03/02/2026", "Reverse Split", "000000AA1", "ALDER XXXREVERSE SPLIT", "-30", "", "", ""]


@pytest.mark.parametrize(
    "rows",
    [
        [OLD, NEW],
        [NEW, changed(OLD, date="03/01/2026")],
        [NEW, changed(OLD, description="BIRCH XXXREVERSE SPLIT")],
        [NEW, changed(OLD, description="ALDER EXAMPLE INC")],
        [NEW, changed(OLD, quantity="30")],
        [changed(NEW, quantity="30"), changed(OLD, quantity="-3")],
        [NEW, changed(OLD, symbol="BIRX")],
        [changed(NEW, amount="$1.00"), OLD],
        [NEW, changed(OLD, quantity="x")],
    ],
)
def test_split_rows_that_do_not_pair_up_need_review(rows: list[list[str]]) -> None:
    assert reasons(*rows) == ["split", "split"]


def test_splits_of_one_fund_company_are_never_mixed_up() -> None:
    names = {"quantity": "10", "description": "ELM GOLD FUND"}
    gold = changed(NEW, symbol="GLDX", **names)
    oil = changed(NEW, symbol="OILX", quantity="30", description="ELM OIL FUND")
    old_gold = changed(OLD, quantity="-200", description="ELM GOLD FUXXXREVERSE SPLIT")
    old_oil = changed(OLD, quantity="-60", description="ELM OIL FUNXXXREVERSE SPLIT")
    good = read_schwab(file(gold, old_gold, oil, old_oil))
    assert {item.symbol: item.qty for item in good.transactions} == {"GLDX": -190, "OILX": -30}
    assert reasons(gold, oil, old_gold, old_oil) == ["split"] * 4
    assert reasons(gold, old_oil) == ["split"] * 2
    assert reasons(gold, old_gold, oil, changed(old_oil, quantity="60")) == ["split"] * 4
    assert reasons(gold, oil, old_oil) == ["split"] * 3  # One row is missing, so none is trusted


def test_a_ticker_with_two_splits_on_one_day_needs_review() -> None:
    """Such as cash and margin shares apart: neither row has all the shares before the split."""
    margin = [changed(NEW, quantity="1"), changed(OLD, quantity="-10")]
    assert reasons(NEW, OLD, *margin) == ["split"] * 4


def test_a_split_keeps_the_new_shares_label() -> None:
    new = changed(NEW, action="Stock Split")
    old = changed(OLD, action="Stock Split Adj", description="ALDER FORWARD SPLIT", quantity="-1")
    (item,) = read_schwab(file(new, old)).transactions
    assert (item.type, item.broker_label) == ("split", "Stock Split")


def test_a_split_comes_before_that_days_trades() -> None:
    late = "03/03/2026 as of 03/02/2026"
    parsed = read_schwab(file(changed(NEW, date=late), changed(OLD, date=late), BUY))
    assert [(item.seq, item.type) for item in parsed.transactions] == [(1, "split"), (2, "buy")]


def test_a_file_that_is_not_newest_first_is_refused() -> None:
    later = changed(BUY, date="03/03/2026 as of 03/01/2026")
    assert len(read_schwab(file(later, BUY)).transactions) == 2
    with pytest.raises(ImportFileError, match="newest first"):
        read_schwab(file(BUY, later))


def test_blank_lines_and_a_byte_order_mark_are_ignored() -> None:
    parsed = read_schwab(b"\xef\xbb\xbf" + file(BUY) + b"\r\n")
    assert [item.amount for item in parsed.transactions] == [Decimal("-20.00")]
    assert not parsed.review


def test_line_numbers_count_lines_not_rows() -> None:
    two_lines = changed(BUY, action="Mystery", description="ALDER\r\nEXAMPLE")
    assert [row.line for row in read_schwab(file(two_lines, changed(BUY, price=""))).review] == [
        2,
        4,
    ]


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"", "empty"),
        (b"\r\n", "empty"),
        (b"Symbol,Description,Secret 12345678\r\n", "not a Schwab transactions export"),
        (HEADER.encode(), "no transactions"),
        (b"\xff\xfe\x00", "not a text file"),
        (file(BUY) + b'"unfinished', "not a valid CSV"),
        (b"x" * (MAX_BYTES + 1), "too large"),
    ],
)
def test_a_file_that_is_not_a_schwab_export_is_refused(data: bytes, message: str) -> None:
    with pytest.raises(ImportFileError, match=message):
        read_schwab(data)


def test_error_messages_do_not_repeat_file_contents() -> None:
    secret = "SECRET12345678"
    with pytest.raises(ImportFileError) as error:
        read_schwab(f"{secret},{secret}\r\n".encode())
    assert secret not in str(error.value)
    row = [secret] * 8
    parsed = read_schwab(file(row, changed(BUY, amount=secret)))
    assert [secret in item.message for item in parsed.review] == [False, False]
    assert secret not in repr(parsed)
