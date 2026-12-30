"""Golden files of the row hash (#51). Conventions: fixtures/imports/row_hash/README.md."""

import csv
from hashlib import sha256
from pathlib import Path

import pytest

from api.importers.row_hash import joined_hash
from api.importers.schwab import read_schwab

FIXTURES = Path(__file__).parents[2] / "fixtures" / "imports" / "row_hash"
CASES = ["H01", "H02", "H03"]


def expected(case: str) -> list[dict[str, str]]:
    with (FIXTURES / case / "hashes.tsv").open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file, delimiter="\t", quoting=csv.QUOTE_NONE, strict=True))


@pytest.mark.parametrize("case", CASES)
def test_row_hash_golden(case: str) -> None:
    parsed = read_schwab((FIXTURES / case / "input.csv").read_bytes())
    found = {item.lines: item.row_hash for item in parsed.transactions}
    found |= {(row.line,): row.row_hash or "" for row in parsed.review}
    assert {" ".join(map(str, lines)): found[lines] for lines in sorted(found)} == {
        row["lines"]: row["row_hash"] for row in expected(case)
    }


@pytest.mark.parametrize("case", CASES)
def test_each_hash_is_the_sha256_of_its_text(case: str) -> None:
    for row in expected(case):
        assert row["row_hash"] == (sha256(row["text"].encode()).hexdigest() if row["text"] else "")


def test_a_split_is_recognised_whether_its_lines_can_be_paired_or_not() -> None:
    """H03 has another split on that day, so that all three lines go to review."""
    split = next(row for row in expected("H01") if row["lines"] == "3 4")
    _, new, old = (row["row_hash"] for row in expected("H03"))
    assert joined_hash("schwab", [new, old]) == split["row_hash"]


def test_the_same_rows_written_another_way_have_the_same_hashes() -> None:
    assert {row["row_hash"] for row in expected("H02")} < {
        row["row_hash"] for row in expected("H01")
    }
