"""Made-up lot rules, to test what is logged when rules change (#241). The real ones stay as is."""

from collections.abc import Callable, Iterable
from dataclasses import replace
from typing import Any, cast

from api.lots.stored import LotRows, StoredTransaction, build_lots

type Rule = Callable[[Iterable[StoredTransaction]], LotRows]


def last_first(transactions: Iterable[StoredTransaction]) -> LotRows:
    """Trades of one date happened in the opposite order."""
    return build_lots(replace(row, seq=-row.seq) for row in transactions)


def ignore_splits(transactions: Iterable[StoredTransaction]) -> LotRows:
    """A split changes nothing, so it no longer withholds its security."""
    return build_lots(row for row in transactions if row.type != "split")


def withhold_splits(transactions: Iterable[StoredTransaction]) -> LotRows:
    """A split withholds its security, as it did in version 1 of the real rules."""
    return build_lots(replace(row, qty_before=None) for row in transactions)


def free_is_unknown(transactions: Iterable[StoredTransaction]) -> LotRows:
    """Shares bought for nothing have an unknown basis, so their closures have no P&L."""
    rows = build_lots(transactions)
    free = {lot.open_txn_id for lot in rows.lots if not lot.cost_total}
    # The engine's types have no unknown basis until #62; the tables do.
    unknown, no_amount = cast(Any, "unknown"), cast(Any, None)
    lots = [replace(x, basis_status=unknown) if x.open_txn_id in free else x for x in rows.lots]
    closures = [
        replace(x, realized_pnl=no_amount) if x.open_txn_id in free else x for x in rows.closures
    ]
    return LotRows(lots, closures, rows.flags)


def withhold_options(transactions: Iterable[StoredTransaction]) -> LotRows:
    """Every option row withholds its contract, as in version 3 of the real rules."""
    return build_lots(replace(row, underlying_type=None) for row in transactions)


CASES: dict[str, Rule] = {
    "C01": last_first,
    "C02": last_first,
    "C03": ignore_splits,
    "C04": free_is_unknown,
    "C05": withhold_splits,
    "C06": withhold_options,
}
