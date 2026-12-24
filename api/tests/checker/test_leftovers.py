"""make migrations-check refuses a test database that holds anything a migration could leave."""

from collections.abc import Iterator

import psycopg
import pytest
from sqlalchemy.engine import URL

from api.db.check import check_clean, run_bootstrap

pytestmark = pytest.mark.checker

FUNCTION = "CREATE FUNCTION public.review_fn() RETURNS int LANGUAGE sql AS 'SELECT 1'"
DEFAULT_PRIVILEGES = "ALTER DEFAULT PRIVILEGES FOR ROLE fwh_owner {} EXECUTE ON FUNCTIONS {} PUBLIC"

# (name in the error, create, drop): each is something a careless downgrade could leave behind.
OBJECTS = [
    (
        "review_composite",
        "CREATE TYPE public.review_composite AS (field integer)",
        "DROP TYPE public.review_composite",
    ),
    ("review_enum", "CREATE TYPE public.review_enum AS ENUM ('a')", "DROP TYPE public.review_enum"),
    (
        "review_view",
        "CREATE VIEW public.review_view AS SELECT 1 AS one",
        "DROP VIEW public.review_view",
    ),
    ("review_seq", "CREATE SEQUENCE public.review_seq", "DROP SEQUENCE public.review_seq"),
    ("schema review_schema", "CREATE SCHEMA review_schema", "DROP SCHEMA review_schema"),
    ("review_fn", FUNCTION, "DROP FUNCTION public.review_fn()"),
    (
        "default privileges of fwh_owner",
        DEFAULT_PRIVILEGES.format("REVOKE", "FROM"),
        DEFAULT_PRIVILEGES.format("GRANT", "TO"),
    ),
]


@pytest.fixture(params=OBJECTS, ids=[name for name, _, _ in OBJECTS])
def leftover(request: pytest.FixtureRequest, superuser_conninfo: str) -> Iterator[str]:
    name, create, drop = request.param
    with psycopg.connect(superuser_conninfo, autocommit=True) as conn:
        conn.execute(create)
        try:
            yield name
        finally:
            conn.execute(drop)


def test_initial_check_refuses_a_leftover(
    leftover: str, superuser_url: URL, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit):
        run_bootstrap(superuser_url)
    error = capsys.readouterr().err
    assert "not empty" in error
    assert leftover in error


def test_post_downgrade_check_refuses_a_leftover(
    leftover: str, superuser_url: URL, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit):
        check_clean(superuser_url)
    error = capsys.readouterr().err
    assert "left objects behind" in error
    assert leftover in error
