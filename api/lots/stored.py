"""Stored transactions to engine trades and splits, and the engine's results to rows to save (#196).

The only place that converts signs (ADR-0014 section 1). A stored buy has a negative amount and a
stored sale a negative quantity; the engine takes a side and positive quantities. The lots are all
long until #62 and #190, and a long lot has the same signs in both.

Golden files: fixtures/lots/stored/ and fixtures/lots/splits/.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Literal

from analytics.lots import Lot, Split, Term, Trade, match_fifo
from analytics.money import Money, Qty, quantize_money
from api.schemas.activity import TransactionType

SHARES = {"stock", "etf", "fund"}
CASH = {"dividend", "interest", "fee", "deposit", "withdrawal"}
TRANSFERS = {"transfer_in", "transfer_out"}
DELIVERIES = {"option_assignment", "option_exercise"}


@dataclass(frozen=True, slots=True)
class StoredTransaction:
    """A row of `transactions`, with what `securities` says about its security."""

    txn_id: str
    trade_date: date
    executed_at: datetime | None
    seq: int
    type: TransactionType
    security_id: str | None
    asset_type: str | None
    underlying_id: str | None
    qty: Decimal | None
    qty_before: Decimal | None  # Only for a split: the broker's own quantity before it
    amount: Decimal
    accrued_interest: Decimal | None


@dataclass(frozen=True, slots=True)
class ClosureRow:
    open_txn_id: str
    close_txn_id: str
    close_date: date
    qty: Qty
    proceeds: Money
    cost: Money
    premium_carried: Money
    realized_pnl: Money
    term: Term


@dataclass(frozen=True, slots=True)
class FlagRow:
    """Why lots are missing or incomplete. The amounts are null unless it is an oversell."""

    txn_id: str
    security_id: str | None
    reason: Literal["insufficient_lots", "unsupported_type", "unsupported_asset", "needs_review"]
    row_type: TransactionType
    qty_unmatched: Qty | None = None
    proceeds_unmatched: Money | None = None


@dataclass(frozen=True, slots=True)
class LotRows:
    lots: list[Lot]
    closures: list[ClosureRow]
    flags: list[FlagRow]


def build_lots(transactions: Iterable[StoredTransaction]) -> LotRows:
    """Build the lots of one account from all its transactions, in any order.

    A security with a row that can't be used gets flags only: its lots could look right and be
    wrong. A flag without a security warns about the account and withholds nothing.
    """
    transactions = list(transactions)
    if len({(row.trade_date, row.seq) for row in transactions}) < len(transactions):
        raise ValueError("two transactions of the account have the same date and seq")
    rows = {row.txn_id: row for row in transactions}
    flags = [flag for row in rows.values() for flag in _unusable(row)]
    withheld = {flag.security_id for flag in flags}
    trades = _in_order(row for row in rows.values() if row.type in ("buy", "sell"))
    # The engine puts splits first on their date. They have no say in the order of the trades.
    splits = sorted((row for row in rows.values() if row.type == "split"), key=lambda row: row.seq)
    ordered = [row for row in [*splits, *trades] if row.security_id not in withheld]
    book = match_fifo(_to_event(row, number) for number, row in enumerate(ordered, 1))
    closures = [
        ClosureRow(
            open_txn_id=closure.open_txn_id,
            close_txn_id=closure.close_txn_id,
            close_date=rows[closure.close_txn_id].trade_date,
            qty=closure.qty,
            proceeds=closure.proceeds,
            cost=closure.cost,
            premium_carried=quantize_money(Decimal(0)),  # Only options carry one
            realized_pnl=closure.realized_pnl,
            term=closure.term,
        )
        for closure in book.closures
    ]
    for flag in book.flags:
        row = rows[flag.txn_id]
        amounts = (flag.qty_unmatched, flag.proceeds_unmatched)
        flags.append(FlagRow(row.txn_id, row.security_id, flag.flag, row.type, *amounts))
    return LotRows(book.lots, closures, flags)


def _unusable(row: StoredTransaction) -> list[FlagRow]:
    """The flags of a row that the engine can't take and that could change a position."""
    if row.type in ("buy", "sell"):
        if row.asset_type in SHARES and row.accrued_interest is None:
            return []
        return [FlagRow(row.txn_id, row.security_id, "unsupported_asset", row.type)]
    if row.type == "split" and row.asset_type in SHARES:
        if row.qty is None or row.qty_before is None or row.amount:  # Money has no place in a split
            return [FlagRow(row.txn_id, row.security_id, "needs_review", row.type)]
        if row.qty_before > 0:  # Below zero is a short position, which has no lots until #62
            return []
    moves_no_shares = row.type in CASH or (row.type in TRANSFERS and row.security_id is None)
    if moves_no_shares and not row.qty:
        return []
    securities = [row.security_id]
    if row.type in DELIVERIES and row.underlying_id:
        # The shares arrive as a plain buy or sell, whose amount lacks the option's premium.
        securities.append(row.underlying_id)
    return [FlagRow(row.txn_id, each, "unsupported_type", row.type) for each in securities]


def _in_order(trades: Iterable[StoredTransaction]) -> list[StoredTransaction]:
    """Sort buys and sells into the order they happened (ADR-0010 section 6).

    Execution times order a date only if all its trades have one. Otherwise `seq` orders all of
    it, because a trade without a time can't be placed among the times of the others.
    """
    trades = list(trades)
    untimed = {trade.trade_date for trade in trades if trade.executed_at is None}

    def key(trade: StoredTransaction) -> tuple[date, datetime, int]:
        at = None if trade.trade_date in untimed else trade.executed_at
        return trade.trade_date, at or datetime.min.replace(tzinfo=UTC), trade.seq

    return sorted(trades, key=key)


def _to_event(row: StoredTransaction, number: int) -> Trade | Split:
    if row.security_id is None or row.qty is None:
        raise ValueError(f"{row.txn_id}: a trade or split needs a security and a quantity")
    if row.type == "split":
        if row.qty_before is None:
            raise ValueError(f"{row.txn_id}: a split needs the quantity before it")
        return Split(
            txn_id=row.txn_id,
            security_id=row.security_id,
            trade_date=row.trade_date,
            seq=number,
            qty_before=Qty(row.qty_before),
            qty_after=Qty(row.qty_before + row.qty),
        )
    buy = row.type == "buy"
    return Trade(
        txn_id=row.txn_id,
        security_id=row.security_id,
        trade_date=row.trade_date,
        seq=number,
        side="buy" if buy else "sell",
        qty=Qty(row.qty if buy else -row.qty),
        net_amount=Money(-row.amount if buy else row.amount),
    )
