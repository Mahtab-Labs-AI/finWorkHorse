"""Accounts, groups and memberships: isolated per user, and never linked across users (FR-04)."""

from dataclasses import dataclass
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import DBAPIError

from api.db.session import set_current_user
from api.tests.identities import create_person

pytestmark = pytest.mark.db

ACCOUNT = "INSERT INTO accounts (user_id, name, broker, type) VALUES (:user_id, 'Main', 'X', 'ira')"
GROUP = "INSERT INTO account_groups (user_id, name) VALUES (:user_id, 'Retirement')"
MEMBER = (
    "INSERT INTO account_group_members (user_id, group_id, account_id)"
    " VALUES (:user_id, :group_id, :account_id)"
)
INSERTS = {"accounts": ACCOUNT, "account_groups": GROUP, "account_group_members": MEMBER}


@dataclass(frozen=True)
class Holder:
    """A user with one account in one group."""

    user_id: UUID
    account_id: UUID
    group_id: UUID


def create_holder(conn: Connection) -> Holder:
    user_id = create_person(conn).user_id
    account_id, group_id = (
        conn.execute(text(f"{insert} RETURNING id"), {"user_id": user_id}).scalar_one()
        for insert in (ACCOUNT, GROUP)
    )
    holder = Holder(user_id, account_id, group_id)
    conn.execute(text(MEMBER), holder.__dict__)
    return holder


@pytest.fixture
def a_and_b(app_engine: Engine) -> tuple[Holder, Holder]:
    with app_engine.begin() as conn:
        return create_holder(conn), create_holder(conn)


def owners(conn: Connection, table: str) -> list[UUID]:
    return list(conn.execute(text(f"SELECT user_id FROM {table}")).scalars())


@pytest.mark.parametrize("table", INSERTS)
def test_a_sees_only_own_rows(
    app_engine: Engine, a_and_b: tuple[Holder, Holder], table: str
) -> None:
    a, _ = a_and_b
    with app_engine.connect() as conn:
        set_current_user(conn, a.user_id)
        assert owners(conn, table) == [a.user_id]


@pytest.mark.parametrize("table", INSERTS)
def test_unset_user_sees_no_rows(
    app_engine: Engine, a_and_b: tuple[Holder, Holder], table: str
) -> None:
    with app_engine.connect() as conn:
        assert owners(conn, table) == []


@pytest.mark.parametrize("table", INSERTS)
def test_a_cannot_insert_a_row_for_b(
    app_engine: Engine, a_and_b: tuple[Holder, Holder], table: str
) -> None:
    a, b = a_and_b
    with app_engine.connect() as conn:
        set_current_user(conn, a.user_id)
        with pytest.raises(DBAPIError, match="row-level security policy"):
            conn.execute(text(INSERTS[table]), b.__dict__)


@pytest.mark.parametrize("table", INSERTS)
def test_a_cannot_update_or_delete_bs_rows(
    app_engine: Engine, a_and_b: tuple[Holder, Holder], table: str
) -> None:
    a, b = a_and_b
    with app_engine.connect() as conn:
        set_current_user(conn, a.user_id)
        for write in (f"UPDATE {table} SET user_id = user_id", f"DELETE FROM {table}"):
            result = conn.execute(text(f"{write} WHERE user_id = :b"), {"b": b.user_id})
            assert result.rowcount == 0
        set_current_user(conn, b.user_id)
        assert owners(conn, table) == [b.user_id]


@pytest.mark.parametrize("parent", ["account_id", "group_id"])
@pytest.mark.parametrize("whose", ["another user's", "missing"])
def test_a_membership_needs_two_parents_of_the_same_user(
    app_engine: Engine, a_and_b: tuple[Holder, Holder], parent: str, whose: str
) -> None:
    # One foreign parent gives the same error whether it is another user's or doesn't exist.
    a, b = a_and_b
    with app_engine.connect() as conn:
        set_current_user(conn, a.user_id)
        conn.execute(text("DELETE FROM account_group_members"))
        foreign = getattr(b, parent) if whose == "another user's" else uuid4()
        with pytest.raises(DBAPIError, match=f'"account_group_members_{parent}_user_id_fk"'):
            conn.execute(text(MEMBER), a.__dict__ | {parent: foreign})


def test_account_defaults(app_engine: Engine, a_and_b: tuple[Holder, Holder]) -> None:
    a, _ = a_and_b
    with app_engine.connect() as conn:
        set_current_user(conn, a.user_id)
        row = conn.execute(text("SELECT lot_method, currency, archived_at FROM accounts")).one()
    assert tuple(row) == ("FIFO", "USD", None)
    assert (a.account_id.version, a.group_id.version) == (7, 7)


@pytest.mark.parametrize(
    ("column", "values"),
    [
        ("type", ["taxable", "ira", "roth", "401k", "hsa"]),
        ("lot_method", ["FIFO", "LIFO", "HIFO", "SPECIFIC_ID", "AVERAGE_COST"]),
    ],
)
def test_account_types_and_lot_methods_are_closed_sets(
    app_engine: Engine, a_and_b: tuple[Holder, Holder], column: str, values: list[str]
) -> None:
    a, _ = a_and_b
    update = text(f"UPDATE accounts SET {column} = :value")
    with app_engine.connect() as conn:
        set_current_user(conn, a.user_id)
        for value in values:
            assert conn.execute(update, {"value": value}).rowcount == 1
        with pytest.raises(DBAPIError, match=f'"accounts_{column}_ck"'):
            conn.execute(update, {"value": "other"})


@pytest.mark.parametrize(
    ("table", "column", "value", "constraint"),
    [
        ("accounts", "name", " ", "accounts_name_not_blank_ck"),
        ("accounts", "broker", " ", "accounts_broker_not_blank_ck"),
        ("account_groups", "name", " ", "account_groups_name_not_blank_ck"),
        ("accounts", "currency", "usd", "accounts_currency_format_ck"),
        ("accounts", "currency", "EUR", "accounts_currency_usd_only_ck"),
    ],
)
def test_blank_names_and_other_currencies_are_refused(
    app_engine: Engine,
    a_and_b: tuple[Holder, Holder],
    table: str,
    column: str,
    value: str,
    constraint: str,
) -> None:
    a, _ = a_and_b
    with app_engine.connect() as conn:
        set_current_user(conn, a.user_id)
        with pytest.raises(DBAPIError, match=f'"{constraint}"'):
            conn.execute(text(f"UPDATE {table} SET {column} = :value"), {"value": value})


@pytest.mark.parametrize(
    ("deleted", "kept"), [("accounts", "account_groups"), ("account_groups", "accounts")]
)
def test_deleting_a_group_or_account_removes_only_its_memberships(
    app_engine: Engine, a_and_b: tuple[Holder, Holder], deleted: str, kept: str
) -> None:
    a, b = a_and_b
    with app_engine.connect() as conn:
        set_current_user(conn, a.user_id)
        assert conn.execute(text(f"DELETE FROM {deleted}")).rowcount == 1
        assert owners(conn, "account_group_members") == []
        assert owners(conn, kept) == [a.user_id]
        set_current_user(conn, b.user_id)
        assert owners(conn, "account_group_members") == [b.user_id]
