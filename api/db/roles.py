"""Create the fwh_owner and fwh_app roles if missing; otherwise only check them (ADR-0011).

Run as the database superuser: `uv run python -m api.db.roles`, with BOOTSTRAP_DATABASE_URL,
FWH_OWNER_PASSWORD and FWH_APP_PASSWORD set. Roles and passwords are cluster-wide, shared by every
database on the server, so an existing role is never altered: a mismatch stops with an error to fix
by hand. Nothing here prints a URL or a password.
"""

import os
import sys
from collections.abc import Mapping

import psycopg
from psycopg import sql
from sqlalchemy.engine import make_url

OWNER = "fwh_owner"
APP = "fwh_app"
ROLES = (OWNER, APP)
ATTRIBUTES = "LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS"
PRIVILEGED = ("rolsuper", "rolcreaterole", "rolcreatedb", "rolreplication", "rolbypassrls")
# Every way PostgreSQL 16 can log a statement's text, switched off. They are set when the session
# starts, because log_transaction_sample_rate is decided as each transaction begins, before any
# SET LOCAL inside it could apply.
QUIET_LOGGING = {
    "log_statement": "none",
    "log_min_duration_statement": "-1",
    "log_min_duration_sample": "-1",
    "log_statement_sample_rate": "0",
    "log_transaction_sample_rate": "0",
    "log_min_error_statement": "panic",
}


class BootstrapError(Exception):
    """A role exists but could weaken row-level security. The message names no secrets."""


def libpq_url(url: str) -> str:
    """The same URL without a SQLAlchemy driver suffix, as psycopg.connect expects."""
    return make_url(url).set(drivername="postgresql").render_as_string(hide_password=False)


def connect_quietly(conninfo: str) -> psycopg.Connection:
    """A superuser connection on which no statement text reaches the server log."""
    options = " ".join(f"-c {name}={value}" for name, value in QUIET_LOGGING.items())
    return psycopg.connect(conninfo, options=options)


def logging_is_quiet(conn: psycopg.Connection) -> bool:
    return all(
        conn.execute("SELECT current_setting(%s)", (name,)).fetchone() == (value,)
        for name, value in QUIET_LOGGING.items()
    )


def create_role(conn: psycopg.Connection, role: str, password: str) -> None:
    """CREATE ROLE with a SCRAM-SHA-256 verifier made here, so the password never leaves us."""
    verifier = conn.pgconn.encrypt_password(password.encode(), role.encode(), b"scram-sha-256")
    conn.execute(
        sql.SQL("CREATE ROLE {} " + ATTRIBUTES + " PASSWORD {}").format(
            sql.Identifier(role), sql.Literal(verifier.decode())
        )
    )


def check_roles(conn: psycopg.Connection) -> None:
    """Fail unless both roles exist, can log in, hold no privileged attribute and join no role."""
    problems = []
    for role in ROLES:
        row = conn.execute(
            "SELECT rolcanlogin, " + ", ".join(PRIVILEGED) + " FROM pg_roles WHERE rolname = %s",
            (role,),
        ).fetchone()
        if row is None:
            problems.append(f"{role} does not exist")
            continue
        if not row[0]:
            problems.append(f"{role} cannot log in")
        held = [
            name.removeprefix("rol").upper()
            for name, on in zip(PRIVILEGED, row[1:], strict=True)
            if on
        ]
        if held:
            problems.append(f"{role} has {', '.join(held)}")
    # A membership (for example fwh_app in fwh_owner) would let the role take on another role's
    # rights, including the table owner's right to turn row-level security off.
    for member, group in conn.execute(
        """SELECT m.rolname, g.rolname FROM pg_auth_members a
           JOIN pg_roles m ON m.oid = a.member JOIN pg_roles g ON g.oid = a.roleid
           WHERE m.rolname = ANY(%s)""",
        (list(ROLES),),
    ):
        problems.append(f"{member} is a member of {group}")
    if problems:
        raise BootstrapError(
            "; ".join(problems)
            + ". Fix the role by hand; the bootstrap never alters an existing role."
        )


def bootstrap(conn: psycopg.Connection, passwords: Mapping[str, str]) -> list[str]:
    """Create missing roles, check them all and grant this database's access; return those made."""
    if not logging_is_quiet(conn):
        raise BootstrapError("the bootstrap must use connect_quietly, so nothing reaches the log")
    created = []
    for role in ROLES:
        if conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone() is None:
            create_role(conn, role, passwords[role])
            created.append(role)
    check_roles(conn)
    owner, app = sql.Identifier(OWNER), sql.Identifier(APP)
    conn.execute(
        sql.SQL("GRANT CONNECT ON DATABASE {} TO {}, {}").format(
            sql.Identifier(conn.info.dbname), owner, app
        )
    )
    # PUBLIC has this by default. Nothing here needs temporary objects, and a temporary type could
    # shadow a real one inside a function that runs as fwh_owner (#142).
    conn.execute(
        sql.SQL("REVOKE TEMPORARY ON DATABASE {} FROM PUBLIC, {}, {}").format(
            sql.Identifier(conn.info.dbname), owner, app
        )
    )
    # For the schema that migrations install extensions in (0007).
    conn.execute(
        sql.SQL("GRANT CREATE ON DATABASE {} TO {}").format(sql.Identifier(conn.info.dbname), owner)
    )
    conn.execute(sql.SQL("GRANT USAGE, CREATE ON SCHEMA public TO {}").format(owner))
    conn.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(app))
    return created


def role_passwords() -> dict[str, str]:
    """The role passwords from the environment; only used to create a role that is missing."""
    passwords = {
        OWNER: os.environ.get("FWH_OWNER_PASSWORD", ""),
        APP: os.environ.get("FWH_APP_PASSWORD", ""),
    }
    missing = [
        f"FWH_{role.removeprefix('fwh_').upper()}_PASSWORD"
        for role, pw in passwords.items()
        if not pw
    ]
    if missing:
        raise BootstrapError(f"{' and '.join(missing)} not set (see .env.example)")
    return passwords


def main() -> None:
    url = os.environ.get("BOOTSTRAP_DATABASE_URL")
    if not url:
        sys.exit("roles: BOOTSTRAP_DATABASE_URL is not set (the database superuser URL).")
    try:
        with connect_quietly(libpq_url(url)) as conn:
            created = bootstrap(conn, role_passwords())
    except BootstrapError as error:
        sys.exit(f"roles: {error}")
    print(f"roles: created {', '.join(created)}" if created else "roles: existing roles checked")


if __name__ == "__main__":
    main()
