"""Schwab's transactions export (FR-01, #181), checked against a real export of 1,200 rows.

An action that wasn't in that export goes to review instead of being guessed: options, reinvested
dividends and bank transfers among them.
"""

import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from itertools import groupby, pairwise

from api.importers.mapping import (
    ColumnMap,
    KnownLayout,
    KnownWords,
    MappingError,
    WordsNeededError,
    map_columns,
    map_words,
    renames_numbers,
    require_proof,
)
from api.importers.reader import (
    ImportFileError,
    Line,
    NeedsReviewError,
    check_amount,
    money,
    quantity,
    read_table,
    require_rows,
    us_date,
)
from api.importers.row_hash import Values, joined_hash, row_hashes, row_values, word
from api.importers.rows import SYMBOL, Facts, ImportedTransaction, ParsedFile, Reason, ReviewRow
from api.schemas.activity import TransactionType

READER = "schwab"  # Part of every row_hash, so it can never change
COLUMNS = (
    "Date",
    "Action",
    "Symbol",
    "Description",
    "Quantity",
    "Price",
    "Fees & Comm",
    "Amount",
)
LAYOUT = KnownLayout(
    export="Schwab transactions export",
    columns=COLUMNS,
    optional="Description",  # Without it, splits go to review
    numbers=frozenset({"Quantity", "Price", "Fees & Comm", "Amount"}),
    other_names={
        "Date": ("Posted Date", "Post Date", "Posting Date"),  # Never the trade date
        "Action": ("Transaction Type", "Type"),
        "Symbol": ("Ticker", "Ticker Symbol"),
        "Description": ("Security Description",),
        "Quantity": ("Qty", "Shares"),
        "Price": ("Unit Price",),
        "Fees & Comm": ("Fees", "Commission", "Commissions", "Fees & Commissions"),
        "Amount": ("Net Amount", "Total Amount"),
    },
    needs_code=("Trade Date", "Transaction Date", "Effective Date", "As Of Date"),
)
TRADES: dict[str, TransactionType] = {"Buy": "buy", "Sell": "sell"}
# The type decides which part of the return a row belongs to, never its sign
# (docs/analytics-methodology.md), so a correction has the type of what it corrects.
CASH: dict[str, TransactionType] = {
    "Qualified Dividend": "dividend",
    "Cash Dividend": "dividend",
    "Non-Qualified Div": "dividend",
    "Special Qual Div": "dividend",
    "Return Of Capital": "return_of_capital",
    "Bank Interest": "interest",
    "Bond Interest": "interest",
    "Interest Adj": "interest",
    "ADR Mgmt Fee": "fee",
}
JOURNAL = "Journal"  # Cash moved to or from another account
WITHOUT_SYMBOL = {"Bank Interest"}
# The action of the new shares' row, and of the old shares' row right below it.
SPLITS = {"Reverse Split": "Reverse Split", "Stock Split": "Stock Split Adj"}
SPLIT_WORDS = {word(action) for pair in SPLITS.items() for action in pair}
NEAR = 10  # Of the splits of one day, how many lines apart the two lines of one can be
OPTION_TRADES = ("Buy to Open", "Sell to Open", "Buy to Close", "Sell to Close")
PAID = {word(action) for action in (*TRADES, *CASH, JOURNAL, *OPTION_TRADES, "Cash In Lieu")}
REVIEW: dict[str, Reason] = {
    **dict.fromkeys(OPTION_TRADES, "option"),
    **dict.fromkeys(("Expired", "Assigned", "Exchange or Exercise"), "option"),
    **dict.fromkeys(("Reorganized Issue", "Mandatory Reorg Exc"), "corporate_action"),
    **dict.fromkeys(("Stock Merger", "Spin-off", "Cash In Lieu"), "corporate_action"),
    **dict.fromkeys(("Reverse Split", "Stock Split", "Stock Split Adj"), "split"),
}
WORDS = KnownWords(
    place=COLUMNS.index("Action"),
    known=frozenset({*TRADES, *CASH, JOURNAL, *REVIEW}),
    kinds=frozenset({*TRADES.values(), *CASH.values(), "deposit", "withdrawal"}),
    trades=frozenset({*TRADES, *TRADES.values()}),
)
ZERO = Decimal(0)


@dataclass(frozen=True, slots=True)
class _Row:
    line: int
    trade_date: date
    posted_date: date
    action: str
    label: str  # The action as it came
    kind: TransactionType | None  # Of an action that only the user knows
    symbol: str
    description: str
    qty: Decimal | None
    price: Decimal | None
    fees: Decimal | None
    amount: Decimal | None
    extra: tuple[tuple[str, str], ...]


def read_schwab(
    data: bytes, mapping: ColumnMap | None = None, words: Mapping[str, str] | None = None
) -> ParsedFile:
    """`mapping` is only used for a file whose columns aren't exactly COLUMNS. `words` is used for
    any file, because Schwab can change an action and keep its columns."""
    headings, lines = read_table(data)
    if headings == COLUMNS:
        mapping = None
    else:
        lines = map_columns(LAYOUT, headings, lines, mapping)
    lines = map_words(WORDS, lines, words or {})
    require_rows(lines)
    renamed = mapping is not None and renames_numbers(LAYOUT, mapping)
    try:
        _require_newest_first(lines)
    except ImportFileError:
        if mapping is None or mapping.columns["Date"] == "Date":
            raise
        raise MappingError(
            "The rows aren't newest first, so the column for Date may be matched wrongly."
        ) from None
    if renamed:
        _prove(lines)
    transactions: list[ImportedTransaction] = []
    review: list[ReviewRow] = []
    for _, group in groupby(lines, key=_split_day):
        rows = list(group)
        if splits := _splits(rows):
            transactions += splits
            continue
        for line in rows:
            try:
                item = _transaction(line)
                if mapping:
                    _check_mapped(line, item, renamed)
                transactions.append(item)
            except NeedsReviewError as error:
                cells = line.original or line.cells
                review.append(ReviewRow(line.number, error.reason, cells, None, *_facts(line)))
    meant = {word(new): word(known) for new, known in (words or {}).items() if known in WORDS.known}
    return replace(
        _with_hashes(lines, ParsedFile(list(_in_order(transactions)), review)), words=meant
    )


def _with_hashes(lines: list[Line], parsed: ParsedFile) -> ParsedFile:
    values = {line.number: found for line in lines if (found := _hash_values(line))}
    hashes = row_hashes(READER, values)
    # As they were before the user matched their words
    came = {
        line.number: (*found[:2], word(line.label), *found[3:])
        for line in lines
        if line.label and (found := values.get(line.number))
    }
    earlier = row_hashes(READER, values | came)
    # Another spelling of a matched word isn't matched, but had the same hashes before
    now = {found: values[line] for line, found in came.items()}
    equal = defaultdict(list)
    splits = defaultdict(list)
    for number, own in hashes.items():  # Oldest first
        found = values[number]
        equal[now.get(found, found)].append((number, own, earlier[number]))
        if found[2] in SPLIT_WORDS:
            splits[found[:2]].append(number)
    return ParsedFile(
        [
            replace(item, row_hash=joined_hash(READER, [hashes[line] for line in item.lines]))
            for item in parsed.transactions
        ],
        [replace(row, row_hash=hashes.get(row.line)) for row in parsed.review],
        list(equal.values()),
        {
            joined_hash(READER, [hashes[new], hashes[old]]): (new, old)
            for day in splits.values()
            for place, old in enumerate(day, start=1)
            for new in day[place : place + NEAR]
        },
    )


def _facts(line: Line) -> tuple[Facts | None, bool]:
    """What the row says, and whether it can be saved."""
    if len(line.cells) != len(COLUMNS):
        return None, False
    dates, action, symbol, _, *numbers, amount = line.cells
    try:
        posted, trade = _dates(dates)
    except NeedsReviewError:
        return None, False
    qty, price = (_or_none(quantity, cell) for cell in numbers[:2])
    fees, cash = _or_none(money, numbers[2]), _or_none(money, amount)
    known = symbol if re.fullmatch(SYMBOL, symbol) else None
    facts = Facts(line.label or action, known, trade, posted, qty, price, fees, cash)
    return facts, cash is not None or not (amount or line.kind or word(action) in PAID)


def _or_none(read: Callable[[str], Decimal | None], cell: str) -> Decimal | None:
    try:
        return read(cell)
    except NeedsReviewError:
        return None


def _hash_values(line: Line) -> Values | None:
    if len(line.cells) != len(COLUMNS):
        return None
    dates, action, symbol, _, qty, price, fees, amount = line.cells
    try:
        posted, trade = _dates(dates)
    except NeedsReviewError:
        return None
    return row_values(posted, trade, action, (symbol, qty, price, fees, amount))


def _prove(lines: list[Line]) -> None:
    """Count the trades whose numbers fit, whatever their date and symbol."""
    passed = failed = unread = 0
    unknown: dict[str, None] = {}  # In the file's order
    for line in lines:
        if len(line.cells) != len(COLUMNS):
            continue
        if not _trade_type(line.cells[1], line.kind):
            if line.cells[1] and not line.kind and line.cells[1] not in WORDS.known:
                unknown[line.cells[1]] = None
            continue
        action, symbol = line.cells[1:3]
        try:
            _ticker(symbol or "X")
        except NeedsReviewError:
            unread += 1
            continue
        numbers = replace(line, cells=("01/01/2000", action, "X", "", *line.cells[4:]))
        try:
            _check_mapped(numbers, _transaction(numbers), renamed=True)
            passed += 1
        except NeedsReviewError:
            failed += 1
    if unknown and not passed + failed:
        raise WordsNeededError(tuple(unknown))
    require_proof(passed, failed, unread)


def _check_mapped(line: Line, item: ImportedTransaction, renamed: bool) -> None:
    """What check_amount can't tell. Quantity x price is the same with the two swapped, amount plus
    fees is too, and its allowance of one cent can hide a fee of one cent."""
    qty, price, fees, amount = line.cells[4:]
    if renamed and ("$" in qty or any(cell and "$" not in cell for cell in (price, fees, amount))):
        raise NeedsReviewError("unreadable")
    if item.type in TRADES.values() and item.qty is not None and item.price is not None:
        # One cent off could be a fee that is in another column
        check_amount(item.amount + item.fees, item.qty, item.price, tolerance=ZERO)
    if item.type == "sell" and item.fees > item.amount:
        raise NeedsReviewError("sign")


def _require_newest_first(lines: list[Line]) -> None:
    """The order within a day comes from the file, so a file that was sorted again can't be used."""
    posted = []
    for line in lines:
        if len(line.cells) != len(COLUMNS):
            continue  # A malformed row may have another value in the date column
        try:
            posted.append(us_date(line.cells[0].partition(" as of ")[0]))
        except NeedsReviewError:
            continue  # The row goes to review
    if any(earlier < later for earlier, later in pairwise(posted)):
        raise ImportFileError("The rows must be newest first, as Schwab exports them.")


def _in_order(newest_first: list[ImportedTransaction]) -> Iterator[ImportedTransaction]:
    """Oldest first, numbered within each trade date (ADR-0010 section 6).

    A split takes effect before the market opens, so it comes before that day's trades.
    """
    count: Counter[date] = Counter()
    for item in sorted(
        reversed(newest_first), key=lambda item: (item.trade_date, item.type != "split")
    ):
        count[item.trade_date] += 1
        yield replace(item, seq=count[item.trade_date])


def _dates(text: str) -> tuple[date, date]:
    """The posted date and the trade date."""
    posted, as_of, effective = text.partition(" as of ")
    posted_date = us_date(posted)
    trade_date = us_date(effective) if as_of else posted_date
    if trade_date > posted_date:
        raise NeedsReviewError("unreadable")
    return posted_date, trade_date


def _read(line: Line) -> _Row:
    if len(line.cells) != len(COLUMNS):
        raise NeedsReviewError("columns")
    dates, action, symbol, description, qty, price, fees, amount = line.cells
    posted_date, trade_date = _dates(dates)
    return _Row(
        line=line.number,
        trade_date=trade_date,
        posted_date=posted_date,
        action=action,
        label=line.label or action,
        kind=line.kind,
        symbol=symbol,
        description=description,
        qty=quantity(qty),
        price=quantity(price),
        fees=money(fees),
        amount=money(amount),
        extra=line.extra,
    )


def _transaction(line: Line) -> ImportedTransaction:
    if len(line.cells) == len(COLUMNS) and (reason := REVIEW.get(line.cells[1])):
        raise NeedsReviewError(reason)
    row = _read(line)
    if kind := _trade_type(row.action, row.kind):
        return _trade(row, kind)
    if row.kind or row.action in CASH or row.action == JOURNAL:
        return _cash(row)
    raise NeedsReviewError("unknown_action")


def _trade_type(action: str, kind: TransactionType | None) -> TransactionType | None:
    return kind if kind in TRADES.values() else TRADES.get(action)


def _trade(row: _Row, kind: TransactionType) -> ImportedTransaction:
    symbol = _ticker(row.symbol)
    if row.qty is None or row.price is None or row.amount is None:
        raise NeedsReviewError("missing")
    fees = row.fees or ZERO
    # Before fees, buying never brings cash in and selling never costs any.
    before_fees = row.amount + fees
    fits = before_fees <= 0 if kind == "buy" else before_fees >= 0
    if row.qty <= 0 or row.price < 0 or fees < 0 or not fits:
        raise NeedsReviewError("sign")
    qty = row.qty if kind == "buy" else -row.qty
    check_amount(before_fees, qty, row.price)
    return _make(row, kind, symbol, qty=qty, price=row.price, amount=row.amount, fees=fees)


def _cash(row: _Row) -> ImportedTransaction:
    if row.qty is not None or row.price is not None or row.fees is not None:
        raise NeedsReviewError("unexpected_value")
    if row.amount is None:
        raise NeedsReviewError("missing")
    if row.action == JOURNAL or row.kind in ("deposit", "withdrawal"):
        if row.symbol:
            raise NeedsReviewError("unexpected_value")
        kind: TransactionType = "deposit" if row.amount > 0 else "withdrawal"
        if not row.amount or row.kind not in (None, kind):
            raise NeedsReviewError("sign")
        return _make(row, kind, None, amount=row.amount)
    if row.amount < 0 and (
        row.action == "Bank Interest" or (row.kind == "interest" and not row.symbol)
    ):
        raise NeedsReviewError("sign")  # A charge would be a fee, a reversal would be interest
    if row.kind:
        optional = row.kind in ("interest", "fee") and not row.symbol
        return _make(row, row.kind, None if optional else _ticker(row.symbol), amount=row.amount)
    symbol = None if row.action in WITHOUT_SYMBOL and not row.symbol else _ticker(row.symbol)
    return _make(row, CASH[row.action], symbol, amount=row.amount)


def _split_day(line: Line) -> str | None:
    """The date of a split's row, which groups neighbouring rows. None for any other row."""
    is_split = len(line.cells) > 1 and REVIEW.get(line.cells[1]) == "split"
    return line.cells[0] if is_split else None


def _splits(rows: list[Line]) -> list[ImportedTransaction]:
    """The splits of one day, or none of them if no pair is certain: a row is left over, or two
    pairs have the same ticker, so that neither has all the shares before the split."""
    if _split_day(rows[0]) is None or len(rows) % 2:
        return []
    pairs = [_split(new, old) for new, old in zip(rows[::2], rows[1::2], strict=True)]
    found = [pair for pair in pairs if pair]
    return found if len({pair.symbol for pair in found}) == len(pairs) else []


def _same_name(new: str, old: str) -> bool:
    """The old shares' name is cut short, then has the split's text right behind it:
    ELM GOLD FUXXXREVERSE SPLIT is ELM GOLD FUND. The new name may have more words."""
    name, marker, _ = re.sub(r"XXXREVERSE SPLIT|FORWARD SPLIT", "\n", old).partition("\n")
    words = iter(new.split())
    return bool(marker and name.split()) and all(
        any(word.startswith(part) for word in words) for part in name.split()
    )


def _split(new_line: Line, old_line: Line) -> ImportedTransaction | None:
    """The split in two rows, or None if they aren't clearly one.

    Schwab adds the new shares under the ticker, and right below removes the old ones under a
    nine-character security number. The transaction's quantity is the net change, qty_before is the
    old shares, and its label is the new shares' action.
    """
    if new_line.cells[1] not in SPLITS:
        return None
    try:
        new, old = _read(new_line), _read(old_line)
        symbol = _ticker(new.symbol)
    except NeedsReviewError:
        return None
    values = (new.price, new.fees, new.amount, old.price, old.fees, old.amount)
    if (
        old.action != SPLITS[new.action]
        or (old.trade_date, old.posted_date) != (new.trade_date, new.posted_date)
        or not re.fullmatch(r"[0-9A-Z]{8}[0-9]", old.symbol)
        or not _same_name(new.description, old.description)
        or any(value is not None for value in values)
        or new.qty is None
        or old.qty is None
        or not old.qty < 0 < new.qty
        or (new.qty < -old.qty) != (new.action == "Reverse Split")
    ):
        return None
    made = _make(new, "split", symbol, qty=new.qty + old.qty, amount=ZERO)
    return replace(made, lines=(new.line, old.line), qty_before=-old.qty)


def _ticker(symbol: str) -> str:
    """AAPL as it is, and BRK/B as BRK.B, the spelling that security_for_ticker takes."""
    if not symbol:
        raise NeedsReviewError("missing")
    if not re.fullmatch(r"[A-Z]{1,5}(/[A-Z])?", symbol):
        raise NeedsReviewError("symbol")
    return symbol.replace("/", ".")


def _make(
    row: _Row,
    kind: TransactionType,
    symbol: str | None,
    *,
    amount: Decimal,
    qty: Decimal | None = None,
    price: Decimal | None = None,
    fees: Decimal = ZERO,
) -> ImportedTransaction:
    return ImportedTransaction(
        lines=(row.line,),
        type=kind,
        broker_label=row.label,
        hash_label=row.action,
        row_hash="",  # Set by _with_hashes
        trade_date=row.trade_date,
        posted_date=row.posted_date,
        seq=0,  # Set by _in_order
        symbol=symbol,
        description=row.description,
        qty=qty,
        price=price,
        amount=amount,
        fees=fees,
        extra=row.extra,
    )
