"""A user with an account, an import batch and a stock, for the owner tests of tenant tables."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import Connection, text


def insert(conn: Connection, table: str, values: dict[str, object]) -> UUID:
    columns, params = ", ".join(values), ", ".join(f":{column}" for column in values)
    sql = f"INSERT INTO {table} ({columns}) VALUES ({params}) RETURNING id"
    return UUID(str(conn.execute(text(sql), values).scalar_one()))


@dataclass(frozen=True)
class Holder:
    """A user with one account and one committed import batch."""

    user_id: UUID
    account_id: UUID
    batch_id: UUID
    security_id: UUID

    def batch(self) -> dict[str, object]:
        keys = {"user_id": self.user_id, "account_id": self.account_id}
        file = {"file_key": "file", "kind": "transactions"}
        return keys | file | {"row_count": 1, "duplicate_count": 0}

    def buy(self, **changes: object) -> dict[str, object]:
        """10 shares at 25.50 with a 1.00 fee."""
        return {
            "user_id": self.user_id,
            "account_id": self.account_id,
            "import_batch_id": self.batch_id,
            "security_id": self.security_id,
            "type": "buy",
            "trade_date": date(2026, 1, 2),
            "seq": 1,
            "qty": Decimal(10),
            "price": Decimal("25.5"),
            "amount": Decimal(-256),
            "fees": Decimal(1),
            "row_hash": str(uuid4()),
        } | changes

    def rows(self) -> dict[str, dict[str, object]]:
        return {"import_batches": self.batch(), "transactions": self.buy(seq=2)}


def create_account(conn: Connection, user_id: UUID) -> UUID:
    account = {"user_id": user_id, "name": "Main", "broker": "X", "type": "ira"}
    return insert(conn, "accounts", account)
