"""securities: shared, read-only to the app, and in step with the API contract."""

import re
from typing import get_args

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from api.schemas.activity import InstrumentRef

pytestmark = pytest.mark.db


@pytest.mark.parametrize("field", ["asset_type", "option_right"])
def test_closed_sets_match_the_api_contract(app_engine: Engine, field: str) -> None:
    with app_engine.connect() as conn:
        definition = conn.execute(
            text("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = :name"),
            {"name": f"securities_{field}_ck"},
        ).scalar_one()
    annotation = InstrumentRef.model_fields[field].annotation
    # An optional Literal is a union, so look one level down for the values.
    literals = [arg for arg in get_args(annotation) if get_args(arg)]
    contract = get_args(literals[0] if literals else annotation)
    assert set(re.findall(r"'([^']+)'", definition)) == set(contract)


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO securities (name, asset_type) VALUES ('X', 'stock')",
        "UPDATE securities SET name = 'X'",
        "DELETE FROM securities",
    ],
)
def test_fwh_app_cannot_change_securities(app_engine: Engine, statement: str) -> None:
    with (
        app_engine.connect() as conn,
        pytest.raises(DBAPIError, match="permission denied for table securities"),
    ):
        conn.execute(text(statement))
