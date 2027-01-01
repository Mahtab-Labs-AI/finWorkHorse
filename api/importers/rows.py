"""What a broker file is read into: transactions, and the rows that need a person."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Literal

from api.schemas.activity import TransactionType

# Why a row needs a person. The text for each is in MESSAGES. Saving a new one needs a migration.
Reason = Literal[
    "amount_mismatch",
    "columns",
    "corporate_action",
    "missing",
    "option",
    "sign",
    "split",
    "symbol",
    "unclear_ticker",
    "unexpected_value",
    "unknown_action",
    "unreadable",
]

# The symbols that can be saved for a row in review (import_review_rows, migration 0017).
SYMBOL = (
    "[A-Z]{1,5}([/.][A-Z]{1,3}){0,2}"
    "|[A-Z]{1,6}([/.][A-Z])?[0-9]? [0-9]{2}/[0-9]{2}/[0-9]{4} [0-9.,]{1,16} [CP]"
)

# Never quote the file here: messages reach logs, and a cell can hold anything.
MESSAGES: dict[Reason, str] = {
    "amount_mismatch": "The amount doesn't match the quantity, price and fees.",
    "columns": "The row has too few or too many columns.",
    "corporate_action": "Mergers, spin-offs and other reorganizations need to be entered by hand.",
    "missing": "A value that this kind of row needs is empty.",
    "option": "Option rows can't be read yet.",
    "sign": "The quantity, amount or fees don't fit this kind of row.",
    "split": "A split needs two matching rows, one for the new shares and one for the old.",
    "symbol": "The symbol isn't a US ticker. Bonds can't be read yet.",
    "unclear_ticker": "The app can't tell which security has this ticker.",
    "unexpected_value": "The row has a value that this kind of row shouldn't have.",
    "unknown_action": "The importer doesn't know this action.",
    "unreadable": "A date or number can't be read.",
}


@dataclass(frozen=True, slots=True)
class Facts:
    """What a row says, as far as it can be saved, to compare it with a saved row (#51)."""

    label: str | None = field(repr=False)  # The file's word. None for one that wasn't saved
    symbol: str | None  # None also for one that is never saved, such as a CUSIP
    trade_date: date
    posted_date: date
    qty: Decimal | None
    price: Decimal | None
    fees: Decimal | None
    amount: Decimal | None


@dataclass(frozen=True, slots=True)
class ImportedTransaction:
    """One transaction with the stored signs (docs/architecture.md, "Signs and units")."""

    lines: tuple[int, ...]  # The lines of the file it came from; a split has two
    type: TransactionType
    # The broker's own row type, as it came; never the description
    broker_label: str = field(repr=False)
    # The same, or the known word that it replaces: for row_hash (#51), so old rows still match
    hash_label: str = field(repr=False)
    # Whether it is already saved (row_hash.py). Not for a log: the values could be guessed from it
    row_hash: str = field(repr=False)
    trade_date: date  # The effective date, when the broker gives two
    posted_date: date
    seq: int  # Order within the trade date, from 1
    symbol: str | None
    description: str = field(repr=False)
    qty: Decimal | None
    price: Decimal | None
    amount: Decimal
    fees: Decimal
    # The broker's quantity before a split, signed like the position. None for any other row
    qty_before: Decimal | None = None
    # New columns that the user keeps: (label, text). Shown, never used in a calculation
    extra: tuple[tuple[str, str], ...] = field(default=(), repr=False)

    @property
    def facts(self) -> Facts:
        numbers = self.qty, self.price, self.fees, self.amount
        return Facts(self.broker_label, self.symbol, self.trade_date, self.posted_date, *numbers)


@dataclass(frozen=True, slots=True)
class ReviewRow:
    line: int
    reason: Reason
    cells: tuple[str, ...] = field(repr=False)  # As in the file, to show to its owner
    # As for a transaction. None without a readable date, or with other columns
    row_hash: str | None = field(repr=False)
    facts: Facts | None  # None if the dates or columns can't be read
    can_save: bool  # Requires readable dates, the right columns and a valid amount when needed

    @property
    def message(self) -> str:
        return MESSAGES[self.reason]


@dataclass(frozen=True, slots=True)
class ParsedFile:
    """Every line of the file but the header and blank ones is in one of the two lists."""

    transactions: list[ImportedTransaction]  # Oldest first
    review: list[ReviewRow]  # In the file's order
    # Lines that say the same (#51): each with its hash, and the one before its word was matched
    equal: Sequence[Sequence[tuple[int, str, str]]] = field(default=(), repr=False)
    # The hash of each two neighbouring lines that could be one split, read as one or not
    joined: Mapping[str, tuple[int, int]] = field(default_factory=dict, repr=False)
    # The words that the user matched, as row_hash.word writes them, and what they mean
    words: Mapping[str, str] = field(default_factory=dict, repr=False)
