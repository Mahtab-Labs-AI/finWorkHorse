"""Constraints on user_identities, tested as fwh_owner so that fwh_app's grants don't matter."""

from collections.abc import Iterator
from uuid import uuid4

import pytest
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import DBAPIError

from api.db.session import set_current_user
from api.tests.identities import Person, create_person, unique_claims

pytestmark = pytest.mark.owner

UNIQUE = 'unique constraint "user_identities_issuer_subject_uq"'
FOREIGN_KEY = 'foreign key constraint "user_identities_user_id_fk"'
INSERT_IDENTITY = (
    "INSERT INTO user_identities (user_id, issuer, subject) VALUES (:user_id, :issuer, :subject)"
)


@pytest.fixture
def conn(owner_engine: Engine) -> Iterator[Connection]:
    """A transaction that is always rolled back."""
    with owner_engine.connect() as connection, connection.begin() as transaction:
        yield connection
        transaction.rollback()


@pytest.fixture
def a_and_b(conn: Connection) -> tuple[Person, Person]:
    return create_person(conn), create_person(conn)


@pytest.mark.parametrize("holder", ["same user", "another user"])
def test_an_identity_belongs_to_one_user_only(
    conn: Connection, a_and_b: tuple[Person, Person], holder: str
) -> None:
    # Unique across users, not per user: B can never take A's (issuer, subject).
    a, b = a_and_b
    who = a if holder == "same user" else b
    set_current_user(conn, who.user_id)
    params = {"user_id": who.user_id, "issuer": a.issuer, "subject": a.subject}
    with pytest.raises(DBAPIError, match=UNIQUE):
        conn.execute(text(INSERT_IDENTITY), params)


@pytest.mark.parametrize(
    ("claim", "value", "constraint"),
    [
        ("subject", "", "subject_not_empty"),
        ("issuer", "", "issuer_https"),  # CHECKs run in name order, before issuer_not_empty
        ("issuer", "http://idp.example.test", "issuer_https"),
        ("issuer", "accounts.example.test", "issuer_https"),
    ],
)
def test_bad_claims_are_refused(conn: Connection, claim: str, value: str, constraint: str) -> None:
    issuer, subject = unique_claims()
    params = {"user_id": create_person(conn).user_id, "issuer": issuer, "subject": subject}
    with pytest.raises(DBAPIError, match=f'"user_identities_{constraint}_ck"'):
        conn.execute(text(INSERT_IDENTITY), params | {claim: value})


def test_identity_needs_an_existing_user(conn: Connection) -> None:
    ghost = uuid4()  # no users row; the setting matches, so only the foreign key can refuse it
    set_current_user(conn, ghost)
    issuer, subject = unique_claims()
    with pytest.raises(DBAPIError, match=FOREIGN_KEY):
        conn.execute(
            text(INSERT_IDENTITY), {"user_id": ghost, "issuer": issuer, "subject": subject}
        )


def test_a_user_with_an_identity_cannot_be_deleted(conn: Connection) -> None:
    # ON DELETE NO ACTION until account deletion is specified.
    person = create_person(conn)
    with pytest.raises(DBAPIError, match=FOREIGN_KEY):
        conn.execute(text("DELETE FROM users WHERE id = :id"), {"id": person.user_id})
