# Plan: when XIRR can't be shown as is (#172)

> Status (2026-12-24): approved by the maintainer, all five decisions as picked. Revised the same day after a review: seven fixes, and decision 5 is new.
> Drafted by two project managers, a portfolio manager, a developer and an accountant; merged and the main figures recomputed by the lead.

## Amendment, decided by the maintainer on 2026-12-24 (replaces the rules below where they differ)

`/code-review` found that the rule breaks when a holding is sold and bought again: +50%, a gap of 305 days, then −10% showed 122.98% for a gain of 40 on 100. An accountant, a portfolio manager and a quant reviewed it independently. All three: stop the clock on days with nothing held. The maintainer chose the portfolio manager's and quant's version:

- `xirr_period`: solved on the stopped clock (51.55% in the example). `xirr_annualized`: the ordinary calendar XIRR. They convert into each other only without a gap.
- Each rate is tested on its own for exactly one answer and for a sign that agrees with the $ return. The capital share uses the stopped clock.
- Known limit: a tiny remainder keeps the clock running.

The final wording is in `docs/analytics-methodology.md`.

## Rules

Contract (`PerformanceSummary`), all nullable:

| Field | Meaning |
| --- | --- |
| `xirr_period` (new, `RatioStr`) | Money-weighted return for the period, cumulative like `twr` |
| `xirr_annualized` (kept) | The same return as a yearly rate; null when held under 365 days |
| `xirr_days` (new, `int`) | Days held: the day count that links the two |

- **Days held, D** = calendar days in the period whose previous close had a non-zero position (a weekend day uses Friday's close). Gaps don't count. Counting `valuation_daily` rows is wrong: it has trading days only, about 21 for a 30-day holding.
- **Capital share** = average ÷ highest capital at work over the days held. Capital at work on a day = the opening value plus all flows before that day, each discounted to the start at r. Growth cancels out, so a holding without flows is always 100%.
- r solves the methodology's equation, actual/365, flows on their own dates, opening value at the close before `period_start`. `xirr_period = (1+r)^(D/365) − 1`. At D = 365 both rates are equal, so nothing jumps.
- Dollar return is always shown. TWR is never put in place of a missing XIRR.

First match wins, the same at every level:

| # | Case | `xirr_period` | `xirr_annualized` | Flag on each null rate |
| --- | --- | --- | --- | --- |
| 1 | A price is missing for the opening or closing value, for a flow, or on a day in between when the node has a short position or negative cash (row 2 can't be checked) | null | null | `price_missing` |
| 2 | Value below zero at any close, opening included | null | null | `denominator_not_positive` (as TWR) |
| 3 | D = 0: nothing held, bought and sold the same day, or bought on the last day | null | null | `xirr_unavailable` |
| 4 | Total loss: the opening value or money in is above 0, it ends at 0 and no money ever came out | −1 | −1 if D ≥ 365, else null | `period_under_one_year` when null |
| 5 | Not exactly one r above −100%, including a holding worth 0 throughout, which any r fits | null | null | `xirr_unavailable` |
| 6 | One r, capital share below one third | null | value if D ≥ 365, else null | `xirr_unavailable` on the period rate; `period_under_one_year` on the yearly rate when null |
| 7 | One r, D < 365 | value | null | `period_under_one_year` |
| 8 | One r, D ≥ 365 | value | value | none |

A rate too large for `RatioStr` is null with `xirr_unavailable`, that field only. A missing price on a day in between is ignored when everything held is long, because the value can't be below zero. A short leg inside a positive account doesn't trigger row 2. `period_under_one_year` is a new flag code: it explains a gap and is not a data problem, so #73 should not list it as one.

## Why days held

| Case | First to last flow | Days held | TWR |
| --- | --- | --- | --- |
| Held 30 days, +10% | 10% | 10% | 10% |
| Held twice for 30 days, +10% each, 305 days apart | 218.87% | 21% | 21% |
| Sold for 109 on day 60, last 1 of dividend on day 90 | 15.30% | 9.95% | null under today's rule; open in #71 |

The issue's own formula uses the whole selected range, which is wrong in all three.

## Why a capital share cutoff

Days held fixes complete gaps, not a holding that shrinks or grows a lot: the rate earned on most of the money is compounded over days when little was invested. Every row but the last two gains or loses 10% in 30 days; "sell" means on day 30, with the rest flat to day 330.

| Case | Capital share | `xirr_period` without a cutoff |
| --- | --- | --- |
| +10%, sell 99% | 9% | 167.30% |
| −10%, sell 99% | 11% | −63.13% |
| +10%, sell 90% | 15% | 79.51% |
| 100 flat for 300 days, then 900 added and +10% | 22% | 60.46% |
| +10%, sell 75% | 27% | 38.24% |
| +10%, sell half | 51% | 19.83% |
| 100 a month from zero, +10% a year, 11 months or 5 years | 55% | 9.00%, 60.00% |
| 100 a month from zero, −40% a year, 5 years | 32% | −91.95% |

The yearly rate stays when D ≥ 365: it is the ordinary XIRR, and only compounding it over the days held misleads. Below the cutoff the page still has the dollar return and TWR.

## Other examples

- Opening 100, withdraw 230 after a year, deposit 132 after two and end at 0: 10% and 20% both fit, so row 5. With 150 instead of 132 and a withdrawal of 200: none fits, row 5.
- The issue's version ends *at* −132 instead of depositing 132, so its value is below zero: row 2.
- A stock already worth 0 at the start and still 0 at the end: nothing was lost in the period, so row 5, not −100%.
- Short 600, covered at 400 a year later: −33.33% on a gain of 200, so row 2.
- Demo (D = 334): all 9.95% a year → 9.07%; taxable 12.79% → 11.64%; Roth 5.23% → 4.77%, equal to its TWR because it has no deposits.

## Changes (one PR, about 150 lines plus generated files, no migration)

- `api/schemas/performance.py`, `common.py`: fields, descriptions, flag code. `make openapi`.
- `fixtures/demo/build.py`: both rates and the days; `price_stale` moves to `xirr_period`; responses rebuilt; README figures. `server.py` unchanged.
- `docs/analytics-methodology.md`: the rules, the table, the capital share and its cutoff, and where the XIRR clock starts. FR-09 and FR-49 in the PRD; `docs/ux.md`: tile label "Money-weighted return", yearly rate as a second line, and descriptive texts for a missing rate.

Tests first, in `tests/golden/test_demo_fixture.py`: opening value and deposits grown at `xirr_period` over `xirr_days` give the closing value; Roth period rate equals its TWR; annualized null with the new flag; stale flags on `xirr_period`; the flag codes named in the methodology exist in the contract.

## Left to other issues

- **#71:** the engine and golden cases for every row above, both sides of the cutoff, a missing price in between (long and short) and a holding worth 0 throughout. Comment with the developer's findings: pyxirr returned 10% or 20% for the two-answer case depending on its starting guess, with no warning, so the engine must check for a single answer itself; the prototype and its limits; the sign of the rate must match the dollar return; `testing.md` (1e-8) and ADR-0010 (relative tolerance) disagree.
- **#74:** building the tile. The demo has no period of a year or more, so its yearly line needs a component test.
- **#104:** its money-weighted option uses `xirr_period`.
- Left out: a rate for net short positions, separate flags for none and several answers.

## For the maintainer

1. Hide the yearly rate under a year (null), rather than send it flagged. All five: hide.
2. Total loss shows −100%. Pick: yes.
3. `twr_annualized` as well? The portfolio manager wants it; pick: not here, because both main figures are cumulative.
4. "The #71 golden files cover each case" can't be met before the engine exists. Pick: move that item to #71, as for #144, so the PR can close #172.
5. The capital share cutoff (new). Decided: one third, and a share of exactly one third is shown. It hides the 38% to 167% cases above and keeps regular savers, except after years of heavy losses. One quarter lets the 38% case through; one half hides more savers who lost money (42% after 5 years at −20% a year). Still shown at one third: 19.83% for a 10% gain with half sold.

## Not verified

Schwab's and Fidelity's display rules. GIPS 2020 2.A.12 (no annualizing under a year) was read by three authors; it binds firms that claim compliance, not this app. Days held, the capital share and the total-loss rule are our own choices, not cited conventions. The developer's pyxirr runs were not repeated by the lead.
