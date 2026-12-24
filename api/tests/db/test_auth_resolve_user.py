"""auth_resolve_user (ADR-0007, ADR-0012): the one way from claims to a user, as fwh_app."""

import time
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from api.db.session import set_current_user
from api.tests.identities import create_person, resolve, unique_claims

pytestmark = pytest.mark.db

EMAIL = "first@example.test"
IDENTITY = "SELECT user_id, issuer, subject, email, email_verified, last_login_at"


def sign_in(engine: Engine, issuer: str, subject: str, email: str = EMAIL) -> UUID:
    with engine.begin() as conn:
        return resolve(conn, issuer, subject, email)


def test_first_call_creates_a_user_and_an_identity(app_engine: Engine) -> None:
    issuer, subject = unique_claims()
    user_id = sign_in(app_engine, issuer, subject)
    assert user_id.version == 7
    with app_engine.begin() as conn:
        set_current_user(conn, user_id)
        assert tuple(conn.execute(text("SELECT id, email FROM users")).one()) == (user_id, EMAIL)
        identity = conn.execute(text(f"{IDENTITY} FROM user_identities")).one()
        assert tuple(identity[:5]) == (user_id, issuer, subject, EMAIL, True)
        assert identity.last_login_at is not None


def test_same_identity_resolves_to_the_same_user(app_engine: Engine) -> None:
    claims = unique_claims()
    assert sign_in(app_engine, *claims) == sign_in(app_engine, *claims)


def test_a_different_subject_or_issuer_is_a_different_user(app_engine: Engine) -> None:
    (issuer, subject), (other_issuer, other_subject) = unique_claims(), unique_claims()
    claims = [(issuer, subject), (issuer, other_subject), (other_issuer, subject)]
    assert len({sign_in(app_engine, *claim) for claim in claims}) == 3


def test_a_later_sign_in_refreshes_the_identity_but_not_users_email(app_engine: Engine) -> None:
    claims = unique_claims()
    seen = []
    for email in (EMAIL, "second@example.test"):
        user_id = sign_in(app_engine, *claims, email)
        with app_engine.begin() as conn:
            set_current_user(conn, user_id)
            seen.append(conn.execute(text(f"{IDENTITY} FROM user_identities")).one())
            assert conn.execute(text("SELECT email FROM users")).scalar_one() == EMAIL
    assert [row.email for row in seen] == [EMAIL, "second@example.test"]
    assert seen[0].last_login_at < seen[1].last_login_at


@pytest.mark.parametrize("scope", ["unset", "set to A"])
def test_the_resolver_is_the_only_way_to_reach_another_user(app_engine: Engine, scope: str) -> None:
    with app_engine.begin() as conn:
        a, b = create_person(conn), create_person(conn)
    with app_engine.begin() as conn:
        if scope == "set to A":
            set_current_user(conn, a.user_id)
        visible = [a.user_id] if scope == "set to A" else []
        assert resolve(conn, b.issuer, b.subject, b.email) == b.user_id
        assert conn.execute(text("SELECT id FROM users")).scalars().all() == visible
        assert conn.execute(text("SELECT user_id FROM user_identities")).scalars().all() == visible


@pytest.mark.parametrize(
    ("claim", "value"),
    [
        ("issuer", None),
        ("issuer", ""),
        ("issuer", "http://idp.example.test"),
        ("issuer", "accounts.example.test"),
        ("issuer", "https://idp.example.test/a b"),
        ("issuer", "https://idp.example.test\n"),
        ("subject", None),
        ("subject", "  "),
        ("email", None),
        ("email", "  "),
    ],
)
def test_bad_claims_are_refused_without_echoing_them(
    app_engine: Engine, claim: str, value: str | None
) -> None:
    issuer, subject = unique_claims()
    claims = {"issuer": issuer, "subject": subject, "email": EMAIL} | {claim: value}
    with app_engine.connect() as conn, pytest.raises(DBAPIError) as error:
        resolve(conn, **claims)
    # The server's own message: SQLAlchemy adds the parameters to str(error).
    message = str(error.value.orig)
    assert f"auth_resolve_user: {claim} must" in message
    assert not [v for v in claims.values() if v and v.strip() and v in message]


@pytest.mark.parametrize("level", ["REPEATABLE READ", "SERIALIZABLE"])
def test_other_isolation_levels_are_refused(app_engine: Engine, level: str) -> None:
    with (
        app_engine.connect().execution_options(isolation_level=level) as conn,
        pytest.raises(DBAPIError, match="must be READ COMMITTED"),
    ):
        resolve(conn, *unique_claims(), EMAIL)


def _wait_until_a_session_waits_for_the_resolver_lock(engine: Engine) -> None:
    waiting = text("""
        SELECT count(*) FROM pg_locks l JOIN pg_database d ON d.oid = l.database
        WHERE d.datname = current_database() AND l.locktype = 'advisory' AND l.classid = 1
          AND l.objsubid = 2 AND NOT l.granted
    """)
    deadline = time.monotonic() + 10
    with engine.connect() as conn:
        while not conn.execute(waiting).scalar_one():
            assert time.monotonic() < deadline, "the second sign-in never waited for the lock"
            time.sleep(0.02)


def test_concurrent_first_sign_ins_get_one_user(app_engine: Engine) -> None:
    claims = unique_claims()
    # Leaving the inner block commits the first sign-in, which lets the second one go on.
    with ThreadPoolExecutor(1) as pool:
        with app_engine.begin() as conn:
            first = resolve(conn, *claims, EMAIL)
            second = pool.submit(sign_in, app_engine, *claims)
            _wait_until_a_session_waits_for_the_resolver_lock(app_engine)
        assert second.result(timeout=30) == first


@pytest.mark.parametrize("name", ["uuid", "text"])
def test_a_callers_temporary_type_is_never_used(app_engine: Engine, name: str) -> None:
    # Its CHECK would run the caller's code as fwh_owner, in the resolver or in uuidv7(), which the
    # id defaults call. This one refuses every value, so using it at all fails the sign-in.
    claims = unique_claims()
    app_engine.dispose()  # a pooled session may have compiled the resolver with the real types
    with app_engine.connect() as conn:
        conn.execute(text("CREATE TEMPORARY TABLE warm_up (id int)"))  # creates pg_temp
        conn.execute(text(f"CREATE DOMAIN pg_temp.{name} AS pg_catalog.{name} CHECK (false)"))
        first = resolve(conn, *claims, EMAIL)
        assert resolve(conn, *claims, EMAIL) == first
