"""Responses of /holdings/tree and /allocation/history.

Weights are signed fractions of net market value: a short position has a negative weight, and others
can then be above 1. A weight is null with the denominator_not_positive flag when that value is zero
or negative.
"""

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

from api.schemas.common import (
    DataFlag,
    MarkCounts,
    MarkQuality,
    PortfolioFilters,
    PortfolioResponse,
)
from api.schemas.decimals import MoneyStr, RatioStr

Interval = Literal["daily", "weekly", "monthly"]


class HoldingNode(MarkCounts):
    """A group or security at the end of the period."""

    id: str = Field(description="Pass as `node` to drill down.")
    label: str
    dimension: str = Field(description="What the node groups by, for example sector or security.")
    value: MoneyStr | None = Field(description="Market value; negative for a net short position.")
    weight_of_parent: RatioStr | None
    weight_of_total: RatioStr | None = Field(description="Share of everything the filters select.")
    cost: MoneyStr | None = Field(
        description="Remaining cost of the lots with a known basis; negative for a net short"
        " position. Flagged basis_partial when some lots are left out."
    )
    unrealized_pnl: MoneyStr | None = Field(
        description="Since purchase, on the lots counted in `cost` only, so it can differ from"
        " `value` - `cost` when a basis is unknown."
    )
    unrealized_return: RatioStr | None = Field(description="`unrealized_pnl` / |`cost`|.")
    has_children: bool
    mark_quality: MarkQuality | None = Field(description="Null for a group; see its mark counts.")
    flags: list[DataFlag] = Field(description="Gaps in this node's own values.")


class HoldingsTree(PortfolioResponse):
    """One level of the grouping tree."""

    node: HoldingNode
    children: list[HoldingNode]


class AllocationFilters(PortfolioFilters):
    """The filter block, plus how often to sample (FR-10)."""

    interval: Interval = "monthly"


class AllocationPoint(MarkCounts):
    """One node at the end of one interval."""

    date: date
    value: MoneyStr | None
    weight: RatioStr | None = Field(description="Share of the selected node.")


class AllocationSeries(BaseModel):
    """One band of the stacked chart."""

    id: str
    label: str
    points: list[AllocationPoint]


class AllocationHistory(PortfolioResponse):
    """How the mix of the selected node's children moved."""

    period_start: date | None = Field(description="First day actually used.")
    period_end: date | None = Field(description="Last day actually used.")
    interval: Interval
    series: list[AllocationSeries]
