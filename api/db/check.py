"""`make migrations-check`: migrate, test and downgrade a disposable *_test database (ADR-0011).

MIGRATIONS_DATABASE_URL is the superuser URL of a disposable database whose name ends in _test;
FWH_OWNER_PASSWORD and FWH_APP_PASSWORD are the role passwords. Steps: guard the URL, bootstrap the
roles (create if missing, never alter), upgrade one revision at a time as fwh_owner with a catalog
snapshot before each, run the db tests as fwh_app and the owner tests as fwh_owner (at least one
must pass, none may skip), downgrade one revision at a time requiring each catalog to match its
snapshot (ADR-0012), check nothing is left, then run the checker tests as the superuser.
Nothing here prints a URL or a password.
"""

import os
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import NoReturn

import psycopg
from alembic.config import Config
from alembic.script import ScriptDirectory
from alembic.script.revision import RevisionError
from alembic.util import CommandError
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError

from api.db.roles import (
    APP,
    OWNER,
    ROLES,
    BootstrapError,
    bootstrap,
    connect_quietly,
    role_passwords,
)

USAGE = (
    "MIGRATIONS_DATABASE_URL must be postgresql://user:password@host[:port]/<name>_test "
    "(the superuser of a disposable database), with no query string"
)
ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"
# Never passed to a child process: each child gets only the URLs it needs. The checker pass also
# gets the owner URL for its alembic test; it already holds the superuser URL, so that adds nothing.
CREDENTIAL_VARS = {
    "MIGRATIONS_DATABASE_URL",
    "BOOTSTRAP_DATABASE_URL",
    "DATABASE_URL",
    "TEST_APP_DATABASE_URL",
    "TEST_SUPERUSER_DATABASE_URL",
    "TEST_OWNER_DATABASE_URL",
    "FWH_OWNER_PASSWORD",
    "FWH_APP_PASSWORD",
}


def fail(message: str) -> NoReturn:
    print(f"migrations-check: {message}", file=sys.stderr)
    sys.exit(1)


def guarded_url(raw: str | None) -> URL:
    """The superuser URL, only if it names a disposable *_test database and carries no query."""
    if not raw:
        fail(f"MIGRATIONS_DATABASE_URL is not set. {USAGE}.")
    try:
        url = make_url(raw)
    except ArgumentError:
        fail(f"{USAGE}.")
    database = url.database or ""
    if not url.drivername.startswith("postgresql") or url.query or not database.endswith("_test"):
        fail(f"{USAGE}.")
    if any(ch in database for ch in "/#?"):
        fail(f"{USAGE}.")
    return url.set(drivername="postgresql+psycopg")


def libpq(url: URL) -> str:
    return url.set(drivername="postgresql").render_as_string(hide_password=False)


def password_hashes(conn: psycopg.Connection) -> dict[str, str | None]:
    rows = conn.execute(
        "SELECT rolname, rolpassword FROM pg_authid WHERE rolname = ANY(%s)", (list(ROLES),)
    ).fetchall()
    return {name: hashed for name, hashed in rows}


# Schemas that PostgreSQL doesn't make itself; public is also there from the start.
OWN_SCHEMAS = "n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'"
# Anything a migration could leave behind, apart from the alembic_version table itself.
LEFTOVERS = f"""
    SELECT CASE c.relkind WHEN 'c' THEN 'type ' ELSE 'relation ' END || c.relname
      FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
     WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm', 'S', 'f', 'c')
       AND c.relname <> 'alembic_version'
    UNION ALL SELECT 'function ' || p.proname FROM pg_proc p
      JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = 'public'
    UNION ALL SELECT 'type ' || t.typname FROM pg_type t
      JOIN pg_namespace n ON n.oid = t.typnamespace
     WHERE n.nspname = 'public' AND t.typrelid = 0 AND t.typelem = 0
    UNION ALL SELECT 'schema ' || n.nspname FROM pg_namespace n
     WHERE {OWN_SCHEMAS} AND n.nspname <> 'public'
    UNION ALL SELECT 'extension ' || extname FROM pg_extension WHERE extname <> 'plpgsql'
    UNION ALL SELECT 'default privileges of ' || pg_get_userbyid(defaclrole) FROM pg_default_acl
"""


def leftovers(conn: psycopg.Connection) -> list[str]:
    found = [str(name) for (name,) in conn.execute(LEFTOVERS)]
    version_table = conn.execute("SELECT to_regclass('public.alembic_version')").fetchone()
    if version_table and version_table[0] is not None:
        version = conn.execute("SELECT count(*) FROM alembic_version").fetchone()
        if version and version[0]:
            found.append("an alembic_version row")
    return found


def run_bootstrap(superuser: URL) -> None:
    with connect_quietly(libpq(superuser)) as conn:
        name = conn.execute("SELECT current_database()").fetchone()
        if name is None or not str(name[0]).endswith("_test"):
            fail("the connected database is not a *_test database.")
        # A failed earlier run leaves the schema at head, and upgrading again would test nothing.
        if left := leftovers(conn):
            fail(f"the test database is not empty ({', '.join(left[:5])}); drop and recreate it.")
        before = password_hashes(conn)
        try:
            created = bootstrap(conn, role_passwords())
            conn.commit()
            after_first = password_hashes(conn)
            bootstrap(conn, role_passwords())  # a second pass must change nothing
            conn.commit()
        except BootstrapError as error:
            fail(str(error))
        if password_hashes(conn) != after_first or any(
            after_first[r] != h for r, h in before.items()
        ):
            fail("the bootstrap changed an existing role's password.")
    print(f"roles: {'created ' + ', '.join(created) if created else 'existing roles checked'}")


def sign_in(url: URL, role: str) -> None:
    try:
        psycopg.connect(libpq(url)).close()
    except psycopg.OperationalError:
        fail(
            f"could not sign in as {role}. If the roles already exist with other credentials, "
            "set FWH_OWNER_PASSWORD and FWH_APP_PASSWORD to match; they are never reset."
        )


def child_env(urls: dict[str, URL]) -> dict[str, str]:
    """os.environ without any credential, plus only the URLs this child process may use."""
    env = {k: v for k, v in os.environ.items() if k not in CREDENTIAL_VARS}
    return env | {name: url.render_as_string(hide_password=False) for name, url in urls.items()}


def alembic(owner: URL, *args: str) -> None:
    env = child_env({"DATABASE_URL": owner})
    if subprocess.run([sys.executable, "-m", "alembic", *args], env=env, check=False).returncode:
        fail(f"alembic {' '.join(args)} failed.")


def run_tests(marker: str, urls: dict[str, URL]) -> None:
    """Run one marker's tests with only `urls` in the environment; all must run and pass."""
    with tempfile.TemporaryDirectory() as tmp:
        report = Path(tmp) / "report.xml"
        pytest = ["-m", "pytest", "-m", marker, "-p", "no:cacheprovider", f"--junitxml={report}"]
        env = child_env(urls)
        code = subprocess.run([sys.executable, *pytest], env=env, check=False).returncode
        if not report.exists():
            fail(f"pytest wrote no report (exit code {code}).")
        counts = junit_counts(ET.parse(report).getroot())
    passed = counts["tests"] - counts["failures"] - counts["errors"] - counts["skipped"]
    # Exit code 5 catches an empty run, but a fully skipped run exits 0, so check the report too.
    if code != 0 or passed < 1 or counts["skipped"] or counts["failures"] or counts["errors"]:
        fail(
            f"{marker} tests must all run and pass: {passed} passed, {counts['skipped']} skipped, "
            f"{counts['failures']} failed, {counts['errors']} errors (pytest exit code {code})."
        )
    print(f"{marker} tests: {passed} passed, 0 skipped")


def junit_counts(root: ET.Element) -> dict[str, int]:
    suite = root.find("testsuite") if root.tag == "testsuites" else root
    keys = ("tests", "failures", "errors", "skipped")
    if suite is None:
        return dict.fromkeys(keys, 0)
    return {key: int(suite.get(key, "0")) for key in keys}


def check_clean(superuser: URL, step: str = "downgrade base") -> None:
    with psycopg.connect(libpq(superuser)) as conn:
        left = leftovers(conn)
    if left:
        fail(f"{step} left objects behind: {', '.join(left)}")
    print(f"{step}: nothing left but an empty alembic_version")


def revisions() -> list[tuple[str, str]]:
    """(revision, the revision it downgrades to), oldest first, from alembic.ini."""
    try:
        script = ScriptDirectory.from_config(Config(str(ALEMBIC_INI)))
        heads = script.get_heads()
        history = list(script.walk_revisions())
    except (CommandError, RevisionError, OSError) as error:
        fail(f"could not read the migration history: {error}")
    if len(heads) > 1:
        fail("the migrations have more than one head.")
    steps = []
    for script_revision in reversed(history):
        parent = script_revision.down_revision
        if parent is not None and not isinstance(parent, str):
            fail(f"{script_revision.revision} merges branches, which this check does not support.")
        steps.append((script_revision.revision, parent or "base"))
    return steps


def acl(column: str, default: str) -> str:
    """The effective ACL as sorted text. A null ACL means PostgreSQL's built-in default, so it is
    expanded with `default`: a downgrade that grants back exactly what was revoked then matches."""
    return (
        f"array_to_string(ARRAY(SELECT x::text FROM unnest(coalesce({column}, {default})) x "
        "ORDER BY 1), ' ')"
    )


# acldefault takes a "char" object kind: 's' for sequences, 'r' for other relations.
RELATION_DEFAULT_ACL = (
    "acldefault((CASE c.relkind WHEN 'S' THEN 's' ELSE 'r' END)::\"char\", c.relowner)"
)
PUBLIC_ONLY = "JOIN pg_namespace n ON n.oid = {}.{} WHERE n.nspname = 'public'"
# Rows keyed by names, never OIDs; alembic_version is left out because base keeps it, empty.
# Each entry is (how many leading columns name the row, query).
CATALOG = {
    "relation": (
        1,
        f"""
        SELECT c.relname, c.relkind::text, pg_get_userbyid(c.relowner), c.relrowsecurity,
               c.relforcerowsecurity, array_to_string(c.reloptions, ' '),
               {acl("c.relacl", RELATION_DEFAULT_ACL)},
               CASE WHEN c.relkind IN ('v', 'm') THEN pg_get_viewdef(c.oid) END
        FROM pg_class c {PUBLIC_ONLY.format("c", "relnamespace")}
          AND c.relname NOT IN ('alembic_version', 'alembic_version_pkc')""",
    ),
    "column": (
        2,
        f"""
        SELECT c.relname, a.attname, format_type(a.atttypid, a.atttypmod), a.attnotnull,
               pg_get_expr(d.adbin, d.adrelid), {acl("a.attacl", "'{}'::aclitem[]")}
        FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid
        LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
        {PUBLIC_ONLY.format("c", "relnamespace")} AND a.attnum > 0 AND NOT a.attisdropped
          AND c.relkind IN ('r', 'p', 'v', 'm', 'f', 'c') AND c.relname <> 'alembic_version'""",
    ),
    "constraint": (
        2,
        f"""
        SELECT coalesce(c.relname, format_type(k.contypid, NULL)), k.conname,
               pg_get_constraintdef(k.oid)
        FROM pg_constraint k LEFT JOIN pg_class c ON c.oid = k.conrelid
        {PUBLIC_ONLY.format("k", "connamespace")} AND k.conname <> 'alembic_version_pkc'""",
    ),
    "index": (
        1,
        """
        SELECT indexname, indexdef FROM pg_indexes
        WHERE schemaname = 'public' AND tablename <> 'alembic_version'""",
    ),
    "policy": (
        2,
        f"""
        SELECT c.relname, p.polname, p.polcmd::text, p.polpermissive,
               array_to_string(ARRAY(SELECT CASE r WHEN 0 THEN 'public' ELSE pg_get_userbyid(r) END
                                     FROM unnest(p.polroles) r ORDER BY 1), ' '),
               pg_get_expr(p.polqual, p.polrelid), pg_get_expr(p.polwithcheck, p.polrelid)
        FROM pg_policy p JOIN pg_class c ON c.oid = p.polrelid
        {PUBLIC_ONLY.format("c", "relnamespace")}""",
    ),
    "function": (
        1,
        f"""
        SELECT p.oid::regprocedure::text, pg_get_userbyid(p.proowner), p.prosecdef,
               array_to_string(p.proconfig, ' '), {acl("p.proacl", "acldefault('f', p.proowner)")},
               CASE WHEN p.prokind IN ('f', 'p') THEN pg_get_functiondef(p.oid) END
        FROM pg_proc p {PUBLIC_ONLY.format("p", "pronamespace")}""",
    ),
    "default privileges": (
        3,
        f"""
        SELECT pg_get_userbyid(d.defaclrole), coalesce(n.nspname, 'global'),
               d.defaclobjtype::text, {acl("d.defaclacl", "'{}'::aclitem[]")}
        FROM pg_default_acl d LEFT JOIN pg_namespace n ON n.oid = d.defaclnamespace""",
    ),
    "trigger": (
        2,
        f"""
        SELECT c.relname, t.tgname, pg_get_triggerdef(t.oid), t.tgenabled::text
        FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid
        {PUBLIC_ONLY.format("c", "relnamespace")} AND NOT t.tgisinternal""",
    ),
    # Standalone types, with a domain's NOT NULL and DEFAULT; composite types are relations, and
    # array types follow their element.
    "type": (
        1,
        f"""
        SELECT t.typname, t.typtype::text, pg_get_userbyid(t.typowner),
               format_type(t.typbasetype, t.typtypmod), t.typnotnull, t.typdefault,
               {acl("t.typacl", "acldefault('T', t.typowner)")},
               array_to_string(ARRAY(SELECT e.enumlabel FROM pg_enum e WHERE e.enumtypid = t.oid
                                     ORDER BY e.enumsortorder), ' ')
        FROM pg_type t {PUBLIC_ONLY.format("t", "typnamespace")}
          AND t.typrelid = 0 AND t.typelem = 0""",
    ),
    "schema": (
        1,
        f"""
        SELECT n.nspname, pg_get_userbyid(n.nspowner),
               {acl("n.nspacl", "acldefault('n', n.nspowner)")}
        FROM pg_namespace n WHERE {OWN_SCHEMAS}""",
    ),
    "extension": (
        1,
        """
        SELECT e.extname, pg_get_userbyid(e.extowner), n.nspname, e.extversion
        FROM pg_extension e JOIN pg_namespace n ON n.oid = e.extnamespace""",
    ),
}
Snapshot = dict[str, dict[tuple[object, ...], tuple[object, ...]]]


def catalog_snapshot(conn: psycopg.Connection) -> Snapshot:
    snapshot: Snapshot = {}
    for section, (width, query) in CATALOG.items():
        rows = conn.execute(query).fetchall()
        snapshot[section] = {tuple(row[:width]): tuple(row) for row in rows}
        if len(snapshot[section]) != len(rows):  # a merged key could hide a change
            fail(f"the {section} section of the catalog snapshot has duplicate keys.")
    return snapshot


def snapshot(superuser: URL) -> Snapshot:
    with psycopg.connect(libpq(superuser)) as conn:
        return catalog_snapshot(conn)


def catalog_changes(before: Snapshot, after: Snapshot) -> list[str]:
    """Section and key of every row that differs: catalog names only, never data."""
    changes = []
    for section, rows in before.items():
        for key in sorted(rows.keys() | after[section].keys(), key=str):
            if rows.get(key) != after[section].get(key):
                state = "gone" if key not in after[section] else "changed"
                state = "added" if key not in rows else state
                changes.append(f"{section} {'.'.join(map(str, key))} {state}")
    return changes


def step_down(owner: URL, superuser: URL, revision: str, parent: str, before: Snapshot) -> None:
    alembic(owner, "downgrade", parent)
    if changes := catalog_changes(before, snapshot(superuser)):
        fail(f"the downgrade of {revision} did not restore the catalog: {'; '.join(changes)}")
    print(f"downgrade {revision}: the catalog matches the snapshot taken before it ran")


def main() -> None:
    superuser = guarded_url(os.environ.get("MIGRATIONS_DATABASE_URL"))
    steps = revisions()
    if not steps:
        fail("no migrations found in api/migrations/versions.")
    try:
        passwords = role_passwords()
    except BootstrapError as error:
        fail(str(error))
    owner = superuser.set(username=OWNER, password=passwords[OWNER])
    app = superuser.set(username=APP, password=passwords[APP])

    run_bootstrap(superuser)
    sign_in(owner, OWNER)
    sign_in(app, APP)
    # Each baseline is taken before its migration has ever run, so no downgrade bug can be in it.
    baselines = {}
    for revision, _ in steps:
        baselines[revision] = snapshot(superuser)
        alembic(owner, "upgrade", revision)
    run_tests("db", {"TEST_APP_DATABASE_URL": app})  # the db tests only ever see fwh_app
    # The owner URL is built here and never in .env.example, compose or CI configuration.
    # The app URL lets a test create shared rows as the owner and then try them as the app.
    run_tests("owner", {"TEST_OWNER_DATABASE_URL": owner, "TEST_APP_DATABASE_URL": app})
    for revision, parent in reversed(steps):
        step_down(owner, superuser, revision, parent, baselines[revision])
    check_clean(superuser)
    # Tests of this checker and the bootstrap, as the superuser, on the now empty database. The
    # owner URL is passed only for the test that runs alembic as fwh_owner.
    run_tests(
        "checker", {"TEST_SUPERUSER_DATABASE_URL": superuser, "TEST_OWNER_DATABASE_URL": owner}
    )
    check_clean(superuser, "checker tests")
    print("migrations-check: passed")


if __name__ == "__main__":
    main()
