"""import_batches and transactions: isolated per user, signed like the API, and safe to re-import
(FR-01, FR-03, ADR-0013).

Only fwh_owner can create a security, so the tests commit one as the owner and then run as fwh_app.
"""

import re
from datetime import date
from decimal import Decimal
from typing import get_args
from uuid import uuid4

import pytest
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from api.schemas.activity import TransactionType
from api.tests.owner.holders import Holder, create_account, insert

pytestmark = pytest.mark.owner

TABLES = ["import_batches", "transactions"]
TRADE_CHECK, SIGN_CHECK = "transactions_trade_fields_ck", "transactions_trade_signs_ck"
BEFORE_CHECK = "transactions_qty_before_ck"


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
    sql = text("""SELECT qty, price, amount, fees, currency, accrued_interest, executed_at,
                         broker_label, qty_before
                  FROM transactions WHERE id = :id""")
    saved = conn.execute(sql, {"id": txn_id}).one()
    assert [str(value) for value in saved[:5]] == [
        *("0.12345678", "25.50000000", "-3.148148", "0.000000", "USD")
    ]
    assert (tuple(saved[5:]), txn_id.version) == ((None, None, None, None), 7)
    status = conn.execute(text("SELECT status FROM import_batches")).scalar_one()
    assert status == "preview"


def test_an_import_says_how_many_rows_were_already_saved(conn: Connection, a: Holder) -> None:
    batch = a.batch()
    del batch["duplicate_count"]
    with pytest.raises(DBAPIError, match='null value in column "duplicate_count"'):
        insert(conn, "import_batches", batch)


def test_a_row_is_never_posted_before_its_trade_date(conn: Connection, a: Holder) -> None:
    insert(conn, "transactions", a.buy(seq=2, posted_date=None))  # Not known
    insert(conn, "transactions", a.buy(seq=3, posted_date=date(2026, 1, 2)))
    insert(conn, "transactions", a.buy(seq=4, posted_date=date(2026, 1, 5)))
    with pytest.raises(DBAPIError, match='"transactions_posted_date_ck"'):
        insert(conn, "transactions", a.buy(seq=5, posted_date=date(2026, 1, 1)))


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


NO_TRADE = {"qty": None, "price": None, "fees": Decimal(0)}


@pytest.mark.parametrize(
    "changes",
    [
        {"type": "dividend", "amount": Decimal(-9), "broker_label": "NRA Tax Adj", **NO_TRADE},
        # Tax withheld on bank interest.
        {"type": "interest", "amount": Decimal("-0.24"), "broker_label": "NRA Tax Adj", **CASH},
        # Paid on short shares, then received. The label is made up: no sample shows Schwab's.
        {"type": "dividend", "amount": Decimal(-20), "broker_label": "Payment In Lieu", **NO_TRADE},
        {"type": "dividend", "amount": Decimal(20), "broker_label": "Payment In Lieu", **NO_TRADE},
    ],
)
def test_tax_and_payments_in_lieu_keep_their_sign_and_label(
    conn: Connection, a: Holder, changes: dict[str, object]
) -> None:
    txn_id = insert(conn, "transactions", a.buy(seq=2, **changes))
    sql = text("SELECT type, amount, broker_label FROM transactions WHERE id = :id")
    saved = conn.execute(sql, {"id": txn_id}).one()
    assert tuple(saved) == (changes["type"], changes["amount"], changes["broker_label"])


def test_tax_withheld_is_a_row_of_its_own(conn: Connection, a: Holder) -> None:
    day = {"type": "dividend", "trade_date": date(2026, 1, 5), **NO_TRADE}
    paid = {"amount": Decimal(60), "broker_label": "Cash Dividend"}
    tax = {"amount": Decimal(-9), "broker_label": "NRA Tax Adj"}
    insert(conn, "transactions", a.buy(seq=1, **day, **paid))
    insert(conn, "transactions", a.buy(seq=2, **day, **tax))
    sql = text("SELECT amount FROM transactions WHERE trade_date = :day ORDER BY seq")
    assert conn.execute(sql, {"day": day["trade_date"]}).scalars().all() == [60, -9]


NAN = Decimal("NaN")


def split(before: Decimal, change: Decimal | None) -> dict[str, object]:
    no_money = {"price": None, "amount": Decimal(0), "fees": Decimal(0)}
    return {"type": "split", "qty_before": before, "qty": change, **no_money}


@pytest.mark.parametrize(
    ("before", "change"),
    [("150", "150"), ("60", "-54"), ("0.33333333", "0.16666667"), ("-100", "-100"), ("-60", "54")],
)
def test_a_split_keeps_the_quantity_before_it(
    conn: Connection, a: Holder, before: str, change: str
) -> None:
    txn_id = insert(conn, "transactions", a.buy(seq=2, **split(Decimal(before), Decimal(change))))
    sql = text("SELECT qty_before FROM transactions WHERE id = :id")
    saved = conn.execute(sql, {"id": txn_id}).scalar_one()
    assert str(saved) == f"{Decimal(before):.8f}"


@pytest.mark.parametrize(
    "changes",
    [
        {"qty_before": Decimal(10)},  # A buy
        {"type": "other", "qty_before": Decimal(10)},
        split(Decimal(0), Decimal(10)),
        split(Decimal(10), None),
        split(Decimal(10), Decimal(-10)),  # Nothing left
        split(Decimal(10), Decimal(-11)),  # From long to short
        split(Decimal(-10), Decimal(11)),
        split(NAN, Decimal(10)),
    ],
)
def test_a_quantity_before_that_makes_no_sense_is_refused(
    conn: Connection, a: Holder, changes: dict[str, object]
) -> None:
    with pytest.raises(DBAPIError, match=f'"{BEFORE_CHECK}"'):
        insert(conn, "transactions", a.buy(seq=2, **changes))


@pytest.mark.parametrize(
    ("changes", "constraint"),
    [
        ({"type": "other_type"}, "transactions_type_ck"),
        ({"row_hash": " "}, "transactions_row_hash_not_blank_ck"),
        ({"broker_label": " "}, "transactions_broker_label_not_blank_ck"),
        ({"broker_label": "x" * 101}, "transactions_broker_label_length_ck"),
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
        ({"duplicate_count": -1}, "duplicate_count_not_negative"),
    ],
)
def test_bad_batches_are_refused(
    conn: Connection, a: Holder, changes: dict[str, object], constraint: str
) -> None:
    with pytest.raises(DBAPIError, match=f'"import_batches_{constraint}_ck"'):
        insert(conn, "import_batches", a.batch() | changes)
