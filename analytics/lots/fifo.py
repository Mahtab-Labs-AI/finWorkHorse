"""First in, first out: a close takes the oldest open lots of its security (ADR-0010, ADR-0014).

Golden files: fixtures/lots/fifo/, fixtures/lots/splits/ and fixtures/lots/options/. Every amount
is split by `allocate` and every quantity scaled by `scale_qty`, so no rounding happens here.
"""

from collections import defaultdict, deque
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

from analytics.money import Money, Qty, allocate, quantize_money, quantize_qty, scale_qty

Action = Literal["buy", "sell", "buy_to_open", "sell_to_open", "buy_to_close", "sell_to_close"]
Side = Literal["long", "short"]
Term = Literal["short", "long"]

# A close never takes lots of the other side, and never opens one. A plain buy will close short lots
# first (ADR-0014 section 2) from #190 on. Until then, don't mix plain trades with short lots.
OPENS: dict[Action, Side] = {"buy": "long", "buy_to_open": "long", "sell_to_open": "short"}
CLOSES: dict[Action, Side] = {"sell": "long", "sell_to_close": "long", "buy_to_close": "short"}


@dataclass(frozen=True, slots=True)
class Trade:
    """A buy or sell. `action` gives the direction, so `qty` is always positive.

    `net_amount` is the broker's amount after fees: a buy's includes them, a sell's is without them.
    It is negative only for a sale whose fees are higher than its price.
    """

    txn_id: str
    security_id: str
    trade_date: date
    seq: int  # Order within the trade date
    action: Action
    qty: Qty
    net_amount: Money

    def __post_init__(self) -> None:
        if self.action not in OPENS | CLOSES:
            raise ValueError(f"{self.txn_id}: the lot engine can't handle this kind of transaction")
        if self.qty != quantize_qty(self.qty) or self.net_amount != quantize_money(self.net_amount):
            raise ValueError(f"{self.txn_id}: more decimal places than are stored")
        if self.qty <= 0:
            raise ValueError(f"{self.txn_id}: the quantity must be positive")
        if self.action.startswith("buy") and self.net_amount < 0:
            raise ValueError(f"{self.txn_id}: a buy can't have a negative cost")


@dataclass(frozen=True, slots=True)
class Split:
    """The broker's shares before and after a split. It has no ratio, because brokers round."""

    txn_id: str
    security_id: str
    trade_date: date
    seq: int
    qty_before: Qty
    qty_after: Qty

    def __post_init__(self) -> None:
        for qty in (self.qty_before, self.qty_after):
            if qty != quantize_qty(qty) or qty <= 0:
                raise ValueError(f"{self.txn_id}: not a quantity of shares that can be stored")


@dataclass(frozen=True, slots=True)
class Lot:
    """Quantities are positive on both sides. A short lot's cost is its opening proceeds, which are
    negative if the fees were higher than the sale brought in (ADR-0014 section 1).
    """

    open_txn_id: str
    security_id: str
    open_date: date
    qty_open: Qty
    qty_remaining: Qty
    cost_total: Money
    cost_remaining: Money
    side: Side
    basis_status: Literal["known"] = "known"

    @property
    def status(self) -> Literal["open", "closed"]:
        return "open" if self.qty_remaining else "closed"


@dataclass(frozen=True, slots=True)
class Closure:
    """The part of one lot that one trade closed: money received and money paid, on both sides."""

    open_txn_id: str
    close_txn_id: str
    qty: Qty
    proceeds: Money
    cost: Money
    realized_pnl: Money
    term: Term


@dataclass(frozen=True, slots=True)
class LotFlag:
    """A close of more than was open, or a split of other shares than the lots have.

    An oversell never becomes a short lot, nor the other way round. Its unmatched part is in no
    closure and no P&L; the flag keeps it for whoever resolves it. A split has no amounts, and its
    security has only this flag.
    """

    txn_id: str
    qty_unmatched: Qty | None
    proceeds_unmatched: Money | None  # Its share of the net amount, received or paid
    flag: Literal["insufficient_lots", "needs_review"] = "insufficient_lots"


@dataclass(frozen=True, slots=True)
class LotBook:
    lots: list[Lot]
    closures: list[Closure]
    flags: list[LotFlag]


def match_fifo(events: Iterable[Trade | Split]) -> LotBook:
    """Match all trades and splits of one account, in one currency. Their order doesn't matter."""
    # A split takes effect before the market opens, so it comes first on its date (section 6).
    ordered = sorted(events, key=lambda each: (each.trade_date, isinstance(each, Trade), each.seq))
    if len({(event.trade_date, event.seq) for event in ordered}) < len(ordered):
        raise ValueError("two trades or splits have the same date and seq: their order is unknown")
    if len({event.txn_id for event in ordered}) < len(ordered):
        raise ValueError("two trades or splits have the same txn_id")

    by_security: defaultdict[str, list[Trade | Split]] = defaultdict(list)
    for event in ordered:
        by_security[event.security_id].append(event)
    books = [_match(events) for events in by_security.values()]
    return LotBook(
        [lot for book in books for lot in book.lots],
        [closure for book in books for closure in book.closures],
        [flag for book in books for flag in book.flags],
    )


def _match(events: Iterable[Trade | Split]) -> LotBook:
    """Match the trades and splits of one security, in order."""
    lots: dict[str, Lot] = {}
    open_lots: dict[Side, deque[str]] = {"long": deque(), "short": deque()}  # Oldest first
    closures: list[Closure] = []
    flags: list[LotFlag] = []
    for event in events:
        if isinstance(event, Split):
            held = [lots[txn_id] for txn_id in open_lots["long"]]
            # Splits of short lots come with #190
            after = None if open_lots["short"] else _split(held, event)
            if after is None:  # Shares are missing, so earlier closures can be wrong too
                return LotBook([], [], [LotFlag(event.txn_id, None, None, "needs_review")])
            lots |= {lot.open_txn_id: lot for lot in after}
            continue
        if side := OPENS.get(event.action):
            lots[event.txn_id] = _open(event, side)
            open_lots[side].append(event.txn_id)
            continue
        queue = open_lots[CLOSES[event.action]]
        left, matched = event.qty, list[tuple[Lot, Qty]]()
        while left and queue:
            lot = lots[queue[0]]
            qty = min(left, lot.qty_remaining)
            if qty == lot.qty_remaining:
                queue.popleft()
            matched.append((lot, qty))
            left = Qty(left - qty)
        shares = _split_amount(event, [qty for _, qty in matched])
        for (lot, qty), share in zip(matched, shares, strict=True):
            lots[lot.open_txn_id], closure = _close(lot, qty, share, event)
            closures.append(closure)
        if left:
            unmatched = event.net_amount - sum(shares)
            flags.append(LotFlag(event.txn_id, left, Money(unmatched)))
    return LotBook(list(lots.values()), closures, flags)


def _split(lots: Sequence[Lot], split: Split) -> list[Lot] | None:
    """The open lots after a split (section 5), or None if it doesn't fit them.

    Only quantities change. The last lot takes what is left, so that the lots add up to the broker's
    quantity. Shares sold earlier are scaled too: a lot never has more left than it opened with.
    """
    before, left = split.qty_before, split.qty_after
    if sum((lot.qty_remaining for lot in lots), Decimal(0)) != before:
        return None
    result: list[Lot] = []
    for number, lot in enumerate(lots, 1):
        last = number == len(lots)
        qty = left if last else scale_qty(lot.qty_remaining, split.qty_after, before)
        if qty <= 0:
            return None
        left = Qty(left - qty)
        sold = scale_qty(Qty(lot.qty_open - lot.qty_remaining), split.qty_after, before)
        result.append(replace(lot, qty_open=Qty(qty + sold), qty_remaining=qty))
    return result


def _open(trade: Trade, side: Side) -> Lot:
    ids, qty, amount = (trade.txn_id, trade.security_id), trade.qty, trade.net_amount
    return Lot(*ids, trade.trade_date, qty, qty, amount, amount, side)


def _split_amount(trade: Trade, qtys: Sequence[Qty]) -> list[Money]:
    """Each lot's share of the net amount (section 5); the last lot takes what is left.

    Only the matched part of a close is shared out. No lot takes more than is left, because
    rounded-up shares can add up to more than the whole.
    """
    if not qtys:
        return []
    [left] = allocate(trade.net_amount, [Qty(sum(qtys, Decimal(0)))], trade.qty)
    shares: list[Money] = []
    for share in allocate(trade.net_amount, qtys[:-1], trade.qty):
        shares.append(min(share, left, key=abs))  # Both negative if the fees exceed the price
        left = Money(left - shares[-1])
    return [*shares, left]


def _close(lot: Lot, qty: Qty, amount: Money, trade: Trade) -> tuple[Lot, Closure]:
    """Close `qty` of a lot. The closure that empties it takes all that is left of its cost, or of
    its opening proceeds for a short lot.

    An earlier one never takes more than that: rounded-up shares can add up to more than the whole
    (section 5). Sizes are compared, because opening proceeds can be negative.
    """
    opening = lot.cost_remaining
    if qty < lot.qty_remaining:
        opening = min(opening, allocate(lot.cost_total, [qty], lot.qty_open)[0], key=abs)
    after = replace(
        lot,
        qty_remaining=Qty(lot.qty_remaining - qty),
        cost_remaining=Money(lot.cost_remaining - opening),
    )
    proceeds, cost, term = amount, opening, _term(lot.open_date, trade.trade_date)
    if lot.side == "short":  # Always short term, however long it was open (ADR-0014)
        proceeds, cost, term = opening, amount, "short"
    pnl = Money(proceeds - cost)
    return after, Closure(lot.open_txn_id, trade.txn_id, qty, proceeds, cost, pnl, term)


def _term(opened: date, sold: date) -> Term:
    """Long starts one year after the day following the trade date (section 7)."""
    first = opened + timedelta(days=1)
    if (first.month, first.day) == (2, 29):  # The next year has no Feb 29
        first = date(first.year, 3, 1)
    return "long" if sold >= first.replace(year=first.year + 1) else "short"
