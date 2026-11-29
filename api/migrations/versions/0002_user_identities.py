"""user_identities: maps a sign-in token's (iss, sub) to users.id (ADR-0007).

Revision ID: 0002
Revises: 0001
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from api.db.rls import enable_tenant_rls

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "user_identities",
        # Supplied by the application, like users.id; UUIDv7 is decided in #37 PR 2.
        sa.Column("id", sa.Uuid(), primary_key=True),
        # NO ACTION: a user with an identity cannot be deleted until account deletion is specified.
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("issuer", sa.Text(), nullable=False),
        sa.Column("subject", sa.Text(), nullable=False),
        # Refreshed at each sign-in; for display and the allowlist only, never the key.
        sa.Column("email", sa.Text(), nullable=True),
        sa.Column("email_verified", sa.Boolean(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("issuer", "subject"),
        # A missing claim must never become a key that later tokens could match.
        sa.CheckConstraint("issuer <> ''", name="issuer_not_empty"),
        sa.CheckConstraint("subject <> ''", name="subject_not_empty"),
    )
    op.create_index("user_identities_user_id_idx", "user_identities", ["user_id"])
    enable_tenant_rls("user_identities")


def downgrade() -> None:
    op.drop_table("user_identities")
