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


def resolve(conn: Connection, issuer: str | None, subject: str | None, email: str | None) -> UUID:
    row = conn.execute(
        text("SELECT public.auth_resolve_user(:issuer, :subject, :email)"),
        {"issuer": issuer, "subject": subject, "email": email},
    )
    return UUID(str(row.scalar_one()))


def create_person(conn: Connection) -> Person:
    """Sign a new user in; the transaction stays scoped to that user."""
    issuer, subject = unique_claims()
    email = f"{uuid4()}@example.test"
    user_id = resolve(conn, issuer, subject, email)
    set_current_user(conn, user_id)
    identity_id = conn.execute(
        text("SELECT id FROM user_identities WHERE user_id = :user_id"), {"user_id": user_id}
    ).scalar_one()
    return Person(user_id, identity_id, issuer, subject, email)
