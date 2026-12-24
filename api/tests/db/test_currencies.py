"""currencies: shared reference data that the app can only read (ADR-0010 section 2)."""

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

pytestmark = pytest.mark.db


def test_usd_is_seeded_with_two_decimal_places(app_engine: Engine) -> None:
    with app_engine.connect() as conn:
        rows = conn.execute(text("SELECT code, minor_unit FROM currencies")).all()
    assert [tuple(row) for row in rows] == [("USD", 2)]


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO currencies (code, minor_unit) VALUES ('EUR', 2)",
        "UPDATE currencies SET minor_unit = 0",
        "DELETE FROM currencies",
    ],
)
def test_fwh_app_cannot_change_currencies(app_engine: Engine, statement: str) -> None:
    with (
        app_engine.connect() as conn,
        pytest.raises(DBAPIError, match="permission denied for table currencies"),
    ):
        conn.execute(text(statement))
