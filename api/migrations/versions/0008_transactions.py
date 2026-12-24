"""import_batches and transactions (FR-01, FR-03, FR-44, ADR-0010, ADR-0013).

Revision ID: 0008
Revises: 0007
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

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ADDS = "type IN ('buy', 'buy_to_open', 'buy_to_close')"
REMOVES = "type IN ('sell', 'sell_to_open', 'sell_to_close', 'redemption')"


def upgrade() -> None:
    op.create_table(
        "import_batches",
        id_column(),
        user_id_column(),
        sa.Column("account_id", sa.Uuid(), nullable=False, index=True),
        sa.Column("file_key", sa.Text(), nullable=False),  # Where the uploaded file is stored
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="preview"),
        sa.Column("row_count", sa.Integer(), nullable=False),
        created_at(),
        sa.ForeignKeyConstraint(["account_id", "user_id"], ["accounts.id", "accounts.user_id"]),
        sa.UniqueConstraint("id", "account_id", "user_id"),  # The target of transactions' key
        not_blank("file_key"),
        one_of("kind", "transactions", "positions"),
        one_of("status", "preview", "committed", "undone"),
        sa.CheckConstraint("row_count >= 0", name="row_count_not_negative"),
    )
    enable_tenant_rls("import_batches")

    op.create_table(
        "transactions",
        id_column(),
        user_id_column(),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        # Null for cash, such as a deposit.
        sa.Column(
            "security_id", sa.Uuid(), sa.ForeignKey("securities.id"), nullable=True, index=True
        ),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column("trade_date", sa.Date(), nullable=False),
        # Order within a day: executed_at when the broker gives one, else seq (ADR-0010 section 6).
        sa.Column("executed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("seq", sa.Integer(), nullable=False),
        # Signed like the API: qty is the change in the position, amount the effect on cash.
        quantity("qty", nullable=True),
        quantity("price", nullable=True),
        money("amount"),
        money("fees", default="0"),  # A positive cost, already inside amount
        money("accrued_interest", nullable=True),  # Inside amount, with the same sign (ADR-0013)
        *currency(),
        sa.Column("row_hash", sa.Text(), nullable=False),
        sa.Column("import_batch_id", sa.Uuid(), nullable=True, index=True),
        created_at(),
        sa.ForeignKeyConstraint(["account_id", "user_id"], ["accounts.id", "accounts.user_id"]),
        # account_id too: undoing a batch deletes its rows, which must all be in its own account.
        sa.ForeignKeyConstraint(
            ["import_batch_id", "account_id", "user_id"],
            ["import_batches.id", "import_batches.account_id", "import_batches.user_id"],
        ),
        sa.UniqueConstraint("id", "user_id"),
        sa.UniqueConstraint("account_id", "row_hash"),  # Importing a row again changes nothing
        # A tie would make lots ambiguous. Deferrable, so PostgreSQL checks it after a statement and
        # not row by row: one UPDATE can then renumber a day.
        sa.UniqueConstraint(
            "account_id", "trade_date", "seq", deferrable=True, initially="IMMEDIATE"
        ),
        one_of(
            "type",
            *("buy", "sell", "buy_to_open", "sell_to_open", "buy_to_close", "sell_to_close"),
            *("option_expiration", "option_assignment", "option_exercise", "redemption"),
            *("dividend", "dividend_reinvestment", "interest", "fee", "deposit", "withdrawal"),
            *("transfer_in", "transfer_out", "split", "return_of_capital", "reorganization"),
            "other",
        ),
        not_blank("row_hash"),
        sa.CheckConstraint("price >= 0", name="price_not_negative"),
        sa.CheckConstraint("fees >= 0", name="fees_not_negative"),
        no_nan("qty", "price", "amount", "fees", "accrued_interest"),
        sa.CheckConstraint(
            f"NOT ({ADDS} OR {REMOVES}) OR (security_id IS NOT NULL AND qty IS NOT NULL)",
            name="trade_fields",
        ),
        # Before fees, buying never brings cash in and selling never costs any.
        sa.CheckConstraint(
            f"CASE WHEN {ADDS} THEN qty > 0 AND amount + fees <= 0"
            f" WHEN {REMOVES} THEN qty < 0 AND amount + fees >= 0 ELSE true END",
            name="trade_signs",
        ),
        sa.CheckConstraint(
            "accrued_interest IS NULL OR CASE type WHEN 'buy' THEN accrued_interest <= 0"
            " WHEN 'sell' THEN accrued_interest >= 0 WHEN 'redemption' THEN accrued_interest >= 0"
            " ELSE false END",
            name="accrued_interest",
        ),
    )
    enable_tenant_rls("transactions")


def downgrade() -> None:
    op.drop_table("transactions")
    op.drop_table("import_batches")
