"""Which rows of a file are new, which are already saved, and which only the user can tell (#51).

Nothing is saved here. A result names rows by their first line, and never has the description.
"""

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from itertools import islice
from typing import Literal
from uuid import UUID

from sqlalchemy import Connection, text

from api.importers.mapping import can_match
from api.importers.row_hash import word
from api.importers.rows import Facts, ParsedFile
from api.importers.schwab import SPLIT_WORDS

# "split": only one line of a split is saved, or in the file. "hidden": what differs isn't saved,
# such as a CUSIP.
Kind = Literal["action", "ticker", "posted_date", "split", "hidden"]
type _Name = tuple[str | None, str | None]  # To compare, and to show
type _View = tuple[object, _Name]
NOTHING: _Name = (None, None)
ZERO = Decimal(0)
OTHER = ("ticker", "posted_date")
MOST = 10  # Saved rows that one new row is asked about
# Row-level security shows all of the user's accounts, so the account is named. A row in review has
# the symbol and numbers of its file. Rows from before there were posted dates count on their trade
# date.
SAVED = """
    SELECT t.broker_label, CASE WHEN r.txn_id IS NULL THEN s.ticker ELSE r.symbol END, t.trade_date,
           coalesce(t.posted_date, t.trade_date), coalesce(r.qty, t.qty),
           coalesce(r.price, t.price), coalesce(r.fees, t.fees), t.amount, t.qty_before, t.row_hash
    FROM transactions t LEFT JOIN securities s ON s.id = t.security_id
    LEFT JOIN import_review_rows r ON r.txn_id = t.id AND r.user_id = t.user_id
    WHERE t.account_id = :account_id ORDER BY t.trade_date, t.seq, t.id
"""


@dataclass(frozen=True, slots=True)
class SavedRow(Facts):
    qty_before: Decimal | None  # Of a split
    row_hash: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class Question:
    """Are these new rows the saved ones, with only this changed? One for each pair of names, or for
    each row if they can't be shown. A row in two questions could be one of two saved rows."""

    kind: Kind
    saved: str | None = field(repr=False)  # None if it can't be shown
    new: str | None = field(repr=False)
    in_file: bool  # The saved row is in the file too, so these are probably others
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
    covered, claimed = _find(parsed, {row.row_hash for row in saved})
    rows = {item.lines: item.facts for item in parsed.transactions}
    dates = [item.posted_date for item in parsed.transactions]
    for row in parsed.review:
        if row.facts:
            dates.append(row.facts.posted_date)
            if row.can_save or row.line in covered:
                rows[row.line,] = row.facts
    fresh = {lines: facts for lines, facts in rows.items() if not covered.issuperset(lines)}
    known = {lines: facts for lines, facts in rows.items() if lines not in fresh}
    half = {lines for lines in fresh if not covered.isdisjoint(lines)}  # A split's other line
    gone = [row for row in saved if row.row_hash not in claimed]
    questions = _questions(parsed.words, fresh, half, known.values(), gone)
    asked = {line for question in questions for line in question.lines}
    first, last = min(dates, default=date.max), max(dates, default=date.min)
    return Comparison(
        new=_first(lines for lines in fresh if lines[0] not in asked),
        known=_first(known),
        questions=tuple(questions),
        missing=sum(first <= row.posted_date <= last for row in gone),
        stops=_first((row.line,) for row in parsed.review if (row.line,) not in rows),
    )


def _first(rows: Iterable[tuple[int, ...]]) -> tuple[int, ...]:
    return tuple(sorted(lines[0] for lines in rows))


def _find(parsed: ParsedFile, saved: set[str]) -> tuple[set[int], set[str]]:
    """The file's lines that are saved, and the hashes they were found by.

    A split may be saved as one row or as two rows in review. Other lines that say the same are
    counted: each saved row stands for one, also if the user matched its word later.
    """
    claimed = {row_hash for row_hash in parsed.joined if row_hash in saved}
    covered = {line for row_hash in claimed for line in parsed.joined[row_hash]}
    for equal in parsed.equal:
        # Those with their own hash first, because a new row can't have a saved hash
        lines = sorted(
            (own not in saved, earlier not in saved, -line) for line, own, earlier in equal
        )
        hashes = dict.fromkeys([own for _, own, _ in equal] + [earlier for *_, earlier in equal])
        pairs = list(zip(lines, (one for one in hashes if one in saved), strict=False))
        covered |= {-line for (*_, line), _ in pairs}
        claimed |= {row_hash for _, row_hash in pairs}
    return covered, claimed


def _questions(
    words: Mapping[str, str],
    fresh: Mapping[tuple[int, ...], Facts],
    half: set[tuple[int, ...]],
    known: Iterable[Facts],
    gone: Sequence[SavedRow],
) -> list[Question]:
    """For each new row, the saved rows that differ from it in a single word or date. Two rows that
    are both in the file are both real, but for one that differs only in the action (#51)."""

    def action(row: Facts) -> _Name:
        if row.label is None:
            return NOTHING
        plain = word(row.label)
        return words.get(plain, plain), row.label if can_match(row.label) else None

    index: dict[object, Counter[tuple[_Name, bool]]] = defaultdict(Counter)
    splits = set()
    for row in gone:
        for kind, (rest, name) in _views(row, action(row)).items():
            index[kind, rest][name, False] += 1
        if row.qty_before:  # The old shares, and the new ones
            both = row.qty_before, row.qty_before + (row.qty or ZERO)
            splits |= {(row.trade_date, abs(qty)) for qty in both}
    for facts in known:
        rest, name = _views(facts, action(facts))["action"]
        index["action", rest][name, True] += 1

    asked: dict[tuple[Kind, str | None, str | None, bool, object], set[int]] = defaultdict(set)
    equal: dict[object, list[tuple[int, Facts]]] = defaultdict(list)
    for lines, facts in sorted(fresh.items(), reverse=True):  # Oldest first
        alone = len(lines) == 1 and action(facts)[0] in SPLIT_WORDS
        if lines in half or (alone and (facts.trade_date, abs(facts.qty or ZERO)) in splits):
            asked["split", None, None, False, lines].add(lines[0])
        else:
            equal[_views(facts, action(facts))["hidden"]].append((lines[0], facts))
    for same, rows in equal.items():
        views = [*_views(rows[0][1], action(rows[0][1])).items()]
        # A saved row without its action could have had this one
        views += [view for view in _views(rows[0][1], NOTHING).items() if view[0] in OTHER]
        found = (
            (kind, old[1], new[1], in_file)
            for kind, (rest, new) in views
            for old, in_file in index.get((kind, rest), Counter()).elements()
            if kind == "hidden" or old[0] != new[0]
        )
        # Each saved row could be one of the equal rows, so more rows than that are new
        for place, change in enumerate(islice(found, len(rows) + MOST)):
            one_answer = None if change[1] and change[2] else same
            asked[*change, one_answer].add(rows[place % len(rows)][0])
    return [Question(*key[:4], tuple(sorted(lines, reverse=True))) for key, lines in asked.items()]


def _views(row: Facts, action: _Name) -> dict[Kind, _View]:
    """For each kind of question: all that must be equal, and the one thing that isn't."""
    qty = None if row.qty is None else abs(row.qty)  # A saved sale has a sign, a file has none
    numbers = row.trade_date, qty, row.price, row.fees or ZERO, row.amount or ZERO
    ticker = row.symbol and row.symbol.replace("/", ".")
    posted = row.posted_date
    return {
        "hidden": ((numbers, action[0], ticker, posted), NOTHING),
        "ticker": ((numbers, action[0], posted), (ticker, row.symbol)),
        "posted_date": ((numbers, action[0], ticker), (posted.isoformat(), posted.isoformat())),
        "action": ((numbers, ticker, posted), action),
    }
