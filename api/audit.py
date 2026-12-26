"""Entries in audit_log: what changed, for imports, edits, sign-ins and new lot rules (#236).

What each action holds, and what is never logged, is in docs/data-model.md, "Audit log".
"""

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal
from uuid import UUID

from sqlalchemy import Connection, text

type Value = bool | int | str | Decimal | UUID | date | Sequence[str] | None
# Not in a database check, so that a new action needs no migration (ADR-0009 rule 7).
Action = Literal[
    "import_committed",
    "import_undone",
    "created",
    "edited",
    "deleted",
    "realized_pnl_recalculated",
    "sign_in",
]
# Letters, underscores and at most 3 digits, such as "SPECIFIC_ID" or "401k". That catches an email
# address, a description, a full account number or a session token passed by mistake. It can't catch
# everything: a plain word, "x123" or a key made of letters passes, so never pass one here.
_CODE = re.compile(r"(?=.*[A-Za-z])(?!(?:.*[0-9]){4})[A-Za-z0-9_]{1,40}")
_MAX_COUNT = 9_999_999  # Whole numbers are counts and versions. Account numbers are longer
_INSERT = """
    INSERT INTO audit_log (user_id, action, entity, entity_id, before, after)
    VALUES (:user_id, :action, :entity, :entity_id, CAST(:before AS jsonb), CAST(:after AS jsonb))
"""


@dataclass(frozen=True)
class Entry:
    action: Action
    entity: str  # The kind of thing, as its table's name in the singular
    entity_id: UUID
    before: Mapping[str, Value] | None = None  # None when it didn't exist before
    after: Mapping[str, Value] | None = None  # None when it no longer exists


def record(conn: Connection, user_id: UUID, *entries: Entry) -> None:
    """Add entries in the caller's transaction, so they are saved with the change or not at all."""
    rows = [
        {
            "user_id": user_id,
            "action": entry.action,
            "entity": entry.entity,
            "entity_id": entry.entity_id,
            "before": to_json(entry.before),
            "after": to_json(entry.after),
        }
        for entry in entries
    ]
    if rows:  # With an empty list, SQLAlchemy would run the statement once without values
        conn.execute(text(_INSERT), rows)


def to_json(values: Mapping[str, Value] | None) -> str | None:
    """The JSON to store. Errors name the field, never the value."""
    if values is None:
        return None
    if not all(_CODE.fullmatch(field) for field in values):
        raise ValueError("audit entry: every field name must be a short code")
    return json.dumps({field: _plain(field, value) for field, value in values.items()})


def _plain(field: str, value: Value) -> bool | int | str | list[str] | None:
    match value:
        case None | bool():
            return value
        case int():
            if not 0 <= value <= _MAX_COUNT:
                raise ValueError(f"audit entry: {field} must be a count of at most {_MAX_COUNT}")
            return value
        case Decimal():  # As text, so that no reader can turn money into a float
            if not value.is_finite():
                raise ValueError(f"audit entry: {field} must be finite; an unknown amount is None")
            return f"{value:f}"
        case UUID():
            return str(value)
        case date():
            return value.isoformat()
        case str():
            return _code(field, value)
        case list() | tuple() if all(isinstance(item, str) for item in value):
            return [_code(field, item) for item in value]
    raise TypeError(f"audit entry: {field} can't hold a {type(value).__name__}")


def _code(field: str, value: str) -> str:
    if not _CODE.fullmatch(value):
        raise ValueError(f"audit entry: {field} must be a short code, never free text")
    return value
