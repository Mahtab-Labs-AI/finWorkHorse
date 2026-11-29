"""user_identities (ADR-0007): isolated per user as fwh_app, unique per (issuer, subject)."""

from dataclasses import dataclass
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import DBAPIError

from api.db.session import set_current_user

pytestmark = pytest.mark.db

RLS_VIOLATION = "row-level security policy"
UNIQUE = 'unique constraint "user_identities_issuer_subject_uq"'
FOREIGN_KEY = 'foreign key constraint "user_identities_user_id_fk"'


@dataclass(frozen=True)
class Person:
    user_id: UUID
    identity_id: UUID
    issuer: str
    subject: str


def _insert_identity(conn: Connection, user_id: UUID, issuer: str, subject: str) -> UUID:
    identity_id = uuid4()
    conn.execute(
        text(
            "INSERT INTO user_identities (id, user_id, issuer, subject, email, email_verified)"
            " VALUES (:id, :user_id, :issuer, :subject, :email, true)"
        ),
        {
            "id": identity_id,
            "user_id": user_id,
            "issuer": issuer,
            "subject": subject,
            "email": f"{user_id}@example.test",
        },
    )
    return identity_id


def _unique_claims() -> tuple[str, str]:
    # The db tests commit their rows, so every test needs an (issuer, subject) of its own.
    return f"https://issuer-{uuid4()}.example.test", str(uuid4())


def _person(engine: Engine) -> Person:
    user_id = uuid4()
    issuer, subject = _unique_claims()
    with engine.begin() as conn:
        set_current_user(conn, user_id)
        conn.execute(
            text("INSERT INTO users (id, email) VALUES (:id, :email)"),
            {"id": user_id, "email": f"{user_id}@example.test"},
        )
        identity_id = _insert_identity(conn, user_id, issuer, subject)
    return Person(user_id, identity_id, issuer, subject)


@pytest.fixture
def a_and_b(app_engine: Engine) -> tuple[Person, Person]:
    return _person(app_engine), _person(app_engine)


def _fails(
    engine: Engine, user_id: UUID, statement: str, params: dict[str, object], match: str
) -> None:
    """Run one statement as user_id inside a transaction that is rolled back; it must fail."""
    with engine.connect() as conn:
        tx = conn.begin()
        set_current_user(conn, user_id)
        with pytest.raises(DBAPIError, match=match):
            conn.execute(text(statement), params)
        tx.rollback()


def test_a_sees_only_own_identity(app_engine: Engine, a_and_b: tuple[Person, Person]) -> None:
    a, _ = a_and_b
    with app_engine.begin() as conn:
        set_current_user(conn, a.user_id)
        assert conn.execute(text("SELECT id FROM user_identities")).scalars().all() == [
            a.identity_id
        ]


def test_a_cannot_update_or_delete_b(app_engine: Engine, a_and_b: tuple[Person, Person]) -> None:
    a, b = a_and_b
    with app_engine.begin() as conn:
        set_current_user(conn, a.user_id)
        update = conn.execute(
            text("UPDATE user_identities SET email = 'x@example.test' WHERE id = :id"),
            {"id": b.identity_id},
        )
        delete = conn.execute(
            text("DELETE FROM user_identities WHERE id = :id"), {"id": b.identity_id}
        )
        assert (update.rowcount, delete.rowcount) == (0, 0)
    with app_engine.begin() as conn:
        set_current_user(conn, b.user_id)
        row = conn.execute(text("SELECT id, email FROM user_identities")).one()
        assert tuple(row) == (b.identity_id, f"{b.user_id}@example.test")


def test_a_cannot_insert_an_identity_for_b(
    app_engine: Engine, a_and_b: tuple[Person, Person]
) -> None:
    a, b = a_and_b
    issuer, subject = _unique_claims()
    _fails(
        app_engine,
        a.user_id,
        "INSERT INTO user_identities (id, user_id, issuer, subject)"
        " VALUES (:id, :user_id, :issuer, :subject)",
        {"id": uuid4(), "user_id": b.user_id, "issuer": issuer, "subject": subject},
        RLS_VIOLATION,
    )


def test_a_cannot_hand_own_identity_to_b(
    app_engine: Engine, a_and_b: tuple[Person, Person]
) -> None:
    a, b = a_and_b
    _fails(
        app_engine,
        a.user_id,
        "UPDATE user_identities SET user_id = :b WHERE id = :id",
        {"b": b.user_id, "id": a.identity_id},
        RLS_VIOLATION,
    )
    with app_engine.begin() as conn:
        set_current_user(conn, a.user_id)
        owner = conn.execute(
            text("SELECT user_id FROM user_identities WHERE id = :id"), {"id": a.identity_id}
        ).scalar_one()
        assert owner == a.user_id


def test_unset_user_sees_no_identities(app_engine: Engine, a_and_b: tuple[Person, Person]) -> None:
    with app_engine.begin() as conn:
        assert conn.execute(text("SELECT count(*) FROM user_identities")).scalar_one() == 0


INSERT_IDENTITY = (
    "INSERT INTO user_identities (id, user_id, issuer, subject)"
    " VALUES (:id, :user_id, :issuer, :subject)"
)


@pytest.mark.parametrize("holder", ["same user", "another user"])
def test_an_identity_belongs_to_one_user_only(
    app_engine: Engine, a_and_b: tuple[Person, Person], holder: str
) -> None:
    # Unique across users, not per user: B can never take A's (issuer, subject).
    a, b = a_and_b
    who = a if holder == "same user" else b
    params = {"id": uuid4(), "user_id": who.user_id, "issuer": a.issuer, "subject": a.subject}
    _fails(app_engine, who.user_id, INSERT_IDENTITY, params, UNIQUE)


@pytest.mark.parametrize("claim", ["issuer", "subject"])
def test_empty_claims_are_refused(
    app_engine: Engine, a_and_b: tuple[Person, Person], claim: str
) -> None:
    a, _ = a_and_b
    issuer, subject = _unique_claims()
    params = {"id": uuid4(), "user_id": a.user_id, "issuer": issuer, "subject": subject}
    params[claim] = ""
    _fails(
        app_engine,
        a.user_id,
        INSERT_IDENTITY,
        params,
        f'check constraint "user_identities_{claim}_not_empty_ck"',
    )


def test_identity_needs_an_existing_user(app_engine: Engine) -> None:
    ghost = uuid4()  # no users row; the setting matches, so only the foreign key can refuse it
    issuer, subject = _unique_claims()
    _fails(
        app_engine,
        ghost,
        "INSERT INTO user_identities (id, user_id, issuer, subject)"
        " VALUES (:id, :user_id, :issuer, :subject)",
        {"id": uuid4(), "user_id": ghost, "issuer": issuer, "subject": subject},
        FOREIGN_KEY,
    )


def test_a_user_with_an_identity_cannot_be_deleted(
    app_engine: Engine, a_and_b: tuple[Person, Person]
) -> None:
    # ON DELETE NO ACTION until account deletion is specified.
    a, _ = a_and_b
    _fails(
        app_engine, a.user_id, "DELETE FROM users WHERE id = :id", {"id": a.user_id}, FOREIGN_KEY
    )
