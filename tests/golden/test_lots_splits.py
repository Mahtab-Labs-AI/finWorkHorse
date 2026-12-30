"""What a split does to open lots, P01-P07 (#247, #248). See fixtures/lots/splits/README.md."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from analytics.lots import Action, Split, Trade, match_fifo
from analytics.money import Money, Qty
from tests.golden import test_lots_fifo as fifo
from tests.golden import test_lots_stored as stored

FIXTURES = Path(__file__).parents[2] / "fixtures" / "lots" / "splits"
CASES = [f"P{n:02d}" for n in range(1, 8)]
NOT_FROM_THE_ENGINE = {"close_date", "premium_carried", "security_id", "row_type"}


def to_event(row: fifo.Row) -> Trade | Split:
    ids = (row["txn_id"], row["security_id"], date.fromisoformat(row["trade_date"]))
    seq, qty, amount = int(row["seq"]), Decimal(row["qty"]), Decimal(row["amount"])
    if row["type"] == "split":
        before = Decimal(row["qty_before"])
        return Split(*ids, seq, Qty(before), Qty(before + qty))
    action: Action = "buy" if row["type"] == "buy" else "sell"
    return Trade(*ids, seq, action, Qty(abs(qty)), Money(abs(amount)))


def as_text(value: object) -> str:
    return "" if value is None else fifo.as_text(value)


@pytest.mark.parametrize("case", CASES)
def test_splits_golden(case: str) -> None:
    rows = fifo.read_csv(FIXTURES / case / "transactions.csv", stored.SPLIT_COLUMNS)
    book = match_fifo(map(to_event, rows))
    for name, columns in stored.EXPECTED_COLUMNS.items():
        shared = [each for each in columns.split(",") if each not in NOT_FROM_THE_ENGINE]
        expected = fifo.read_csv(FIXTURES / case / f"expected.{name}.csv", columns)
        actual = [
            {each: as_text(getattr(item, each.replace("reason", "flag"))) for each in shared}
            for item in getattr(book, name)
        ]
        assert stored.in_order(actual) == stored.in_order(
            [{each: row[each] for each in shared} for row in expected]
        ), f"{case}: {name} differ"


@pytest.mark.parametrize("case", CASES)
def test_stored_splits_golden(case: str) -> None:
    stored.test_stored_golden(case, FIXTURES)
