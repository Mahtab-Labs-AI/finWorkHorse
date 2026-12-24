"""fwh_app and fwh_owner hold no privilege that could bypass row-level security (ADR-0011)."""

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

pytestmark = pytest.mark.db

ROLES = ("fwh_owner", "fwh_app")


def test_tests_run_as_fwh_app(app_engine: Engine) -> None:
    with app_engine.connect() as conn:
        assert conn.execute(text("SELECT current_user")).scalar_one() == "fwh_app"


def test_roles_have_no_privileged_attributes_or_memberships(app_engine: Engine) -> None:
    with app_engine.connect() as conn:
        attributes = conn.execute(
            text("""
                SELECT rolname, rolsuper, rolcreaterole, rolcreatedb, rolreplication, rolbypassrls
                FROM pg_roles WHERE rolname = ANY(:roles) ORDER BY rolname
            """),
            {"roles": list(ROLES)},
        ).all()
        memberships = conn.execute(
            text("""
                SELECT m.rolname, g.rolname FROM pg_auth_members a
                JOIN pg_roles m ON m.oid = a.member JOIN pg_roles g ON g.oid = a.roleid
                WHERE m.rolname = ANY(:roles)
            """),
            {"roles": list(ROLES)},
        ).all()
    assert [tuple(row) for row in attributes] == [
        ("fwh_app", False, False, False, False, False),
        ("fwh_owner", False, False, False, False, False),
    ]
    assert memberships == []


def test_fwh_app_owns_nothing(app_engine: Engine) -> None:
    with app_engine.connect() as conn:
        owned = conn.execute(
            text("""
                SELECT count(*) FROM pg_class c JOIN pg_roles r ON r.oid = c.relowner
                WHERE r.rolname = 'fwh_app'
            """)
        ).scalar_one()
    assert owned == 0


def test_fwh_app_can_use_only_the_public_schema_and_create_none(app_engine: Engine) -> None:
    # Extensions live in a schema of their own that the app never needs (ADR-0011).
    with app_engine.connect() as conn:
        usable = conn.execute(
            text("""
                SELECT nspname FROM pg_namespace WHERE has_schema_privilege(oid, 'USAGE')
                AND nspname !~ '^pg_' AND nspname <> 'information_schema'
            """)
        ).scalars()
        assert set(usable) == {"public"}
        create = text("SELECT has_database_privilege(current_database(), 'CREATE')")
        assert conn.execute(create).scalar_one() is False


@pytest.mark.parametrize(
    "statement",
    [
        "CREATE TEMPORARY TABLE t (id int)",
        "CREATE DOMAIN pg_temp.uuid AS pg_catalog.uuid",
        "CREATE FUNCTION pg_temp.f() RETURNS int LANGUAGE sql AS 'SELECT 1'",
    ],
)
def test_fwh_app_cannot_create_temporary_objects(app_engine: Engine, statement: str) -> None:
    with (
        app_engine.connect() as conn,
        pytest.raises(DBAPIError, match="permission denied to create temporary tables"),
    ):
        conn.execute(text(statement))


def test_neither_role_may_use_temporary_objects(app_engine: Engine) -> None:
    allowed = text("SELECT has_database_privilege(:role, current_database(), 'TEMPORARY')")
    with app_engine.connect() as conn:
        assert [conn.execute(allowed, {"role": role}).scalar_one() for role in ROLES] == [False] * 2


@pytest.mark.parametrize(
    "statement",
    [
        "SET ROLE fwh_owner",
        "ALTER TABLE users DISABLE ROW LEVEL SECURITY",
        "ALTER TABLE users NO FORCE ROW LEVEL SECURITY",
        "DROP POLICY tenant_isolation ON users",
    ],
)
def test_fwh_app_cannot_escape_rls(app_engine: Engine, statement: str) -> None:
    with app_engine.connect() as conn:
        tx = conn.begin()
        with pytest.raises(DBAPIError, match=r"permission denied|must be owner"):
            conn.execute(text(statement))
        tx.rollback()
