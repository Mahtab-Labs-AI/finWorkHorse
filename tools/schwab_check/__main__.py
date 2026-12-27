"""python -m tools.schwab_check columns <folder>
python -m tools.schwab_check compare <folder> [--details]

Everything printed here may be pasted into a public issue: only fixed sentences, known headings and
counts.
"""

import re
import sys
import traceback
from collections.abc import Callable, Sequence
from functools import partial
from pathlib import Path

from analytics.money import install_context
from api.importers.reader import ImportFileError, NeedsReviewError, read_table, us_date
from api.importers.rows import ParsedFile, ReviewRow
from api.importers.schwab import COLUMNS, JOURNAL, TRADES
from tools.schwab_check.compare import COUNTS, Compared, adds_up, compare_holdings
from tools.schwab_check.details import write_details
from tools.schwab_check.files import (
    OLD_COST,
    POSITIONS,
    REALIZED,
    PositionsFile,
    RealizedFile,
    known_headings,
    posted_days,
    read_positions,
    read_realized,
    read_transactions,
    same_account,
)
from tools.schwab_check.folder import read_folder
from tools.schwab_check.ours import NUMBER, SUFFIXED, History, build_ours, join_files

ROOT = Path(__file__).resolve().parents[2]
OK, UNEXPLAINED, REFUSED, WRONG_COUNTS, NOTHING_COMPARED, CRASHED = range(6)
EXPECTED_REVIEW = {"corporate_action", "option", "split", "unknown_action"}


def main(args: Sequence[str] | None = None) -> int:
    install_context()
    try:
        match sys.argv[1:] if args is None else args:
            case ["columns", folder]:
                return columns(folder)
            case ["compare", folder]:
                return compare(folder, details=False)
            case ["compare", folder, "--details"]:
                return compare(folder, details=True)
            case _:  # argparse would repeat the arguments, and with them the path
                raise ImportFileError(
                    "Use: python -m tools.schwab_check columns <folder>\n"
                    "or:  python -m tools.schwab_check compare <folder> [--details]"
                )
    except ImportFileError as error:
        print(error)
        return REFUSED
    except (Exception, KeyboardInterrupt) as error:
        print(f"The program stopped: {type(error).__name__} at {_place(error)}")
        return CRASHED


def _place(error: BaseException) -> str:
    """The last line of our own code, without the message, which could hold a value or a path."""
    for frame in reversed(traceback.extract_tb(error.__traceback__)):
        path = Path(frame.filename)
        if path.is_relative_to(ROOT) and path.relative_to(ROOT).parts[0] in (
            *("tools", "api", "analytics"),
        ):
            return f"{path.relative_to(ROOT)}:{frame.lineno}"
    return "an unknown place"


def columns(name: str) -> int:
    """Say which headings are known, and whether the files can be used together."""
    exports = read_folder(name)
    print("Column headings only: safe to paste.")
    transactions = []
    for number, data in enumerate(exports.transactions, 1):
        _show(f"Transactions file {number}", known_headings(data, COLUMNS))
        transactions.append(_try(partial(read_transactions, data)))
    realized = None
    if exports.realized is not None:
        _show("realized.csv", known_headings(exports.realized, {*REALIZED, OLD_COST}))
        realized = _try(partial(read_realized, exports.realized))
    _show("positions.csv", known_headings(exports.positions, POSITIONS))
    positions = _try(partial(read_positions, exports.positions))
    histories = [file for file in transactions if file]
    if len(histories) < len(transactions) or not positions:
        return REFUSED
    if exports.realized is not None and not realized:
        return REFUSED
    _check_together(histories, realized, positions)
    return REFUSED if any(map(_has_unread, (*histories, realized, positions))) else OK


def _check_together(
    transactions: Sequence[ParsedFile], realized: RealizedFile | None, positions: PositionsFile
) -> History:
    """Join the transactions. Refuse files that can't belong together, and say what only a person
    can check."""
    history = join_files(transactions)
    posted = [day for file in transactions for day in posted_days(file)]
    if (
        realized
        and positions.account
        and same_account(realized.account, positions.account) is False
    ):
        raise ImportFileError("realized.csv and positions.csv are of different accounts.")
    if posted and positions.day < max(posted):
        raise ImportFileError("positions.csv is older than the last transaction.")
    if realized and posted and (realized.end < min(posted) or realized.start > max(posted)):
        raise ImportFileError("realized.csv and the transactions have no dates in common.")
    if not positions.has_total:
        raise ImportFileError("positions.csv doesn't end with a total line, so it may be cut off.")
    print("\nCheck that all files are of the same account.")
    if not posted or positions.day > max(posted):
        print("Check that the transactions go up to the day of positions.csv.")
    return history


def compare(name: str, *, details: bool) -> int:
    """Compare our holdings with Schwab's, and count every line of both sides once."""
    exports = read_folder(name)
    print("Schwab check. Counts only: safe to paste.")
    transactions = [
        _named(f"Transactions file {number}", partial(read_transactions, data))
        for number, data in enumerate(exports.transactions, 1)
    ]
    realized = None
    if exports.realized is not None:
        realized = _named("realized.csv", partial(read_realized, exports.realized))
    positions = _named("positions.csv", partial(read_positions, exports.positions))
    history = _check_together(transactions, realized, positions)
    side = build_ours(history, exports.average_cost, exports.ticker_changes)
    found = compare_holdings(side, positions)
    rows = sum(len(read_table(data)[1]) for data in exports.transactions)
    read = sum(len(row.item.lines) for row in history.transactions) + len(history.review)
    if rows != read or not adds_up(side, positions, found):
        print("\nThe counts don't add up. Tell the developer.")
        return WRONG_COUNTS
    compared = _print_counts(found)
    if side.unplaced:
        print("Some rows don't say which security they belong to.")
    if not compared:
        print("Nothing was compared.")
    if details:
        write_details(Path(name).resolve(), exports.names, found, side, history)
        print("Details written.")
    if not compared:
        return NOTHING_COMPARED
    return UNEXPLAINED if any(each.count == "unexplained" for each in found) else OK


def _named[File](name: str, read: Callable[[], File]) -> File:
    try:
        return read()
    except ImportFileError as error:
        raise ImportFileError(f"{name}: {error}") from None


def _print_counts(found: Sequence[Compared]) -> int:
    """Print the counts, and return how many lines of both sides were compared."""
    lines = {
        count: (
            sum(len(each.schwab_lines) for each in found if each.count == count),
            sum(each.our_lines for each in found if each.count == count),
        )
        for count in COUNTS
    }
    totals = [sum(each[side] for each in lines.values()) for side in (0, 1)]
    compared = [totals[side] - lines["not compared"][side] for side in (0, 1)]
    print(f"\n{'Holdings':<14}{'Schwab':>8}{'Ours':>9}")
    for count, (schwab, ours) in lines.items():
        print(f"{count.capitalize():<14}{schwab:>8}{ours:>9}")
    # Rounded down, so that 100% means all of them
    shares = [f"{100 * a // b}%" if b else "-" for a, b in zip(compared, totals, strict=True)]
    print(f"{'Compared':<14}{shares[0]:>8}{shares[1]:>9}")
    print("Closed lots: not checked")
    print("Every line is counted once: yes")
    return sum(compared)


def _show(name: str, headings: list[str | None]) -> None:
    print(f"\n{name}")
    print("  Known headings:", ", ".join(each for each in headings if each) or "none")
    for column, heading in enumerate(headings, 1):
        if not heading:
            print(f"  {'Unknown' if heading is None else 'Empty'} heading in column {column}")


def _has_unread(file: object) -> bool:
    match file:
        case ParsedFile():
            return not all(map(_is_expected, file.review))
        case RealizedFile() | PositionsFile():
            return bool(file.unread)
    return False


def _is_expected(row: ReviewRow) -> bool:
    """Whether the reader leaves such rows for a person. If not, it should have read this one."""
    try:
        for day in row.cells[0].split(" as of "):
            us_date(day)
    except NeedsReviewError:
        return False
    if row.reason == "symbol":
        return re.fullmatch(f"{NUMBER}|{SUFFIXED}", row.cells[2]) is not None
    if row.reason in ("missing", "sign"):  # Cash without a symbol, or with an unusual sign
        _, action, _, _, *trade_values, amount = row.cells
        return action not in TRADES and not any(trade_values) and amount != ""
    if row.reason == "unexpected_value":  # Shares moved between accounts
        return row.cells[1] == JOURNAL
    return row.reason in EXPECTED_REVIEW and row.cells[1] != ""


def _try[File](read: Callable[[], File]) -> File | None:
    try:
        file = read()
    except ImportFileError as error:
        print(f"  Can't be used: {error}")
        return None
    print("  Layout: known")
    if _has_unread(file):
        print("  Some lines can't be read. Tell the developer, but don't paste the lines.")
    return file


if __name__ == "__main__":
    sys.exit(main())
