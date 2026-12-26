"""The app adds audit entries and reads a user's own, and can never change one (#236)."""

from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import DBAPIError

from api.audit import Entry, Value, record
from api.db.session import set_current_user
from api.tests.identities import create_person
from api.tests.owner.holders import create_account

pytestmark = pytest.mark.db

COLUMNS = "user_id, action, entity, entity_id, before, after"
VALUES = {"action": "edited", "entity": "account", "before": None, "after": "{}"}
INSERT = f"""INSERT INTO audit_log ({COLUMNS})
             VALUES (:user_id, :action, :entity, :entity_id, :before, :after)"""


def new_user(engine: Engine) -> UUID:
    with engine.begin() as conn:
        return create_person(conn).user_id


def edited(entity_id: UUID) -> Entry:
    return Entry("edited", "account", entity_id, after={"type": "ira"})


def count(conn: Connection, entity_id: UUID) -> int:
    found = text("SELECT count(*) FROM audit_log WHERE entity_id = :id")
    return int(conn.execute(found, {"id": entity_id}).scalar_one())


@pytest.fixture
def user_id(app_engine: Engine) -> UUID:
    return new_user(app_engine)


def test_an_entry_is_read_back_as_it_was_written(app_engine: Engine, user_id: UUID) -> None:
    account_id = uuid4()
    before: dict[str, Value] = {"realized_pnl": None, "calc_version": 1}
    after: dict[str, Value] = {"realized_pnl": Decimal("500.000000"), "calc_version": 2}
    with app_engine.begin() as conn:
        set_current_user(conn, user_id)
        record(conn, user_id, Entry("realized_pnl_recalculated", "account", account_id, before))
        changed = Entry("realized_pnl_recalculated", "account", account_id, before, after)
        record(conn, user_id, changed)
        rows = conn.execute(text(f"SELECT {COLUMNS}, at > now() FROM audit_log ORDER BY at")).all()
    key = (user_id, "realized_pnl_recalculated", "account", account_id, before)
    # A closure that is gone has no "after"; an unknown P&L is a null inside it. The time is
    # when the entry was written, not when its transaction began, which may have waited for another.
    assert [tuple(row) for row in rows] == [
        (*key, None, True),
        (*key, {"realized_pnl": "500.000000", "calc_version": 2}, True),
    ]


def test_the_same_entity_id_never_shows_another_users_entry(
    app_engine: Engine, user_id: UUID
) -> None:
    other, shared_id = new_user(app_engine), uuid4()
    with app_engine.begin() as conn:
        set_current_user(conn, other)
        record(conn, other, edited(shared_id))
    with app_engine.begin() as conn:
        assert count(conn, shared_id) == 0  # No user set
        set_current_user(conn, user_id)
        assert count(conn, shared_id) == 0
        record(conn, user_id, edited(shared_id))
        assert count(conn, shared_id) == 1


def test_a_user_cannot_add_an_entry_for_another(app_engine: Engine, user_id: UUID) -> None:
    other = new_user(app_engine)
    with app_engine.connect() as conn:
        set_current_user(conn, user_id)
        with pytest.raises(DBAPIError, match="row-level security policy"):
            record(conn, other, edited(uuid4()))


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE audit_log SET after = '{}'",
        "DELETE FROM audit_log",
        "TRUNCATE audit_log",
        INSERT.replace("(user_id", "(at, user_id").replace("(:user_id", "('2020-01-01', :user_id"),
        INSERT.replace("(user_id", "(id, user_id").replace("(:user_id", "(uuidv7(), :user_id"),
    ],
    ids=["update", "delete", "truncate", "backdate", "choose the id"],
)
def test_the_app_cannot_change_or_backdate_an_entry(
    app_engine: Engine, user_id: UUID, statement: str
) -> None:
    with app_engine.connect() as conn:
        set_current_user(conn, user_id)
        record(conn, user_id, edited(uuid4()))
        with pytest.raises(DBAPIError, match="permission denied for table audit_log"):
            conn.execute(text(statement), VALUES | {"user_id": user_id, "entity_id": uuid4()})


def test_deleting_an_account_keeps_its_entries(app_engine: Engine, user_id: UUID) -> None:
    with app_engine.begin() as conn:
        set_current_user(conn, user_id)
        account_id = create_account(conn, user_id)
        record(conn, user_id, edited(account_id))
        deleted = conn.execute(text("DELETE FROM accounts WHERE id = :id"), {"id": account_id})
        assert deleted.rowcount == 1
        assert count(conn, account_id) == 1


def test_one_transaction_can_write_many_entries(app_engine: Engine, user_id: UUID) -> None:
    account_id = uuid4()
    entries = [edited(account_id)] * 3000
    with app_engine.begin() as conn:
        set_current_user(conn, user_id)
        record(conn, user_id)  # No differences: nothing to write
        assert count(conn, account_id) == 0
        record(conn, user_id, *entries)
    with app_engine.connect() as conn:
        set_current_user(conn, user_id)
        assert count(conn, account_id) == 3000


def test_record_leaves_the_commit_to_the_caller(app_engine: Engine, user_id: UUID) -> None:
    entity_id = uuid4()
    with app_engine.connect() as conn:
        with conn.begin() as transaction:
            set_current_user(conn, user_id)
            record(conn, user_id, edited(entity_id))
            transaction.rollback()
        with conn.begin():
            set_current_user(conn, user_id)
            assert count(conn, entity_id) == 0


def test_an_entry_over_the_size_limit_undoes_the_change_with_it(
    app_engine: Engine, user_id: UUID
) -> None:
    entity_id = uuid4()
    large = Entry("edited", "user", entity_id, after={f"field{n}": "x" * 40 for n in range(100)})
    with (
        pytest.raises(DBAPIError, match='constraint "audit_log_after_size_ck"'),
        app_engine.begin() as conn,
    ):
        set_current_user(conn, user_id)
        conn.execute(text("""UPDATE users SET settings = '{"theme": "dark"}'"""))
        record(conn, user_id, edited(entity_id), large)
    with app_engine.connect() as conn:
        set_current_user(conn, user_id)
        assert conn.execute(text("SELECT settings FROM users")).scalar_one() == {}
        assert count(conn, entity_id) == 0


@pytest.mark.parametrize(
    ("changes", "constraint"),
    [
        ({"action": ""}, "action_format"),
        ({"action": "Edited it"}, "action_format"),
        ({"entity": "a" * 51}, "entity_format"),
        ({"after": "[]"}, "after_object"),
        ({"after": "null"}, "after_object"),
        ({"before": '"text"'}, "before_object"),
        ({"before": f'{{"a": "{"x" * 4096}"}}'}, "before_size"),
        ({"after": None}, "before_or_after"),
    ],
)
def test_the_database_refuses_a_bad_entry(
    app_engine: Engine, user_id: UUID, changes: dict[str, object], constraint: str
) -> None:
    keys = {"user_id": user_id, "entity_id": uuid4()}
    with app_engine.connect() as conn:
        set_current_user(conn, user_id)
        with pytest.raises(DBAPIError, match=f'"audit_log_{constraint}_ck"'):
            conn.execute(text(INSERT), VALUES | keys | changes)
