"""The schema guards in api/tests/db/test_guard.py fail on a bad schema (#117). Runs as the owner,
because fwh_app can't change a table; every change is rolled back."""

import pytest
from sqlalchemy import Engine, text

from api.tests.db.test_guard import float_columns, missing_calc_version

pytestmark = pytest.mark.owner


@pytest.mark.parametrize("sql_type", ["real", "double precision", "double precision[]", "money"])
def test_a_float_column_is_reported(owner_engine: Engine, sql_type: str) -> None:
    with owner_engine.connect() as conn:
        conn.execute(text(f"ALTER TABLE lots ADD COLUMN bad {sql_type}"))
        assert float_columns(conn) == ["lots.bad"]
        conn.rollback()
        assert float_columns(conn) == []


@pytest.mark.parametrize(
    "change", ["DROP COLUMN calc_version", "ALTER COLUMN calc_version SET DEFAULT 1"]
)
def test_a_derived_table_without_a_calc_version_is_reported(
    owner_engine: Engine, change: str
) -> None:
    with owner_engine.connect() as conn:
        conn.execute(text(f"ALTER TABLE lots {change}"))
        assert missing_calc_version(conn) == ["lots"]
        conn.rollback()
        assert missing_calc_version(conn) == []
