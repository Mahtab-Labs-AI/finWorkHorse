"""transactions.broker_label: the broker's own row type (#177).

Tax withheld, a payment in lieu of a dividend and a correction can all be a negative dividend. Only
the broker's label tells them apart, and importing the file again can't add it later.

Revision ID: 0013
Revises: 0012
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # As it came, such as Schwab's Action. Never a description, a name or an account number. Null
    # for a row that didn't come from a file with a label.
    op.add_column("transactions", sa.Column("broker_label", sa.Text(), nullable=True))
    op.create_check_constraint(
        "broker_label_not_blank", "transactions", "btrim(broker_label) <> ''"
    )
    # Longer text is a description, not a row type.
    op.create_check_constraint(
        "broker_label_length", "transactions", "char_length(broker_label) <= 100"
    )


def downgrade() -> None:
    op.drop_column("transactions", "broker_label")  # Its checks go with it
