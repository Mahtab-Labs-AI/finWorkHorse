"""A caller's temporary types never reach a function that runs as fwh_owner (ADR-0012 decision 8).

The bootstrap keeps fwh_app from creating temporary types at all. These tests give that back, so
they prove the functions are safe on their own.
"""

from collections.abc import Iterator

import psycopg
import pytest
from psycopg import errors
from sqlalchemy.engine import URL

from api.tests.checker.test_default_privileges import run_alembic

pytestmark = pytest.mark.checker

PROBE = """
    CREATE FUNCTION public.probe_fn() RETURNS bool LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = {}
    AS $$ DECLARE id uuid; BEGIN id := gen_random_uuid(); RETURN true; END $$
"""


@pytest.fixture
def conn(superuser_conninfo: str) -> Iterator[psycopg.Connection]:
    """The superuser, in a transaction that is always rolled back; fwh_app may use pg_temp."""
    with psycopg.connect(superuser_conninfo) as connection:
        name = psycopg.sql.Identifier(connection.info.dbname)
        connection.execute(
            psycopg.sql.SQL("GRANT TEMPORARY ON DATABASE {} TO fwh_app").format(name)
        )
        yield connection
        connection.rollback()


@pytest.fixture
def at_head(owner_url: URL) -> Iterator[None]:
    assert run_alembic(owner_url, "upgrade", "head").returncode == 0
    try:
        yield
    finally:
        assert run_alembic(owner_url, "downgrade", "base").returncode == 0


def become_the_app_with_a_temporary(conn: psycopg.Connection, name: str) -> None:
    """The type refuses every value, so using it at all is an error."""
    conn.execute("SET ROLE fwh_app")
    conn.execute("CREATE TEMPORARY TABLE warm_up (id int)")  # creates pg_temp
    conn.execute(f"CREATE DOMAIN pg_temp.{name} AS pg_catalog.{name} CHECK (false)")


@pytest.mark.parametrize("name", ["uuid", "text"])
def test_the_functions_ignore_a_callers_temporary_type(
    at_head: None, conn: psycopg.Connection, name: str
) -> None:
    become_the_app_with_a_temporary(conn, name)
    sign_in = "SELECT public.auth_resolve_user('https://idp.example.test', 'subject', 'a@b.test')"
    first = conn.execute(sign_in).fetchone()  # creates the user, so uuidv7() runs as fwh_owner
    assert first is not None
    assert conn.execute(sign_in).fetchone() == first
    assert conn.execute("SELECT public.uuidv7() IS NOT NULL").fetchone() == (True,)


def test_the_search_path_protects_an_unqualified_type(conn: psycopg.Connection) -> None:
    conn.execute("SET ROLE fwh_owner")
    conn.execute(PROBE.format("pg_catalog, pg_temp"))
    conn.execute("GRANT EXECUTE ON FUNCTION public.probe_fn() TO fwh_app")
    become_the_app_with_a_temporary(conn, "uuid")
    assert conn.execute("SELECT public.probe_fn()").fetchone() == (True,)


def test_an_empty_search_path_does_not(conn: psycopg.Connection) -> None:
    # Why the rule exists. If PostgreSQL ever changes this, the rule can be revisited.
    conn.execute("SET ROLE fwh_owner")
    conn.execute(PROBE.format("''"))
    conn.execute("GRANT EXECUTE ON FUNCTION public.probe_fn() TO fwh_app")
    become_the_app_with_a_temporary(conn, "uuid")
    with pytest.raises(errors.CheckViolation, match="domain uuid"):
        conn.execute("SELECT public.probe_fn()")
