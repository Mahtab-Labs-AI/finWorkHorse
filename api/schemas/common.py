"""Parts shared by every portfolio endpoint: the filter block and the response envelope."""

from datetime import date
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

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
    """The filter block every analytics call takes (docs/architecture.md, API design).

    An unknown name is an error: ignoring a mistyped filter would return the whole portfolio.
    """

    model_config = ConfigDict(extra="forbid", validate_by_name=True, validate_by_alias=True)

    accounts: list[UUID] = Field(
        default=[], description="Account ids, one per parameter; empty means all accounts."
    )
    account_group: UUID | None = Field(default=None, description="Use instead of `accounts`.")
    from_: date | None = Field(default=None, validation_alias="from")
    to: date | None = None
    group_path: list[str] = Field(
        default=[], description="Ordered dimensions, for example asset_class, sector, security."
    )
    node: str | None = Field(default=None, description="Drill-down position; empty means the top.")
    benchmark: UUID | None = None

    @model_validator(mode="after")
    def _no_contradictions(self) -> Self:
        if self.accounts and self.account_group:
            raise ValueError("use accounts or account_group, not both")
        if self.from_ and self.to and self.from_ > self.to:
            raise ValueError("from must not be later than to")
        return self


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
