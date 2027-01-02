"""Save a file's new rows in an account, and rebuild its lots (#50, #297).

Both functions work in the caller's transaction and never commit. find_securities gets a short one
of its own, before the save: it locks each ticker for everybody until its transaction ends.

Part 2 of #297 must come before a route calls this: until then, an assigned option doesn't flag its
stock, and a file with an open question is refused.
"""

import sys
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import asdict, replace
from datetime import date
from decimal import Decimal
from typing import Literal, NamedTuple
from uuid import UUID

from sqlalchemy import Connection, text

from api.audit import Entry, Value, record
from api.importers.compare import compare, saved_rows
from api.importers.rows import Facts, ParsedFile, Reason
from api.importers.schwab import WORDS
from api.lots.rebuild import lock_account, rebuild_lots

MAX_ROWS = 5000  # Transactions per account: every save rebuilds all lots while the user waits
ZERO = Decimal(0)
# A file doesn't say what kind of security a ticker is, so each is a stock until #57
FIND = """
    SELECT trade_date, security_for_ticker(:ticker, NULL, 'stock', trade_date)
    FROM unnest(CAST(:days AS date[])) AS trade_date
"""
ADD_BATCH = """
    INSERT INTO import_batches
        (user_id, account_id, file_key, kind, status, row_count, duplicate_count)
    VALUES (:user_id, :account_id, 'not_kept', 'transactions', 'committed', :rows, :duplicates)
    RETURNING id
"""
DAYS = """
    SELECT id, trade_date, type, coalesce(posted_date, trade_date), row_hash
    FROM transactions WHERE account_id = :account_id AND trade_date = ANY(:days) ORDER BY seq
"""
# One statement, because two rows of a day can change places
RENUMBER = """
    UPDATE transactions t SET seq = n.seq
    FROM unnest(CAST(:ids AS uuid[]), CAST(:seqs AS int[])) AS n (id, seq)
    WHERE t.id = n.id AND t.seq <> n.seq
"""
ADD_ROW = """
    INSERT INTO transactions
        (user_id, account_id, import_batch_id, security_id, type, broker_label, trade_date,
         posted_date, seq, qty, qty_before, price, amount, fees, row_hash)
    VALUES (:user_id, :account_id, :batch_id, :security_id, :type, :label, :trade_date,
            :posted_date, :seq, :qty, :qty_before, :price, :amount, :fees, :row_hash)
"""
ADD_REVIEW = """
    INSERT INTO import_review_rows
        (user_id, account_id, txn_id, reason, line, symbol, qty, price, fees)
    VALUES (:user_id, :account_id, :txn_id, :reason, :line, :symbol, :file_qty, :file_price,
            :file_fees)
"""
IDS = "SELECT row_hash, id FROM transactions WHERE import_batch_id = :batch_id"

type Securities = Mapping[tuple[str, date], UUID | None]  # None if a person must decide


class SaveRefusedError(Exception):
    """Nothing was saved. `lines` are those of the file that are the reason."""

    def __init__(self, reason: Literal["lines", "questions", "too_many"], lines: Iterable[int]):
        super().__init__(reason)
        self.reason, self.lines = reason, tuple(lines)


class Saved(NamedTuple):
    batch_id: UUID
    row_count: int
    duplicate_count: int


type _Values = dict[str, object]


def find_securities(conn: Connection, parsed: ParsedFile) -> Securities:
    """The security of each ticker on each trade date of the file. A new one is added."""
    days: defaultdict[str, set[date]] = defaultdict(set)
    for facts in [*(t.facts for t in parsed.transactions), *(r.facts for r in parsed.review)]:
        if facts and facts.symbol:
            days[_ticker(facts.symbol)].add(facts.trade_date)
    return {
        (ticker, day): security_id
        for ticker in sorted(days)  # Two imports that lock the same tickers can't block each other
        for day, security_id in conn.execute(
            text(FIND), {"ticker": ticker, "days": sorted(days[ticker])}
        )
    }


def save_import(
    conn: Connection, account_id: UUID, parsed: ParsedFile, securities: Securities
) -> Saved | None:
    """Save the rows that aren't saved yet, or None if there are none. Nothing is written then."""
    user_id = lock_account(conn, account_id).user_id  # Before reading, so two saves can't both add
    saved = saved_rows(conn, account_id)
    found = compare(parsed, saved)
    if found.stops:
        raise SaveRefusedError("lines", found.stops)
    if found.questions:
        lines = {line for question in found.questions for line in question.lines}
        raise SaveRefusedError("questions", sorted(lines))
    if not found.new:
        return None
    if len(saved) + len(found.new) > MAX_ROWS:
        raise SaveRefusedError("too_many", ())
    wanted = set(found.new)
    new = [row for line, row in _rows(parsed, securities) if line in wanted]
    keys: _Values = {"user_id": user_id, "account_id": account_id}
    counts = {"rows": len(new), "duplicates": len(found.known)}
    batch_id = conn.execute(text(ADD_BATCH), keys | counts).scalar_one()
    keys["batch_id"] = batch_id
    order = _renumber(conn, account_id, parsed, new)
    conn.execute(text(ADD_ROW), [keys | row | {"seq": order[row["row_hash"]]} for row in new])
    # Only for the type `other`, which the database doesn't check
    ids = {row_hash: txn_id for row_hash, txn_id in conn.execute(text(IDS), keys)}
    review = [
        keys | row | {"txn_id": ids[row["row_hash"]]} for row in new if row["type"] == "other"
    ]
    if review:
        conn.execute(text(ADD_REVIEW), review)
    rebuild_lots(conn, account_id)
    after: dict[str, Value] = {"status": "committed", "kind": "transactions"}
    after |= {"account_id": account_id, "row_count": len(new)}
    record(conn, user_id, Entry("import_committed", "import_batch", batch_id, None, after))
    return Saved(batch_id, len(new), len(found.known))


def _ticker(symbol: str) -> str:
    """OAK/B as OAK.B. An option's name or a warrant isn't a ticker, and the database says so."""
    return symbol.replace("/", ".")


def _rows(parsed: ParsedFile, securities: Securities) -> Iterator[tuple[int, _Values]]:
    """Each row of the file that can be saved, by its first line."""
    unclear = {ticker for (ticker, _), security_id in securities.items() if not security_id}
    for item in parsed.transactions:
        line, facts = item.lines[0], item.facts
        if item.symbol in unclear:  # All its rows, because lots from some of them would be wrong
            # As in the file, without our sign. A split has two numbers, so neither is saved
            qty = None if item.qty_before or item.qty is None else abs(item.qty)
            row = _in_review(line, replace(facts, qty=qty), "unclear_ticker")
        else:
            row = asdict(facts) | {"type": item.type, "qty_before": item.qty_before}
            row["security_id"] = item.symbol and securities[item.symbol, item.trade_date]
        yield line, row | {"row_hash": item.row_hash}
    for bad in parsed.review:
        if bad.facts:
            row = _in_review(bad.line, bad.facts, bad.reason)
            if symbol := bad.facts.symbol:
                row["security_id"] = securities[_ticker(symbol), bad.facts.trade_date]
            yield bad.line, row | {"row_hash": bad.row_hash}


def _in_review(line: int, facts: Facts, reason: Reason) -> _Values:
    numbers = {"file_qty": facts.qty, "file_price": facts.price, "file_fees": facts.fees}
    return (
        asdict(facts)
        | numbers
        | {
            "type": "other",
            # Only a word of our own: another one could be private, whatever the reason is
            "label": facts.label if facts.label in WORDS.known else None,
            "security_id": None,
            "qty": None,
            "qty_before": None,
            "price": None,
            "amount": facts.amount or ZERO,
            "fees": ZERO,
            "line": line,
            "reason": reason,
        }
    )


def _renumber(
    conn: Connection, account_id: UUID, parsed: ParsedFile, new: Sequence[_Values]
) -> dict[object, int]:
    """Put each day that gets new rows in order: splits, then by posted date, then as in the file.

    A saved row that isn't in the file, such as an export of one ticker, stays behind the saved row
    that it came after. Returns the place of each row by its hash.
    """
    lines = {row_hash: pair[0] for row_hash, pair in parsed.joined.items()}
    lines |= {before: line for rows in parsed.equal for line, _, before in rows}
    lines |= {own: line for rows in parsed.equal for line, own, _ in rows}
    days = list({row["trade_date"] for row in new})
    rows = [*conn.execute(text(DAYS), {"account_id": account_id, "days": days})]
    names = ("id", "trade_date", "type", "posted_date", "row_hash")
    rows += [tuple(row.get(name) for name in names) for row in new]
    behind: dict[object, int] = {}
    places = {}
    for _, day, kind, posted, row_hash in rows:
        group = day, kind != "split", posted
        if row_hash in lines:
            behind[group] = -lines[row_hash]  # The file is newest first
        # Without such a row it comes first
        places[row_hash] = *group, behind.get(group, -sys.maxsize), row_hash not in lines

    count: Counter[object] = Counter()
    order, saved = {}, {}
    for id_, day, _, _, row_hash in sorted(rows, key=lambda row: places[row[4]]):
        count[day] += 1
        order[row_hash] = count[day]
        if id_:
            saved[id_] = count[day]
    conn.execute(text(RENUMBER), {"ids": list(saved), "seqs": list(saved.values())})
    return order
