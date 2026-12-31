"""Which rows of a file are new, which are already saved, and which only the user can tell (#51).

Nothing is saved here. A result names rows by their first line, and never has the description.
Golden files: fixtures/imports/compare/.
"""

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Literal
from uuid import UUID

from sqlalchemy import Connection, text

from api.importers.mapping import can_match
from api.importers.row_hash import word
from api.importers.rows import Facts, ParsedFile

# "hidden": they differ in something that can't be shown, such as a CUSIP.
Kind = Literal["action", "ticker", "posted_date", "hidden"]
type _Name = tuple[str | None, str | None]  # To compare, and to show
type _View = tuple[object, _Name]
ZERO = Decimal(0)
# Row-level security shows all of the user's accounts, so the account is named. The words and
# numbers of a row in review are those of its file.
SAVED = """
    SELECT t.row_hash, t.broker_label, CASE WHEN r.txn_id IS NULL THEN s.ticker ELSE r.symbol END,
           t.trade_date, t.posted_date, coalesce(r.qty, t.qty), coalesce(r.price, t.price),
           coalesce(r.fees, t.fees), t.amount
    FROM transactions t LEFT JOIN securities s ON s.id = t.security_id
    LEFT JOIN import_review_rows r ON r.txn_id = t.id AND r.user_id = t.user_id
    WHERE t.account_id = :account_id
"""


@dataclass(frozen=True, slots=True)
class SavedRow:
    row_hash: str = field(repr=False)
    label: str | None = field(repr=False)
    symbol: str | None
    trade_date: date
    posted_date: date | None
    qty: Decimal | None
    price: Decimal | None
    fees: Decimal | None
    amount: Decimal


@dataclass(frozen=True, slots=True)
class Question:
    """Are these new rows the saved ones, with only this changed? One for each pair of names."""

    kind: Kind
    saved: str | None = field(repr=False)  # None if it can't be shown
    new: str | None = field(repr=False)
    lines: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class Comparison:
    new: tuple[int, ...]
    known: tuple[int, ...]
    questions: tuple[Question, ...]  # Nothing is saved before each has an answer
    missing: int  # Saved rows of the file's dates that aren't in it, those in a question too
    stops: tuple[int, ...]  # Lines that can't be saved, so the whole file is refused


def saved_rows(conn: Connection, account_id: UUID) -> list[SavedRow]:
    return [SavedRow(*row) for row in conn.execute(text(SAVED), {"account_id": account_id})]


def compare(parsed: ParsedFile, saved: Sequence[SavedRow]) -> Comparison:
    rows = {item.lines: item.facts for item in parsed.transactions}
    rows |= {(row.line,): row.facts for row in parsed.review if row.facts}
    covered, claimed = _find(parsed, {row.row_hash for row in saved})
    fresh = {lines: facts for lines, facts in rows.items() if not covered.issuperset(lines)}
    gone = [row for row in saved if row.row_hash not in claimed]
    questions = _questions(fresh, gone, [row for row in saved if row.row_hash in claimed])
    asked = {line for question in questions for line in question.lines}
    days = [facts.posted_date for facts in rows.values()]
    return Comparison(
        new=_first(lines for lines in fresh if lines[0] not in asked),
        known=_first(rows.keys() - fresh.keys()),
        questions=tuple(questions),
        missing=sum(min(days) <= _posted(row) <= max(days) for row in gone) if days else 0,
        stops=_first((row.line,) for row in parsed.review if not row.facts),
    )


def _first(rows: Iterable[tuple[int, ...]]) -> tuple[int, ...]:
    return tuple(sorted(lines[0] for lines in rows))


def _find(parsed: ParsedFile, saved: set[str]) -> tuple[set[int], set[str]]:
    """The file's lines that are saved, and the hashes they were found by.

    A split may be saved as one row or as two rows in review, whatever it is in this file. Each
    other hash stands for one line, so that two equal trades never count as one.
    """
    joined = {row_hash: pair for row_hash, pair in parsed.joined.items() if row_hash in saved}
    covered = {line for pair in joined.values() for line in pair}
    hashes = {line: found for line, found in parsed.line_hashes.items() if line not in covered}
    owners = {own: line for line, (own, *_) in hashes.items() if own in saved}

    def claim(line: int, tried: set[str]) -> bool:
        """Find a saved row for `line`, if need be by giving another line its other hash."""
        for row_hash in hashes[line]:
            if row_hash in saved and row_hash not in tried:
                tried.add(row_hash)
                if row_hash not in owners or claim(owners[row_hash], tried):
                    owners[row_hash] = line
                    return True
        return False

    for line, found in hashes.items():
        if len(found) > 1 and found[0] not in saved:
            claim(line, set())
    return covered | set(owners.values()), {*joined, *owners}


def _questions(
    fresh: Mapping[tuple[int, ...], Facts], gone: list[SavedRow], found: list[SavedRow]
) -> list[Question]:
    """The new rows that differ from a saved one in a single word or date. Two rows that are both in
    the file are both real, but for one that differs only in the action (decided on #51)."""
    index: dict[object, Counter[_Name]] = defaultdict(Counter)
    for row in gone:
        for kind, (rest, name) in _views(row, row.label, _posted(row)).items():
            index[kind, rest][name] += 1
    for row in found:
        rest, name = _views(row, row.label, _posted(row))["action"]
        index["action", rest][name] += 1
    asked: dict[tuple[Kind, _Name, _Name], list[int]] = defaultdict(list)
    taken: Counter[object] = Counter()
    for lines, facts in sorted(fresh.items(), reverse=True):  # Oldest first
        views = _views(facts, facts.label, facts.posted_date)
        for change, key, count in (
            ((kind, old, new), (kind, rest, old, new), count)
            for kind, (rest, new) in views.items()
            for old, count in index[kind, rest].items()
            if old[0] != new[0] or kind == "hidden" or (kind == "action" and not new[0])
        ):
            if taken[key] < count:  # Else it is one more than was saved
                taken[key] += 1
                asked[change].append(lines[0])
                break
    return [
        Question(kind, old[1], new[1], tuple(lines)) for (kind, old, new), lines in asked.items()
    ]


def _views(row: SavedRow | Facts, label: str | None, posted: date) -> dict[Kind, _View]:
    """For each kind of question: all that must be equal, and the one thing that isn't."""
    qty = None if row.qty is None else abs(row.qty)  # A saved sale has a sign, a file has none
    numbers = row.trade_date, qty, row.price, row.fees or ZERO, row.amount or ZERO
    shown = label if label and can_match(label) else None
    action = shown and word(shown)
    ticker = row.symbol and row.symbol.replace("/", ".")
    return {
        "hidden": ((numbers, action, ticker, posted), (None, None)),
        "ticker": ((numbers, action, posted), (ticker, row.symbol)),
        "posted_date": ((numbers, action, ticker), (posted.isoformat(), posted.isoformat())),
        "action": ((numbers, ticker, posted), (action, shown)),
    }


def _posted(row: SavedRow) -> date:
    return row.posted_date or row.trade_date
