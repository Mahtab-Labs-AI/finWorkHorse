"""Reading a broker's CSV: its text, dates and numbers. Nothing here belongs to one broker."""

import csv
import decimal
import io
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal

from api.importers.rows import Reason
from api.schemas.activity import TransactionType

MAX_BYTES = 10 * 1024 * 1024
CENT = Decimal("0.01")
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
    # Only in a file with a mapping, where `cells` are in the layout and the words that we know
    original: tuple[str, ...] | None = field(default=None, repr=False)
    extra: tuple[tuple[str, str], ...] = field(default=(), repr=False)  # (label, text)
    label: str | None = field(default=None, repr=False)  # The file's word, if `cells` has another
    kind: TransactionType | None = None  # What the user said a new kind of row is


def read_lines(data: bytes, columns: Sequence[str], export: str) -> list[Line]:
    """The rows under the header, without blank lines. `export` names the file in errors."""
    header, lines = read_table(data)
    if header != tuple(columns):
        raise ImportFileError(different_columns(export))
    return require_rows(lines)


def different_columns(export: str) -> str:
    return f"This is not a {export}: the column names are different."


def require_rows(lines: list[Line]) -> list[Line]:
    if not lines:
        raise ImportFileError("The file has no transactions.")
    return lines


def read_table(data: bytes) -> tuple[tuple[str, ...], list[Line]]:
    """The header and the rows under it, without blank lines."""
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
    return lines[0].cells, lines[1:]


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


def check_amount(
    before_fees: Decimal,
    qty: Decimal,
    price: Decimal,
    multiplier: Decimal = Decimal(1),
    *,
    tolerance: Decimal = CENT,
) -> None:
    """Send a trade to review if the broker's amount is more than a cent off (FR-44).

    `before_fees` is amount + fees, and it and `qty` have the stored signs. Brokers round the
    product half-up (ADR-0010 section 5). The broker's amount is only checked, never replaced.
    """
    with decimal.localcontext(prec=60):  # Exact for any numbers the database can hold
        expected = -(qty * price * multiplier).quantize(CENT, rounding=ROUND_HALF_UP)
        if abs(before_fees - expected) > tolerance:
            raise NeedsReviewError("amount_mismatch")
