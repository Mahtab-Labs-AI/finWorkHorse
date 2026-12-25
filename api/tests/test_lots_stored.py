"""Every stored transaction is matched, plainly cash or flagged, never skipped silently (#196)."""

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any, get_args

import pytest

from api.lots.stored import StoredTransaction, build_lots
from api.schemas.activity import TransactionType

CASH = {"dividend", "interest", "fee", "deposit", "withdrawal"}
TRANSFERS = {"transfer_in", "transfer_out"}


def row(kind: str, **other: Any) -> StoredTransaction:
    values: dict[str, Any] = {
        "txn_id": f"{kind}-1",
        "trade_date": date(2025, 1, 2),
        "executed_at": None,
        "seq": 1,
        "type": kind,
        "security_id": "TEST",
        "asset_type": "stock",
        "underlying_id": None,
        "qty": Decimal(10),
        "amount": Decimal(-100),
        "accrued_interest": None,
    }
    return StoredTransaction(**(values | other))


NO_SECURITY = {"security_id": None, "asset_type": None}


@pytest.mark.parametrize(
    ("changes", "unflagged"),
    [
        ({"qty": Decimal(10)}, set[str]()),
        ({"qty": None}, CASH),
        ({"qty": None, **NO_SECURITY}, CASH | TRANSFERS),
        ({"qty": Decimal(10), **NO_SECURITY}, set[str]()),
    ],
    ids=["security and quantity", "security", "neither", "quantity"],
)
def test_every_type_is_handled(changes: dict[str, Any], unflagged: set[str]) -> None:
    for kind in set(get_args(TransactionType)) - {"buy", "sell"}:
        flags = build_lots([row(kind, **changes)]).flags
        assert [flag.row_type for flag in flags] == ([] if kind in unflagged else [kind]), kind
        assert all(flag.security_id == changes.get("security_id", "TEST") for flag in flags)
        assert all(flag.reason == "unsupported_type" for flag in flags)


@pytest.mark.parametrize("kind", ["option", "bond", "cash", "crypto", "index"])
def test_only_shares_get_lots(kind: str) -> None:
    results = build_lots([row("buy", asset_type=kind)])
    assert results.lots == []
    assert [flag.reason for flag in results.flags] == ["unsupported_asset"]


def test_accrued_interest_is_never_dropped() -> None:
    results = build_lots([row("buy", accrued_interest=Decimal(-5))])
    assert [flag.reason for flag in results.flags] == ["unsupported_asset"]


def test_a_withheld_trade_without_a_time_still_counts_for_the_order() -> None:
    """Execution times would put the sale first, and flag it as an oversell."""
    late, early = (datetime(2025, 1, 2, hour, tzinfo=UTC) for hour in (20, 15))
    trades = [
        row("buy", executed_at=late),
        row("sell", seq=2, executed_at=early, qty=Decimal(-10), amount=Decimal(100)),
    ]
    bond = row("buy", txn_id="bond", seq=3, security_id="BOND", asset_type="bond")
    assert [flag.reason for flag in build_lots(trades).flags] == ["insufficient_lots"]
    assert [flag.reason for flag in build_lots([*trades, bond]).flags] == ["unsupported_asset"]


def test_a_sale_that_costs_more_than_it_brings_in_keeps_its_sign() -> None:
    sale = row("sell", seq=2, qty=Decimal(-10), amount=Decimal("-4.95"))
    [closure] = build_lots([row("buy"), sale]).closures
    assert (closure.proceeds, closure.realized_pnl) == (Decimal("-4.95"), Decimal("-104.95"))


def test_rows_whose_order_is_unknown_are_refused() -> None:
    """`seq` is unique per account and date, so a tie means rows of two accounts, or one twice."""
    with pytest.raises(ValueError, match="same date and seq"):
        build_lots([row("buy"), row("deposit", txn_id="other", security_id=None, qty=None)])
