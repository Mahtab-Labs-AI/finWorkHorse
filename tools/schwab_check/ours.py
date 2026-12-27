"""Our side: Schwab's transactions through the reader and the lot engine.

Rows on the reader's review list never reach build_lots, so it can't withhold their securities. This
module does it: a lot could look right and be wrong.
"""

import re
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from datetime import date
from itertools import pairwise

from analytics.lots import TickerChange, current_name
from api.importers.reader import ImportFileError, NeedsReviewError
from api.importers.rows import ImportedTransaction, ParsedFile, ReviewRow
from api.importers.schwab import COLUMNS, JOURNAL, TRADES, _ticker
from api.lots.stored import LotRows, StoredTransaction, build_lots
from tools.schwab_check.files import posted_days
from tools.schwab_check.folder import UNUSABLE

NUMBER = r"[0-9A-Z]{8}[0-9]"  # A CUSIP: a bond, or shares in a reorganization
SUFFIXED = r"[A-Z]{1,5}(?:/[A-Z]+)+"  # A preferred share (/PRA) or a warrant (/WS)
CONTRACT = r"[A-Z]{1,6}(?:/[A-Z])?[0-9]? [0-9]{2}/[0-9]{2}/[0-9]{4} [0-9.,]+ [CP]"
DELIVERIES = {"Assigned", "Exchange or Exercise"}
REASONS = {
    "corporate_action": "corporate action",
    "option": "option",
    "split": "split",
    "symbol": "not a ticker",
    "unknown_action": "unknown action",
}
UNFIT = "split of a different number of shares: older history is probably missing"
MISFIT = "ticker change that doesn't fit: check its first day"


@dataclass(frozen=True, slots=True)
class Filed[Row]:
    """A row and its file, by the number that `columns` shows: lines start again in every file."""

    file: int
    item: Row


@dataclass(frozen=True, slots=True)
class History:
    transactions: list[Filed[ImportedTransaction]]  # Oldest first
    review: list[Filed[ReviewRow]]


@dataclass(frozen=True, slots=True)
class LeftOut:
    symbol: str  # A ticker as the reader spells it, or what Schwab shows
    reason: str
    action: str | None  # Schwab's, of the first row with this reason. None for the private list
    file: int | None = None
    line: int | None = None


@dataclass(frozen=True, slots=True)
class OurSide:
    # By the txn_id that the lots use, and each with the ticker that it counts as today
    transactions: dict[str, Filed[ImportedTransaction]]
    lots: LotRows  # Without the securities that are left out
    left_out: list[LeftOut]
    unplaced: list[Filed[ReviewRow]]  # They may move shares of a ticker that they don't show


def join_files(files: Sequence[ParsedFile]) -> History:
    """One account's history from files whose dates don't overlap, in any order."""
    dated = []
    for number, file in enumerate(files, 1):
        days = list(posted_days(file))
        if not days:
            raise ImportFileError("No date in a transactions file can be read.")
        dated.append((min(days), max(days), number, file))
    dated.sort(key=lambda each: each[:2])
    if any(older[1] >= newer[0] for older, newer in pairwise(dated)):
        raise ImportFileError("The dates of two transactions files overlap.")
    return History(
        list(_numbered([Filed(n, item) for *_, n, file in dated for item in file.transactions])),
        [Filed(n, row) for *_, n, file in dated for row in file.review],
    )


def _numbered(
    rows: Sequence[Filed[ImportedTransaction]],
) -> Iterator[Filed[ImportedTransaction]]:
    """Number each trade date again: a row posted late can have a date of the file before its own.

    The order is the reader's: a split first, then as Schwab posted them (ADR-0010 section 6).
    """
    count: Counter[date] = Counter()
    for row in sorted(rows, key=lambda row: (row.item.trade_date, row.item.type != "split")):
        count[row.item.trade_date] += 1
        yield replace(row, item=replace(row.item, seq=count[row.item.trade_date]))


def build_ours(history: History, average_cost: bytes = b"", ticker_changes: bytes = b"") -> OurSide:
    rows = {str(number): row for number, row in enumerate(history.transactions, 1)}
    changes = _ticker_changes(ticker_changes)
    left_out = [LeftOut(symbol, "average cost", None) for symbol in _average_cost(average_cost)]
    unplaced = []
    symbols = {row.item.symbol for row in history.transactions if row.item.symbol}
    symbols |= {name for row in history.review if (name := _name(row.item))}
    for change in changes:  # Perhaps no other row names one of them
        symbols |= {change.old_security_id, change.new_security_id}
    for row in history.review:
        left_out += _left_out(row, symbols)
        if _is_unplaced(row.item):
            unplaced.append(row)
    # The lots don't see these rows, so they can't tell which side of a change is affected
    left_out = [
        replace(each, symbol=name) for each in left_out for name in _linked(each.symbol, changes)
    ]
    stored = [_stored(txn_id, row.item) for txn_id, row in rows.items()]
    names = {each.symbol for each in left_out}
    for flag in build_lots(stored, changes).flags:
        if flag.reason != "insufficient_lots" and flag.security_id:
            unfit = flag.reason == "needs_review"  # Only a split: Schwab's always has its shares
            if unfit and flag.security_id in names:
                continue  # The shares may be in the row that already leaves it out
            cause = rows[flag.txn_id]
            reason = UNFIT if unfit else flag.row_type.replace("_", " ")
            if flag.reason == "ticker_change":
                reason = MISFIT
            label = cause.item.broker_label
            left_out.append(
                LeftOut(flag.security_id, reason, label, cause.file, cause.item.lines[0])
            )
    names = {each.symbol for each in left_out}
    rows = {txn_id: replace(row, item=_renamed(row.item, changes)) for txn_id, row in rows.items()}
    lots = build_lots(
        _stored(txn_id, row.item) for txn_id, row in rows.items() if row.item.symbol not in names
    )
    first: dict[tuple[str, str, str | None], LeftOut] = {}
    for each in left_out:
        first.setdefault((each.symbol, each.reason, each.action), each)
    return OurSide(rows, lots, list(first.values()), unplaced)


def ticker(symbol: str) -> str | None:
    """The ticker as the reader spells it, or None for an option, a bond or anything else."""
    try:
        return _ticker(symbol)
    except NeedsReviewError:
        return None


def _average_cost(data: bytes) -> list[str]:
    try:
        names = [line.strip() for line in data.decode("utf-8-sig").splitlines() if line.strip()]
    except UnicodeDecodeError:
        raise ImportFileError(UNUSABLE) from None
    found = [name for each in names if (name := ticker(each.replace(".", "/")))]
    if len(found) < len(names):
        raise ImportFileError(UNUSABLE)
    return found


def _ticker_changes(data: bytes) -> list[TickerChange]:
    """The changes that the user confirmed: old ticker, new ticker and first day on each line."""
    changes = []
    try:
        for line in data.decode("utf-8-sig").splitlines():
            if line.strip():
                *names, day = line.split()
                old, new = (_ticker(each.replace(".", "/")) for each in names)
                if not re.fullmatch("[0-9]{4}-[0-9]{2}-[0-9]{2}", day):
                    raise ValueError
                changes.append(TickerChange(old, new, date.fromisoformat(day)))
        build_lots([], changes)  # Refuses changes that contradict each other
    except (ValueError, NeedsReviewError):
        raise ImportFileError(UNUSABLE) from None
    return changes


def _linked(symbol: str, changes: Sequence[TickerChange]) -> list[str]:
    """The ticker and all that a chain of changes joins to it."""
    pairs = [{each.old_security_id, each.new_security_id} for each in changes]
    found = {symbol}
    while more := {name for pair in pairs if pair & found for name in pair - found}:
        found |= more
    return sorted(found)


def _renamed(item: ImportedTransaction, changes: Sequence[TickerChange]) -> ImportedTransaction:
    return replace(item, symbol=item.symbol and current_name(changes, item.symbol, item.trade_date))


def _is_unplaced(row: ReviewRow) -> bool:
    if name := _name(row):
        # A known action is about the bond itself. Any other may be about shares that we hold
        return re.fullmatch(NUMBER, name) is not None and row.reason != "symbol"
    return not _is_cash(row)


def _is_cash(row: ReviewRow) -> bool:
    """An amount without a security or a quantity, such as a bank transfer."""
    if len(row.cells) != len(COLUMNS) or row.reason in ("corporate_action", "option", "split"):
        return False
    _, action, symbol, _, qty, _, _, amount = row.cells
    about_shares = action in TRADES or "Reinvest" in action
    return amount != "" and action != "" and not (symbol or qty or about_shares)


def _name(row: ReviewRow) -> str:
    """The security, or nothing if the row names none. Other text could be a placeholder."""
    if len(row.cells) != len(COLUMNS):
        return ""  # No cell is sure to be the symbol
    symbol = row.cells[2]
    known = re.fullmatch(f"{NUMBER}|{SUFFIXED}|{CONTRACT}", symbol)
    return ticker(symbol) or (symbol if known or row.reason == "option" else "")


def _left_out(row: Filed[ReviewRow], symbols: set[str]) -> Iterator[LeftOut]:
    name = _name(row.item)
    if not name:
        return
    action, qty = row.item.cells[1], row.item.cells[4]
    reason = REASONS.get(row.item.reason, "row that can't be read")
    if "Reinvest" in action:
        reason = "reinvested dividend"
    elif action == JOURNAL and row.item.reason == "unexpected_value" and qty:
        reason = "shares moved between accounts"
    yield LeftOut(name, reason, action, row.file, row.item.line)
    if action in DELIVERIES:
        # An option's name writes BRK.B as BRKB or BRK/B, and has a digit after a reorganization.
        # A warrant's name is the ticker and /WS
        root = re.sub(r"/[A-Z]{2,}.*|[./]|[0-9]$", "", name.partition(" ")[0])
        for shares in sorted(each for each in symbols if each.replace(".", "") == root):
            yield LeftOut(shares, "option assigned or exercised", action, row.file, row.item.line)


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
        qty_before=item.qty_before,
        amount=item.amount,
        accrued_interest=None,
    )
