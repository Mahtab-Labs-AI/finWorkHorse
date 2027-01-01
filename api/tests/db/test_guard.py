"""Schema guard rail (ADR-0009 rule 12, ADR-0012): forced row-level security, user_id, no float
columns, id defaults, and allowlists of policies, SECURITY DEFINER functions and grants."""

import pytest
from sqlalchemy import Connection, Engine, text

pytestmark = pytest.mark.db

# Tables allowed without user_id (ADR-0009 "Shared"). Market data tables join this list in #38.
SHARED = {"alembic_version", "currencies", "securities"}
# Tenant tables keyed by their own id instead of user_id.
SELF_KEYED = {"users"}
# Tables whose user_id is null for public rows (ADR-0009 "Shared + tenant").
SHARED_TENANT = {"security_identifiers"}
# Every table the migrations create so far, so a missing migration fails the guard.
EXPECTED = {
    "users",
    "user_identities",
    "currencies",
    "accounts",
    "account_groups",
    "account_group_members",
    "securities",
    "security_identifiers",
    "import_batches",
    "transactions",
    "lots",
    "lot_closures",
    "lot_flags",
    "audit_log",
    "ticker_changes",
    "ticker_change_rows",
    "import_review_rows",
}
# Rebuilt from transactions, so every row says which rules made it (ADR-0010 section 8).
DERIVED = {"lots", "lot_closures", "lot_flags", "valuation_daily"}
# Everything beyond one tenant_isolation policy per tenant table, full DML for fwh_app on those
# tables and no SECURITY DEFINER function is listed here on purpose (ADR-0012).
# (table, policy, command, permissive, roles, USING, WITH CHECK)
EXTRA_POLICIES: set[tuple[str, str, str, bool, str, str | None, str | None]] = {
    ("users", "auth_resolver_select", "r", True, "fwh_owner", "true", None),
    ("users", "auth_resolver_insert", "a", True, "fwh_owner", None, "true"),
    ("user_identities", "auth_resolver_select", "r", True, "fwh_owner", "true", None),
    ("user_identities", "auth_resolver_insert", "a", True, "fwh_owner", None, "true"),
    ("user_identities", "auth_resolver_update", "w", True, "fwh_owner", "true", "true"),
}
SECURITY_DEFINERS = {
    "public.auth_resolve_user(text, text, text)",
    "public.security_for_ticker(text, text, text, date)",
    "public.security_for_option(text, date, numeric, text, date)",
}
FULL_DML = {"SELECT", "INSERT", "UPDATE", "DELETE"}
# An empty set means fwh_app has no access.
GRANTS = {
    "users": {"SELECT", "UPDATE (settings)"},
    "user_identities": {"SELECT"},
    "currencies": {"SELECT"},
    "securities": {"SELECT"},
    # Undone and confirmed again, never edited (ADR-0015).
    "ticker_changes": {"SELECT", "DELETE"}
    | {f"INSERT ({c})" for c in ("user_id", "old_security_id", "new_security_id", "first_day")},
    "ticker_change_rows": {"SELECT", "INSERT", "DELETE"},
    # Deleted only with its transaction, which could otherwise be left without a reason (#295).
    "import_review_rows": {"SELECT", "INSERT"},
    # Added to and read, never changed. The database alone sets id and at.
    "audit_log": {"SELECT"}
    | {f"INSERT ({c})" for c in ("user_id", "action", "entity", "entity_id", "before", "after")},
}
# On functions and the schema itself, PUBLIC's default USAGE included.
OTHER_GRANTS = {
    ("function auth_resolve_user(text,text,text)", "EXECUTE"),
    ("function security_for_ticker(text,text,text,date)", "EXECUTE"),
    ("function security_for_option(text,date,numeric,text,date)", "EXECUTE"),
    ("function uuidv7()", "EXECUTE"),
    ("schema public", "USAGE"),
    ("schema public", "PUBLIC USAGE"),
}
ISOLATION = "({} = (NULLIF(current_setting('app.user_id'::text, true), ''::text))::uuid)"
TENANT_TABLES = """
    SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') AND c.relname <> ALL(:shared)
"""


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


def test_only_shared_tenant_tables_allow_a_null_user_id(app_engine: Engine) -> None:
    with app_engine.connect() as conn:
        rows = conn.execute(
            text("""
                SELECT c.relname FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid
                WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r', 'p')
                  AND a.attname = 'user_id' AND NOT a.attisdropped AND NOT a.attnotnull
            """)
        ).scalars()
        assert set(rows) == SHARED_TENANT


def float_columns(conn: Connection) -> list[str]:
    """api/tests/owner/test_guard_seeds.py proves that this finds a bad column."""
    rows = conn.execute(
        text("""
            SELECT c.relname || '.' || a.attname
            FROM pg_attribute a
            JOIN pg_class c ON c.oid = a.attrelid
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public' AND a.attnum > 0 AND NOT a.attisdropped
              AND a.atttypid = ANY('{real,real[],double precision,double precision[],money,money[]}'
                                   ::regtype[])
        """)
    )
    return list(rows.scalars())


def missing_calc_version(conn: Connection) -> list[str]:
    rows = conn.execute(
        text("""
            SELECT c.relname, EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid = c.oid
                   AND a.attname = 'calc_version' AND a.attnotnull AND NOT a.atthasdef)
            FROM pg_class c WHERE c.relnamespace = 'public'::regnamespace
              AND c.relkind IN ('r', 'p') AND c.relname = ANY(:derived)
        """),
        {"derived": list(DERIVED)},
    ).all()
    assert rows, "lots should exist"
    return [table for table, required in rows if not required]


def test_no_float_or_money_columns(app_engine: Engine) -> None:
    with app_engine.connect() as conn:
        assert float_columns(conn) == []


def test_every_derived_table_has_a_calc_version(app_engine: Engine) -> None:
    with app_engine.connect() as conn:
        assert missing_calc_version(conn) == []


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


def test_every_function_searches_temporary_types_last(app_engine: Engine) -> None:
    # An unnamed pg_temp is searched first for types, even with an empty path, so a caller's
    # temporary type could run its code as fwh_owner (ADR-0012 decision 8).
    with app_engine.connect() as conn:
        rows = conn.execute(
            text("""
                SELECT p.oid::regprocedure::text, p.proconfig FROM pg_proc p
                JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = 'public'
            """)
        ).all()
    assert rows, "uuidv7() should exist"
    pinned = "search_path=pg_catalog, pg_temp"
    assert [name for name, config in rows if pinned not in (config or [])] == []


def test_only_allowlisted_policies_exist(app_engine: Engine) -> None:
    with app_engine.connect() as conn:
        tables = conn.execute(text(TENANT_TABLES), {"shared": list(SHARED)}).scalars().all()
        rows = conn.execute(
            text("""
                SELECT c.relname, p.polname, p.polcmd::text, p.polpermissive,
                       array_to_string(ARRAY(
                           SELECT CASE r WHEN 0 THEN 'public' ELSE pg_get_userbyid(r) END
                           FROM unnest(p.polroles) r ORDER BY 1), ' '),
                       pg_get_expr(p.polqual, p.polrelid), pg_get_expr(p.polwithcheck, p.polrelid)
                FROM pg_policy p JOIN pg_class c ON c.oid = p.polrelid
            """)
        ).all()
    match = {t: ISOLATION.format("id" if t in SELF_KEYED else "user_id") for t in tables}
    expected = {(t, "tenant_isolation", "*", True, "public", match[t], match[t]) for t in tables}
    public = "(user_id IS NULL)"
    read = {(t, "shared_read", "r", True, "public", public, None) for t in SHARED_TENANT}
    write = {(t, "shared_write", "*", True, "fwh_owner", public, public) for t in SHARED_TENANT}
    assert {tuple(row) for row in rows} == expected | read | write | EXTRA_POLICIES


def test_only_allowlisted_functions_are_security_definer(app_engine: Engine) -> None:
    with app_engine.connect() as conn:
        rows = conn.execute(
            text("""
                SELECT n.nspname || '.' || p.proname || '('
                       || oidvectortypes(p.proargtypes) || ')'
                FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
                WHERE p.prosecdef AND n.nspname NOT IN ('pg_catalog', 'information_schema')
            """)
        ).scalars()
        assert set(rows) == SECURITY_DEFINERS


def test_only_the_expected_grants_exist(app_engine: Engine) -> None:
    # Every relation, so a view (which reads its tables as its owner) or a Shared table needs an
    # entry in GRANTS. A column grant reads "UPDATE (settings)".
    with app_engine.connect() as conn:
        tenant = conn.execute(text(TENANT_TABLES), {"shared": list(SHARED)}).scalars().all()
        rows = conn.execute(
            text("""
                WITH relation AS (SELECT * FROM pg_class WHERE relnamespace = 'public'::regnamespace
                                  AND relkind IN ('r', 'p', 'v', 'm', 'f', 'S')),
                acl AS (SELECT relname, '' AS col, relacl AS acl FROM relation UNION ALL
                        SELECT relname, ' (' || attname || ')', attacl
                        FROM relation JOIN pg_attribute ON attrelid = relation.oid
                        WHERE NOT attisdropped)
                SELECT relname, CASE grantee WHEN 0 THEN 'PUBLIC ' ELSE '' END || privilege_type
                       || col || CASE WHEN is_grantable THEN ' WITH GRANT OPTION' ELSE '' END
                FROM acl, aclexplode(acl) WHERE grantee IN (0, 'fwh_app'::regrole)
            """)
        ).all()
    expected = dict.fromkeys(tenant, FULL_DML) | GRANTS
    grants: dict[str, set[str]] = {relation: set() for relation in expected}
    for relation, privilege in rows:
        grants.setdefault(relation, set()).add(privilege)
    assert grants == expected


def test_only_the_expected_function_and_schema_grants_exist(app_engine: Engine) -> None:
    # A null ACL is PostgreSQL's built-in default, which gives PUBLIC EXECUTE on a function.
    with app_engine.connect() as conn:
        rows = conn.execute(
            text("""
                WITH acl AS (
                    SELECT 'function ' || oid::regprocedure AS object,
                           coalesce(proacl, acldefault('f', proowner)) AS acl
                    FROM pg_proc WHERE pronamespace = 'public'::regnamespace
                    UNION ALL SELECT 'schema ' || nspname, nspacl
                    FROM pg_namespace WHERE nspname = 'public')
                SELECT object, CASE grantee WHEN 0 THEN 'PUBLIC ' ELSE '' END || privilege_type
                       || CASE WHEN is_grantable THEN ' WITH GRANT OPTION' ELSE '' END
                FROM acl, aclexplode(acl) WHERE grantee IN (0, 'fwh_app'::regrole)
            """)
        ).all()
    assert {tuple(row) for row in rows} == OTHER_GRANTS
