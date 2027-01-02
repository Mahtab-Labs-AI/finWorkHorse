# ADR-0010: Decimal and float boundary, numeric precision and FIFO golden files

- Status: accepted
- Date: 2026-11-28 (revised the same day after panel review; 2026-12-24: oversell proceeds rule, F11 to F13)

## Context

ADR-0004 says money is `Decimal` and that analytics "convert to float only for statistics such as volatility, never for stored values". It does not say which modules may use float, how values cross back, how CI enforces it, how stored results are recomputed when a rule changes, or what precision FX rates need. The analytics stack (pandas, NumPy, pyxirr, quantstats-lumi, scipy, arch) works only in float64, and the lot engine (#59, FR-05) starts in S2 on Dec 21, 2026. Gate M1 requires cost basis to match the broker, so the boundary and the rounding rules must be fixed before the first lot code lands.

This ADR refines ADR-0004 and ADR-0009 rule 5. It keeps their storage types and adds an FX rate type. A review panel (project manager, production manager, two senior developers) and two financial accountants reviewed the first draft on Nov 27–28, 2026; this version applies their blocking and major findings.

## Decision

### 1. Zones (default deny)

Money, prices, quantities and anything summed into them stay `Decimal` end to end. **Float64 is allowed only in these modules:**

| Float zone | Why |
| --- | --- |
| `analytics/numeric.py` | The only Decimal-to-float and float-to-Ratio doors |
| `analytics/returns/xirr.py` | `pyxirr` solves iteratively in float; output is a rate |
| `analytics/risk/` | Risk, relative, concentration and distribution statistics (FR-12, FR-13) on the TWR daily return series |

**Everything else is a money zone,** including `api/`, `workers/`, `tools/`, `mcp/`, the grouping engine that splits market value by classification weight, valuation, cash, dollar returns, TWR, lots and reconciliation. In money zones:

- SQL never applies `ln`, `exp`, `power`, `percentile_cont` or a `::float` / `CAST(... AS double precision)` to money, prices or quantities; these return `double precision`.
- Money in `jsonb` is stored as a JSON string, never a JSON number.
- The web app shows API strings in tables and tooltips; a JS `number` is allowed only as a chart coordinate.

### 2. Numeric types

| Value | PostgreSQL | Python | Reason |
| --- | --- | --- | --- |
| Money: trade amounts, fees, dividends, balances, total cost basis | `NUMERIC(20,6)` | `Money` | 14 integer digits; scale 6 exceeds every ISO 4217 minor unit (max 4) |
| Quantity: shares, fractional shares, option contracts | `NUMERIC(20,8)` | `Qty` | Contracts stored as contracts with a separate multiplier, never as 100x shares |
| Price, including sub-penny and option premium | `NUMERIC(20,8)` | `Price` | Covers 4-place sub-penny quotes |
| FX rate | `NUMERIC(24,12)` | `FxRate` | 12 integer digits for high-unit currencies (COP or VND per USD); 12 places keep significant digits on inverse quotes |
| Ratios: returns, risk statistics | `NUMERIC(20,10)` | `Ratio` | Persisted ratios only |
| Per-unit cost basis | not stored | derived | Total cost / qty repeats (1000 / 3); total cost is the source of truth |

`NUMERIC(19,8)` was considered and rejected for both money and rates. For money it leaves 11 integer digits: at an assumed rate of about 4,000 COP per USD that overflows near USD 25M held in pesos, sooner for summed totals. For rates, 8 places keep only 5 significant digits on a USD-per-COP quote (about 0.00024), which can be about USD 50 off on 10 billion pesos.

FX tables arrive in v2 (USD-only MVP), but the type is fixed now so v2 needs no migration of money columns. Money scale stays 6 for every currency; a `currencies` table holds each currency's ISO 4217 minor unit (for example COP 2, USD 2, JPY 0, CLP 0, KWD 3, CLF 4) for display and reconciliation.

### 3. Modules and types

- **`analytics/money.py`** (standard library only; every money zone imports it): `Money`, `Price`, `Qty`, `FxRate` as `NewType` over `Decimal`; `Ratio`; quantize helpers; the allocation helper of section 5; `install_context()`.
- **`analytics/numeric.py`** (imports NumPy; only float zones import it): `to_float_array`, `to_float`, `ratio_from_float(x, places=10)`.
- **`Ratio` is a frozen wrapper class around `Decimal`, not a `Decimal` subclass.** It supports arithmetic only with other `Ratio` values and exposes `apply(amount) -> Decimal` for an explicit, descriptive money x ratio. `Money + Ratio` is then a mypy error and a runtime `TypeError`. `NewType` alone does not stop `Money + Ratio` (the sum type-checks as plain `Decimal`); it only catches a wrong type at a function boundary.
- **Pinned context.** `install_context()` sets `decimal.DefaultContext` and the current context to precision 28, `ROUND_HALF_EVEN`, with the `FloatOperation`, `InvalidOperation` and `DivisionByZero` traps on. It runs at API startup, ARQ worker startup and test-session start, so threads from `ThreadPoolExecutor` and `run_in_executor` inherit it. Float-zone tests opt out through a fixture.

### 4. Rules at the boundary

1. **One door out.** Decimal to float happens only in `analytics/numeric.py`.
2. **One door back.** Float results re-enter only through `ratio_from_float`, which returns a quantized `Ratio`.
3. **Floats never become money.** A float-zone result never flows into a stored or reconciled amount. A descriptive dollar figure (for example VaR in dollars) is `ratio.apply(market_value)`, labelled descriptive, and never persisted as a balance.
4. **No Decimal from a float.** Use `Decimal("0.1")`, never `Decimal(0.1)` or `Decimal.from_float`. With the trap on, `Decimal(float)` and ordering comparisons (`<`, `max`) raise, but `==`, `!=`, `in`, dictionary lookups, `float(Decimal)` and `math.*` calls pass silently, so the float scan covers those.
5. **Known float leaks are banned in money zones:** `pandas.read_sql` and `DataFrame.from_records` without `coerce_float=False`; pandas reductions over Decimal columns (`.mean()`, `.std()` return `float64`); `json.loads` without `parse_float=Decimal`; raw SQL results not mapped through `Numeric(asdecimal=True)`; `/` between two ints.
6. **Non-finite results are data gaps.** NaN or infinity (for example an XIRR that does not converge) returns `None` plus a data flag, never a 500 (FR-45).
7. **API types.** A shared Pydantic type `MoneyStr` (and `RatioStr`, `FxRateStr`) accepts only JSON strings, rejects JSON numbers, and publishes JSON schema type `string`, on request and response models alike.

### 5. Rounding and allocation

| Stage | Rule |
| --- | --- |
| Per transaction | The broker's `amount` and `fees` are the source of truth, stored as given; never rebuilt from qty x price. Buy fees are part of the lot's `cost_total`; a sell's proceeds are the broker's net amount after fees. A bond's accrued interest is in neither ([ADR-0013](0013-bond-transactions.md)) |
| Storage | `ROUND_HALF_EVEN` when quantizing: money 6 places, prices and quantities 8, FX rates 12, ratios 10. Intermediate math keeps full precision |
| Lot cost on a close | A partial close takes `cost_total x q / qty_open`. The close that empties the lot takes `cost_total` minus the sum of earlier closure costs. Splitting from the original cost, not the remaining cost, keeps every result independent of the order of earlier partial sells, except where the cap below applies |
| Cost cap | A partial close never takes more than the cost the lot has left, so closed cost plus remaining cost is always `cost_total` and neither is ever negative. Without the cap, shares that round up can add up to more than the lot cost: 3 shares for 2.00, sold 1, 1 and 0.99999999, would leave -0.000001 (*added in #59*) |
| Proceeds across lots | A sell's net proceeds are split by quantity across the lots it closes; the last lot matched takes the remainder |
| Proceeds on an oversell | The matched lots together get net proceeds x matched qty / sold qty, rounded to storage scale. Each lot except the last gets net proceeds x its qty / sold qty, computed from the full net proceeds, not from the rounded matched share; the last lot matched takes the matched share minus the other lots. The unmatched share is not booked as proceeds or P&L; the "insufficient lots" flag keeps it with the unmatched quantity (*added in #59*) |
| Proceeds cap | No lot takes more than what is left of the matched share, for the same reason as the cost cap: 2.00 over lots of 1, 1, 0.99999999 and 0.00000001 shares would give the last one -0.000001 (*added in #59*) |
| Split | Each open lot gets the broker's quantity after the split x its shares / the broker's quantity before, and the newest lot takes the remainder. Cost and opening date don't change. The shares already sold of an open lot are scaled the same way, and its new `qty_open` is the sum of both. Closures keep the quantity of the broker's sale, so after a split they can differ from `qty_open` minus `qty_remaining` (*added in #247*) |
| Broker matching (gate M1) | Round each closure line to the currency's minor unit, then compare with the broker statement or 1099-B within one minor unit per line. Differences beyond that carry a reason code (for example wash-sale basis adjustment, which is out of scope for MVP lots) |
| Broker matching of holdings | A positions file has one total per holding, so an allowance per line could hide a real error of several cents. The open lots are added up, rounded half-up to the minor unit and compared within one minor unit. A larger difference is explained by rounding only if rounding the cost of each earlier closure half-up leaves exactly the broker's cost (*added in #207*) |
| Display | `ROUND_HALF_UP` to the currency's minor unit from `currencies`, never a fixed 2 |
| Analytics totals | Sum unrounded stored values |

Checked on Nov 28, 2026 against an anonymized Schwab transactions export (76 rows, not committed): Schwab rounds trade amounts half-up. Two half-cent cases tell the methods apart (4193.985 shown as 4193.99, 8500.485 as 8500.49; half-even would give .98 and .48), and all 49 buys and sells equal qty x price rounded half-up, plus fees on buys and minus fees on sells. *Checked again in #181* on a longer export: 999 of 1,001 trades match exactly and two differ by one cent. The importer checks every trade against that identity (#52): one more than a cent off waits for review. Even so, the broker's `amount` stays the source of truth. Fidelity and IBKR are still to be checked.

### 6. Lot ordering, oversells and missing history

- **Order within a trade date:** broker execution time when the file has one, else `transactions.seq`. The Schwab export has a date only, no execution time, so Schwab always uses `seq`. `seq` is assigned at import in chronological order for that broker's file layout (Schwab exports are newest first, so they are reversed). A re-import that adds nothing to a day keeps it. A day that gets new rows is numbered again: splits first, then by posted date, then as in the file. A saved row that the file doesn't have stays behind the row that it came after. Otherwise, importing an older file second could put two trades of one day in the wrong order (*changed in #297*).
- Execution times order a trade date only if every buy and sell of that date has one. If any lacks one, `seq` orders the whole date, because a trade without a time can't be placed among the others. Equal times fall back to `seq` (*added in #196*).
- **Options are put in order apart from shares, by the same rule.** Otherwise one option without a time could change the order of the shares. An expiry comes after all trades of its date (*added in #290*).
- A split comes before every other row of its trade date, because it takes effect before the market opens (*added in #181*).
- **A split must fit.** The open lots of its security must add up to the broker's quantity before the split, to 8 decimals. If they don't, or if a lot would be left without shares, the split is flagged `needs_review` and the security gets no lots, closures or other flags: missing purchases can also have made FIFO close the wrong lots before. No ratio is ever worked out from our own quantity, because missing history can make a wrong ratio look normal (*added in #247*).
- **After a ticker change** that the user confirmed, a row dated before the first day under the new ticker counts as the new ticker. Later rows of the old ticker don't, because another company can take it over. The lots keep their opening date and cost. If the new ticker was traded before that day, or two tickers would become one, the change doesn't fit: such a row is flagged `ticker_change`, and the ticker that it counts as today gets no lots. This is checked for every ticker of a chain (*added in #263*).
- **A split or another corporate action under the old ticker,** from that first day on, may still be about the shares that moved. It belongs to another company only if the shares under the old ticker at that time fit: exactly the broker's number before a split, or for another action any shares, and at least as many as it takes away. If they don't, the action is flagged `ticker_change` and the new ticker gets no lots. If the old ticker was given up more than once, this goes for each new ticker. It holds for every row that isn't a buy, a sale (short ones included) or plain cash, and for the stock of an assigned or exercised option (*added in #263*). There are three exceptions (*added in #269*):
  - **A transfer in** counts as a purchase. A reinvested dividend doesn't: without shares under the old ticker, those that moved may have paid it.
  - **An assigned or exercised option** belongs to the old ticker only if its shares were bought or sold under it on the same day, whatever else is held there. An assigned put and an exercised call buy, and need no shares there. The other two sell. Otherwise the new ticker's shares could lack the option's premium. Known limits until options have lots (#62): another trade on that day can hide this, also that of a second option, the quantities aren't compared, and shares booked a day later withhold the new ticker without need.
  - **A row that the user confirmed to be about another company** (`ticker_change_rows`, [ADR-0015](0015-ticker-changes.md)). This counts for one change and one row.
- **Cash in lieu** is a sale of the fraction, on the date of the cash. It closes the oldest lot and has that lot's holding period (*added in #247*).
- A sell matches only lots opened before it in that order, never a buy later the same day.
- **Oversell:** close the quantity available, book only its share of the proceeds (section 5), record the unmatched quantity and its share of the net proceeds in `lot_flags` (`insufficient_lots`; *changed in #195*, from `data_health_issues`, which has no columns for them), and continue the rebuild; never create a negative stock lot and never stop the whole account.
- **History before the import window:** opening lots are seeded from the positions snapshot (`basis_status = seeded_from_snapshot`, FR-02) so sells of older shares have lots to match.

### 7. Holding period

Long term means held more than one year, counted from the day after the trade date: a sale is long term from one year after that day. If that day is Feb 29, the next year has none, so long term starts on Mar 1. A lot bought Feb 29, 2024 is counted from Mar 1, 2024: a sale on Feb 28, 2025 is short term and a sale on Mar 1 is long term. A lot bought Feb 28, 2023 is also counted from Mar 1, so a sale on Feb 29, 2024 is short term. *Corrected in #59:* the rule used the anniversary of the trade date, which made that last sale long term; [Rev. Rul. 66-7](https://www.bradfordtaxinstitute.com/Endnotes/Rev_Rul_66-7.pdf) counts an asset bought on the last day of a month from the first of the next. This follows the IRS "more than one year" rule as we read it; it is descriptive, not tax advice.

### 8. Recomputing stored results

Lots, closures and valuations are derived data and are rebuilt when the rules change.

- `lots`, `lot_closures`, `lot_flags`, `valuation_daily` and any persisted ratio carry `calc_version`. The code constant `CALC_VERSION` is bumped by any change to rounding, allocation, ordering or lot rules, and by any golden-file change that changes semantics.
- A version bump enqueues one rebuild job per account (ARQ job id per account, so jobs coalesce). The job is idempotent: it writes new rows and swaps them in one transaction. A lot that still exists is updated in place, because other tables point at it (*changed in #185*).
- Realized P&L differences per closure between versions are written to `audit_log`, and the user sees a "recalculated" flag with the date. Any difference in the stored value counts. It is logged before an import or undo changes the transactions, and older code never replaces rows of a newer version (*added in #202*, [data-model.md](../data-model.md#audit-log)).
- Re-imports and back-dated edits mark the account dirty from the earliest affected trade date; the rebuild runs from that date forward. While dirty, the UI shows "recomputing". A failed rebuild marks the values stale, never leaves them looking current.

### 9. Performance

Valuation and TWR run as Python loops over Decimal, a risk to the < 1.5 s p95 dashboard target (5 accounts, 500 lots, 3 years). Daily market value, flows and sub-period returns are precomputed per account and per security by the rebuild job; a request only chains precomputed values for the node and range asked. The benchmark runs in S3 on synthetic data, not in S4, with a nightly pytest-benchmark threshold rather than a per-PR gate.

### 10. Enforcement

| Check | What fails CI | When |
| --- | --- | --- |
| Import contract (`import-linter`, whole module names) | Any module outside the float zones importing `numpy`, `pandas`, `scipy`, `pyxirr`, `quantstats`, `arch` or `analytics.numeric` | S1 |
| Float scan (`tools/check_float_boundary.py`, AST, in `make lint`) | Outside the float zones: `float()` calls, `Decimal(<float>)`, `from_float`, `math.*` on Decimals, `.astype(float)`, `np.float64`, rule 5 leaks, the SQL functions and casts in section 1 | S2 day 1 |
| Types (mypy strict on money-zone paths) | `float` or `Ratio` passed where `Money` is expected; `Money + Ratio` | S2 day 1 |
| Runtime context | `install_context()` not called at API, worker or test startup | S2 day 1 |
| Schema test (ADR-0009 rule 12) | Any float column; a derived table without `calc_version` | S2 day 1 |
| API schema test | A money, rate or ratio field that is not `MoneyStr`-style string on request or response schemas | with #44 |

Money-zone golden files compare exactly, as strings at storage scale. Float-zone outputs compare with a tolerance stated in the golden file.

## FIFO golden files for #59

Synthetic cases in `fixtures/lots/fifo/<case-id>/`, committed and failing before the engine PR. F14 to F16 came with the engine itself.

```
README.md               what the case proves; reason for any golden change
account.yaml            lot_method: FIFO, currency: USD
transactions.csv        canonical internal format with seq (not a broker CSV)
expected.lots.csv       open_txn_id, open_date, qty_open, qty_remaining, cost_total, cost_remaining, basis_status, status
expected.closures.csv   open_txn_id, close_txn_id, qty, proceeds, cost, realized_pnl, term
expected.flags.csv      txn_id, flag, qty_unmatched, proceeds_unmatched
```

Lots are keyed by `open_txn_id` from `transactions.csv`, not by a database id. Every number is a string at storage scale: money 6 places, quantities 8.

| ID | Scenario | Proves |
| --- | --- | --- |
| F01 | One buy, no sell | A buy opens a lot with date, qty and cost |
| F02 | Two buys, sell exactly the first lot | FIFO order; lot closes fully |
| F03 | One buy, partial sell | Closure row plus remaining qty and cost |
| F04 | Two buys, one sell spanning both | FIFO across lots; proceeds split by qty; mixed terms |
| F05 | One lot, buy and sell with fees | Buy fees in cost; proceeds are the net amount |
| F06 | Sells on the anniversary and the day after, including a Feb 29, 2024 buy sold Feb 28 and Mar 1, 2025 | Short vs long term boundary (section 7) |
| F07 | Two buys and a sell on one trade date, no execution time | Order by `seq`; a sell never matches a later same-day buy, so this one oversells and books only the matched share |
| F08 | Sell more shares than held | Available lots close and book only the matched share of the proceeds; unmatched qty in `expected.flags.csv`; rebuild continues |
| F09 | 3 shares for 1000.00, sold one at a time | Closure costs 333.333333, 333.333333, 333.333334 sum to 1000.000000 |
| F10 | F04 with fees on both sides | Fee allocation across lots. Rounding each lot on its own gives the same numbers, so F11 proves the remainder rule |
| F11 | Two sells, each spanning three lots | The last lot matched takes the proceeds remainder, even when it stays open; rounding is half-even |
| F12 | Two symbols in one account | A sell matches only lots of its own symbol |
| F13 | Sell more shares than held, across two lots | Matched share split from the full net proceeds; the last lot matched takes the remainder |
| F14 | 10 shares for 0.000002, sold 3 at a time | A close never takes more cost than the lot has left; the close that empties the lot takes the rest |
| F15 | One sell over lots of 1, 1, 0.99999999 and 0.00000001 shares, in full and as an oversell | No lot takes more proceeds than are left of the matched share |
| F16 | Lots bought Feb 28, 2023 and Feb 28, 2024, sold around the next Feb 28 to Mar 1 | The holding period is counted from the day after the trade date |

**F04:** buy 100 at 10.00 on 2025-01-02 (cost 1000.00); buy 50 at 12.00 on 2025-03-03 (cost 600.00); sell 120 at 15.00 on 2026-02-02 (net 1800.00).

| Lot | Qty closed | Proceeds | Cost | P&L | Term | Left |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | 100.00000000 | 1500.000000 | 1000.000000 | 500.000000 | long | 0.00000000 / 0.000000 |
| 2 | 20.00000000 | 300.000000 | 240.000000 | 60.000000 | short | 30.00000000 / 360.000000 |

**F10:** as F04, but lot 2 has a 1.00 buy fee (cost 601.00) and the sell nets 1800.01 after fees (120 at 15.01 with a 1.19 fee).

| Lot | Qty closed | Proceeds | Cost | P&L | Left |
| --- | --- | --- | --- | --- | --- |
| 1 | 100.00000000 | 1500.008333 | 1000.000000 | 500.008333 | 0.00000000 / 0.000000 |
| 2 | 20.00000000 | 300.001667 (remainder) | 240.400000 | 59.601667 | 30.00000000 / 360.600000 |

**F11, proceeds only:** 2000.00 over 10 + 10 + 10 shares is 666.666667, 666.666667 and 666.666666 (remainder). 2000.01 over 10 + 1 + 21 shares is 625.003125, 62.500312 (62.5003125 rounded half-even) and 1312.506563 (remainder).

**F13, proceeds only (oversell across several lots):** selling 3 shares for 100.00 while holding two 1-share lots books a matched share of 66.666667: 33.333333, then 33.333334 (remainder). The third share is flagged. Splitting the rounded 66.666667 instead gives 33.333334 and 33.333333, and rounding each lot on its own loses 0.000001; both are wrong. `allocate()` in `analytics/money.py` doesn't cover this case with one call: its remainder goes to the piece that completes `whole`, and an oversell never completes the sold quantity.

**Splits** have their own cases, P01 to P07, in `fixtures/lots/splits/` (#247).

Out of scope for #59: other lot methods, splits (FR-06), options lots (FR-22), transfers in, wash sales.

**Returns golden files (#71)** are written when #71 is refined in S3. They must cover about a quarter of history reusing F04 and F05 lots, a dividend, a deposit and a withdrawal; assert exactly that unrealized + realized + income + account costs equals MV(end) - MV(start) - net flows; test TWR at both account level (deposits are flows) and asset level (buys, sells, income and linked fees are flows); and use a relative tolerance for XIRR. *(Amended 2026-12-24, #144: "+ income" removed, because an account already holds it as cash; income added to the asset-level flows. Amended again for #170: account costs added as the fourth part. The formulas are in [analytics-methodology.md](../analytics-methodology.md).)*

## Consequences

- Reviewers check two modules and a short list of float-zone paths; lots, valuation, dollar returns and TWR have exact golden files; the analytics libraries stay usable.
- The schema gains `transactions.seq`, `lots.cost_remaining`, `calc_version` on derived tables, a `currencies` table and the `FxRate` type; these land with the schema task (#36).
- Rule changes after launch cost a rebuild per account, but they are versioned, audited and visible to the user.
- Decimal valuation is slower than vectorized float; precomputation and the S3 benchmark manage that risk.

## Open questions

| # | Question | Status |
| --- | --- | --- |
| Q1 | Do brokers round statement amounts half-up? | Schwab: yes (Nov 28, 2026, section 5). Fidelity and IBKR: check with their samples in S3 |
| Q2 | Does the Schwab export carry an execution time? | No (Nov 28, 2026). The `seq` rule in section 6 is final for Schwab |

## Open items from the Schwab export

The same Schwab export contains row types that the FIFO cases F01–F16 do not cover. Each needs a rule and a synthetic golden case before gate M1, except "Mandatory Reorg Exc" and "Reorganized Issue". The rows seen so far follow a spin-off, so both are done together with spin-offs in v1 (#268). Until then they stay in review, and the Schwab check says "not compared" (*changed in #263*):

| Row type | Effect on lots and returns | Where it belongs |
| --- | --- | --- |
| Return Of Capital | Reduces the lot's cost basis, not income; frequent on preferred shares | Lot engine (E4), new case after #59 |
| Mandatory Reorg Exc | Paired rows (+1 / -1) that swap one security for another; the new leg can carry a CUSIP-like symbol instead of a ticker | Corporate actions (FR-06, FR-47) and identifiers (FR-56) |
| Reorganized Issue | Paired reorganization rows for one holding | Corporate actions (FR-06) |
| Qualified Dividend | Income; no lot change | Returns (FR-09, #71) |
| Bank Interest | Cash income with no security | Cash and returns (FR-09) |
| Date "MM/DD/YYYY as of MM/DD/YYYY" | Carries a second, effective date. *Decided in #181:* the effective ("as of") date is the trade date, so it drives lot dates and holding periods. The importer keeps the posted date too | Schwab importer (E2) |

## Alternatives considered

| Alternative | Why not |
| --- | --- |
| Float everywhere, round on output | Breaks gate M1 (cost basis matches the broker) |
| Decimal everywhere, with hand-written XIRR and risk statistics | Large custom numeric code for ratios that need no cent precision |
| TWR in float64 | Golden files would need tolerances on the headline return |
| `NUMERIC(19,8)` for money and rates | Too little integer headroom for money; too few significant digits for inverse rates |
| Per-currency money scale | More schema complexity; scale 6 already covers every minor unit |
| Integer micro-units | Scale juggling across 6- and 8-place columns; no gain over `NUMERIC` and `Decimal` |
