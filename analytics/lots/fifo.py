"""First in, first out: a sell closes the oldest open lots of its security (ADR-0010).

Golden files: fixtures/lots/fifo/. Every amount is split by `allocate`, so no rounding happens here.
"""

from collections import defaultdict, deque
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

from analytics.money import Money, Qty, allocate, quantize_money, quantize_qty

Side = Literal["buy", "sell"]
Term = Literal["short", "long"]


@dataclass(frozen=True, slots=True)
class Trade:
    """A buy or sell. `side` gives the direction, so `qty` is always positive.

    `net_amount` is the broker's amount after fees: a buy's includes them, a sell's is without them.
    It is negative only for a sell whose fees are higher than its price.
    """

    txn_id: str
    security_id: str
    trade_date: date
    seq: int  # Order within the trade date
    side: Side
    qty: Qty
    net_amount: Money

    def __post_init__(self) -> None:
        if self.side not in ("buy", "sell"):
            raise ValueError(f"{self.txn_id}: the lot engine can't handle this kind of transaction")
        if self.qty != quantize_qty(self.qty) or self.net_amount != quantize_money(self.net_amount):
            raise ValueError(f"{self.txn_id}: more decimal places than are stored")
        if self.qty <= 0:
            raise ValueError(f"{self.txn_id}: the quantity must be positive")
        if self.side == "buy" and self.net_amount < 0:
            raise ValueError(f"{self.txn_id}: a buy can't have a negative cost")


@dataclass(frozen=True, slots=True)
class Lot:
    open_txn_id: str
    security_id: str
    open_date: date
    qty_open: Qty
    qty_remaining: Qty
    cost_total: Money
    cost_remaining: Money
    basis_status: Literal["known"] = "known"

    @property
    def status(self) -> Literal["open", "closed"]:
        return "open" if self.qty_remaining else "closed"


@dataclass(frozen=True, slots=True)
class Closure:
    """The part of one lot that one sell closed."""

    open_txn_id: str
    close_txn_id: str
    qty: Qty
    proceeds: Money
    cost: Money
    realized_pnl: Money
    term: Term


@dataclass(frozen=True, slots=True)
class LotFlag:
    """A sell of more than was held, which never becomes a short lot.

    The unmatched part is in no closure and no P&L; the flag keeps it for whoever resolves it.
    """

    txn_id: str
    qty_unmatched: Qty
    proceeds_unmatched: Money  # Its share of the sell's net amount
    flag: Literal["insufficient_lots"] = "insufficient_lots"


@dataclass(frozen=True, slots=True)
class LotBook:
    lots: list[Lot]
    closures: list[Closure]
    flags: list[LotFlag]


def match_fifo(trades: Iterable[Trade]) -> LotBook:
    """Match all buys and sells of one account, in one currency. Their order doesn't matter."""
    ordered = sorted(trades, key=lambda trade: (trade.trade_date, trade.seq))
    if len({(trade.trade_date, trade.seq) for trade in ordered}) < len(ordered):
        raise ValueError("two trades have the same date and seq, so their order is unknown")
    if len({trade.txn_id for trade in ordered}) < len(ordered):
        raise ValueError("two trades have the same txn_id")

    lots: dict[str, Lot] = {}
    open_ids: defaultdict[str, deque[str]] = defaultdict(deque)  # By security, oldest first
    closures: list[Closure] = []
    flags: list[LotFlag] = []
    for trade in ordered:
        queue = open_ids[trade.security_id]
        if trade.side == "buy":
            lots[trade.txn_id] = _open(trade)
            queue.append(trade.txn_id)
            continue
        left, matched = trade.qty, list[tuple[Lot, Qty]]()
        while left and queue:
            lot = lots[queue[0]]
            qty = min(left, lot.qty_remaining)
            if qty == lot.qty_remaining:
                queue.popleft()
            matched.append((lot, qty))
            left = Qty(left - qty)
        proceeds = _split_proceeds(trade, [qty for _, qty in matched])
        for (lot, qty), share in zip(matched, proceeds, strict=True):
            lots[lot.open_txn_id], closure = _close(lot, qty, share, trade)
            closures.append(closure)
        if left:
            unmatched = trade.net_amount - sum(proceeds)
            flags.append(LotFlag(trade.txn_id, left, Money(unmatched)))
    return LotBook(list(lots.values()), closures, flags)


def _open(buy: Trade) -> Lot:
    cost = buy.net_amount
    return Lot(buy.txn_id, buy.security_id, buy.trade_date, buy.qty, buy.qty, cost, cost)


def _split_proceeds(sell: Trade, qtys: Sequence[Qty]) -> list[Money]:
    """Each lot's share of the net amount (section 5); the last lot takes what is left.

    Only the matched part of an oversell is shared out. No lot takes more than is left, because
    rounded-up shares can add up to more than the whole.
    """
    if not qtys:
        return []
    [left] = allocate(sell.net_amount, [Qty(sum(qtys, Decimal(0)))], sell.qty)
    shares: list[Money] = []
    for share in allocate(sell.net_amount, qtys[:-1], sell.qty):
        shares.append(min(share, left, key=abs))  # Both negative if the fees exceed the price
        left = Money(left - shares[-1])
    return [*shares, left]


def _close(lot: Lot, qty: Qty, proceeds: Money, sell: Trade) -> tuple[Lot, Closure]:
    """Close `qty` of a lot. The closure that empties it takes all the cost left.

    An earlier one never takes more than that: rounded-up shares can add up to more than the lot
    cost (section 5).
    """
    cost = lot.cost_remaining
    if qty < lot.qty_remaining:
        cost = min(cost, allocate(lot.cost_total, [qty], lot.qty_open)[0])
    after = replace(
        lot,
        qty_remaining=Qty(lot.qty_remaining - qty),
        cost_remaining=Money(lot.cost_remaining - cost),
    )
    pnl, term = Money(proceeds - cost), _term(lot.open_date, sell.trade_date)
    return after, Closure(lot.open_txn_id, sell.txn_id, qty, proceeds, cost, pnl, term)


def _term(opened: date, sold: date) -> Term:
    """Long starts one year after the day following the trade date (section 7)."""
    first = opened + timedelta(days=1)
    if (first.month, first.day) == (2, 29):  # The next year has no Feb 29
        first = date(first.year, 3, 1)
    return "long" if sold >= first.replace(year=first.year + 1) else "short"
