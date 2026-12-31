"""Golden files of changed columns and words (#50).

Conventions: fixtures/imports/mapping/README.md.
"""

import csv
import io
import json
from dataclasses import replace
from pathlib import Path

import pytest

from api.importers.mapping import ColumnMap, MappingError, MappingNeededError, fingerprint
from api.importers.schwab import COLUMNS, read_schwab
from tests.golden.test_schwab_import import as_row

FIXTURES = Path(__file__).parents[2] / "fixtures" / "imports" / "mapping"
CASES = sorted(path.name for path in FIXTURES.iterdir() if path.is_dir())
STOPPED = [case for case in CASES if (FIXTURES / case / "stop.txt").exists()]
READ = [case for case in CASES if case not in STOPPED]
ASKED = [case for case in CASES if (FIXTURES / case / "open.json").exists()]


def load(case: str) -> tuple[bytes, ColumnMap]:
    data = (FIXTURES / case / "input.csv").read_bytes()
    headings = next(csv.reader(io.StringIO(data.decode())))
    columns = json.loads((FIXTURES / case / "mapping.json").read_text())
    return data, ColumnMap(fingerprint(headings), columns, optional(case, "kept.json", {}))


def optional[T](case: str, name: str, default: T) -> T:
    path = FIXTURES / case / name
    found: T = json.loads(path.read_text()) if path.exists() else default
    return found


def expected(case: str, name: str) -> list[dict[str, str]]:
    with (FIXTURES / case / f"{name}.csv").open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file, strict=True))


def test_every_case_is_found() -> None:
    assert (len(READ), len(STOPPED), len(ASKED)) == (10, 14, 3)


@pytest.mark.parametrize("case", READ)
def test_mapped_file(case: str) -> None:
    parsed = read_schwab(*load(case), optional(case, "words.json", {}))
    assert [as_row(item) for item in parsed.transactions] == expected(case, "transactions")
    extra = [[list(pair) for pair in item.extra] for item in parsed.transactions]
    assert extra == optional(case, "extra.json", [[] for _ in extra])
    labels = [item.broker_label for item in parsed.transactions]
    hashed = [item.hash_label for item in parsed.transactions]
    assert hashed == optional(case, "hash_labels.json", labels)
    review = [{"line": str(row.line), "reason": row.reason} for row in parsed.review]
    assert review == expected(case, "review")


@pytest.mark.parametrize("case", READ)
def test_it_reads_the_same_as_todays_layout(case: str) -> None:
    data, mapping = load(case)
    today = io.StringIO()
    writer = csv.writer(today)
    writer.writerow(COLUMNS)
    for row in csv.DictReader(io.StringIO(data.decode())):
        writer.writerow([row[str(mapping.columns[column])] for column in COLUMNS])
    words = optional(case, "words.json", {})
    known = read_schwab(today.getvalue().encode(), words=words)
    parsed = read_schwab(data, mapping, words)
    assert [replace(item, extra=()) for item in parsed.transactions] == known.transactions
    assert [row.row_hash for row in parsed.review] == [row.row_hash for row in known.review]


def test_new_wording_reads_the_same_as_the_old() -> None:
    old = read_schwab((FIXTURES / "M11" / "old.csv").read_bytes())
    new = read_schwab(*load("M11"), optional("M11", "words.json", {}))
    assert [replace(item, broker_label=item.hash_label) for item in new.transactions] == (
        old.transactions
    )


@pytest.mark.parametrize("case", STOPPED)
def test_a_wrong_or_incomplete_mapping_stops(case: str) -> None:
    with pytest.raises(MappingError) as error:
        read_schwab(*load(case))
    assert str(error.value) == (FIXTURES / case / "stop.txt").read_text().strip()


@pytest.mark.parametrize("case", ASKED)
def test_what_the_app_asks(case: str) -> None:
    with pytest.raises(MappingNeededError) as error:
        read_schwab(load(case)[0])
    question = error.value.question
    assert {"suggested": question.suggested, "missing": list(question.missing)} == json.loads(
        (FIXTURES / case / "open.json").read_text()
    )
