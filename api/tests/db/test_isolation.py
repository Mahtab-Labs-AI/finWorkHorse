"""User A cannot read or write user B's rows as fwh_app (ADR-0009 rule 3, #36 test plan)."""

from uuid import uuid4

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


def test_a_cannot_update_or_delete_b(app_engine: Engine, users_ab: tuple[Person, Person]) -> None:
    a, b = users_ab
    with app_engine.begin() as conn:
        set_current_user(conn, a.user_id)
        update = conn.execute(
            text("UPDATE users SET email = 'x@example.test' WHERE id = :b"), {"b": b.user_id}
        )
        delete = conn.execute(text("DELETE FROM users WHERE id = :b"), {"b": b.user_id})
        assert (update.rowcount, delete.rowcount) == (0, 0)
    with app_engine.begin() as conn:
        set_current_user(conn, b.user_id)
        assert conn.execute(text("SELECT email FROM users")).scalar_one() == b.email


def test_a_cannot_insert_a_row_for_someone_else(
    app_engine: Engine, users_ab: tuple[Person, Person]
) -> None:
    a, _ = users_ab
    with app_engine.connect() as conn:
        tx = conn.begin()
        set_current_user(conn, a.user_id)
        with pytest.raises(DBAPIError, match="row-level security policy"):
            conn.execute(
                text("INSERT INTO users (id, email) VALUES (:id, 'x@example.test')"),
                {"id": uuid4()},
            )
        tx.rollback()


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
