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
from api.importers.schwab import SPLIT_WORDS, WORDS

# "split": only one line of a split is saved, or in the file. "hidden": what differs isn't saved,
# such as a CUSIP.
Kind = Literal["action", "ticker", "posted_date", "trade_date", "split", "hidden"]
type _Name = tuple[str | None, str | None]  # To compare, and to show
type _View = tuple[tuple[object, ...], _Name]
type _Shares = tuple[str, date, Decimal]
type _Alike = tuple[int, Decimal | None, Decimal | None, str | None]
NOTHING: _Name = (None, None)
ZERO = Decimal(0)
OTHER = ("ticker", "posted_date", "trade_date")
MOST = 10  # Saved rows that one new row is asked about, for each kind
KNOWN = {word(action) for action in WORDS.known}
NO_SPLIT = KNOWN - SPLIT_WORDS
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
    """A saved transaction. The label is None for a row in review with an action we don't know."""

    qty_before: Decimal | None  # Of a split
    row_hash: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class Question:
    """Are these new rows the saved ones, with only this changed? One for each pair of names, or for
    each row if they can't be shown. A row in two questions could be one of two saved rows.

    "The same" leaves out as many rows as the question lists, one for each saved row. If two such
    answers list the same line, the second leaves out another of its equal rows (#297)."""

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
    questions = _questions(parsed, fresh, half, known.values(), gone)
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
    parsed: ParsedFile,
    fresh: Mapping[tuple[int, ...], Facts],
    half: set[tuple[int, ...]],
    known: Iterable[Facts],
    gone: Sequence[SavedRow],
) -> list[Question]:
    """For each new row, the saved rows that differ from it only in the action, ticker, posted
    date or trade date. Two rows that are both in the file are both real, but for one that differs
    only in the action (#51)."""

    def action(row: Facts) -> _Name:
        if row.label is None:
            return NOTHING
        meaning: str | None = parsed.words.get(row.label)
        if not meaning:
            meaning = word(row.label)
            if isinstance(row, SavedRow) and meaning not in KNOWN:
                meaning = None  # The user removed its match, so nobody knows what it meant
        return meaning, row.label if can_match(row.label) else None

    def piece(row: Facts) -> set[_Shares]:
        """What the row says, if it could be one line of a split."""
        if row.price is not None or row.amount or not row.qty or action(row)[0] in NO_SPLIT:
            return set()
        return _shares(row, row.qty)

    index: dict[object, Counter[tuple[_Name, bool]]] = defaultdict(Counter)
    splits: set[_Shares] = set()
    pieces: set[_Shares] = set()
    for row in gone:
        for kind, (rest, name) in _views(row, action(row), row.qty_before).items():
            index[kind, rest][name, False] += 1
        if row.qty_before:
            splits |= _both(row, row.qty_before)
        else:
            pieces |= piece(row)
    for facts in known:
        rest, name = _views(facts, action(facts))["action"]
        index["action", rest][name, True] += 1

    before = {item.lines: item.qty_before for item in parsed.transactions if item.qty_before}
    group = {line: place for place, rows in enumerate(parsed.equal) for line, *_ in rows}
    asked: dict[tuple[Kind, str | None, str | None, bool, object], set[int]] = defaultdict(set)
    equal: dict[_Alike, tuple[Facts, list[int]]] = {}
    for lines, facts in sorted(fresh.items(), reverse=True):  # Oldest first
        other = _both(facts, before[lines]) & pieces if lines in before else piece(facts) & splits
        if lines in half or other:
            asked["split", None, None, False, lines].add(lines[0])
        if lines not in half:
            same = group[lines[0]], facts.qty, before.get(lines), action(facts)[0]
            equal.setdefault(same, (facts, []))[1].append(lines[0])

    # A saved row without its action could have had any, so its ticker and date are compared too
    looks = {
        same: [*_views(facts, action(facts), same[2]).items()]
        + [view for view in _views(facts, NOTHING, same[2]).items() if view[0] in OTHER]
        for same, (facts, _) in equal.items()
    }
    rivals = Counter(look for views in looks.values() for look in views)
    for alike, (_, rows) in equal.items():
        place = 0
        for kind, (rest, new) in looks[alike]:
            found = index.get((kind, rest), Counter()).items()
            others = (one for one in found if kind == "hidden" or one[0][0][0] != new[0])
            alone = None in rest or rivals[kind, (rest, new)] > 1
            for (old, in_file), count in islice(others, len(rows) + MOST):
                one_answer = alike if alone or None in (old[1], new[1]) else None
                key = (kind, old[1], new[1], in_file, one_answer)
                if old[1] == new[1]:  # The same word, with another meaning
                    key = ("hidden", None, None, in_file, alike)
                # Each saved row could be another one of the equal rows. More rows than that are new
                asked[key].update([*rows[place:], *rows[:place]][:count])
                place = (place + count) % len(rows)
    return [Question(*key[:4], tuple(sorted(lines, reverse=True))) for key, lines in asked.items()]


def _both(row: Facts, before: Decimal) -> set[_Shares]:
    """A split's old shares and its new ones."""
    return _shares(row, before, before + (row.qty or ZERO))


def _shares(row: Facts, *numbers: Decimal) -> set[_Shares]:
    """On both dates, because either of them can change."""
    days = ("trade", row.trade_date), ("posted", row.posted_date)
    return {(kind, day, abs(qty)) for kind, day in days for qty in numbers}


def _views(row: Facts, action: _Name, before: Decimal | None = None) -> dict[Kind, _View]:
    """For each kind of question: all that must be equal, and the one thing that isn't."""
    qty = None if row.qty is None else abs(row.qty)  # A saved sale has a sign, a file has none
    shares = qty, before and abs(before)  # Splits of other numbers of shares aren't alike
    numbers = shares, row.price, row.fees or ZERO, row.amount or ZERO
    ticker = row.symbol and row.symbol.replace("/", ".")
    traded, posted = row.trade_date, row.posted_date
    return {
        "hidden": ((numbers, action[0], ticker, traded, posted), NOTHING),
        "ticker": ((numbers, action[0], traded, posted), (ticker, row.symbol)),
        "posted_date": ((numbers, action[0], ticker, traded), (str(posted), str(posted))),
        "trade_date": ((numbers, action[0], ticker, posted), (str(traded), str(traded))),
        "action": ((numbers, ticker, traded, posted), action),
    }
