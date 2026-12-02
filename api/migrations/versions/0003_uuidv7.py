"""uuidv7() as the id default, and no PUBLIC execute on fwh_owner's functions (ADR-0012).

Revision ID: 0003
Revises: 0002
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("users", "user_identities")
# One row per fwh_owner default-privilege entry on functions, global (namespace 0) or per schema,
# saying whether it is exactly the global entry this migration's revoke leaves: EXECUTE for the
# owner only.
DEFAULT_ACL_IS_OURS = """
    SELECT d.defaclnamespace = 0
           AND d.defaclacl = ARRAY[makeaclitem('fwh_owner'::regrole, 'fwh_owner'::regrole,
                                               'EXECUTE', false)]
    FROM pg_default_acl d
    WHERE d.defaclrole = 'fwh_owner'::regrole AND d.defaclobjtype = 'f'
"""
DEFAULT_PRIVILEGES = "ALTER DEFAULT PRIVILEGES FOR ROLE fwh_owner {} EXECUTE ON FUNCTIONS {} PUBLIC"
# Bytes 0-5 are the Unix time in milliseconds, big-endian (int8send gives 8 bytes; FROM 3 keeps the
# low 6). The rest comes from gen_random_uuid(). In set_bit numbering, bit n is bit n % 8 of byte
# n / 8 counting from the least significant bit, so bits 52 and 53 turn byte 6's version nibble from
# 0100 (4) into 0111 (7). The RFC 9562 variant is kept, leaving 74 random bits. extract() returns
# numeric, so no float is involved. PostgreSQL 18's built-in uuidv7() replaces this.
UUIDV7 = """
    CREATE FUNCTION public.uuidv7() RETURNS uuid
    LANGUAGE sql VOLATILE PARALLEL SAFE SET search_path = ''
    AS $$
        SELECT encode(set_bit(set_bit(
                 overlay(uuid_send(gen_random_uuid())
                         PLACING substring(
                           int8send(floor(extract(epoch FROM clock_timestamp()) * 1000)::bigint)
                           FROM 3)
                         FROM 1 FOR 6),
               52, 1), 53, 1), 'hex')::uuid
    $$
"""


def upgrade() -> None:
    # Refuse a custom starting state before changing anything, so the downgrade never has to
    # restore one it didn't create, or weaken a database that had already revoked PUBLIC.
    if op.get_bind().exec_driver_sql(DEFAULT_ACL_IS_OURS).first() is not None:
        raise RuntimeError(
            "0003: fwh_owner already has custom default privileges on functions. Remove them "
            "(ALTER DEFAULT PRIVILEGES FOR ROLE fwh_owner ...) or ask the maintainer, then retry."
        )
    # Global, with no IN SCHEMA: a schema-scoped revoke can't remove the built-in PUBLIC grant.
    op.execute(DEFAULT_PRIVILEGES.format("REVOKE", "FROM"))
    op.execute(UUIDV7)
    op.execute("REVOKE EXECUTE ON FUNCTION public.uuidv7() FROM PUBLIC")
    # Column defaults run with the inserting role's privileges.
    op.execute("GRANT EXECUTE ON FUNCTION public.uuidv7() TO fwh_app")
    for table in TABLES:
        op.execute(f"ALTER TABLE public.{table} ALTER COLUMN id SET DEFAULT public.uuidv7()")


def downgrade() -> None:
    # Restore PUBLIC only over the exact state the upgrade set: one global row, EXECUTE for the
    # owner only. Anything else was changed by hand after 0003, and this must not guess.
    if op.get_bind().exec_driver_sql(DEFAULT_ACL_IS_OURS).all() != [(True,)]:
        raise RuntimeError(
            "0003 downgrade: fwh_owner's default privileges on functions are not the ones 0003 "
            "set, so PUBLIC execute is not restored. Ask the maintainer."
        )
    for table in TABLES:
        op.execute(f"ALTER TABLE public.{table} ALTER COLUMN id DROP DEFAULT")
    op.execute(DEFAULT_PRIVILEGES.format("GRANT", "TO"))
    op.execute("DROP FUNCTION public.uuidv7()")
