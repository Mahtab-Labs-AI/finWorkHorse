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
- **On assignment or exercise,** the option's premium moves into the shares without cash, so it is a flow between the two securities. It adjusts the stock trade's own flow, and at underlying, group and account level it cancels out. Example: an assigned put with a premium of 199.35 and a strike of 50 gives the option 199.35 in and the stock 4,800.65 in, while cash pays 5,000 ([ADR-0014](adr/0014-short-lots-and-written-options.md)).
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

Check: start 100, deposit 100, end 200 earns nothing, and r = 0 solves it. The equation above is the ordinary XIRR on calendar days. The app shows two rates (#172):

- **Yearly rate** (`xirr_annualized`) = r from the equation above, gaps included, only when D below is 365 or more.
- **Days held, D** (`xirr_days`): the calendar days in the period with a position at the previous close (a weekend day uses Friday's). A cash balance other than zero is a position for a node that holds cash, and so is a security priced at zero. D needs only the holdings, not their prices, so it is given in every case below, also when a rate is null. It is 0 when nothing was held, and null only when the holdings haven't been calculated yet, such as right after an import.
- **Period rate** (`xirr_period`) = (1 + h)^(D/365) − 1, cumulative like TWR. h solves the same equation on a clock that stops on days with nothing held: T is D, and t is the number of days held up to the flow. A flow in a gap or after the last sale counts at the last day held, and one before the first purchase at 0.
- **Gap** = days with nothing held that have an opening value or a flow before them and a flow after them. Empty days before the first purchase, or after the last sale when no flow follows, are not a gap: they lower D but leave h = r.
- **Without a gap** h = r, so the two rates convert into each other and are equal at D = 365. **With a gap** they generally don't. Example without one: in a period of 800 days, 100 bought on day 100 is worth 120 at the end. D is 700, the period rate is 20% and the yearly rate is 9.97%, which is 20% over 700 days.
- **Capital share** = the average capital at work over the days held ÷ the highest. Capital at work on a day is MV(start) plus the flows before that day, each discounted to the start at h on the stopped clock, so growth cancels out and a holding without flows is always at 100%.

The stopped clock, the capital share and its cutoff are our own conventions, not a published standard. A broker's figure can differ, also because some use another method.

The first case that matches decides, at every level. The $ return doesn't depend on these cases, and TWR never takes the place of a missing rate.

| XIRR case | Period rate | Yearly rate | Flag on each missing rate |
| --- | --- | --- | --- |
| 1. A price is missing for the opening or closing value or for a flow, or on a day in between while the node has a short position or negative cash | null | null | `price_missing` |
| 2. The value is below zero at any close, the opening one included | null | null | `denominator_not_positive` |
| 3. D = 0: nothing held, bought and sold the same day, or bought on the last day | null | null | `xirr_unavailable` |
| 4. Total loss: the opening value or money in is above zero, the end value is zero and no money came out | −100% | −100% if D ≥ 365, else null | `period_under_one_year` |
| 5. Any other | shown, unless a test below fails | r if D ≥ 365, unless a test below fails | `xirr_unavailable` for a failed test, `period_under_one_year` for a yearly rate with D < 365 |

In case 5 each rate is tested on its own, and a failed test makes only that rate null:

- Exactly one answer above −100% solves its equation.
- Its sign agrees with the $ return.
- It fits its type.
- Period rate only: the capital share is at least one third.

With D < 365 the yearly rate isn't tested. A price missing in between doesn't matter while everything held is long, because the value can't be below zero.

- **Why the clock stops:** 100 gains 50% in 30 days and is sold; 305 days later 100 is bought and loses 10% in 30 days. The gain is 40 and TWR is 35%. The period rate is 51.55%, the same as without the gap. Compounding r over the 60 days held would give 122.98%, because the 50 taken out would earn r during the gap.
- **A gap with a yearly rate:** +20% in 200 days, 300 days with nothing held, then −5% in 200 days. The period rate is 16.60% over 400 days held, and the yearly rate is 16.67%.
- **Case 2:** a short sold for 600 and bought back for 400 a year later gained 200, but r is −33.33%.
- **More than one answer:** open at 100, withdraw 230 after a year, deposit 132 after two and end at 0: both 10% and 20% solve it, and a solver returns either one. A holding worth 0 throughout fails the same test: any rate solves it, and nothing was lost in the period.
- **Capital share:** a holding gains 10% in 30 days, then 99% is sold and the rest stays flat to day 330. The period rate would be 167.30%, because the rate of the first 30 days is compounded over days with almost nothing invested. The capital share is 9%.
- **Known limit:** keeping a tiny remainder keeps the clock running. In the first example with a gap of 30 days, that gives 105.07% instead of 51.55%, at a capital share of 42%.

**$ return** = MV(end) − MV(start) − ΣCF. Nothing is added for income: an account already holds it as cash, and for an asset it is in CF. Example: a stock goes from 1,000 to 1,010 and pays a dividend of 20, and 100 is deposited. The account gains 30 (1,130 − 1,000 − 100) and so does the stock (1,010 − 1,000 + 20).

It splits into four parts, which always add up to it: the change in unrealized P&L (open lots), realized P&L (closed lots), income, and account costs. The transaction type decides the part, never the sign, so a refund or a correction lands with what it corrects. One exception, when a broker reports a single net interest row for a month: a net charge is stored as a `fee` and a net credit as `interest`. A reversal always takes the type of the row it reverses.

| Transaction type | Part |
| --- | --- |
| `buy`, `sell`, `buy_to_open`, `sell_to_open`, `buy_to_close`, `sell_to_close`, `option_expiration`, `option_assignment`, `option_exercise`, `redemption` | Unrealized and realized P&L, with the trade's own fees. A bond trade's accrued interest is income instead ([ADR-0013](adr/0013-bond-transactions.md)) |
| `dividend`, `interest` | Income, of either sign: also a payment in lieu of a dividend, negative when paid on short shares and positive when received, and tax withheld, which is a negative row of the same type |
| `fee` | Account costs, of either sign: account, advisory, ADR and stock borrow fees, margin interest, and refunds |
| `dividend_reinvestment` | A purchase. The dividend it uses is a `dividend` row of its own |
| `return_of_capital` | Lowers the lot's cost; anything above the cost is realized |
| `deposit`, `withdrawal` | None: flows |
| `split` | None: no money moves |
| `transfer_in`, `transfer_out`, `reorganization`, `other` | Open (#71, and #171 for transfers). An amount that fits no part must be flagged, never dropped |

**A payment in lieu of a dividend is not a qualified dividend,** although its type is `dividend`. The type never says whether a dividend is qualified; the broker's own label is kept in `transactions.broker_label`. Tax withheld is always a row of its own, never netted into the dividend.

Example with fees: a stock goes from 1,000 to 1,010, pays a dividend of 20 and has a fee of 5 linked to it, and the account pays a fee of 25. The stock gains 25 and cash loses 25, so the account gains 0: unrealized 10 + income 20 − costs 30.

**Lot engine.** Sells match open lots by the account's method. Realized P&L per closed lot = proceeds − adjusted cost basis. A short lot holds its opening proceeds, and its cost comes when it is closed; an option that delivers shares on assignment or exercise has no P&L of its own, because its premium moves into the shares ([ADR-0014](adr/0014-short-lots-and-written-options.md)). Holding period > 1 year = long term. A split changes the shares and the cost per share of each open lot; the total cost and the holding period stay the same. If our shares aren't the broker's shares before the split, it is flagged and the security shows no lots ([ADR-0010](adr/0010-decimal-float-boundary.md) section 6). Wash-sale adjustment is a v2 item.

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
