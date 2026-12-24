"""currencies, accounts, account_groups and account_group_members (FR-04, ADR-0009, ADR-0010).

Revision ID: 0005
Revises: 0004
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from api.db.rls import enable_tenant_rls, set_app_grants

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _id() -> sa.Column[object]:
    return sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("public.uuidv7()"))


def _user_id() -> sa.Column[object]:
    # NO ACTION, as for user_identities, until account deletion is specified.
    return sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False, index=True)


def _created_at() -> sa.Column[object]:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )


def _not_blank(column: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(f"btrim({column}) <> ''", name=f"{column}_not_blank")


def upgrade() -> None:
    currencies = op.create_table(
        "currencies",
        sa.Column("code", sa.CHAR(3), primary_key=True),
        # ISO 4217 decimal places, for display and reconciliation (ADR-0010 section 2).
        sa.Column("minor_unit", sa.SmallInteger(), nullable=False),
        sa.CheckConstraint("code ~ '^[A-Z]{3}$'", name="code_format"),
        sa.CheckConstraint("minor_unit BETWEEN 0 AND 4", name="minor_unit"),
    )
    op.bulk_insert(currencies, [{"code": "USD", "minor_unit": 2}])
    set_app_grants("currencies", ("SELECT",))  # Shared: read-only to the app

    op.create_table(
        "accounts",
        _id(),
        _user_id(),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("broker", sa.Text(), nullable=False),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column("lot_method", sa.Text(), nullable=False, server_default="FIFO"),
        sa.Column("currency", sa.CHAR(3), nullable=False, server_default="USD"),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),  # null: active
        _created_at(),
        # The target of every child's (account_id, user_id) key (ADR-0009 rule 4).
        sa.UniqueConstraint("id", "user_id"),
        _not_blank("name"),
        _not_blank("broker"),
        # 401k includes PCRA, its self-directed brokerage form (FR-04).
        sa.CheckConstraint("type IN ('taxable', 'ira', 'roth', '401k', 'hsa')", name="type"),
        sa.CheckConstraint(
            "lot_method IN ('FIFO', 'LIFO', 'HIFO', 'SPECIFIC_ID', 'AVERAGE_COST')",
            name="lot_method",
        ),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_format"),
        # Dropped by the v2 multi-currency migration (ADR-0009 rule 6).
        sa.CheckConstraint("currency = 'USD'", name="currency_usd_only"),
    )
    enable_tenant_rls("accounts")

    op.create_table(
        "account_groups",
        _id(),
        _user_id(),
        sa.Column("name", sa.Text(), nullable=False),
        _created_at(),
        sa.UniqueConstraint("id", "user_id"),
        _not_blank("name"),
    )
    enable_tenant_rls("account_groups")

    op.create_table(
        "account_group_members",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False, index=True),
        sa.PrimaryKeyConstraint("group_id", "account_id"),
        # Both keys carry user_id, so a group can never hold another user's account. Deleting
        # either parent removes the membership only.
        sa.ForeignKeyConstraint(
            ["group_id", "user_id"],
            ["account_groups.id", "account_groups.user_id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["account_id", "user_id"], ["accounts.id", "accounts.user_id"], ondelete="CASCADE"
        ),
    )
    enable_tenant_rls("account_group_members")


def downgrade() -> None:
    for table in ("account_group_members", "account_groups", "accounts", "currencies"):
        op.drop_table(table)
