"""Comparing holdings with Schwab's (#207, #224). All data is made up; figures are golden cases."""

import csv
import random
import re
import stat
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest

from api.importers.reader import ImportFileError
from tests.test_schwab_check import (
    BUY,
    HEADINGS,
    HELD,
    NO_SHARES,
    SECRET,
    SELL,
    TOTAL,
    changed,
    ours,
    positions,
    realized,
    text,
    transactions,
    untitled,
)
from tools.schwab_check import __main__ as program
from tools.schwab_check.compare import Compared, compare_holdings
from tools.schwab_check.files import read_positions
from tools.schwab_check.ours import MISFIT, UNFIT

UNPLACED = "Some rows don't say which security they belong to."
Run = Callable[..., tuple[int, str]]
Rows = list[list[str]]


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    (tmp_path / "transactions.csv").write_bytes(transactions(SELL, BUY))
    (tmp_path / "positions.csv").write_bytes(positions())
    return tmp_path


@pytest.fixture
def run(folder: Path, capsys: pytest.CaptureFixture[str]) -> Run:
    def compare(*options: str) -> tuple[int, str]:
        code = program.main(["compare", str(folder), *options])
        out, err = capsys.readouterr()
        assert err == ""
        return code, out

    return compare


def details(folder: Path) -> list[dict[str, str]]:
    with (folder / "details.csv").open(newline="") as file:
        return list(csv.DictReader(file))


def listed(folder: Path, what: str) -> list[tuple[str, str, str, str]]:
    names = ("Symbol", "Action", "File", "Line")
    rows = [row for row in details(folder) if row["What"] == what]
    return [(row[names[0]], row[names[1]], row[names[2]], row[names[3]]) for row in rows]


def kinds(data: bytes, *rows: list[str], **private: bytes) -> list[tuple[str, str, str]]:
    found = compare_holdings(ours([*rows], **private), read_positions(data))
    return [(each.symbol, each.count, each.kind) for each in found]


# The rules


def test_a_ticker_twice_in_an_untitled_file_is_not_compared() -> None:
    half = ["ALDX", "", "3", "$30.00", ""]
    data = untitled(half, half, ["BIRX", *HELD[1:]], TOTAL)
    other = changed(BUY, symbol="BIRX", quantity="6", amount="-$60.00")
    assert kinds(data, SELL, BUY, other) == [
        ("ALDX", "not compared", "twice in a file without a title line"),
        ("BIRX", "matched", ""),
    ]


def test_a_ticker_twice_in_a_file_of_one_account_is_added_up() -> None:
    half = ["ALDX", "", "3", "$30.00", ""]
    assert kinds(positions(half, half, TOTAL), SELL, BUY) == [("ALDX", "matched", "")]
    no_cost = [*half[:3], "--", ""]
    assert kinds(positions(half, no_cost, TOTAL), SELL, BUY)[0][2] == "no cost at Schwab"


@pytest.mark.parametrize(
    "name", ["Account", "account name", "Acct #", "Account_Number", "AccountNumber", "ACCOUNTS"]
)
def test_an_untitled_file_with_several_accounts_is_refused(name: str) -> None:
    def data(*accounts: str) -> bytes:
        rows = [[*HELD, "2026-12-04", account] for account in accounts]
        return text([*HEADINGS, "Snapshot Date", name], *rows, [*TOTAL, "2026-12-04", "Other text"])

    assert len(read_positions(data(SECRET, SECRET)).holdings) == 2
    with pytest.raises(ImportFileError, match="several accounts") as error:
        read_positions(data(SECRET, f"{SECRET}2"))
    assert SECRET not in str(error.value)


@pytest.mark.parametrize(
    "name", ["% of Acct (% of Account)", "Percent of Account", "Account Type", "Description"]
)
def test_a_column_about_the_holding_names_no_account(name: str) -> None:
    headings = [name, "Symbol", "Quantity", "Cost Basis", "Snapshot Date"]
    rows = [[value, "ALDX", "6", "$60.00", "2026-12-04"] for value in ("60%", "Margin")]
    total = ["--", "Account Total", "--", "--", "2026-12-04"]
    # A short line, such as a footnote, has no cell for the symbol
    file = read_positions(text(headings, *rows, total, ["Footnote"]))
    assert (len(file.holdings), len(file.unread)) == (2, 1)


def test_a_line_that_cannot_be_read_is_not_compared() -> None:
    unread = "a line that can't be read"
    data = positions(HELD, ["BIRX", "", "six", "$1.00", ""], [SECRET], TOTAL)
    ours_too = changed(BUY, symbol="BIRX")
    expected = [("ALDX", "matched", ""), ("BIRX", "not compared", unread)]
    assert kinds(data, SELL, BUY, ours_too) == [*expected, ("", "not compared", unread)]
    # One of its two lines can't be read, so the other one isn't all of it
    data = positions(HELD, ["ALDX", "", "six", "$1.00", ""], TOTAL)
    (found,) = compare_holdings(ours([SELL, BUY]), read_positions(data))
    assert (found.count, found.kind, found.schwab_lines) == ("not compared", unread, (4, 5))


@pytest.mark.parametrize("symbol", ["BRK/B", "BRK.B"])
def test_a_class_share_is_compared_however_it_is_written(symbol: str) -> None:
    data = positions([symbol, "", "9", "$100.00", ""], TOTAL)
    found = kinds(data, changed(BUY, symbol="BRK/B"))
    assert found == [("BRK.B", "unexplained", "quantity")]


def test_a_line_without_shares_is_no_holding() -> None:
    data = positions(["ALDX", "", "0", "$0.00", ""], TOTAL)
    all_sold = changed(SELL, quantity="10", amount="$120.00")
    assert kinds(data, all_sold, BUY) == [
        ("ALDX", "not compared", "no shares on either side"),
    ]
    # Without the purchase, the files are incomplete
    assert kinds(data, all_sold) == [("ALDX", "unexplained", "only on our side")]
    assert kinds(data, BUY) == [("ALDX", "unexplained", "quantity")]


def test_an_option_that_our_files_do_not_have_is_no_ticker() -> None:
    data = positions(HELD, ["ALDX 06/19/2026 15.00 C", "", "1", "$1.00", ""], TOTAL)
    assert kinds(data, SELL, BUY)[1][1:] == ("not compared", "not a ticker")


@pytest.mark.parametrize(
    ("bought_again", "facts"),
    [
        ("04/03/2026", ("a sale at a loss with another purchase within 30 days",)),
        ("04/04/2026", ()),
    ],
)
def test_a_purchase_counts_within_30_days_of_a_loss(
    bought_again: str, facts: tuple[str, ...]
) -> None:
    loss = changed(SELL, price="$9.00", amount="$36.00")
    side = ours([changed(BUY, date=bought_again), loss, BUY])
    (found,) = compare_holdings(side, read_positions(positions()))
    assert found.facts == facts
    # The purchase of the shares that were sold is no other purchase
    (alone,) = compare_holdings(ours([loss, BUY]), read_positions(positions()))
    assert alone.facts == ()


# Splits (H15 has the golden figures)


def split(before: str, after: str, number: str = "00000EXA1", symbol: str = "ALDX") -> Rows:
    """Schwab's two rows, on the day before SELL."""
    new = ["03/03/2026", "Stock Split", symbol, "ALDER EXAMPLE INC", after, "", "", ""]
    old = [*new[:1], "Stock Split Adj", number, "ALDER EXAFORWARD SPLIT", f"-{before}", "", "", ""]
    return [new, old]


def test_two_splits_of_a_ticker_on_one_day_are_not_compared() -> None:
    """Together they are the 10 shares that we have, but neither says so."""
    rows = [*split("6", "12"), *split("4", "8", "00000EXA2"), BUY]
    left_out = [
        (name, "not compared", "left out: split") for name in ("00000EXA1", "00000EXA2", "ALDX")
    ]
    assert kinds(positions(["ALDX", "", "20", "$100.00", ""], TOTAL), *rows) == left_out


@pytest.mark.parametrize("before", ["10", "11"])
def test_a_row_in_review_is_the_only_reason_beside_a_split(before: str) -> None:
    """With 11, the reinvested share explains the difference, so no older history is missing."""
    reinvested = changed(BUY, action="Reinvest Shares", quantity="1", amount="-$10.00")
    held = positions(["ALDX", "", "22", "$110.00", ""], TOTAL)
    assert kinds(held, *split(before, "22"), reinvested, BUY) == [
        ("ALDX", "not compared", "left out: reinvested dividend")
    ]


def test_a_security_that_schwab_no_longer_lists_after_its_split() -> None:
    nothing = positions(TOTAL)
    gone = [("ALDX", "unexplained", "only on our side")]
    assert kinds(nothing, *split("10", "20"), BUY) == gone
    assert kinds(nothing, *split("11", "22"), BUY) == [
        ("ALDX", "not compared", f"left out: {UNFIT}")
    ]
    # The split came with a new ticker, which had no shares before it
    renamed = positions(["ALDY", "", "20", "$100.00", ""], TOTAL)
    assert kinds(renamed, *split("10", "20", symbol="ALDY"), BUY) == [
        *gone,
        ("ALDY", "not compared", f"left out: {UNFIT}"),
    ]


def test_a_split_that_does_not_fit_says_where_only_in_the_details(folder: Path, run: Run) -> None:
    (folder / "transactions.csv").write_bytes(transactions(*split("11", "22"), BUY))
    code, out = run("--details")
    assert (code, "Nothing was compared." in out, "ALDX" in out) == (4, True, False)
    [row] = [row for row in details(folder) if row["What"] == "left out"]
    assert (row["Symbol"], row["Kind"]) == ("ALDX", UNFIT)
    assert (row["Action"], row["File"], row["Line"]) == ("Stock Split", "transactions.csv", "2")


# Confirmed ticker changes (H16 to H19 have the golden figures): ALDX becomes OAKX

OAKX = positions(["OAKX", *HELD[1:]], TOTAL)


def test_every_day_between_the_last_old_row_and_the_first_new_one_gives_the_same() -> None:
    rows = [changed(SELL, date="03/10/2026", symbol="OAKX"), BUY]
    for day in range(1, 13):
        expected = ("OAKX", "matched", "")
        if day <= 2:  # BUY is on March 2, so it stays behind
            expected = ("OAKX", "unexplained", "quantity")
        elif day > 10:
            expected = ("OAKX", "not compared", f"left out: {MISFIT}")
        found = kinds(OAKX, *rows, changes=f"ALDX OAKX 2026-03-{day:02d}".encode())
        assert found[-1] == expected, day
        assert len(found) == (2 if day <= 2 else 1)


def test_a_split_under_the_old_ticker_that_does_not_fit_leaves_out_both() -> None:
    rows = [*split("10", "20"), BUY]
    assert kinds(OAKX, *rows, changes=b"ALDX OAKX 2026-03-03") == [
        ("ALDX", "not compared", f"left out: {UNFIT}"),
        ("OAKX", "not compared", f"left out: {MISFIT}"),
    ]


def test_a_private_reason_goes_for_every_linked_ticker() -> None:
    chain = b"\nALDX  OAKX 2026-03-03\r\nOAKX YEWX 2026-03-05\n\n"
    found = kinds(OAKX, BUY, changed(BUY, symbol="BIRX"), average_cost=b"OAKX", changes=chain)
    left_out = "left out: average cost"
    assert found == [
        ("ALDX", "not compared", left_out),
        ("BIRX", "unexplained", "only on our side"),
        ("OAKX", "not compared", left_out),
        ("YEWX", "not compared", left_out),
    ]


@pytest.mark.parametrize(("option", "shares"), [("ALDX", "OAKX"), ("OAKX", "ALDX")])
def test_an_assigned_option_on_a_ticker_that_no_other_row_names(option: str, shares: str) -> None:
    day = "03/02/2026" if shares == "ALDX" else "03/06/2026"
    assigned = changed(BUY, action="Assigned", symbol=f"{option} 06/19/2026 15.00 C")
    rows = [changed(BUY, date=day, symbol=shares), assigned]
    found = kinds(OAKX, *rows, changes=b"ALDX OAKX 2026-03-05")
    left_out = ("not compared", "left out: option assigned or exercised")
    assert [each for each in found if " " not in each[0]] == [
        ("ALDX", *left_out),
        ("OAKX", *left_out),
    ]


def test_a_class_share_can_be_written_either_way() -> None:
    held = positions(["BRK/B", "", "10", "$100.00", ""], TOTAL)
    for name in ("BRK.B", "BRK/B"):
        changes = f"ALDX {name} 2026-03-03".encode()
        assert kinds(held, BUY, changes=changes) == [("BRK.B", "matched", "")]


# The output


def test_the_output_is_only_counts(folder: Path, run: Run) -> None:
    assert run() == (
        0,
        "Schwab check. Counts only: safe to paste.\n"
        "\n"
        "Check that all files are of the same account.\n"
        "Check that the transactions go up to the day of positions.csv.\n"
        "\n"
        "Holdings        Schwab     Ours\n"
        "Matched              1        1\n"
        "Explained            0        0\n"
        "Not compared         0        0\n"
        "Unexplained          0        0\n"
        "Compared          100%     100%\n"
        "Closed lots: not checked\n"
        "Every line is counted once: yes\n",
    )


def test_the_percentage_is_rounded_down(folder: Path, run: Run) -> None:
    option = ["ALDX 06/19/2026 15.00 C", "", "1", "$1.00", ""]
    (folder / "positions.csv").write_bytes(positions(HELD, HELD, option, TOTAL))
    code, out = run()
    assert (code, "Compared           66%     100%\n" in out) == (1, True)


@pytest.mark.parametrize(
    ("rows", "held"),
    [
        ([changed(BUY, action="Mystery")], [HELD, TOTAL]),  # Everything is left out
        ([changed(SELL, quantity="10", amount="$120.00"), BUY], [TOTAL]),  # No lines at all
    ],
)
def test_it_never_succeeds_if_nothing_was_compared(
    folder: Path, run: Run, rows: list[list[str]], held: list[list[str]]
) -> None:
    (folder / "transactions.csv").write_bytes(transactions(*rows))
    (folder / "positions.csv").write_bytes(positions(*held))
    code, out = run()
    assert (code, "Nothing was compared." in out) == (4, True)


Results = list[Compared]


@pytest.mark.parametrize(
    "broken",
    [
        lambda found: found[1:],
        lambda found: [*found, found[0]],
        lambda found: [Compared("ALDX", (4,), 0, "matched", ""), *found[1:]],
        lambda found: [Compared("ALDX", (), 1, "matched", ""), *found[1:]],
    ],
)
def test_no_counts_are_shown_if_they_do_not_add_up(
    folder: Path, run: Run, monkeypatch: pytest.MonkeyPatch, broken: Callable[[Results], Results]
) -> None:
    monkeypatch.setattr(program, "compare_holdings", lambda *args: broken(compare_holdings(*args)))
    code, out = run("--details")
    assert (code, "Matched" in out) == (3, False)
    assert "The counts don't add up. Tell the developer." in out
    assert not (folder / "details.csv").exists()


def test_a_lost_trade_does_not_add_up(
    run: Run, monkeypatch: pytest.MonkeyPatch, folder: Path
) -> None:
    whole = program.read_transactions

    def lose_one(data: bytes) -> object:
        file = whole(data)
        del file.transactions[-1]
        return file

    monkeypatch.setattr(program, "read_transactions", lose_one)
    assert run()[0] == 3


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("positions.csv", positions(HELD)),  # No total line
        ("positions.csv", positions(day="2026/03/03")),  # Older than the last transaction
        ("positions.csv", text([SECRET] * 5)),
        ("transactions.csv", transactions(BUY, SELL)),
        ("transactions-2.csv", transactions(BUY)),  # Overlaps
        ("realized.csv", realized(title=SECRET)),
        ("average_cost.txt", SECRET.encode()),
    ],
)
def test_files_that_columns_refuses_are_refused_too(
    folder: Path, run: Run, name: str, data: bytes
) -> None:
    (folder / name).write_bytes(data)
    before = sorted(path.name for path in folder.iterdir())
    code, out = run("--details")
    assert (code, SECRET in out, "Matched" in out) == (2, False, False)
    assert "average" not in out
    assert sorted(path.name for path in folder.iterdir()) == before


def test_a_refused_file_is_named(folder: Path, run: Run) -> None:
    (folder / "transactions-2.csv").write_bytes(b"")
    assert "Transactions file 2: The file is empty." in run()[1]


def test_unreadable_lines_are_no_reason_to_refuse(folder: Path, run: Run) -> None:
    rows = (SELL, changed(BUY, symbol="BIRX", quantity="ten"), BUY)
    (folder / "transactions.csv").write_bytes(transactions(*rows))
    (folder / "positions.csv").write_bytes(positions(HELD, ["BIRX", "", "x", "", ""], TOTAL))
    assert run()[0] == 0


@pytest.mark.parametrize(
    ("cells", "announced"),
    [
        ({"symbol": "", "action": "Security Transfer"}, True),
        ({"symbol": "00000EXA1", "action": "Stock Merger"}, True),
        ({"symbol": "", "quantity": "", "price": "", "action": "MoneyLink Transfer"}, False),
        ({"symbol": "BIRX", "action": "Spin-off"}, False),
    ],
)
def test_rows_without_a_security_are_announced_and_change_no_count(
    folder: Path, run: Run, cells: dict[str, str], announced: bool
) -> None:
    rows = transactions(SELL, changed(BUY, **cells), BUY)
    (folder / "transactions.csv").write_bytes(rows)
    code, out = run()
    assert (code, UNPLACED in out) == (0, announced)
    assert "Matched              1        1\n" in out


# Details


def test_unplaced_rows_are_announced_and_listed(folder: Path, run: Run) -> None:
    assert UNPLACED not in run("--details")[1]
    assert listed(folder, "row without a security") == []
    broken = changed(BUY, action="Security Transfer", symbol="")
    (folder / "transactions.csv").write_bytes(transactions(SELL, broken, BUY[:-1]))
    (folder / "transactions-2.csv").write_bytes(
        transactions(changed(BUY, date="02/02/2026", **NO_SHARES, action="Reinvest Shares"))
    )
    assert UNPLACED in run()[1]
    run("--details")
    assert listed(folder, "row without a security") == [
        ("", "Reinvest Shares", "transactions-2.csv", "2"),
        ("", "Security Transfer", "transactions.csv", "3"),
        ("", "", "transactions.csv", "4"),  # Too few cells, so none is sure to be the action
    ]


@pytest.mark.parametrize(
    "action",
    [
        *("Spin-off", "Stock Merger", "Mandatory Reorg Exc", "Reorganized Issue", "Cash In Lieu"),
        *("Name Change", "Symbol Change", "Cusip Change", "Security Exchange", "Stock Dividend"),
    ],
)
def test_rows_that_can_affect_another_ticker_are_listed_and_change_no_count(
    folder: Path, run: Run, action: str
) -> None:
    before = run()
    row = changed(BUY, date="03/03/2026", action=action, symbol="BIRX", price="", amount="")
    (folder / "transactions.csv").write_bytes(transactions(SELL, row, BUY))
    code, out = run("--details")
    assert listed(folder, "may affect another ticker") == [
        ("BIRX", action, "transactions.csv", "3")
    ]
    # Only the ticker that the row names is left out. ALDX still matches
    assert (code, before[0]) == (0, 0)
    assert "Matched              1        1\nExplained            0        0\n" in out
    assert "Not compared         0        1\n" in out


@pytest.mark.parametrize("cells", [{"price": "ten"}, {"date": "3/3/2026"}, {"quantity": "x"}])
def test_an_unreadable_name_change_is_listed_too(
    folder: Path, run: Run, cells: dict[str, str]
) -> None:
    row = changed(BUY, **{"action": "Name Change", "symbol": "BIRX"} | cells)
    (folder / "transactions.csv").write_bytes(transactions(SELL, row, BUY))
    run("--details")
    assert listed(folder, "may affect another ticker") == [
        ("BIRX", "Name Change", "transactions.csv", "3")
    ]


def test_details_name_the_file_but_the_output_does_not(folder: Path, run: Run) -> None:
    (folder / "transactions.csv").rename(folder / "transactions-7.csv")
    row = changed(BUY, date="02/02/2026", action="Mystery", symbol="BIRX")
    (folder / "transactions-98765432.csv").write_bytes(transactions(row))
    _, out = run("--details")
    assert listed(folder, "left out") == [("BIRX", "Mystery", "transactions-98765432.csv", "2")]
    assert "98765432" not in out  # It could be a date or an account number
    (folder / "transactions-98765432.csv").write_bytes(b"")
    assert "Transactions file 2: The file is empty." in run()[1]


@pytest.mark.parametrize("action", ["Reinvest Shares", "Journal", "Assigned", "Mystery"])
def test_other_rows_are_not_listed_as_reorganizations(folder: Path, run: Run, action: str) -> None:
    row = changed(BUY, action=action, symbol="BIRX", price="", amount="")
    (folder / "transactions.csv").write_bytes(transactions(SELL, row, BUY))
    run("--details")
    assert listed(folder, "may affect another ticker") == []


def test_details_show_both_sides_and_every_reason(folder: Path, run: Run) -> None:
    rows = [
        SELL,
        changed(BUY, symbol="BIRX", action="Reinvest Shares"),
        changed(BUY, symbol="BIRX", action="Mystery"),
        BUY,
    ]
    (folder / "transactions.csv").write_bytes(transactions(*rows))
    (folder / "positions.csv").write_bytes(positions(["ALDX", "", "6", "$61.00", ""], TOTAL))
    code, out = run("--details")
    assert (code, out.endswith("Details written.\n")) == (1, True)
    found = details(folder)
    assert [row["ID"] for row in found] == ["D1", "D2", "D3", "D4"]
    assert dict(found[0]) == {
        **{"ID": "D1", "What": "holding", "Symbol": "ALDX", "Count": "unexplained"},
        **{"Kind": "cost", "Our quantity": "6", "Schwab quantity": "6", "Our cost": "60.000000"},
        **{"Schwab cost": "61.00", "Facts": "", "Action": "", "File": "positions.csv"},
        "Line": "4",
    }
    assert found[1]["Kind"] == "left out: reinvested dividend; unknown action"
    assert listed(folder, "left out") == [
        ("BIRX", "Reinvest Shares", "transactions.csv", "3"),
        ("BIRX", "Mystery", "transactions.csv", "4"),
    ]


def test_a_match_is_listed_only_with_a_fact(folder: Path, run: Run) -> None:
    run("--details")
    assert details(folder) == []
    sold_too_many = changed(SELL, date="03/01/2026")
    (folder / "transactions.csv").write_bytes(transactions(SELL, BUY, sold_too_many))
    assert run("--details")[0] == 0
    (row,) = details(folder)
    assert (row["Count"], row["Facts"]) == ("matched", "sold more than the files bought")


def test_details_are_private_and_never_follow_a_link(folder: Path, run: Run) -> None:
    target = folder.parent / "elsewhere.csv"
    target.write_text("keep")
    (folder / "details.csv").symlink_to(target)
    assert run("--details")[0] == 0
    assert target.read_text() == "keep"
    assert not (folder / "details.csv").is_symlink()
    assert stat.S_IMODE((folder / "details.csv").stat().st_mode) == 0o600
    assert sorted(path.name for path in folder.iterdir()) == [
        *("details.csv", "positions.csv", "transactions.csv")
    ]


def test_its_own_file_is_no_reason_to_refuse_the_next_run(
    folder: Path, run: Run, capsys: pytest.CaptureFixture[str]
) -> None:
    run("--details")
    first = (folder / "details.csv").read_bytes()
    (folder / "positions.csv").write_bytes(positions(["ALDX", "", "7", "$60.00", ""], TOTAL))
    assert run()[0] == 1
    assert (folder / "details.csv").read_bytes() == first  # Only --details writes
    assert run("--details")[0] == 1
    assert [row["Kind"] for row in details(folder)] == ["quantity"]
    assert program.main(["columns", str(folder)]) == 0
    assert "details" not in capsys.readouterr().out


def test_a_ticker_change_is_one_line_on_each_side(folder: Path, run: Run) -> None:
    row = changed(BUY, date="03/03/2026", action="Name Change", symbol="00000EXA1")
    (folder / "transactions.csv").write_bytes(transactions(SELL, row, BUY))
    (folder / "positions.csv").write_bytes(positions(["BIRX", *HELD[1:]], TOTAL))
    assert run("--details")[0] == 1
    found = [(row["Symbol"], row["Kind"]) for row in details(folder) if row["What"] == "holding"]
    assert ("ALDX", "only on our side") in found
    assert ("BIRX", "only at Schwab") in found
    number = ("00000EXA1", "Name Change", "transactions.csv", "3")
    assert listed(folder, "may affect another ticker") == [number]
    assert listed(folder, "row without a security") == [number]


def test_a_failed_write_leaves_the_old_file_and_nothing_else(
    folder: Path, run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    run("--details")
    first = (folder / "details.csv").read_bytes()

    def fail(*_: object) -> None:
        raise PermissionError(SECRET)

    monkeypatch.setattr("tools.schwab_check.details.os.replace", fail)
    code, out = run("--details")
    assert (code, SECRET in out, "Details written." in out) == (5, False, False)
    assert (folder / "details.csv").read_bytes() == first
    assert len(list(folder.iterdir())) == 3


def test_a_folder_called_details_is_refused_without_a_leftover(folder: Path, run: Run) -> None:
    (folder / "details.csv").mkdir()
    code, out = run("--details")
    assert (code, str(folder) in out) == (2, False)
    assert len(list(folder.iterdir())) == 3


def test_text_that_a_spreadsheet_would_run_is_quoted(folder: Path, run: Run) -> None:
    row = changed(BUY, action="=1+1", symbol="BIRX")
    (folder / "transactions.csv").write_bytes(transactions(SELL, row, BUY))
    run("--details")
    assert listed(folder, "left out")[0][1] == "'=1+1"


# Privacy


@pytest.mark.parametrize("options", [(), ("--details",)])
def test_nothing_from_the_files_is_shown(folder: Path, run: Run, options: tuple[str, ...]) -> None:
    rows = [
        changed(SELL, description=SECRET),
        changed(BUY, action=SECRET, description=SECRET),
        changed(BUY, symbol=SECRET),
        changed(BUY, date=SECRET),
        changed(BUY, action="Spin-off", symbol="BIRX", description=SECRET),
        [SECRET] * 7,
        changed(BUY, symbol="CEDX", description=SECRET),
    ]
    (folder / "transactions.csv").write_bytes(transactions(*rows))
    held = [["ALDX", SECRET, "7", "$61.00", SECRET], [SECRET] * 5, [SECRET, "", "1", "$1.00", ""]]
    (folder / "positions.csv").write_bytes(positions(*held, TOTAL, who=SECRET))
    code, out = run(*options)
    assert code == 1
    kinds_and_facts = ("left out", "cost", "quantity", "sold more", "corporate", "Spin", "only at")
    for private in (SECRET, "ALD", "BIRX", "CEDX", "61", "2026", str(folder), *kinds_and_facts):
        assert private not in out


def test_the_private_list_cannot_be_told_from_a_review_row(folder: Path, run: Run) -> None:
    other = changed(BUY, symbol="BIRX")
    held = positions(HELD, ["BIRX", "", "9", "$1.00", ""], TOTAL)
    (folder / "positions.csv").write_bytes(held)
    (folder / "transactions.csv").write_bytes(transactions(SELL, BUY, other))
    (folder / "average_cost.txt").write_text("BIRX")
    listed_one = run("--details")
    (folder / "average_cost.txt").unlink()
    row = changed(other, action="Mystery")
    (folder / "transactions.csv").write_bytes(transactions(SELL, BUY, row, other))
    assert run("--details") == listed_one


@pytest.mark.parametrize(
    "lines",
    [
        "ALDX OAKX",
        "ALDX OAKX 2026-03-03 more",
        "ALDX,OAKX,2026-03-03",
        "aldx OAKX 2026-03-03",
        "ALDX ALDX 2026-03-03",
        "ALDX OAKX 2026-03-03\nALDX OAKX 2026-03-03",
        "ALDX OAKX 2026-03-03\nALDX YEWX 2026-03-03",
        "ALDX OAKX 2026-03-03\nBIRX OAKX 2026-03-03",
        "ALDX OAKX 03/03/2026",
        "ALDX OAKX 20260303",
        "ALDX OAKX 2026-W10-2",
        "ALDX OAKX 2026-02-30",
        "\xff",
    ],
)
def test_an_unusable_change_reads_like_the_other_private_list(
    folder: Path, run: Run, lines: str
) -> None:
    (folder / "ticker_changes.txt").write_bytes(lines.encode("latin-1"))
    refused = run("--details")
    (folder / "ticker_changes.txt").unlink()
    (folder / "average_cost.txt").write_text(SECRET)
    assert refused == run("--details")
    assert refused[0] == 2
    assert not (folder / "details.csv").exists()


@pytest.mark.parametrize("options", [(), ("--details",)])
@pytest.mark.parametrize("day", ["2026-03-03", "2026-03-05"], ids=["fits", "does not fit"])
def test_only_the_counts_can_differ_with_a_change(
    folder: Path, run: Run, options: tuple[str, ...], day: str
) -> None:
    rows = [changed(SELL, symbol="OAKX"), changed(BUY, symbol="BIRX"), BUY]
    (folder / "transactions.csv").write_bytes(transactions(*rows))
    held = positions(["OAKX", *HELD[1:]], ["BIRX", "", "10", "$100.00", ""], TOTAL)
    (folder / "positions.csv").write_bytes(held)
    without = run(*options)
    (folder / "ticker_changes.txt").write_text(f"ALDX OAKX {day}\n")
    confirmed = run(*options)
    assert (without[0], confirmed[0]) == (1, 0)
    assert without[1] != confirmed[1]
    without_counts = [
        re.sub(r"[0-9]+%?", "#", re.sub(" +", " ", out)) for _, out in (without, confirmed)
    ]
    assert without_counts[0] == without_counts[1]
    if options:
        kinds_listed = {row["Kind"] for row in details(folder)}
        assert (MISFIT in kinds_listed) == (day == "2026-03-05")


@pytest.mark.parametrize("option", [SECRET, "--detail", "-d"])
def test_an_unknown_option_is_not_repeated(run: Run, option: str) -> None:
    code, out = run(option)
    assert (code, SECRET in out) == (2, False)


# Any history


def test_the_order_of_lines_and_the_split_into_files_change_nothing() -> None:
    rng = random.Random(207)
    tickers = ["ALDX", "BIRX", "CEDX", "DOGX", "ELMX"]
    trades = [changed(BUY, amount="-$40.00"), changed(SELL, price="$10.00", amount="$40.00")]
    for _ in range(60):
        rows = [
            changed(rng.choice(trades), date=day, symbol=rng.choice(tickers), quantity="4")
            for day in ("03/20/2026", "03/10/2026", "02/10/2026", "01/20/2026", "01/10/2026")
            for _ in range(rng.randint(1, 3))
        ]
        days = [row[0] for row in rows]
        cut = days.index(rng.choice(sorted(set(days[1:]) - {days[0]})))
        held = [[name, "", str(rng.choice([4, 8])), "$40.00", ""] for name in tickers[:4]]
        whole = compare_holdings(ours(rows), read_positions(positions(*held)))
        rng.shuffle(held)
        again = compare_holdings(ours(rows[:cut], rows[cut:]), read_positions(positions(*held)))
        assert [replace(each, schwab_lines=()) for each in whole] == [
            replace(each, schwab_lines=()) for each in again
        ]
        assert sorted(line for each in again for line in each.schwab_lines) == [4, 5, 6, 7]
