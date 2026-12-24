"""FastAPI application. docker compose runs it with `uvicorn api.main:app`."""

from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query

from api.auth.config import lifespan
from api.schemas.common import NotImplementedYet, PortfolioFilters, refuse_repeated_filters
from api.schemas.performance import PerformanceSeries, PerformanceSummary, SeriesFilters

app = FastAPI(title="finWorkHorse API", lifespan=lifespan)

# Stubs that publish the contract the web client is generated from (#44). They hold no data; each
# is replaced when its endpoint is built.
v1 = APIRouter(
    prefix="/api/v1",
    dependencies=[Depends(refuse_repeated_filters)],
    responses={501: {"model": NotImplementedYet}},
)


def _not_implemented() -> HTTPException:
    return HTTPException(status_code=501, detail="Not implemented yet")


@app.get("/health")
def health() -> dict[str, str]:
    """Liveness only: the process is up. Database and Redis checks arrive when the API uses them."""
    return {"status": "ok"}


@v1.get("/performance/summary")
def performance_summary(filters: Annotated[PortfolioFilters, Query()]) -> PerformanceSummary:
    """Value, TWR, XIRR and the dollar return split for one node."""
    raise _not_implemented()


@v1.get("/performance/series")
def performance_series(filters: Annotated[SeriesFilters, Query()]) -> PerformanceSeries:
    """Value, contributions, TWR index and drawdown per day for the selected nodes."""
    raise _not_implemented()


app.include_router(v1)
