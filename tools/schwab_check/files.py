"""Schwab's transactions, realized gain/loss and positions exports.

We had no sample of the last two: their layouts come from public projects
(docs/plans/186-schwab-check.md). A layout that isn't exactly known is refused, and a line that
can't be read is kept apart, never skipped.
"""

import csv
import re
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal

from analytics.lots import Term
from api.importers.reader import (
    ImportFileError,
    Line,
    NeedsReviewError,
    money,
    quantity,
    read_lines,
    us_date,
)
from api.importers.rows import ParsedFile, ReviewRow
from api.importers.schwab import read_schwab

REALIZED = (
    *("Symbol", "Name", "Closed Date", "Opened Date", "Quantity", "Proceeds Per Share"),
    *("Cost Per Share", "Proceeds", "Cost Basis (CB)", "Gain/Loss ($)", "Gain/Loss (%)"),
    *("Long Term Gain/Loss", "Short Term Gain/Loss", "Term", "Unadjusted Cost Basis"),
    *("Wash Sale?", "Disallowed Loss", "Transaction Closed Date", "Transaction Cost Basis"),
    *("Total Transaction Gain/Loss ($)", "Total Transaction Gain/Loss (%)"),
    *("LT Transaction Gain/Loss ($)", "LT Transaction Gain/Loss (%)"),
    *("ST Transaction Gain/Loss ($)", "ST Transaction Gain/Loss (%)"),
)
OLD_COST = "Cost Basis"  # The name of "Cost Basis (CB)" until about 2020
QUANTITIES = ("Qty (Quantity)", "Quantity")
SNAPSHOT = "Snapshot Date"  # Of the holdings, in a file without a title line
# Only to name the headings that `columns` shows. The file may have others.
POSITIONS = {
    *("Symbol", "Description", *QUANTITIES, "Price", "Cost Basis", "Security Type", "Ratings"),
    *("Cost/Share", "Asset Type", SNAPSHOT),
    *("Mkt Val (Market Value)", "Market Value", "Reinvest?", "Reinvest Capital Gains?"),
    *("Price Chng % (Price Change %)", "Price Chng $ (Price Change $)"),
    *("Day Chng % (Day Change %)", "Day Chng $ (Day Change $)"),
    *("Gain % (Gain/Loss %)", "Gain $ (Gain/Loss $)", "% of Acct (% of Account)"),
}
CASH = {
    *("Cash & Cash Investments", "Cash & Money Market", "Cash and Money Market"),
    *("Futures Cash", "Futures Positions Market Value"),
}
TOTALS = {"Account Total", "Positions Total"}
MISSING = {"", "--", "N/A", "Missing", "Incomplete"}  # Schwab has no history for the lot
TERMS: dict[str, Term | None] = {"Short Term": "short", "Long Term": "long"}
WASH_SALE = {"Yes": True, "No": False, "": False}
_DAY = r"[0-9]{2}/[0-9]{2}/[0-9]{4}"
_REALIZED_TITLE = re.compile(
    rf"Realized Gain/Loss - Lot Details for (.+) as of .+ from ({_DAY}) to ({_DAY})"
)
_POSITIONS_TITLE = re.compile(
    rf"Positions for account (.+) as of .+, ({_DAY}|[0-9]{{4}}/[0-9]{{2}}/[0-9]{{2}})"
)
# "All" and then "accounts" as words of their own: All-Accounts, All Brokerage Accounts
_ALL_ACCOUNTS = re.compile(r"(?<![^\W_])all(?:[\W_](?:.*[\W_])?)?accounts(?![^\W_])", re.IGNORECASE)
_ENDING = re.compile(r"(?:\.{3}|…|(?<!\S)[Xx*]{2,}-?)([0-9]{3,})$")  # ...123 or XXXX-0123
_BLANK_LINES = re.compile(rb'\A[\s",]*\n')  # Also lines such as "" and ,,,
_ACCOUNT_COLUMN = re.compile(r"account|acct", re.IGNORECASE)
_ABOUT_THE_HOLDING = re.compile(r"%|percent|pct|type|value|total", re.IGNORECASE)
CUT_OFF = {1_500, 10_000}  # The limits per export that guides give


@dataclass(frozen=True, slots=True)
class ClosedLot:
    """One line. None means that Schwab shows no value."""

    line: int
    symbol: str
    closed: date
    opened: date | None
    qty: Decimal
    proceeds: Decimal
    cost: Decimal | None
    gain: Decimal | None
    term: Term | None
    wash_sale: bool
    disallowed: Decimal | None
    # Schwab doesn't document these two: evidence of a wash sale only, never used for a match
    unadjusted_cost: Decimal | None
    transaction_cost: Decimal | None


@dataclass(frozen=True, slots=True)
class RealizedFile:
    account: str = field(repr=False)
    start: date
    end: date
    lots: list[ClosedLot]
    unread: list[Line] = field(repr=False)


@dataclass(frozen=True, slots=True)
class Holding:
    line: int
    symbol: str
    qty: Decimal
    cost: Decimal | None


@dataclass(frozen=True, slots=True)
class PositionsFile:
    account: str | None = field(repr=False)  # None without a title line
    day: date
    holdings: list[Holding]
    has_total: bool  # With no holding below it. If not, the file may be cut off
    unread: list[Line] = field(repr=False)
    unread_symbols: dict[int, str] = field(repr=False)  # By line, if it is as long as the headings


def read_transactions(data: bytes) -> ParsedFile:
    file = read_schwab(data)
    _refuse_cut_off(sum(len(item.lines) for item in file.transactions) + len(file.review))
    return file


def posted_days(file: ParsedFile) -> Iterator[date]:
    """The days that Schwab posted the rows on, also those of rows that wait for review."""
    yield from (item.posted_date for item in file.transactions)
    yield from filter(None, map(posted_day, file.review))


def posted_day(row: ReviewRow) -> date | None:
    try:
        return us_date(row.cells[0].partition(" as of ")[0])
    except NeedsReviewError:
        return None


def read_realized(data: bytes) -> RealizedFile:
    export = "Schwab realized gain/loss export with lot details"
    title, headings, above = _open(data, _REALIZED_TITLE, export)
    old = tuple(OLD_COST if name == "Cost Basis (CB)" else name for name in REALIZED)
    lines = _lines(data, above, old if headings == old else REALIZED, export)
    lines = [line for line in lines if line.cells[0] != "Total"]
    if not lines:
        raise ImportFileError("The file has no closed lots.")
    _refuse_cut_off(len(lines))
    lots, unread = [], []
    for line in lines:
        try:
            lots.append(_closed_lot(line))
        except NeedsReviewError:
            unread.append(line)
    return RealizedFile(title[1], _day(title[2]), _day(title[3]), lots, unread)


def read_positions(data: bytes) -> PositionsFile:
    export = "Schwab positions export of one account"
    account, day, headings, above = _open_positions(data, export)
    places = [
        [place for place, name in enumerate(headings) if name in names]
        for names in (("Symbol",), QUANTITIES, ("Cost Basis",))
    ]
    if any(len(found) != 1 for found in places) or headings.count(SNAPSHOT) > 1:
        raise ImportFileError(f"This is not a {export}: the column names are different.")
    [symbol], [qty], [cost] = places
    lines = _lines(data, above, headings, export)
    if SNAPSHOT in headings:
        snapshot = _snapshot_day(lines, headings.index(SNAPSHOT), symbol, len(headings))
        if day and day != snapshot:
            raise ImportFileError("The date in the title line and the snapshot dates differ.")
        day = snapshot
    if not day:
        raise ImportFileError(f"The file has no date: no title line and no column {SNAPSHOT}.")
    holdings, unread, has_total = [], [], False
    others: Counter[str] = Counter()
    for line in lines:
        cells = line.cells
        try:
            if len(cells) != len(headings) or not cells[symbol]:
                raise NeedsReviewError("columns")
            if cells[symbol] in CASH | TOTALS:
                others[cells[symbol]] += 1
                has_total |= cells[symbol] in TOTALS
                continue
            has_total = False
            held = _needed(quantity(_value(cells[qty])))
            holdings.append(Holding(line.number, cells[symbol], held, money(_value(cells[cost]))))
        except NeedsReviewError:
            unread.append(line)
            has_total = False
    # Without a title, only this shows it: an export of all accounts has these lines for each
    if account is None:
        if sum(others[name] for name in TOTALS) > 1 or max(others.values(), default=0) > 1:
            raise ImportFileError(
                "The file repeats its cash or total line, so it may be of several accounts. "
                "Export one account."
            )
        whole = [line.cells for line in lines if len(line.cells) == len(headings)]
        _refuse_accounts(headings, [cells for cells in whole if cells[symbol] not in TOTALS])
    symbols = {
        line.number: line.cells[symbol] for line in unread if len(line.cells) == len(headings)
    }
    return PositionsFile(account, day, holdings, has_total, unread, symbols)


def _open_positions(
    data: bytes, export: str
) -> tuple[str | None, date | None, tuple[str, ...], int]:
    """The account and the date if there is a title line, then as _open."""
    table = _BLANK_LINES.sub(b"", data)
    headings = _cells(table.partition(b"\n")[0])
    if "Symbol" in headings:
        return None, None, headings, len(data) - len(table)
    title, headings, above = _open(data, _POSITIONS_TITLE, export)
    return title[1], _day(title[2]), headings, above


def _refuse_accounts(headings: Sequence[str], rows: Sequence[Sequence[str]]) -> None:
    """Refuse a column that names several accounts. Its values are never shown."""
    for place, name in enumerate(headings):
        if not _ACCOUNT_COLUMN.search(name) or _ABOUT_THE_HOLDING.search(name):
            continue
        named = {_value(row[place]) for row in rows} - {""}
        if len(named) > 1:
            raise ImportFileError("The file is of several accounts. Export one account.")


def _snapshot_day(lines: Sequence[Line], place: int, symbol: int, width: int) -> date:
    """The one date of all lines. Only cash and total lines can lack it."""
    days = {
        _value(line.cells[place])
        for line in lines
        if len(line.cells) == width
        and (_value(line.cells[place]) or line.cells[symbol] not in CASH | TOTALS)
    }
    try:
        [day] = days
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", day):
            raise ValueError
        return date.fromisoformat(day)
    except ValueError:
        raise ImportFileError("The snapshot dates are missing, unreadable or not equal.") from None


def known_headings(data: bytes, known: Sequence[str] | set[str]) -> list[str | None]:
    """The headings, with None for one that isn't known: it could be anything, even a name.
    An empty heading stays empty.

    They are in the first line or, under a title, in the second one with text.
    """
    rows, broken = [], False
    first, _, rest = _BLANK_LINES.sub(b"", data).partition(b"\n")
    for line in filter(None, (first, _BLANK_LINES.sub(b"", rest).partition(b"\n")[0])):
        try:
            rows.append(_cells(line))
        except ImportFileError:  # Such as a row with a line break under the headings
            broken = True
    found = [[name if not name or name in known else None for name in row] for row in rows]
    # If none is known, a title has fewer cells with text than the headings
    best = max(
        found,
        key=lambda names: (sum(map(bool, names)), sum(name != "" for name in names)),
        default=[],
    )
    return [] if broken and not any(best) else best


def _refuse_cut_off(rows: int) -> None:
    if rows in CUT_OFF:
        raise ImportFileError(
            "The file has exactly 1,500 or 10,000 rows, so it may be cut off. "
            "Export shorter date ranges."
        )


def same_account(one: str, other: str) -> bool | None:
    """Whether the digits that both names end in agree. Schwab shows the last three or four.
    None if a name has none, such as a nickname."""
    first, second = (_ENDING.search(name.strip()) for name in (one, other))
    if not first or not second:
        return None
    return first[1].endswith(second[1]) or second[1].endswith(first[1])


def _open(
    data: bytes, title: re.Pattern[str], export: str
) -> tuple[re.Match[str], tuple[str, ...], int]:
    """The title, the headings, and how many bytes are above the headings."""
    first, _, table = _BLANK_LINES.sub(b"", data).partition(b"\n")
    if not first.strip():
        raise ImportFileError("The file is empty.")
    match = title.fullmatch(" ".join(_cells(first)[0].split()))
    if not match:
        raise ImportFileError(f"This is not a {export}: the title line is different.")
    if _ALL_ACCOUNTS.search(match[1]):
        raise ImportFileError("The file is of all accounts. Export one account.")
    table = _BLANK_LINES.sub(b"", table)
    return match, _cells(table.partition(b"\n")[0]), len(data) - len(table)


def _lines(data: bytes, above: int, columns: Sequence[str], export: str) -> list[Line]:
    """The rows under the headings, numbered from the top of the file."""
    skipped = data[:above].count(b"\n")
    lines = read_lines(data[above:], columns, export)
    return [replace(line, number=line.number + skipped) for line in lines]


def _cells(line: bytes) -> tuple[str, ...]:
    try:
        rows = list(csv.reader([line.decode("utf-8-sig")], strict=True))
    except (UnicodeDecodeError, csv.Error):
        raise ImportFileError("This is not a valid CSV file.") from None
    return tuple(cell.strip() for cell in rows[0]) if rows and rows[0] else ("",)


def _closed_lot(line: Line) -> ClosedLot:
    if len(line.cells) != len(REALIZED):
        raise NeedsReviewError("columns")
    row = dict(zip(REALIZED, line.cells, strict=True))
    if row["Term"] not in TERMS and row["Term"] not in MISSING:
        raise NeedsReviewError("unexpected_value")
    if row["Wash Sale?"] not in WASH_SALE:
        raise NeedsReviewError("unexpected_value")
    if not row["Symbol"]:
        raise NeedsReviewError("missing")
    opened = row["Opened Date"]
    return ClosedLot(
        line=line.number,
        symbol=row["Symbol"],
        closed=us_date(row["Closed Date"]),
        opened=None if opened in MISSING or opened == "Various" else us_date(opened),
        qty=_needed(quantity(_value(row["Quantity"]))),
        proceeds=_needed(money(_value(row["Proceeds"]))),
        cost=money(_value(row["Cost Basis (CB)"])),
        gain=money(_value(row["Gain/Loss ($)"])),
        term=TERMS.get(row["Term"]),
        wash_sale=WASH_SALE[row["Wash Sale?"]],
        disallowed=money(_value(row["Disallowed Loss"])),
        unadjusted_cost=money(_value(row["Unadjusted Cost Basis"])),
        transaction_cost=money(_value(row["Transaction Cost Basis"])),
    )


def _value(cell: str) -> str:
    return "" if cell in MISSING else cell


def _needed(value: Decimal | None) -> Decimal:
    if value is None:
        raise NeedsReviewError("missing")
    return value


def _day(text: str) -> date:
    """A date from a title: MM/DD/YYYY, or YYYY/MM/DD."""
    try:
        return us_date(text) if text[2] == "/" else date.fromisoformat(text.replace("/", "-"))
    except (NeedsReviewError, ValueError):
        raise ImportFileError("The date in the title line can't be read.") from None
