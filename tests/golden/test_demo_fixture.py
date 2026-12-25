"""The demo portfolio (#46) matches the API contract, and its numbers agree across pages."""

import csv
import json
import re
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, get_args

import pytest
from pydantic import BaseModel

from api.schemas.activity import LotPage, TransactionPage, TransactionType
from api.schemas.common import FlagCode
from api.schemas.holdings import AllocationHistory, HoldingsTree
from api.schemas.performance import PerformanceSeries, PerformanceSummary
from fixtures.demo import build

DEMO = Path(build.__file__).parent
SCOPES = ["all", "taxable", "roth"]
MODELS: dict[str, type[BaseModel]] = {
    "summary": PerformanceSummary,
    "series": PerformanceSeries,
    "allocation": AllocationHistory,
    "lots": LotPage,
    "transactions": TransactionPage,
}
ROUNDING = Decimal("0.00000001")
PARTS = ("unrealized_change", "realized_pnl", "income", "account_costs")
METHODOLOGY = DEMO.parents[1] / "docs" / "analytics-methodology.md"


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
        node, children = tree["node"], tree["children"]
        for field in ("value", "cost", "unrealized_pnl", "weight_of_total"):
            assert abs(total(children, field) - Decimal(node[field])) < ROUNDING, field
        shares = [child["weight_of_parent"] for child in children]
        if Decimal(node["value"]) > 0:
            assert abs(sum(map(Decimal, shares), Decimal(0)) - 1) < ROUNDING
        else:
            assert set(shares) == {None}
            assert "denominator_not_positive" in {f["code"] for f in children[0]["flags"]}
        assert {c["id"] for c in children if c["has_children"]} <= data["tree"].keys()

    root = data["tree"]["all"]["node"]
    last = data["series"]["series"][0]["points"][-1]
    bands = [band["points"][-1] for band in data["allocation"]["series"]]
    assert root["value"] == data["summary"]["market_value"] == last["value"]
    assert total(bands, "value") == Decimal(root["value"])
    assert abs(total(bands, "weight") - 1) < ROUNDING


@pytest.mark.parametrize("scope", SCOPES)
def test_cash_and_returns_follow_from_the_transactions(scope: str) -> None:
    data = load(scope)
    booked = [row for row in rows("transactions") if scope in ("all", row["account"])]
    cash = next(c for c in data["tree"]["all"]["children"] if c["id"] == "cash")
    summary = data["summary"]
    deposits = [
        row for row in booked if row["type"] == "deposit" and row["date"] >= summary["period_start"]
    ]
    gain = Decimal(summary["value_change"]) - total(deposits, "amount")

    assert Decimal(cash["value"]) == total(booked, "amount")
    assert Decimal(summary["total_return_amount"]) == gain
    assert sum(Decimal(summary[part]) for part in PARTS) == gain


@pytest.mark.parametrize("scope", SCOPES)
def test_the_return_index_counts_a_deposit_at_the_start_of_its_day(scope: str) -> None:
    data = load(scope)
    summary = data["summary"]
    value = Decimal(summary["market_value"]) - Decimal(summary["value_change"])
    paid_in, index = Decimal(0), Decimal(100)
    for point in data["series"]["series"][0]["points"]:
        flow = Decimal(point["cumulative_net_contributions"]) - paid_in
        if flow:  # The value the day before splits the month at the deposit.
            assert point["date"] == "2026-04-30"
            before = build._value(scope, "2026-04-29")
            index, value = index * before / value, before
        index *= Decimal(point["value"]) / (value + flow)
        paid_in, value = paid_in + flow, Decimal(point["value"])
        assert abs(index - Decimal(point["twr_index"])) < ROUNDING
    assert abs(index / 100 - 1 - Decimal(summary["twr"])) < ROUNDING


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


@pytest.mark.parametrize("scope", SCOPES)
def test_every_flag_names_a_field_of_what_it_describes(scope: str) -> None:
    data = load(scope)
    trees = data["tree"].values()
    described = [(data["summary"], data["summary"]), (data["lots"], data["lots"]["items"][0])]
    described += [(tree, tree["node"]) for tree in trees]
    described += [(child, child) for tree in trees for child in tree["children"]]

    for flagged, fields in described:
        assert {flag["field"] for flag in flagged["flags"]} <= fields.keys()


def test_a_stale_price_is_flagged_on_every_figure_it_affects() -> None:
    exact = {"realized_pnl", "income", "account_costs"}
    figures = {
        *("market_value", "value_change", "day_change", "day_return", "twr", "xirr_period"),
        *("total_return_amount", "unrealized_change"),
    }

    for scope, expected in {"all": figures, "taxable": figures, "roth": set()}.items():
        flags = load(scope)["summary"]["flags"]
        assert {flag["field"] for flag in flags if flag["code"] == "price_stale"} == expected
        assert not {flag["field"] for flag in flags} & exact


@pytest.mark.parametrize("scope", SCOPES)
def test_xirr_grows_the_opening_value_and_deposits_to_the_closing_value(scope: str) -> None:
    summary = load(scope)["summary"]
    closing, end = Decimal(summary["market_value"]), date.fromisoformat(summary["period_end"])
    flows = [("2025-12-31", closing - Decimal(summary["value_change"]))]
    if scope != "roth":
        flows.append(("2026-04-30", Decimal(5000)))
    grown = Decimal(0)
    for day, amount in flows:
        share = Decimal((end - date.fromisoformat(day)).days) / summary["xirr_days"]
        grown += amount * (1 + Decimal(summary["xirr_period"])) ** share

    assert abs(grown - closing) < Decimal("0.0001")


@pytest.mark.parametrize("scope", SCOPES)
def test_a_period_under_a_year_has_no_yearly_rate(scope: str) -> None:
    summary = load(scope)["summary"]
    codes = [flag["code"] for flag in summary["flags"] if flag["field"] == "xirr_annualized"]

    assert summary["xirr_days"] == 334
    assert summary["xirr_annualized"] is None
    assert codes == ["period_under_one_year"]


def test_without_flows_the_money_weighted_return_is_the_time_weighted_one() -> None:
    summary = load("roth")["summary"]

    assert summary["xirr_period"] == summary["twr"]


def test_the_methodology_uses_only_flag_codes_the_api_has() -> None:
    table = METHODOLOGY.read_text().split("| XIRR case |")[1].split("\n\n")[0]
    named = {code for row in table.splitlines()[2:] for code in re.findall("`([a-z_]+)`", row)}

    assert "period_under_one_year" in named
    assert named - {"xirr_period", "xirr_annualized"} <= set(get_args(FlagCode))


def test_the_accounts_add_up_to_the_whole() -> None:
    for field in ("market_value", "total_return_amount", "day_change", *PARTS):
        parts = [load(scope)["summary"] for scope in ("taxable", "roth")]
        assert total(parts, field) == Decimal(load("all")["summary"][field]), field


@pytest.mark.parametrize(
    ("kind", "amount", "part"),
    [
        ("fee", "-12.40", "account_costs"),  # margin interest
        ("fee", "3.00", "account_costs"),  # a refund
        ("interest", "-5.80", "income"),  # tax withheld on bank interest
        ("dividend", "-20.00", "income"),  # owed on a short position
    ],
)
def test_the_type_decides_the_part_and_never_the_sign(
    monkeypatch: pytest.MonkeyPatch, kind: str, amount: str, part: str
) -> None:
    before = load("taxable")["summary"]
    row = {"account": "taxable", "date": "2026-07-31", "type": kind, "ticker": "", "lot": ""}
    row |= {"qty": "", "price": "", "amount": amount, "fees": "0"}
    monkeypatch.setattr(build, "TRANSACTIONS", [*build.TRANSACTIONS, row])
    after, _ = build._performance("taxable")

    for field in PARTS:
        moved = Decimal(amount) if field == part else 0
        assert Decimal(after[field]) - Decimal(before[field]) == moved, field
    assert sum(Decimal(after[field]) for field in PARTS) == Decimal(after["value_change"]) - 5000
    assert after["total_return_amount"] == build._text(Decimal(after["value_change"]) - 5000)


def test_the_methodology_gives_every_transaction_type_a_part() -> None:
    text = METHODOLOGY.read_text()
    table = text.split("| Transaction type | Part |")[1].split("\n\n")[0]

    assert [kind for kind in get_args(TransactionType) if f"`{kind}`" not in table] == []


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


def test_the_deposit_day_worked_out_by_hand_in_the_readme() -> None:
    april = load("taxable")["series"]["series"][0]["points"][3]

    assert april["date"] == "2026-04-30"
    assert Decimal(april["value"]) - build._value("taxable", "2026-04-29") == 5000 + 142


def test_results_worked_out_by_hand_in_the_readme() -> None:
    summary = load("taxable")["summary"]
    split = next(
        lot for lot in load("taxable")["lots"]["items"] if lot["instrument"]["ticker"] == "ALD1"
    )

    assert summary["day_change"] == "206.000000"
    assert summary["realized_pnl"] == "814.800000"  # spread 114.80 + CED1 700.00
    assert summary["account_costs"] == "-25.000000"
    assert load("roth")["summary"]["income"] == "86.000000"  # 35 + 60 - 9 of tax withheld
    assert load("roth")["summary"]["account_costs"] == "0.000000"
    assert [split[k] for k in ("qty_open", "qty_remaining")] == ["100.00000000"] * 2
    assert split["cost_total"] == "7000.000000"
