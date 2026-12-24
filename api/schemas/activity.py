"""Responses of /lots and /transactions.

Quantities are shares, or contracts for options (never times 100). Prices are per share, also for an
option premium, so dollars = quantity x price x multiplier.
"""

from datetime import date
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from api.schemas.common import Currency, MarkQuality, PortfolioFilters, PortfolioResponse
from api.schemas.decimals import MoneyStr, PriceStr, QtyStr, RatioStr

# Provisional: clients must tolerate types they don't know, and show them.
TransactionType = Literal[
    "buy",
    "sell",
    "buy_to_open",
    "sell_to_open",
    "buy_to_close",
    "sell_to_close",
    "option_expiration",
    "option_assignment",
    "option_exercise",
    "dividend",
    "dividend_reinvestment",
    "interest",
    "fee",
    "deposit",
    "withdrawal",
    "transfer_in",
    "transfer_out",
    "split",
    "return_of_capital",
    "redemption",
    "reorganization",
    "other",
]


class PageFilters(PortfolioFilters):
    """The filter block, plus paging."""

    cursor: str | None = Field(default=None, description="`next_cursor` of the previous page.")
    limit: int = Field(default=100, ge=1, le=500)


class InstrumentRef(BaseModel):
    """Enough to name a security without another call. Option fields are null for other types."""

    security_id: UUID
    ticker: str | None
    name: str
    asset_type: Literal["stock", "etf", "fund", "option", "bond", "cash", "crypto", "index"]
    multiplier: QtyStr = Field(description="1, or usually 100 for an option.")
    occ_symbol: str | None
    underlying_ticker: str | None
    strike: PriceStr | None
    expiry: date | None
    option_right: Literal["C", "P"] | None


class Lot(BaseModel):
    """One lot as it stood at the end of the period, even if it has been sold since.

    Quantity, cost and value are negative for a short lot. A lot closed by then has zero value and
    unrealized P&L, and no price or mark quality.
    """

    id: UUID
    account_id: UUID
    instrument: InstrumentRef
    open_txn_id: UUID | None = Field(description="Null when seeded from a positions snapshot.")
    open_date: date | None = Field(description="Null when a seeded lot's date is unknown.")
    qty_open: QtyStr
    qty_remaining: QtyStr
    cost_total: MoneyStr | None = Field(description="Null when the basis is unknown.")
    cost_remaining: MoneyStr | None = Field(description="Cost of `qty_remaining`.")
    currency: Currency
    basis_status: Literal["known", "seeded_from_snapshot", "unknown"]
    status: Literal["open", "closed"]
    price: PriceStr | None
    price_date: date | None = Field(description="The day `price` is from.")
    mark_quality: MarkQuality | None = Field(description="Null only for a closed lot.")
    market_value: MoneyStr | None = Field(
        description="Null, never zero, when an open lot has no price."
    )
    unrealized_pnl: MoneyStr | None = Field(description="`market_value` - `cost_remaining`.")
    unrealized_return: RatioStr | None = Field(
        description="`unrealized_pnl` / |`cost_remaining`|; 0.05 is 5%."
    )
    term: Literal["short", "long"] | None = Field(description="Holding period for tax.")


class LotPage(PortfolioResponse):
    """A page of lots."""

    items: list[Lot]
    next_cursor: str | None = Field(description="Null on the last page.")


class Transaction(BaseModel):
    """One transaction. An assignment or exercise is two: the option closing and the stock trade."""

    id: UUID
    account_id: UUID
    import_batch_id: UUID | None
    instrument: InstrumentRef | None = Field(description="Null for cash, such as a deposit.")
    type: TransactionType
    trade_date: date
    qty: QtyStr | None = Field(description="Positive adds to the position, negative removes.")
    price: PriceStr | None
    amount: MoneyStr = Field(
        description="Effect on cash, net of fees: positive is cash in, zero when no cash moves."
    )
    fees: MoneyStr = Field(description="A positive cost, already inside `amount`.")
    currency: Currency


class TransactionPage(PortfolioResponse):
    """A page of transactions."""

    items: list[Transaction]
    next_cursor: str | None = Field(description="Null on the last page.")
