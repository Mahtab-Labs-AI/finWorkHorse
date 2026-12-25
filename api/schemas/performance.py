"""Responses of /performance/summary and /performance/series.

Every ratio is a signed decimal fraction: 0.05 is 5%. Net flows are deposits minus withdrawals for
the portfolio or an account. For a group or security they are buys minus sells, returns of capital
and income, plus linked fees.
"""

from datetime import date
from typing import Literal, Self

from pydantic import BaseModel, Field, model_validator

from api.schemas.common import MarkCounts, PortfolioFilters, PortfolioResponse
from api.schemas.decimals import MoneyStr, RatioStr


class PerformanceSummary(PortfolioResponse, MarkCounts):
    """The headline tiles for one node and period."""

    period_start: date | None = Field(description="First day actually used.")
    period_end: date | None = Field(description="Last day actually used.")
    market_value: MoneyStr | None
    value_change: MoneyStr | None = Field(
        description="Market value at the end minus the start, including net flows."
    )
    day_change: MoneyStr | None = Field(
        description="Change on `day_change_date`, excluding net flows."
    )
    day_return: RatioStr | None = Field(description="Flow-adjusted return on `day_change_date`.")
    day_change_date: date | None = Field(description="The trading day the day change is for.")
    twr: RatioStr | None = Field(
        description="Time-weighted total return over the period, including dividends and interest;"
        " cumulative, not annualized."
    )
    xirr_period: RatioStr | None = Field(
        description="Money-weighted return over the days held; cumulative like `twr`, not"
        " annualized. Days with nothing held don't count. Null with price_missing,"
        " denominator_not_positive (value below zero) or xirr_unavailable;"
        " docs/analytics-methodology.md lists the cases."
    )
    xirr_annualized: RatioStr | None = Field(
        description="Ordinary XIRR on calendar days, as a yearly rate. Null with price_missing,"
        " denominator_not_positive or xirr_unavailable, or with period_under_one_year when"
        " `xirr_days` is under 365 and there is enough data for a period rate. Can be given while"
        " `xirr_period` is null; docs/analytics-methodology.md lists the cases."
    )
    xirr_days: int | None = Field(
        description="Calendar days in the period with a holding, or cash for a node that holds"
        " cash, at the previous close. Links the two rates, unless there is a gap: days"
        " with nothing held, after an opening value or a flow and before a later flow. Fewer"
        " days than the period doesn't by itself mean a gap;"
        " docs/analytics-methodology.md defines it. 0 when nothing was held; null only when the"
        " holdings haven't been calculated yet, never because a rate is missing."
    )
    total_return_amount: MoneyStr | None = Field(
        description="`unrealized_change` + `realized_pnl` + `income` + `account_costs`."
    )
    unrealized_change: MoneyStr | None = Field(
        description="Change in unrealized P&L over the period, not the P&L since purchase."
    )
    realized_pnl: MoneyStr | None = Field(description="From lots closed in the period.")
    income: MoneyStr | None = Field(
        description="Dividends and interest in the period after tax withheld, so it can be lower"
        " than the broker's figure."
    )
    account_costs: MoneyStr | None = Field(
        description="Account fees and margin interest, including fees linked to a holding. Negative"
        " lowers the return; a refund is positive. Trade commissions are not here: they are already"
        " in realized and unrealized P&L."
    )


class SeriesFilters(PortfolioFilters):
    """The filter block, plus the groups to compare (FR-11)."""

    nodes: list[str] = Field(
        default=[], max_length=8, description="Nodes to compare. Use instead of `node`."
    )

    @model_validator(mode="after")
    def _one_kind_of_node(self) -> Self:
        if self.node is not None and self.nodes:
            raise ValueError("use node or nodes, not both")
        return self


class SeriesPoint(MarkCounts):
    """One day of a series."""

    date: date
    value: MoneyStr | None = Field(description="Market value; null for a benchmark.")
    cumulative_net_contributions: MoneyStr | None = Field(
        description="Paid in since the start, excluding the starting value: deposits minus"
        " withdrawals, or buys minus sells (not income) for a group or security. Null for a"
        " benchmark."
    )
    twr_index: RatioStr | None = Field(
        description="Growth from time-weighted return; 100 at the close before the period."
    )
    drawdown: RatioStr | None = Field(
        description="Zero or negative: distance from the highest index so far in the period."
    )


class Series(BaseModel):
    """One line on the chart."""

    kind: Literal["node", "benchmark"]
    id: str
    label: str
    points: list[SeriesPoint]


class PerformanceSeries(PortfolioResponse):
    """Daily series for the selected nodes and the benchmark."""

    period_start: date | None
    period_end: date | None
    series: list[Series]
