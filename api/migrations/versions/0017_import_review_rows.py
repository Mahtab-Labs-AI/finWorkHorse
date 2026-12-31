"""What saving an import needs: import_review_rows, transactions.posted_date and
import_batches.duplicate_count (#50, #51).

Revision ID: 0017
Revises: 0016
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from api.db.columns import money, no_nan, one_of, quantity
from api.db.rls import enable_tenant_rls

revision: str = "0017"
down_revision: str | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Those of api/importers/rows.py but for "columns", which stops the whole file.
REASONS = (
    *("amount_mismatch", "corporate_action", "missing", "option", "sign", "split", "symbol"),
    *("unclear_ticker", "unexpected_value", "unknown_action", "unreadable"),
)
# A US ticker, also of a class (OAK/B), a warrant (/WS) or a preferred share (/PRA), or an option as
# Schwab writes it: the names that tools/schwab_check knows. Not a CUSIP or an ISIN, which belong in
# security_identifiers (ADR-0009), and not a sentence. An assigned option needs its name saved,
# because a later import can bring its shares (#297).
TICKER = "[A-Z]{1,5}([/.][A-Z]{1,3}){0,2}"
OPTION = "[A-Z]{1,6}([/.][A-Z])?[0-9]? [0-9]{2}/[0-9]{2}/[0-9]{4} [0-9.,]{1,16} [CP]"


def upgrade() -> None:
    # Orders a day whose rows come from two files. Null where it isn't known: for rows from before
    # this migration, and for a row that no file gave.
    op.add_column("transactions", sa.Column("posted_date", sa.Date(), nullable=True))
    op.create_check_constraint("posted_date", "transactions", "posted_date >= trade_date")

    # The file's rows that were already saved. Only batches from before this migration get the 0:
    # without a default, an import can't forget to say it.
    op.add_column(
        "import_batches",
        sa.Column("duplicate_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.alter_column("import_batches", "duplicate_count", server_default=None)
    op.create_check_constraint(
        "duplicate_count_not_negative", "import_batches", "duplicate_count >= 0"
    )

    # Why a transaction of type `other` needs a person, and what its row in the file said. The
    # numbers are the file's, not signed like the API. A cell that isn't a number stays out.
    op.create_table(
        "import_review_rows",
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("txn_id", sa.Uuid(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("line", sa.Integer(), nullable=False),  # Of the file, which only the user has
        sa.Column("symbol", sa.Text(), nullable=True),
        quantity("qty", nullable=True),
        quantity("price", nullable=True),
        money("fees", nullable=True),  # In the transaction's currency
        # user_id comes first: a guessed ID of another user must not fail as a duplicate.
        sa.PrimaryKeyConstraint("user_id", "txn_id"),
        # Goes with its transaction, when an import is undone.
        sa.ForeignKeyConstraint(
            ["txn_id", "account_id", "user_id"],
            ["transactions.id", "transactions.account_id", "transactions.user_id"],
            ondelete="CASCADE",
        ),
        one_of("reason", *REASONS),
        sa.CheckConstraint("line > 0", name="line"),
        sa.CheckConstraint(f"symbol ~ '^({TICKER}|{OPTION})$'", name="symbol"),
        no_nan("qty", "price", "fees"),
    )
    # No UPDATE or DELETE: a transaction in review must not lose its reason.
    enable_tenant_rls("import_review_rows", grants=("SELECT", "INSERT"))


def downgrade() -> None:
    """The reasons and posted dates are lost. The transactions stay, with the type `other`, so the
    lot engine still builds no lots for their securities."""
    op.drop_table("import_review_rows")
    op.drop_column("import_batches", "duplicate_count")  # Their checks go with them
    op.drop_column("transactions", "posted_date")
