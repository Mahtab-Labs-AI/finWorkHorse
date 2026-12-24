"""security_identifiers: who may see and write a row, and no overlapping dates (ADR-0009 rule 10).

Only fwh_owner can create a security or a public row, so these tests commit those as the owner and
then try them as fwh_app.
"""

from collections.abc import Iterator
from datetime import date
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import DBAPIError

from api.db.session import set_current_user
from api.tests.identities import create_person

pytestmark = pytest.mark.owner

PUBLIC = ["TICKER", "FIGI", "OCC"]
TENANT = ["CUSIP", "ISIN", "SEDOL", "IBKR_CONID", "BROKER_SYMBOL"]
DELETE = "DELETE FROM security_identifiers"
RLS = "new row violates row-level security policy"


def add(conn: Connection, security_id: UUID, **values: object) -> UUID:
    row = {"security_id": security_id, "value": "TEST", "source": "user"} | values
    if row["id_type"] == "BROKER_SYMBOL":
        row = {"broker": "schwab"} | row
    columns, params = ", ".join(row), ", ".join(f":{column}" for column in row)
    sql = f"INSERT INTO security_identifiers ({columns}) VALUES ({params}) RETURNING id"
    return UUID(str(conn.execute(text(sql), row).scalar_one()))


@pytest.fixture
def security_id(owner_engine: Engine) -> UUID:
    with owner_engine.begin() as conn:
        return add_security(conn)


def add_security(conn: Connection) -> UUID:
    sql = "INSERT INTO securities (name, asset_type, multiplier) VALUES ('T', 'stock', 1)"
    return UUID(str(conn.execute(text(f"{sql} RETURNING id")).scalar_one()))


@pytest.fixture
def owner(owner_engine: Engine) -> Iterator[Connection]:
    """fwh_owner, in a transaction that is always rolled back."""
    with owner_engine.connect() as conn, conn.begin() as transaction:
        yield conn
        transaction.rollback()


@pytest.fixture
def app(app_engine: Engine) -> Iterator[Connection]:
    """fwh_app, in a transaction that is always rolled back."""
    with app_engine.connect() as conn, conn.begin() as transaction:
        yield conn
        transaction.rollback()


@pytest.fixture
def public_ticker(owner_engine: Engine, security_id: UUID) -> UUID:
    with owner_engine.begin() as conn:
        return add(conn, security_id, id_type="TICKER", value=f"T{uuid4()}")


@pytest.fixture(params=["public", "tenant"])
def holder(request: pytest.FixtureRequest) -> tuple[Connection, dict[str, object]]:
    """A connection, and the values of a row it may write: once public, once a user's own."""
    if request.param == "public":
        return request.getfixturevalue("owner"), {"id_type": "TICKER"}
    conn: Connection = request.getfixturevalue("app")
    return conn, {"id_type": "BROKER_SYMBOL", "user_id": create_person(conn).user_id}


Holder = tuple[Connection, dict[str, object]]
JAN, FEB, MAR = date(2026, 1, 1), date(2026, 2, 1), date(2026, 3, 1)


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ({}, {}),
        ({"exchange": "XNYS"}, {"exchange": "XNYS"}),
        ({"valid_to": FEB}, {"valid_from": JAN}),
        ({"valid_from": JAN, "valid_to": MAR}, {"valid_from": FEB}),
    ],
    ids=["both open", "same exchange", "open start", "partial"],
)
def test_overlapping_rows_are_refused(
    holder: Holder, security_id: UUID, first: dict[str, object], second: dict[str, object]
) -> None:
    conn, values = holder
    add(conn, security_id, **values, **first)
    with pytest.raises(DBAPIError, match=r"exclusion constraint .*_no_overlap_excl"):
        add(conn, security_id, **values, **second)


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ({"valid_to": FEB}, {"valid_from": FEB}),
        ({"exchange": "XNYS"}, {"exchange": "XTSE"}),
        ({}, {"value": "OTHER"}),
    ],
    ids=["back to back", "another exchange", "another value"],
)
def test_rows_that_do_not_overlap_are_accepted(
    holder: Holder, security_id: UUID, first: dict[str, object], second: dict[str, object]
) -> None:
    conn, values = holder
    add(conn, security_id, **values, **first)
    add(conn, security_id, **values | second)


def test_a_ticker_keeps_its_case(owner: Connection, security_id: UUID) -> None:
    add(owner, security_id, id_type="TICKER", value="TESTpA")  # A preferred share, as some write it


def test_one_occ_symbol_cannot_name_two_securities(owner: Connection, security_id: UUID) -> None:
    add(owner, security_id, id_type="OCC", value="TEST  270115C00110500")
    with pytest.raises(DBAPIError, match="exclusion constraint"):
        add(owner, add_security(owner), id_type="OCC", value="TEST  270115C00110500")


def test_two_brokers_may_use_one_symbol_for_different_securities(
    app: Connection, owner_engine: Engine, security_id: UUID
) -> None:
    with owner_engine.begin() as conn:
        other = add_security(conn)
    symbol = {"id_type": "BROKER_SYMBOL", "user_id": create_person(app).user_id}
    add(app, security_id, **symbol, broker="schwab")
    add(app, other, **symbol, broker="ibkr")
    with pytest.raises(DBAPIError, match="exclusion constraint"):
        add(app, other, **symbol, broker="schwab")


def test_two_users_hold_the_same_cusip_and_see_only_their_own(
    app: Connection, security_id: UUID
) -> None:
    a, b = create_person(app).user_id, create_person(app).user_id
    cusip = {"id_type": "CUSIP", "value": "TESTCUSIP"}
    ids = {}
    for user in (a, b):
        set_current_user(app, user)
        ids[user] = add(app, security_id, user_id=user, **cusip)
    seen = "SELECT id FROM security_identifiers WHERE id_type = 'CUSIP'"
    assert app.execute(text(seen)).scalars().all() == [ids[b]]  # B is the current user
    for change in ("UPDATE security_identifiers SET verified = true", DELETE):
        assert app.execute(text(f"{change} WHERE id = :id"), {"id": ids[a]}).rowcount == 0
    with pytest.raises(DBAPIError, match=RLS):
        add(app, security_id, user_id=a, id_type="CUSIP", value="OTHERCUSI")


@pytest.mark.parametrize("signed_in", [True, False])
def test_everyone_sees_a_public_row(app: Connection, public_ticker: UUID, signed_in: bool) -> None:
    if signed_in:
        create_person(app)
    sql = text("SELECT count(*) FROM security_identifiers WHERE id = :id")
    assert app.execute(sql, {"id": public_ticker}).scalar_one() == 1


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE security_identifiers SET valid_to = '2026-01-01' WHERE id = :id",
        "UPDATE security_identifiers SET user_id = :me, id_type = 'CUSIP' WHERE id = :id",
        f"{DELETE} WHERE id = :id",
    ],
    ids=["change", "take over", "delete"],
)
def test_the_app_cannot_touch_a_public_row(
    app: Connection, public_ticker: UUID, statement: str
) -> None:
    me = create_person(app).user_id
    assert app.execute(text(statement), {"id": public_ticker, "me": me}).rowcount == 0


def test_the_app_cannot_add_or_publish_a_public_row(app: Connection, security_id: UUID) -> None:
    me = create_person(app).user_id
    own = add(app, security_id, user_id=me, id_type="CUSIP")
    for sql in (
        "INSERT INTO security_identifiers (security_id, id_type, value, source)"
        " VALUES (:security, 'TICKER', 'TEST', 'user')",
        "UPDATE security_identifiers SET user_id = NULL, id_type = 'TICKER' WHERE id = :own",
    ):
        with pytest.raises(DBAPIError, match=RLS), app.begin_nested():
            app.execute(text(sql), {"security": security_id, "own": own})


@pytest.mark.parametrize("id_type", PUBLIC + TENANT)
def test_the_type_decides_whether_a_row_is_public(
    owner: Connection, app: Connection, security_id: UUID, id_type: str
) -> None:
    me = create_person(app).user_id
    allowed, refused = (owner, app) if id_type in PUBLIC else (app, owner)
    users: dict[Connection, dict[str, object]] = {owner: {}, app: {"user_id": me}}
    add(allowed, security_id, id_type=id_type, **users[allowed])
    with pytest.raises(DBAPIError, match='"security_identifiers_scope_ck"'):
        add(refused, security_id, id_type=id_type, **users[refused])


@pytest.mark.parametrize(
    ("values", "constraint"),
    [
        ({"id_type": "OTHER"}, "id_type"),
        ({"source": "other"}, "source"),
        ({"value": ""}, "value_trimmed"),
        ({"value": " TEST"}, "value_trimmed"),
        ({"value": "TEST\n"}, "value_trimmed"),
        # Another spelling would get past the overlap check, here and for exchange and broker.
        ({"id_type": "FIGI", "value": "test"}, "value_upper"),
        ({"id_type": "OCC", "value": "test"}, "value_upper"),
        ({"id_type": "CUSIP", "value": "test"}, "value_upper"),
        ({"id_type": "ISIN", "value": "test"}, "value_upper"),
        ({"id_type": "SEDOL", "value": "test"}, "value_upper"),
        ({"exchange": " "}, "exchange_code"),
        ({"exchange": "xnys"}, "exchange_code"),
        ({"broker": "schwab"}, "broker_only_on_broker_symbols"),
        ({"id_type": "CUSIP", "broker": "schwab"}, "broker_only_on_broker_symbols"),
        ({"id_type": "BROKER_SYMBOL", "broker": None}, "broker_only_on_broker_symbols"),
        ({"id_type": "BROKER_SYMBOL", "broker": "Schwab"}, "broker_code"),
        ({"id_type": "BROKER_SYMBOL", "broker": ""}, "broker_code"),
        ({"id_type": "OCC", "exchange": "XNYS"}, "exchange_only_on_symbols"),
        ({"id_type": "FIGI", "exchange": "XNYS"}, "exchange_only_on_symbols"),
        # An empty range overlaps nothing, so equal dates would get past the overlap check.
        ({"valid_from": JAN, "valid_to": JAN}, "dates"),
        ({"valid_from": FEB, "valid_to": JAN}, "dates"),
    ],
)
def test_bad_values_are_refused(
    owner: Connection,
    app: Connection,
    security_id: UUID,
    values: dict[str, object],
    constraint: str,
) -> None:
    conn = owner
    if values.get("id_type") in TENANT:
        conn, values = app, values | {"user_id": create_person(app).user_id}
    with pytest.raises(DBAPIError, match=f'"security_identifiers_{constraint}_ck"'):
        add(conn, security_id, **{"id_type": "TICKER"} | values)
