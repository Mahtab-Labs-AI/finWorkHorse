"""Which closures count as changed. The golden cases are in tests/golden/test_lots_changes.py."""

from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from analytics.lots import RealizedPnl, pnl_changes
from analytics.money import Money

OLD = RealizedPnl("t1", "t2", date(2025, 2, 3), "AAA", Money(Decimal("5.000000")), "USD", 1)
UNKNOWN = replace(OLD, realized_pnl=None)


@pytest.mark.parametrize("closures", [[], [OLD], [UNKNOWN]], ids=["none", "known", "unknown"])
def test_a_new_version_alone_is_no_change(closures: list[RealizedPnl]) -> None:
    assert pnl_changes(closures, [replace(each, calc_version=2) for each in closures]) == []


def test_an_unknown_pnl_is_not_zero() -> None:
    zero = replace(OLD, realized_pnl=Money(Decimal(0)))
    assert pnl_changes([UNKNOWN], [zero]) == [(UNKNOWN, zero)]


def test_another_closing_date_is_another_closure() -> None:
    """The date decides the tax year."""
    moved = replace(OLD, close_date=date(2024, 12, 31))
    assert pnl_changes([OLD], [moved]) == [(None, moved), (OLD, None)]


@pytest.mark.parametrize("open_txn_id", ["t1", None])
def test_closures_that_cannot_be_told_apart_are_refused(open_txn_id: str | None) -> None:
    same = [replace(OLD, open_txn_id=open_txn_id)] * 2
    for before, after in ((same, []), ([], same)):
        with pytest.raises(ValueError, match="more than one closure"):
            pnl_changes(before, after)
