"""A user with audit entries can't be deleted, even by the table owner (#236)."""

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from api.audit import Entry, record
from api.tests.identities import create_person

pytestmark = pytest.mark.owner


def test_a_user_with_an_entry_cannot_be_deleted(owner_engine: Engine) -> None:
    # Until account deletion is specified. It should then delete the entries too.
    with owner_engine.connect() as conn:
        user = {"id": create_person(conn).user_id}
        record(conn, user["id"], Entry("sign_in", "user", user["id"], after={"provider": "google"}))
        conn.execute(text("DELETE FROM user_identities WHERE user_id = :id"), user)
        with pytest.raises(DBAPIError, match='"audit_log_user_id_fk"'):
            conn.execute(text("DELETE FROM users WHERE id = :id"), user)
