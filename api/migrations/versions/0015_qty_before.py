"""transactions.qty_before: the broker's quantity before a split (#246).

A split's quantity is only the change. If our own shares were used to work out the ratio, missing
history would give a wrong one without a warning. The broker's quantity shows the difference.

Revision ID: 0015
Revises: 0014
"""

from collections.abc import Sequence

from alembic import op

from api.db.columns import quantity

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Signed like the position: negative for a short one. Null for any other type, and when the
    # broker's file doesn't say.
    op.add_column("transactions", quantity("qty_before", nullable=True))
    # A split leaves a position on its side, never at zero. NaN needs its own test: PostgreSQL
    # sorts it above every number.
    op.create_check_constraint(
        "qty_before",
        "transactions",
        "qty_before IS NULL OR (type = 'split' AND qty IS NOT NULL AND qty_before <> 'NaN'"
        " AND qty_before * (qty_before + qty) > 0)",
    )


def downgrade() -> None:
    op.drop_column("transactions", "qty_before")  # Its check goes with it
