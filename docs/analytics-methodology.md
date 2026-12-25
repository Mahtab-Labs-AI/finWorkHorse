# Analytics methodology

> Moved from the planning doc on 2026-11-21. This file is now the source of truth; change it in the same PR as the code.

## Analytics methodology

Every metric is computed from one daily valuation series per node (portfolio, account, group, asset, lot), so the same code serves every level of the drill-down.

**Daily valuation.** For each day d and node: market value MV(d) = Σ open-lot quantity × close price × multiplier, plus the cash balance for a node that holds cash (the portfolio, an account, the cash holding); external flow CF(d) = in(d) − out(d), the money or securities that cross the node's boundary that day.

| Node | Money in | Money out |
| --- | --- | --- |
| Portfolio, account | Deposits | Withdrawals |
| Asset, or a group without cash | Buys | Sells, returns of capital, and income less fees linked to it |
| Cash holding | Deposits, and sells, returns of capital and income from assets | Withdrawals, buys, dividends owed on short positions, and fees linked to an asset |

- **Income** is dividends and interest after withholding tax. It leaves an asset for cash, so it is a flow for the asset but not for the account, which holds the cash. A dividend owed on a short position is negative income. Interest on the cash balance, and fees not linked to an asset, are the cash holding's own return, not flows.
- **Securities transferred in or out** count at market value on that day. The part of their gain from before the transfer is open (#171).
- `valuation_daily` therefore needs money in and money out as separate columns, not one net figure (#69).
- **Open (#71):** whether a dividend counts from its ex-date or its pay date, and how to count income or a linked fee booked after the position is closed. That day has no base, so the rule below would leave the TWR of the whole period null.
- **Open (#71):** a swap inside a group on one day. Counting the sale and the purchase in full makes the base too large: 100 moved from A to B, with B ending at 110, gives 5%, not 10%.

**Time-weighted return** (manager skill, removes the effect of deposit timing). Money in counts at the start of the day and money out at the end. Daily sub-period return, then chain-linked:

```latex
r_d = \frac{MV_d + out_d}{MV_{d-1} + in_d} - 1 \qquad TWR_{[a,b]} = \prod_{d=a}^{b}(1 + r_d) - 1
```

At every level this is a total return, so it compares fairly with the benchmarks below. Counting all flows at the end of the day would divide by zero on a first purchase, and would show −110% for holding 100, buying 1,000 and ending at 990; this gives −10%. The cost: a large deposit late in the day dilutes that day's return.

- **No position and no flows that day:** r = 0, so a holding bought or sold within the period still has a return.
- **MV(d−1) negative (a net short position), or MV(d−1) + in(d) not above zero:** r is null, and so is the TWR of any period containing that day, with a flag. The $ return is still shown. Example: a short worth −1,000 bought back for 1,010 lost 10, but the formula would give −100%.

**Money-weighted return** (investor's actual experience). XIRR: the rate r that solves

```latex
MV_{start} + \sum_i \frac{CF_i}{(1+r)^{t_i/365}} - \frac{MV_{end}}{(1+r)^{T/365}} = 0
```

Check: start 100, deposit 100, end 200 earns nothing, and r = 0 solves it. When the rate shouldn't be shown as is, such as for a period under a year, is open (#172).

**$ return** = MV(end) − MV(start) − ΣCF. Nothing is added for income: an account already holds it as cash, and for an asset it is in CF. Example: a stock goes from 1,000 to 1,010 and pays a dividend of 20, and 100 is deposited. The account gains 30 (1,130 − 1,000 − 100) and so does the stock (1,010 − 1,000 + 20).

It splits into four parts, which always add up to it: the change in unrealized P&L (open lots), realized P&L (closed lots), income, and account costs. The transaction type decides the part, never the sign, so a refund or a correction lands with what it corrects. One exception, when a broker reports a single net interest row for a month: a net charge is stored as a `fee` and a net credit as `interest`. A reversal always takes the type of the row it reverses.

| Transaction type | Part |
| --- | --- |
| `buy`, `sell`, `buy_to_open`, `sell_to_open`, `buy_to_close`, `sell_to_close`, `option_expiration`, `option_assignment`, `option_exercise`, `redemption` | Unrealized and realized P&L, with the trade's own fees. A bond trade's accrued interest is income instead ([ADR-0013](adr/0013-bond-transactions.md)) |
| `dividend`, `interest` | Income, of either sign: also a dividend owed on a short position, and tax withheld, which is a negative row of the same type |
| `fee` | Account costs, of either sign: account, advisory, ADR and stock borrow fees, margin interest, and refunds |
| `dividend_reinvestment` | A purchase. The dividend it uses is a `dividend` row of its own |
| `return_of_capital` | Lowers the lot's cost; anything above the cost is realized |
| `deposit`, `withdrawal` | None: flows |
| `split` | None: no money moves |
| `transfer_in`, `transfer_out`, `reorganization`, `other` | Open (#71, and #171 for transfers). An amount that fits no part must be flagged, never dropped |

Example with fees: a stock goes from 1,000 to 1,010, pays a dividend of 20 and has a fee of 5 linked to it, and the account pays a fee of 25. The stock gains 25 and cash loses 25, so the account gains 0: unrealized 10 + income 20 − costs 30.

**Lot engine.** Sells match open lots by the account's method. Realized P&L per closed lot = proceeds − adjusted cost basis; holding period > 1 year = long term. Splits rescale qty and per-share cost, total cost unchanged. Wash-sale adjustment is a v2 item.

**Risk statistics** (on daily TWR series r, annualised with 252 days; risk-free rate from 3-month T-bill, user-overridable):

| Metric | Definition | Plain-language label (Simple mode) |
| --- | --- | --- |
| Volatility | stdev(r) × √252 | "How bumpy the ride was" |
| Sharpe | (mean(r) − rf) / stdev(r) × √252 | "Return per unit of risk" |
| Sortino | (mean(r) − rf) / downside stdev × √252 | "Return per unit of bad risk" |
| Max drawdown | min over t of MV(t) / peak − 1 on the TWR index | "Worst drop from a high" |
| Calmar | CAGR / \|max drawdown\| | "Return vs worst drop" |
| Beta / alpha | OLS of r on benchmark returns | "How much it moves with the market" |
| VaR / CVaR 95% | 5th percentile of r; mean of returns below it | "A bad day looks like…" |
| Skew / kurtosis | 3rd / 4th standardized moment | Advanced only |

**Benchmark comparison is total return.** Benchmark series use dividend-adjusted closes (or price plus reinvested distributions). A price-only SPY series would overstate the portfolio's outperformance by roughly SPY's dividend yield every year.

**Relative and concentration metrics (MVP).** Excess return; tracking error = annualised stdev of (portfolio − benchmark) daily returns; information ratio = annualised excess return / tracking error; up and down capture = portfolio return / benchmark return over up and down months. Concentration: top-10 weight, largest single-name exposure including options notional, effective number of holdings = 1 / Σ w².

**Trade-level statistics (v1).** Computed per trade (legs plus rolls), not per lot: win rate, average win and loss, expectancy = win rate × average win − loss rate × average loss, profit factor = gross wins / gross losses, return on risk = P&L / max defined loss. For short-premium strategies the UI leads with drawdown, skew and worst trade; Sharpe is shown in Advanced only.

**Attribution (v1).** Allocation drift: each group's weight change split into the part from price moves (weights rolled forward at market returns) and the part from the user's flows. Sector attribution (Brinson): allocation effect = (wₚ − w\_b) × (r\_b,sector − r\_b); selection effect = wₚ × (rₚ,sector − r\_b,sector), using sector SPDR weights and returns as the benchmark. Contribution to risk: wᵢ × (Σw)ᵢ / σₚ², from the covariance of daily returns.

**Distributions.** Histogram of daily (or weekly / monthly) returns with a fitted normal curve (bell graph). Lognormal: fit ln(P\_t / P\_{t-1}) as normal; plot the implied lognormal density of the 1-year forward value. A Q-Q plot shows fat tails.

**Volatility models (v1).** EWMA (RiskMetrics):

```latex
\sigma^2_t = \lambda \sigma^2_{t-1} + (1-\lambda) r^2_{t-1}, \quad \lambda = 0.94
```

GARCH(1,1) via the Python `arch` package. Show forecast vs realized volatility.

**Libraries.** pandas + NumPy for series, `quantstats-lumi` for metrics (cross-checked by our own tests), `scipy.stats` for fits, `arch` for GARCH, `pyxirr` for XIRR.
