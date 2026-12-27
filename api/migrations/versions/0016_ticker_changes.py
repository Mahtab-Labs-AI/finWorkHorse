"""ticker_changes and ticker_change_rows: what a user confirmed about a ticker (FR-47, ADR-0015).

Revision ID: 0016
Revises: 0015
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from api.db.columns import created_at, id_column, one_of
from api.db.rls import enable_tenant_rls

revision: str = "0016"
down_revision: str | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

REASONS = (
    *("insufficient_lots", "unsupported_type", "unsupported_asset"),
    *("unpaired_event", "unclear_term", "needs_review"),
)
# No UPDATE: a wrong day is undone and confirmed again. And only the database sets a change's id:
# a guessed one would fail as a duplicate, and so show that another user has it.
CHANGE_COLUMNS = ("user_id", "old_security_id", "new_security_id", "first_day")


def _user_id() -> sa.Column[object]:
    """No index of its own: in both tables another one starts with it. NO ACTION on delete, as
    everywhere, until account deletion is specified."""
    return sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False)


def upgrade() -> None:
    op.create_table(
        "ticker_changes",
        id_column(),
        _user_id(),
        sa.Column("old_security_id", sa.Uuid(), sa.ForeignKey("securities.id"), nullable=False),
        sa.Column("new_security_id", sa.Uuid(), sa.ForeignKey("securities.id"), nullable=False),
        sa.Column("first_day", sa.Date(), nullable=False),  # The first under the new ticker
        created_at(),
        sa.UniqueConstraint("id", "user_id"),  # The target of ticker_change_rows' key
        # On one day, a ticker can't become two, and two can't become one.
        sa.UniqueConstraint("user_id", "old_security_id", "first_day"),
        sa.UniqueConstraint("user_id", "new_security_id", "first_day"),
        sa.CheckConstraint("old_security_id <> new_security_id", name="securities_differ"),
    )
    insert = tuple(f"INSERT ({column})" for column in CHANGE_COLUMNS)
    enable_tenant_rls("ticker_changes", grants=("SELECT", "DELETE", *insert))

    # Transactions under the old ticker that the user confirmed to be about another company.
    op.create_table(
        "ticker_change_rows",
        _user_id(),
        sa.Column("change_id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("txn_id", sa.Uuid(), nullable=False, index=True),
        created_at(),
        # user_id comes first: with only the other two, a guessed pair of another user's IDs would
        # fail as a duplicate, and so show that it exists.
        sa.PrimaryKeyConstraint("user_id", "change_id", "txn_id"),
        # An entry goes with its change, and with its transaction when an import is undone.
        sa.ForeignKeyConstraint(
            ["change_id", "user_id"],
            ["ticker_changes.id", "ticker_changes.user_id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["txn_id", "account_id", "user_id"],
            ["transactions.id", "transactions.account_id", "transactions.user_id"],
            ondelete="CASCADE",
        ),
    )
    enable_tenant_rls("ticker_change_rows", grants=("SELECT", "INSERT", "DELETE"))

    op.drop_constraint("lot_flags_reason_ck", "lot_flags")
    op.create_check_constraint("reason", "lot_flags", _reason(*REASONS, "ticker_change"))


def downgrade() -> None:
    """What the users confirmed is lost. Their flags stay, with a reason that 0015 knows: without
    one, the lots of a withheld ticker would be missing without a word."""
    op.drop_table("ticker_change_rows")
    op.drop_table("ticker_changes")
    # Forced row-level security hides the users' flags from fwh_owner too. This lifts it for the
    # table's owner only, and nobody else can use the table until the transaction ends.
    op.execute("ALTER TABLE lot_flags NO FORCE ROW LEVEL SECURITY")
    op.drop_constraint("lot_flags_reason_ck", "lot_flags")
    op.execute("""
        UPDATE lot_flags f SET reason = 'needs_review' WHERE reason = 'ticker_change'
        AND NOT EXISTS (SELECT 1 FROM lot_flags o WHERE o.txn_id = f.txn_id
                        AND o.security_id = f.security_id AND o.reason = 'needs_review')
    """)
    op.execute("DELETE FROM lot_flags WHERE reason = 'ticker_change'")
    op.create_check_constraint("reason", "lot_flags", _reason(*REASONS))
    op.execute("ALTER TABLE lot_flags FORCE ROW LEVEL SECURITY")


def _reason(*values: str) -> sa.TextClause:
    return sa.text(str(one_of("reason", *values).sqltext))
