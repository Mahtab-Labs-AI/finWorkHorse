"""The mock server (#47) serves the demo portfolio, and refuses what the demo doesn't cover."""

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from api.main import app as real_app
from fixtures.demo import build
from fixtures.demo.server import app

DEMO = Path(build.__file__).parent
ACCOUNTS = {key: build._id("account", key) for key in ("taxable", "roth")}
BOTH = [("accounts", account) for account in ACCOUNTS.values()]
ROUTES = {
    "/performance/summary": "summary",
    "/performance/series": "series",
    "/allocation/history": "allocation",
    "/holdings/tree": "tree",
    "/lots": "lots",
    "/transactions": "transactions",
}
WHOLE_PERIOD = [route for route in ROUTES if route != "/transactions"]
GROUPS = [("group_path", name) for name in ("asset_class", "sector", "security")]
OTHER_ID = "00000000-0000-4000-8000-000000000000"
client = TestClient(app)
Query = list[tuple[str, Any]]


def get(route: str, query: Query | None = None, status: int = 200) -> Any:
    response = client.get(f"/api/v1{route}", params=query or [])
    assert response.status_code == status, response.text
    return response.json()


def saved(route: str, scope: str = "all") -> Any:
    data = json.loads((DEMO / "responses" / f"{scope}.json").read_text())[ROUTES[route]]
    return data["all"] if route == "/holdings/tree" else data


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize(
    ("query", "scope"),
    [
        ([], "all"),
        (BOTH, "all"),
        ([BOTH[0]], "taxable"),
        ([BOTH[1]], "roth"),
        ([BOTH[1], BOTH[1]], "roth"),
        ([("node", "all")], "all"),
        ([("node", "")], "all"),
        (GROUPS, "all"),
    ],
)
def test_it_serves_the_saved_responses(route: str, query: Query, scope: str) -> None:
    assert get(route, query) == saved(route, scope)


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize(
    "query",
    [
        [("accounts", OTHER_ID)],
        [BOTH[0], ("accounts", OTHER_ID)],
        [("account_group", OTHER_ID)],
        [("benchmark", OTHER_ID)],
        [("group_path", "sector")],
        GROUPS[::-1],
        [("node", "equity/unknown")],
    ],
)
def test_it_names_a_filter_the_demo_does_not_cover(route: str, query: Query) -> None:
    assert f"`{query[-1][0]}`" in get(route, query, status=501)["detail"]


@pytest.mark.parametrize("route", [r for r in ROUTES if r != "/holdings/tree"])
def test_only_the_tree_drills_down(route: str) -> None:
    assert "`node`" in get(route, [("node", "equity")], status=501)["detail"]


@pytest.mark.parametrize(
    ("route", "query"),
    [
        ("/performance/series", [("nodes", "equity")]),
        ("/allocation/history", [("interval", "daily")]),
        ("/allocation/history", [("interval", "weekly")]),
    ],
)
def test_it_refuses_filters_of_one_route(route: str, query: Query) -> None:
    assert f"`{query[0][0]}`" in get(route, query, status=501)["detail"]


# What each range of the date picker means when "today" is 2026-11-30.
@pytest.mark.parametrize(
    ("start", "covered", "traded"),
    [
        ("2026-10-30", False, 2),  # 1M
        ("2026-08-30", False, 7),  # 3M
        ("2026-01-01", True, 18),  # YTD
        ("2025-11-30", True, 18),  # 1Y
        ("2023-11-30", True, 28),  # 3Y
    ],
)
def test_date_ranges(start: str, covered: bool, traded: int) -> None:
    query = [("from", start), ("to", "2026-11-30")]

    assert len(get("/transactions", query)["items"]) == traded
    for route in WHOLE_PERIOD:
        body = get(route, query, status=200 if covered else 501)
        assert body == saved(route) if covered else "`from`" in body["detail"]


@pytest.mark.parametrize("route", WHOLE_PERIOD)
def test_a_period_that_ends_early_is_refused(route: str) -> None:
    assert "`to`" in get(route, [("to", "2026-11-29")], status=501)["detail"]


def test_transactions_end_on_the_last_day_asked_for() -> None:
    days = [row["trade_date"] for row in get("/transactions", [("to", "2025-07-01")])["items"]]

    assert days == ["2025-07-01", *["2025-06-02"] * 8]


def test_every_current_node_opens_in_the_tree() -> None:
    def walk(node: str) -> int:
        level = get("/holdings/tree", [("node", node)])
        assert level["node"]["id"] == node
        assert bool(level["children"]) == level["node"]["has_children"]
        for child in level["children"]:
            assert get("/holdings/tree", [("node", child["id"])])["node"]["value"] == child["value"]
        return 1 + sum(walk(child["id"]) for child in level["children"])

    assert walk("all") == 20


def test_a_node_without_children_keeps_only_its_own_flags() -> None:
    assert get("/holdings/tree", [("node", "cash")])["flags"] == []
    stale = get("/holdings/tree", [("node", "options/brd1-options/p100")])
    assert stale["flags"] == stale["node"]["flags"] != []


@pytest.mark.parametrize("node", ["bonds", "equity/energy"])
def test_the_tree_refuses_a_node_the_account_does_not_hold(node: str) -> None:
    held = {child["id"] for child in saved("/holdings/tree", "taxable")["children"]}
    assert node not in held
    get("/holdings/tree", [BOTH[0], ("node", node)], status=501)


@pytest.mark.parametrize("limit", [4, 5])  # 28 transactions and 15 lots: each ends one exactly
@pytest.mark.parametrize("route", ["/lots", "/transactions"])
def test_paging_returns_every_row_once(route: str, limit: int) -> None:
    whole, rows, query = saved(route), [], [("limit", limit)]
    while True:
        page = get(route, query)
        assert page["flags"] == whole["flags"]
        rows += page["items"]
        if page["next_cursor"] is None:
            break
        assert len(page["items"]) == limit
        query = [("limit", limit), ("cursor", page["next_cursor"])]

    assert rows == whole["items"]


@pytest.mark.parametrize("route", ["/lots", "/transactions"])
@pytest.mark.parametrize("cursor", ["", "x", "-3", "0", "28", "²"])
def test_a_cursor_it_never_gave_is_an_error(route: str, cursor: str) -> None:
    error = get(route, [("cursor", cursor)], status=422)["detail"][0]
    assert error["loc"] == ["query", "cursor"]


@pytest.mark.parametrize(
    "query",
    [
        [("form", "2026-01-01")],
        [("from", "2026-01-01"), ("from", "2026-02-01")],
        [("from", "2026-02-01"), ("to", "2026-01-01")],
    ],
)
@pytest.mark.parametrize("route", ROUTES)
def test_what_the_contract_refuses_is_refused_here(route: str, query: Query) -> None:
    get(route, query, status=422)


def test_its_contract_is_the_real_one() -> None:
    def contract(document: dict[str, Any]) -> Any:
        paths = {path: ops for path, ops in document["paths"].items() if path != "/health"}
        for operations in paths.values():
            for operation in operations.values():
                operation.pop("description", None)
        return paths, document["components"]

    assert contract(app.openapi()) == contract(json.loads(json.dumps(real_app.openapi())))


def test_health_answers_for_the_container_check() -> None:
    assert client.get("/health").status_code == 200


def test_the_readme_lists_the_account_ids() -> None:
    readme = (DEMO / "README.md").read_text()
    assert all(account in readme for account in ACCOUNTS.values())


def test_every_answer_has_the_mark_that_the_web_app_looks_for() -> None:
    """The real API names the session in each answer too, and the web app will require it (#277)."""
    for url in ("/auth/session", "/lots", "/lots?limit=x", "/unknown"):
        assert client.get(f"/api/v1{url}").headers.get_list("X-Session-Mark") == ["demo"]
