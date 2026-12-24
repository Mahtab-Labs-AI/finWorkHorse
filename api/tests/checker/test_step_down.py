"""The step-down snapshot notices what a careless downgrade could leave behind (ADR-0012)."""

from collections.abc import Iterator

import psycopg
import pytest

from api.db.check import catalog_changes, catalog_snapshot

pytestmark = pytest.mark.checker

TRIGGER_FN = (
    "CREATE FUNCTION public.review_tg() RETURNS trigger LANGUAGE plpgsql AS 'BEGIN RETURN NEW; END'"
)
# (id, change a downgrade could leave behind, what catalog_changes must report)
CHANGES = [
    (
        "column default",
        "ALTER TABLE public.review_t ALTER COLUMN id SET DEFAULT gen_random_uuid()",
        "column review_t.id changed",
    ),
    ("table grant", "GRANT SELECT ON public.review_t TO fwh_app", "relation review_t changed"),
    (
        "column grant",
        "GRANT SELECT (id) ON public.review_t TO fwh_app",
        "column review_t.id changed",
    ),
    (
        "constraint",
        "ALTER TABLE public.review_t ADD CONSTRAINT review_ck CHECK (true)",
        "constraint review_t.review_ck added",
    ),
    ("index", "CREATE INDEX review_ix ON public.review_t (id)", "index review_ix added"),
    ("forced rls", "ALTER TABLE public.review_t FORCE ROW LEVEL SECURITY", "relation review_t"),
    ("reloptions", "ALTER TABLE public.review_t SET (fillfactor = 70)", "relation review_t"),
    (
        "policy",
        "CREATE POLICY review_p ON public.review_t USING (true)",
        "policy review_t.review_p added",
    ),
    (
        "function",
        "CREATE FUNCTION public.review_fn() RETURNS int LANGUAGE sql AS 'SELECT 1'",
        "function review_fn() added",
    ),
    (
        "trigger",
        f"{TRIGGER_FN}; CREATE TRIGGER review_tr BEFORE INSERT ON public.review_t "
        "FOR EACH ROW EXECUTE FUNCTION public.review_tg()",
        "trigger review_t.review_tr added",
    ),
    ("enum type", "CREATE TYPE public.review_e AS ENUM ('a')", "type review_e added"),
    ("schema grant", "GRANT CREATE ON SCHEMA public TO fwh_app", "schema public changed"),
    ("schema", "CREATE SCHEMA review_s", "schema review_s added"),
    (
        "extension",
        "CREATE SCHEMA review_s; CREATE EXTENSION btree_gist SCHEMA review_s",
        "extension btree_gist added",
    ),
    (
        "default privileges",
        "ALTER DEFAULT PRIVILEGES FOR ROLE fwh_owner REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC",
        "default privileges fwh_owner.global.f added",
    ),
]


@pytest.fixture
def conn(superuser_conninfo: str) -> Iterator[psycopg.Connection]:
    """A superuser connection whose changes are all rolled back."""
    with psycopg.connect(superuser_conninfo) as connection:
        connection.execute("CREATE TABLE public.review_t (id uuid PRIMARY KEY)")
        try:
            yield connection
        finally:
            connection.rollback()


def test_an_unchanged_catalog_matches(conn: psycopg.Connection) -> None:
    assert catalog_changes(catalog_snapshot(conn), catalog_snapshot(conn)) == []


@pytest.mark.parametrize(
    ("change", "reported"), [c[1:] for c in CHANGES], ids=[c[0] for c in CHANGES]
)
def test_a_change_is_reported_by_name(conn: psycopg.Connection, change: str, reported: str) -> None:
    before = catalog_snapshot(conn)
    conn.execute(change)
    changes = catalog_changes(before, catalog_snapshot(conn))
    assert any(line.startswith(reported) for line in changes), changes


# (id, an object that already exists, a change to it, what catalog_changes must report)
ALTERATIONS = [
    (
        "view definition",
        "CREATE VIEW public.review_v AS SELECT 1 AS one",
        "CREATE OR REPLACE VIEW public.review_v AS SELECT 2 AS one",
        "relation review_v changed",
    ),
    (
        "domain not null",
        "CREATE DOMAIN public.review_d AS int",
        "ALTER DOMAIN public.review_d SET NOT NULL",
        "type review_d changed",
    ),
    (
        "domain default",
        "CREATE DOMAIN public.review_d AS int",
        "ALTER DOMAIN public.review_d SET DEFAULT 42",
        "type review_d changed",
    ),
]


@pytest.mark.parametrize(
    ("existing", "change", "reported"),
    [a[1:] for a in ALTERATIONS],
    ids=[a[0] for a in ALTERATIONS],
)
def test_a_change_to_an_existing_object_is_reported(
    conn: psycopg.Connection, existing: str, change: str, reported: str
) -> None:
    conn.execute(existing)
    before = catalog_snapshot(conn)
    conn.execute(change)
    assert catalog_changes(before, catalog_snapshot(conn)) == [reported]


def test_privileges_granted_back_exactly_match(conn: psycopg.Connection) -> None:
    # A null ACL is the built-in default; revoking and granting back stores it explicitly, which
    # is the same privileges and must not count as a change (0003's downgrade does this).
    conn.execute("CREATE FUNCTION public.review_fn() RETURNS int LANGUAGE sql AS 'SELECT 1'")
    before = catalog_snapshot(conn)
    conn.execute("REVOKE EXECUTE ON FUNCTION public.review_fn() FROM PUBLIC")
    conn.execute("GRANT EXECUTE ON FUNCTION public.review_fn() TO PUBLIC")
    conn.execute("GRANT SELECT ON public.review_t TO fwh_app")
    conn.execute("REVOKE SELECT ON public.review_t FROM fwh_app")
    assert catalog_changes(before, catalog_snapshot(conn)) == []


def test_same_named_domain_constraints_are_kept_apart(conn: psycopg.Connection) -> None:
    for domain in ("review_d1", "review_d2"):
        conn.execute(f"CREATE DOMAIN public.{domain} AS int CONSTRAINT positive CHECK (VALUE > 0)")
    before = catalog_snapshot(conn)
    conn.execute("ALTER DOMAIN public.review_d1 DROP CONSTRAINT positive")
    changes = catalog_changes(before, catalog_snapshot(conn))
    assert changes == ["constraint review_d1.positive gone"]
