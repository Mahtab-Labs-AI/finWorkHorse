"""Save an account's lots, closures and flags (FR-05, ADR-0010 section 8).

Both functions work in the caller's transaction and never commit, so a change to the transactions
and the rebuild after it succeed or fail together. Whoever changes an account's transactions calls
lock_account first: changing them before the lock could deadlock with a rebuild.
"""

from collections.abc import Sequence
from dataclasses import asdict
from typing import NamedTuple
from uuid import UUID

from sqlalchemy import Connection, text

from analytics.lots import CALC_VERSION
from api.lots.stored import StoredTransaction, build_lots

# Row-level security shows all of the user's accounts, so every statement names the account.
TRANSACTIONS = """
    SELECT t.id::text AS txn_id, t.trade_date, t.executed_at, t.seq, t.type,
           t.security_id::text AS security_id, s.asset_type,
           s.underlying_id::text AS underlying_id, t.qty, t.amount, t.accrued_interest
    FROM transactions t LEFT JOIN securities s ON s.id = t.security_id
    WHERE t.account_id = :account_id
"""
# Other tables point at lots, so a lot that still exists is updated and never deleted.
DELETES = (
    "DELETE FROM lot_closures WHERE account_id = :account_id",
    "DELETE FROM lot_flags WHERE account_id = :account_id",
    """DELETE FROM lots WHERE account_id = :account_id
       AND (open_txn_id IS NULL OR open_txn_id <> ALL(CAST(:open_txn_ids AS uuid[])))""",
)
SAVE_LOT = """
    INSERT INTO lots (user_id, account_id, security_id, open_txn_id, open_date, qty_open,
                      qty_remaining, cost_total, cost_remaining, basis_status, status, calc_version)
    VALUES (:user_id, :account_id, :security_id, :open_txn_id, :open_date, :qty_open,
            :qty_remaining, :cost_total, :cost_remaining, :basis_status, :status, :calc_version)
    ON CONFLICT (open_txn_id) DO UPDATE SET
        security_id = excluded.security_id, open_date = excluded.open_date,
        qty_open = excluded.qty_open, qty_remaining = excluded.qty_remaining,
        cost_total = excluded.cost_total, cost_remaining = excluded.cost_remaining,
        basis_status = excluded.basis_status, status = excluded.status,
        calc_version = excluded.calc_version
"""
SAVE_CLOSURE = """
    INSERT INTO lot_closures (user_id, account_id, lot_id, close_txn_id, close_date, qty, proceeds,
                              cost, premium_carried, realized_pnl, term, basis_status, calc_version)
    SELECT user_id, account_id, id, :close_txn_id, :close_date, :qty, :proceeds,
           :cost, :premium_carried, :realized_pnl, :term, basis_status, calc_version
    FROM lots WHERE open_txn_id = :open_txn_id
"""
SAVE_FLAG = """
    INSERT INTO lot_flags (user_id, account_id, security_id, txn_id, reason, row_type,
                           qty_unmatched, proceeds_unmatched, calc_version)
    VALUES (:user_id, :account_id, :security_id, :txn_id, :reason, :row_type,
            :qty_unmatched, :proceeds_unmatched, :calc_version)
"""


class Account(NamedTuple):
    user_id: UUID
    lot_method: str


def lock_account(conn: Connection, account_id: UUID) -> Account:
    """Make other rebuilds of the account wait until this transaction ends."""
    sql = "SELECT user_id, lot_method FROM accounts WHERE id = :id FOR NO KEY UPDATE"
    row = conn.execute(text(sql), {"id": account_id}).one_or_none()
    if row is None:  # Row-level security hides another user's account
        raise LookupError("no such account")
    return Account(*row)


def rebuild_lots(conn: Connection, account_id: UUID) -> None:
    """Replace the account's saved lots, closures and flags with those of its transactions."""
    account = lock_account(conn, account_id)
    if account.lot_method != "FIFO":
        raise ValueError(f"the lot engine has no {account.lot_method} yet")
    keys = {"user_id": account.user_id, "account_id": account_id, "calc_version": CALC_VERSION}
    # Read after the lock, so that it includes what an earlier rebuild's transaction saved.
    found = conn.execute(text(TRANSACTIONS), keys).mappings()
    rows = build_lots(StoredTransaction(**row) for row in found)

    kept = {"open_txn_ids": [lot.open_txn_id for lot in rows.lots]}
    for delete in DELETES:
        conn.execute(text(delete), keys | kept)
    _save(conn, SAVE_LOT, [keys | asdict(lot) | {"status": lot.status} for lot in rows.lots])
    _save(conn, SAVE_CLOSURE, [asdict(closure) for closure in rows.closures])
    _save(conn, SAVE_FLAG, [keys | asdict(flag) for flag in rows.flags])


def _save(conn: Connection, sql: str, rows: Sequence[dict[str, object]]) -> None:
    if rows:  # With an empty list, SQLAlchemy would run the statement once without values
        conn.execute(text(sql), rows)
