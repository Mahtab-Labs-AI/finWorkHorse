"""ticker_changes and ticker_change_rows: private to a user, and only added or deleted (FR-47,
ADR-0015)."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from time import monotonic, sleep
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import DBAPIError

from api.db.session import set_current_user
from api.tests.owner.holders import Holder, create_account, insert

pytestmark = pytest.mark.owner

TABLES = ["ticker_changes", "ticker_change_rows"]
DAY = date(2026, 2, 2)


@pytest.fixture
def new_id(owner_engine: Engine) -> UUID:
    """The security with the new ticker."""
    with owner_engine.begin() as conn:
        return insert(conn, "securities", {"name": "N", "asset_type": "stock", "multiplier": 1})


def change(holder: Holder, new_id: UUID, **changes: object) -> dict[str, object]:
    keys = {"user_id": holder.user_id, "old_security_id": holder.security_id}
    return keys | {"new_security_id": new_id, "first_day": DAY} | changes


def bought(conn: Connection, holder: Holder) -> UUID:
    sql = "SELECT id FROM transactions WHERE import_batch_id = :batch"
    return UUID(str(conn.execute(text(sql), {"batch": holder.batch_id}).scalar_one()))


def confirm_row(conn: Connection, holder: Holder, change_id: UUID, **changes: object) -> None:
    row: dict[str, object] = {"user_id": holder.user_id, "account_id": holder.account_id}
    row |= {"change_id": change_id, "txn_id": None} | changes
    row["txn_id"] = row["txn_id"] or bought(conn, holder)
    columns = ", ".join(row)
    values = ", ".join(f":{column}" for column in row)
    conn.execute(text(f"INSERT INTO ticker_change_rows ({columns}) VALUES ({values})"), row)


def save(conn: Connection, holder: Holder, new_id: UUID) -> UUID:
    """A change with one confirmed row, as the user that `conn` is scoped to."""
    change_id = insert(conn, "ticker_changes", change(holder, new_id))
    confirm_row(conn, holder, change_id)
    return change_id


def counts(conn: Connection) -> list[int]:
    return [conn.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() for table in TABLES]


def test_users_are_isolated(conn: Connection, a_and_b: tuple[Holder, Holder], new_id: UUID) -> None:
    a, b = a_and_b
    set_current_user(conn, b.user_id)
    save(conn, b, new_id)
    set_current_user(conn, a.user_id)
    assert counts(conn) == [0, 0]
    for table in TABLES:
        assert conn.execute(text(f"DELETE FROM {table}")).rowcount == 0
    with pytest.raises(DBAPIError, match="row-level security policy"), conn.begin_nested():
        insert(conn, "ticker_changes", change(b, new_id, first_day=date(2026, 3, 3)))
    save(conn, a, new_id)  # The same change as B's isn't in the way
    assert counts(conn) == [1, 1]
    set_current_user(conn, b.user_id)
    assert counts(conn) == [1, 1]


@pytest.mark.parametrize("table", TABLES)
def test_nothing_can_be_edited(conn: Connection, a: Holder, new_id: UUID, table: str) -> None:
    save(conn, a, new_id)
    with pytest.raises(DBAPIError, match=f"permission denied for table {table}"):
        conn.execute(text(f"UPDATE {table} SET created_at = now()"))


def test_another_users_ids_read_like_unknown_ones(
    conn: Connection, a_and_b: tuple[Holder, Holder], new_id: UUID
) -> None:
    """Also if all of B's IDs are guessed: the entry that B has with them must not show."""
    a, b = a_and_b
    set_current_user(conn, b.user_id)
    theirs = {"change_id": save(conn, b, new_id), "txn_id": bought(conn, b)}
    theirs["account_id"] = b.account_id
    set_current_user(conn, a.user_id)
    own = {"change_id": insert(conn, "ticker_changes", change(a, new_id))}
    own |= {"txn_id": bought(conn, a), "account_id": a.account_id}
    parents = {"change_id": "change_id", "txn_id": "txn_id_account_id"}
    parents["account_id"] = "txn_id_account_id"
    for column, key in parents.items():
        for wrong in (theirs[column], uuid4()):
            name = f'"ticker_change_rows_{key}_user_id_fk"'
            with pytest.raises(DBAPIError, match=name), conn.begin_nested():
                confirm_row(conn, a, **own | {column: wrong})
    for ids in (theirs, {column: uuid4() for column in theirs}):
        with pytest.raises(DBAPIError, match="foreign key constraint"), conn.begin_nested():
            confirm_row(conn, a, **ids)
    assert counts(conn) == [1, 0]


def test_a_row_must_be_of_its_account(conn: Connection, a: Holder, new_id: UUID) -> None:
    change_id = insert(conn, "ticker_changes", change(a, new_id))
    other = create_account(conn, a.user_id)
    with pytest.raises(DBAPIError, match="txn_id_account_id_user_id_fk"):
        confirm_row(conn, a, change_id, account_id=other)


def test_changes_that_contradict_each_other_are_refused(
    conn: Connection, a: Holder, new_id: UUID, owner_engine: Engine
) -> None:
    with owner_engine.begin() as owner:
        third = insert(owner, "securities", {"name": "3", "asset_type": "etf", "multiplier": 1})
    insert(conn, "ticker_changes", change(a, new_id))
    for changes, name in (
        ({"new_security_id": third}, "ticker_changes_user_id_old_security_id_first_day_uq"),
        ({"old_security_id": third}, "ticker_changes_user_id_new_security_id_first_day_uq"),
        ({"new_security_id": a.security_id}, "ticker_changes_securities_differ_ck"),
        ({"new_security_id": uuid4(), "first_day": date.min}, "ticker_changes_new_security_id_fk"),
        ({"first_day": None}, "first_day"),
    ):
        with pytest.raises(DBAPIError, match=f'"{name}"'), conn.begin_nested():
            insert(conn, "ticker_changes", change(a, new_id, **changes))
    # A reused ticker on the same day, and the same pair on another day
    insert(conn, "ticker_changes", change(a, a.security_id, old_security_id=third))
    insert(conn, "ticker_changes", change(a, new_id, first_day=date(2026, 3, 3)))


def test_a_row_is_confirmed_once_for_each_change(conn: Connection, a: Holder, new_id: UUID) -> None:
    change_id = save(conn, a, new_id)
    with pytest.raises(DBAPIError, match='"ticker_change_rows_pkey"'), conn.begin_nested():
        confirm_row(conn, a, change_id)
    confirm_row(conn, a, insert(conn, "ticker_changes", change(a, new_id, first_day=date.max)))


# What happens to the entries


def test_undoing_a_change_deletes_its_entries(conn: Connection, a: Holder, new_id: UUID) -> None:
    change_id = save(conn, a, new_id)
    conn.execute(text("DELETE FROM ticker_changes WHERE id = :id"), {"id": change_id})
    assert counts(conn) == [0, 0]
    assert bought(conn, a)


def test_undoing_an_import_keeps_the_change(conn: Connection, a: Holder, new_id: UUID) -> None:
    save(conn, a, new_id)
    undo = "DELETE FROM transactions WHERE import_batch_id = :batch"
    conn.execute(text(undo), {"batch": a.batch_id})
    assert counts(conn) == [1, 0]


def test_an_account_goes_only_after_its_transactions(
    conn: Connection, a: Holder, new_id: UUID
) -> None:
    save(conn, a, new_id)
    delete = [
        text(f"DELETE FROM {table} WHERE {column} = :account")
        for table, column in (
            ("transactions", "account_id"),
            ("import_batches", "account_id"),
            ("accounts", "id"),
        )
    ]
    with pytest.raises(DBAPIError, match="foreign key constraint"), conn.begin_nested():
        conn.execute(delete[-1], {"account": a.account_id})
    assert counts(conn) == [1, 1]
    for statement in delete:
        conn.execute(statement, {"account": a.account_id})
    assert counts(conn) == [1, 0]


def test_a_user_with_a_change_cannot_be_deleted(
    app_engine: Engine, owner_engine: Engine, a: Holder, new_id: UUID
) -> None:
    """As everywhere, until account deletion is specified. The app can't delete a user at all."""
    delete = text("DELETE FROM users WHERE id = :id")
    with app_engine.begin() as conn:
        set_current_user(conn, a.user_id)
        save(conn, a, new_id)
        with pytest.raises(DBAPIError, match="permission denied"), conn.begin_nested():
            conn.execute(delete, {"id": a.user_id})
    with owner_engine.connect() as conn:
        set_current_user(conn, a.user_id)
        keys = "SELECT confdeltype::text FROM pg_constraint WHERE conname = :name"
        name = {"name": "ticker_changes_user_id_fk"}
        assert conn.execute(text(keys), name).scalar_one() == "a"  # NO ACTION
        with pytest.raises(DBAPIError, match="foreign key constraint"):
            conn.execute(delete, {"id": a.user_id})


@pytest.mark.parametrize("parent", ["transactions", "ticker_changes"])
@pytest.mark.parametrize("deleted_first", [True, False])
def test_no_entry_is_left_for_a_deleted_row(
    app_engine: Engine, a: Holder, new_id: UUID, parent: str, deleted_first: bool
) -> None:
    """The row is confirmed while an import or the change is undone. Whoever is second waits."""
    with app_engine.begin() as conn:
        set_current_user(conn, a.user_id)
        change_id, txn_id = insert(conn, "ticker_changes", change(a, new_id)), bought(conn, a)
    parent_id = {"transactions": txn_id, "ticker_changes": change_id}[parent]

    def delete(conn: Connection) -> None:
        conn.execute(text(f"DELETE FROM {parent} WHERE id = :id"), {"id": parent_id})

    def confirm(conn: Connection) -> None:
        confirm_row(conn, a, change_id, txn_id=txn_id)

    def alone(work: Callable[[Connection], None]) -> None:
        with app_engine.begin() as conn:
            set_current_user(conn, a.user_id)
            work(conn)

    first, second = (delete, confirm) if deleted_first else (confirm, delete)
    waiting = text("""SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock'
                      AND datname = current_database()""")
    with ThreadPoolExecutor(1) as pool:
        with app_engine.begin() as conn:
            set_current_user(conn, a.user_id)
            first(conn)
            other = pool.submit(alone, second)
            deadline = monotonic() + 10
            with app_engine.connect() as watcher:
                watcher = watcher.execution_options(isolation_level="AUTOCOMMIT")
                while not watcher.execute(waiting).scalar_one():
                    assert not other.done(), "the second transaction didn't wait"
                    assert monotonic() < deadline
                    sleep(0.02)
        if deleted_first:
            with pytest.raises(DBAPIError, match="foreign key constraint"):
                other.result(timeout=10)
        else:
            other.result(timeout=10)
    with app_engine.begin() as conn:
        set_current_user(conn, a.user_id)
        assert counts(conn)[1] == 0
