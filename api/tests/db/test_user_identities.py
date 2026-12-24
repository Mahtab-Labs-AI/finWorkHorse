"""user_identities (ADR-0007): isolated per user as fwh_app. Constraints are in the owner pass."""

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from api.db.session import set_current_user
from api.tests.identities import Person, create_person, unique_claims

pytestmark = pytest.mark.db

# Only auth_resolve_user writes identities, so fwh_app is refused even on its own rows.
WRITES = {
    "insert": (
        "INSERT INTO user_identities (user_id, issuer, subject) VALUES (:a_user, :issuer, :subject)"
    ),
    "hand own to B": "UPDATE user_identities SET user_id = :b_user WHERE user_id = :a_user",
    "update": "UPDATE user_identities SET email = 'x' WHERE user_id = :a_user",
    "delete": "DELETE FROM user_identities WHERE user_id = :a_user",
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
def test_fwh_app_cannot_write_identities(
    app_engine: Engine, a_and_b: tuple[Person, Person], write: str
) -> None:
    a, b = a_and_b
    issuer, subject = unique_claims()
    params = {"a_user": a.user_id, "b_user": b.user_id, "issuer": issuer, "subject": subject}
    with app_engine.connect() as conn:
        set_current_user(conn, a.user_id)
        with pytest.raises(DBAPIError, match="permission denied for table user_identities"):
            conn.execute(text(WRITES[write]), params)


def test_unset_user_sees_no_identities(app_engine: Engine, a_and_b: tuple[Person, Person]) -> None:
    with app_engine.begin() as conn:
        assert conn.execute(text("SELECT count(*) FROM user_identities")).scalar_one() == 0
