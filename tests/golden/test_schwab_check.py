"""Our holdings compared with Schwab's, H01-H19 (#207, #61, #264).

Conventions: fixtures/lots/schwab/README.md.
"""

import csv
import shutil
from collections import Counter
from decimal import Decimal
from pathlib import Path

import pytest

from tools.schwab_check.__main__ import main
from tools.schwab_check.compare import Compared, compare_holdings
from tools.schwab_check.files import read_positions, read_transactions
from tools.schwab_check.folder import read_folder
from tools.schwab_check.ours import build_ours, join_files

FIXTURES = Path(__file__).parents[2] / "fixtures" / "lots" / "schwab"
CASES = [f"H{n:02d}" for n in range(1, 20)]


@pytest.fixture(params=CASES)
def case(request: pytest.FixtureRequest, tmp_path: Path) -> tuple[Path, list[dict[str, str]]]:
    """The input files in a folder outside the repo, as the program wants it, and what to expect."""
    source = FIXTURES / request.param
    for path in source.iterdir():
        if not path.name.startswith("expected"):
            shutil.copy(path, tmp_path)
    with (source / "expected.holdings.csv").open(newline="") as file:
        return tmp_path, list(csv.DictReader(file))


def as_expected(row: dict[str, str]) -> Compared:
    def number(name: str) -> Decimal | None:
        return Decimal(row[name]) if row[name] else None

    return Compared(
        symbol=row["symbol"],
        schwab_lines=tuple(int(line) for line in row["schwab_lines"].split()),
        our_lines=int(row["our_lines"]),
        count=row["count"],  # type: ignore[arg-type]
        kind=row["kind"],
        our_qty=number("our_quantity"),
        schwab_qty=number("schwab_quantity"),
        our_cost=number("our_cost"),
        schwab_cost=number("schwab_cost"),
        facts=tuple(filter(None, row["facts"].split("; "))),
    )


def test_every_line_gets_its_count_and_kind(case: tuple[Path, list[dict[str, str]]]) -> None:
    folder, rows = case
    exports = read_folder(str(folder))
    history = join_files([read_transactions(data) for data in exports.transactions])
    side = build_ours(history, exports.average_cost, exports.ticker_changes)
    found = compare_holdings(side, read_positions(exports.positions))
    assert sorted(found, key=lambda each: each.symbol) == list(map(as_expected, rows))


def test_the_counts_are_the_expected_ones(
    case: tuple[Path, list[dict[str, str]]], capsys: pytest.CaptureFixture[str]
) -> None:
    folder, rows = case
    code = main(["compare", str(folder)])
    out = capsys.readouterr().out
    schwab, ours = Counter[str](), Counter[str]()
    for row in rows:
        schwab[row["count"]] += len(row["schwab_lines"].split())
        ours[row["count"]] += int(row["our_lines"])
    for name in ("matched", "explained", "not compared", "unexplained"):
        assert f"{name.capitalize():<14}{schwab[name]:>8}{ours[name]:>9}\n" in out
    unexplained = schwab["unexplained"] or ours["unexplained"]
    nothing = {*schwab, *ours} == {"not compared"}
    assert code == (4 if nothing else 1 if unexplained else 0)
