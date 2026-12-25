"""lot_closures and lot_flags: what each sale closed, and why lots are missing (FR-05, ADR-0014).

Revision ID: 0012
Revises: 0011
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
    not_blank,
    one_of,
    quantity,
    user_id_column,
)
from api.db.rls import enable_tenant_rls

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # The target of the lot_id key below.
    op.create_unique_constraint(None, "lots", ["id", "account_id", "user_id"])
    # Both tables can be rebuilt, so neither stops an import from being undone: their rows go with
    # the transaction. No calc_version has a default, so none can be forgotten.
    op.create_table(
        "lot_closures",
        id_column(),
        user_id_column(),
        sa.Column("account_id", sa.Uuid(), nullable=False, index=True),
        sa.Column("lot_id", sa.Uuid(), nullable=False),
        sa.Column("close_txn_id", sa.Uuid(), nullable=False, index=True),
        # The closing transaction's trade date, or the stock trade's for a paired assignment or
        # exercise, which takes effect on that date (ADR-0014 section 3).
        sa.Column("close_date", sa.Date(), nullable=False),
        quantity("qty"),  # Signed like its lot: negative for a short one
        # Money received and money paid, for long and short lots alike. Proceeds are negative when
        # the fees are more than the sale brought in.
        money("proceeds", nullable=True),
        money("cost", nullable=True),
        # The option premium moved into the shares on assignment or exercise; zero for shares,
        # and null only when the basis is unknown.
        money("premium_carried", nullable=True),
        money("realized_pnl", nullable=True),
        *currency(),
        # Null when there is no gain to date, or the holding period needs review (ADR-0014).
        sa.Column("term", sa.Text(), nullable=True),
        sa.Column("basis_status", sa.Text(), nullable=False),
        sa.Column("calc_version", sa.Integer(), nullable=False),
        created_at(),
        # account_id in both keys: a lot is never closed by another account's sale.
        sa.ForeignKeyConstraint(
            ["lot_id", "account_id", "user_id"],
            ["lots.id", "lots.account_id", "lots.user_id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["close_txn_id", "account_id", "user_id"],
            ["transactions.id", "transactions.account_id", "transactions.user_id"],
            ondelete="CASCADE",
        ),
        # Two rebuilds that overlap would otherwise store every closure twice. The date too: one
        # assignment can pair with stock trades on different dates (ADR-0014 section 3).
        sa.UniqueConstraint("lot_id", "close_txn_id", "close_date"),
        one_of("term", "short", "long"),
        one_of("basis_status", "known", "seeded_from_snapshot", "unknown"),
        sa.CheckConstraint("calc_version > 0", name="calc_version_positive"),
        no_nan("qty", "proceeds", "cost", "premium_carried", "realized_pnl"),
        sa.CheckConstraint("qty <> 0", name="qty_not_zero"),
        sa.CheckConstraint("cost >= 0", name="cost_not_negative"),
        # An unknown basis has no P&L. Any other has every amount, and they add up.
        sa.CheckConstraint(
            "CASE WHEN basis_status = 'unknown' THEN realized_pnl IS NULL"
            " ELSE num_nonnulls(proceeds, cost, premium_carried, realized_pnl) = 4"
            " AND realized_pnl = proceeds - cost - premium_carried END",
            name="realized_pnl",
        ),
    )
    enable_tenant_rls("lot_closures")

    op.create_table(
        "lot_flags",
        id_column(),
        user_id_column(),
        sa.Column("account_id", sa.Uuid(), nullable=False, index=True),
        # Not always the transaction's own: an assigned option also flags its underlying stock.
        # Null when an unsupported row names no security.
        sa.Column(
            "security_id", sa.Uuid(), sa.ForeignKey("securities.id"), nullable=True, index=True
        ),
        sa.Column("txn_id", sa.Uuid(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        # The type of the transaction, so the app can say what made the lots incomplete.
        sa.Column("row_type", sa.Text(), nullable=False),
        # What a trade couldn't match to a lot, and its share of the net amount: negative for money
        # paid, null (never zero) when unknown. Neither is in any closure or P&L.
        quantity("qty_unmatched", nullable=True),
        money("proceeds_unmatched", nullable=True),
        *currency(),
        sa.Column("calc_version", sa.Integer(), nullable=False),
        created_at(),
        sa.ForeignKeyConstraint(
            ["txn_id", "account_id", "user_id"],
            ["transactions.id", "transactions.account_id", "transactions.user_id"],
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("txn_id", "security_id", "reason", postgresql_nulls_not_distinct=True),
        # The last three are for options and short lots (ADR-0014, #62 and #190).
        one_of(
            "reason",
            *("insufficient_lots", "unsupported_type", "unsupported_asset"),
            *("unpaired_event", "unclear_term", "needs_review"),
        ),
        sa.CheckConstraint(
            "security_id IS NOT NULL OR reason = 'unsupported_type'", name="security_known"
        ),
        not_blank("row_type"),
        sa.CheckConstraint("calc_version > 0", name="calc_version_positive"),
        no_nan("qty_unmatched", "proceeds_unmatched"),
        sa.CheckConstraint(
            "CASE WHEN reason = 'insufficient_lots'"
            " THEN qty_unmatched IS NOT NULL AND qty_unmatched > 0"
            " ELSE num_nonnulls(qty_unmatched, proceeds_unmatched) = 0 END",
            name="unmatched",
        ),
    )
    enable_tenant_rls("lot_flags")


def downgrade() -> None:
    op.drop_table("lot_flags")
    op.drop_table("lot_closures")
    op.drop_constraint("lots_id_account_id_user_id_uq", "lots")
