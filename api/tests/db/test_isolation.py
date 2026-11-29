"""User A cannot read or write user B's rows as fwh_app (ADR-0009 rule 3, #36 test plan)."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from api.db.session import set_current_user

pytestmark = pytest.mark.db


def _create_user(engine: Engine, user_id: UUID) -> None:
    with engine.begin() as conn:
        set_current_user(conn, user_id)
        conn.execute(
            text("INSERT INTO users (id, email) VALUES (:id, :email)"),
            {"id": user_id, "email": f"{user_id}@example.test"},
        )


@pytest.fixture
def users_ab(app_engine: Engine) -> tuple[UUID, UUID]:
    a, b = uuid4(), uuid4()
    _create_user(app_engine, a)
    _create_user(app_engine, b)
    return a, b


def test_a_sees_only_own_row(app_engine: Engine, users_ab: tuple[UUID, UUID]) -> None:
    a, _ = users_ab
    with app_engine.begin() as conn:
        set_current_user(conn, a)
        assert conn.execute(text("SELECT id FROM users")).scalars().all() == [a]


def test_a_cannot_update_or_delete_b(app_engine: Engine, users_ab: tuple[UUID, UUID]) -> None:
    a, b = users_ab
    with app_engine.begin() as conn:
        set_current_user(conn, a)
        update = conn.execute(
            text("UPDATE users SET email = 'x@example.test' WHERE id = :b"), {"b": b}
        )
        delete = conn.execute(text("DELETE FROM users WHERE id = :b"), {"b": b})
        assert (update.rowcount, delete.rowcount) == (0, 0)
    with app_engine.begin() as conn:
        set_current_user(conn, b)
        assert conn.execute(text("SELECT email FROM users")).scalar_one() == f"{b}@example.test"


def test_a_cannot_insert_a_row_for_someone_else(
    app_engine: Engine, users_ab: tuple[UUID, UUID]
) -> None:
    a, _ = users_ab
    with app_engine.connect() as conn:
        tx = conn.begin()
        set_current_user(conn, a)
        with pytest.raises(DBAPIError, match="row-level security policy"):
            conn.execute(
                text("INSERT INTO users (id, email) VALUES (:id, 'x@example.test')"),
                {"id": uuid4()},
            )
        tx.rollback()


def test_unset_user_sees_no_rows(app_engine: Engine, users_ab: tuple[UUID, UUID]) -> None:
    with app_engine.begin() as conn:
        assert conn.execute(text("SELECT count(*) FROM users")).scalar_one() == 0


def test_reused_connection_forgets_the_previous_user(
    app_engine: Engine, users_ab: tuple[UUID, UUID]
) -> None:
    # After a SET LOCAL transaction ends, the setting reads as '' on the same connection.
    a, _ = users_ab
    with app_engine.connect() as conn:
        with conn.begin():
            set_current_user(conn, a)
            assert conn.execute(text("SELECT count(*) FROM users")).scalar_one() == 1
        with conn.begin():
            assert conn.execute(text("SELECT count(*) FROM users")).scalar_one() == 0
