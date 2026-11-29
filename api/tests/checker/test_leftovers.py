"""make migrations-check refuses a test database that holds anything a migration could leave."""

from collections.abc import Iterator

import psycopg
import pytest
from sqlalchemy.engine import URL

from api.db.check import check_clean, run_bootstrap

pytestmark = pytest.mark.checker

# (name, create, drop): each is an object a careless downgrade could leave behind in public.
OBJECTS = [
    ("review_composite", "CREATE TYPE public.review_composite AS (field integer)", "TYPE"),
    ("review_enum", "CREATE TYPE public.review_enum AS ENUM ('a')", "TYPE"),
    ("review_view", "CREATE VIEW public.review_view AS SELECT 1 AS one", "VIEW"),
    ("review_seq", "CREATE SEQUENCE public.review_seq", "SEQUENCE"),
    (
        "review_fn",
        "CREATE FUNCTION public.review_fn() RETURNS int LANGUAGE sql AS 'SELECT 1'",
        "FUNCTION",
    ),
]


@pytest.fixture(params=OBJECTS, ids=[name for name, _, _ in OBJECTS])
def leftover(request: pytest.FixtureRequest, superuser_conninfo: str) -> Iterator[str]:
    name, create, kind = request.param
    with psycopg.connect(superuser_conninfo, autocommit=True) as conn:
        conn.execute(create)
        try:
            yield name
        finally:
            conn.execute(f"DROP {kind} public.{name}")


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
