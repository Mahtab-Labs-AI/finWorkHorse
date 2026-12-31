"""Migration 0017 on a database that already has transactions, and back again (#295)."""

from collections.abc import Iterator

import psycopg
import pytest
from sqlalchemy.engine import URL

from api.db.check import catalog_changes, catalog_snapshot
from api.tests.checker.test_default_privileges import run_alembic

pytestmark = pytest.mark.checker

BEFORE = """
    WITH u AS (INSERT INTO users (email) VALUES ('a@example.test') RETURNING id),
    a AS (INSERT INTO accounts (user_id, name, broker, type)
          SELECT id, 'Main', 'X', 'ira' FROM u RETURNING id, user_id),
    b AS (INSERT INTO import_batches (user_id, account_id, file_key, kind, row_count)
          SELECT user_id, id, 'file', 'transactions', 1 FROM a RETURNING id, user_id, account_id)
    INSERT INTO transactions (user_id, account_id, import_batch_id, type, trade_date, seq, amount,
                              row_hash)
    SELECT user_id, account_id, id, 'other', '2026-01-02', 1, 5, 'one' FROM b
"""


@pytest.fixture
def at_0016(superuser_conninfo: str, owner_url: URL) -> Iterator[psycopg.Connection]:
    assert run_alembic(owner_url, "upgrade", "0016").returncode == 0
    try:
        with psycopg.connect(superuser_conninfo, autocommit=True) as conn:
            yield conn
            conn.execute("TRUNCATE users CASCADE")
    finally:
        assert run_alembic(owner_url, "downgrade", "base").returncode == 0


def test_rows_from_before_stay_as_they_are(at_0016: psycopg.Connection, owner_url: URL) -> None:
    before = catalog_snapshot(at_0016)
    at_0016.execute(BEFORE)
    rows = "SELECT id, type, amount, row_hash FROM transactions"
    old = at_0016.execute(rows).fetchall()
    assert run_alembic(owner_url, "upgrade", "0017").returncode == 0
    assert at_0016.execute("SELECT posted_date FROM transactions").fetchall() == [(None,)]
    assert at_0016.execute("SELECT duplicate_count FROM import_batches").fetchall() == [(0,)]
    at_0016.execute("""INSERT INTO import_review_rows (user_id, account_id, txn_id, reason, line)
                       SELECT user_id, account_id, id, 'option', 2 FROM transactions""")
    assert run_alembic(owner_url, "downgrade", "0016").returncode == 0
    assert catalog_changes(before, catalog_snapshot(at_0016)) == []
    # The row in review keeps its transaction, so its ticker stays without lots
    assert at_0016.execute(rows).fetchall() == old
