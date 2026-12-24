"""One place that creates a signed-in person for the db and owner tests."""

from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy import Connection, text

from api.db.session import set_current_user


@dataclass(frozen=True)
class Person:
    user_id: UUID
    identity_id: UUID
    issuer: str
    subject: str
    email: str


def unique_claims() -> tuple[str, str]:
    # The db tests commit their rows, so every test needs an (issuer, subject) of its own.
    return f"https://issuer-{uuid4()}.example.test", str(uuid4())


def create_person(conn: Connection) -> Person:
    """Create a user with one identity; the transaction stays scoped to that user."""
    issuer, subject = unique_claims()
    person = Person(uuid4(), uuid4(), issuer, subject, f"{uuid4()}@example.test")
    set_current_user(conn, person.user_id)
    conn.execute(text("INSERT INTO users (id, email) VALUES (:user_id, :email)"), person.__dict__)
    conn.execute(
        text(
            "INSERT INTO user_identities (id, user_id, issuer, subject, email, email_verified)"
            " VALUES (:identity_id, :user_id, :issuer, :subject, :email, true)"
        ),
        person.__dict__,
    )
    return person
