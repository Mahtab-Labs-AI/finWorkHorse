# ADR-0010: Decimal and float boundary, numeric precision and FIFO golden files

- Status: proposed
- Date: 2026-11-28

## Context

ADR-0004 says money is `Decimal` and that analytics "convert to float only for statistics such as volatility, never for stored values". It does not say which modules may use float, how values cross back, how CI enforces it, or what precision FX rates need. The analytics stack (pandas, NumPy, pyxirr, quantstats-lumi, scipy, arch) works only in float64, and the lot engine (#59, FR-05) starts in S2 on Dec 21, 2026. Gate M1 requires cost basis to match the broker, so the boundary and the rounding rules must be fixed before the first lot code lands.

This ADR refines ADR-0004 and ADR-0009 rule 5. It keeps their storage types and adds an FX rate type.

## Decision

### 1. Zones

Money, prices, quantities and anything summed into them stay `Decimal` end to end. Float64 is allowed only inside functions that turn a Decimal series into a ratio or statistic, and that output never flows back into a money value.

| Zone | Float allowed? | Notes |
| --- | --- | --- |
| Import and parsing (`api/importers/`, `api/connectors/`) | No | Parse broker text straight to `Decimal(str)` |
| Lots and closures (`analytics/lots/`, FR-05) | No | No NumPy, pandas or scipy imports |
| Cash and valuation (`valuation_daily` MV and CF) | No | MV = sum of qty x close in Decimal |
| Dollar returns: unrealized, realized, income, total (FR-09) | No | These are money |
| TWR (FR-09, FR-49) | No | Chain-linked in Decimal, quantized to 10 places |
| Reconciliation (`analytics/reconciliation/`) | No | Differences are money |
| XIRR (FR-09) | Yes, inside the call | `pyxirr` needs float; output is a rate |
| Risk, relative, concentration, distributions (FR-12, FR-13) | Yes | Input is the TWR daily return series |
| Storage | No | No `real`, `double precision` or `money` columns (ADR-0009) |
| API | No | Money, rates and ratios serialize as strings |
| Web | Charts only | Tables and tooltips show the API string; a JS `number` is allowed only as a chart coordinate |

### 2. Numeric types

| Value | PostgreSQL | Python type | Reason |
| --- | --- | --- | --- |
| Money: trade amounts, fees, dividends, balances, total cost basis | `NUMERIC(20,6)` | `Money` | 14 integer digits; scale 6 exceeds every ISO 4217 minor unit (max 4) |
| Quantity: shares, fractional shares, option contracts | `NUMERIC(20,8)` | `Qty` | Contracts stored as contracts with a separate multiplier, never as 100x shares |
| Price, including sub-penny and option premium | `NUMERIC(20,8)` | `Price` | Covers 4-place sub-penny quotes |
| FX rate | `NUMERIC(24,12)` | `FxRate` | 12 integer digits for high-unit currencies (COP or VND per USD); 12 places keep significant digits on inverse quotes |
| Ratios: returns, weights in results, risk statistics | `NUMERIC(20,10)` | `Ratio` | Persisted ratios only |
| Per-unit cost basis | not stored | derived | Total cost / qty repeats (1000 / 3); total cost is the source of truth |

`NUMERIC(19,8)` was considered and rejected for both money and rates. For money it leaves 11 integer digits: at an assumed rate of about 4,000 COP per USD that overflows near USD 25M held in pesos, sooner for summed totals. For rates, 8 places keep only 5 significant digits on a USD-per-COP quote (about 0.00024), which can be about USD 50 off on 10 billion pesos.

FX tables arrive in v2 (USD-only MVP), but the type is fixed now so v2 needs no migration of money columns. Money scale stays 6 for every currency; a `currencies` table holds each currency's ISO 4217 minor unit (for example COP 2, USD 2, JPY 0, CLP 0, KWD 3, CLF 4) for display and reconciliation.

### 3. Rules at the boundary

1. **One door out.** Decimal to float happens only in `analytics/numeric.py`. A bare `float(...)` on a money value anywhere else is a review-blocking defect.
2. **One door back.** Float results re-enter only through `ratio_from_float(x, places=10)`, which returns a quantized `Ratio`.
3. **Floats never become money.** A float-zone output is never multiplied back into a stored or reconciled dollar amount. A descriptive dollar figure (for example VaR in dollars) is computed as Decimal MV x `Ratio` and never persisted as a balance.
4. **No Decimal from a float.** Use `Decimal("0.1")`, never `Decimal(0.1)`. Money zones run with the `decimal.FloatOperation` trap on.
5. **Non-finite results are data gaps.** NaN or infinity (for example an XIRR that does not converge) returns `None` plus a data flag, never a 500 (FR-45).

### 4. Rounding

| Stage | Rule |
| --- | --- |
| Per transaction | Store the broker's own amount and fees as given; never rebuild them from qty x price |
| Storage | `ROUND_HALF_EVEN` when quantizing: money 6 places, prices and quantities 8, FX rates 12, ratios 10. Intermediate math keeps full context precision (28 digits) |
| Lot closures | A partial close takes `cost_total x q / qty_open`; the close that empties the lot takes `cost_total` minus the sum of earlier closure costs. For a sell across several lots, proceeds are split by quantity and the last lot matched takes the proceeds remainder. Parts always sum exactly to the whole |
| Broker matching (gate M1) | Round each closure line to the currency's minor unit, then sum and compare with the broker statement or 1099-B, within one minor unit per line |
| Display | `ROUND_HALF_UP` to the currency's minor unit, looked up from `currencies`, never a fixed 2 |
| Analytics totals | Sum unrounded stored values |

Assumption: brokers round half-up on statements. Confirm against Schwab and Fidelity samples in the S2 golden set.

### 5. FX conversion (v2, fixed now)

- Store each rate as quoted, with base, quote, rate date and source. Derive inverses in Decimal at compute time; never store a rounded inverse.
- Convert per transaction, not totals. Use the broker's reported rate when there is one, else trade-date spot. Quantize once to scale 6, then sum. Holdings are valued at a closing rate.
- Keep the original amount and currency, the rate and the converted amount side by side.

### 6. Enforcement

| Check | What fails CI |
| --- | --- |
| Import contract (`import-linter`) | Money-zone modules importing `numpy`, `pandas`, `scipy`, `pyxirr` or `quantstats` |
| Float scan (`tools/check_float_boundary.py`, in `make lint`) | `float(`, `Decimal(<float>)`, `.astype(float)`, `np.float64` in money-zone paths |
| Types (mypy strict on money-zone paths) | A `float` or `Ratio` passed where `Money` is expected |
| Runtime trap (`FloatOperation`) | Implicit float and Decimal mixing during tests |
| Schema test (ADR-0009 rule 12) | Any float column |
| API schema test | A money, rate or ratio field typed `number` instead of `string` |

Money-zone golden files compare exactly, as strings at storage scale. Float-zone outputs compare with a tolerance stated in the golden file.

## FIFO golden files for #59

Synthetic cases in `fixtures/lots/fifo/<case-id>/`, written before any lot code: `README.md`, `account.yaml`, `transactions.csv`, `expected.lots.csv`, `expected.closures.csv`. Column lists are provisional until the lot-engine interface is settled in #59.

| ID | Scenario | Proves |
| --- | --- | --- |
| F01 | One buy, no sell | A buy opens a lot with date, qty and cost |
| F02 | Two buys, sell exactly the first lot | FIFO order; lot closes fully |
| F03 | One buy, partial sell | Closure row plus remaining qty and cost |
| F04 | Two buys, one sell spanning both | FIFO across lots; proceeds split by qty; mixed terms |
| F05 | Buy and sell with commissions and fees | Buy fees add to cost; sell fees reduce proceeds |
| F06 | Sells on the one-year anniversary and the day after | Short vs long term (more than one year is long) |
| F07 | Two buys on the same day, then a sell | Same-day tie-break |
| F08 | Sell more shares than held | No negative stock lot; the row is flagged |
| F09 | 3 shares for 1000.00, sold one at a time | Closure costs 333.333333, 333.333333, 333.333334 sum to 1000.000000 |

Worked example F04: buy 100 at 10.00 on 2025-01-02, buy 50 at 12.00 on 2025-03-03, sell 120 at 15.00 on 2026-02-02 (proceeds 1800.00). Lot 1 closes 100 with proceeds 1500.000000, cost 1000.000000, P&L 500.000000, long term. Lot 2 closes 20 with proceeds 300.000000, cost 240.000000, P&L 60.000000, short term, leaving 30 at cost 360.000000.

Out of scope for #59: other lot methods, splits (FR-06), options lots (FR-22), transfers in, wash sales. Returns golden files for #71 are specified when #71 is refined in S3.

## Consequences

- Reviewers check one module and a fixed set of paths; lots, valuation, dollar returns and TWR have exact golden files; the analytics libraries stay usable.
- Valuation and TWR run as Python loops over Decimal, a risk to the 1.5 s p95 dashboard target. `valuation_daily` is precomputed by the rebuild job; benchmark it before M2.
- Adding `FxRate` and `currencies` now avoids a money-column migration when multi-currency arrives in v2.

## Open items

A panel review on 2026-11-27 rated this ADR sound with changes. These items are still to be decided before it is accepted:

- Split `numeric.py` so money-zone modules can import the types without importing NumPy.
- `NewType` does not stop `Money + Ratio`; consider a `Ratio` wrapper class.
- The `FloatOperation` trap does not catch equality, `from_float` or executor threads; set it process-wide and extend the scan.
- A `calc_version` on derived tables and a rebuild plan for when a rounding or lot rule changes.
- Same-day tie-break (F07) and oversell handling (F08) against real Schwab exports.
- Holding period for a lot bought on Feb 29.
- Size and sprint of the enforcement work in S1 versus S2.

## Alternatives considered

| Alternative | Why not |
| --- | --- |
| Float everywhere, round on output | Breaks gate M1 (cost basis matches the broker) |
| Decimal everywhere, with hand-written XIRR and risk statistics | Large custom numeric code for ratios that need no cent precision |
| TWR in float64 | Golden files would need tolerances on the headline return |
| `NUMERIC(19,8)` for money and rates | Too little integer headroom for money; too few significant digits for inverse rates |
| Integer micro-units | Scale juggling across 6- and 8-place columns; no gain over `NUMERIC` and `Decimal` |
