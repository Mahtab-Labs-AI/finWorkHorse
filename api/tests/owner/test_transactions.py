"""import_batches and transactions: isolated per user, signed like the API, and safe to re-import
(FR-01, FR-03, ADR-0013).

Only fwh_owner can create a security, so the tests commit one as the owner and then run as fwh_app.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import get_args
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import DBAPIError

from api.db.session import set_current_user
from api.schemas.activity import TransactionType
from api.tests.identities import create_person

pytestmark = pytest.mark.owner

TABLES = ["import_batches", "transactions"]
TRADE_CHECK, SIGN_CHECK = "transactions_trade_fields_ck", "transactions_trade_signs_ck"


def insert(conn: Connection, table: str, values: dict[str, object]) -> UUID:
    columns, params = ", ".join(values), ", ".join(f":{column}" for column in values)
    sql = f"INSERT INTO {table} ({columns}) VALUES ({params}) RETURNING id"
    return UUID(str(conn.execute(text(sql), values).scalar_one()))


@dataclass(frozen=True)
class Holder:
    """A user with one account and one committed import batch."""

    user_id: UUID
    account_id: UUID
    batch_id: UUID
    security_id: UUID

    def batch(self) -> dict[str, object]:
        keys = {"user_id": self.user_id, "account_id": self.account_id}
        return keys | {"file_key": "file", "kind": "transactions", "row_count": 1}

    def buy(self, **changes: object) -> dict[str, object]:
        """10 shares at 25.50 with a 1.00 fee."""
        return {
            "user_id": self.user_id,
            "account_id": self.account_id,
            "import_batch_id": self.batch_id,
            "security_id": self.security_id,
            "type": "buy",
            "trade_date": date(2026, 1, 2),
            "seq": 1,
            "qty": Decimal(10),
            "price": Decimal("25.5"),
            "amount": Decimal(-256),
            "fees": Decimal(1),
            "row_hash": str(uuid4()),
        } | changes

    def rows(self) -> dict[str, dict[str, object]]:
        return {"import_batches": self.batch(), "transactions": self.buy(seq=2)}


def create_account(conn: Connection, user_id: UUID) -> UUID:
    account = {"user_id": user_id, "name": "Main", "broker": "X", "type": "ira"}
    return insert(conn, "accounts", account)


@pytest.fixture
def a_and_b(app_engine: Engine, owner_engine: Engine) -> tuple[Holder, Holder]:
    with owner_engine.begin() as conn:
        stock = {"name": "T", "asset_type": "stock", "multiplier": 1}
        security_id = insert(conn, "securities", stock)

    def create(conn: Connection) -> Holder:
        user_id = create_person(conn).user_id
        account_id, unset = create_account(conn, user_id), uuid4()
        batch_id = insert(
            conn, "import_batches", Holder(user_id, account_id, unset, security_id).batch()
        )
        holder = Holder(user_id, account_id, batch_id, security_id)
        insert(conn, "transactions", holder.buy())
        return holder

    with app_engine.begin() as conn:
        return create(conn), create(conn)


@pytest.fixture
def a(a_and_b: tuple[Holder, Holder]) -> Holder:
    return a_and_b[0]


@pytest.fixture
def conn(app_engine: Engine, a: Holder) -> Iterator[Connection]:
    """fwh_app, scoped to user A, in a transaction that is always rolled back."""
    with app_engine.connect() as connection, connection.begin() as transaction:
        set_current_user(connection, a.user_id)
        yield connection
        transaction.rollback()


@pytest.mark.parametrize("table", TABLES)
def test_users_are_isolated(conn: Connection, a_and_b: tuple[Holder, Holder], table: str) -> None:
    a, b = a_and_b
    owners = text(f"SELECT user_id FROM {table}")
    assert conn.execute(owners).scalars().all() == [a.user_id]
    for write in (f"UPDATE {table} SET user_id = user_id", f"DELETE FROM {table}"):
        assert conn.execute(text(f"{write} WHERE user_id = :b"), {"b": b.user_id}).rowcount == 0
    with pytest.raises(DBAPIError, match="row-level security policy"), conn.begin_nested():
        insert(conn, table, b.rows()[table])
    conn.execute(text("SELECT set_config('app.user_id', '', true)"))
    assert conn.execute(owners).all() == []


@pytest.mark.parametrize("parent", ["another user's", "missing"])
def test_parents_must_belong_to_the_user(
    conn: Connection, a_and_b: tuple[Holder, Holder], parent: str
) -> None:
    a, b = a_and_b
    account = b.account_id if parent == "another user's" else uuid4()
    batch = b.batch_id if parent == "another user's" else uuid4()
    for table, row, key in (
        ("import_batches", a.batch() | {"account_id": account}, "account_id_user_id"),
        ("transactions", a.buy(seq=2, account_id=account, import_batch_id=None), "account_id"),
        ("transactions", a.buy(seq=2, import_batch_id=batch), "import_batch_id"),
    ):
        with pytest.raises(DBAPIError, match=f'"{table}_{key}.*_fk"'), conn.begin_nested():
            insert(conn, table, row)


def test_a_batch_only_holds_rows_of_its_own_account(conn: Connection, a: Holder) -> None:
    # Undoing a batch deletes its rows, so it must never reach another account.
    other = create_account(conn, a.user_id)
    with pytest.raises(DBAPIError, match=r'"transactions_import_batch_id_.*_fk"'):
        insert(conn, "transactions", a.buy(account_id=other))


def test_a_row_is_imported_once_per_account(conn: Connection, a: Holder) -> None:
    other = create_account(conn, a.user_id)
    insert(conn, "transactions", a.buy(seq=2, row_hash="same"))
    insert(conn, "transactions", a.buy(account_id=other, import_batch_id=None, row_hash="same"))
    with pytest.raises(DBAPIError, match='"transactions_account_id_row_hash_uq"'):
        insert(conn, "transactions", a.buy(seq=3, row_hash="same"))


def test_the_order_within_a_day_is_never_a_tie(conn: Connection, a: Holder) -> None:
    insert(conn, "transactions", a.buy(trade_date=date(2026, 1, 3)))
    with pytest.raises(DBAPIError, match='"transactions_account_id_trade_date_seq_uq"'):
        insert(conn, "transactions", a.buy())


def test_a_day_can_be_renumbered_in_one_statement(conn: Connection, a: Holder) -> None:
    # A fuller file can bring a trade that happened before the ones already stored.
    insert(conn, "transactions", a.buy(seq=2))
    conn.execute(text("UPDATE transactions SET seq = seq + 1"))
    insert(conn, "transactions", a.buy(seq=1))


def test_numbers_are_exact_and_defaults_apply(conn: Connection, a: Holder) -> None:
    row = a.buy(seq=2, qty=Decimal("0.12345678"), amount=Decimal("-3.148148"))
    del row["fees"]
    txn_id = insert(conn, "transactions", row)
    sql = text("""SELECT qty, price, amount, fees, currency, accrued_interest, executed_at
                  FROM transactions WHERE id = :id""")
    saved = conn.execute(sql, {"id": txn_id}).one()
    assert [str(value) for value in saved[:5]] == [
        *("0.12345678", "25.50000000", "-3.148148", "0.000000", "USD")
    ]
    assert (tuple(saved[5:]), txn_id.version) == ((None, None), 7)
    status = conn.execute(text("SELECT status FROM import_batches")).scalar_one()
    assert status == "preview"


def test_types_match_the_api_contract(conn: Connection) -> None:
    sql = (
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'transactions_type_ck'"
    )
    definition = conn.execute(text(sql)).scalar_one()
    assert set(re.findall(r"'([^']+)'", definition)) == set(get_args(TransactionType))


CASH = {"security_id": None, "qty": None, "price": None, "fees": Decimal(0)}


@pytest.mark.parametrize(
    "changes",
    [
        {"type": "sell", "qty": Decimal(-10), "amount": Decimal(254)},
        # Fees can be more than a worthless position brings in.
        {"type": "sell_to_close", "qty": Decimal(-1), "price": Decimal(0), "amount": Decimal(-1)},
        {"type": "deposit", "amount": Decimal(100), **CASH},
        {"type": "interest", "amount": Decimal(100), **CASH},
        {"type": "interest", "amount": Decimal(100), "qty": None, "price": None},  # A coupon
        {"type": "split", "price": None, "amount": Decimal(0)},
        {"type": "transfer_in", "qty": Decimal(-1), "amount": Decimal(0)},  # A short position
        # ADR-0013's example, then the same bond at maturity.
        {
            "qty": Decimal(10000),
            "price": Decimal("0.985"),
            "accrued_interest": Decimal(-120),
            "amount": Decimal(-9971),
        },
        {
            "type": "redemption",
            "qty": Decimal(-10000),
            "price": Decimal(1),
            "fees": Decimal(0),
            "accrued_interest": Decimal(200),
            "amount": Decimal(10200),
        },
    ],
)
def test_valid_rows_are_accepted(conn: Connection, a: Holder, changes: dict[str, object]) -> None:
    insert(conn, "transactions", a.buy(seq=2, **changes))


NAN = Decimal("NaN")


@pytest.mark.parametrize(
    ("changes", "constraint"),
    [
        ({"type": "other_type"}, "transactions_type_ck"),
        ({"row_hash": " "}, "transactions_row_hash_not_blank_ck"),
        ({"currency": "EUR"}, "transactions_currency_usd_only_ck"),
        ({"price": Decimal(-1)}, "transactions_price_not_negative_ck"),
        ({"fees": Decimal(-1)}, "transactions_fees_not_negative_ck"),
        ({"security_id": None}, TRADE_CHECK),
        ({"qty": None}, TRADE_CHECK),
        ({"type": "redemption", "qty": None, "amount": Decimal(100)}, TRADE_CHECK),
        # The golden fixtures' form: a sell with a positive quantity, a buy with a positive amount.
        ({"type": "sell", "amount": Decimal(254)}, SIGN_CHECK),
        ({"amount": Decimal(256)}, SIGN_CHECK),
        ({"qty": Decimal(0)}, SIGN_CHECK),
        ({"type": "redemption", "qty": Decimal(-10)}, SIGN_CHECK),
        ({"accrued_interest": Decimal(5)}, "transactions_accrued_interest_ck"),
        (
            {"type": "dividend", "amount": Decimal(9), "accrued_interest": Decimal(5)},
            "transactions_accrued_interest_ck",
        ),
        *(
            ({"type": "other", column: NAN}, "transactions_no_nan_ck")
            for column in ("qty", "price", "amount", "fees")
        ),
        (
            {"type": "sell", "qty": Decimal(-10), "amount": Decimal(9), "accrued_interest": NAN},
            "transactions_no_nan_ck",
        ),
    ],
)
def test_bad_transactions_are_refused(
    conn: Connection, a: Holder, changes: dict[str, object], constraint: str
) -> None:
    with pytest.raises(DBAPIError, match=f'"{constraint}"'):
        insert(conn, "transactions", a.buy(seq=2, **changes))


@pytest.mark.parametrize(
    ("changes", "constraint"),
    [
        ({"kind": "other"}, "kind"),
        ({"status": "other"}, "status"),
        ({"file_key": " "}, "file_key_not_blank"),
        ({"row_count": -1}, "row_count_not_negative"),
    ],
)
def test_bad_batches_are_refused(
    conn: Connection, a: Holder, changes: dict[str, object], constraint: str
) -> None:
    with pytest.raises(DBAPIError, match=f'"import_batches_{constraint}_ck"'):
        insert(conn, "import_batches", a.batch() | changes)
