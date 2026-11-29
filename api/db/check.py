"""`make migrations-check`: migrate, test and downgrade a disposable *_test database (ADR-0011).

MIGRATIONS_DATABASE_URL is the superuser URL of a disposable database whose name ends in _test;
FWH_OWNER_PASSWORD and FWH_APP_PASSWORD are the role passwords. Steps: guard the URL, bootstrap the
roles (create if missing, never alter), upgrade head as fwh_owner, run the db-marked tests as
fwh_app (at least one must pass, none may skip), downgrade base, and check nothing is left.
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
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError

from api.db.roles import APP, OWNER, ROLES, BootstrapError, bootstrap, role_passwords

USAGE = (
    "MIGRATIONS_DATABASE_URL must be postgresql://user:password@host[:port]/<name>_test "
    "(the superuser of a disposable database), with no query string"
)
VERSIONS = Path(__file__).resolve().parents[1] / "migrations" / "versions"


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


def run_bootstrap(superuser: URL) -> None:
    with psycopg.connect(libpq(superuser)) as conn:
        name = conn.execute("SELECT current_database()").fetchone()
        if name is None or not str(name[0]).endswith("_test"):
            fail("the connected database is not a *_test database.")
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


def alembic(owner: URL, *args: str) -> None:
    env = {**os.environ, "DATABASE_URL": owner.render_as_string(hide_password=False)}
    if subprocess.run([sys.executable, "-m", "alembic", *args], env=env, check=False).returncode:
        fail(f"alembic {' '.join(args)} failed.")


def run_db_tests(app: URL) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        report = Path(tmp) / "db-tests.xml"
        env = {**os.environ, "TEST_APP_DATABASE_URL": app.render_as_string(hide_password=False)}
        code = subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "-m",
                "db",
                "-p",
                "no:cacheprovider",
                f"--junitxml={report}",
            ],
            env=env,
            check=False,
        ).returncode
        if not report.exists():
            fail(f"pytest wrote no report (exit code {code}).")
        counts = junit_counts(ET.parse(report).getroot())
    passed = counts["tests"] - counts["failures"] - counts["errors"] - counts["skipped"]
    # Exit code 5 catches an empty run, but a fully skipped run exits 0, so check the report too.
    if code != 0 or passed < 1 or counts["skipped"] or counts["failures"] or counts["errors"]:
        fail(
            f"database tests must all run and pass: {passed} passed, {counts['skipped']} skipped, "
            f"{counts['failures']} failed, {counts['errors']} errors (pytest exit code {code})."
        )
    print(f"db tests: {passed} passed, 0 skipped")


def junit_counts(root: ET.Element) -> dict[str, int]:
    suite = root.find("testsuite") if root.tag == "testsuites" else root
    keys = ("tests", "failures", "errors", "skipped")
    if suite is None:
        return dict.fromkeys(keys, 0)
    return {key: int(suite.get(key, "0")) for key in keys}


def check_clean(superuser: URL) -> None:
    with psycopg.connect(libpq(superuser)) as conn:
        left = conn.execute(
            "SELECT tablename FROM pg_tables"
            " WHERE schemaname = 'public' AND tablename <> 'alembic_version'"
        ).fetchall()
    if left:
        fail(f"downgrade base left tables behind: {', '.join(t for (t,) in left)}")
    print("downgrade: only alembic_version left")


def main() -> None:
    superuser = guarded_url(os.environ.get("MIGRATIONS_DATABASE_URL"))
    if not any(VERSIONS.glob("[0-9]*.py")):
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
    alembic(owner, "upgrade", "head")
    run_db_tests(app)
    alembic(owner, "downgrade", "base")
    check_clean(superuser)
    print("migrations-check: passed")


if __name__ == "__main__":
    main()
