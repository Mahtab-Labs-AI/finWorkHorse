"""What changed rules do to realized P&L, C01-C05 (#241). See fixtures/lots/changes/README.md."""

from pathlib import Path

import pytest

from analytics.lots import RealizedPnl, pnl_changes
from api.lots.stored import LotRows, build_lots
from tests.golden import test_lots_fifo as fifo
from tests.golden import test_lots_stored as stored
from tests.golden.changed_rules import CASES

FIXTURES = Path(__file__).parents[2] / "fixtures" / "lots" / "changes"
LOG_COLUMNS = "open_txn_id,close_txn_id,close_date,security_id,before,after"


def read_log(case: str) -> list[fifo.Row]:
    return fifo.read_csv(FIXTURES / case / "expected.log.csv", LOG_COLUMNS)


def realized(rows: LotRows, version: int) -> list[RealizedPnl]:
    securities = {lot.open_txn_id: lot.security_id for lot in rows.lots}
    return [
        RealizedPnl(
            open_txn_id=closure.open_txn_id,
            close_txn_id=closure.close_txn_id,
            close_date=closure.close_date,
            security_id=securities[closure.open_txn_id],
            realized_pnl=closure.realized_pnl,
            currency="USD",
            calc_version=version,
        )
        for closure in rows.closures
    ]


def amount(closure: RealizedPnl | None) -> str:
    if closure is None:
        return "none"
    return "unknown" if closure.realized_pnl is None else fifo.as_text(closure.realized_pnl)


@pytest.mark.parametrize("case", CASES)
def test_changes_golden(case: str) -> None:
    transactions = stored.read_transactions(case, FIXTURES)
    old, new = build_lots(transactions), CASES[case](transactions)
    actual = []
    for before, after in pnl_changes(realized(old, 1), realized(new, 2)):
        closure = before or after
        assert closure is not None
        keys = {name: str(getattr(closure, name)) for name in LOG_COLUMNS.split(",")[:4]}
        actual.append(keys | {"before": amount(before), "after": amount(after)})
    assert actual == read_log(case)
