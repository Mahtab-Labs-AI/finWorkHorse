"""What a ticker change does to lots (#263). See fixtures/lots/renames/README.md."""

from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from analytics.lots import TickerChange
from api.lots.stored import build_lots
from tests.golden import test_lots_fifo as fifo
from tests.golden import test_lots_stored as stored

FIXTURES = Path(__file__).parents[2] / "fixtures" / "lots" / "renames"
CASES = [f"T{n:02d}" for n in range(1, 17)]
CHANGE_COLUMNS = "old_security_id,new_security_id,first_day"
EXPECTED_COLUMNS = stored.EXPECTED_COLUMNS | {
    "lots": stored.EXPECTED_COLUMNS["lots"].replace("open_txn_id,", "open_txn_id,security_id,")
}


def read_changes(case: str) -> list[TickerChange]:
    columns = CHANGE_COLUMNS + (",other_company" if case == "T16" else "")
    return [
        TickerChange(old, new, date.fromisoformat(day), frozenset(rows))
        for old, new, day, *rows in (
            row.values() for row in fifo.read_csv(FIXTURES / case / "changes.csv", columns)
        )
    ]


@pytest.mark.parametrize("case", CASES)
def test_ticker_changes_golden(case: str) -> None:
    transactions, changes = stored.read_transactions(case, FIXTURES), read_changes(case)
    for each in (changes, changes[::-1]):  # Their order has no meaning
        stored.compare(build_lots(transactions, each), case, FIXTURES, EXPECTED_COLUMNS)


def test_t16_withholds_the_new_ticker_without_the_users_word() -> None:
    [change] = read_changes("T16")
    unconfirmed = replace(change, other_company=frozenset())
    results = build_lots(stored.read_transactions("T16", FIXTURES), [unconfirmed])
    assert results.lots == []
    flagged = [(flag.txn_id, flag.security_id) for flag in results.flags]
    assert flagged == [("t4", "AAA"), ("t4", "BBB")]
