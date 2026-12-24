"""The demo portfolio (#46) matches the API contract, and its numbers agree across pages."""

import csv
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from api.schemas.activity import LotPage, TransactionPage
from api.schemas.holdings import HoldingsTree
from fixtures.demo import build

DEMO = Path(build.__file__).parent
SCOPES = ["all", "taxable", "roth"]
MODELS: dict[str, type[BaseModel]] = {
    "lots": LotPage,
    "transactions": TransactionPage,
}
ROUNDING = Decimal("0.00000001")


def load(scope: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((DEMO / "responses" / f"{scope}.json").read_text())
    return data


def rows(name: str) -> list[dict[str, str]]:
    with (DEMO / f"{name}.csv").open(newline="") as file:
        return list(csv.DictReader(file))


def total(items: list[dict[str, Any]], field: str) -> Decimal:
    return sum((Decimal(item[field]) for item in items if item[field] is not None), Decimal(0))


@pytest.mark.parametrize("scope", SCOPES)
def test_every_response_matches_its_schema(scope: str) -> None:
    data = load(scope)

    assert data.keys() == {*MODELS, "tree"}
    for name, model in MODELS.items():
        model.model_validate_json(json.dumps(data[name]))
    for tree in data["tree"].values():
        HoldingsTree.model_validate_json(json.dumps(tree))


@pytest.mark.parametrize("scope", SCOPES)
def test_committed_files_are_what_the_script_builds(scope: str) -> None:
    built = build.render(scope)

    assert built == (DEMO / "responses" / f"{scope}.json").read_text(), (
        "run: uv run python -m fixtures.demo.build"
    )


@pytest.mark.parametrize("scope", SCOPES)
def test_lot_values_and_returns_follow_the_sign_rules(scope: str) -> None:
    for lot in load(scope)["lots"]["items"]:
        if lot["price"] is None:
            assert lot["status"] == "closed"
            continue
        dollars = Decimal(lot["qty_remaining"]) * Decimal(lot["price"])
        assert Decimal(lot["market_value"]) == dollars * Decimal(lot["instrument"]["multiplier"])
        if lot["cost_remaining"] is not None:
            gain = Decimal(lot["market_value"]) - Decimal(lot["cost_remaining"])
            assert Decimal(lot["unrealized_pnl"]) == gain


@pytest.mark.parametrize("scope", SCOPES)
def test_every_tree_level_adds_up(scope: str) -> None:
    data = load(scope)
    for tree in data["tree"].values():
        node: dict[str, Any] = tree["node"]
        children: list[dict[str, Any]] = tree["children"]
        for field in ("value", "cost", "unrealized_pnl", "weight_of_total"):
            assert abs(total(children, field) - Decimal(node[field])) < ROUNDING, field
        shares = [child["weight_of_parent"] for child in children]
        if Decimal(node["value"]) > 0:
            assert abs(sum(map(Decimal, shares), Decimal(0)) - 1) < ROUNDING
        else:
            assert set(shares) == {None}
            assert "denominator_not_positive" in {f["code"] for f in children[0]["flags"]}
        assert {c["id"] for c in children if c["has_children"]} <= data["tree"].keys()


@pytest.mark.parametrize("scope", SCOPES)
def test_cash_is_the_sum_of_the_transactions(scope: str) -> None:
    booked = [row for row in rows("transactions") if scope in ("all", row["account"])]
    cash = next(c for c in load(scope)["tree"]["all"]["children"] if c["id"] == "cash")

    assert Decimal(cash["value"]) == total(booked, "amount")


@pytest.mark.parametrize("scope", SCOPES)
def test_cash_is_not_part_of_the_cost(scope: str) -> None:
    data = load(scope)
    root = data["tree"]["all"]

    assert Decimal(root["node"]["cost"]) == total(data["lots"]["items"], "cost_remaining")
    assert next(c for c in root["children"] if c["id"] == "cash")["cost"] is None


@pytest.mark.parametrize("scope", SCOPES)
def test_every_lot_points_to_the_transaction_that_opened_it(scope: str) -> None:
    data = load(scope)
    ids = [row["id"] for row in data["transactions"]["items"]]

    assert len(ids) == len(set(ids))
    assert {lot["open_txn_id"] for lot in data["lots"]["items"]} <= set(ids)


def test_the_accounts_add_up_to_the_whole() -> None:
    for field in ("value", "cost", "unrealized_pnl"):
        parts = [load(scope)["tree"]["all"]["node"] for scope in ("taxable", "roth")]
        assert total(parts, field) == Decimal(load("all")["tree"]["all"]["node"][field]), field


def test_it_contains_what_story_44_asks_for() -> None:
    data = load("all")
    lots, booked = data["lots"]["items"], data["transactions"]["items"]
    options = [lot for lot in lots if lot["instrument"]["asset_type"] == "option"]

    assert len({lot["account_id"] for lot in lots}) == 2
    assert {"stock", "etf", "option"} <= {lot["instrument"]["asset_type"] for lot in lots}
    assert {"split", "dividend", "deposit"} <= {row["type"] for row in booked}
    assert len([o for o in options if Decimal(o["qty_open"]) < 0]) == 3  # one short leg a spread
    assert {o["status"] for o in options} == {"open", "closed"}
    assert "stale" in {lot["mark_quality"] for lot in lots}
    assert "unknown" in {lot["basis_status"] for lot in lots}


def test_results_worked_out_by_hand_in_the_readme() -> None:
    spread = [row for row in rows("transactions") if row["ticker"] in ("P95A", "P90A")]
    split = next(
        lot for lot in load("taxable")["lots"]["items"] if lot["instrument"]["ticker"] == "ALD1"
    )

    assert total(spread, "amount") == Decimal("114.80")
    assert [split[k] for k in ("qty_open", "qty_remaining")] == ["100.00000000"] * 2
    assert split["cost_total"] == "7000.000000"
