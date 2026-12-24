"""Parts shared by every portfolio endpoint: the filter block and the response envelope."""

from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field

# Provisional: clients must tolerate codes they don't know.
FlagCode = Literal[
    "basis_unknown",
    "basis_partial",
    "price_missing",
    "price_stale",
    "xirr_unavailable",
    "denominator_not_positive",
    "recomputing",
]


class PortfolioFilters(BaseModel):
    """The filter block every analytics call takes (docs/architecture.md, API design)."""

    accounts: list[UUID] = Field(default=[], description="Account ids; empty means all accounts.")
    account_group: UUID | None = Field(default=None, description="Use instead of `accounts`.")
    from_: date | None = Field(default=None, alias="from")
    to: date | None = None
    group_path: list[str] = Field(
        default=[], description="Ordered dimensions, for example asset_class, sector, security."
    )
    node: str | None = Field(default=None, description="Drill-down position; empty means the top.")
    benchmark: UUID | None = None


class DataFlag(BaseModel):
    """Says why a value is null or incomplete, so a gap is never shown as zero (FR-45)."""

    code: FlagCode
    field: str | None = Field(description="The affected field; null means the whole response.")


class PortfolioResponse(BaseModel):
    """The envelope of every portfolio response."""

    as_of: date | None = Field(description="Last price date; null when there are no prices yet.")
    data_sources: list[str]
    currency: Annotated[str, Field(pattern="^[A-Z]{3}$")]
    flags: list[DataFlag]


class NotImplementedYet(BaseModel):
    """Body of the 501 a stub returns until its endpoint is built."""

    detail: str
