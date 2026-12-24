"""User A cannot read or write user B's rows as fwh_app (ADR-0009 rule 3, #36 test plan)."""

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from api.db.session import set_current_user
from api.tests.identities import Person, create_person

pytestmark = pytest.mark.db


@pytest.fixture
def users_ab(app_engine: Engine) -> tuple[Person, Person]:
    with app_engine.begin() as conn:
        return create_person(conn), create_person(conn)


def test_a_sees_only_own_row(app_engine: Engine, users_ab: tuple[Person, Person]) -> None:
    a, _ = users_ab
    with app_engine.begin() as conn:
        set_current_user(conn, a.user_id)
        assert conn.execute(text("SELECT id FROM users")).scalars().all() == [a.user_id]


def test_a_can_update_only_own_settings(
    app_engine: Engine, users_ab: tuple[Person, Person]
) -> None:
    a, b = users_ab
    update = text("""UPDATE users SET settings = '{"theme": "dark"}' WHERE id = :id""")
    with app_engine.begin() as conn:
        set_current_user(conn, a.user_id)
        assert conn.execute(update, {"id": b.user_id}).rowcount == 0
        assert conn.execute(update, {"id": a.user_id}).rowcount == 1
    with app_engine.begin() as conn:
        set_current_user(conn, b.user_id)
        assert conn.execute(text("SELECT settings FROM users")).scalar_one() == {}


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO users (id, email) VALUES (:id, 'x@example.test')",
        "UPDATE users SET email = 'x@example.test' WHERE id = :id",
        "DELETE FROM users WHERE id = :id",
    ],
)
def test_fwh_app_cannot_create_delete_or_rename_users(
    app_engine: Engine, users_ab: tuple[Person, Person], statement: str
) -> None:
    a, _ = users_ab
    with app_engine.connect() as conn:
        set_current_user(conn, a.user_id)
        with pytest.raises(DBAPIError, match="permission denied for table users"):
            conn.execute(text(statement), {"id": a.user_id})


def test_unset_user_sees_no_rows(app_engine: Engine, users_ab: tuple[Person, Person]) -> None:
    with app_engine.begin() as conn:
        assert conn.execute(text("SELECT count(*) FROM users")).scalar_one() == 0


def test_reused_connection_forgets_the_previous_user(
    app_engine: Engine, users_ab: tuple[Person, Person]
) -> None:
    # After a SET LOCAL transaction ends, the setting reads as '' on the same connection.
    a, _ = users_ab
    with app_engine.connect() as conn:
        with conn.begin():
            set_current_user(conn, a.user_id)
            assert conn.execute(text("SELECT count(*) FROM users")).scalar_one() == 1
        with conn.begin():
            assert conn.execute(text("SELECT count(*) FROM users")).scalar_one() == 0
