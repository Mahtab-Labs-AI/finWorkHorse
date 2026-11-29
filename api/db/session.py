"""Per-transaction tenant scope for row-level security (ADR-0009 rule 3, ADR-0011)."""

from uuid import UUID

from sqlalchemy import Connection, text


def set_current_user(conn: Connection, user_id: UUID) -> None:
    """Scope the current transaction to one user: the bindable form of SET LOCAL app.user_id."""
    conn.execute(text("SELECT set_config('app.user_id', :uid, true)"), {"uid": str(user_id)})
