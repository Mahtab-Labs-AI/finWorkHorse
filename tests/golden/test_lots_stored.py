"""Stored transactions to lots, closures and flags, L01-L05 (#196).

Conventions: fixtures/lots/stored/README.md.
"""

from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import cast

import pytest

from api.lots.stored import LotRows, StoredTransaction, build_lots
from api.schemas.activity import TransactionType
from tests.golden import test_lots_fifo as fifo

FIXTURES = Path(__file__).parents[2] / "fixtures" / "lots" / "stored"
CASES = [f"L{n:02d}" for n in range(1, 6)]
TRANSACTION_COLUMNS = (
    "txn_id,trade_date,executed_at,seq,type,security_id,asset_type,underlying_id,qty,amount,"
    "accrued_interest"
)
SPLIT_COLUMNS = TRANSACTION_COLUMNS + ",qty_before"
OPTION_COLUMNS = TRANSACTION_COLUMNS + ",option_right"
ALL_COLUMNS = OPTION_COLUMNS + ",underlying_type,expiry,qty_before"
EXPECTED_COLUMNS = {
    "lots": fifo.EXPECTED_COLUMNS["lots"],
    "closures": "open_txn_id,close_txn_id,close_date,qty,proceeds,cost,premium_carried,"
    "realized_pnl,term",
    "flags": "txn_id,security_id,reason,row_type,qty_unmatched,proceeds_unmatched",
}


def read_transactions(case: str, folder: Path = FIXTURES) -> list[StoredTransaction]:
    path = folder / case / "transactions.csv"
    header = path.read_text().partition("\n")[0]
    columns = (
        header if header in (SPLIT_COLUMNS, OPTION_COLUMNS, ALL_COLUMNS) else TRANSACTION_COLUMNS
    )
    return [
        StoredTransaction(
            txn_id=row["txn_id"],
            trade_date=date.fromisoformat(row["trade_date"]),
            executed_at=datetime.fromisoformat(at) if (at := row["executed_at"]) else None,
            seq=int(row["seq"]),
            type=cast(TransactionType, row["type"]),
            security_id=row["security_id"] or None,
            asset_type=row["asset_type"] or None,
            underlying_id=row["underlying_id"] or None,
            qty=Decimal(row["qty"]) if row["qty"] else None,
            qty_before=Decimal(before) if (before := row.get("qty_before")) else None,
            amount=Decimal(row["amount"]),
            accrued_interest=Decimal(due) if (due := row["accrued_interest"]) else None,
            option_right=row.get("option_right") or None,
            underlying_type=row.get("underlying_type")
            or ("stock" if row["underlying_id"] else None),
            expiry=date.fromisoformat(expiry) if (expiry := row.get("expiry")) else None,
        )
        for row in fifo.read_csv(path, columns)
    ]


def read_expected(
    case: str, folder: Path = FIXTURES, expected_columns: dict[str, str] = EXPECTED_COLUMNS
) -> dict[str, list[fifo.Row]]:
    return {
        name: fifo.read_csv(folder / case / f"expected.{name}.csv", columns)
        for name, columns in expected_columns.items()
    }


def in_order(rows: list[fifo.Row]) -> list[fifo.Row]:
    return sorted(rows, key=lambda row: list(row.values()))


def compare(results: LotRows, case: str, folder: Path, columns: dict[str, str]) -> None:
    for name, rows in read_expected(case, folder, columns).items():
        actual = [
            {
                column: "" if (value := getattr(item, column)) is None else fifo.as_text(value)
                for column in columns[name].split(",")
            }
            for item in getattr(results, name)
        ]
        assert in_order(actual) == in_order(rows), f"{case}: {name} differ"


@pytest.mark.parametrize("case", CASES)
def test_stored_golden(case: str, folder: Path = FIXTURES) -> None:
    compare(build_lots(read_transactions(case, folder)), case, folder, EXPECTED_COLUMNS)


def test_l01_expects_what_the_engine_case_expects() -> None:
    stored, engine = read_expected("L01"), fifo.read_expected("F13")
    for name, columns in fifo.EXPECTED_COLUMNS.items():
        shared = [column for column in columns.split(",") if column != "flag"]
        rows = [{column: row[column] for column in shared} for row in stored[name]]
        assert rows == [{column: row[column] for column in shared} for row in engine[name]]
