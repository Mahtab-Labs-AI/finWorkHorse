"""public.uuidv7(): the database default for every id (ADR-0012 decision 5), called as fwh_app."""

import uuid

import pytest
from sqlalchemy import Engine, text

pytestmark = pytest.mark.db


def test_ids_are_distinct_version_7_with_the_rfc_variant(app_engine: Engine) -> None:
    with app_engine.connect() as conn:
        ids = conn.execute(text("SELECT public.uuidv7() FROM generate_series(1, 1000)")).scalars()
        values = [uuid.UUID(str(value)) for value in ids]
    assert len(set(values)) == 1000
    assert {value.version for value in values} == {7}
    assert {value.variant for value in values} == {uuid.RFC_4122}


def test_the_first_48_bits_are_the_creation_time_in_milliseconds(app_engine: Engine) -> None:
    now_ms = "floor(extract(epoch FROM clock_timestamp()) * 1000)::bigint"
    with app_engine.connect() as conn:
        before = conn.execute(text(f"SELECT {now_ms}")).scalar_one()
        value = uuid.UUID(str(conn.execute(text("SELECT public.uuidv7()")).scalar_one()))
        after = conn.execute(text(f"SELECT {now_ms}")).scalar_one()
    assert before <= value.int >> 80 <= after


def test_ids_from_later_milliseconds_sort_later(app_engine: Engine) -> None:
    # Order within one millisecond is not promised (ADR-0012), so the two calls are 2 ms apart.
    with app_engine.connect() as conn:
        earlier = conn.execute(text("SELECT public.uuidv7()")).scalar_one()
        conn.execute(text("SELECT pg_sleep(0.002)"))
        later = conn.execute(text("SELECT public.uuidv7()")).scalar_one()
        ordered_in_postgres = conn.execute(
            text("SELECT CAST(:earlier AS uuid) < CAST(:later AS uuid)"),
            {"earlier": str(earlier), "later": str(later)},
        ).scalar_one()
    assert uuid.UUID(str(earlier)).int < uuid.UUID(str(later)).int
    assert ordered_in_postgres is True
