"""Migration 0016's downgrade with users' rows in its tables (ADR-0015)."""

from collections.abc import Iterator

import psycopg
import pytest
from sqlalchemy.engine import URL

from api.db.check import catalog_changes, catalog_snapshot
from api.tests.checker.test_default_privileges import run_alembic

pytestmark = pytest.mark.checker

# One person's holding: a purchase and a sale, a confirmed change and row, and flags
ROWS = """
    WITH u AS (INSERT INTO users (email) VALUES ('a@example.test') RETURNING id),
    a AS (INSERT INTO accounts (user_id, name, broker, type)
          SELECT id, 'Main', 'X', 'ira' FROM u RETURNING id, user_id),
    s AS (INSERT INTO securities (name, asset_type, multiplier)
          VALUES ('OLD', 'stock', 1), ('NEW', 'stock', 1) RETURNING id, name),
    t AS (INSERT INTO transactions (user_id, account_id, security_id, type, trade_date, seq, qty,
                                    amount, row_hash)
          SELECT a.user_id, a.id, s.id, 'buy', '2026-01-02', n, 1, -1, n::text
          FROM a, s, generate_series(1, 2) n WHERE s.name = 'OLD'
          RETURNING id, account_id, user_id, security_id, seq),
    c AS (INSERT INTO ticker_changes (user_id, old_security_id, new_security_id, first_day)
          SELECT u.id, o.id, n.id, '2026-02-02' FROM u, s o, s n
          WHERE o.name = 'OLD' AND n.name = 'NEW' RETURNING id, user_id),
    r AS (INSERT INTO ticker_change_rows (user_id, change_id, account_id, txn_id)
          SELECT t.user_id, c.id, t.account_id, t.id FROM t, c)
    INSERT INTO lot_flags (user_id, account_id, security_id, txn_id, reason, row_type, calc_version)
    SELECT t.user_id, t.account_id, t.security_id, t.id, reason, 'buy', 2
    FROM t, unnest(ARRAY['ticker_change', 'needs_review']) reason
    WHERE reason = 'ticker_change' OR seq = 1
"""


@pytest.fixture
def at_0015(superuser_conninfo: str, owner_url: URL) -> Iterator[psycopg.Connection]:
    assert run_alembic(owner_url, "upgrade", "0015").returncode == 0
    try:
        with psycopg.connect(superuser_conninfo, autocommit=True) as conn:
            yield conn
            conn.execute("TRUNCATE users, securities CASCADE")
    finally:
        assert run_alembic(owner_url, "downgrade", "base").returncode == 0


def test_the_downgrade_keeps_a_flag_for_every_withheld_ticker(
    at_0015: psycopg.Connection, owner_url: URL
) -> None:
    before = catalog_snapshot(at_0015)
    assert run_alembic(owner_url, "upgrade", "0016").returncode == 0
    at_0015.execute(ROWS)
    flags = "SELECT reason, count(*) FROM lot_flags GROUP BY reason ORDER BY reason"
    assert at_0015.execute(flags).fetchall() == [("needs_review", 1), ("ticker_change", 2)]
    assert run_alembic(owner_url, "downgrade", "0015").returncode == 0
    assert catalog_changes(before, catalog_snapshot(at_0015)) == []  # Forced RLS included
    # One transaction had both reasons, so its two flags are one now
    assert at_0015.execute(flags).fetchall() == [("needs_review", 2)]
    assert at_0015.execute("SELECT count(*) FROM transactions").fetchone() == (2,)
