"""The hash that tells whether a row of a bank's file is already saved (#51).

The rule can never change once a user has saved an import: every saved row would look new. So it
uses the text of the cells and its own way to write numbers. What the reader makes of a row (our
type, the signs, whether it can be read at all) isn't in it and can change. A new rule gets a new
VERSION, and the import then has to know the old one too. Exact hashes: fixtures/imports/row_hash/.
"""

import json
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import date
from hashlib import sha256

VERSION = 1
CURRENCY = "USD"
# Lists of our own, because Python's change with its Unicode tables
_SPACES = re.compile(r"[\t-\r \u00a0]+")
_LOWER = {upper: upper + 32 for upper in range(ord("A"), ord("Z") + 1)}
_NUMBER = re.compile(r"(-?)\$?([0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.([0-9]+))?")

type Values = tuple[str, ...]  # What row_values gives for one line of the file


def row_values(
    posted: date, trade: date, label: str, cells: tuple[str, str, str, str, str]
) -> Values:
    """One line of the file. `cells` are its symbol, quantity, price, fees and amount as written."""
    symbol, qty, price, fees, amount = cells
    return (
        posted.isoformat(),
        trade.isoformat(),
        word(label),
        _text(symbol),
        _number(qty),
        _number(price),
        _number(fees) or "0",
        _number(amount),
    )


def word(label: str) -> str:
    """Case and extra spaces make no other word."""
    return _text(label).translate(_LOWER)


def row_hashes(reader: str, lines: Mapping[int, Values]) -> dict[int, str]:
    """The hash of each line, by its number, in a file that is newest first.

    Equal lines are counted from the oldest, so a line that a later file adds to the same day gets a
    new number and the saved ones keep theirs.
    """
    count: Counter[Values] = Counter()
    hashes = {}
    for number in sorted(lines, reverse=True):
        values = lines[number]
        count[values] += 1
        hashes[number] = _sha256(row_text(reader, values, count[values]))
    return hashes


def joined_hash(reader: str, hashes: Sequence[str]) -> str:
    """The hash of a transaction in several lines, such as a split. It comes from the lines' own
    hashes, so it can still be found when a later file's lines can't be read as one transaction."""
    return hashes[0] if len(hashes) == 1 else _sha256(_json(VERSION, reader, hashes))


def row_text(reader: str, values: Values, count: int) -> str:
    return _json(VERSION, reader, values, CURRENCY, count)


def _json(*parts: object) -> str:
    """JSON quotes and escapes each value, so two different rows can't give the same text."""
    return json.dumps(parts, separators=(",", ":"))


def _sha256(text: str) -> str:
    return sha256(text.encode()).hexdigest()


def _text(cell: str) -> str:
    return _SPACES.sub(" ", cell).strip(" ")


def _number(cell: str) -> str:
    """$1,010.50 as 1010.5. Anything else stays as written, so it can't be taken for a number."""
    match = _NUMBER.fullmatch(cell)
    if not match:
        return _text(cell)
    whole = match[2].replace(",", "").lstrip("0") or "0"
    fraction = (match[3] or "").rstrip("0")
    number = f"{whole}.{fraction}" if fraction else whole
    return number if number == "0" else match[1] + number
