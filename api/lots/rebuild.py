"""Save an account's lots, closures and flags (FR-05, ADR-0010 section 8).

Both functions work in the caller's transaction and never commit, so a change to the transactions
and the rebuild after it succeed or fail together. Whoever changes an account's transactions or lot
method calls lock_account first: changing them before the lock could deadlock with a rebuild, and
the audit log would mix that change with what new lot rules changed (#202). Whoever changes
the user's ticker changes calls lock_user before that (ticker_changes.py), because a rebuild reads
them for any account, also one that is just being created.
"""

from collections.abc import Sequence
from dataclasses import asdict
from typing import NamedTuple
from uuid import UUID

from sqlalchemy import Connection, text

from analytics.lots import CALC_VERSION, RealizedPnl, TickerChange, pnl_changes
from api.audit import Entry, Value, record
from api.lots.stored import StoredTransaction, build_lots

# Class 3 is the user's (docs/data-model.md, "Advisory locks").
LOCK_USER = "SELECT pg_advisory_xact_lock(3, hashtext(current_setting('app.user_id')))"
SHARE_USER = "SELECT pg_advisory_xact_lock_shared(3, hashtext(current_setting('app.user_id')))"
# Row-level security shows all of the user's accounts, so every statement names the account.
TRANSACTIONS = """
    SELECT t.id::text AS txn_id, t.trade_date, t.executed_at, t.seq, t.type,
           t.security_id::text AS security_id, s.asset_type,
           s.underlying_id::text AS underlying_id, t.qty, t.qty_before, t.amount,
           t.accrued_interest, s.option_right, u.asset_type AS underlying_type,
           s.expiry
    FROM transactions t LEFT JOIN securities s ON s.id = t.security_id
    LEFT JOIN securities u ON u.id = s.underlying_id
    WHERE t.account_id = :account_id
"""
# One statement, so that a change and what was confirmed about it always belong together.
CHANGES = """
    SELECT old_security_id::text, new_security_id::text, first_day,
           ARRAY(SELECT r.txn_id::text FROM ticker_change_rows r
                 WHERE r.change_id = c.id AND r.account_id = :account_id) AS other_company
    FROM ticker_changes c WHERE user_id = :user_id
"""
# Flags too: an account whose lots are all withheld has nothing else.
VERSIONS = """
    SELECT min(calc_version), max(calc_version) FROM (
        SELECT calc_version FROM lots WHERE account_id = :account_id
        UNION ALL SELECT calc_version FROM lot_closures WHERE account_id = :account_id
        UNION ALL SELECT calc_version FROM lot_flags WHERE account_id = :account_id) AS saved
"""
REALIZED = """
    SELECT l.open_txn_id::text AS open_txn_id, c.close_txn_id::text AS close_txn_id, c.close_date,
           l.security_id::text AS security_id, c.realized_pnl, c.currency, c.calc_version
    FROM lot_closures c JOIN lots l ON l.id = c.lot_id
    WHERE c.account_id = :account_id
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


class NewerRulesError(Exception):
    """Newer lot rules than this code has made some of the account's saved rows.

    Nothing was changed. Trying again doesn't help: it needs the newer code.
    """


class Account(NamedTuple):
    user_id: UUID
    lot_method: str


def lock_user(conn: Connection) -> None:
    """Make every rebuild of the user's accounts wait until this transaction ends."""
    conn.execute(text(LOCK_USER))


def lock_account(conn: Connection, account_id: UUID) -> Account:
    """Make other rebuilds of the account wait until this transaction ends.

    Rows of older lot rules are rebuilt and logged now, before the caller changes anything.
    """
    account, older = _lock(conn, account_id)
    if older is not None:
        _replace(conn, account_id, account, older)
    return account


def rebuild_lots(conn: Connection, account_id: UUID) -> None:
    """Replace the account's saved lots, closures and flags with those of its transactions."""
    account, older = _lock(conn, account_id)
    _replace(conn, account_id, account, older)


def _lock(conn: Connection, account_id: UUID) -> tuple[Account, int | None]:
    """Lock the account. Also return the version of its saved rows if older rules made them."""
    conn.execute(text(SHARE_USER))
    sql = "SELECT user_id, lot_method FROM accounts WHERE id = :id FOR NO KEY UPDATE"
    row = conn.execute(text(sql), {"id": account_id}).one_or_none()
    if row is None:  # Row-level security hides another user's account
        raise LookupError("no such account")
    # Read after the lock: another rebuild may just have brought the rows up to date.
    oldest, newest = conn.execute(text(VERSIONS), {"account_id": account_id}).one()
    if newest is not None and newest > CALC_VERSION:
        raise NewerRulesError(
            f"the saved lots have rules version {newest}; this code has only {CALC_VERSION}"
        )
    return Account(*row), oldest if oldest is not None and oldest < CALC_VERSION else None


def _replace(conn: Connection, account_id: UUID, account: Account, older: int | None) -> None:
    """Rebuild a locked account, and log what changed if its rows have an `older` version."""
    if account.lot_method != "FIFO":
        raise ValueError(f"the lot engine has no {account.lot_method} yet")
    before = [] if older is None else _realized(conn, account_id)
    keys = {"user_id": account.user_id, "account_id": account_id, "calc_version": CALC_VERSION}
    rows = build_lots(*read(conn, account_id, account.user_id))

    kept = {"open_txn_ids": [lot.open_txn_id for lot in rows.lots]}
    for delete in DELETES:
        conn.execute(text(delete), keys | kept)
    _save(conn, SAVE_LOT, [keys | asdict(lot) for lot in rows.lots])
    _save(conn, SAVE_CLOSURE, [asdict(closure) for closure in rows.closures])
    _save(conn, SAVE_FLAG, [keys | asdict(flag) for flag in rows.flags])
    if older is not None:
        differences = pnl_changes(before, _realized(conn, account_id))
        entries = [_entry(account_id, was, now, older) for was, now in differences]
        record(conn, account.user_id, *entries)


def read(
    conn: Connection, account_id: UUID, user_id: UUID
) -> tuple[list[StoredTransaction], list[TickerChange]]:
    """What the lots are built from. Read after the lock, so that it includes what an earlier
    transaction saved."""
    keys = {"account_id": account_id, "user_id": user_id}
    rows = [StoredTransaction(**row) for row in conn.execute(text(TRANSACTIONS), keys).mappings()]
    changes = [
        TickerChange(old, new, first_day, frozenset(others))
        for old, new, first_day, others in conn.execute(text(CHANGES), keys)
    ]
    return rows, changes


def _realized(conn: Connection, account_id: UUID) -> list[RealizedPnl]:
    """The closures as they are stored, so that both sides of a comparison have the same scale."""
    rows = conn.execute(text(REALIZED), {"account_id": account_id}).mappings()
    return [RealizedPnl(**row) for row in rows]


def _entry(account_id: UUID, was: RealizedPnl | None, now: RealizedPnl | None, older: int) -> Entry:
    before, after = _values(was), _values(now)
    # A closure on one side only names the version of the other side too, which is null as a whole.
    if before is None and after is not None:
        after["other_calc_version"] = older
    if after is None and before is not None:
        before["other_calc_version"] = CALC_VERSION
    return Entry("realized_pnl_recalculated", "account", account_id, before, after)


def _values(closure: RealizedPnl | None) -> dict[str, Value] | None:
    if closure is None:
        return None
    ids = ("open_txn_id", "close_txn_id", "security_id")
    return {
        name: UUID(value) if name in ids and value is not None else value
        for name, value in asdict(closure).items()
    }


def _save(conn: Connection, sql: str, rows: Sequence[dict[str, object]]) -> None:
    if rows:  # With an empty list, SQLAlchemy would run the statement once without values
        conn.execute(text(sql), rows)
