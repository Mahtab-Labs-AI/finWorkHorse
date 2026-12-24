"""A lot or transaction must be readable on its own: a short put, a cash row, an unknown basis."""

import json
from typing import Any

from api.schemas.activity import Lot, Transaction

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


def test_a_short_put_lot_is_negative_and_complete() -> None:
    row = {
        **{"id": ID, "account_id": ID, "open_txn_id": ID, "instrument": SHORT_PUT},
        **{"open_date": "2026-12-01", "qty_open": "-2", "qty_remaining": "-1", "currency": "USD"},
        **{"cost_total": "-600", "cost_remaining": "-300", "basis_status": "known"},
        **{"status": "open", "price": "2", "price_date": "2026-12-23", "mark_quality": "mid"},
        **{"market_value": "-200", "unrealized_pnl": "100", "term": "short"},
        "unrealized_return": "0.3333333333",
    }

    out = json.loads(Lot.model_validate_json(json.dumps(row)).model_dump_json())

    assert (out["qty_remaining"], out["cost_remaining"]) == ("-1.00000000", "-300.000000")
    assert (out["market_value"], out["unrealized_return"]) == ("-200.000000", "0.3333333333")
    assert out["instrument"]["strike"] == "500.00000000"


def test_a_cash_row_needs_no_instrument_quantity_or_price() -> None:
    row = {
        **{"id": ID, "account_id": ID, "import_batch_id": None, "instrument": None},
        **{"type": "deposit", "trade_date": "2026-12-01", "qty": None, "price": None},
        **{"amount": "1000", "fees": "0", "currency": "USD"},
    }

    assert Transaction.model_validate_json(json.dumps(row)).instrument is None


def test_a_seeded_lot_may_lack_its_date_term_and_cost() -> None:
    nullable = {
        name
        for name, schema in Lot.model_json_schema()["properties"].items()
        if {"type": "null"} in schema.get("anyOf", [])
    }

    assert {"open_date", "term", "cost_total", "cost_remaining", "unrealized_pnl"} <= nullable
    assert not {"qty_open", "qty_remaining", "currency", "basis_status"} & nullable
