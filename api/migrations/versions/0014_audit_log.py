"""audit_log: the app adds entries and reads a user's own, and can never change one (#236).

Revision ID: 0014
Revises: 0013
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from api.db.columns import id_column
from api.db.rls import enable_tenant_rls

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# id and at are missing on purpose: only the database sets them, so no entry can be backdated.
APP_COLUMNS = ("user_id", "action", "entity", "entity_id", "before", "after")
MAX_BYTES = 4096  # An entry is about one change, never a copy of a file


def upgrade() -> None:
    op.create_table(
        "audit_log",
        id_column(),
        # No index of its own: the one below starts with it. NO ACTION on delete, as everywhere,
        # until account deletion is specified.
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("entity", sa.Text(), nullable=False),
        # No foreign key: an entry outlives what it describes, and ON DELETE CASCADE would let the
        # app delete entries by deleting the account they are about.
        sa.Column("entity_id", sa.Uuid(), nullable=False),
        sa.Column("before", postgresql.JSONB(), nullable=True),
        sa.Column("after", postgresql.JSONB(), nullable=True),
        # When the entry was written. now() is when its transaction began, so a change that waited
        # for another one would be logged as the earlier of the two.
        sa.Column(
            "at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.clock_timestamp(),
        ),
        # Only the format: the list of actions is in api/audit.py (ADR-0009 rule 7).
        *(
            sa.CheckConstraint(f"{column} ~ '^[a-z][a-z_]{{0,49}}$'", name=f"{column}_format")
            for column in ("action", "entity")
        ),
        *(
            sa.CheckConstraint(f"jsonb_typeof({column}) = 'object'", name=f"{column}_object")
            for column in ("before", "after")
        ),
        *(
            sa.CheckConstraint(
                f"octet_length({column}::text) <= {MAX_BYTES}", name=f"{column}_size"
            )
            for column in ("before", "after")
        ),
        sa.CheckConstraint("num_nonnulls(before, after) > 0", name="before_or_after"),
        sa.Index(None, "user_id", "entity_id", "at"),
    )
    grants = tuple(f"INSERT ({column})" for column in APP_COLUMNS)
    enable_tenant_rls("audit_log", grants=("SELECT", *grants))


def downgrade() -> None:
    op.drop_table("audit_log")
