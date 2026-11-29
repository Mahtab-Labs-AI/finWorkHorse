"""The role bootstrap never lets a password reach the server log (ADR-0011)."""

from typing import Any

import pytest

from api.db.roles import (
    BootstrapError,
    bootstrap,
    connect_quietly,
    create_role,
    logging_is_quiet,
)

pytestmark = pytest.mark.checker

PROBE_ROLE = "fwh_logging_probe"
PROBE_PASSWORD = "probe-plaintext-never-sent"
# Listed here, not read from api.db.roles, so dropping one from the bootstrap fails this test.
# Each one, left at its default or set higher, can write a statement's text to the server log.
REQUIRED = {
    "log_statement": "none",
    "log_min_duration_statement": "-1",
    "log_min_duration_sample": "-1",
    "log_statement_sample_rate": "0",
    "log_transaction_sample_rate": "0",
    "log_min_error_statement": "panic",
}


def test_quiet_connection_is_quiet_from_its_first_transaction(superuser_conninfo: str) -> None:
    # log_transaction_sample_rate is decided as a transaction begins, so the very first
    # transaction on the connection must already see every setting.
    with connect_quietly(superuser_conninfo) as conn:
        for name, value in REQUIRED.items():
            assert conn.execute("SELECT current_setting(%s)", (name,)).fetchone() == (value,), name


@pytest.mark.parametrize("noisy", ["log_transaction_sample_rate=1", "log_statement=ddl"])
def test_bootstrap_refuses_a_connection_that_could_log(superuser_conninfo: str, noisy: str) -> None:
    with connect_quietly(superuser_conninfo) as conn:
        conn.execute(f"SET {noisy}")
        assert not logging_is_quiet(conn)
        with pytest.raises(BootstrapError, match="connect_quietly"):
            bootstrap(conn, {})
        conn.rollback()


def test_create_role_sends_a_verifier_never_the_password(
    superuser_conninfo: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[str] = []
    with connect_quietly(superuser_conninfo) as conn:
        execute = conn.execute

        def recording_execute(query: Any, *args: Any, **kwargs: Any) -> Any:
            sent.append(query if isinstance(query, str) else query.as_string(conn))
            return execute(query, *args, **kwargs)

        monkeypatch.setattr(conn, "execute", recording_execute)
        try:
            create_role(conn, PROBE_ROLE, PROBE_PASSWORD)
            stored = execute(
                "SELECT rolpassword FROM pg_authid WHERE rolname = %s", (PROBE_ROLE,)
            ).fetchone()
        finally:
            conn.rollback()  # CREATE ROLE is transactional: the probe role never persists
    assert any("CREATE ROLE" in statement for statement in sent)
    assert not any(PROBE_PASSWORD in statement for statement in sent)
    assert stored is not None
    assert str(stored[0]).startswith("SCRAM-SHA-256$")
