# Analytics methodology

> Moved from the planning doc on 2026-11-21. This file is now the source of truth; change it in the same PR as the code.

## Analytics methodology

Every metric is computed from one daily valuation series per node (portfolio, account, group, asset, lot), so the same code serves every level of the drill-down.

**Daily valuation.** For each day d and node: market value MV(d) = Σ open-lot quantity × close price; external flow CF(d) = deposits − withdrawals (at portfolio/account level) or buys − sells (at group/asset level, where money moving between assets is a flow for that slice).

**Time-weighted return** (manager skill, removes the effect of deposit timing). Daily sub-period return, then chain-linked:

```latex
r_d = \frac{MV_d - CF_d}{MV_{d-1}} - 1 \qquad TWR_{[a,b]} = \prod_{d=a}^{b}(1 + r_d) - 1
```

**Money-weighted return** (investor's actual experience). XIRR: the rate r that solves

```latex
\sum_i \frac{CF_i}{(1+r)^{t_i/365}} + \frac{MV_{end}}{(1+r)^{T/365}} - MV_{start} = 0
```

**$ return** = MV(end) − MV(start) − net flows + income. Split into unrealized (open lots), realized (closed lots), and income (dividends, interest).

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
