"""Long and short option lots (#62). See fixtures/lots/options/README.md."""

from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import cast

import pytest

from analytics.lots import Action, Trade, match_fifo
from analytics.money import Money, Qty
from api.lots.stored import build_lots, to_row
from tests.golden import test_lots_fifo as fifo
from tests.golden import test_lots_stored as stored

FIXTURES = Path(__file__).parents[2] / "fixtures" / "lots" / "options"
CASES = ["OP01", "OP07", "OP13", "OP14", "OP16", "OP17"]


def to_trade(row: fifo.Row) -> Trade:
    """Until #290 does this in api/lots/stored.py. An expiry closes at zero."""
    qty, amount = Decimal(row["qty"]), Decimal(row["amount"])
    action = row["type"]
    if action == "option_expiration":
        action = "buy_to_close" if qty > 0 else "sell_to_close"
    return Trade(
        txn_id=row["txn_id"],
        security_id=row["security_id"],
        trade_date=date.fromisoformat(row["trade_date"]),
        seq=int(row["seq"]),
        action=cast(Action, action),
        qty=Qty(abs(qty)),
        net_amount=Money(-amount if qty > 0 else amount),
    )


@pytest.mark.parametrize("case", CASES)
def test_options_golden(case: str) -> None:
    rows = fifo.read_csv(FIXTURES / case / "transactions.csv", stored.OPTION_COLUMNS)
    book = match_fifo(map(to_trade, rows))
    # As in the database: a short lot's quantities and money paid are negative
    negative = {lot.open_txn_id for lot in book.lots if lot.side == "short"}
    negative |= {f"paid {row['txn_id']}" for row in rows if Decimal(row["qty"]) > 0}

    def signed(value: Decimal | None, key: str) -> Decimal:
        assert value is not None
        return -value if key in negative else value

    actual = {
        "lots": [
            [getattr(to_row(lot), each) for each in stored.EXPECTED_COLUMNS["lots"].split(",")]
            for lot in book.lots
        ],
        "closures": [
            [
                *(x.open_txn_id, x.close_txn_id, signed(x.qty, x.open_txn_id)),
                *(x.proceeds, x.cost, x.realized_pnl, x.term),
            ]
            for x in book.closures
        ],
        "flags": [
            [x.txn_id, x.flag, x.qty_unmatched, signed(x.proceeds_unmatched, f"paid {x.txn_id}")]
            for x in book.flags
        ],
    }
    shared = {
        "lots": stored.EXPECTED_COLUMNS["lots"],
        "closures": "open_txn_id,close_txn_id,qty,proceeds,cost,realized_pnl,term",
        "flags": "txn_id,reason,qty_unmatched,proceeds_unmatched",
    }
    for name, expected in stored.read_expected(case, FIXTURES).items():
        columns = shared[name].split(",")
        assert sorted([*map(fifo.as_text, each)] for each in actual[name]) == sorted(
            [row[column] for column in columns] for row in expected
        ), f"{case}: {name} differ"


@pytest.mark.parametrize("case", CASES)
def test_stored_option_rows_are_still_flagged(case: str) -> None:
    """Until #290, nothing of this reaches a saved lot."""
    rows = stored.read_transactions(case, FIXTURES)
    results = build_lots(rows)
    assert (results.lots, results.closures, len(results.flags)) == ([], [], len(rows))
