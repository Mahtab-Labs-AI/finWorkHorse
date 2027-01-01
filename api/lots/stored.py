"""Stored transactions to engine trades and splits, and the engine's results to rows to save (#196).

The only place that converts signs (ADR-0014 section 1). A stored buy has a negative amount and a
stored sale a negative quantity; the engine takes an action and positive quantities. A short lot is
stored with negative numbers. Options open them; shares don't until #190.

Golden files: fixtures/lots/stored/, options/, splits/ and renames/.
"""

from collections import defaultdict, deque
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Literal, cast

from analytics.lots import (
    Action,
    Lot,
    LotBook,
    Side,
    Split,
    Term,
    TickerChange,
    Trade,
    current_name,
    match_fifo,
    misfits,
)
from analytics.money import Money, Qty, quantize_money
from api.schemas.activity import TransactionType

SHARES = {"stock", "etf", "fund"}
CASH = {"dividend", "interest", "fee", "deposit", "withdrawal"}
TRANSFERS = {"transfer_in", "transfer_out"}
DELIVERIES = {"option_assignment", "option_exercise"}
BUYING = {("option_assignment", "P"), ("option_exercise", "C")}  # The other two sell shares
SHORT = {"sell_to_open", "buy_to_close"}
TRADES = {"buy", "sell", "buy_to_open", "sell_to_close", *SHORT}
OPTION_TRADES = TRADES - {"buy", "sell"}
OPTIONS = OPTION_TRADES | {"option_expiration"}
ADJUSTING = {"split", "reorganization"}  # The exchange can change the options on the stock too
UNDERLYINGS = SHARES | {"index"}
OPENING = {"buy_to_open", "sell_to_open", "transfer_in"}
ZERO = Decimal(0)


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
    option_right: str | None = None  # Only for an option: C or P
    underlying_type: str | None = None  # Only for an option: the asset type of its underlying
    expiry: date | None = None  # Only for an option


@dataclass(frozen=True, slots=True)
class LotRow:
    """A row of `lots`: quantities and costs are negative for a short lot."""

    open_txn_id: str
    security_id: str
    open_date: date
    qty_open: Qty
    qty_remaining: Qty
    cost_total: Money
    cost_remaining: Money
    basis_status: Literal["known"]
    status: Literal["open", "closed"]


@dataclass(frozen=True, slots=True)
class ClosureRow:
    """A row of `lot_closures`: only the quantity is signed like its lot."""

    open_txn_id: str
    close_txn_id: str
    close_date: date
    qty: Qty
    proceeds: Money
    cost: Money
    premium_carried: Money
    realized_pnl: Money
    term: Term | None  # Null for an option on an index (ADR-0014 section 5)


@dataclass(frozen=True, slots=True)
class FlagRow:
    """Why lots are missing or incomplete. The amounts are null unless it is an oversell."""

    txn_id: str
    security_id: str | None
    reason: Literal[
        "insufficient_lots",
        "unsupported_type",
        "unsupported_asset",
        "needs_review",
        "ticker_change",
        "unclear_term",
    ]
    row_type: TransactionType
    qty_unmatched: Qty | None = None
    proceeds_unmatched: Money | None = None


@dataclass(frozen=True, slots=True)
class LotRows:
    lots: list[LotRow]
    closures: list[ClosureRow]
    flags: list[FlagRow]


type Unfit = tuple[StoredTransaction, str, TickerChange]


def build_lots(
    transactions: Iterable[StoredTransaction], changes: Sequence[TickerChange] = ()
) -> LotRows:
    """Build the lots of one account from all its transactions, in any order.

    A security with a row that can't be used gets flags only: its lots could look right and be
    wrong. A flag without a security warns about the account and withholds nothing. Neither do
    `insufficient_lots` and `unclear_term`.

    `changes` are the ticker changes that the user confirmed, in any order. The lots, closures and
    flags of a changed security are under its last ticker.
    """
    transactions = list(transactions)
    if len({(row.trade_date, row.seq) for row in transactions}) < len(transactions):
        raise ValueError("two transactions of the account have the same date and seq")
    rows = {row.txn_id: _renamed(row, changes) for row in transactions}
    renamed = {id for each in changes for id in (each.old_security_id, each.new_security_id)}
    unknown = {row.security_id for row in rows.values() if row.type == "other"}
    flags = [flag for row in rows.values() for flag in _unusable(row, renamed, unknown)]
    flags += dict.fromkeys(
        FlagRow(row.txn_id, ticker, "ticker_change", row.type)
        for row, ticker, _ in unfit(transactions, changes)
    )
    withheld = {flag.security_id for flag in flags}
    trades = _in_order(row for row in rows.values() if row.type in ("buy", "sell"))
    # The engine puts splits first on their date. They have no say in the order of the trades.
    splits = sorted((row for row in rows.values() if row.type == "split"), key=lambda row: row.seq)
    # Options have an order of their own: one without a time must not undo that of the shares. They
    # expire after the last trade of their date.
    options = _in_order(row for row in rows.values() if row.type in OPTION_TRADES)
    expired = [row for row in rows.values() if row.type == "option_expiration"]
    options += sorted(expired, key=lambda row: row.seq)
    ordered = [row for row in [*splits, *trades, *options] if row.security_id not in withheld]
    adjusted = _adjusted(options, rows, withheld)
    flags += adjusted
    withheld = {flag.security_id for flag in adjusted}
    book = _match(row for row in ordered if row.security_id not in withheld)
    sides = {lot.open_txn_id: lot.side for lot in book.lots}
    closures = [
        ClosureRow(
            open_txn_id=closure.open_txn_id,
            close_txn_id=closure.close_txn_id,
            close_date=rows[closure.close_txn_id].trade_date,
            qty=Qty(_signed(closure.qty, sides[closure.open_txn_id])),
            proceeds=closure.proceeds,
            cost=closure.cost,
            premium_carried=quantize_money(Decimal(0)),  # Only an assignment or exercise has one
            realized_pnl=closure.realized_pnl,
            term=None if rows[closure.close_txn_id].underlying_type == "index" else closure.term,
        )
        for closure in book.closures
    ]
    unclear = dict.fromkeys(rows[each.close_txn_id] for each in closures if each.term is None)
    flags += [FlagRow(x.txn_id, x.security_id, "unclear_term", x.type) for x in unclear]
    for flag in book.flags:
        row = rows[flag.txn_id]
        amount = flag.proceeds_unmatched
        if amount is not None and _action(row) == "buy_to_close":
            amount = Money(-amount)  # Money paid
        amounts = (flag.qty_unmatched, amount)
        flags.append(FlagRow(row.txn_id, row.security_id, flag.flag, row.type, *amounts))
    return LotRows([to_row(lot) for lot in book.lots], closures, flags)


def _match(rows: Iterable[StoredTransaction]) -> LotBook:
    return match_fifo(_to_event(row, number) for number, row in enumerate(rows, 1))


def _adjusted(
    options: Sequence[StoredTransaction],
    rows: Mapping[str, StoredTransaction],
    withheld: Collection[str | None],
) -> list[FlagRow]:
    """A flag for each contract that a split or reorganization of its stock makes unclear.

    The exchange changes a contract that was open, and our rows don't show how. At a split it keeps
    its right and expiry, so it can have become any contract with the same ones that is traded from
    that day on. At a reorganization nothing is sure, also not for the options on another stock
    that has such a row. Both come before the market opens: a contract closed on that day was still
    open. `options` are the trades and expiries in order, also `withheld` ones.
    """
    events = [
        row
        for row in rows.values()
        if row.type in ADJUSTING and row.asset_type in SHARES and row.security_id is not None
    ]
    if not events:
        return []
    affected = {row.security_id for row in events}
    option_rows = [
        row
        for row in rows.values()
        if row.underlying_id in affected and row.type not in OPTIONS and not _is_cash(row)
    ]
    option_rows.extend(row for row in options if row.underlying_id in affected)
    # On one date a transfer in comes last, so that in doubt a contract was open
    option_rows.sort(key=lambda row: (row.trade_date, row.type == "transfer_in"))
    by_underlying = defaultdict[str | None, list[StoredTransaction]](list)
    for row in option_rows:
        by_underlying[row.underlying_id].append(row)

    found = dict[FlagRow, None]()
    for event in events:
        day = event.trade_date
        contracts = defaultdict[str | None, list[StoredTransaction]](list)
        for row in by_underlying[event.security_id]:
            if row.expiry is None or row.expiry >= day:
                contracts[row.security_id].append(row)  # Else it was gone, even if booked later
        was_open = {x for x, own in contracts.items() if _was_open(own, day)}
        kept = {(contracts[name][0].option_right, contracts[name][0].expiry) for name in was_open}
        for name, own in contracts.items():
            same = event.type == "reorganization" or (own[0].option_right, own[0].expiry) in kept
            unclear = name in was_open or (same and own[-1].trade_date >= day)
            if unclear and name not in withheld:
                found[FlagRow(event.txn_id, name, "needs_review", event.type)] = None
    return list(found)


def _was_open(rows: Sequence[StoredTransaction], day: date) -> bool:
    """Whether the contract with these rows was open when that day began."""
    before = [row for row in rows if row.trade_date < day]
    if len(before) < len(rows) and rows[len(before)].type not in OPENING:
        return True  # If nothing was left, it was bought before our rows start
    if any(row.type not in OPTIONS or _bad_expiry(row) for row in before):
        return True  # The engine can't take it, so nobody knows
    return any(lot.qty_remaining for lot in _match(before).lots)


def _bad_expiry(row: StoredTransaction) -> bool:
    return row.type == "option_expiration" and (not row.qty or bool(row.amount))


def to_row(lot: Lot) -> LotRow:
    return LotRow(
        open_txn_id=lot.open_txn_id,
        security_id=lot.security_id,
        open_date=lot.open_date,
        qty_open=Qty(_signed(lot.qty_open, lot.side)),
        qty_remaining=Qty(_signed(lot.qty_remaining, lot.side)),
        cost_total=Money(_signed(lot.cost_total, lot.side)),
        cost_remaining=Money(_signed(lot.cost_remaining, lot.side)),
        basis_status=lot.basis_status,
        status=lot.status,
    )


def _signed(value: Decimal, side: Side) -> Decimal:
    """The stored form of a lot's number. Nothing else may change its sign (ADR-0014 section 1)."""
    return -value if side == "short" else value


def _renamed(row: StoredTransaction, changes: Sequence[TickerChange]) -> StoredTransaction:
    def name(security_id: str | None) -> str | None:
        return security_id and current_name(changes, security_id, row.trade_date)

    return replace(row, security_id=name(row.security_id), underlying_id=name(row.underlying_id))


def unfit(
    transactions: Sequence[StoredTransaction], changes: Sequence[TickerChange]
) -> list[Unfit]:
    """Each row that doesn't fit a change, with the ticker that gets no lots because of it."""
    return [*_too_early(transactions, changes), *_left_behind(transactions, changes)]


def _too_early(
    transactions: Iterable[StoredTransaction], changes: Sequence[TickerChange]
) -> Iterable[Unfit]:
    """The rows under a ticker that later became the new name of other shares."""
    for side in ("old_security_id", "new_security_id"):
        if len({(getattr(each, side), each.first_day) for each in changes}) < len(changes):
            raise ValueError("two ticker changes name the same security on the same day")
    for row in transactions:
        if row.security_id is None or _is_cash(row):
            continue
        for ticker in (row.security_id, row.underlying_id if row.type in DELIVERIES else None):
            if ticker:
                for change in misfits(changes, ticker, row.trade_date):
                    yield row, current_name(changes, ticker, row.trade_date), change


def _left_behind(
    transactions: Sequence[StoredTransaction], changes: Sequence[TickerChange]
) -> Iterable[Unfit]:
    """A split or another action under an old ticker that may be about the shares that moved.

    It is about another company only if the shares under that ticker at the time fit: exactly the
    broker's number before a split. Another action needs any at all, and as many as it takes away.
    A transfer in needs none, like a purchase. An option needs its own purchase or sale of shares
    under that ticker on the same day. The user can also confirm that a row is about another
    company, for one change at a time.
    """
    # An action takes effect before the market opens, so it comes before the trades of its day.
    trades = _in_order(row for row in transactions if row.type in ("buy", "sell"))
    # They get no lots, and must not change the order of those that do
    trades += _in_order(row for row in transactions if row.type in TRADES - {"buy", "sell"})
    actions = [row for row in transactions if row.type not in TRADES]
    actions.sort(key=lambda row: (row.type != "split", row.seq))
    booked = {(row.trade_date, row.security_id, row.type) for row in trades}
    held: defaultdict[str | None, Decimal] = defaultdict(Decimal)  # By the ticker of the time
    past: list[TickerChange] = []
    days = deque(sorted({change.first_day for change in changes}))
    for row in sorted([*actions, *trades], key=lambda row: row.trade_date):
        while days and days[0] <= row.trade_date:
            day = days.popleft()
            today = [change for change in changes if change.first_day == day]
            past += today
            # All leave before any arrive: on one day, B can become C and A become B
            for change, qty in [(each, held.pop(each.old_security_id, ZERO)) for each in today]:
                held[change.new_security_id] += qty
        # An assignment has the quantity of the option, and its stock is what must fit
        ticker = (row.type in DELIVERIES and row.underlying_id) or row.security_id
        before = held[ticker]
        after = before if row.type in DELIVERIES | SHORT else before + (row.qty or ZERO)
        held[ticker] = max(after, ZERO)
        if row.type == "split":
            fitting = before == row.qty_before
        elif row.type in DELIVERIES:
            bought, sold = ((row.trade_date, ticker, side) in booked for side in ("buy", "sell"))
            if (row.type, row.option_right) in BUYING:
                fitting = bought
            else:  # If it doesn't say whether it is a call or a put, either will do
                fitting = before > 0 and (sold or (bought and row.option_right is None))
        else:
            fitting = (before > 0 and after >= 0) or (row.type == "transfer_in" and after > before)
        if fitting or row.type in TRADES or _is_cash(row) or ticker is None:
            continue
        own = current_name(changes, ticker, row.trade_date)
        for change in past:
            name = current_name(changes, change.new_security_id, change.first_day)
            if row.txn_id in change.other_company:
                continue
            if change.old_security_id == ticker and name != own:  # A ticker can come back
                yield row, name, change


def _is_cash(row: StoredTransaction) -> bool:
    """Whether the row moves no shares and changes no cost."""
    kind = row.type in CASH or (row.type in TRANSFERS and row.security_id is None)
    return kind and not row.qty


def _unusable(
    row: StoredTransaction, renamed: Collection[str], unknown: Collection[str | None]
) -> list[FlagRow]:
    """The flags of a row that the engine can't take and that could change a position.

    `renamed` are the tickers of all ticker changes. `unknown` are those with an `other` row, which
    can be an assignment of any option on that stock (#50).
    """
    if row.type in ("buy", "sell"):
        if row.asset_type in SHARES and row.accrued_interest is None:
            return []
        return [FlagRow(row.txn_id, row.security_id, "unsupported_asset", row.type)]
    if row.type == "split" and row.asset_type in SHARES:
        if row.qty is None or row.qty_before is None or row.amount:  # Money has no place in a split
            return [FlagRow(row.txn_id, row.security_id, "needs_review", row.type)]
        if row.qty_before > 0:  # Below zero is a short position, which has no lots until #190
            return []
    if row.asset_type == "option" and row.type in OPTIONS:
        if row.underlying_id in renamed:  # Its later rows can name another contract (ADR-0015)
            return [FlagRow(row.txn_id, row.security_id, "ticker_change", row.type)]
        if row.underlying_type in UNDERLYINGS and row.underlying_id not in unknown:
            if _bad_expiry(row):
                return [FlagRow(row.txn_id, row.security_id, "needs_review", row.type)]
            if row.accrued_interest is None:
                return []
    if _is_cash(row):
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
    action = _action(row)
    buy = action.startswith("buy")
    return Trade(
        txn_id=row.txn_id,
        security_id=row.security_id,
        trade_date=row.trade_date,
        seq=number,
        action=action,
        qty=Qty(row.qty if buy else -row.qty),
        net_amount=Money(-row.amount if buy else row.amount),
    )


def _action(row: StoredTransaction) -> Action:
    if row.type == "option_expiration":  # Closes at zero, on the side that its sign says
        return "buy_to_close" if row.qty and row.qty > 0 else "sell_to_close"
    return cast(Action, row.type)
