"""A lot or transaction must be readable on its own: a short put, a cash row, an unknown basis."""

import json
from typing import Any

import pytest
from pydantic import BaseModel

from api.schemas.activity import Lot, Transaction
from api.schemas.holdings import AllocationPoint, HoldingNode
from api.schemas.performance import SeriesPoint

ID = "0193f3a0-0000-7000-8000-000000000001"
SHORT_PUT: dict[str, Any] = {
    "security_id": ID,
    "ticker": None,
    "name": "SPY 2027-01-15 500 put",
    "asset_type": "option",
    "multiplier": "100",
    "occ_symbol": "SPY   270115P00500000",
    "underlying_ticker": "SPY",
    "strike": "500",
    "expiry": "2027-01-15",
    "option_right": "P",
}


LOT: dict[str, Any] = {
    **{"id": ID, "account_id": ID, "open_txn_id": ID, "instrument": SHORT_PUT},
    **{"open_date": "2026-12-01", "qty_open": "-2", "qty_remaining": "-1", "currency": "USD"},
    **{"cost_total": "-600", "cost_remaining": "-300", "basis_status": "known"},
    **{"status": "open", "price": "2", "price_date": "2026-12-23", "mark_quality": "mid"},
    **{"market_value": "-200", "unrealized_pnl": "100", "term": "short"},
    "unrealized_return": "0.3333333333",
}


def test_a_short_put_lot_is_negative_and_complete() -> None:
    out = json.loads(Lot.model_validate_json(json.dumps(LOT)).model_dump_json())

    assert (out["qty_remaining"], out["cost_remaining"]) == ("-1.00000000", "-300.000000")
    assert (out["market_value"], out["unrealized_return"]) == ("-200.000000", "0.3333333333")
    assert out["instrument"]["strike"] == "500.00000000"


def test_a_closed_lot_is_not_a_missing_price() -> None:
    closed = {
        **{"qty_remaining": "0", "cost_remaining": "0", "status": "closed", "price": None},
        **{"price_date": None, "mark_quality": None, "market_value": "0", "unrealized_pnl": "0"},
        "unrealized_return": None,
    }

    assert Lot.model_validate_json(json.dumps({**LOT, **closed})).mark_quality is None


@pytest.mark.parametrize("point", [AllocationPoint, SeriesPoint, HoldingNode])
def test_a_missing_or_stale_price_shows_where_it_happened(point: type[BaseModel]) -> None:
    assert {"missing_mark_count", "stale_mark_count"} <= set(point.model_fields)


def test_a_partial_basis_is_flagged_on_its_own_node() -> None:
    assert "flags" in HoldingNode.model_fields


def test_a_cash_row_needs_no_instrument_quantity_or_price() -> None:
    row = {
        **{"id": ID, "account_id": ID, "import_batch_id": None, "instrument": None},
        **{"type": "deposit", "trade_date": "2026-12-01", "qty": None, "price": None},
        **{"amount": "1000", "fees": "0", "currency": "USD"},
    }

    assert Transaction.model_validate_json(json.dumps(row)).instrument is None


@pytest.mark.parametrize(
    ("kind", "amount"),
    [
        ("dividend", "-9.000000"),  # Tax withheld
        ("interest", "-0.240000"),  # Tax withheld on bank interest
        ("dividend", "-20.000000"),  # In lieu of a dividend, paid on short shares
        ("dividend", "20.000000"),  # In lieu of a dividend, received
    ],
)
def test_a_dividend_or_interest_keeps_its_sign(kind: str, amount: str) -> None:
    row = {
        **{"id": ID, "account_id": ID, "import_batch_id": None, "instrument": None},
        **{"type": kind, "trade_date": "2026-12-01", "qty": None, "price": None},
        **{"amount": amount, "fees": "0", "currency": "USD"},
    }

    out = json.loads(Transaction.model_validate_json(json.dumps(row)).model_dump_json())
    assert (out["type"], out["amount"]) == (kind, amount)


def test_a_seeded_lot_may_lack_its_date_term_and_cost() -> None:
    nullable = {
        name
        for name, schema in Lot.model_json_schema()["properties"].items()
        if {"type": "null"} in schema.get("anyOf", [])
    }

    assert {"open_date", "term", "cost_total", "cost_remaining", "unrealized_pnl"} <= nullable
    assert not {"qty_open", "qty_remaining", "currency", "basis_status"} & nullable
