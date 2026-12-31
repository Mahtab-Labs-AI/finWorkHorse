"""Confirm and undo a ticker change (#285, ADR-0015).

Both functions work in the caller's transaction and never commit. Call them before anything else in
it takes a lock: they need the user's lock alone, and a transaction that already shares it could
deadlock with another one.
"""

from collections.abc import Collection, Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import NamedTuple
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import Connection, text

from analytics.lots import TickerChange
from api.audit import Action, Entry, record
from api.lots.rebuild import lock_account, lock_user, read, rebuild_lots
from api.lots.stored import SHARES, unfit

# "Today" is the day in New York: a ticker changes when a trading day starts at the US exchanges.
EXCHANGE = ZoneInfo("America/New_York")
COUNT_SHARES = """
    SELECT count(*) FROM securities
    WHERE id = ANY(CAST(:ids AS uuid[])) AND asset_type = ANY(CAST(:types AS text[]))
"""
# A row can count as another ticker because of a saved change, so those tickers matter too.
AFFECTED = """
    WITH tickers AS (
        SELECT unnest(CAST(:ids AS uuid[])) AS id
        UNION SELECT old_security_id FROM ticker_changes
        UNION SELECT new_security_id FROM ticker_changes)
    SELECT DISTINCT t.account_id FROM transactions t JOIN securities s ON s.id = t.security_id
    WHERE s.id IN (SELECT id FROM tickers) OR s.underlying_id IN (SELECT id FROM tickers)
    ORDER BY t.account_id
"""
SAVE = """
    INSERT INTO ticker_changes (user_id, old_security_id, new_security_id, first_day)
    VALUES (:user_id, :old_security_id, :new_security_id, :first_day)
    ON CONFLICT DO NOTHING RETURNING id
"""
DELETE = """
    DELETE FROM ticker_changes WHERE id = :id
    RETURNING old_security_id, new_security_id, first_day
"""
# A flag can move to another ticker with its row, so the ticker isn't compared.
# A split also has the flags of the options that were open. They would hide its own.
FLAGS = """
    SELECT txn_id, reason, coalesce(max(qty_unmatched), 0) FROM lot_flags f
    WHERE account_id = ANY(CAST(:ids AS uuid[])) AND reason <> 'ticker_change'
    AND NOT (row_type IN ('split', 'reorganization') AND EXISTS (
        SELECT FROM securities s WHERE s.id = f.security_id AND s.asset_type = 'option'))
    GROUP BY txn_id, reason
"""
# Until another change gives the old ticker to other shares.
LEFT_BEHIND = """
    SELECT DISTINCT t.trade_date, t.id
    FROM ticker_changes c
    JOIN securities s ON c.old_security_id IN (s.id, s.underlying_id)
    JOIN transactions t ON t.security_id = s.id AND t.trade_date >= c.first_day
    WHERE c.id = ANY(CAST(:ids AS uuid[])) AND NOT EXISTS (
        SELECT FROM ticker_changes later WHERE later.new_security_id = c.old_security_id
        AND later.first_day >= c.first_day AND later.first_day <= t.trade_date)
    ORDER BY t.trade_date, t.id
"""


class Change(NamedTuple):
    """From `first_day` on, the old security has the new one's ticker."""

    old_security_id: UUID
    new_security_id: UUID
    first_day: date


class Confirmed(NamedTuple):
    change_ids: list[UUID]
    left_behind: list[UUID]
    """The transactions under an old ticker from the first day on. They stay there, which is right
    if another company uses it now. For a late purchase nothing else tells the user."""


class RefusedError(Exception):
    """The changes don't fit, and nothing was saved. `txn_ids` are the rows that show it."""

    def __init__(self, message: str, txn_ids: Sequence[UUID] = ()) -> None:
        super().__init__(message)
        self.txn_ids = txn_ids


def confirm(conn: Connection, user_id: UUID, changes: Sequence[Change]) -> Confirmed:
    """Save the changes and rebuild the affected accounts. All of them, or none if together they
    cause a new flag."""
    lock_user(conn)
    ids = list(
        {id for change in changes for id in (change.old_security_id, change.new_security_id)}
    )
    shares = conn.execute(text(COUNT_SHARES), {"ids": ids, "types": list(SHARES)}).scalar_one()
    if shares < len(ids) or any(each.old_security_id == each.new_security_id for each in changes):
        raise RefusedError("a ticker change needs two different securities: stock, ETF or fund")
    if any(each.first_day > datetime.now(EXCHANGE).date() for each in changes):
        raise RefusedError("a ticker change can be confirmed from its first day on")
    with conn.begin_nested():  # So that a refusal leaves nothing, whatever the caller does then
        accounts = _lock_affected(conn, ids)
        before, old = _flags(conn, accounts), _unfit(conn, user_id, accounts)
        rows = [{"user_id": user_id, **change._asdict()} for change in changes]
        saved = [conn.execute(text(SAVE), row).scalar_one_or_none() for row in rows]
        change_ids = [id for id in saved if id is not None]
        if len(change_ids) < len(changes):
            raise RefusedError("another change already has one of the tickers on that day")
        for account_id in accounts:
            rebuild_lots(conn, account_id)
        new = {txn_id for txn_id, _ in _unfit(conn, user_id, accounts) - old}
        new |= {
            txn_id
            for (txn_id, reason), qty in _flags(conn, accounts).items()
            if (txn_id, reason) not in before or qty > before[txn_id, reason]
        }
        if new:
            raise RefusedError("these transactions don't fit the ticker change", sorted(new))
        created = zip(change_ids, changes, strict=True)
        record(conn, user_id, *(_entry("created", id, None, each) for id, each in created))
    left_behind = conn.execute(text(LEFT_BEHIND), {"ids": change_ids})
    return Confirmed(change_ids, [row.id for row in left_behind])


def undo(conn: Connection, user_id: UUID, change_id: UUID) -> None:
    """Delete the change and rebuild the affected accounts. Another change of a chain can be left
    with rows that don't fit. They are flagged."""
    lock_user(conn)
    accounts = _lock_affected(conn, [])
    row = conn.execute(text(DELETE), {"id": change_id}).one_or_none()
    if row is None:  # Row-level security hides another user's change
        raise LookupError("no such ticker change")
    for account_id in accounts:
        rebuild_lots(conn, account_id)
    record(conn, user_id, _entry("deleted", change_id, Change(*row), None))


def _lock_affected(conn: Connection, security_ids: Collection[UUID]) -> list[UUID]:
    """The user's accounts with a row under one of these tickers or those of a saved change."""
    found = conn.execute(text(AFFECTED), {"ids": list(security_ids)})
    accounts = [row.account_id for row in found]
    for account_id in accounts:  # Also rebuilds the rows of older rules, before anything changes
        lock_account(conn, account_id)
    return accounts


def _flags(conn: Connection, accounts: Collection[UUID]) -> dict[tuple[UUID, str], Decimal]:
    """The transactions with another kind of flag, and how many shares each misses."""
    found = conn.execute(text(FLAGS), {"ids": list(accounts)})
    return {(txn_id, reason): qty for txn_id, reason, qty in found}


def _unfit(
    conn: Connection, user_id: UUID, accounts: Collection[UUID]
) -> set[tuple[UUID, TickerChange]]:
    """The transactions that don't fit a change, each with that change. A `ticker_change` flag
    doesn't say which one, so it could hide a second one."""
    return {
        (UUID(row.txn_id), change)
        for account_id in accounts
        for row, _, change in unfit(*read(conn, account_id, user_id))
    }


def _entry(action: Action, change_id: UUID, before: Change | None, after: Change | None) -> Entry:
    was, now = (each and each._asdict() for each in (before, after))
    return Entry(action, "ticker_change", change_id, was, now)
