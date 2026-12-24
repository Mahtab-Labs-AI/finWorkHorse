"""security_identifiers: every identifier a security has had, with dates (FR-47, FR-56, ADR-0009).

Revision ID: 0007
Revises: 0006
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from api.db.columns import created_at, id_column, one_of
from api.db.rls import enable_shared_tenant_rls

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # btree_gist lets an exclusion constraint compare text and uuid with =. Its functions stay out
    # of public, where PUBLIC could execute them and the app would see them.
    op.execute("CREATE SCHEMA extensions")
    op.execute("CREATE EXTENSION btree_gist SCHEMA extensions")
    op.create_table(
        "security_identifiers",
        id_column(),
        sa.Column(
            "security_id", sa.Uuid(), sa.ForeignKey("securities.id"), nullable=False, index=True
        ),
        # Null: a public row. The tenant exclusion constraint's index covers user_id.
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("id_type", sa.Text(), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column("exchange", sa.Text(), nullable=True),
        sa.Column("broker", sa.Text(), nullable=True),
        sa.Column("valid_from", sa.Date(), nullable=True),
        sa.Column("valid_to", sa.Date(), nullable=True),  # The first day it no longer applies
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("verified", sa.Boolean(), nullable=False, server_default=sa.false()),
        created_at(),
        one_of(
            "id_type",
            *("TICKER", "FIGI", "OCC"),
            *("CUSIP", "ISIN", "SEDOL", "IBKR_CONID", "BROKER_SYMBOL"),
        ),
        # Licensed and broker identifiers never go on a public row (ADR-0009 rule 10).
        sa.CheckConstraint(
            "(id_type IN ('TICKER', 'FIGI', 'OCC')) = (user_id IS NULL)", name="scope"
        ),
        sa.CheckConstraint(r"value ~ '^\S(.*\S)?$'", name="value_trimmed"),
        # The overlap check compares text exactly, so value, exchange and broker each need one
        # spelling. Some tickers and broker symbols do use lower case, as in ABCpA.
        sa.CheckConstraint(
            "id_type IN ('TICKER', 'BROKER_SYMBOL') OR value = upper(value)", name="value_upper"
        ),
        sa.CheckConstraint("exchange ~ '^[A-Z0-9]+$'", name="exchange_code"),
        # exchange is part of the overlap key, so on any other type it would let one identifier
        # name two securities.
        sa.CheckConstraint(
            "exchange IS NULL OR id_type IN ('TICKER', 'BROKER_SYMBOL')",
            name="exchange_only_on_symbols",
        ),
        # Two brokers may use one symbol for different securities, so broker is in the overlap key.
        sa.CheckConstraint(
            "(id_type = 'BROKER_SYMBOL') = (broker IS NOT NULL)",
            name="broker_only_on_broker_symbols",
        ),
        sa.CheckConstraint("broker ~ '^[a-z][a-z0-9_]*$'", name="broker_code"),
        # Equal dates make an empty range, which overlaps nothing.
        sa.CheckConstraint("valid_from < valid_to", name="dates"),
        one_of("source", "broker_file", "user", "openfigi", "market_data"),
    )
    # Two constraints, because a null user_id never collides with another null.
    for name, key, rows in (
        ("public", "", "user_id IS NULL"),
        ("tenant", "user_id WITH =, ", "user_id IS NOT NULL"),
    ):
        op.execute(
            f"ALTER TABLE security_identifiers ADD CONSTRAINT "
            f"security_identifiers_{name}_no_overlap_excl EXCLUDE USING gist ({key}"
            "id_type WITH =, value WITH =, (coalesce(exchange, '')) WITH =, "
            "(coalesce(broker, '')) WITH =, "
            f"daterange(valid_from, valid_to) WITH &&) WHERE ({rows})"
        )
    enable_shared_tenant_rls("security_identifiers")


def downgrade() -> None:
    op.drop_table("security_identifiers")
    op.execute("DROP EXTENSION btree_gist")
    op.execute("DROP SCHEMA extensions")
