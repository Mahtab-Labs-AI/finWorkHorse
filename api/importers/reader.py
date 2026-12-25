"""Reading a broker's CSV: its text, dates and numbers. Nothing here belongs to one broker."""

import csv
import io
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from api.importers.rows import Reason

MAX_BYTES = 10 * 1024 * 1024
_DATE = re.compile(r"[0-9]{2}/[0-9]{2}/[0-9]{4}")
_NUMBER = re.compile(r"(-?)\$?((?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?)")


class ImportFileError(ValueError):
    """The whole file is refused. The message is safe to show and to log."""


class NeedsReviewError(Exception):
    """One row can't be read."""

    def __init__(self, reason: Reason) -> None:
        super().__init__(reason)
        self.reason: Reason = reason


@dataclass(frozen=True, slots=True)
class Line:
    number: int  # Where the row starts in the file, from 1
    cells: tuple[str, ...]


def read_lines(data: bytes, columns: Sequence[str], export: str) -> list[Line]:
    """The rows under the header, without blank lines. `export` names the file in errors."""
    if len(data) > MAX_BYTES:
        raise ImportFileError("The file is too large.")
    try:
        reader = csv.reader(io.StringIO(data.decode("utf-8-sig"), newline=""), strict=True)
        lines, start = [], 1
        for row in reader:
            if any(cell.strip() for cell in row):
                lines.append(Line(start, tuple(cell.strip() for cell in row)))
            start = reader.line_num + 1
    except UnicodeDecodeError:
        raise ImportFileError("This is not a text file.") from None
    except csv.Error:
        raise ImportFileError("This is not a valid CSV file.") from None
    if not lines:
        raise ImportFileError("The file is empty.")
    if lines[0].cells != tuple(columns):
        raise ImportFileError(f"This is not a {export}: the column names are different.")
    if len(lines) == 1:
        raise ImportFileError("The file has no transactions.")
    return lines[1:]


def us_date(text: str) -> date:
    if not _DATE.fullmatch(text):
        raise NeedsReviewError("unreadable")
    try:
        return datetime.strptime(text, "%m/%d/%Y").date()
    except ValueError:
        raise NeedsReviewError("unreadable") from None


def number(text: str, *, whole: int, places: int) -> Decimal | None:
    """Exactly the number written, or None if the cell is empty. Never rounds: a number that the
    database couldn't store as it is needs review."""
    if not text:
        return None
    match = _NUMBER.fullmatch(text)
    if not match:
        raise NeedsReviewError("unreadable")
    digits = match[2].replace(",", "")
    integer, _, fraction = digits.partition(".")
    if len(integer.lstrip("0")) > whole or len(fraction) > places:
        raise NeedsReviewError("unreadable")
    return Decimal(match[1] + digits)


def money(text: str) -> Decimal | None:
    return number(text, whole=14, places=6)


def quantity(text: str) -> Decimal | None:
    """A quantity or a price."""
    return number(text, whole=12, places=8)
