"""securities: one shared row per instrument (FR-22, FR-56, ADR-0009).

Revision ID: 0006
Revises: 0005
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from api.db.columns import created_at, currency, id_column, not_blank, one_of, positive, quantity
from api.db.rls import set_app_grants

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "securities",
        id_column(),
        # The current symbol. Tickers are reused, so this is never a key: history and matching use
        # security_identifiers, and CUSIP and ISIN are only ever stored there (ADR-0009 rule 10).
        sa.Column("ticker", sa.Text(), nullable=True, index=True),
        sa.Column("figi", sa.Text(), nullable=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("asset_type", sa.Text(), nullable=False),
        sa.Column("exchange", sa.Text(), nullable=True),
        *currency(),
        sa.Column("sic_code", sa.Text(), nullable=True),
        # No default: a forgotten 100 would value an option at a hundredth of its worth.
        quantity("multiplier"),
        sa.Column("occ_symbol", sa.Text(), nullable=True),
        sa.Column(
            "underlying_id", sa.Uuid(), sa.ForeignKey("securities.id"), nullable=True, index=True
        ),
        quantity("strike", nullable=True),
        sa.Column("expiry", sa.Date(), nullable=True),
        sa.Column("option_right", sa.Text(), nullable=True),
        created_at(),
        not_blank("ticker"),
        not_blank("figi"),
        not_blank("name"),
        not_blank("occ_symbol"),
        # An index is only an underlying or a benchmark, such as SPX: nobody holds one.
        one_of("asset_type", "stock", "etf", "fund", "option", "bond", "cash", "crypto", "index"),
        one_of("option_right", "C", "P"),
        positive("multiplier"),
        # A stock saved with an option's 100 would be worth 100 times too much, without an error.
        sa.CheckConstraint(
            "asset_type = 'option' OR multiplier = 1", name="multiplier_one_unless_option"
        ),
        positive("strike"),
        # An option has all five option fields, and nothing else has any.
        sa.CheckConstraint(
            "num_nonnulls(occ_symbol, underlying_id, strike, expiry, option_right)"
            " = CASE WHEN asset_type = 'option' THEN 5 ELSE 0 END",
            name="option_fields",
        ),
    )
    set_app_grants("securities", ("SELECT",))  # Shared: read-only to the app


def downgrade() -> None:
    op.drop_table("securities")
