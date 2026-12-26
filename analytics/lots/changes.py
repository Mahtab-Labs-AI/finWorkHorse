"""Realized P&L that differs between two versions of the lot rules (ADR-0010 section 8).

Golden files: fixtures/lots/changes/.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date

from analytics.money import Money


@dataclass(frozen=True, slots=True)
class RealizedPnl:
    """What the log says about one closure. A P&L of None is unknown, never zero."""

    open_txn_id: str | None  # None for a lot seeded from a positions snapshot
    close_txn_id: str
    close_date: date
    security_id: str
    realized_pnl: Money | None
    currency: str
    calc_version: int


# Before and after. None: there was no such closure.
type Change = tuple[RealizedPnl | None, RealizedPnl | None]


def pnl_changes(before: Iterable[RealizedPnl], after: Iterable[RealizedPnl]) -> list[Change]:
    """The closures of one account whose stored realized P&L differs, by any amount, in date order.

    A closure is found by its opening and closing transactions and its closing date, because its id
    changes at every rebuild.
    """
    old, new = _by_key(before), _by_key(after)
    pairs = [(old.get(key), new.get(key)) for key in sorted(old.keys() | new.keys())]
    return [(was, now) for was, now in pairs if not _same(was, now)]


def _by_key(closures: Iterable[RealizedPnl]) -> dict[tuple[date, str, str], RealizedPnl]:
    found: dict[tuple[date, str, str], RealizedPnl] = {}
    for closure in closures:
        key = (closure.close_date, closure.close_txn_id, closure.open_txn_id or "")
        if key in found:  # Only lots without an opening transaction can do this. Never guess
            raise ValueError("more than one closure has the same transactions and date")
        found[key] = closure
    return found


def _same(was: RealizedPnl | None, now: RealizedPnl | None) -> bool:
    return was is not None and now is not None and was.realized_pnl == now.realized_pnl
