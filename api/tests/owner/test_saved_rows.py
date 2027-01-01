"""The saved rows that a file is compared with: only those of one account of the user (#51)."""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import Connection, Engine, text

from api.db.session import set_current_user
from api.importers.compare import SavedRow, saved_rows
from api.importers.rows import SYMBOL
from api.tests.owner.holders import Holder, create_account, insert
from api.tests.owner.test_import_review_rows import CASH, review

pytestmark = pytest.mark.owner


def test_only_the_accounts_own_rows(
    conn: Connection, a_and_b: tuple[Holder, Holder], owner_engine: Engine
) -> None:
    a, b = a_and_b
    with owner_engine.begin() as owner:
        ticker = f"T{a.security_id.hex[-6:]}".upper()
        sql = text("UPDATE securities SET ticker = :ticker WHERE id = :id")
        owner.execute(sql, {"id": a.security_id, "ticker": ticker})
    other = create_account(conn, a.user_id)
    insert(conn, "transactions", a.buy(account_id=other, import_batch_id=None))
    day = date(2026, 1, 5)
    conn.execute(text("DELETE FROM transactions WHERE account_id = :a"), {"a": a.account_id})
    insert(conn, "transactions", a.buy(row_hash="one", broker_label="Buy", posted_date=day))
    split = {"type": "split", "qty": Decimal(-9), "qty_before": Decimal(10), "price": None}
    split |= {"seq": 3, "amount": 0, "fees": 0, "row_hash": "three"}
    insert(conn, "transactions", a.buy(**split))
    row = a.buy(**CASH | {"seq": 2, "row_hash": "two", "amount": Decimal(7)})
    txn_id = insert(conn, "transactions", row | {"security_id": a.security_id})
    review(conn, a, txn_id=txn_id)
    cash = {"type": "deposit", "seq": 4, "amount": Decimal(7), "broker_label": "Journal"}
    insert(conn, "transactions", a.buy(**CASH | cash | {"row_hash": "four"}))
    bond = a.buy(**CASH | {"seq": 5, "row_hash": "five"}) | {"security_id": a.security_id}
    review(conn, a, txn_id=insert(conn, "transactions", bond | {"amount": 0}), symbol=None)
    traded, numbers = date(2026, 1, 2), (Decimal(10), Decimal("25.5"), Decimal(1), Decimal(-256))
    nothing = Decimal(0), Decimal(0)
    option = (Decimal(1), Decimal("1.25"), Decimal("0.65"), Decimal(7))
    *others, last = saved_rows(conn, a.account_id)  # In the order of the account
    # Its symbol wasn't saved, and the stock's ticker would hide that
    assert last == SavedRow(None, None, traded, traded, *option[:3], Decimal(0), None, "five")
    assert others == [
        SavedRow("Buy", ticker, traded, day, *numbers, None, "one"),
        # What the file said, not the stock that the option belongs to
        SavedRow(None, "ELMX 07/17/2026 20.00 P", traded, traded, *option, None, "two"),
        SavedRow(None, ticker, traded, traded, Decimal(-9), None, *nothing, Decimal(10), "three"),
        SavedRow("Journal", None, traded, traded, None, None, Decimal(0), Decimal(7), None, "four"),
    ]
    assert len(saved_rows(conn, other)) == 1
    assert saved_rows(conn, b.account_id) == []
    set_current_user(conn, b.user_id)
    assert len(saved_rows(conn, b.account_id)) == 1
    assert saved_rows(conn, a.account_id) == []


def test_the_reader_and_the_database_accept_the_same_symbols(conn: Connection) -> None:
    sql = """SELECT pg_get_constraintdef(oid) FROM pg_constraint
             WHERE conname = 'import_review_rows_symbol_ck'"""
    assert f"^({SYMBOL})$" in conn.execute(text(sql)).scalar_one()
