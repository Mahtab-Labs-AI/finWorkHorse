"""A function fwh_owner creates gets no PUBLIC execute (ADR-0012 decision 6)."""

import pytest
from sqlalchemy import Engine, text

pytestmark = pytest.mark.owner


def test_a_new_function_is_not_executable_by_public_or_the_app(owner_engine: Engine) -> None:
    with owner_engine.connect() as conn, conn.begin() as transaction:
        conn.execute(
            text("CREATE FUNCTION public.probe_fn() RETURNS int LANGUAGE sql AS 'SELECT 1'")
        )
        acl_is_default, public_can_execute, app_can_execute = conn.execute(
            text("""
                SELECT p.proacl IS NULL,
                       EXISTS (SELECT 1 FROM aclexplode(p.proacl) a WHERE a.grantee = 0),
                       has_function_privilege('fwh_app', p.oid, 'EXECUTE')
                FROM pg_proc p WHERE p.oid = 'public.probe_fn()'::regprocedure
            """)
        ).one()
        transaction.rollback()
    assert acl_is_default is False
    assert public_can_execute is False
    assert app_can_execute is False
