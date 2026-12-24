"""Functions look for types in pg_catalog first and in pg_temp last (#142, ADR-0012 decision 8).

Revision ID: 0010
Revises: 0009
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FUNCTIONS = ("public.uuidv7()", "public.auth_resolve_user(text, text, text)")


def upgrade() -> None:
    # PostgreSQL searches pg_temp first for types unless the path names it, even an empty path.
    for function in FUNCTIONS:
        op.execute(f"ALTER FUNCTION {function} SET search_path = pg_catalog, pg_temp")


def downgrade() -> None:
    for function in FUNCTIONS:
        op.execute(f"ALTER FUNCTION {function} SET search_path = ''")
