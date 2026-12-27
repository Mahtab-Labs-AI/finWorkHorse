"""Serve the demo portfolio through the real API's filters and responses: `make mock` (#47).

422 is what the real contract refuses. 501 names a filter the demo has no data for, so a page never
shows full figures under a narrower label. For development only; never part of the app or its image.
"""

import json
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from starlette.middleware.base import RequestResponseEndpoint

from api.auth.session import MARK_HEADER
from api.schemas.activity import LotPage, PageFilters, TransactionPage
from api.schemas.common import NotImplementedYet, PortfolioFilters, refuse_repeated_filters
from api.schemas.holdings import AllocationFilters, AllocationHistory, HoldingsTree
from api.schemas.performance import PerformanceSeries, PerformanceSummary, SeriesFilters
from api.schemas.session import ProviderList, SessionInfo
from fixtures.demo.build import END, HERE, PERIOD, _id

SCOPES = {_id("account", key): key for key in ("taxable", "roth")}
GROUPS = ["asset_class", "sector", "security"]

app = FastAPI(title="finWorkHorse demo API")
v1 = APIRouter(
    prefix="/api/v1",
    dependencies=[Depends(refuse_repeated_filters)],
    responses={501: {"model": NotImplementedYet}},
)


@app.middleware("http")
async def name_the_session(request: Request, call_next: RequestResponseEndpoint) -> Response:
    """As the real API does (#277). The demo has one session, and no cookie to name it from."""
    response = await call_next(request)
    response.headers[MARK_HEADER] = "demo"
    return response


def _load(filters: PortfolioFilters, *, any_period: bool = False, any_node: bool = False) -> Any:
    """Return the saved responses of the chosen accounts, or refuse what they can't answer."""
    chosen = {str(account) for account in filters.accounts}
    start, end = filters.from_, filters.to
    uncovered = {
        "accounts": not chosen <= SCOPES.keys(),
        "account_group": filters.account_group,
        "benchmark": filters.benchmark,
        "group_path": filters.group_path not in ([], GROUPS),
        "node": not any_node and filters.node not in (None, "", "all"),
        "from": not any_period and start and start.isoformat() > PERIOD["period_start"],
        "to": not any_period and end and end.isoformat() < END,
        "nodes": getattr(filters, "nodes", None),
        "interval": getattr(filters, "interval", "monthly") != "monthly",
    }
    for name, refused in uncovered.items():
        if refused:
            raise _not_covered(name)
    scope = SCOPES[chosen.pop()] if len(chosen) == 1 else "all"
    saved = (HERE / "responses" / f"{scope}.json").read_text()
    return json.loads(saved, parse_float=Decimal)


def _not_covered(name: str) -> HTTPException:
    return HTTPException(501, f"The demo portfolio has no data for this `{name}`")


def _page(page: dict[str, Any], filters: PageFilters) -> dict[str, Any]:
    """Cut one page. The cursor is the position of its first row."""
    rows, cursor, first = page["items"], filters.cursor, 0
    if cursor is not None:
        first = int(cursor) if cursor.isascii() and cursor.isdigit() else 0
        if not 0 < first < len(rows):
            error = {"type": "cursor", "loc": ("query", "cursor"), "msg": "Unknown cursor"}
            raise RequestValidationError([{**error, "input": cursor}])
    last = first + filters.limit
    more = str(last) if last < len(rows) else None
    return {**page, "items": rows[first:last], "next_cursor": more}


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@v1.get("/performance/summary")
def performance_summary(filters: Annotated[PortfolioFilters, Query()]) -> PerformanceSummary:
    return PerformanceSummary.model_validate(_load(filters)["summary"])


@v1.get("/performance/series")
def performance_series(filters: Annotated[SeriesFilters, Query()]) -> PerformanceSeries:
    return PerformanceSeries.model_validate(_load(filters)["series"])


@v1.get("/holdings/tree")
def holdings_tree(filters: Annotated[PortfolioFilters, Query()]) -> HoldingsTree:
    trees, node = _load(filters, any_node=True)["tree"], filters.node or "all"
    # Only nodes with children have a saved level; any other is a child in its parent's level.
    children = {child["id"]: child for level in trees.values() for child in level["children"]}
    if node not in trees and node not in children:
        raise _not_covered("node")
    level = trees.get(node) or {
        **trees["all"],
        **{"node": children[node], "children": [], "flags": children[node]["flags"]},
    }
    return HoldingsTree.model_validate(level)


@v1.get("/allocation/history")
def allocation_history(filters: Annotated[AllocationFilters, Query()]) -> AllocationHistory:
    return AllocationHistory.model_validate(_load(filters)["allocation"])


@v1.get("/lots")
def lots(filters: Annotated[PageFilters, Query()]) -> LotPage:
    return LotPage.model_validate(_page(_load(filters)["lots"], filters))


@v1.get("/transactions")
def transactions(filters: Annotated[PageFilters, Query()]) -> TransactionPage:
    page = _load(filters, any_period=True)["transactions"]
    start = filters.from_.isoformat() if filters.from_ else ""
    end = filters.to.isoformat() if filters.to else END
    rows = [row for row in page["items"] if start <= row["trade_date"] <= end]
    return TransactionPage.model_validate(_page({**page, "items": rows}, filters))


# The demo is always signed in, and nothing here checks it: the data is invented.
@app.get("/api/v1/auth/session")
def session_info() -> SessionInfo:
    times = {"idle_seconds": 3600, "seconds_left": 12 * 3600}
    return SessionInfo(provider="demo", amr=["mfa"], mfa_reported=True, csrf_token="demo", **times)


@app.post("/api/v1/auth/sign-out", status_code=204)
def sign_out() -> None:
    return None


@app.get("/api/v1/auth/providers")
def providers() -> ProviderList:
    return ProviderList(providers=["demo"])


app.include_router(v1)
