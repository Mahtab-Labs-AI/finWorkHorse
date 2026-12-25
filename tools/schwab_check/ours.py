"""Our side: Schwab's transactions through the reader and the lot engine.

Rows on the reader's review list never reach build_lots, so it can't withhold their securities. This
module does it: a lot could look right and be wrong.
"""

import re
from collections import Counter
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from itertools import pairwise

from api.importers.reader import ImportFileError, NeedsReviewError, us_date
from api.importers.rows import ImportedTransaction, ParsedFile, ReviewRow
from api.importers.schwab import COLUMNS, _ticker, read_schwab
from api.lots.stored import LotRows, StoredTransaction, build_lots
from tools.schwab_check.files import refuse_cut_off
from tools.schwab_check.folder import UNUSABLE

DELIVERIES = {"Assigned", "Exchange or Exercise"}
REASONS = {"split": "split", "corporate_action": "corporate action", "option": "option"}


@dataclass(frozen=True, slots=True)
class LeftOut:
    ticker: str  # Or the option's contract
    reason: str
    action: str | None  # Schwab's, if a row caused it


@dataclass(frozen=True, slots=True)
class OurSide:
    transactions: dict[str, ImportedTransaction]  # By the txn_id that the lots use
    lots: LotRows
    left_out: list[LeftOut]
    unplaced: list[ReviewRow] = field(repr=False)  # They may move shares, but of which security?


def ticker(symbol: str) -> str | None:
    """The ticker as the reader spells it, or None for an option, a bond or anything else."""
    try:
        return _ticker(symbol)
    except NeedsReviewError:
        return None


def read_history(files: Iterable[bytes]) -> ParsedFile:
    """One account's history from files whose dates don't overlap, in any order."""
    parsed = []
    for data in files:
        file = read_schwab(data)
        refuse_cut_off(sum(len(item.lines) for item in file.transactions) + len(file.review))
        days = [*(item.posted_date for item in file.transactions), *_review_days(file)]
        if not days:
            raise ImportFileError("No date in the transactions file can be read.")
        parsed.append((min(days), max(days), file))
    parsed.sort(key=lambda each: each[:2])
    if any(older[1] >= newer[0] for older, newer in pairwise(parsed)):
        raise ImportFileError("The dates of the transactions files overlap.")
    rows = [item for _, _, file in parsed for item in file.transactions]
    review = [row for _, _, file in parsed for row in file.review]
    return ParsedFile(list(_numbered(rows)), review)


def _review_days(file: ParsedFile) -> Iterator[date]:
    for row in file.review:
        try:
            yield us_date(row.cells[0].partition(" as of ")[0])
        except NeedsReviewError:
            continue


def _numbered(rows: Sequence[ImportedTransaction]) -> Iterator[ImportedTransaction]:
    """Number each trade date again: a row posted late can have a date of the file before its own.

    The order is the reader's: a split first, then as Schwab posted them (ADR-0010 section 6).
    """
    count: Counter[date] = Counter()
    for item in sorted(rows, key=lambda item: (item.trade_date, item.type != "split")):
        count[item.trade_date] += 1
        yield replace(item, seq=count[item.trade_date])


def build_ours(history: ParsedFile, average_cost: bytes = b"") -> OurSide:
    rows = {str(number): item for number, item in enumerate(history.transactions, 1)}
    left_out = [LeftOut(name, "average cost", None) for name in _average_cost(average_cost)]
    unplaced = []
    tickers = {item.symbol for item in rows.values() if item.symbol}
    for row in history.review:
        if _is_cash(row):
            continue
        if found := _left_out(row, tickers):
            left_out.append(found)
        else:
            unplaced.append(row)
    names = {item.ticker for item in left_out}
    lots = build_lots(
        _stored(txn_id, item) for txn_id, item in rows.items() if item.symbol not in names
    )
    for flag in lots.flags:
        if flag.reason != "insufficient_lots" and flag.security_id:
            label = rows[flag.txn_id].broker_label
            left_out.append(LeftOut(flag.security_id, flag.row_type.replace("_", " "), label))
    return OurSide(rows, lots, list(dict.fromkeys(left_out)), unplaced)


def _average_cost(data: bytes) -> list[str]:
    try:
        names = [line.strip() for line in data.decode("utf-8-sig").splitlines() if line.strip()]
    except UnicodeDecodeError:
        raise ImportFileError(UNUSABLE) from None
    found = [name for each in names if (name := ticker(each.replace(".", "/")))]
    if len(found) < len(names):
        raise ImportFileError(UNUSABLE)
    return found


def _is_cash(row: ReviewRow) -> bool:
    """A row without a security or a quantity, such as a bank transfer."""
    return len(row.cells) == len(COLUMNS) and not row.cells[2] and not row.cells[4]


def _left_out(row: ReviewRow, tickers: set[str]) -> LeftOut | None:
    if len(row.cells) != len(COLUMNS):
        return None  # No cell is sure to be the symbol
    action, symbol = row.cells[1:3]
    reason = REASONS.get(row.reason, "row that can't be read")
    if row.reason == "option":
        if action not in DELIVERIES:
            return LeftOut(symbol, reason, action)
        # An option's name writes BRK.B as BRKB or BRK/B
        root = re.sub(r"[./]", "", symbol.partition(" ")[0])
        shares = next((each for each in tickers if each.replace(".", "") == root), None)
        return LeftOut(shares, "option assigned or exercised", action) if shares else None
    if "Reinvest" in action:
        reason = "reinvested dividend"
    name = ticker(symbol)
    return LeftOut(name, reason, action) if name else None


def _stored(txn_id: str, item: ImportedTransaction) -> StoredTransaction:
    return StoredTransaction(
        txn_id=txn_id,
        trade_date=item.trade_date,
        executed_at=None,
        seq=item.seq,
        type=item.type,
        security_id=item.symbol,
        # Bonds and options never get here, and the rules are the same for stocks, ETFs and funds
        asset_type="stock" if item.symbol else None,
        underlying_id=None,
        qty=item.qty,
        amount=item.amount,
        accrued_interest=None,
    )
