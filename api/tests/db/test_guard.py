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


def test_every_id_defaults_to_uuidv7(app_engine: Engine) -> None:
    # ADR-0009 rule 1 and ADR-0012: the database generates every id, and the application may still
    # supply one.
    with app_engine.connect() as conn:
        rows = conn.execute(
            text("""
                SELECT c.relname, pg_get_expr(d.adbin, d.adrelid)
                FROM pg_attribute a
                JOIN pg_class c ON c.oid = a.attrelid
                JOIN pg_namespace n ON n.oid = c.relnamespace
                LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
                WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
                  AND a.attname = 'id' AND NOT a.attisdropped
            """)
        ).all()
    defaults: dict[str, str | None] = {table: default for table, default in rows}
    assert set(defaults) >= {"users", "user_identities"}
    assert {t: d for t, d in defaults.items() if d not in ("uuidv7()", "public.uuidv7()")} == {}


def test_no_function_is_executable_by_public(app_engine: Engine) -> None:
    # A null proacl is PostgreSQL's built-in default, which includes EXECUTE for PUBLIC.
    with app_engine.connect() as conn:
        rows = (
            conn.execute(
                text("""
                SELECT p.oid::regprocedure::text FROM pg_proc p
                JOIN pg_namespace n ON n.oid = p.pronamespace
                WHERE n.nspname = 'public'
                  AND (p.proacl IS NULL
                       OR EXISTS (SELECT 1 FROM aclexplode(p.proacl) a WHERE a.grantee = 0))
            """)
            )
            .scalars()
            .all()
        )
    assert rows == []


def test_every_function_pins_an_empty_search_path(app_engine: Engine) -> None:
    with app_engine.connect() as conn:
        rows = conn.execute(
            text("""
                SELECT p.oid::regprocedure::text, p.proconfig FROM pg_proc p
                JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = 'public'
            """)
        ).all()
    assert rows, "uuidv7() should exist"
    assert [name for name, config in rows if 'search_path=""' not in (config or [])] == []
