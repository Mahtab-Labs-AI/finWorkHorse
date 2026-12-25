"""Reading Schwab's files for the comparison (#205). All data is made up."""

import os
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from api.importers.reader import ImportFileError
from api.importers.schwab import COLUMNS
from tools.schwab_check import __main__ as program
from tools.schwab_check.files import REALIZED, read_positions, read_realized
from tools.schwab_check.folder import read_folder
from tools.schwab_check.ours import build_ours, read_history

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
HEADINGS = ["Symbol", "Description", "Qty (Quantity)", "Cost Basis", ""]
BUY = ["03/02/2026", "Buy", "ALDX", "ALDER EXAMPLE INC", "10", "$10.00", "", "-$100.00"]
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
    return text(title) + b"\r\n" + text(HEADINGS, *(rows or (HELD,)))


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


def test_a_lot_without_history_has_no_cost_and_no_opened_date() -> None:
    (lot,) = read_realized(realized({"Opened Date": "Various", "Cost Basis (CB)": "--"})).lots
    assert (lot.opened, lot.cost) == (None, None)


@pytest.mark.parametrize(
    "cells",
    [
        {"Closed Date": "2026-03-04"},
        {"Quantity": "--"},
        {"Proceeds": "($1,200.00)"},
        {"Term": "Medium Term"},
        {"Wash Sale?": "Maybe"},
    ],
)
def test_a_line_that_cannot_be_read_is_kept_apart(cells: dict[str, str]) -> None:
    file = read_realized(realized({}, cells))
    assert (len(file.lots), [line.number for line in file.unread]) == (1, [3])


def test_a_total_line_is_not_a_lot() -> None:
    file = read_realized(realized({}, {"Symbol": "Total", "Closed Date": "", "Term": ""}))
    assert (len(file.lots), len(file.unread)) == (1, 0)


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
    ],
)
def test_an_unknown_realized_layout_is_refused(data: bytes) -> None:
    with pytest.raises(ImportFileError):
        read_realized(data)


# Schwab's positions file


def test_a_holding_is_read_and_cash_is_not() -> None:
    cash = ["Cash & Cash Investments", "--", "--", "--", ""]
    file = read_positions(positions(HELD, cash, ["Account Total", "--", "--", "$60.00", ""]))
    (held,) = file.holdings
    assert (held.symbol, held.qty, held.cost) == ("ALDX", 6, 60)
    assert (file.day, file.unread) == (date(2026, 12, 4), [])


def test_a_holding_can_lack_a_cost_but_not_a_quantity() -> None:
    no_cost, no_qty = ["BIRX", "", "1", "N/A", ""], ["ELMX", "", "--", "$1.00", ""]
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
    ],
)
def test_an_unknown_positions_layout_is_refused(data: bytes) -> None:
    with pytest.raises(ImportFileError):
        read_positions(data)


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


@pytest.mark.parametrize("name", ["transactions.csv", "realized.csv", "average_cost.txt"])
def test_a_linked_file_is_refused(folder: Path, name: str) -> None:
    (folder / name).unlink(missing_ok=True)
    (folder / name).symlink_to(folder / "positions.csv")
    with pytest.raises(ImportFileError):
        read_folder(str(folder))


@pytest.mark.parametrize("name", ["transactions (1).csv", "Transactions-2.csv", "average_cost.csv"])
def test_a_file_that_would_be_missed_is_refused(folder: Path, name: str) -> None:
    (folder / name).write_bytes(b"")
    with pytest.raises(ImportFileError):
        read_folder(str(folder))


@pytest.mark.parametrize("name", ["transactions.csv", "realized.csv", "positions.csv"])
def test_a_missing_file_is_refused(folder: Path, name: str) -> None:
    (folder / name).unlink()
    with pytest.raises(ImportFileError, match="no "):
        read_folder(str(folder))


# Several transactions files


def test_files_are_put_in_order_and_joined() -> None:
    history = read_history([transactions(SELL), transactions(BUY)])
    assert [item.type for item in history.transactions] == ["buy", "sell"]


def test_files_that_share_a_day_are_refused() -> None:
    unread = changed(SELL, date=BUY[0], action="Mystery")
    for older in (BUY, unread):
        with pytest.raises(ImportFileError, match="overlap"):
            read_history([transactions(SELL, BUY), transactions(older)])


def test_a_late_row_is_numbered_after_the_older_files_rows() -> None:
    """Both files would number a row 1 on that trade date, which build_lots refuses."""
    late = changed(SELL, date=f"03/04/2026 as of {BUY[0]}")
    ours = build_ours(read_history([transactions(late), transactions(BUY)]))
    assert [(closure.qty, closure.realized_pnl) for closure in ours.lots.closures] == [(4, 8)]


def test_a_late_split_still_comes_first_on_its_date() -> None:
    day = f"03/04/2026 as of {BUY[0]}"
    new = [day, "Stock Split", "ALDX", "ALDER EXAMPLE INC", "30", "", "", ""]
    old = [day, "Stock Split Adj", "000000AA1", "ALDER FORWARD SPLIT", "-10", "", "", ""]
    history = read_history([transactions(BUY), transactions(new, old)])
    assert [(item.seq, item.type) for item in history.transactions] == [(1, "split"), (2, "buy")]


@pytest.mark.parametrize("count", [1500, 10000])
def test_a_file_that_may_be_cut_off_is_refused(count: int) -> None:
    with pytest.raises(ImportFileError, match="cut off"):
        read_history([transactions(*[BUY] * count)])
    with pytest.raises(ImportFileError, match="cut off"):
        read_realized(realized(*[{}] * count))


def test_one_row_more_or_less_is_accepted() -> None:
    for count in (1499, 1501):
        assert len(read_history([transactions(*[BUY] * count)]).transactions) == count


# Securities that are left out


def left_out(*rows: list[str], average_cost: bytes = b"") -> list[tuple[str, str, str | None]]:
    ours = build_ours(read_history([transactions(*rows)]), average_cost)
    assert ours.lots.lots == []
    return [(item.ticker, item.reason, item.action) for item in ours.left_out]


def test_every_kind_of_row_that_could_make_lots_wrong_leaves_out_its_security() -> None:
    cash = {"quantity": "", "price": ""}
    for cells, reason in (
        ({"action": "Reinvest Shares"}, "reinvested dividend"),
        ({"action": "Stock Merger"}, "corporate action"),
        ({"action": "Stock Split"}, "split"),
        ({"action": "Return Of Capital", "amount": "$1.00", **cash}, "return of capital"),
        ({"action": "Mystery"}, "row that can't be read"),
        ({"amount": "-$200.00"}, "row that can't be read"),
    ):
        row = changed(BUY, **cells)
        assert left_out(row, BUY) == [("ALDX", reason, row[1])]


def test_an_assignment_leaves_out_the_shares_too() -> None:
    share = changed(BUY, symbol="BRK/B")
    for action in ("Assigned", "Exchange or Exercise"):
        for root in ("BRK/B", "BRKB"):
            row = changed(BUY, action=action, symbol=f"{root} 06/19/2026 15.00 P")
            assert left_out(row, share) == [("BRK.B", "option assigned or exercised", action)]


def test_an_option_trade_leaves_the_shares_in() -> None:
    row = changed(SELL, action="Sell to Open", symbol="ALDX 06/19/2026 15.00 C")
    ours = build_ours(read_history([transactions(row, BUY)]))
    assert [lot.security_id for lot in ours.lots.lots] == ["ALDX"]
    assert [(item.ticker, item.reason) for item in ours.left_out] == [(row[2], "option")]


def test_average_cost_tickers_are_left_out() -> None:
    assert left_out(BUY, average_cost=b"ALDX\r\n\r\n") == [("ALDX", "average cost", None)]
    share = changed(BUY, symbol="BRK/B")
    for name in (b"BRK/B", b"BRK.B"):
        assert left_out(share, average_cost=name) == [("BRK.B", "average cost", None)]


def test_a_bad_average_cost_list_is_refused_without_naming_it() -> None:
    for data in (b"aldx", b"ALDX, BIRX", b"\xff\xfe"):
        with pytest.raises(ImportFileError, match=r"^A file in the folder can't be used\."):
            build_ours(read_history([transactions(BUY)]), data)


def test_rows_that_name_no_ticker_are_kept_apart_unless_they_are_cash() -> None:
    bond = changed(BUY, symbol="000000AA1")
    broken = BUY[:-1]
    index = changed(BUY, action="Assigned", symbol="ZZZZ 06/19/2026 15.00 C")
    cash = changed(
        BUY, action="Mystery", symbol="", quantity="", price="", amount="$5.00", description="x"
    )
    ours = build_ours(read_history([transactions(bond, broken, index, cash, BUY)]))
    assert [row.line for row in ours.unplaced] == [2, 3, 4]
    assert len(ours.lots.lots) == 1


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
    for private in ("ALD", "0123", "123", "1,200", "2026", "Individual", str(folder)):
        assert private not in out


def test_an_unknown_heading_is_shown_by_its_place(
    folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (folder / "realized.csv").write_bytes(realized().replace(b'"Term"', f'"{SECRET}"'.encode()))
    code, out = run(capsys, "columns", str(folder))
    assert code == 2
    assert "Unknown heading in column 14" in out
    assert "Layout: not known" in out
    assert SECRET not in out


def test_a_layout_with_unreadable_lines_is_reported(
    folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (folder / "realized.csv").write_bytes(realized({"Term": SECRET}))
    code, out = run(capsys, "columns", str(folder))
    assert (code, SECRET in out) == (2, False)
    assert "Some lines can't be read" in out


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
