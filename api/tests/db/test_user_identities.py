"""user_identities (ADR-0007): isolated per user as fwh_app. Constraints are in the owner pass."""

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from api.db.session import set_current_user
from api.tests.identities import Person, create_person, unique_claims

pytestmark = pytest.mark.db

RLS_VIOLATION = "row-level security policy"
# What A tries on B's behalf, and the error it must give; None means it matches no rows.
WRITES = {
    "insert for B": (
        "INSERT INTO user_identities (user_id, issuer, subject)"
        " VALUES (:b_user, :issuer, :subject)",
        RLS_VIOLATION,
    ),
    "hand own to B": (
        "UPDATE user_identities SET user_id = :b_user WHERE id = :a_identity",
        RLS_VIOLATION,
    ),
    "update B's": ("UPDATE user_identities SET email = 'x' WHERE id = :b_identity", None),
    "delete B's": ("DELETE FROM user_identities WHERE id = :b_identity", None),
}


@pytest.fixture
def a_and_b(app_engine: Engine) -> tuple[Person, Person]:
    with app_engine.begin() as conn:
        return create_person(conn), create_person(conn)


def test_a_sees_only_own_identity(app_engine: Engine, a_and_b: tuple[Person, Person]) -> None:
    a, _ = a_and_b
    with app_engine.begin() as conn:
        set_current_user(conn, a.user_id)
        assert conn.execute(text("SELECT id FROM user_identities")).scalars().all() == [
            a.identity_id
        ]


@pytest.mark.parametrize("write", WRITES)
def test_a_cannot_write_identities_for_b(
    app_engine: Engine, a_and_b: tuple[Person, Person], write: str
) -> None:
    a, b = a_and_b
    statement, error = WRITES[write]
    issuer, subject = unique_claims()
    params: dict[str, object] = {"issuer": issuer, "subject": subject, "b_user": b.user_id}
    params |= {"a_identity": a.identity_id, "b_identity": b.identity_id}
    with app_engine.connect() as conn, conn.begin() as transaction:
        set_current_user(conn, a.user_id)
        if error is None:
            assert conn.execute(text(statement), params).rowcount == 0
            set_current_user(conn, b.user_id)
            row = conn.execute(text("SELECT id, email FROM user_identities")).one()
            assert tuple(row) == (b.identity_id, b.email)
        else:
            with pytest.raises(DBAPIError, match=error):
                conn.execute(text(statement), params)
        transaction.rollback()


def test_unset_user_sees_no_identities(app_engine: Engine, a_and_b: tuple[Person, Person]) -> None:
    with app_engine.begin() as conn:
        assert conn.execute(text("SELECT count(*) FROM user_identities")).scalar_one() == 0
