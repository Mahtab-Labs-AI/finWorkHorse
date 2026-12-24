"""lots: open and closed positions, rebuilt from transactions (FR-05, ADR-0009, ADR-0010).

Revision ID: 0009
Revises: 0008
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from api.db.columns import (
    created_at,
    currency,
    id_column,
    money,
    no_nan,
    one_of,
    quantity,
    user_id_column,
)
from api.db.rls import enable_tenant_rls

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "lots",
        id_column(),
        user_id_column(),
        sa.Column("account_id", sa.Uuid(), nullable=False, index=True),
        sa.Column(
            "security_id", sa.Uuid(), sa.ForeignKey("securities.id"), nullable=False, index=True
        ),
        # Null when seeded from a positions snapshot; the date too, if the snapshot has none.
        sa.Column("open_txn_id", sa.Uuid(), nullable=True, index=True),
        sa.Column("open_date", sa.Date(), nullable=True),
        # Quantities and costs are negative for a short lot, like the API.
        quantity("qty_open"),
        quantity("qty_remaining"),
        money("cost_total", nullable=True),
        money("cost_remaining", nullable=True),
        *currency(),
        sa.Column("basis_status", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        # The CALC_VERSION of the rules that made this row. No default, so none can be forgotten.
        sa.Column("calc_version", sa.Integer(), nullable=False),
        created_at(),
        sa.ForeignKeyConstraint(["account_id", "user_id"], ["accounts.id", "accounts.user_id"]),
        sa.ForeignKeyConstraint(
            ["open_txn_id", "user_id"], ["transactions.id", "transactions.user_id"]
        ),
        sa.UniqueConstraint("id", "user_id"),
        one_of("basis_status", "known", "seeded_from_snapshot", "unknown"),
        one_of("status", "open", "closed"),
        sa.CheckConstraint("calc_version > 0", name="calc_version_positive"),
        no_nan("qty_open", "qty_remaining", "cost_total", "cost_remaining"),
        sa.CheckConstraint(
            "num_nonnulls(cost_total, cost_remaining) = 2"
            " OR (basis_status = 'unknown' AND num_nonnulls(cost_total, cost_remaining) = 0)",
            name="cost_known",
        ),
        sa.CheckConstraint(
            "basis_status <> 'known' OR num_nonnulls(open_txn_id, open_date) = 2",
            name="opening_known",
        ),
        # What remains is between nothing and the whole lot, on the same side.
        sa.CheckConstraint(
            "qty_open <> 0 AND qty_remaining BETWEEN least(qty_open, 0) AND greatest(qty_open, 0)",
            name="quantities",
        ),
        # Closed means that nothing is left, neither quantity nor cost.
        sa.CheckConstraint(
            "(status = 'closed') = (qty_remaining = 0)"
            " AND (status = 'open' OR coalesce(cost_remaining, 0) = 0)",
            name="closed",
        ),
    )
    enable_tenant_rls("lots")


def downgrade() -> None:
    op.drop_table("lots")
