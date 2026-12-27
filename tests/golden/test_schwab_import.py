"""Schwab import golden files (#181). Conventions: fixtures/imports/schwab/README.md."""

import csv
from decimal import Decimal
from pathlib import Path
from typing import get_args

import pytest

from api.importers.rows import ImportedTransaction, ParsedFile
from api.importers.schwab import read_schwab
from api.schemas.activity import TransactionType

FIXTURES = Path(__file__).parents[2] / "fixtures" / "imports" / "schwab"
CASES = [f"S{n:02d}" for n in range(1, 10)]


def parse(case: str) -> ParsedFile:
    return read_schwab((FIXTURES / case / "input.csv").read_bytes())


def expected(case: str, name: str) -> list[dict[str, str]]:
    with (FIXTURES / case / f"{name}.csv").open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file, strict=True))


def as_row(item: ImportedTransaction) -> dict[str, str]:
    numbers = {name: getattr(item, name) for name in ("qty", "price", "amount", "fees")}
    assert all(value is None or type(value) is Decimal for value in numbers.values())
    return {
        "lines": " ".join(map(str, item.lines)),
        "trade_date": item.trade_date.isoformat(),
        "seq": str(item.seq),
        "posted_date": item.posted_date.isoformat(),
        "type": item.type,
        "broker_label": item.broker_label,
        "symbol": item.symbol or "",
        **{name: "" if value is None else f"{value:f}" for name, value in numbers.items()},
    }


@pytest.mark.parametrize("case", CASES)
def test_schwab_golden(case: str) -> None:
    parsed = parse(case)
    assert [as_row(item) for item in parsed.transactions] == expected(case, "transactions")
    review = [{"line": str(row.line), "reason": row.reason} for row in parsed.review]
    assert review == expected(case, "review")


@pytest.mark.parametrize("case", CASES)
def test_every_line_is_accounted_for(case: str) -> None:
    parsed = parse(case)
    used = [line for item in parsed.transactions for line in item.lines]
    used += [row.line for row in parsed.review]
    lines = len((FIXTURES / case / "input.csv").read_text().splitlines())
    assert sorted(used) == list(range(2, lines + 1))


@pytest.mark.parametrize("case", CASES)
def test_only_a_split_has_a_quantity_before(case: str) -> None:
    found = {
        " ".join(map(str, item.lines)): str(item.qty_before)
        for item in parse(case).transactions
        if item.qty_before is not None
    }
    rows = expected(case, "qty_before") if case == "S08" else []
    assert found == {row["lines"]: row["qty_before"] for row in rows}


def test_every_transaction_type_is_one_the_database_accepts() -> None:
    types = {item.type for case in CASES for item in parse(case).transactions}
    assert types <= set(get_args(TransactionType))
