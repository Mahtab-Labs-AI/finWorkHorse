"""Saving a file in an account: rows, rows in review, order, lots and the audit log (#297)."""

import json
import random
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import Connection, Engine, text

from api.db.session import set_current_user
from api.importers import save
from api.importers.rows import ParsedFile
from api.importers.save import Saved, SaveRefusedError, find_securities, save_import
from api.importers.schwab import read_schwab
from api.tests.importers.test_schwab import BUY, DIVIDEND, changed, file
from api.tests.owner.holders import Holder, create_account

pytestmark = pytest.mark.owner

FIXTURES = Path(__file__).parents[3] / "fixtures" / "imports" / "save"
TRANSACTIONS = """
    SELECT t.trade_date, t.seq, t.type, t.broker_label, s.ticker, t.qty, t.qty_before, t.price,
           t.amount, t.fees, r.reason
    FROM transactions t LEFT JOIN securities s ON s.id = t.security_id
    LEFT JOIN import_review_rows r ON r.txn_id = t.id
    WHERE t.account_id = :id ORDER BY t.trade_date, t.seq
"""
LOTS = """
    SELECT s.ticker, l.open_date, qty_open, qty_remaining, cost_total, cost_remaining
    FROM lots l JOIN securities s ON s.id = l.security_id JOIN transactions t ON t.id = open_txn_id
    WHERE l.account_id = :id ORDER BY l.open_date, t.seq
"""
FLAGS = """
    SELECT s.ticker, f.reason, f.row_type
    FROM lot_flags f LEFT JOIN securities s ON s.id = f.security_id
    WHERE f.account_id = :id ORDER BY s.ticker NULLS FIRST, f.reason
"""
BATCHES = """SELECT id, file_key, kind, status, row_count, duplicate_count FROM import_batches
             WHERE account_id = :id ORDER BY created_at, id"""
AUDIT = """SELECT before, after FROM audit_log WHERE action = 'import_committed'
           AND entity = 'import_batch' AND entity_id = :id"""
MATCHED = {"Bought": "Buy"}


def select(conn: Connection, sql: str, key: UUID) -> list[list[object]]:
    def plain(value: object) -> object:
        if isinstance(value, Decimal):
            return f"{value.normalize():f}"
        return value if value is None or isinstance(value, int | str | dict) else str(value)

    return [[plain(value) for value in row] for row in conn.execute(text(sql), {"id": key})]


def state(conn: Connection, account_id: UUID) -> list[list[list[object]]]:
    return [select(conn, sql, account_id) for sql in (TRANSACTIONS, LOTS, FLAGS)]


def store(conn: Connection, account_id: UUID, parsed: ParsedFile) -> Saved | None:
    return save_import(conn, account_id, parsed, find_securities(conn, parsed))


def rows(conn: Connection, account_id: UUID, *columns: int) -> list[list[object]]:
    """Some columns of the saved transactions, as TRANSACTIONS orders them."""
    return [[row[column] for column in columns] for row in select(conn, TRANSACTIONS, account_id)]


@pytest.fixture
def account(conn: Connection, a: Holder) -> UUID:
    """An empty account of user A."""
    return create_account(conn, a.user_id)


@pytest.mark.parametrize("case", ["V01", "V02", "V03"])
def test_save_golden(conn: Connection, a: Holder, case: str) -> None:
    expected = json.loads((FIXTURES / case / "expected.json").read_text())
    for order in expected["orders"]:
        account_id = create_account(conn, a.user_id)
        files = [read_schwab((FIXTURES / case / f"{name}.csv").read_bytes()) for name in order]
        for parsed in files:
            assert store(conn, account_id, parsed)
        result = state(conn, account_id)
        assert result == [expected[name] for name in ("transactions", "lots", "flags")], order
        # A second time nothing is written, not even a batch
        batches = select(conn, BATCHES, account_id)
        assert [store(conn, account_id, parsed) for parsed in files] == [None] * len(files)
        assert (state(conn, account_id), select(conn, BATCHES, account_id)) == (result, batches)


def test_overlapping_files_in_any_order_give_the_same_account(conn: Connection, a: Holder) -> None:
    for seed in range(12):
        rng = random.Random(seed)
        history: list[tuple[int, list[str]]] = []
        for qty, day in enumerate(sorted(rng.choices(range(3, 12), k=14)), start=1):
            late = f"06/{day:02}/2026 as of 06/{day - rng.randint(1, 2):02}/2026"
            action, sign = rng.choice([("Buy", "-"), ("Buy", "-"), ("Sell", "")])
            cells = {"action": action, "quantity": str(qty), "amount": f"{sign}${qty * 10}.00"}
            cells |= {"symbol": rng.choice(["ALDX", "GUMX"])}
            row = changed(BUY, date=rng.choice([f"06/{day:02}/2026", late]), **cells)
            history[:0] = [(day, row)] * rng.choice([1, 1, 2])  # Some are equal
        whole = create_account(conn, a.user_id)
        store(conn, whole, read_schwab(file(*(row for _, row in history))))
        parts = [(0, 6), (5, 8), (7, 12)]
        rng.shuffle(parts)
        account_id = create_account(conn, a.user_id)
        for first, last in parts:
            part = [row for day, row in history if first <= day <= last]
            if part:
                store(conn, account_id, read_schwab(file(*part)))
        assert state(conn, account_id) == state(conn, whole), seed


def test_rows_of_one_day_from_different_files_keep_their_order(
    conn: Connection, account: UUID
) -> None:
    sold = changed(BUY, action="Sell", amount="$20.00")
    for part in (file(sold), file(sold, BUY), file(DIVIDEND)):  # The last is without the others
        store(conn, account, read_schwab(part))
    assert rows(conn, account, 1, 2) == [[1, "buy"], [2, "sell"], [3, "dividend"]]
    # A row whose word was matched since then has another hash, but the file still has it
    bought = changed(BUY, action="Bought", symbol="GUMX")
    store(conn, account, read_schwab(file(bought)))
    last = changed(BUY, quantity="4", amount="-$40.00")
    store(conn, account, read_schwab(file(last, bought, DIVIDEND), words=MATCHED))
    assert rows(conn, account, 2) == [["buy"], ["sell"], ["dividend"], ["other"], ["buy"]]
    other = create_account(conn, _owner(conn, account))
    store(conn, other, read_schwab(file(sold, bought)))
    store(conn, other, read_schwab(file(bought, BUY), words=MATCHED))
    assert rows(conn, other, 2) == [["buy"], ["other"], ["sell"]]


def test_the_batch_and_the_audit_log(conn: Connection, account: UUID) -> None:
    store(conn, account, read_schwab(file(DIVIDEND)))
    saved = store(conn, account, read_schwab(file(BUY, DIVIDEND, changed(BUY, action="Odd"))))
    assert saved and (saved.row_count, saved.duplicate_count) == (2, 1)
    batch = [str(saved.batch_id), "not_kept", "transactions", "committed", 2, 1]
    assert select(conn, BATCHES, account)[1] == batch
    after = {"status": "committed", "account_id": str(account), "kind": "transactions"}
    assert select(conn, AUDIT, saved.batch_id) == [[None, after | {"row_count": 2}]]
    sql = "SELECT DISTINCT posted_date FROM transactions WHERE import_batch_id = :id"
    assert select(conn, sql, saved.batch_id) == [["2026-03-02"]]


def test_a_row_in_review_keeps_only_what_is_safe(conn: Connection, account: UUID) -> None:
    option = "ELMX 07/17/2026 20.00 P"
    found = read_schwab(
        file(
            # Its reason is the quantity, and still its action isn't known
            changed(BUY, action="Wire to Jane Example", symbol="000000AA1", quantity="ten"),
            changed(BUY, action="Sell to Open", symbol=option, fees="$0.65", amount="$19.35"),
            changed(BUY, symbol="OAK/WS", price="", amount=""),
            changed(BUY, action="Bought", symbol="", quantity="2"),
        ),
        words=MATCHED,
    )
    assert found.review[0].reason == "unreadable"
    with pytest.raises(SaveRefusedError) as stopped:  # A purchase needs an amount
        store(conn, account, found)
    assert (stopped.value.reason, stopped.value.lines) == ("lines", (4,))
    data = file(
        changed(BUY, action="Wire to Jane Example", symbol="000000AA1", quantity="ten"),
        changed(BUY, action="Sell to Open", symbol=option, fees="$0.65", amount="$19.35"),
        changed(BUY, symbol="OAK/WS", price=""),
        changed(BUY, action="Bought", symbol=""),
    )
    saved = store(conn, account, read_schwab(data, words=MATCHED))
    assert saved and saved.row_count == 4
    sql = """SELECT r.line, t.type, t.broker_label, r.reason, r.symbol, r.qty, r.price, r.fees,
                    t.amount, t.security_id
             FROM import_review_rows r JOIN transactions t ON t.id = r.txn_id
             WHERE r.account_id = :id ORDER BY r.line"""
    assert select(conn, sql, account) == [
        [2, "other", None, "unreadable", None, None, "10", None, "-20", None],
        [3, "other", "Sell to Open", "option", option, "2", "10", "0.65", "19.35", None],
        [4, "other", "Buy", "symbol", "OAK/WS", "2", None, None, "-20", None],
        [5, "other", None, "missing", None, "2", "10", None, "-20", None],
    ]
    everything = "SELECT to_jsonb(t) || coalesce(to_jsonb(r), '{}') FROM transactions t LEFT JOIN"
    everything += " import_review_rows r ON r.txn_id = t.id WHERE t.account_id = :id"
    text_saved = json.dumps(select(conn, everything, account))
    assert not any(part in text_saved for part in ("Jane", "ALDER", "000000AA1", "ten", "Bought"))


def test_a_ticker_that_the_shared_list_cannot_settle(conn: Connection, account: UUID) -> None:
    """VIX is an index there, so nobody can own it."""
    new, old = (
        changed(BUY, action="Reverse Split", symbol="VIX", quantity="3", price="", amount=""),
        "",
    )
    new[3], old = "VIXEN EXAMPLE INC", "VIXEN EXAMPLE XXXREVERSE SPLIT"
    gone = ["03/02/2026", "Reverse Split", "000000CC3", old, "-30", "", "", ""]
    sold = changed(BUY, action="Sold", symbol="VIX", amount="$20.00")
    parsed = read_schwab(file(sold, new, gone, BUY), words={"Sold": "Sell"})
    assert len(parsed.transactions) == 3
    store(conn, account, parsed)
    assert rows(conn, account, 2, 3, 4, 5, 10) == [
        ["buy", "Buy", "ALDX", "2", None],
        ["other", "Reverse Split", None, None, "unclear_ticker"],
        ["other", None, None, None, "unclear_ticker"],
    ]
    sql = "SELECT line, symbol, qty FROM import_review_rows WHERE account_id = :id ORDER BY line"
    assert select(conn, sql, account) == [[2, "VIX", "2"], [3, "VIX", None]]
    assert store(conn, account, parsed) is None


def test_a_row_in_review_is_never_added_twice(conn: Connection, account: UUID) -> None:
    bought = file(changed(BUY, action="Bought"))
    assert store(conn, account, read_schwab(bought))
    assert rows(conn, account, 2, 3) == [["other", None]]
    for words in ({}, MATCHED):  # The user matched the word later
        assert store(conn, account, read_schwab(bought, words=words)) is None
    case = FIXTURES.parent / "compare" / "C02"
    both, apart = (read_schwab((case / f"{name}.csv").read_bytes()) for name in ("first", "second"))
    for order, counts in (((both, apart), (1, 1)), ((apart, both), (3, 0))):
        account_id = create_account(conn, _owner(conn, account))
        found = [store(conn, account_id, parsed) for parsed in order]
        assert [item.row_count if item else 0 for item in found] == [*counts]


def _owner(conn: Connection, account_id: UUID) -> UUID:
    sql = "SELECT user_id FROM accounts WHERE id = :id"
    return UUID(str(conn.execute(text(sql), {"id": account_id}).scalar_one()))


def test_nothing_is_saved_if_the_file_is_refused(
    conn: Connection, account: UUID, a_and_b: tuple[Holder, Holder], monkeypatch: pytest.MonkeyPatch
) -> None:
    store(conn, account, read_schwab(file(BUY)))
    before = state(conn, account), select(conn, BATCHES, account)
    files: Sequence[tuple[str, tuple[int, ...], list[str]]] = [
        ("questions", (2,), changed(BUY, symbol="GUMX")),
        ("lines", (2,), changed(BUY, date="soon")),
        ("too_many", (), DIVIDEND),
    ]
    monkeypatch.setattr(save, "MAX_ROWS", 1)
    for reason, lines, row in files:
        with pytest.raises(SaveRefusedError) as error:
            store(conn, account, read_schwab(file(row)))
        assert (error.value.reason, error.value.lines) == (reason, lines)
    monkeypatch.setattr(save, "MAX_ROWS", 2)
    assert (state(conn, account), select(conn, BATCHES, account)) == before
    assert store(conn, account, read_schwab(file(DIVIDEND)))
    with pytest.raises(LookupError):  # Another user's account
        store(conn, a_and_b[1].account_id, read_schwab(file(DIVIDEND)))


def test_two_saves_at_once_add_the_file_once(app_engine: Engine, a: Holder) -> None:
    parsed = read_schwab(file(BUY, DIVIDEND))
    with app_engine.begin() as conn:
        set_current_user(conn, a.user_id)
        account_id, securities = create_account(conn, a.user_id), find_securities(conn, parsed)

    def once(_: int) -> Saved | None:
        with app_engine.begin() as conn:
            set_current_user(conn, a.user_id)
            return save_import(conn, account_id, parsed, securities)

    with ThreadPoolExecutor(4) as pool:
        found = list(pool.map(once, range(4)))
    assert [item.row_count for item in found if item] == [2]
