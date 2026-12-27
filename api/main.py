"""FastAPI application. docker compose runs it with `uvicorn api.main:app`."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query

from analytics.money import install_context
from api.auth.routes import router as auth_router
from api.auth.session import current_session
from api.auth.startup import lifespan as auth_lifespan
from api.log_redaction import install_redaction
from api.no_store import NoStoreApi
from api.schemas.activity import LotPage, PageFilters, TransactionPage
from api.schemas.common import NotImplementedYet, PortfolioFilters, refuse_repeated_filters
from api.schemas.holdings import AllocationFilters, AllocationHistory, HoldingsTree
from api.schemas.performance import PerformanceSeries, PerformanceSummary, SeriesFilters


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    install_redaction()  # first, so that an error in the settings is redacted too
    install_context()  # before any request: worker threads copy it (ADR-0010 section 3)
    async with auth_lifespan(app):
        yield


app = NoStoreApi(title="finWorkHorse API", lifespan=lifespan)

# Every route here needs a sign-in, and a CSRF token when it changes data
# (api/tests/test_every_route.py). The sign-in runs before the filters are checked, but FastAPI
# reads a JSON body before either.
# These are stubs that publish the contract the web client is generated from (#44). They hold no
# data; each is replaced when its endpoint is built.
v1 = APIRouter(
    prefix="/api/v1",
    dependencies=[Depends(current_session), Depends(refuse_repeated_filters)],
    responses={501: {"model": NotImplementedYet}},
)


def _not_implemented() -> HTTPException:
    return HTTPException(status_code=501, detail="Not implemented yet")


@app.get("/health")
async def health() -> dict[str, str]:
    """Liveness only: the process is up, whatever the database and Redis do."""
    # Async, so it needs no worker thread. Requests waiting for a silent Redis can hold all of them.
    return {"status": "ok"}


@v1.get("/performance/summary")
def performance_summary(filters: Annotated[PortfolioFilters, Query()]) -> PerformanceSummary:
    """Value, TWR, XIRR and the dollar return split for one node."""
    raise _not_implemented()


@v1.get("/performance/series")
def performance_series(filters: Annotated[SeriesFilters, Query()]) -> PerformanceSeries:
    """Value, contributions, TWR index and drawdown per day for the selected nodes."""
    raise _not_implemented()


@v1.get("/holdings/tree")
def holdings_tree(filters: Annotated[PortfolioFilters, Query()]) -> HoldingsTree:
    """One level of the grouping tree: the selected node and its children."""
    raise _not_implemented()


@v1.get("/allocation/history")
def allocation_history(filters: Annotated[AllocationFilters, Query()]) -> AllocationHistory:
    """Value and weight of each child of the selected node over time."""
    raise _not_implemented()


@v1.get("/lots")
def lots(filters: Annotated[PageFilters, Query()]) -> LotPage:
    """Lots held at any time in the period, valued at its end."""
    raise _not_implemented()


@v1.get("/transactions")
def transactions(filters: Annotated[PageFilters, Query()]) -> TransactionPage:
    """Transactions traded in the period, newest first."""
    raise _not_implemented()


app.include_router(v1)
app.include_router(auth_router)
