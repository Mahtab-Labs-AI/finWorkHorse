"""Under which ticker a transaction counts after confirmed ticker changes (#58, ADR-0010 section 6).

A ticker can be reused by another company, so the day decides which one a transaction is about.
"""

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True, slots=True)
class TickerChange:
    """The user confirmed that the old security has the new one's ticker from `first_day` on."""

    old_security_id: str
    new_security_id: str
    first_day: date
    other_company: frozenset[str] = frozenset()
    """Transactions under the old ticker that the user confirmed to be about another company."""

    def __post_init__(self) -> None:
        if self.old_security_id == self.new_security_id:
            raise ValueError("a ticker can't change into itself")


def current_name(changes: Sequence[TickerChange], security_id: str, day: date) -> str:
    """The security that a row of this date counts as today."""
    *_, (name, _, _) = _names(changes, security_id, day)
    return name


def misfits(changes: Sequence[TickerChange], security_id: str, day: date) -> Iterator[TickerChange]:
    """The changes that gave one of the row's names to other shares while the row had it.

    The row was about another company, or the day is wrong, or two securities would become one.
    """
    for name, since, until in _names(changes, security_id, day):
        for each in changes:
            if each.new_security_id == name and since < each.first_day < until:
                yield each


def _names(
    changes: Sequence[TickerChange], security_id: str, day: date
) -> Iterator[tuple[str, date, date]]:
    """Each name of a row, the day since when it has it, and the first day under the next one.

    Each step takes only a later change, so a chain always ends, even if a ticker comes back.
    """
    while later := [
        each for each in changes if each.old_security_id == security_id and each.first_day > day
    ]:
        change = min(later, key=lambda each: each.first_day)
        yield security_id, day, change.first_day
        security_id, day = change.new_security_id, change.first_day
    yield security_id, day, date.max
