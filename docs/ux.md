# UX design

> Moved from the planning doc on 2026-11-21. This file is now the source of truth; change it in the same PR as the code.

## UX design

**Principle: answer "where is my money and how is it doing?" in one glance, then let the user click into any slice for more.** Every page shares one filter bar and one drill-down position, so clicking "Technology" on the sunburst re-scopes every chart on the page.

**Navigation:** Overview · Holdings · Allocation · Performance · Risk · Transactions · Imports · Settings. Reconciliation and Options become pages inside one of these areas when their stories arrive.

**Overview = the weekly review.** It opens with three plain sentences (value change, top contributor, top detractor), then attention items: options expiring within 14 days, unclassified tickers, reconciliation differences, import gaps. This header is built from rules, so it works without AI; v1 lets the BYOK assistant rewrite it.

**First run.** A demo portfolio (two accounts, stocks, ETFs and a few option spreads) is loaded before any upload, so every screen shows real-looking data. A Reconciliation page per account compares our value, cost basis and realized P&L with the broker statement and explains each difference.

**Global filter bar:** account picker (all, a group, or one account) · date range (1M, 3M, YTD, 1Y, 3Y, Max, custom) · group-by path builder (drag dimensions: Asset class › Sector › Industry › Asset › Lot) · benchmark · Simple / Advanced toggle · theme. The date range defaults to 1Y and is kept in the page address, so links, reloads and Back respect it.

**Drill-down behaviour**

1. Click a segment (sunburst, treemap, table row) → that node becomes the scope; a breadcrumb shows the path (All › Equity › Technology › Semiconductors).
2. All panels refresh for the node: KPIs, performance line, allocation history of its children, risk stats.
3. At asset level the table expands to lots: open date, qty, cost, value, $ and % return, short/long term.
4. "Group next by…" menu on any node changes the next dimension without leaving the page (e.g. Technology › by Account).

**Chart catalog**

| Chart | Question it answers | Page | Mode |
| --- | --- | --- | --- |
| KPI tiles: value, day change, $ and % return, TWR, money-weighted return | How am I doing? | Overview | Simple |
| Sunburst for the top two levels, then icicle or treemap + table | Where is my money, level by level? | Overview, Allocation | Simple |
| Treemap, size = value, colour = return | Which slices drive gains and losses? | Allocation | Simple |
| 100% stacked area over time | How has my mix shifted over the range? | Allocation | Simple |
| Start vs end weight bars (diverging) | Which groups gained or lost weight? | Allocation | Simple |
| Sankey of reallocation between periods | When did money move from one asset class to another? | Allocation | Advanced (v1) |
| Value line + net contributions line | Is growth from markets or from deposits? | Performance | Simple |
| Cumulative return lines, rebased to 100 | How did groups compare over time vs benchmark? | Performance | Simple |
| Contribution-to-return bars | Which groups added or subtracted the most? | Performance | Simple |
| Monthly returns heatmap | Which months were good or bad? | Performance | Advanced |
| Underwater (drawdown) chart | How deep and long were the declines? | Risk | Simple |
| Histogram + normal curve (bell graph) | Are my returns normal or fat-tailed? | Risk | Advanced |
| Lognormal forward-value density | Where might the portfolio be in a year? | Risk | Advanced |
| Q-Q plot | How far do tails depart from normal? | Risk | Advanced |
| Risk vs return scatter, bubble = weight | Which holdings pay for their risk? | Risk | Simple |
| Rolling Sharpe, Sortino, volatility lines | Is risk-adjusted return improving? | Risk | Advanced |
| EWMA / GARCH volatility forecast vs realized | Is volatility rising? | Risk | Advanced (v1) |
| Correlation heatmap of groups | Am I really diversified? | Risk | Advanced (v1) |

**Added after the panel review**

| Chart | Question it answers | Page | Mode |
| --- | --- | --- | --- |
| Reconciliation table with difference flags | Do my numbers match the broker? | Reconciliation | Simple |
| Trade markers on the allocation timeline | When did I move money, and from where to where? | Allocation | Simple |
| Options expiration calendar | What expires this week and month? | Overview, Options | Simple |
| Concentration panel (top-10, largest exposure, effective holdings) | Am I too concentrated? | Risk | Simple |
| Excess return vs benchmark with tracking error | Am I beating the benchmark, and how consistently? | Performance | Advanced |
| Strategy scorecard bars (win rate, expectancy) | Which strategies actually work for me? | Options | Simple (v1) |
| Drift vs decisions waterfall per group | Did the mix change because of markets or because of me? | Allocation | Simple (v1) |
| Allocation vs selection bars by sector | Was I right on sectors or on stock picks? | Performance | Advanced (v1) |
| Weight vs risk contribution bars | Which holdings carry my risk? | Risk | Advanced (v1) |

### Allocation targets and bands over time (FR-67, v1)

**Targets are optional guardrails, and the value is in seeing actual weight move against its band over time, not in a single snapshot.** Each target has four numbers (target, minimum, maximum, current), like the advisory portal, but targets are versioned with effective dates and charted as history.

- **Levels:** asset class (the seven under Themes), sector, industry, and single name; each level drills into the next (asset class › sector › industry › holding).
- **Simple setup:** most users start with ceilings only ("no sector above 30%", "no single stock above 10%", "options notional below 50% of equity"); full target + min + max is optional.
- **Versioned targets:** changing a target creates a new version from a date, so the chart shows when the goal moved and how the portfolio followed.
- **Views:** a current table (target, min, max, current, gap) and, for any row, the band-over-time chart below; small multiples compare all sectors or all industries at once.
- **Metrics:** time in band (% of days or month-ends), number and length of breaches, current gap to target in $ and %.
- **Signals, not advice:** breaches appear as attention items in the weekly review and the digest. No buy or sell suggestions.

The chart shows actual weight as a line over month-ends, with the target as a stepped line and the min–max band shaded behind it; the band steps when a target version changes, and month-ends outside the band are marked.

**Simple vs Advanced.** Simple mode is laid out as the weekly review and shows plain-language labels ("Worst drop from a high", "Return per unit of downside risk" from Sortino) and at most four numbers per panel, each with an ⓘ explanation. Advanced mode shows every metric, formulas on hover, return frequency (daily, weekly, monthly), raw tables and export.

**Money-weighted return tile.** The label is "Money-weighted return", not XIRR. The main figure is the return for the period. When some days had nothing held, it adds "held 60 of 365 days". "XIRR: x% a year" is a second line, only when the API gives a yearly rate; its explanation says that it counts calendar days, including any with nothing held between a sale and a later purchase. Fewer days held than the period doesn't by itself mean there was such a gap: the holding may only have been bought or sold partway. The API can give a yearly rate without a rate for the period; the yearly line then stays, below the text for the missing figure. A missing figure says why, in these words:

| Flag | Text |
| --- | --- |
| `period_under_one_year` | No second line, and no warning: nothing is wrong with the data |
| `price_missing` | "A price is missing, so this can't be calculated" |
| `denominator_not_positive` | "Not available because the value was below zero on at least one day in this period, such as for a short position" |
| `xirr_unavailable` | "Not available for this period. See the $ return" (the flag has several causes, so the text names none) |

**Themes.** Design tokens as CSS variables; registered ECharts light and dark themes; "follow system" default via `prefers-color-scheme`. One colour per asset class, fixed across every chart, from a colour-blind-safe palette validated in both themes. The seven classes are equity, fixed income, commodity, crypto, options, cash and other; an ETF or fund takes the class of what it holds. Every chart offers a "view as table" toggle.

**Empty, loading and error states.** Pages and panels share one component for each. An empty state says what to do next, an error offers a retry and never shows technical details, and a page that crashes keeps the menu and filter bar working.

**Signing in.** Someone who isn't signed in sees only the sign-in page, at any address: no menu, no filter bar and no page. It has one button per sign-in provider (for Google, Google's own button, unchanged) and says when a session ends. When no provider is configured it says "Sign-in isn't set up". After a failed sign-in it says what happened and what to do, in a message of its own for each reason; the text in the address is never shown. If an older session is still there, it also says "You're still signed in" and links to Overview. Signing in opens the page and date range that the person wanted, once. After signing out, the next sign-in opens Overview. When the API can't be reached, or doesn't answer within 10 seconds, the app says that and offers a retry: an outage never looks like being signed out.

**2-Step Verification.** When the sign-in provider didn't report a second step, a banner above every page of the app says so and suggests turning one on. For Google it links to Google's 2-Step Verification settings, in a new tab; for a provider without a known address it has no link. It never says that the second step is off, because the app doesn't know. "Hide for 30 days" saves only the date, in that browser, so someone else who signs in there doesn't see the banner either until the 30 days are over.

**When a session ends.** After an hour without use, and after 12 hours in any case, the figures disappear and the page says "Your portfolio is hidden, because your session may have ended", with Continue. It never checks by itself, because that would keep a forgotten tab signed in. If someone signs out in one tab, or another person signs in, the other tabs follow at once. If the session has ended for another reason, the sign-in page appears as soon as someone uses the tab or shows it again.

**Signing out.** The top bar has a Sign out button on every page. The figures disappear when it is pressed, before the server answers. If the sign-out can't be confirmed, the page says "You may still be signed in", keeps the figures hidden, and offers Try again and "Back to the app". Signing out ends our session, not the one at Google: on a shared computer, the next person could still choose the same Google account.
