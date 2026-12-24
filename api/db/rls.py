"""The one helper every migration uses to put a table under row-level security (ADR-0009 rule 3)."""

import re

from alembic import op

APP_ROLE = "fwh_app"
FULL_DML = ("SELECT", "INSERT", "UPDATE", "DELETE")
# NULLIF: once a SET LOCAL transaction ends, a reused connection reads the setting as '' rather
# than NULL, and ''::uuid would raise. An unset or reset setting then matches no rows.
CURRENT_USER_ID = "NULLIF(current_setting('app.user_id', true), '')::uuid"
_IDENTIFIER = re.compile(r"[a-z_][a-z0-9_]*")
_GRANT = re.compile(r"(SELECT|INSERT|UPDATE|DELETE)( \([a-z_][a-z0-9_]*\))?")


def set_app_grants(table: str, grants: tuple[str, ...]) -> None:
    """Make `grants` fwh_app's only privileges on `table`, e.g. ("SELECT", "UPDATE (settings)")."""
    if not (_IDENTIFIER.fullmatch(table) and grants and all(map(_GRANT.fullmatch, grants))):
        raise ValueError("table and grants must be a plain identifier and plain DML privileges")
    # Revoking a table privilege also revokes it from every column.
    op.execute(f"REVOKE ALL ON {table} FROM {APP_ROLE}")
    op.execute(f"GRANT {', '.join(grants)} ON {table} TO {APP_ROLE}")


def enable_tenant_rls(table: str, key: str = "user_id", grants: tuple[str, ...] = FULL_DML) -> None:
    """Enable and force RLS, add the tenant_isolation policy on `key`, and set fwh_app's grants."""
    if not (_IDENTIFIER.fullmatch(table) and _IDENTIFIER.fullmatch(key)):
        raise ValueError("table and key must be plain lower-case identifiers")
    match = f"{key} = {CURRENT_USER_ID}"
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY tenant_isolation ON {table} USING ({match}) WITH CHECK ({match})")
    set_app_grants(table, grants)
