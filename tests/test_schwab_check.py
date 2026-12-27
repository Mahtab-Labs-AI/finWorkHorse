"""Reading Schwab's files for the comparison (#205, #208, #210). All data is made up."""

import os
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from api.importers.reader import ImportFileError
from api.importers.schwab import COLUMNS
from tools.schwab_check import __main__ as program
from tools.schwab_check.files import (
    POSITIONS,
    REALIZED,
    known_headings,
    read_positions,
    read_realized,
    read_transactions,
    same_account,
)
from tools.schwab_check.folder import read_folder
from tools.schwab_check.ours import LeftOut, OurSide, build_ours, join_files

SECRET = "SECRET98765432"
TITLE = (
    "Realized Gain/Loss - Lot Details for Individual XXXX-0123 as of Fri Dec 04  10:00:00 EST 2026"
)
RANGE = " from 01/01/2026 to 12/04/2026"
LOT = {
    "Symbol": "ALDX",
    "Name": "ALDER EXAMPLE INC",
    "Closed Date": "03/04/2026",
    "Opened Date": "03/02/2026",
    "Quantity": "1,000",
    "Proceeds": "$1,200.00",
    "Cost Basis (CB)": "$1,250.50",
    "Gain/Loss ($)": "-$50.50",
    "Term": "Short Term",
    "Wash Sale?": "No",
}
HELD = ["ALDX", "ALDER EXAMPLE INC", "6", "$60.00", ""]
TOTAL = ["Account Total", "--", "--", "$60.00", ""]
HEADINGS = ["Symbol", "Description", "Qty (Quantity)", "Cost Basis", ""]
BUY = ["03/02/2026", "Buy", "ALDX", "ALDER EXAMPLE INC", "10", "$10.00", "", "-$100.00"]
NO_SHARES = {"symbol": "", "quantity": "", "price": ""}
SELL = ["03/04/2026", "Sell", "ALDX", "ALDER EXAMPLE INC", "4", "$12.00", "", "$48.00"]


def text(*rows: list[str]) -> bytes:
    return "".join(",".join(f'"{cell}"' for cell in row) + "\r\n" for row in rows).encode()


def transactions(*rows: list[str]) -> bytes:
    return text(list(COLUMNS), *rows)


def realized(*lots: dict[str, str], title: str = TITLE + RANGE) -> bytes:
    rows = [[(LOT | lot).get(name, "") for name in REALIZED] for lot in lots or ({},)]
    return text([title, *[""] * 24], list(REALIZED), *rows)


def positions(*rows: list[str], who: str = "Individual ...123", day: str = "2026/12/04") -> bytes:
    title = [f"Positions for account {who} as of 10:00 AM ET, {day}"]
    return text(title) + b"\r\n" + text(HEADINGS, *(rows or (HELD, TOTAL)))


def untitled(*rows: list[str], days: list[str] | None = None) -> bytes:
    """A positions file without its title line, with the date in the last column."""
    rows = rows or (HELD, TOTAL)
    days = days or ["2026-12-04"] * len(rows)
    dated = [[*row, day] for row, day in zip(rows, days, strict=True)]
    return text([*HEADINGS, "Snapshot Date"], *dated)


def changed(row: list[str], **cells: str) -> list[str]:
    names = ["date", "action", "symbol", "description", "quantity", "price", "fees", "amount"]
    return [cells.get(name, cell) for name, cell in zip(names, row, strict=True)]


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    (tmp_path / "transactions.csv").write_bytes(transactions(SELL, BUY))
    (tmp_path / "realized.csv").write_bytes(realized())
    (tmp_path / "positions.csv").write_bytes(positions())
    return tmp_path


# Schwab's realized gain/loss file


def test_a_closed_lot_is_read() -> None:
    file = read_realized(realized({"Disallowed Loss": "$50.50", "Wash Sale?": "Yes"}))
    (lot,) = file.lots
    assert (lot.symbol, lot.closed, lot.opened) == ("ALDX", date(2026, 3, 4), date(2026, 3, 2))
    assert (lot.qty, lot.proceeds, lot.cost) == (1000, 1200, Decimal("1250.50"))
    assert (lot.gain, lot.term) == (Decimal("-50.50"), "short")
    assert (lot.wash_sale, lot.disallowed) == (True, Decimal("50.50"))
    assert (file.start, file.end) == (date(2026, 1, 1), date(2026, 12, 4))


@pytest.mark.parametrize("cost", ["--", "N/A", "Missing", "Incomplete"])
def test_a_lot_without_history_has_no_cost_and_no_opened_date(cost: str) -> None:
    (lot,) = read_realized(realized({"Opened Date": "Various", "Cost Basis (CB)": cost})).lots
    assert (lot.opened, lot.cost) == (None, None)


@pytest.mark.parametrize(
    "cells",
    [
        {"Closed Date": "2026-03-04"},
        {"Opened Date": "2026-03-02"},
        {"Symbol": ""},
        {"Quantity": "--"},
        {"Proceeds": "($1,200.00)"},
        {"Proceeds": "--"},
        {"Term": "Medium Term"},
        {"Wash Sale?": "Maybe"},
    ],
)
def test_a_line_that_cannot_be_read_is_kept_apart(cells: dict[str, str]) -> None:
    file = read_realized(realized({}, cells))
    assert (len(file.lots), [line.number for line in file.unread]) == (1, [4])
    assert file.lots[0].line == 3  # Under the title and the headings


def test_a_total_line_is_not_a_lot() -> None:
    file = read_realized(realized({}, {"Symbol": "Total", "Closed Date": "", "Term": ""}))
    assert (len(file.lots), len(file.unread)) == (1, 0)


def test_a_total_line_does_not_count_as_a_row() -> None:
    total = {"Symbol": "Total", "Closed Date": ""}
    assert len(read_realized(realized(*[{}] * 1499, total)).lots) == 1499
    with pytest.raises(ImportFileError, match="cut off"):
        read_realized(realized(*[{}] * 1500, total))


def test_blank_lines_above_the_title_are_skipped() -> None:
    assert read_realized(b"\r\n\r\n" + realized()).lots[0].line == 5


@pytest.mark.parametrize(
    "who", ["All Accounts", "All-Accounts", "AllAccounts", "All_Accounts", "All Brokerage Accounts"]
)
def test_a_file_of_all_accounts_is_refused(who: str) -> None:
    title = TITLE.replace("Individual XXXX-0123", who) + RANGE
    with pytest.raises(ImportFileError, match="all accounts"):
        read_realized(realized(title=title))
    with pytest.raises(ImportFileError, match="all accounts"):
        read_positions(positions(who=who))


@pytest.mark.parametrize("who", ["Small Accounts", "All Subaccounts", "Overall_Accounts"])
def test_an_account_name_can_look_like_the_words_for_all_accounts(who: str) -> None:
    title = TITLE.replace("Individual XXXX-0123", who) + RANGE
    assert read_realized(realized(title=title)).account == who


def test_the_older_name_of_the_cost_column_is_known() -> None:
    old = realized().replace(b'"Cost Basis (CB)"', b'"Cost Basis"')
    assert read_realized(old).lots[0].cost == Decimal("1250.50")


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"\xff\xfe\x00",
        realized().split(b"\r\n", 1)[1],  # No title
        realized(title=TITLE),  # No dates
        realized(title="Realized Gain/Loss for Individual XXXX-0123"),
        realized().replace(b'"Term"', b'"Holding"'),
        realized().replace(b'"Name","Closed Date"', b'"Closed Date","Name"'),
        realized().replace(b'"Term",', b""),
        b"\r\n".join(realized().split(b"\r\n")[:2]),  # Headings only
        realized({"Symbol": "Total", "Closed Date": ""}),  # No lots
    ],
)
def test_an_unknown_realized_layout_is_refused(data: bytes) -> None:
    with pytest.raises(ImportFileError):
        read_realized(data)


# Schwab's positions file


def test_a_holding_is_read_and_cash_is_not() -> None:
    names = ("Futures Cash", "Futures Positions Market Value", "Cash & Cash Investments")
    cash = [[name, "--", "--", "--", ""] for name in names]
    file = read_positions(positions(HELD, *cash, TOTAL))
    (held,) = file.holdings
    assert (held.symbol, held.qty, held.cost) == ("ALDX", 6, 60)
    assert held.line == 4  # Under the title, a blank line and the headings
    assert (file.day, file.unread) == (date(2026, 12, 4), [])


@pytest.mark.parametrize("blank", [b"", b'""', b",,,,", b" ", b'"",""\r\n'])
def test_a_line_without_text_under_the_title_is_blank(blank: bytes) -> None:
    title, _, table = positions().split(b"\r\n", 2)
    data = b"\r\n".join([title, blank, table])
    (held,) = read_positions(data).holdings
    assert data.split(b"\r\n")[held.line - 1].startswith(b'"ALDX"')
    assert known_headings(data, POSITIONS) == HEADINGS


def test_the_columns_can_be_in_another_order() -> None:
    title = positions().split(b"\r\n")[0] + b"\r\n"
    names = ["Description", "Symbol", "Quantity", "Cost Basis"]
    cash = ["--", "Cash & Cash Investments", "--", "--"]
    file = read_positions(title + text(names, ["ALDER", "ALDX", "6", "$60.00"], cash))
    assert ([held.symbol for held in file.holdings], file.unread) == (["ALDX"], [])


@pytest.mark.parametrize(
    ("one", "other", "same"),
    [
        ("Individual XXXX-0123", "Individual ...123", True),
        ("Individual XXXX-0123", "Individual ...9123", False),
        ("Individual ...123", "Individual ...456", False),
        ("Individual ...123", "Nickname", None),  # Nothing to compare
        ("Roth 2020", "Individual ...123", None),  # A nickname, not an account number
        ("Tax2020", "Individual ...123", None),
        ("Individual X100", "Individual ...123", None),
        ("Individual ****0123", "Individual...123", True),
    ],
)
def test_account_endings_are_compared_as_far_as_both_go(
    one: str, other: str, same: bool | None
) -> None:
    assert same_account(one, other) is same


@pytest.mark.parametrize("cost", ["N/A", "Incomplete"])
def test_a_holding_can_lack_a_cost_but_not_a_quantity(cost: str) -> None:
    no_cost, no_qty = ["BIRX", "", "1", cost, ""], ["ELMX", "", "--", "$1.00", ""]
    file = read_positions(positions(no_cost, no_qty, ["GUMX"]))
    assert [(held.symbol, held.cost) for held in file.holdings] == [("BIRX", None)]
    assert len(file.unread) == 2


@pytest.mark.parametrize(
    "data",
    [
        b"",
        positions(who="All-Accounts").replace(b"account All", b"All"),
        positions(day="yesterday"),
        positions().replace(b'"Cost Basis"', b'"Basis"'),
        positions().replace(b'"Description"', b'"Cost Basis"'),  # Twice
        untitled().replace(b'"Description"', b'"Snapshot Date"'),
        untitled().replace(b'"Cost Basis"', b'"Basis"'),
        untitled().replace(b'"Symbol"', b'"Ticker"'),
    ],
)
def test_an_unknown_positions_layout_is_refused(data: bytes) -> None:
    with pytest.raises(ImportFileError):
        read_positions(data)


def test_a_positions_file_without_its_title_is_read() -> None:
    file = read_positions(untitled())
    assert [(held.symbol, held.qty, held.cost) for held in file.holdings] == [("ALDX", 6, 60)]
    assert file.holdings[0].line == 2
    assert (file.account, file.day, file.has_total) == (None, date(2026, 12, 4), True)


@pytest.mark.parametrize("above", [b"\xef\xbb\xbf", b"\r\n", b'"",""\r\n'])
def test_bytes_above_the_headings_do_not_hide_them(above: bytes) -> None:
    data = above + untitled()
    (held,) = read_positions(data).holdings
    assert data.split(b"\r\n")[held.line - 1].startswith(b'"ALDX"')
    assert known_headings(data, POSITIONS) == [*HEADINGS, "Snapshot Date"]


@pytest.mark.parametrize("day", ["", "--"])
def test_only_a_holding_needs_a_snapshot_date(day: str) -> None:
    cash = ["Cash & Cash Investments", "--", "--", "--", ""]
    file = read_positions(untitled(HELD, cash, TOTAL, days=["2026-12-04", day, day]))
    assert (file.day, file.unread) == (date(2026, 12, 4), [])


@pytest.mark.parametrize(
    "days",
    [
        ["2026-12-04", "2026-12-05", "2026-12-04"],
        ["2026-12-04", "", "2026-12-04"],
        ["2026-12-04", "2026-12-04", "2026-12-05"],
        *(["12/04/2026"] * 3, ["20261204"] * 3, ["2026-02-30"] * 3, [""] * 3, [SECRET] * 3),
    ],
)
def test_snapshot_dates_that_differ_or_cannot_be_read_are_refused(days: list[str]) -> None:
    with pytest.raises(ImportFileError, match="snapshot dates") as error:
        read_positions(untitled(HELD, ["BIRX", *HELD[1:]], TOTAL, days=days))
    assert SECRET not in str(error.value)


def test_a_positions_file_without_any_date_is_refused() -> None:
    with pytest.raises(ImportFileError, match="no date"):
        read_positions(text(HEADINGS, HELD, TOTAL))


def test_a_title_and_a_snapshot_date_must_agree() -> None:
    title = positions().split(b"\r\n")[0] + b"\r\n"
    file = read_positions(title + untitled())
    assert (file.account, file.day) == ("Individual ...123", date(2026, 12, 4))
    with pytest.raises(ImportFileError, match="differ"):
        read_positions(title + untitled(days=["2026-12-03"] * 2))


CASH = ["Cash & Cash Investments", "--", "--", "--", ""]
GRAND_TOTAL = ["Positions Total", *TOTAL[1:]]


@pytest.mark.parametrize(
    "rows",
    [
        (HELD, TOTAL, HELD, TOTAL),
        (HELD, TOTAL, HELD, GRAND_TOTAL),
        (HELD, CASH, HELD, CASH, TOTAL),  # Only one total, for all of them
    ],
)
def test_an_untitled_file_of_several_accounts_is_refused(rows: tuple[list[str], ...]) -> None:
    with pytest.raises(ImportFileError, match="several accounts"):
        read_positions(untitled(*rows))


def test_a_file_with_the_title_of_one_account_can_have_two_total_lines() -> None:
    assert read_positions(positions(HELD, GRAND_TOTAL, TOTAL)).has_total


@pytest.mark.parametrize("last", [HELD, ["GUMX", "", "--", "", ""]])
def test_a_file_that_goes_on_after_its_total_line_may_be_cut_off(last: list[str]) -> None:
    for data in (positions(HELD, TOTAL, last), untitled(HELD, TOTAL, last)):
        assert not read_positions(data).has_total
    assert read_positions(untitled(HELD, TOTAL, CASH)).has_total


# The folder


@pytest.mark.parametrize("kind", ["repo", "worktree"])
@pytest.mark.parametrize("below", [False, True])
def test_a_folder_in_a_repo_is_refused(folder: Path, kind: str, below: bool) -> None:
    git = (folder.parent if below else folder) / ".git"
    try:
        _ = git.mkdir() if kind == "repo" else git.write_text("gitdir: elsewhere")
        with pytest.raises(ImportFileError, match="git"):
            read_folder(str(folder))
    finally:
        _ = git.rmdir() if git.is_dir() else git.unlink(missing_ok=True)


def test_a_link_to_a_folder_in_a_repo_is_refused(folder: Path) -> None:
    real, link = folder / "real", folder / "link"
    (real / ".git").mkdir(parents=True)
    link.symlink_to(real)
    with pytest.raises(ImportFileError, match="git"):
        read_folder(str(link))


PRIVATE = ["average_cost.txt", "ticker_changes.txt"]


@pytest.mark.parametrize("name", ["transactions.csv", "realized.csv", *PRIVATE])
def test_a_linked_file_is_refused(folder: Path, name: str) -> None:
    (folder / name).unlink(missing_ok=True)
    (folder / name).symlink_to(folder / "positions.csv")
    with pytest.raises(ImportFileError):
        read_folder(str(folder))


@pytest.mark.parametrize(
    "name",
    [
        *("transactions (1).csv", "Transactions-2.csv", "average_cost.csv"),
        *("realized-2.csv", "positions (1).csv", "my_average_cost.txt", "avg_cost.txt"),
        *("Individual_XXX123_Transactions_20261204.csv", "Copy of realized.CSV"),
        *("Individual_Transactions.csv.zip", "Individual_Transactions", "export.xlsx"),
    ],
)
def test_a_file_that_would_be_missed_is_refused(folder: Path, name: str) -> None:
    (folder / name).write_bytes(b"")
    with pytest.raises(ImportFileError):
        read_folder(str(folder))


def test_a_folder_in_the_folder_is_refused(folder: Path) -> None:
    (folder / "2025").mkdir()
    with pytest.raises(ImportFileError, match="doesn't use"):
        read_folder(str(folder))


def test_our_own_details_and_hidden_files_are_no_exports(folder: Path) -> None:
    (folder / "details.csv").write_bytes(b"")
    (folder / "._transactions.csv").write_bytes(b"")
    assert len(read_folder(str(folder)).transactions) == 1


def test_transactions_files_are_in_the_order_of_their_numbers(folder: Path) -> None:
    (folder / "transactions.csv").unlink()
    for number in (10, 2, 1):
        (folder / f"transactions-{number}.csv").write_text(str(number))
    assert read_folder(str(folder)).transactions == [b"1", b"2", b"10"]


@pytest.mark.parametrize("name", PRIVATE)
def test_a_private_list_is_never_named(folder: Path, name: str) -> None:
    (folder / name).mkdir()
    with pytest.raises(ImportFileError, match=r"^A file in the folder can't be used\."):
        read_folder(str(folder))


def test_the_realized_file_is_optional(folder: Path) -> None:
    (folder / "realized.csv").unlink()
    assert read_folder(str(folder)).realized is None


@pytest.mark.parametrize("name", ["transactions.csv", "positions.csv"])
def test_a_missing_file_is_refused(folder: Path, name: str) -> None:
    (folder / name).unlink()
    with pytest.raises(ImportFileError, match="no "):
        read_folder(str(folder))


# Files that may be cut off


@pytest.mark.parametrize("count", [1500, 10000])
def test_a_file_that_may_be_cut_off_is_refused(count: int) -> None:
    with pytest.raises(ImportFileError, match="cut off"):
        read_transactions(transactions(*[BUY] * count))
    with pytest.raises(ImportFileError, match="cut off"):
        read_realized(realized(*[{}] * count))


def test_one_row_more_or_less_is_accepted() -> None:
    for count in (1499, 1501):
        assert len(read_transactions(transactions(*[BUY] * count)).transactions) == count


# Our side: several transactions files as one history


def ours(*files: list[list[str]], average_cost: bytes = b"", changes: bytes = b"") -> OurSide:
    history = join_files([read_transactions(transactions(*rows)) for rows in files])
    return build_ours(history, average_cost, changes)


@pytest.mark.parametrize("newest_first", [True, False])
def test_files_are_joined_in_the_order_of_their_dates(newest_first: bool) -> None:
    files = [[SELL], [BUY]] if newest_first else [[BUY], [SELL]]
    side = ours(*files)
    assert [(lot.qty_remaining, lot.cost_remaining) for lot in side.lots.lots] == [(6, 60)]
    # Lines start again in every file, so each row keeps the number that `columns` shows
    places = [(row.file, row.item.lines, row.item.type) for row in side.transactions.values()]
    sold, bought = (1, 2) if newest_first else (2, 1)
    assert places == [(bought, (2,), "buy"), (sold, (2,), "sell")]


@pytest.mark.parametrize(
    "newer",
    [
        changed(SELL, date="03/02/2026"),
        changed(SELL, date="03/02/2026 as of 03/01/2026"),  # The day of posting counts
        changed(SELL, date="03/02/2026", action="Mystery"),  # On the review list
    ],
)
def test_files_that_share_a_day_are_refused(
    folder: Path, capsys: pytest.CaptureFixture[str], newer: list[str]
) -> None:
    with pytest.raises(ImportFileError, match="overlap"):
        ours([SELL, newer], [BUY])
    (folder / "transactions-2.csv").write_bytes(transactions(SELL, newer))
    (folder / "transactions.csv").write_bytes(transactions(BUY))
    code, out = run(capsys, "columns", str(folder))
    assert (code, "The dates of two transactions files overlap." in out) == (2, True)


def test_files_with_dates_inside_another_files_dates_are_refused() -> None:
    inside = changed(BUY, date="03/03/2026")
    with pytest.raises(ImportFileError, match="overlap"):
        ours([SELL, BUY], [inside])


def test_a_file_without_a_readable_date_is_refused() -> None:
    with pytest.raises(ImportFileError, match="No date"):
        ours([changed(BUY, date="yesterday")], [SELL])


def test_a_late_row_is_numbered_after_the_older_files_rows() -> None:
    late = changed(SELL, date="03/05/2026 as of 03/02/2026")
    side = ours([late], [BUY])
    assert [row.item.seq for row in side.transactions.values()] == [1, 2]
    assert [(closure.qty, closure.realized_pnl) for closure in side.lots.closures] == [(4, 8)]


def test_a_late_split_still_comes_first_on_its_date() -> None:
    day = "03/05/2026 as of 03/02/2026"
    new = [day, "Reverse Split", "ALDX", "ALDER EXAMPLE INC", "1", "", "", ""]
    old = [day, "Reverse Split", "00000EXA1", "ALDER EXXXREVERSE SPLIT", "-10", "", "", ""]
    side = ours([new, old], [BUY])
    rows = [(row.item.type, row.item.seq, row.item.lines) for row in side.transactions.values()]
    assert rows == [("split", 1, (2, 3)), ("buy", 2, (2,))]


# Our side: securities that are left out


CONTRACT = "ALDX 06/19/2026 15.00 C"
CASH_ONLY = {"quantity": "", "price": "", "amount": "$5.00"}


@pytest.mark.parametrize(
    ("cells", "reason"),
    [
        ({"action": "Reinvest Shares"}, "reinvested dividend"),
        ({"action": "Reinvest Dividend", **CASH_ONLY}, "reinvested dividend"),
        ({"action": "Return Of Capital", **CASH_ONLY}, "return of capital"),
        ({"action": "Stock Merger", "price": "", "amount": ""}, "corporate action"),
        ({"action": "Stock Split", "price": "", "amount": ""}, "split"),
        ({"action": "Journal", "price": "", "amount": ""}, "shares moved between accounts"),
        ({"action": "Journal", **CASH_ONLY}, "row that can't be read"),
        ({"action": "Mystery"}, "unknown action"),
        ({"quantity": "ten"}, "row that can't be read"),
        ({"date": "3/2/2026"}, "row that can't be read"),
        ({"amount": "-$90.00"}, "row that can't be read"),
    ],
)
def test_any_row_that_could_make_lots_wrong_leaves_out_its_security(
    cells: dict[str, str], reason: str
) -> None:
    row, other = changed(BUY, **cells), changed(BUY, symbol="BIRX")
    side = ours([SELL, row, BUY, other])
    assert side.left_out == [LeftOut("ALDX", reason, row[1], file=1, line=3)]
    assert [lot.security_id for lot in side.lots.lots] == ["BIRX"]
    assert (side.lots.closures, side.lots.flags, side.unplaced) == ([], [], [])


def test_every_reason_is_kept_once_with_its_first_row() -> None:
    payment = changed(BUY, action="Return Of Capital", **CASH_ONLY)
    reinvested = changed(BUY, action="Reinvest Shares")
    side = ours([reinvested, reinvested, payment, BUY], average_cost=b"ALDX")
    assert side.left_out == [
        LeftOut("ALDX", "average cost", None),
        LeftOut("ALDX", "reinvested dividend", "Reinvest Shares", file=1, line=2),
        LeftOut("ALDX", "return of capital", "Return Of Capital", file=1, line=4),
    ]


@pytest.mark.parametrize("symbol", ["00000EXA1", "ALDX/PRA", "ALDX/WS"])
def test_a_symbol_that_is_no_ticker_leaves_out_only_that_symbol(symbol: str) -> None:
    side = ours([changed(BUY, symbol=symbol), BUY])
    assert side.left_out == [LeftOut(symbol, "not a ticker", "Buy", file=1, line=2)]
    assert [lot.security_id for lot in side.lots.lots] == ["ALDX"]
    assert side.unplaced == []


@pytest.mark.parametrize(
    "action", ["Stock Merger", "Stock Split Adj", "Mandatory Reorg Exc", "Journal", "Mystery"]
)
def test_a_security_number_may_stand_for_a_ticker_that_we_hold(action: str) -> None:
    side = ours([changed(BUY, action=action, symbol="00000EXA1", price="", amount=""), BUY])
    assert [each.symbol for each in side.left_out] == ["00000EXA1"]
    assert [row.item.line for row in side.unplaced] == [2]


def test_an_exercised_warrant_leaves_out_the_shares_too() -> None:
    warrant = changed(BUY, action="Exchange or Exercise", symbol="ALDX/WS/A")
    side = ours([warrant, BUY])
    assert [each.symbol for each in side.left_out] == ["ALDX/WS/A", "ALDX"]


@pytest.mark.parametrize("action", ["Buy to Open", "Expired"])
def test_an_option_trade_leaves_the_shares_in(action: str) -> None:
    side = ours([changed(BUY, action=action, symbol=CONTRACT), BUY])
    assert side.left_out == [LeftOut(CONTRACT, "option", action, file=1, line=2)]
    assert [lot.security_id for lot in side.lots.lots] == ["ALDX"]


@pytest.mark.parametrize("action", ["Assigned", "Exchange or Exercise"])
@pytest.mark.parametrize(
    ("shares", "root"), [("ALDX", "ALDX"), ("BRK/B", "BRKB"), ("BRK/B", "BRK/B"), ("ALDX", "ALDX1")]
)
def test_an_assignment_leaves_out_the_shares_too(action: str, shares: str, root: str) -> None:
    contract = f"{root} 06/19/2026 15.00 P"
    side = ours([changed(BUY, action=action, symbol=contract), changed(BUY, symbol=shares)])
    assert side.left_out == [
        LeftOut(contract, "option", action, file=1, line=2),
        LeftOut(shares.replace("/", "."), "option assigned or exercised", action, file=1, line=2),
    ]
    assert side.lots.lots == []


def test_a_contract_that_is_spelled_differently_still_leaves_out_its_shares() -> None:
    side = ours([changed(BUY, action="Assigned", symbol="ALDX JUN 19 2026 $15 CALL"), BUY])
    assert [each.symbol for each in side.left_out] == ["ALDX JUN 19 2026 $15 CALL", "ALDX"]


def test_an_assignment_without_shares_in_the_files_leaves_out_only_the_option() -> None:
    contract = "ZZZZ 06/19/2026 15.00 C"  # Such as an index
    side = ours([changed(BUY, action="Assigned", symbol=contract), BUY])
    assert [(each.symbol, each.reason) for each in side.left_out] == [(contract, "option")]
    assert len(side.lots.lots) == 1


def test_the_private_list_leaves_out_its_tickers() -> None:
    rows = [changed(BUY, symbol="BRK/B"), changed(BUY, symbol="BIRX"), BUY]
    side = ours(rows, average_cost=b"\xef\xbb\xbfBRK.B\r\n\r\n BIRX \r\n")
    assert {each.symbol for each in side.left_out} == {"BRK.B", "BIRX"}
    assert [lot.security_id for lot in side.lots.lots] == ["ALDX"]


@pytest.mark.parametrize("data", [b"aldx", b"ALDX, BIRX", b"\xff\xfe", SECRET.encode()])
def test_a_private_list_that_cannot_be_read_is_refused_without_naming_it(data: bytes) -> None:
    with pytest.raises(ImportFileError, match=r"^A file in the folder can't be used\."):
        ours([BUY], average_cost=data)


def test_rows_that_name_no_security_are_kept_apart() -> None:
    rows = [
        BUY[:-1],  # Too few cells, so none is sure to be the symbol
        changed(BUY, symbol=""),
        changed(BUY, **NO_SHARES),  # A trade without a symbol and a quantity is no cash
        changed(BUY, **NO_SHARES, action=""),
        changed(BUY, **NO_SHARES, action="Assigned"),
        changed(BUY, **NO_SHARES, action="Reorganized Issue"),
        changed(BUY, action="Mystery", symbol=""),
        changed(BUY, **NO_SHARES, action="Reinvest Shares"),
        changed(BUY, **NO_SHARES, action="Mystery", amount=""),  # No amount, so no cash
        changed(BUY, action="Mystery", symbol="NO NUMBER"),
    ]
    side = ours([*rows, BUY])
    assert [(row.file, row.item.line) for row in side.unplaced] == [(1, n) for n in range(2, 12)]
    assert (len(side.lots.lots), side.left_out) == (1, [])


@pytest.mark.parametrize("action", ["MoneyLink Transfer", "Bank Interest", "Interest Adj"])
def test_cash_without_a_security_is_no_problem(action: str) -> None:
    side = ours([changed(BUY, **NO_SHARES, action=action), BUY])
    assert (len(side.lots.lots), side.left_out, side.unplaced) == (1, [], [])


def test_a_sale_of_too_many_shares_stays_visible() -> None:
    side = ours([changed(SELL, quantity="15", amount="$180.00"), BUY])
    assert [(flag.security_id, flag.reason) for flag in side.lots.flags] == [
        ("ALDX", "insufficient_lots")
    ]
    assert side.left_out == []


def test_our_side_does_not_show_the_rows_that_wait_for_a_person() -> None:
    side = ours([changed(BUY, symbol="", description=SECRET), changed(BUY, description=SECRET)])
    assert SECRET not in repr(side)


# The command


def run(capsys: pytest.CaptureFixture[str], *args: str) -> tuple[int, str]:
    code = program.main(args)
    out, err = capsys.readouterr()
    assert err == ""
    return code, out


def test_columns_shows_only_headings(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, out = run(capsys, "columns", str(folder))
    assert code == 0
    assert out.count("Layout: known") == 3
    assert "Empty heading in column 5" in out  # Each positions line ends with a comma
    assert "Unknown" not in out
    assert "Cost Basis (CB)" in out
    assert "Check that all files are of the same account." in out
    for private in ("ALD", "0123", "123", "1,200", "2026", "Individual", str(folder)):
        assert private not in out


def test_the_headings_of_a_public_positions_sample_are_known() -> None:
    names = (
        *("Symbol", "Description", "Qty (Quantity)", "Price", "Cost/Share"),
        *("Price Chng $ (Price Change $)", "Price Chng % (Price Change %)"),
        *("Mkt Val (Market Value)", "Day Chng $ (Day Change $)", "Day Chng % (Day Change %)"),
        *("Cost Basis", "Gain $ (Gain/Loss $)", "Gain % (Gain/Loss %)"),
        *("% of Acct (% of Account)", "Asset Type", ""),
    )
    title = positions().split(b"\r\n")[0] + b"\r\n\r\n"
    assert known_headings(title + text(list(names)), POSITIONS) == list(names)


def test_an_unknown_heading_is_shown_by_its_place(
    folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (folder / "realized.csv").write_bytes(realized().replace(b'"Term"', f'"{SECRET}"'.encode()))
    code, out = run(capsys, "columns", str(folder))
    assert code == 2
    assert "Unknown heading in column 14" in out
    assert "Can't be used: This is not a Schwab realized gain/loss export" in out
    assert SECRET not in out


def test_without_a_known_heading_the_title_is_not_taken_for_headings(
    folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    title = positions().split(b"\r\n")[0] + b"\r\n"
    (folder / "positions.csv").write_bytes(title + text(["A", "B", "C"], ["ALDX", "", ""]))
    _, out = run(capsys, "columns", str(folder))
    assert [f"Unknown heading in column {n}" in out for n in (1, 2, 3, 4)] == [True] * 3 + [False]


def test_a_refused_file_with_a_known_layout_is_not_called_unknown(
    folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (folder / "transactions.csv").write_bytes(transactions(BUY, SELL))  # Oldest first
    code, out = run(capsys, "columns", str(folder))
    assert (code, "not known" in out) == (2, False)
    assert "Can't be used: The rows must be newest first" in out


def test_accounts_that_cannot_be_compared_are_no_reason_to_refuse(
    folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for data in (positions(who="Nickname"), untitled()):
        (folder / "positions.csv").write_bytes(data)
        code, out = run(capsys, "columns", str(folder))
        assert (code, "Check that all files are of the same account." in out) == (0, True)
        assert "Nickname" not in out


def test_two_files_are_enough(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (folder / "realized.csv").unlink()
    (folder / "positions.csv").write_bytes(untitled())
    code, out = run(capsys, "columns", str(folder))
    assert (code, out.count("Layout: known"), "realized" in out) == (0, 2, False)
    assert "Unknown" not in out
    assert "2026" not in out


@pytest.mark.parametrize(
    ("day", "expected", "message"),
    [
        ("2026-03-03", 2, "positions.csv is older than the last transaction."),
        ("2026-03-04", 0, None),
        ("2026-03-05", 0, "Check that the transactions go up to the day of positions.csv."),
    ],
)
def test_the_snapshot_date_is_compared_with_the_last_transaction(
    folder: Path,
    capsys: pytest.CaptureFixture[str],
    day: str,
    expected: int,
    message: str | None,
) -> None:
    (folder / "positions.csv").write_bytes(untitled(days=[day] * 2))
    code, out = run(capsys, "columns", str(folder))
    assert code == expected
    if message:
        assert message in out
    else:
        assert "day of positions.csv" not in out


def test_a_layout_with_unreadable_lines_is_reported(
    folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (folder / "realized.csv").write_bytes(realized({"Term": SECRET}))
    code, out = run(capsys, "columns", str(folder))
    assert (code, SECRET in out) == (2, False)
    assert "Some lines can't be read" in out


@pytest.mark.parametrize(
    "cells",
    [
        *({"date": "3/4/2026"}, {"quantity": "four"}, {"price": ""}),
        *({"amount": "$99.00"}, {"amount": "-$48.00"}),
        {"date": "12/20/26", "action": "Buy to Open"},
        {"date": "12/02/2026 as of 12/1/26", "action": "Buy to Open"},
        {"action": ""},
        {"symbol": "ALDX.B"},
        {"action": "Cash Dividend", "price": ""},
        {**NO_SHARES, "action": "Interest Adj", "amount": ""},
        NO_SHARES,  # A sale of nothing
    ],
)
def test_unreadable_transactions_are_reported(
    folder: Path, capsys: pytest.CaptureFixture[str], cells: dict[str, str]
) -> None:
    (folder / "transactions.csv").write_bytes(transactions(changed(SELL, **cells), BUY))
    code, out = run(capsys, "columns", str(folder))
    assert (code, "Some lines can't be read" in out) == (2, True)


def test_a_line_break_in_the_first_row_does_not_hide_the_headings(
    folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (folder / "transactions.csv").write_bytes(
        transactions(changed(SELL, description="ALDER\nINC"), BUY)
    )
    code, out = run(capsys, "columns", str(folder))
    assert (code, "Known headings: none" in out) == (0, False)


def test_broken_headings_are_not_replaced_by_the_title(
    folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    title = positions().split(b"\r\n")[0] + b"\r\n"
    (folder / "positions.csv").write_bytes(title + b'"Symbol"x,"Quantity"\r\n')
    code, out = run(capsys, "columns", str(folder))
    assert (code, "heading in column 1\n" in out) == (2, False)


def test_a_positions_file_without_a_total_may_be_cut_off(
    folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (folder / "positions.csv").write_bytes(positions(HELD))
    code, out = run(capsys, "columns", str(folder))
    assert (code, out.count("Layout: known")) == (2, 3)
    assert "positions.csv doesn't end with a total line, so it may be cut off." in out


@pytest.mark.parametrize(
    ("dates", "expected"),
    [
        ("01/01/2020 to 12/04/2020", 2),
        ("03/05/2026 to 12/04/2026", 2),
        ("03/04/2026 to 12/04/2026", 0),  # Some days in common are enough
        ("01/01/2020 to 03/02/2026", 0),
    ],
)
def test_realized_dates_must_overlap_the_transactions(
    folder: Path, capsys: pytest.CaptureFixture[str], dates: str, expected: int
) -> None:
    (folder / "realized.csv").write_bytes(realized(title=f"{TITLE} from {dates}"))
    code, out = run(capsys, "columns", str(folder))
    assert (code, "no dates in common" in out) == (expected, expected == 2)


def test_a_row_for_review_also_shows_that_the_positions_are_old(
    folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    late = changed(BUY, date="12/20/2026 as of 12/18/2026", action="Reinvest Shares")
    (folder / "transactions.csv").write_bytes(transactions(late, SELL, BUY))
    code, out = run(capsys, "columns", str(folder))
    assert (code, "older than the last transaction" in out) == (2, True)


@pytest.mark.parametrize(
    "cells",
    [
        {"action": "Journal", "price": "", "amount": ""},  # Shares moved between accounts
        {"symbol": "00000EXA1"},  # A bond
        {"symbol": "ALDX/PRA"},  # A preferred share
        {"symbol": "ALDX/WS/A"},  # A warrant
        {**NO_SHARES, "action": "Bank Interest", "amount": "-$0.24"},  # A charge or a reversal
        {**NO_SHARES, "action": "Interest Adj", "amount": "-$0.24"},
        {**NO_SHARES, "action": "Journal", "amount": "$0.00"},
    ],
)
def test_rows_that_the_reader_leaves_for_a_person_are_no_unreadable_lines(
    folder: Path, capsys: pytest.CaptureFixture[str], cells: dict[str, str]
) -> None:
    (folder / "transactions.csv").write_bytes(transactions(SELL, changed(BUY, **cells)))
    code, out = run(capsys, "columns", str(folder))
    assert (code, "can't be read" in out) == (0, False)


def test_a_history_with_only_review_rows_is_no_crash(
    folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (folder / "transactions.csv").write_bytes(transactions(changed(BUY, action="Mystery")))
    assert run(capsys, "columns", str(folder))[0] == 0


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("positions.csv", positions(who="Individual ...456")),
        ("positions.csv", positions(day="03/03/2026")),
    ],
)
def test_files_that_do_not_belong_together_are_refused(
    folder: Path, capsys: pytest.CaptureFixture[str], name: str, data: bytes
) -> None:
    (folder / name).write_bytes(data)
    code, out = run(capsys, "columns", str(folder))
    assert code == 2
    assert "456" not in out


@pytest.mark.parametrize("name", ["transactions.csv", "realized.csv", "positions.csv"])
@pytest.mark.parametrize(
    "data",
    [
        text([SECRET] * 8, [SECRET] * 8),
        SECRET.encode() + b"\xff",
        f'"{SECRET}\n"x'.encode(),
        transactions([SECRET] * 8),
        realized(dict.fromkeys(REALIZED, SECRET), title=SECRET),
        realized(dict.fromkeys(REALIZED, SECRET)),
        positions([SECRET] * 5),
        untitled([SECRET] * 5, days=[SECRET]),
        untitled([SECRET] * 5, TOTAL),
        positions(who=SECRET),
    ],
)
def test_file_contents_are_never_shown(
    folder: Path, capsys: pytest.CaptureFixture[str], name: str, data: bytes
) -> None:
    (folder / name).write_bytes(data)
    _, out = run(capsys, "columns", str(folder))
    assert SECRET not in out
    assert str(folder) not in out


@pytest.mark.parametrize(
    "args",
    [(), ("columns",), ("compare", SECRET), ("columns", SECRET), ("columns", SECRET, SECRET)],
)
def test_bad_arguments_are_not_repeated(
    capsys: pytest.CaptureFixture[str], args: tuple[str, ...]
) -> None:
    code, out = run(capsys, *args)
    assert (code, SECRET in out) == (2, False)


def test_a_crash_shows_only_where_it_happened(
    folder: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def crash(_: bytes) -> None:
        raise KeyError(SECRET)

    monkeypatch.setattr(program, "read_realized", crash)
    code, out = run(capsys, "columns", str(folder))
    assert code == 5
    assert "KeyError at tools/schwab_check/__main__.py:" in out
    assert SECRET not in out
    assert str(Path.cwd()) not in out


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read everything")
def test_a_file_without_permission_does_not_show_its_path(
    folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (folder / "realized.csv").chmod(0)
    code, out = run(capsys, "columns", str(folder))
    assert (code, str(folder) in out) == (5, False)
    assert "PermissionError at tools/schwab_check/folder.py:" in out
