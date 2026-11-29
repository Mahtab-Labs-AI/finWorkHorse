"""The one helper every migration uses to put a table under row-level security (ADR-0009 rule 3)."""

import re

from alembic import op

APP_ROLE = "fwh_app"
# NULLIF: once a SET LOCAL transaction ends, a reused connection reads the setting as '' rather
# than NULL, and ''::uuid would raise. An unset or reset setting then matches no rows.
CURRENT_USER_ID = "NULLIF(current_setting('app.user_id', true), '')::uuid"
_IDENTIFIER = re.compile(r"[a-z_][a-z0-9_]*")


def enable_tenant_rls(table: str, key: str = "user_id") -> None:
    """Enable and force RLS, add the tenant_isolation policy on `key`, and grant fwh_app DML."""
    if not (_IDENTIFIER.fullmatch(table) and _IDENTIFIER.fullmatch(key)):
        raise ValueError("table and key must be plain lower-case identifiers")
    match = f"{key} = {CURRENT_USER_ID}"
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY tenant_isolation ON {table} USING ({match}) WITH CHECK ({match})")
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO {APP_ROLE}")
