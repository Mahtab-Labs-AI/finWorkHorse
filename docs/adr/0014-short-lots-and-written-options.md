# ADR-0014: Short lots and written options

- Status: proposed
- Date: 2026-12-25

## Context

FR-22 needs long and short option lots, expiry, assignment and exercise, and #62 builds them in S3. The FIFO engine (#59) is long-only. Three things aren't settled:

1. **What a short lot's cost means.** A short sale or a written option brings money in first; the cost comes when it is closed. The API contract and migration 0009 already store a short lot's quantity and cost as negative numbers ([Signs and units](../architecture.md#signs-and-units)). The engine works in positive numbers: `allocate()` in `analytics/money.py` refuses a quantity that isn't above zero.
2. **What happens to the premium on assignment or exercise.** [architecture.md](../architecture.md#options-data) opens or closes the stock lot "at the strike", which leaves the premium out. #62 says "premium-adjusted cost". They disagree.
3. **When a sale opens a short.** Selling more than the lots we know about can be a short sale, or it can be missing history. ADR-0010 section 6 never creates a negative stock lot from an oversell.

## Decision

### 1. `side` in the engine, signs in storage

- **In the engine** (`analytics/lots/`), every lot has `side`: `long` or `short`. Quantities are always positive.
- **A long lot holds its cost. A short lot holds its opening proceeds:** the broker's net amount for the sale, after fees. Both are split and rounded by the same rules (ADR-0010 section 5).
- **The database and the API don't change.** The sign of `qty_open` is the side, and a short lot's `cost_total` is minus its opening proceeds. The loader in #185 converts between the two, in one tested function. No other code may do so. Rounding is half-even, so changing the sign never changes a digit.

| | Engine | Stored and API |
| --- | --- | --- |
| Buy 100 shares for 5,001.00 | `long`, qty 100, cost 5,001.00 | qty 100, cost 5,001.00 |
| Short 100 shares for 4,999.00 | `short`, qty 100, proceeds 4,999.00 | qty −100, cost −4,999.00 |

So −4,999.00 means "4,999.00 received", not a negative expense. Screens may label it "Proceeds received" and show it as a positive number.

The two forms give the same unrealized P&L. If the 100 shares are now worth 4,500.00:

- Engine: proceeds − cost to close = 4,999.00 − 4,500.00 = 499.00
- Stored: market value − cost = −4,500.00 − (−4,999.00) = 499.00

**Fees can exceed a tiny premium.** A put sold for 1.00 with a 1.30 fee has opening proceeds of −0.30. This is valid, and migration 0009 allows it. If the put expires, the loss is 0.30.

`side` isn't `term`. The API's `term` is also `short` or `long`, but it means the holding period.

### 2. Closing a short lot

Realized P&L = the lot's share of its opening proceeds − the cost to close, fees included. Until then the short is a liability, so the premium isn't profit on the first day.

- A partial close takes `opening proceeds x q / qty_open`. The close that empties the lot takes the remainder.
- One purchase that closes several short lots splits its cost by quantity. The last lot matched takes the remainder.
- Short lots close by the account's lot method, like long ones.
- **A plain `buy` closes open short lots first,** and any rest opens a long lot. So do the shares bought through an assigned put or an exercised call. `buy_to_open` always opens a long lot.
- Buying to close more than the open short quantity mirrors an oversell: the matched share is booked, and the rest is flagged and not booked.
- Any later change to the rounding rules in ADR-0010 section 5 applies to both sides.

**`lot_closures`** (created in #185) has the quantity signed like its lot. `proceeds` and `cost` mean the same on both sides, money received and money paid, and are not negated for a short lot. Realized P&L is `proceeds − cost`, less any carried premium (section 3).

### 3. Expiry, assignment and exercise

**Expiry** closes the option at zero. A written option earns its whole opening proceeds, and a bought one loses its whole cost.

**Assignment and exercise that deliver shares** close the option lot with zero P&L and carry its premium into the stock trade:

| Event | Stock trade at the strike | Carried premium |
| --- | --- | --- |
| Written put assigned | Buy | Lowers the cost of the shares |
| Written call assigned | Sell | Raises the proceeds of the shares |
| Bought call exercised | Buy | Raises the cost of the shares |
| Bought put exercised | Sell | Lowers the proceeds of the shares |

- **The carried premium** is the option lot's opening proceeds or cost, fees included, for the contracts assigned or exercised. A fee on the option's own closing row is carried too.
- **The option P&L is zero because the premium is now in the stock.** Counting it in both would double it.
- **The closure shows the amount.** It gets a `premium_carried` column, and realized P&L = proceeds − cost − `premium_carried`. It is 199.35 for the assigned put below, and negative for a bought option.
- **Stored transactions keep the broker's amounts.** The adjustment exists only in lots and closures, which can be rebuilt.
- **One stock trade gives one stock lot,** even when it closes several option lots. Their premiums are added up.
- **The stock's holding period starts with the stock trade,** not with the option.

**Pairing.** The event is two transactions: the option closing and the stock trade. They pair when the account, date, underlying and direction match, the price is the strike, and the shares equal contracts × multiplier. Without exactly one match, the engine doesn't guess: it closes the option, leaves its P&L null, and flags the rows until the user links them. The link is a user fix in `row_overrides` (FR-52, #55), keyed by `row_hash`, so it survives rebuilds and re-imports.

**Cash-settled options,** such as those on SPX, deliver no shares. The option closes at the cash amount, and nothing is carried.

**Adjusted contracts,** which deliver something other than the standard shares, are flagged for review.

### 4. When a short lot opens

**Never from an oversell alone.** Missing history looks the same. A short lot opens only on evidence from the broker:

| Evidence | Result |
| --- | --- |
| A `sell_to_open` row | Opens a short lot. The importer may use this type, and `buy_to_close`, for shares too, if the broker marks the row as a short sale or a cover |
| A negative quantity in the positions snapshot | Seeds a short lot with `basis_status = seeded_from_snapshot` |
| An assigned call with too few shares held | The matched shares close. The rest is flagged, unless one of the rows above shows a short stock position |
| A plain `sell` or `sell_to_close` beyond the holding | Flagged, as in ADR-0010 section 6 |

**One trade that crosses zero** is split by quantity, if the broker marks it as both closing and opening. A stored transaction can't carry both marks, so the importer stores two rows, `sell_to_close` and `sell_to_open`, each with its own `row_hash` and `seq`. If the file doesn't give the two quantities, the row waits for review. The part that closes gets its share of the net amount, rounded. The part that opens gets the remainder.

### 5. Holding period

| Case | `term` |
| --- | --- |
| Written option bought back or expired | Always `short` ([26 CFR 1.1234-3](https://www.law.cornell.edu/cfr/text/26/1.1234-3)) |
| Bought option sold or expired | By days held, like shares |
| Option assigned or exercised, shares delivered | Null: it has no gain or loss |
| Option assigned or exercised, settled in cash | Like a sale: `short` if written, by days held if bought |
| Shares sold through assignment or exercise | By days the shares were held |
| Short shares bought back | `short`. The tax rule looks at how long the delivered shares were held ([26 CFR 1.1233-1](https://www.law.cornell.edu/cfr/text/26/1.1233-1)), and shares bought to cover are normally delivered at once |

**Not calculated in the MVP:** wash sales, constructive sales, dividends paid on a short that closes within 45 days, which the IRS adds to its cost, substantially identical property (including the rule that buying a put can restart the holding period of shares), and the 60/40 rule for section 1256 contracts such as broad index options. The app must not call these figures tax results.

## Worked examples

All amounts are USD, with a multiplier of 100. Every case becomes a golden file, written before the code.

| ID | Case | Opening | Closing | Result |
| --- | --- | --- | --- | --- |
| SH01 | Short 100 shares at 50.00, fee 1.00; buy back 40 at 45.00, fee 1.00 | 4,999.00 in | 1,801.00 out | Proceeds share 1,999.60, P&L **198.60**. Left: 60 short, 2,999.40 |
| SH02 | Hold 100 shares that cost 4,500.00; sell 150 at 50.00, fee 1.00, marked as closing and opening | 7,499.00 in | | Closes 100: proceeds 4,999.333333, P&L **499.333333**. Opens 50 short: 2,499.666667 |
| SH03 | Short 100 shares for 4,999.00; a plain buy of 150 at 45.00, fee 1.50 | 4,999.00 in | 6,751.50 out | Closes the short: cost 4,501.00, P&L **498.00**. Opens 50 long: 2,250.50 |
| OP01 | Write 1 put at 2.00, fee 0.65; it expires | 199.35 in | 0 | P&L **199.35** |
| OP02 | Same put, strike 50.00, assigned | 199.35 in | 5,000.00 paid for shares | Option P&L **0**. 100 shares cost **4,800.65** |
| OP03 | Hold 100 shares that cost 4,500.00; write 1 call at 1.00, fee 0.65, strike 50.00, assigned | 99.35 in | 5,000.00 received for shares | Option P&L **0**. Stock proceeds 5,099.35, P&L **599.35** |
| OP04 | Same call, with a short stock position shown by the broker | 99.35 in | 5,000.00 received for shares | Option P&L **0**. Opens 100 short: 5,099.35 |
| OP05 | Buy 1 call at 2.00, fee 0.65, strike 50.00, exercised | 200.65 out | 5,000.00 paid for shares | Option P&L **0**. 100 shares cost **5,200.65** |
| OP06 | Hold 100 shares that cost 4,500.00; buy 1 put at 2.00, fee 0.65, strike 50.00, exercised | 200.65 out | 5,000.00 received for shares | Option P&L **0**. Stock proceeds 4,799.35, P&L **299.35** |
| OP07 | Write 1 put at 0.01, fee 1.30; it expires | 0.30 out | 0 | P&L **−0.30** |
| OP08 | Write 1 cash-settled call at 2.00, fee 0.65; assigned, pays 150.00 | 199.35 in | 150.00 out | P&L **49.35**, `short`, nothing carried |
| OP09 | Assigned call, too few shares, no sign of a short | | | Matched shares close, the rest is flagged, no short lot |
| OP10 | Assigned put without a matching stock row | | | Option closes with null P&L, flagged |

**Why OP02 matters.** If the assigned shares are later sold for 4,900.00, the cash is 199.35 − 5,000.00 + 4,900.00 = **+99.35**, and the lot says 4,900.00 − 4,800.65 = 99.35. With the stock lot at the strike and zero option P&L, the app would show a loss of 100.00.

## Consequences

- No migration changes `lots`, and the API's sign rules stay as they are. `premium_carried` is new on `lot_closures`; adding it when #185 creates the table saves a second migration.
- Code that reads lots must treat a negative quantity as short. Only the loader needs to know both forms.
- **Returns (#69, #71):** the carried premium moves value from the option to the stock without cash. At asset level it must count as a flow, or the parts of the $ return won't add up. In OP02 the net flow into the stock is 4,800.65, not 5,000.00, and the option gets +199.35. At account level the two cancel out. [analytics-methodology.md](../analytics-methodology.md) needs this rule.
- **P&L by contract** shows zero for an assigned option. P&L by underlying is complete, because it includes the stock.
- Linking rows by hand needs `row_overrides` from #55. Until then, unmatched rows stay flagged.
- #59 stays long-only and isn't affected.
- Short shares (#190) add work to S3, on the path to gate M1.
- #62 is probably more than one pull request. A natural split is short lots and expiry first, then assignment and exercise.
- When this ADR is accepted, the same change updates the Lots line in `architecture.md`, `lot_closures` in `data-model.md` and the lot engine paragraph in `analytics-methodology.md`.

## Open questions

| # | Question | Answer, or who settles it |
| --- | --- | --- |
| Q1 | Are short **shares** in the MVP? FR-22 covers short options only | Yes, decided by the maintainer on 2026-12-25. FR-05 now says so, and #190 builds them |
| Q2 | How do Schwab, IBKR and Fidelity show short positions, opening sales, trades that cross zero, and assignment rows? | Anonymized samples, #53, #54, #62 |
| Q3 | Are the assignment and exercise rules right for tax? | They match [IRS Publication 550 (2025)](https://www.irs.gov/publications/p550), "Puts and Calls" and Table 4-3, checked on 2026-12-25. A CPA should still confirm them before anything is labelled "tax" |

## Alternatives considered

| Alternative | Why not |
| --- | --- |
| A `side` column in the database and API, with positive numbers | Clearer to read, but it changes migration 0009, the API contract, the demo data and the sign rules that were just merged. A query that forgets `side` adds shorts to longs without an error, whereas signed numbers add up correctly |
| Signed numbers in the engine too | No conversion, but `allocate()`, the matching and the rounding rules would each need a second form for negative numbers |
| Stock lot at the strike, premium as option P&L on assignment | Totals are right in the end, but the shares' cost leaves out the premium, unlike the rule in IRS Publication 550 (Q3), and the profit shows too early |
| Open a short lot on every oversell | Turns missing history into a position that doesn't exist |
