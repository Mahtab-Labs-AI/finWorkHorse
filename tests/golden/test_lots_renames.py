"""What a ticker change does to lots (#263). See fixtures/lots/renames/README.md."""

from datetime import date
from pathlib import Path

import pytest

from analytics.lots import TickerChange
from api.lots.stored import build_lots
from tests.golden import test_lots_fifo as fifo
from tests.golden import test_lots_stored as stored

FIXTURES = Path(__file__).parents[2] / "fixtures" / "lots" / "renames"
CASES = [f"T{n:02d}" for n in (*range(1, 9), 10, 13)]
CHANGE_COLUMNS = "old_security_id,new_security_id,first_day"
EXPECTED_COLUMNS = stored.EXPECTED_COLUMNS | {
    "lots": stored.EXPECTED_COLUMNS["lots"].replace("open_txn_id,", "open_txn_id,security_id,")
}


def read_changes(case: str) -> list[TickerChange]:
    rows = fifo.read_csv(FIXTURES / case / "changes.csv", CHANGE_COLUMNS)
    return [
        TickerChange(old, new, date.fromisoformat(day))
        for old, new, day in (row.values() for row in rows)
    ]


@pytest.mark.parametrize("case", CASES)
def test_ticker_changes_golden(case: str) -> None:
    transactions, changes = stored.read_transactions(case, FIXTURES), read_changes(case)
    for each in (changes, changes[::-1]):  # Their order has no meaning
        stored.compare(build_lots(transactions, each), case, FIXTURES, EXPECTED_COLUMNS)
