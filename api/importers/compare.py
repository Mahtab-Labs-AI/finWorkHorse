"""Which rows of a file are new, and which are already saved (#51).

Nothing is saved here. A result names rows by their first line, and never has the description. A row
that differs from a saved one in a single word or date still counts as new: #296 will ask the user.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date

from api.importers.rows import ParsedFile


@dataclass(frozen=True, slots=True)
class SavedRow:
    """A saved transaction. The label is None for a row in review with an action we don't know."""

    row_hash: str = field(repr=False)
    label: str | None = field(repr=False)
    trade_date: date
    posted_date: date | None


@dataclass(frozen=True, slots=True)
class Comparison:
    new: tuple[int, ...]
    known: tuple[int, ...]
    missing: int  # Saved rows of the file's dates that aren't in it
    stops: tuple[int, ...]  # Lines that can't be saved, so the whole file is refused


def compare(parsed: ParsedFile, saved: Sequence[SavedRow]) -> Comparison:
    covered, claimed = _find(parsed, {row.row_hash for row in saved})
    rows = {item.lines for item in parsed.transactions}
    dates = [item.posted_date for item in parsed.transactions]
    for row in parsed.review:
        if row.posted_date is not None:
            dates.append(row.posted_date)
        if row.can_save or row.line in covered:
            rows.add((row.line,))
    fresh = {lines for lines in rows if not covered.issuperset(lines)}
    gone = [row for row in saved if row.row_hash not in claimed]
    first, last = min(dates, default=date.max), max(dates, default=date.min)
    return Comparison(
        new=_first(fresh),
        known=_first(rows - fresh),
        missing=sum(first <= (row.posted_date or row.trade_date) <= last for row in gone),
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
            (own not in saved, earlier not in saved, -line)
            for line, own, earlier in equal
            if line not in covered
        )
        hashes = dict.fromkeys([own for _, own, _ in equal] + [earlier for *_, earlier in equal])
        pairs = list(zip(lines, (one for one in hashes if one in saved), strict=False))
        covered |= {-line for (*_, line), _ in pairs}
        claimed |= {row_hash for _, row_hash in pairs}
    return covered, claimed
