"""Our open lots against Schwab's holdings (docs/plans/186-schwab-holdings.md).

What can't be proven is unexplained. Facts from our own transactions never change a count.
"""

from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from api.importers.reader import CENT
from api.lots.stored import LotRow
from tools.schwab_check.files import Holding, PositionsFile
from tools.schwab_check.ours import OurSide, ticker

Count = Literal["matched", "explained", "not compared", "unexplained"]
COUNTS: tuple[Count, ...] = ("matched", "explained", "not compared", "unexplained")
ZERO = Decimal(0)
UNREAD = "a line that can't be read"
OVERSOLD = "sold more than the files bought"
LOSS = "a sale at a loss with another purchase within 30 days"


@dataclass(frozen=True, slots=True)
class Compared:
    """One security, or one line of Schwab's that can't be read."""

    symbol: str
    schwab_lines: tuple[int, ...]
    our_lines: int  # 1 if our side has the security
    count: Count
    kind: str
    our_qty: Decimal | None = None
    schwab_qty: Decimal | None = None
    our_cost: Decimal | None = None
    schwab_cost: Decimal | None = None
    facts: tuple[str, ...] = ()


def compare_holdings(side: OurSide, positions: PositionsFile) -> list[Compared]:
    held: dict[str, list[LotRow]] = defaultdict(list)
    for lot in side.lots.lots:
        if lot.qty_remaining:
            held[lot.security_id].append(lot)
    schwab: dict[str, list[Holding]] = defaultdict(list)
    for line in positions.holdings:
        schwab[_ticker(line.symbol) or line.symbol].append(line)
    unread: dict[str, list[int]] = defaultdict(list)
    for each in positions.unread:
        unread[_ticker(positions.unread_symbols.get(each.number, "")) or ""].append(each.number)
    nameless, short = unread.pop("", []), _short(side)
    reasons: dict[str, list[str]] = defaultdict(list)
    for cause in side.left_out:
        if cause.reason not in reasons[cause.symbol]:
            reasons[cause.symbol].append(cause.reason)
    facts = _facts(side)
    found = []
    for symbol in sorted({*held, *short, *reasons, *schwab, *unread}):
        lots, lines = held.get(symbol, []), schwab.get(symbol, [])
        ours = bool(lots) or symbol in short
        costs = [line.cost for line in lines if line.cost is not None]
        cost = sum(costs, ZERO) if lines and len(costs) == len(lines) else None
        qty = sum((line.qty for line in lines), ZERO) if lines else None
        our_qty = sum((lot.qty_remaining for lot in lots), ZERO)
        our_cost = sum((lot.cost_remaining for lot in lots), ZERO)
        count: Count
        if symbol in reasons:
            count, kind = "not compared", "left out: " + "; ".join(reasons[symbol])
        elif symbol in unread:
            count, kind = "not compared", UNREAD
        elif lines and _ticker(symbol) is None:
            count, kind = "not compared", "not a ticker"
        elif len(lines) > 1 and positions.account is None:  # It could be of several accounts
            count, kind = "not compared", "twice in a file without a title line"
        elif not qty and not ours:
            count, kind = "not compared", "no shares on either side"
        elif not lines or (not qty and not lots):
            count, kind = "unexplained", "only on our side"
        elif not ours:
            count, kind = "unexplained", "only at Schwab"
        elif our_qty != qty:
            count, kind = "unexplained", "quantity"
        elif cost is None:
            count, kind = "not compared", "no cost at Schwab"
        elif abs(_cents(our_cost) - cost) <= CENT:
            count, kind = "matched", ""
        elif _with_rounded_sales(side, lots) == cost:
            count, kind = "explained", "rounding of earlier sales"
        else:
            count, kind = "unexplained", "cost"
        found.append(
            Compared(
                symbol=symbol,
                schwab_lines=(*(line.line for line in lines), *unread.get(symbol, [])),
                our_lines=int(ours or symbol in reasons),
                count=count,
                kind=kind,
                our_qty=our_qty if ours else None,
                schwab_qty=qty,
                our_cost=our_cost if ours else None,
                schwab_cost=cost,
                facts=tuple(facts[symbol]) if ours else (),
            )
        )
    return found + [Compared("", (number,), 0, "not compared", UNREAD) for number in nameless]


def _ticker(symbol: str) -> str | None:
    """BRK.B for both BRK/B and BRK.B: Schwab may write a class share either way."""
    return ticker(symbol.replace(".", "/"))


def _cents(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def _with_rounded_sales(side: OurSide, lots: Sequence[LotRow]) -> Decimal:
    """What is left of the lots if the cost of each earlier sale is rounded to cents."""
    opened = {lot.open_txn_id for lot in lots}
    sold = (_cents(each.cost) for each in side.lots.closures if each.open_txn_id in opened)
    return sum((lot.cost_total for lot in lots), ZERO) - sum(sold, ZERO)


def _short(side: OurSide) -> dict[str, Decimal]:
    """The shares of each security that were sold without a purchase in the files."""
    short: dict[str, Decimal] = defaultdict(Decimal)
    for flag in side.lots.flags:
        if flag.security_id and flag.qty_unmatched:
            short[flag.security_id] += flag.qty_unmatched
    return short


def _facts(side: OurSide) -> dict[str, list[str]]:
    """What our own transactions show. It may help a person, but it proves nothing."""
    facts = defaultdict(list, {symbol: [OVERSOLD] for symbol in _short(side)})
    bought = defaultdict(list)
    for txn_id, row in side.transactions.items():
        if row.item.type == "buy" and row.item.symbol:
            bought[row.item.symbol].append((txn_id, row.item.trade_date))
    for sale in side.lots.closures:
        symbol = side.transactions[sale.open_txn_id].item.symbol or ""
        if sale.realized_pnl < 0 and LOSS not in facts[symbol]:
            days = (day for txn_id, day in bought[symbol] if txn_id != sale.open_txn_id)
            if any(abs(day - sale.close_date) <= timedelta(30) for day in days):
                facts[symbol].append(LOSS)
    return facts


def adds_up(side: OurSide, positions: PositionsFile, found: Sequence[Compared]) -> bool:
    """Whether every line of both sides is counted exactly once.

    Our side is counted again from the transactions, without the lots.
    """
    lines = [line.line for line in positions.holdings] + [line.number for line in positions.unread]
    if sorted(line for each in found for line in each.schwab_lines) != sorted(lines):
        return False
    ours = Counter(each.symbol for each in found for _ in range(each.our_lines))
    quantities = {each.symbol: each.our_qty or ZERO for each in found if each.our_lines}
    left_out = {each.symbol for each in side.left_out}
    expected, short = Counter(left_out), _short(side)
    traded: dict[str, Decimal] = defaultdict(Decimal)
    for row in side.transactions.values():
        if row.item.symbol and row.item.qty and row.item.symbol not in left_out:
            traded[row.item.symbol] += row.item.qty
    for symbol, qty in traded.items():
        left = qty + short.get(symbol, ZERO)
        if left != quantities.get(symbol, ZERO):
            return False
        if left or symbol in short:
            expected[symbol] += 1
    return ours == expected
