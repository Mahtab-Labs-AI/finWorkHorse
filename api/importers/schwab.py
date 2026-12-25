"""Schwab's transactions export (FR-01, #181), checked against a real export of 1,200 rows.

An action that wasn't in that export goes to review instead of being guessed: options, reinvested
dividends and bank transfers among them.
"""

import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal

from api.importers.reader import Line, NeedsReviewError, money, quantity, read_lines, us_date
from api.importers.rows import ImportedTransaction, ParsedFile, Reason, ReviewRow
from api.schemas.activity import TransactionType

COLUMNS = (
    "Date",
    "Action",
    "Symbol",
    "Description",
    "Quantity",
    "Price",
    "Fees & Comm",
    "Amount",
)
TRADES: dict[str, TransactionType] = {"Buy": "buy", "Sell": "sell"}
# The type decides which part of the return a row belongs to, never its sign
# (docs/analytics-methodology.md), so a correction has the type of what it corrects.
CASH: dict[str, TransactionType] = {
    "Qualified Dividend": "dividend",
    "Cash Dividend": "dividend",
    "Non-Qualified Div": "dividend",
    "Special Qual Div": "dividend",
    "Return Of Capital": "return_of_capital",
    "Bank Interest": "interest",
    "Bond Interest": "interest",
    "Interest Adj": "interest",
    "ADR Mgmt Fee": "fee",
}
JOURNAL = "Journal"  # Cash moved to or from another account
WITHOUT_SYMBOL = {"Bank Interest"}
# The action of the new shares' row, and of the old shares' row right below it.
SPLITS = {"Reverse Split": "Reverse Split", "Stock Split": "Stock Split Adj"}
REVIEW: dict[str, Reason] = {
    **dict.fromkeys(("Buy to Open", "Sell to Open", "Buy to Close", "Sell to Close"), "option"),
    **dict.fromkeys(("Expired", "Assigned", "Exchange or Exercise"), "option"),
    **dict.fromkeys(("Reorganized Issue", "Mandatory Reorg Exc"), "corporate_action"),
    **dict.fromkeys(("Stock Merger", "Spin-off", "Cash In Lieu"), "corporate_action"),
    **dict.fromkeys(("Reverse Split", "Stock Split", "Stock Split Adj"), "split"),
}
ZERO = Decimal(0)


@dataclass(frozen=True, slots=True)
class _Row:
    line: int
    trade_date: date
    posted_date: date
    action: str
    symbol: str
    description: str
    qty: Decimal | None
    price: Decimal | None
    fees: Decimal | None
    amount: Decimal | None


def read_schwab(data: bytes) -> ParsedFile:
    lines = read_lines(data, COLUMNS, "Schwab transactions export")
    transactions: list[ImportedTransaction] = []
    review: list[ReviewRow] = []
    position = 0
    while position < len(lines):
        line = lines[position]
        pair = _split(line, lines[position + 1]) if position + 1 < len(lines) else None
        if pair:
            transactions.append(pair)
            position += 2
            continue
        try:
            transactions.append(_transaction(line))
        except NeedsReviewError as error:
            review.append(ReviewRow(line.number, error.reason, line.cells))
        position += 1
    return ParsedFile(list(_in_order(transactions)), review)


def _in_order(newest_first: list[ImportedTransaction]) -> Iterator[ImportedTransaction]:
    """Oldest first, numbered within each trade date (ADR-0010 section 6)."""
    count: Counter[date] = Counter()
    for item in sorted(reversed(newest_first), key=lambda item: item.trade_date):
        count[item.trade_date] += 1
        yield replace(item, seq=count[item.trade_date])


def _read(line: Line) -> _Row:
    if len(line.cells) != len(COLUMNS):
        raise NeedsReviewError("columns")
    dates, action, symbol, description, qty, price, fees, amount = line.cells
    posted, as_of, effective = dates.partition(" as of ")
    posted_date = us_date(posted)
    trade_date = us_date(effective) if as_of else posted_date
    if trade_date > posted_date:
        raise NeedsReviewError("unreadable")
    return _Row(
        line=line.number,
        trade_date=trade_date,
        posted_date=posted_date,
        action=action,
        symbol=symbol,
        description=description,
        qty=quantity(qty),
        price=quantity(price),
        fees=money(fees),
        amount=money(amount),
    )


def _transaction(line: Line) -> ImportedTransaction:
    if len(line.cells) == len(COLUMNS) and (reason := REVIEW.get(line.cells[1])):
        raise NeedsReviewError(reason)
    row = _read(line)
    if row.action in TRADES:
        return _trade(row, TRADES[row.action])
    if row.action in CASH or row.action == JOURNAL:
        return _cash(row)
    raise NeedsReviewError("unknown_action")


def _trade(row: _Row, kind: TransactionType) -> ImportedTransaction:
    symbol = _ticker(row.symbol)
    if row.qty is None or row.price is None or row.amount is None:
        raise NeedsReviewError("missing")
    fees = row.fees or ZERO
    # Before fees, buying never brings cash in and selling never costs any.
    before_fees = row.amount + fees
    fits = before_fees <= 0 if kind == "buy" else before_fees >= 0
    if row.qty <= 0 or row.price < 0 or fees < 0 or not fits:
        raise NeedsReviewError("sign")
    qty = row.qty if kind == "buy" else -row.qty
    return _make(row, kind, symbol, qty=qty, price=row.price, amount=row.amount, fees=fees)


def _cash(row: _Row) -> ImportedTransaction:
    if row.qty is not None or row.price is not None or row.fees is not None:
        raise NeedsReviewError("unexpected_value")
    if row.amount is None:
        raise NeedsReviewError("missing")
    if row.action == JOURNAL:
        if row.symbol:
            raise NeedsReviewError("unexpected_value")
        if not row.amount:
            raise NeedsReviewError("sign")
        return _make(row, "deposit" if row.amount > 0 else "withdrawal", None, amount=row.amount)
    if row.action == "Bank Interest" and row.amount < 0:
        raise NeedsReviewError("sign")  # A charge would be a fee, a reversal would be interest
    symbol = None if row.action in WITHOUT_SYMBOL and not row.symbol else _ticker(row.symbol)
    return _make(row, CASH[row.action], symbol, amount=row.amount)


def _split(new_line: Line, old_line: Line) -> ImportedTransaction | None:
    """The split in two rows, or None if they aren't clearly one.

    Schwab adds the new shares under the ticker, and right below removes the old ones under a
    nine-character security number. The transaction's quantity is the net change.
    """
    if len(new_line.cells) < 2 or new_line.cells[1] not in SPLITS:
        return None
    try:
        new, old = _read(new_line), _read(old_line)
        symbol = _ticker(new.symbol)
    except NeedsReviewError:
        return None
    values = (new.price, new.fees, new.amount, old.price, old.fees, old.amount)
    if (
        old.action != SPLITS[new.action]
        or (old.trade_date, old.posted_date) != (new.trade_date, new.posted_date)
        or not re.fullmatch(r"[0-9A-Z]{8}[0-9]", old.symbol)
        or "SPLIT" not in old.description
        or new.description.split()[:1] != old.description.split()[:1]
        or any(value is not None for value in values)
        or new.qty is None
        or old.qty is None
        or not old.qty < 0 < new.qty
        or (new.qty < -old.qty) != (new.action == "Reverse Split")
    ):
        return None
    made = _make(new, "split", symbol, qty=new.qty + old.qty, amount=ZERO)
    return replace(made, lines=(new.line, old.line))


def _ticker(symbol: str) -> str:
    """AAPL as it is, and BRK/B as BRK.B, the spelling that security_for_ticker takes."""
    if not symbol:
        raise NeedsReviewError("missing")
    if not re.fullmatch(r"[A-Z]{1,5}(/[A-Z])?", symbol):
        raise NeedsReviewError("symbol")
    return symbol.replace("/", ".")


def _make(
    row: _Row,
    kind: TransactionType,
    symbol: str | None,
    *,
    amount: Decimal,
    qty: Decimal | None = None,
    price: Decimal | None = None,
    fees: Decimal = ZERO,
) -> ImportedTransaction:
    return ImportedTransaction(
        lines=(row.line,),
        type=kind,
        trade_date=row.trade_date,
        posted_date=row.posted_date,
        seq=0,  # Set by _in_order
        symbol=symbol,
        description=row.description,
        qty=qty,
        price=price,
        amount=amount,
        fees=fees,
    )
