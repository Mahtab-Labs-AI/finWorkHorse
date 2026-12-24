"""Fixtures for the owner tests (marker owner), run by make migrations-check as fwh_owner at head.

The fwh_owner URL is built inside the checker and given only to this pass and the checker pass.
It is never in .env.example, compose or CI configuration, so the app never starts as fwh_owner.
"""

import os
from collections.abc import Iterator
from uuid import uuid4

import pytest
from sqlalchemy import Connection, Engine, create_engine

from api.db.session import set_current_user
from api.tests.identities import create_person
from api.tests.owner.holders import Holder, create_account, insert


@pytest.fixture(scope="session")
def owner_engine() -> Iterator[Engine]:
    url = os.environ.get("TEST_OWNER_DATABASE_URL")
    if not url:
        # A failure, not a skip: a test that silently doesn't run proves nothing.
        pytest.fail("TEST_OWNER_DATABASE_URL is not set; run make migrations-check.", pytrace=False)
    engine = create_engine(url)
    yield engine
    engine.dispose()


@pytest.fixture
def a_and_b(app_engine: Engine, owner_engine: Engine) -> tuple[Holder, Holder]:
    with owner_engine.begin() as conn:
        stock = {"name": "T", "asset_type": "stock", "multiplier": 1}
        security_id = insert(conn, "securities", stock)

    def create(conn: Connection) -> Holder:
        user_id = create_person(conn).user_id
        account_id, unset = create_account(conn, user_id), uuid4()
        batch_id = insert(
            conn, "import_batches", Holder(user_id, account_id, unset, security_id).batch()
        )
        holder = Holder(user_id, account_id, batch_id, security_id)
        insert(conn, "transactions", holder.buy())
        return holder

    with app_engine.begin() as conn:
        return create(conn), create(conn)


@pytest.fixture
def a(a_and_b: tuple[Holder, Holder]) -> Holder:
    return a_and_b[0]


@pytest.fixture
def conn(app_engine: Engine, a: Holder) -> Iterator[Connection]:
    """fwh_app, scoped to user A, in a transaction that is always rolled back."""
    with app_engine.connect() as connection, connection.begin() as transaction:
        set_current_user(connection, a.user_id)
        yield connection
        transaction.rollback()
