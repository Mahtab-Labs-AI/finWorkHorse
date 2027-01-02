"""Read a bank's file whose columns or words changed (#50).

The user says once which column is which, and what a new word means. The rows are then put in the
layout that the bank's code knows, so that its own rules run unchanged. Errors name our columns,
never the file's columns or words: those can hold anything. What a mapping may change:
docs/architecture.md, "Changed bank files".
"""

import json
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from hashlib import sha256

from api.importers import row_hash
from api.importers.reader import ImportFileError, Line, different_columns
from api.schemas.activity import TransactionType

MAX_KEPT = 100  # Longer text is a description
# These announce a text or a person, in the name of a column and in a word for a kind of row
_TEXT_OR_PERSON = (
    r"desc|memo|note|detail|comment|remark|name|owner|payee|beneficiary|client|customer"
    r"|account|acct|iban|address|phone|birth|passport|ssn|tax.?(?:id|payer)"
)
# Names of columns that can't be kept as text: they describe, name a person or identify a security
_NOT_KEPT = re.compile(
    rf"{_TEXT_OR_PERSON}|holder|a/c|mail|dob|social"
    r"|issuer|company|security(?!\W*type)|cusip|sedol|(?<![a-z])isin|(?-i:ISIN)",
    re.IGNORECASE,
)
# "Shareholder Distribution" is a kind of row
_NOT_A_WORD = re.compile(rf"{_TEXT_OR_PERSON}|(?<!share)(?<!stock)(?<!unit)holder", re.IGNORECASE)
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")  # A zero character can't be saved
_NOT_PLAIN = re.compile(r"short|cover|open|clos")  # A trade with a short position or an option
_DATE = re.compile(
    r"(?:(?:0?[1-9]|1[0-2])/(?:0?[1-9]|[12][0-9]|3[01])/(?:19|20)[0-9]{2}"
    r"|(?:19|20)[0-9]{2}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12][0-9]|3[01]))"
    r"(?:[T ][0-9]{2}:[0-9]{2}(?::[0-9]{2})?)?"
)
_AMOUNT = re.compile(
    r"[-(]*(?:\$-?[0-9,]+(?:\.[0-9]+)?|[0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]+)?|[0-9]+(?:\.[0-9]+)?%)\)?"
)
_SEDOL = re.compile(r"[0-9B-DF-HJ-NP-TV-Z]{6}[0-9]")  # May have only two digits
_NUMBER = re.compile(r"-?[0-9]+(?:\.[0-9]+)?")
_ISO_DATE = re.compile(r"\b[0-9]{4}-[0-9]{2}-[0-9]{2}\b")
# An e-mail address, an account number such as 1234-5678, or the end of one, such as ...123
_PERSONAL = re.compile(r"@|[0-9](?:[ -]?[0-9]){6}|(?:\.{3}|…|(?<![Xx*])[Xx*]{2,}-?)[0-9]{3}")

# Columns whose values can change the result, whatever the user does with them. Names as _plain
# writes them, so "Acct #" is "acct"
_ACCOUNT_WORD = (
    r"(?:sub|brokerage|client|customer|trading|investment|ira)*(?:accounts?|acct|acc|ac)"
)
_ACCOUNT = re.compile(
    rf"{_ACCOUNT_WORD}(?:name|number|num|no|nbr|id|nickname|title|registration(?:type)?|holder"
    r"|owner|last4?|and|description|desc|reference|ref|alias|label|suffix|ending(?:in)?)*"
)
_US_DOLLARS = {"usd", "us$"} | {
    f"{country} {dollars}"
    for country in ("us", "u.s.", "united states")
    for dollars in ("dollar", "dollars")
}
_COMPLETED = {"cleared", "complete", "completed", "executed", "filled", "paid", "posted", "settled"}
_TRADE = r"(?:trade|transaction|trans|txn|order|execution|exec|fill|payment|activity)"
_ABOUT = r"(?:code|desc|description)?"
# (names, the only values that may be there besides blanks, what is wrong otherwise)
_ONLY = (
    (
        re.compile(
            r"(?:trade|trading|transaction|trans|txn|settlement|settle|cash|price|amount|net|local"
            r"|base|original|security|account|iso|fees?|commission)?"
            r"(?:currency|ccy|curr)(?:code|iso|type|name)?"
        ),
        _US_DOLLARS,
        "The file has a currency that isn't clearly USD. Only US dollars can be read.",
    ),
    (
        # A state on its own could be a place
        re.compile(rf"(?:{_TRADE}*status|{_TRADE}+state){_ABOUT}"),
        _COMPLETED,
        "The file has a status that doesn't clearly mean a completed trade or payment.",
    ),
    (
        # A trade that is done can still wait for its settlement
        re.compile(rf"{_TRADE}*(?:settlement|settle)(?:status|state){_ABOUT}"),
        _COMPLETED | {"open", "pending", "unsettled"},
        "The file has a settlement status that doesn't clearly mean a trade that was done.",
    ),
)
_ACCOUNT_TYPE = re.compile(rf"{_ACCOUNT_WORD}type(?:{_ABOUT}|name)|typeof{_ACCOUNT_WORD}")
_ONE_ACCOUNT = {"cash", "margin", "short"}  # Types that one account can have together


@dataclass(frozen=True, slots=True)
class KnownLayout:
    """The columns that a bank's code reads."""

    export: str  # Names the file in errors
    columns: tuple[str, ...]
    optional: str  # The description, the only one that a file may lack
    numbers: frozenset[str]  # Quantity, price and money: a mix-up here changes amounts
    other_names: Mapping[str, tuple[str, ...]]  # Only for suggestions; each name for one column
    needs_code: tuple[str, ...]  # Columns that change a result, so they can't just be ignored


@dataclass(frozen=True, slots=True)
class KnownWords:
    """The words for kinds of rows that a bank's code reads."""

    place: int  # Of their column in the known layout
    known: frozenset[str]
    kinds: frozenset[TransactionType]  # What a new kind of row may be: types the code can check
    trades: frozenset[str]  # Of both, those for a plain buy or sale


@dataclass(frozen=True, slots=True)
class ColumnMap:
    """What the user confirmed for one layout of the file. Any other column is ignored."""

    fingerprint: str
    # Our column -> the file's column. None: the user says that the file has no such column
    columns: Mapping[str, str | None] = field(repr=False)
    # A new column of the file -> the label to show its text under
    kept: Mapping[str, str] = field(default_factory=dict, repr=False)


@dataclass(frozen=True, slots=True)
class Question:
    """What to ask the user. A suggestion does nothing until it is in a ColumnMap."""

    headings: tuple[str, ...] = field(repr=False)
    suggested: dict[str, str] = field(repr=False)  # Our column -> the file's column
    # Our columns without a suggestion. The user may answer None only for the optional one
    missing: tuple[str, ...]


class MappingNeededError(ImportFileError):
    """The columns aren't known, and no confirmed mapping is for exactly this layout."""

    def __init__(self, export: str, question: Question) -> None:
        super().__init__(different_columns(export))
        self.question = question


class MappingError(ImportFileError):
    """The mapping is incomplete or wrong. The message is safe to show and to log."""


class WordsNeededError(MappingError):
    """No trade can show whether the renamed columns are right, and there are new words."""

    def __init__(self, words: tuple[str, ...]) -> None:
        super().__init__(
            "No trade has both a known action and a symbol that can be read, so the renamed "
            "columns can't be checked. Match the new words, check the columns for Action and "
            "Symbol, or export a longer period."
        )
        # As in the file, to show to its owner. Without those that can't be matched
        self.words = tuple(filter(can_match, words))


def looks_personal(text: str) -> bool:
    """Whether a column's name may hold an e-mail address or an account number."""
    return bool(_PERSONAL.search(_ISO_DATE.sub(",", text)))


def can_keep(text: str) -> bool:
    """Only text of a known harmless form: a date, an amount, a number of up to six digits, or words
    with at most two digits. Numbers of accounts, people and securities have more."""
    if len(text) > MAX_KEPT or "@" in text or _SEDOL.fullmatch(text):
        return False
    if _DATE.fullmatch(text) or _AMOUNT.fullmatch(text):
        return True
    return sum(map(str.isdigit, text)) <= (6 if _NUMBER.fullmatch(text) else 2)


def can_match(word: str) -> bool:
    """Whether a word for a kind of row has no sign of a description or personal details."""
    return (
        word[:1].isalpha()
        and not _CONTROL.search(word)
        and not _NOT_A_WORD.search(word)
        and not looks_personal(word)
        and can_keep(word)
    )


def fingerprint(headings: Sequence[str]) -> str:
    """Tells layouts apart. A name that looks personal can only be ignored, so it counts as "?"."""
    names = ["?" if looks_personal(name) else name for name in headings]
    return sha256(json.dumps(names).encode()).hexdigest()


def suggest(layout: KnownLayout, headings: Sequence[str]) -> Question:
    """Match equal names, then names that differ in case, spaces and punctuation or are listed in
    `other_names`. A column that two names fit gets no suggestion."""
    count = Counter(headings)
    usable = [name for name in headings if name and count[name] == 1 and not looks_personal(name)]
    suggested = {}
    for column in layout.columns:
        names = {_plain(name) for name in (column, *layout.other_names.get(column, ()))}
        fits = [name for name in usable if name not in layout.columns and _plain(name) in names]
        if column in count:
            fits = [column] if column in usable else []
        if len(fits) == 1:
            suggested[column] = fits[0]
    missing = tuple(name for name in layout.columns if name not in suggested)
    return Question(tuple(headings), suggested, missing)


def map_columns(
    layout: KnownLayout, headings: Sequence[str], lines: list[Line], mapping: ColumnMap | None
) -> list[Line]:
    """The rows in the known layout. A row of the wrong length keeps one: it is still seen as part
    of its day, and the bank's code sends it to review."""
    if sum(map(bool, headings)) < len(layout.columns) - 1:
        raise ImportFileError(different_columns(layout.export))
    if mapping is None or mapping.fingerprint != fingerprint(headings):
        raise MappingNeededError(layout.export, suggest(layout, headings))
    _check_columns(layout, headings, mapping)
    whole = [line.cells for line in lines if len(line.cells) == len(headings)]
    _check_values(headings, whole)
    _check_kept(headings, whole, mapping)
    places = {name: place for place, name in enumerate(headings)}
    sources = [mapping.columns.get(column) for column in layout.columns]
    mapped = []
    for line in lines:
        cells = dict(enumerate(line.cells))
        row = tuple(cells.get(places[name], "") if name else "" for name in sources)
        wrong_length = ("",) if len(cells) != len(headings) else ()
        kept = [] if wrong_length else mapping.kept.items()
        extra = tuple((label, cells[places[name]]) for name, label in kept if cells[places[name]])
        mapped.append(Line(line.number, row + wrong_length, line.cells, extra))
    return mapped


def map_words(bank: KnownWords, lines: list[Line], words: Mapping[str, str]) -> list[Line]:
    """The rows with the words that the user matched: each new word -> the known word that it
    replaces, or our type for a new kind of row. Any other new word is left for review."""
    for word, meaning in words.items():
        _check_word(bank, word, meaning)
    meanings = {(row_hash.word(word), meaning) for word, meaning in words.items()}
    if len(dict(meanings)) < len(meanings):
        raise MappingError("Two spellings of one word are matched to two meanings.")
    kinds: dict[str, TransactionType] = {kind: kind for kind in bank.kinds}
    mapped = []
    for line in lines:
        word = line.cells[bank.place] if len(line.cells) > bank.place else ""
        meaning = words.get(word, "")
        if meaning in bank.known:
            cells = (*line.cells[: bank.place], meaning, *line.cells[bank.place + 1 :])
            original = line.original or line.cells
            line = replace(line, cells=cells, original=original, label=word)
        elif meaning:
            line = replace(line, kind=kinds[meaning])
        mapped.append(line)
    return mapped


def renames_numbers(layout: KnownLayout, mapping: ColumnMap) -> bool:
    return any(mapping.columns[column] != column for column in layout.numbers)


def require_proof(passed: int, failed: int, unread: int) -> None:
    """Stop if the trades don't show that the renamed number columns are the right ones.

    One bad trade doesn't stop a short file, if at least three others pass. `unread` trades have a
    symbol that can't be read, such as a bond's, so they show nothing.
    """
    trades = passed + failed
    if not trades and unread:
        raise MappingError(
            "No trade has a symbol that can be read, so the renamed columns can't be checked. "
            "Check the column for Symbol."
        )
    if not trades:
        raise MappingError(
            "The file has no trades to check the renamed columns with. Export a longer period."
        )
    if trades >= 10:
        enough = passed * 10 >= trades * 9
    else:
        enough = not failed or (failed == 1 and passed >= 3)
    if not enough:
        raise MappingError(
            "Too few trades match quantity x price and fees, "
            "so the columns are probably matched wrongly."
        )


def _check_columns(layout: KnownLayout, headings: Sequence[str], mapping: ColumnMap) -> None:
    if not set(mapping.columns) <= set(layout.columns):
        raise MappingError("The mapping has a field that doesn't exist.")
    count = Counter(headings)
    if layout.optional not in mapping.columns:
        raise MappingError(f"Say which column is {layout.optional}, or that the file has none.")
    for column in layout.columns:
        name = mapping.columns.get(column)
        unclear = column == layout.optional and count[column] > 1  # Then None is the only answer
        if column in count and name != column and not (unclear and name is None):
            raise MappingError(f"{column} always means {column}, so it can't be changed.")
        if not name:
            if column != layout.optional:
                raise MappingError(f"{column} is missing.")
        elif looks_personal(name):
            raise MappingError(f"The name of the column for {column} may hold personal details.")
        elif column == layout.optional and _names_account(name):
            raise MappingError(f"An account can't be matched to {column}.")
        elif count[name] != 1:
            raise MappingError(f"The column for {column} isn't in the file, or is there twice.")
    used = [name for name in mapping.columns.values() if name]
    if len(set(used)) != len(used):
        raise MappingError("One column is matched to two fields.")
    ignored = {_plain(name) for name in headings if name not in used}
    for name in layout.needs_code:
        if _plain(name) in ignored:
            raise MappingError(
                f"The app can't read a separate {name} column yet, "
                "and ignoring it would give wrong results."
            )


def _check_values(headings: Sequence[str], rows: list[tuple[str, ...]]) -> None:
    """Stop if the rows aren't all completed trades in USD in one account. A column whose name isn't
    known can't be checked."""
    for place, name in enumerate(map(_plain, headings)):
        values = {row[place].casefold() for row in rows if row[place]}
        if _ACCOUNT.fullmatch(name) and len(values) > 1:
            raise MappingError("The file has more than one account. Export one account at a time.")
        if _ACCOUNT_TYPE.fullmatch(name) and len(values) > 1 and not values <= _ONE_ACCOUNT:
            raise MappingError(
                "The file has more than one account type, so it may have more than one account. "
                "Only Cash, Margin and Short can be in one file together."
            )
        for names, allowed, message in _ONLY:
            if names.fullmatch(name) and not values <= allowed:
                raise MappingError(message)


def _check_kept(headings: Sequence[str], rows: list[tuple[str, ...]], mapping: ColumnMap) -> None:
    labels = [label.strip().casefold() for label in mapping.kept.values()]
    if len(set(labels)) != len(labels):
        raise MappingError("Two kept columns have the same label.")
    for name, label in mapping.kept.items():
        if headings.count(name) != 1 or name in mapping.columns.values():
            raise MappingError("A kept column isn't in the file, is there twice or is matched.")
        place = headings.index(name)
        if (
            not label.strip()
            or any(map(_NOT_KEPT.search, (name, label)))
            or any(map(_names_account, (name, label)))
            or any(map(looks_personal, (name, label)))
            or len(label) > MAX_KEPT
            or not all(can_keep(cells[place]) for cells in rows)
        ):
            raise MappingError(
                f"Column {place + 1} can't be kept: it may hold a description, personal details "
                "or a security's number."
            )


def _check_word(bank: KnownWords, word: str, meaning: str) -> None:
    if meaning not in bank.known | bank.kinds:
        raise MappingError("A word is matched to a kind of row that can't be read.")
    # Without case, spaces and punctuation, so that "SELL TO OPEN" can't become a plain sell
    same = {known for known in bank.known if _plain(known) == _plain(word)}
    if same and meaning not in same:
        raise MappingError("A known word always keeps its meaning, so it can't be changed.")
    if meaning in bank.trades and _NOT_PLAIN.search(_plain(word)):
        raise MappingError(
            "A word that opens or closes a short position can't be a plain buy or sale."
        )
    if not can_match(word):
        raise MappingError(
            "A word can't be matched: it may hold a description or personal details."
        )


def _names_account(name: str) -> bool:
    plain = _plain(name)
    return "account" in plain or "acct" in plain or bool(_ACCOUNT.fullmatch(plain))


def _plain(name: str) -> str:
    return re.sub(r"[\W_]+", "", name.replace("&", "and")).casefold()
