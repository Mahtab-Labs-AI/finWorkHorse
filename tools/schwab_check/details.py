"""details.csv: every difference, for its owner only. Nothing in it may be printed."""

import csv
import os
import re
import tempfile
from collections.abc import Iterator, Sequence
from pathlib import Path

from api.importers.reader import ImportFileError
from api.importers.rows import ReviewRow
from api.importers.schwab import COLUMNS
from tools.schwab_check.compare import Compared
from tools.schwab_check.folder import UNUSABLE
from tools.schwab_check.ours import Filed, History, OurSide

FIELDS = (
    *("ID", "What", "Symbol", "Count", "Kind", "Our quantity", "Schwab quantity", "Our cost"),
    *("Schwab cost", "Facts", "Action", "File", "Line"),
)
# Beside the reader's list, actions that it doesn't know but that can swap one ticker for another
REORGANIZATION = re.compile(
    r"\b(name|symbol|cusip|exchange|merger|spin|reorg|conversion|tender|stock dividend)", re.I
)


def write_details(
    folder: Path, names: Sequence[str], found: Sequence[Compared], side: OurSide, history: History
) -> None:
    """Replace details.csv, readable only by its owner. A link is replaced, never followed."""
    target = folder / "details.csv"
    if target.is_dir() and not target.is_symlink():
        raise ImportFileError(UNUSABLE)
    handle, name = tempfile.mkstemp(prefix=".details-", dir=folder)  # Only its owner can read it
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as file:
            writer = csv.DictWriter(file, FIELDS, restval="")
            writer.writeheader()
            for number, row in enumerate(_rows(names, found, side, history), 1):
                writer.writerow({"ID": f"D{number}"} | {k: _safe(v) for k, v in row.items()})
        os.replace(name, target)
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise


def _rows(
    names: Sequence[str], found: Sequence[Compared], side: OurSide, history: History
) -> Iterator[dict[str, object]]:
    for each in found:
        if each.count == "matched" and not each.facts:
            continue
        yield {
            "What": "holding",
            "Symbol": each.symbol,
            "Count": each.count,
            "Kind": each.kind,
            "Our quantity": each.our_qty,
            "Schwab quantity": each.schwab_qty,
            "Our cost": each.our_cost,
            "Schwab cost": each.schwab_cost,
            "Facts": "; ".join(each.facts),
            "File": "positions.csv" if each.schwab_lines else "",
            "Line": " ".join(map(str, each.schwab_lines)),
        }
    for reason in side.left_out:
        yield {
            "What": "left out",
            "Symbol": reason.symbol,
            "Kind": reason.reason,
            "Action": reason.action,
            "File": names[reason.file - 1] if reason.file else "",
            "Line": reason.line,
        }
    # Such a row names only one ticker. The other one stays in, with its old cost
    for row in history.review:
        whole = len(row.item.cells) == len(COLUMNS) and row.item.reason != "option"
        if whole and (
            row.item.reason == "corporate_action" or REORGANIZATION.search(row.item.cells[1])
        ):
            yield _row("may affect another ticker", names, row)
    for row in side.unplaced:
        yield _row("row without a security", names, row)


def _row(what: str, names: Sequence[str], row: Filed[ReviewRow]) -> dict[str, object]:
    whole = len(row.item.cells) == len(COLUMNS)  # Otherwise no cell is sure to be the action
    return {
        "What": what,
        "Symbol": row.item.cells[2] if whole else "",
        "Action": row.item.cells[1] if whole else "",
        "File": names[row.file - 1],
        "Line": row.item.line,
    }


def _safe(value: object) -> object:
    """Text from the files can't become a formula in a spreadsheet."""
    return (
        f"'{value}" if isinstance(value, str) and value.startswith(("=", "+", "-", "@")) else value
    )
