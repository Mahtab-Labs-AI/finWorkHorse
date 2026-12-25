# Product requirements (PRD)

> Moved from the planning doc on 2026-11-21. This file is now the source of truth; change it in the same PR as the code.

## Executive summary

**Decision: build our own multi-user cloud app (Python FastAPI + PostgreSQL/TimescaleDB + React), borrowing ideas, not code, from Wealthfolio and Portfolio Performance.** No open-source tool combines lot-level tracking, arbitrary drill-down allocation (asset class → sector → industry → asset → lot), allocation-over-time, and a full risk statistics suite in a multi-user web app.

Why not extend Wealthfolio:

- **Architecture mismatch.** Wealthfolio is local-first: one user, one SQLite file on the device ([GitHub](https://github.com/wealthfolio/wealthfolio)). Multi-user cloud with per-tenant isolation would mean rewriting its storage and auth layers.
- **Lots and drill-down are not first-class.** A user review says it tracks cost basis and lots, but its README documents no lot-selection method (FIFO / Specific ID) and no nested classification hierarchy. Both are core to this product.
- **License.** Wealthfolio and Ghostfolio are AGPL-3.0. A modified version offered to users over the network must publish its full source. Acceptable for a hobby project; a constraint if this becomes a product.

MVP scope after the panel review (planned as S0 plus 16 build weeks, see [planning.md](planning.md); including 13 additions from Ghostfolio and Wealthfolio user issues), built around one job: **the weekly portfolio review across all brokers.** First user: the self-directed investor who trades options in several accounts. Included: CSV import for Schwab and IBKR (Fidelity before launch); lots for stocks, ETFs and options, with trade and roll links in the data model; Massive (Polygon) daily prices with Yahoo fallback; a reconciliation screen against broker statements; drill-down allocation with trade markers on the timeline; TWR and money-weighted returns; core risk, relative metrics and concentration; total-return benchmarks (SPY, QQQ, IWM, sector ETFs); an options expiration calendar; a read-only MCP server; demo portfolio and one-command self-host; light and dark themes. USD only. Moved to v1: in-app BYOK AI assistant, strategy scorecard, allocation attribution, sector attribution and risk contribution, Q-Q and lognormal charts, industry-ETF peers. A four-week founder dogfood period gates any outside invites.

The panel reviews and the issue analysis of Ghostfolio and Wealthfolio that shaped this scope are in the original planning document.

## Discovery

**Problem.** Investors with several accounts (taxable brokerage, IRA, 401(k) self-directed brokerage) cannot see in one place where their money sits, how each slice performed, and how allocation drifted over time. Broker sites show one account, flat holdings lists, and few risk statistics.

**Personas**

| Persona | Needs | Default view |
| --- | --- | --- |
| Glance investor | "Am I up? Where is my money?" in 5 seconds | Simple mode: total value, $ and % return, allocation sunburst |
| Active self-directed trader | Lot-level P&L, sector exposure, trade attribution, options | Advanced mode: lots table, risk tab, scatter plots |
| Analyst / power user | Sharpe, Sortino, distributions, volatility models, benchmark comparison | Advanced mode + export |

**Goals**

1. One consolidated view across accounts, switchable to per-account.
2. Return in $ and % at every level: portfolio, account, group, asset, lot.
3. Allocation drill-down from asset class to lot, and allocation history over any date range.
4. Risk and return statistics a quant would trust, explained in plain language for everyone else.

**Non-goals (MVP)**

- Trade execution or order routing.
- Tax filing output (Form 8949). Lots are tracked so this is possible later.
- Budgeting or spending tracking.
- Real-time intraday streaming; end-of-day prices are enough.

**Success metrics**

| Metric | Target |
| --- | --- |
| CSV import to first dashboard | < 3 minutes |
| Portfolio value vs broker statement | Within 0.1% on statement date |
| Lot cost basis vs broker cost basis | Exact match for FIFO accounts |
| Dashboard load (5 accounts, 500 lots, 3 years) | < 1.5 s p95 |

## Competitive analysis

Each tool covers part of the need; none covers lots + drill-down + allocation history + risk statistics in a multi-user web app.

| Capability | [Ghostfolio](https://github.com/ghostfolio/ghostfolio) | [Wealthfolio](https://github.com/wealthfolio/wealthfolio) | [Portfolio Performance](https://help.portfolio-performance.info/en/reference/view/taxonomies/) | [QuantStats](https://pypi.org/project/quantstats) | This product |
| --- | --- | --- | --- | --- | --- |
| Form | Web, self-hosted | Desktop + Docker web | Java desktop | Python library | Multi-user cloud web |
| License | AGPL-3.0 | AGPL-3.0 | EPL | Apache-2.0 | Proprietary or permissive (our choice) |
| Multi-account | Yes | Yes | Yes | n/a | Yes, combined or separate |
| Lot tracking | Not documented | Lots view, short sells and option expiry in v3 (per its issue tracker); configurable lot selection still requested | Yes (FIFO) | n/a | FIFO, LIFO, HIFO, Specific ID, Avg cost |
| Returns | Return on average investment by period | TWR + MWR, benchmark | TTWROR + IRR | Period returns | TWR, MWR (XIRR), simple $/% at every level |
| Nested classification | Sector/country weights via admin API | Thin | Custom taxonomies, GICS 4 levels | n/a | User-defined hierarchy, any depth |
| Allocation over time | Limited | Limited | Yes | n/a | Yes, stacked area + range picker |
| Risk stats | Static risk flags | Basic | Volatility, drawdown | Sharpe, Sortino, VaR, rolling stats, distributions | All of QuantStats + EWMA/GARCH |
| Data sources | Yahoo, CoinGecko | Pluggable | Yahoo, Finnhub, AlphaVantage | Yahoo | Massive first, Yahoo fallback |

**What to borrow**

- Portfolio Performance: the taxonomy model (an asset can belong to several nodes with weights) and its TTWROR method.
- Wealthfolio: the activity types (DRIP, dividend-in-kind) and its addon idea for later plug-ins.
- QuantStats (use the maintained fork [quantstats-lumi](https://github.com/Lumiwealth/quantstats_lumi); the original appears unmaintained): reuse directly as the metrics library.

**Skills you linked.** [volatility-modeling](https://www.skills.sh/joellewis/finance_skills/volatility-modeling) fits the risk tab (EWMA with λ = 0.94 daily). [portfolio-monitoring](https://www.skills.sh/anthropics/financial-services/portfolio-monitoring) is for private-equity portfolio companies vs budget, not holdings — skip. [Stripe financial-insights](https://www.skills.sh/stripe/link-cli/financial-insights) reads Link spending data — not applicable to brokerage positions.

## Functional requirements

MVP = must ship first; v1 = next release; v2 = later.

| ID | Area | Requirement | Priority |
| --- | --- | --- | --- |
| FR-01 | Import | Upload transactions CSV (buy, sell, dividend, interest, fee, deposit, withdrawal, split, transfer, DRIP, option open/close/assign/expire) with column-mapping wizard; templates for Schwab and IBKR (MVP), Fidelity (before launch) | MVP |
| FR-02 | Import | Upload positions CSV as a snapshot; reconcile against lots built from transactions and flag differences | MVP |
| FR-03 | Import | Idempotent re-import: duplicate rows detected by hash, preview before commit, undo an import batch | MVP |
| FR-04 | Accounts | Multiple accounts per user; account types (taxable, IRA, Roth, 401(k)/PCRA, HSA); view combined or per account; user-defined account groups | MVP |
| FR-05 | Lots | Every buy opens a lot; sells close lots by account-level method (FIFO default, LIFO, HIFO, Specific ID, Average cost); a short sale of shares opens a short lot, which the purchase that covers it closes; lot shows open date, qty, cost, holding period (short/long term) | MVP |
| FR-06 | Lots | Corporate actions adjust lots: splits, reverse splits, symbol changes and delistings (MVP, see FR-47); spin-offs (v1) | MVP / v1 |
| FR-07 | Grouping | Group by asset class, sector, industry, account, country, market cap, underlying, custom tag; any grouping nested under another | MVP |
| FR-08 | Drill-down | Click any group to drill to the next level, down to asset and lot; breadcrumb back up; sunburst for the top two levels, icicle/treemap + table below | MVP |
| FR-09 | Returns | $ and % return for every position and group: unrealized, realized, income, account costs, total; TWR and MWR (XIRR) for any date range, both cumulative, plus the yearly XIRR when held for a year or more | MVP |
| FR-10 | Allocation history | Allocation by any grouping over a selectable range, daily / weekly / monthly; trades and deposits marked on the timeline | MVP |
| FR-11 | Compare groups | Line chart of cumulative return for 2–8 selected groups over time, rebased to 100 | MVP |
| FR-12 | Risk | Volatility, Sortino, max drawdown, skew, Sharpe (Advanced), Calmar, beta, alpha, VaR/CVaR; rolling versions in v1 | MVP / v1 |
| FR-13 | Distributions | Return histogram with fitted normal (bell) curve (MVP); lognormal forward-value fit and Q-Q plot (v1) | MVP / v1 |
| FR-14 | Scatter | Risk vs return scatter (bubble size = weight) for assets or groups | MVP |
| FR-15 | Benchmarks | Total-return (dividend-adjusted) SPY, QQQ, IWM and the 11 sector SPDRs (MVP); industry-ETF peers and custom blends (v1) | MVP / v1 |
| FR-16 | Volatility models | EWMA and GARCH(1,1) volatility forecast per asset and portfolio | v1 |
| FR-17 | Modes | Simple mode built around the weekly review (worst drop, return per unit of downside risk) and Advanced mode (all metrics, formulas on hover) | MVP |
| FR-18 | Themes | Light, dark, follow-system | MVP |
| FR-19 | Market data | Daily close prices stored locally; Massive first, Yahoo fallback; manual price override | MVP |
| FR-20 | Brokers | Automated sync: IBKR through its MCP server plus Flex for history (FR-71), Schwab Trader API (v1); Fidelity through an aggregator such as SnapTrade (v2) | v1 / v2 |
| FR-21 | Export | CSV / PDF export of any table or report | v1 |
| FR-22 | Options | Option contracts as securities; long and short lots; expiry, assignment and exercise; mark-quality flag; P&L by contract and underlying (MVP). Greeks, delta-adjusted exposure (v1) | MVP / v1 |
| FR-23 | Targets | Rebalance suggestions (targets and bands themselves are FR-67, v1) | v2 |
| FR-24 | Risk-free rate | Daily 3-month Treasury yield (Massive, FRED fallback); user override | MVP |
| FR-25 | MCP | Remote read-only MCP server (Streamable HTTP, OAuth) exposing the portfolio tool layer; local stdio build | MVP |
| FR-26 | BYOK AI | User adds their own key for Anthropic, OpenAI, Google or an OpenAI-compatible endpoint; encrypted storage; rotate and delete | v1 |
| FR-27 | AI features | Portfolio summary, chat Q&A over tools, insight cards, CSV mapping helper, classification suggestions | v1 |
| FR-28 | Plans | Plan entitlements enforced in the API (v1); Stripe billing when commercial (v2) | v1 / v2 |
| FR-29 | Reconciliation | Per account: our market value, cost basis and realized P&L vs the broker statement, with row-level differences explained | MVP |
| FR-30 | Weekly review | Overview opens with "what changed": value change, top contributor, top detractor, attention items (expiring options, unclassified tickers, import gaps) | MVP |
| FR-31 | Trades | Group option legs into trades; link rolls into chains; P&L, days held and return on risk per trade (model MVP, UI v1) | MVP / v1 |
| FR-32 | Strategy scorecard | Per strategy: trades, win rate, average win vs loss, expectancy, profit factor, max loss; optional link to the Desk scan that produced the trade | v1 |
| FR-33 | Relative metrics | Excess return, tracking error, information ratio, up/down capture vs the chosen benchmark | MVP |
| FR-34 | Concentration | Top-10 weight, largest single-name exposure incl. options notional, effective number of holdings | MVP |
| FR-35 | Allocation attribution | Split each group's weight change into market drift vs the user's decisions | v1 |
| FR-36 | Options risk | Expiration calendar (MVP); beta-weighted delta to SPY, net theta, max loss vs account value (v1) | MVP / v1 |
| FR-37 | Wash sales | Cross-account wash-sale warnings, including IRA and 401(k) purchases | v1 |
| FR-38 | Attribution and risk | Sector attribution (allocation vs selection effect) and each holding's contribution to risk | v1 |
| FR-39 | ETF look-through | Expand the most-held ETFs into underlying exposures after a holdings-data cost check | v1 |
| FR-40 | Onboarding | Demo portfolio before upload; one-command self-host (`docker compose up`) | MVP |
| FR-41 | Engagement | Weekly email digest; mobile read-only view | v1 |
| FR-42 | Scenarios | "SPY −10%" beta shock and historical replays (2020, 2022) | v1 |
| FR-43 | Cash | Account cash as a holding: included in totals, allocation and returns, with a running balance per account | MVP |
| FR-44 | Import | Amount-first import: the broker's amount field is the source of truth; a trade more than $0.01 off qty × price and fees waits for the user's review | MVP |
| FR-45 | Data health | Data-health page: stale prices, missing marks or rates, unclassified tickers, failed syncs, each with a fix action; missing data never crashes a page | MVP |
| FR-46 | Market data | Market calendar in price sync: weekends, holidays, early closes | MVP |
| FR-47 | Corporate actions | Delisted and renamed securities: history kept, new activity still allowed, final value handled | MVP |
| FR-48 | Settings | Display settings: date and number formats, first day of week, digest day | MVP |
| FR-49 | Returns | Headline return selector on the dashboard: TWR, money-weighted (the rate for the period, not the yearly one) or simple | MVP |
| FR-50 | Returns | Monthly returns by calendar year, shown in Simple mode | MVP |
| FR-51 | Charts | Buy and sell markers on each asset's price chart | MVP |
| FR-52 | Import | Row fixes made in the app survive re-import (overrides keyed to the row hash) | MVP |
| FR-53 | Self-hosting | Multi-arch images (amd64, arm64), Docker secrets, migration tests, backup and restore, full export (CSV + JSON), doctor diagnostics command | MVP |
| FR-54 | Securities | Manual securities with manual prices (unlisted, private holdings) | v1 |
| FR-55 | Trust | Public security page, vulnerability reporting address, read-only guarantee for the app and the MCP server | MVP (launch) |
| FR-56 | Identifiers | Track CUSIP and ISIN alongside ticker, FIGI and OCC symbol; empty placeholders when unknown; check-digit validation; ISIN ↔ CUSIP derivation for US/Canada; identifier-first import matching; identifier history across ticker changes; lookup by any identifier in API and MCP | MVP |
| FR-67 | Targets and bands | Optional target, minimum and maximum per asset class, sector, industry or single name; versioned with effective dates; current table plus band-over-time chart and small multiples; time in band and breach history; breaches as attention items, no trade advice | v1 |
| FR-71 | Broker MCP | Connect IBKR through its official MCP server: OAuth sign-in, read-only tool allowlist, daily positions, balances, margin and new trades, broker-reported performance as a reconciliation check; Flex for history and cash events; one connector interface so other brokers' MCP servers can be added | MVP (Should), else first v1 item |

**Non-functional**

- Multi-tenant: every row carries `user_id`; PostgreSQL row-level security enforces isolation.
- Security: OAuth/OIDC login, MFA, encryption at rest, broker/API secrets in a secrets manager, audit log of imports and edits.
- Currency: USD only in MVP; every money column keeps a currency code for later. Accuracy: money stored as `NUMERIC(20,6)`, never floats; prices as `NUMERIC(20,8)`.
- Accessibility: WCAG 2.1 AA, every chart has a data-table view, colour-blind-safe palettes in both themes.

## Pricing and packaging

**Proposal: a useful free tier for one investor, and paid tiers for automation, depth and AI access from outside the app.** BYOK AI is on every tier because the user pays the model provider directly, so it costs us nothing to run. Prices are hypotheses to test, not decisions.

| Feature | Free | Plus | Pro |
| --- | --- | --- | --- |
| Price to test | $0 | $8–12 / month | $20–30 / month |
| Accounts | 2 | 10 | Unlimited |
| Price history shown | 2 years | Full | Full |
| CSV import (Schwab, Fidelity, IBKR) | Yes | Yes | Yes |
| Automated broker sync (Schwab API, IBKR Flex) | — | Yes | Yes |
| Drill-down allocation, $ and % returns, lots | Yes | Yes | Yes |
| Allocation history | 1-year range | Any range | Any range |
| Risk stats | Volatility, Sharpe, drawdown | All MVP risk stats | + EWMA/GARCH, correlation, rolling stats |
| Distributions (bell, lognormal, Q-Q) | — | Yes | Yes |
| Options | Positions and P&L | + strategy grouping | + Greeks, delta-adjusted exposure |
| Benchmarks | SPY, QQQ, IWM | + sector and industry ETFs | + custom blends |
| MCP access | — | Read-only, standard rate limit | Read-only, higher rate limit |
| BYOK AI assistant | Yes | Yes | Yes |
| Export | CSV | CSV + PDF | + scheduled email reports |
| Reconciliation vs broker statements | Yes | Yes | Yes |
| Strategy scorecard and trade-level P&L | — | Yes | Yes |
| Allocation drift vs decisions | — | Yes | Yes |
| Sector attribution, risk contribution, scenarios, ETF look-through | — | — | Yes |

**Cost floor.** For the personal phase, data costs are one Massive Stocks Starter plan ($29/month) plus an Options plan. Before charging anyone, confirm the Massive tier that allows showing data to other users; that price sets the minimum paid-tier price and how many paying users are needed to break even.

**Mechanics.** Plan entitlements stored per user and checked in the API (not just hidden in the UI); Stripe Billing for subscriptions; 14-day Pro trial; tier limits enforced on account count, date range and MCP rate.
