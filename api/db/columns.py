"""Columns and checks that migrations share, so every table follows ADR-0009 the same way.

Migrations that have already merged depend on these: add a helper rather than change what one
returns.
"""

import sqlalchemy as sa


def id_column() -> sa.Column[object]:
    return sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("public.uuidv7()"))


def user_id_column() -> sa.Column[object]:
    """A tenant table's owner. NO ACTION on delete until account deletion is specified."""
    return sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False, index=True)


def created_at() -> sa.Column[object]:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )


def quantity(name: str, *, nullable: bool = False) -> sa.Column[object]:
    """A price, quantity, strike or multiplier: NUMERIC(20,8) (ADR-0010 section 2)."""
    return sa.Column(name, sa.Numeric(20, 8), nullable=nullable)


def money(name: str, *, nullable: bool = False, default: str | None = None) -> sa.Column[object]:
    """A money amount: NUMERIC(20,6) (ADR-0010 section 2). The table also needs currency()."""
    return sa.Column(name, sa.Numeric(20, 6), nullable=nullable, server_default=default)


def currency() -> tuple[sa.Column[object], sa.CheckConstraint, sa.CheckConstraint]:
    """The currency column with ADR-0009 rule 6's checks; v2 drops the USD-only one."""
    return (
        sa.Column("currency", sa.CHAR(3), nullable=False, server_default="USD"),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_format"),
        sa.CheckConstraint("currency = 'USD'", name="currency_usd_only"),
    )


def one_of(column: str, *values: str) -> sa.CheckConstraint:
    """A closed set of text values (ADR-0009 rule 7), in a constraint named after the column."""
    return sa.CheckConstraint(f"{column} IN ({', '.join(map(repr, values))})", name=column)


def positive(column: str) -> sa.CheckConstraint:
    """Above zero. NaN needs its own test: PostgreSQL sorts it above every number."""
    return sa.CheckConstraint(f"{column} > 0 AND {column} <> 'NaN'", name=f"{column}_positive")


def no_nan(*columns: str) -> sa.CheckConstraint:
    """No NaN, which PostgreSQL's numeric type accepts and every sum would then return."""
    return sa.CheckConstraint(" AND ".join(f"{c} <> 'NaN'" for c in columns), name="no_nan")


def not_blank(column: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(f"btrim({column}) <> ''", name=f"{column}_not_blank")
