"""import_review_rows: why an imported row needs a person, private to a user (#50)."""

import re
from datetime import date
from decimal import Decimal
from typing import get_args
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from api.db.session import set_current_user
from api.importers.rows import Reason
from api.tests.owner.holders import Holder, create_account, insert

pytestmark = pytest.mark.owner

VALUES = {"qty": Decimal(1), "price": Decimal("1.25"), "fees": Decimal("0.65")}
CASH = {"security_id": None, "type": "other", "qty": None, "price": None, "fees": 0}


def save(conn: Connection, holder: Holder, **changes: object) -> UUID:
    """A row in review and its transaction, as the user that `conn` is scoped to."""
    row = CASH | {"trade_date": changes.pop("day", date(2026, 1, 3))}
    txn_id = insert(conn, "transactions", holder.buy(**row))
    review(conn, holder, txn_id=txn_id, **changes)
    return txn_id


def review(conn: Connection, holder: Holder, **changes: object) -> None:
    row: dict[str, object] = {
        "user_id": holder.user_id,
        "account_id": holder.account_id,
        "reason": "option",
    }
    row |= {"line": 14, "symbol": "ELMX 07/17/2026 20.00 P"} | VALUES | changes
    values = ", ".join(f":{column}" for column in row)
    conn.execute(text(f"INSERT INTO import_review_rows ({', '.join(row)}) VALUES ({values})"), row)


def saved(conn: Connection) -> list[UUID]:
    return list(conn.execute(text("SELECT txn_id FROM import_review_rows")).scalars())


def test_users_are_isolated(conn: Connection, a_and_b: tuple[Holder, Holder]) -> None:
    a, b = a_and_b
    set_current_user(conn, b.user_id)
    theirs = save(conn, b)
    set_current_user(conn, a.user_id)
    assert saved(conn) == []
    with pytest.raises(DBAPIError, match="row-level security policy"), conn.begin_nested():
        review(conn, b, txn_id=theirs)
    conn.execute(text("DELETE FROM transactions"))  # Only A's own
    own = save(conn, a)
    assert saved(conn) == [own]
    set_current_user(conn, b.user_id)
    assert saved(conn) == [theirs]
    conn.execute(text("SELECT set_config('app.user_id', '', true)"))
    assert saved(conn) == []


@pytest.mark.parametrize(
    "sql", ["UPDATE import_review_rows SET line = 1", "DELETE FROM import_review_rows"]
)
def test_a_row_is_never_changed_or_deleted_alone(conn: Connection, a: Holder, sql: str) -> None:
    """Without it, nothing would say why its transaction isn't counted."""
    save(conn, a)
    with pytest.raises(DBAPIError, match="permission denied for table import_review_rows"):
        conn.execute(text(sql))


def test_a_row_goes_with_its_transaction(conn: Connection, a: Holder) -> None:
    txn_id, other = save(conn, a), save(conn, a, day=date(2026, 1, 4))
    conn.execute(text("DELETE FROM transactions WHERE id = :id"), {"id": txn_id})
    assert saved(conn) == [other]


def test_a_transaction_has_one_row(conn: Connection, a: Holder) -> None:
    txn_id = save(conn, a)
    with pytest.raises(DBAPIError, match='"import_review_rows_pkey"'):
        review(conn, a, txn_id=txn_id)


def test_the_transaction_must_be_the_users_and_of_the_account(
    conn: Connection, a_and_b: tuple[Holder, Holder]
) -> None:
    """Another user's IDs, all guessed, read like unknown ones, also if B has a row with them."""
    a, b = a_and_b
    set_current_user(conn, b.user_id)
    theirs = save(conn, b)
    set_current_user(conn, a.user_id)
    own = insert(conn, "transactions", a.buy(seq=2, **CASH))
    for txn_id, account_id in (
        (theirs, a.account_id),
        (theirs, b.account_id),
        (uuid4(), a.account_id),
        (own, b.account_id),
        (own, create_account(conn, a.user_id)),
    ):
        key = '"import_review_rows_txn_id_account_id_user_id_fk"'
        with pytest.raises(DBAPIError, match=key), conn.begin_nested():
            review(conn, a, txn_id=txn_id, account_id=account_id)


def test_the_reasons_are_the_readers(conn: Connection) -> None:
    """But for a row with other columns: it stops the file."""
    sql = """SELECT pg_get_constraintdef(oid) FROM pg_constraint
             WHERE conname = 'import_review_rows_reason_ck'"""
    found = re.findall(r"'([^']+)'", conn.execute(text(sql)).scalar_one())
    assert set(found) == set(get_args(Reason)) - {"columns"}


@pytest.mark.parametrize(
    "symbol",
    [
        *("ALDX", "OAK/B", "OAK.B", "ALDX/WS", "OAK/PRA", "OAK/WS/A", None),
        *("ELMX 07/17/2026 20.00 P", "ELMX1 07/17/2026 2.5 C", "ELMX 07/17/2026 1,250.00 C"),
        *("OAK/B 07/17/2026 400.00 P", "OAKB 07/17/2026 400.00 P"),  # Both ways to write OAK.B
    ],
)
def test_a_ticker_or_an_option_can_be_saved(
    conn: Connection, a: Holder, symbol: str | None
) -> None:
    save(conn, a, symbol=symbol, qty=None, price=None, fees=None)


@pytest.mark.parametrize(
    "symbol",
    [
        *("000000CC3", "G0000X101", "US0000000000"),  # Two CUSIPs and an ISIN
        *("JANE EXAMPLE", "ELMX JANE", "12345678", "ELMX 1234-5678", "aldx", "=A1", "", " "),
        *("ALDX\n", "ALDX\nJANE", "ELMX 07/17/2026 20.00 P JANE", "ELMX 07/17/2026"),
        *("ALDX/", "ALDX/EXAMPLE", "ELMX JANE 07/17/2026 20.00 P"),
    ],
)
def test_no_other_symbol_can_be_saved(conn: Connection, a: Holder, symbol: str) -> None:
    with pytest.raises(DBAPIError, match='"import_review_rows_symbol_ck"'):
        save(conn, a, symbol=symbol)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"reason": "columns"}, "import_review_rows_reason_ck"),
        ({"reason": "Paid to Jane Example"}, "import_review_rows_reason_ck"),
        ({"reason": None}, "null value"),
        ({"line": 0}, "import_review_rows_line_ck"),
        ({"line": None}, "null value"),
        ({"qty": "Jane Example"}, "invalid input syntax for type numeric"),
        ({"price": Decimal("NaN")}, "import_review_rows_no_nan_ck"),
    ],
)
def test_other_values_are_refused(
    conn: Connection, a: Holder, changes: dict[str, object], message: str
) -> None:
    with pytest.raises(DBAPIError, match=message):
        save(conn, a, **changes)


def test_no_column_invites_private_text(conn: Connection) -> None:
    """The two text columns have a closed set of values and a fixed pattern."""
    sql = """SELECT attname FROM pg_attribute WHERE attrelid = 'import_review_rows'::regclass
             AND attnum > 0 AND NOT attisdropped AND atttypid <> ALL(
                 ARRAY['uuid', 'integer', 'numeric']::regtype[])"""
    assert set(conn.execute(text(sql)).scalars()) == {"reason", "symbol"}
