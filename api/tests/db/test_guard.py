"""Schema guard rail (ADR-0009 rule 12): forced row-level security, user_id, no float columns."""

import pytest
from sqlalchemy import Engine, text

pytestmark = pytest.mark.db

# Tables allowed without user_id (ADR-0009 "Shared"). Market data tables join this list in #38.
SHARED = {"alembic_version"}
# Tenant tables keyed by their own id instead of user_id.
SELF_KEYED = {"users"}
# Every table the migrations create so far, so a missing migration fails the guard.
EXPECTED = {"users", "user_identities"}


def test_every_table_is_shared_or_under_forced_rls(app_engine: Engine) -> None:
    with app_engine.connect() as conn:
        rows = conn.execute(
            text("""
                SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity,
                       EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid = c.oid
                               AND a.attname = 'user_id' AND NOT a.attisdropped),
                       EXISTS (SELECT 1 FROM pg_policy p WHERE p.polrelid = c.oid
                               AND p.polname = 'tenant_isolation')
                FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
            """)
        ).all()
    tables = {row[0] for row in rows}
    assert tables >= EXPECTED, f"the migrated schema is missing {sorted(EXPECTED - tables)}"
    problems = []
    for name, enabled, forced, has_user_id, has_policy in rows:
        if name in SHARED:
            continue
        if not (has_user_id or name in SELF_KEYED):
            problems.append(f"{name}: no user_id and not in the Shared list")
        if not (enabled and forced and has_policy):
            problems.append(
                f"{name}: row-level security must be enabled, forced and have tenant_isolation"
            )
    assert problems == []


def test_no_float_or_money_columns(app_engine: Engine) -> None:
    with app_engine.connect() as conn:
        rows = (
            conn.execute(
                text("""
                SELECT c.relname || '.' || a.attname
                FROM pg_attribute a
                JOIN pg_class c ON c.oid = a.attrelid
                JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'public' AND a.attnum > 0 AND NOT a.attisdropped
                  AND a.atttypid IN ('real'::regtype, 'double precision'::regtype, 'money'::regtype)
            """)
            )
            .scalars()
            .all()
        )
    assert rows == []
