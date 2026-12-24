"""Migration 0003 and fwh_owner's default privileges on functions (ADR-0012 decision 6)."""

import subprocess
import sys
from collections.abc import Iterator

import psycopg
import pytest
from sqlalchemy.engine import URL

from api.db.check import child_env, leftovers

pytestmark = pytest.mark.checker

DEFAULT_ACL = """
    SELECT coalesce(n.nspname, 'global'), d.defaclacl::text FROM pg_default_acl d
    LEFT JOIN pg_namespace n ON n.oid = d.defaclnamespace
    WHERE d.defaclrole = 'fwh_owner'::regrole AND d.defaclobjtype = 'f' ORDER BY 1
"""


def test_after_downgrade_a_new_function_is_executable_by_public_again(
    superuser_conninfo: str,
) -> None:
    with psycopg.connect(superuser_conninfo) as conn:
        conn.execute("SET ROLE fwh_owner")
        conn.execute("CREATE FUNCTION public.probe_fn() RETURNS int LANGUAGE sql AS 'SELECT 1'")
        row = conn.execute(
            "SELECT has_function_privilege('public', 'public.probe_fn()', 'EXECUTE')"
        ).fetchone()
        conn.rollback()
    assert row == (True,)


# A custom default existing before 0003 must stop the upgrade before it changes anything, so the
# downgrade never has to restore a state it didn't create.
CUSTOM = {
    "global": ("REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC", "GRANT EXECUTE ON FUNCTIONS TO PUBLIC"),
    "in schema public": (
        "IN SCHEMA public GRANT EXECUTE ON FUNCTIONS TO fwh_app",
        "IN SCHEMA public REVOKE EXECUTE ON FUNCTIONS FROM fwh_app",
    ),
}


@pytest.fixture(params=sorted(CUSTOM))
def custom_default(request: pytest.FixtureRequest, superuser_conninfo: str) -> Iterator[None]:
    add, remove = CUSTOM[request.param]
    with psycopg.connect(superuser_conninfo, autocommit=True) as conn:
        conn.execute(f"ALTER DEFAULT PRIVILEGES FOR ROLE fwh_owner {add}")
        try:
            yield
        finally:
            conn.execute(f"ALTER DEFAULT PRIVILEGES FOR ROLE fwh_owner {remove}")


def run_alembic(owner_url: URL, *args: str) -> subprocess.CompletedProcess[str]:
    """Run alembic as fwh_owner."""
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        env=child_env({"DATABASE_URL": owner_url}),
        capture_output=True,
        text=True,
        check=False,
    )


def alembic_as_owner(owner_url: URL, *args: str) -> tuple[int, bool]:
    """Run alembic as fwh_owner; return its exit code and whether it gave 0003's refusal.

    Only these two values are asserted on, so a failure never prints alembic's own output.
    """
    result = run_alembic(owner_url, *args)
    refused = "custom default privileges on functions" in result.stderr or (
        "not the ones 0003 set" in result.stderr
    )
    return result.returncode, refused


@pytest.mark.usefixtures("custom_default")
def test_upgrade_refuses_custom_default_privileges(superuser_conninfo: str, owner_url: URL) -> None:
    with psycopg.connect(superuser_conninfo) as conn:
        before = conn.execute(DEFAULT_ACL).fetchall()
    code, refused = alembic_as_owner(owner_url, "upgrade", "head")
    with psycopg.connect(superuser_conninfo) as conn:
        after = conn.execute(DEFAULT_ACL).fetchall()
        left = leftovers(conn)
    assert code != 0
    assert refused, "alembic failed, but not with 0003's message"
    assert after == before
    # The whole upgrade is one transaction: no table and no alembic_version row is left.
    assert left == ["default privileges of fwh_owner"]


# A change made by hand after 0003 ran: its downgrade must refuse rather than grant PUBLIC back
# over a state it didn't create.
AFTER_0003 = {
    "global": ("GRANT EXECUTE ON FUNCTIONS TO fwh_app", "REVOKE EXECUTE ON FUNCTIONS FROM fwh_app"),
    "in schema public": CUSTOM["in schema public"],
}


@pytest.fixture(params=sorted(AFTER_0003))
def changed_after_0003(
    request: pytest.FixtureRequest, superuser_conninfo: str, owner_url: URL
) -> Iterator[None]:
    add, remove = AFTER_0003[request.param]
    assert alembic_as_owner(owner_url, "upgrade", "0003")[0] == 0
    with psycopg.connect(superuser_conninfo, autocommit=True) as conn:
        conn.execute(f"ALTER DEFAULT PRIVILEGES FOR ROLE fwh_owner {add}")
        try:
            yield
        finally:
            conn.execute(f"ALTER DEFAULT PRIVILEGES FOR ROLE fwh_owner {remove}")
            assert alembic_as_owner(owner_url, "downgrade", "base")[0] == 0


@pytest.mark.usefixtures("changed_after_0003")
def test_downgrade_refuses_default_privileges_changed_after_0003(
    superuser_conninfo: str, owner_url: URL
) -> None:
    with psycopg.connect(superuser_conninfo) as conn:
        before = conn.execute(DEFAULT_ACL).fetchall()
    code, refused = alembic_as_owner(owner_url, "downgrade", "0002")
    with psycopg.connect(superuser_conninfo) as conn:
        after = conn.execute(DEFAULT_ACL).fetchall()
        version = conn.execute("SELECT version_num FROM alembic_version").fetchall()
    assert code != 0
    assert refused, "alembic failed, but not with 0003's message"
    assert after == before
    assert version == [("0003",)]
