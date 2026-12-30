"""FIFO golden files F01-F16 (ADR-0010). Conventions: fixtures/lots/fifo/README.md."""

import csv
import re
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal
from pathlib import Path
from typing import cast

import pytest

from analytics.lots import Action, Trade, match_fifo
from analytics.money import Money, Qty

type Row = dict[str, str]

FIXTURES = Path(__file__).parents[2] / "fixtures" / "lots" / "fifo"
CASES = [f"F{n:02d}" for n in range(1, 17)]

TRANSACTION_COLUMNS = "txn_id,seq,trade_date,type,symbol,qty,price,amount,fees,currency"
EXPECTED_COLUMNS = {
    "lots": "open_txn_id,open_date,qty_open,qty_remaining,cost_total,cost_remaining,"
    "basis_status,status",
    "closures": "open_txn_id,close_txn_id,qty,proceeds,cost,realized_pnl,term",
    "flags": "txn_id,flag,qty_unmatched,proceeds_unmatched",
}
KEYS = {
    "lots": ("open_txn_id",),
    "closures": ("open_txn_id", "close_txn_id"),
    "flags": ("txn_id",),
}
SCALES = {
    **dict.fromkeys(["qty", "price", "qty_open", "qty_remaining", "qty_unmatched"], 8),
    **dict.fromkeys(
        ["amount", "fees", "cost_total", "cost_remaining", "proceeds", "cost", "realized_pnl"], 6
    ),
    "proceeds_unmatched": 6,
}


def run_engine(account: Row, transactions: list[Row]) -> dict[str, list[Row]]:
    """Return the engine's "lots", "closures" and "flags" as rows of strings, never rounded here."""
    assert account["lot_method"] == "FIFO"
    book = match_fifo(
        Trade(
            txn_id=row["txn_id"],
            security_id=row["symbol"],
            trade_date=date.fromisoformat(row["trade_date"]),
            seq=int(row["seq"]),
            action=cast(Action, row["type"]),
            qty=Qty(Decimal(row["qty"])),
            net_amount=Money(Decimal(row["amount"])),
        )
        for row in transactions
    )
    results = {"lots": book.lots, "closures": book.closures, "flags": book.flags}
    return {
        name: [
            {column: as_text(getattr(item, column)) for column in EXPECTED_COLUMNS[name].split(",")}
            for item in items
        ]
        for name, items in results.items()
    }


def as_text(value: object) -> str:
    return f"{value:f}" if isinstance(value, Decimal) else str(value)


def read_csv(path: Path, columns: str) -> list[Row]:
    with path.open(newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file, strict=True)
        rows = list(reader)
    assert reader.fieldnames == columns.split(","), f"unexpected columns in {path}"
    for row in rows:
        assert None not in row and None not in row.values(), f"wrong number of cells: {path} {row}"
    return rows


def read_account(case: str) -> Row:
    """Read the flat `key: value` lines; the files need no YAML library."""
    lines = (FIXTURES / case / "account.yaml").read_text(encoding="utf-8").splitlines()
    return dict(line.split(": ", 1) for line in lines)


def read_transactions(case: str) -> list[Row]:
    return read_csv(FIXTURES / case / "transactions.csv", TRANSACTION_COLUMNS)


def read_expected(case: str) -> dict[str, list[Row]]:
    return {
        name: read_csv(FIXTURES / case / f"expected.{name}.csv", columns)
        for name, columns in EXPECTED_COLUMNS.items()
    }


def by_key(name: str, rows: list[Row]) -> dict[tuple[str, ...], Row]:
    keyed = {tuple(row[column] for column in KEYS[name]): row for row in rows}
    assert len(keyed) == len(rows), f"duplicate keys in {name}"
    return keyed


def total(rows: list[Row], column: str) -> Decimal:
    return sum((Decimal(row[column]) for row in rows), Decimal(0))


@pytest.mark.parametrize("case", CASES)
def test_fifo_golden(case: str) -> None:
    expected = read_expected(case)
    actual = run_engine(read_account(case), read_transactions(case))
    assert actual.keys() == expected.keys()
    for name, rows in expected.items():
        assert by_key(name, actual[name]) == by_key(name, rows), f"{case}: {name} differ"


@pytest.mark.parametrize("case", CASES)
def test_fixture_is_consistent(case: str) -> None:
    """Catch typing mistakes in the golden files themselves; no lot matching happens here."""
    assert read_account(case) == {"lot_method": "FIFO", "currency": "USD"}
    transactions, expected = read_transactions(case), read_expected(case)
    lots, closures = by_key("lots", expected["lots"]), expected["closures"]
    by_key("closures", closures)
    flags = by_key("flags", expected["flags"])

    for row in [*transactions, *lots.values(), *closures, *flags.values()]:
        for column in row.keys() & SCALES.keys():
            pattern = rf"-?\d+\.\d{{{SCALES[column]}}}"
            assert re.fullmatch(pattern, row[column]), f"{column} not at storage scale: {row}"

    trades = {row["txn_id"]: row for row in transactions}
    assert len(trades) == len({row["seq"] for row in transactions}) == len(transactions)
    buys = {txn_id for txn_id, row in trades.items() if row["type"] == "buy"}
    sells = {txn_id for txn_id, row in trades.items() if row["type"] == "sell"}
    assert buys | sells == trades.keys()
    assert {open_id for (open_id,) in lots} == buys
    assert {row["open_txn_id"] for row in closures} <= buys
    assert {row["close_txn_id"] for row in closures} | {txn_id for (txn_id,) in flags} <= sells

    for (open_id,), lot in lots.items():
        buy, closed = trades[open_id], [row for row in closures if row["open_txn_id"] == open_id]
        assert (lot["open_date"], lot["qty_open"], lot["cost_total"]) == (
            buy["trade_date"],
            buy["qty"],
            buy["amount"],
        )
        assert total(closed, "qty") + Decimal(lot["qty_remaining"]) == Decimal(lot["qty_open"])
        assert total(closed, "cost") + Decimal(lot["cost_remaining"]) == Decimal(lot["cost_total"])
        assert lot["status"] == ("open" if Decimal(lot["qty_remaining"]) else "closed")

    for row in closures:
        assert trades[row["open_txn_id"]]["symbol"] == trades[row["close_txn_id"]]["symbol"]
        assert Decimal(row["proceeds"]) - Decimal(row["cost"]) == Decimal(row["realized_pnl"])

    for sell_id in sells:
        matched = [row for row in closures if row["close_txn_id"] == sell_id]
        unmatched = [row for (txn_id,), row in flags.items() if txn_id == sell_id]
        sold = Decimal(trades[sell_id]["qty"])
        assert total(matched, "qty") + total(unmatched, "qty_unmatched") == sold
        # An oversell books only the matched share of the net amount; the flag keeps the rest.
        booked = Decimal(trades[sell_id]["amount"]) * total(matched, "qty") / sold
        assert total(matched, "proceeds") == booked.quantize(Decimal("0.000001"), ROUND_HALF_EVEN)
        net = total(matched, "proceeds") + total(unmatched, "proceeds_unmatched")
        assert net == Decimal(trades[sell_id]["amount"])
