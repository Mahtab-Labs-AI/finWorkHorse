# ADR-0014: Short lots and written options

- Status: accepted
- Date: 2026-12-25

## Context

FR-22 needs long and short option lots, expiry, assignment and exercise, and #62 builds them in S3. The FIFO engine (#59) is long-only. Three things aren't settled:

1. **What a short lot's cost means.** A short sale or a written option brings money in first; the cost comes when it is closed. The API contract and migration 0009 already store a short lot's quantity and cost as negative numbers ([Signs and units](../architecture.md#signs-and-units)). The engine works in positive numbers: `allocate()` in `analytics/money.py` refuses a quantity that isn't above zero.
2. **What happens to the premium on assignment or exercise.** Until this ADR, [architecture.md](../architecture.md#options-data) opened or closed the stock lot "at the strike", which left the premium out, while #62 said "premium-adjusted cost".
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

**Fees can exceed a tiny premium.** A put sold for 1.00 with a 1.30 fee has opening proceeds of −0.30. This is valid, and migration 0009 allows it. Its stored cost is +0.30, and if it expires, the loss is 0.30. Never clamp it to zero, and never require `lot_closures.proceeds` to be positive. When a short lot's opening proceeds are negative, its % return is null with a flag. So is that of any lot, long or short, with no remaining cost, because the formula would divide by zero: shares received at no cost, or an open remainder whose cost has rounded to zero.

`side` isn't `term`. The API's `term` is also `short` or `long`, but it means the holding period. What a trade does, such as buy or sell, is its `action` (*renamed from `side` in #288*).

### 2. Closing a short lot

Realized P&L = the lot's share of its opening proceeds − the cost to close, fees included. Until then the short is a liability, so the premium isn't profit on the first day.

- A partial close takes `opening proceeds x q / qty_open`. The close that empties the lot takes the remainder.
- One purchase that closes several short lots splits its cost by quantity. The last lot matched takes the remainder.
- Short lots close by the account's lot method, like long ones.
- **A plain `buy` closes open short lots first,** and any rest opens a long lot. So do the shares bought through an assigned put or an exercised call. One exception: if a broker labels covers separately and can hold long and short shares in one account, its import template says so, and a plain `buy` then opens a long lot. `buy_to_open` always opens a long lot.
- Buying to close more than the open short quantity mirrors an oversell: the matched share is booked, and the rest is flagged and not booked.
- A split multiplies a short lot's quantity and leaves its opening proceeds unchanged, like a long lot's cost.
- Dividends owed on a short are negative income, and borrow charges are fees ([analytics-methodology.md](../analytics-methodology.md)). Neither changes the lot. A return of capital on a short is flagged for review.
- **The rounding rules in ADR-0010 section 5 apply to both sides, and so do later changes to them.** Its cost cap (added in #59) compares sizes and ignores the sign: a partial close takes its share of the opening proceeds, or what is left if that is smaller in size. A plain `min()` is wrong when the opening proceeds are negative: in OP13 the first close would take all of −0.30 instead of −0.10.

**`lot_closures`** (created in #185) has the quantity signed like its lot. `proceeds` and `cost` mean the same on both sides, money received and money paid, and are not negated for a short lot. Realized P&L is `proceeds − cost`, less any carried premium (section 3). What was opened equals what is left plus the closures: their `cost` for a long lot, their `proceeds` for a short one.

Closures are economic records on the trade date, not Form 1099-B lines. For shorts and written options, compare the gain with the broker's, not proceeds and cost separately, because a broker may report them netted.

### 3. Expiry, assignment and exercise

**Expiry** closes the option at zero. A written option earns its whole opening proceeds, and a bought one loses its whole cost. It takes effect on the trade date of its row. Known limit: if a broker books an expiry some days late and gives no other date, an option bought about a year earlier can count as long term by mistake (*added in #290*).

**Assignment and exercise that deliver shares** close the option lot with zero P&L and carry its premium into the stock trade:

| Event | Stock trade at the strike | Carried premium |
| --- | --- | --- |
| Written put assigned | Buy | Lowers the cost of the shares |
| Written call assigned | Sell | Raises the proceeds of the shares |
| Bought call exercised | Buy | Raises the cost of the shares |
| Bought put exercised | Sell | Lowers the proceeds of the shares |

- **The carried premium** is the option lot's opening proceeds or cost, fees included, for the contracts assigned or exercised. A fee on the option's own closing row is carried too.
- **The option P&L is zero because the premium is now in the stock.** Counting it in both would double it.
- **The option's closure shows the amount.** It gets a `premium_carried` column, and realized P&L = proceeds − cost − `premium_carried`. It is 199.35 for the assigned put below, and negative for a bought option. On the stock's own closure it is zero, because its proceeds or cost already include the premium.
- **Stored transactions keep the broker's amounts.** The adjustment exists only in lots and closures, which can be rebuilt.
- **One stock trade gives one stock lot,** even when it closes several option lots. Their premiums are added up.
- **The stock's holding period starts with the stock trade,** not with the option.
- **The premium joins the stock trade before any split across lots.** If an assigned call or exercised put sells more shares than are held, only the matched share is booked (ADR-0010 section 5). The flag records the unmatched quantity and the unbooked amount, premium included.

**Pairing.** The event is two or more transactions: the option closing and the stock trade. Brokers may report several rows for either side.

- Rows are grouped by account, contract, direction and strike. They pair when the shares equal contracts × multiplier in total. The premium is split across the stock rows by quantity, and the last takes the remainder.
- The dates may differ by a few days. The limit is set per broker from samples. Once paired, both sides take effect on the stock trade's date. If one assignment or exercise pairs with stock trades on different dates, each part closes on its own stock trade's date. Stock trades on the same date share one closure of the option lot (*added in #195*). Until then the option lot stays open at zero value, so the P&L still ties to cash.
- If the totals don't agree, or more than one grouping fits, the engine doesn't guess. The option closes with a null P&L. The stock rows that could belong to it are flagged too: a lot they open has `basis_status = unknown`, and a closure has a null P&L. Totals show as incomplete until the user links the rows. The link is a user fix in `row_overrides` (FR-52, #55), keyed by `row_hash`, so it survives rebuilds and re-imports.
- If the option lot's own basis is unknown, so is the basis of the stock.

**Cash-settled options,** such as those on SPX, deliver no shares. The option closes at the cash amount, and nothing is carried.

**Adjusted contracts,** which deliver something other than the standard shares, are flagged for review. Our rows don't show how the exchange changes a contract, so these rules hold until there is a broker sample (*added in #290, changed in #291*):

- **A contract that was open when its stock was split or reorganized** is flagged `needs_review` and gets no lots, closures or other flags. The date is that of the row of the split or reorganization, and both come before the trades and expiries of their day: a contract closed or expired on that day was still open, and after a split one opened on it is new. A contract closed before keeps its P&L, and so does one whose expiry date is before that day, even if the broker books its expiry later. If a contract's first row from that day on closes it without a lot, it was open too. The same goes for a contract with an earlier row that the engine can't take, such as an assignment.
- **A contract it can have become** is withheld too: any option on the same stock with the same right and expiry that is traded on or after that day. In a 2:1 split, 1 call at 60 becomes 2 calls at 30. If the account also trades the 30 call, its first sale closes the older contracts, which our rows don't show.
- **After a reorganization,** every option on that stock that is traded on or after that day is withheld. A merger can move contracts between stocks and change their terms, and there is no broker sample yet.
- **An unknown (`other`) row on the stock** withholds all its options. It can be an assignment of any of them.
- **Known limit:** if the account never held the stock, its file may not show a split. The old contract then stays open without a flag. And if the rows close more of a contract than they open, either all before the split or after it was first opened again, nothing says whether older ones were open at the split. It then keeps its lots with the flag `insufficient_lots`, as shares do.

### 4. When a short lot opens

**Never from an oversell alone.** Missing history looks the same. A short lot opens only on evidence from the broker:

| Evidence | Result |
| --- | --- |
| A `sell_to_open` row | Opens a short lot. The importer may use this type, and `buy_to_close`, for shares too, if the broker marks the row as a short sale or a cover |
| A negative quantity in the positions snapshot | First, any difference between the snapshot and the sum of the stored transactions up to its date is seeded before the first transaction, `seeded_from_snapshot`: a short lot if it is negative, else a long one (ADR-0010 section 6). A sale up to that date that is still unmatched then opens a short lot |
| An assigned call or exercised put with too few shares held | The matched shares close. The rest is flagged, unless one of the rows above shows a short stock position |
| A plain `sell` or `sell_to_close` beyond the holding, without evidence above | Flagged, as in ADR-0010 section 6 |

**A short is never both seeded and opened.** In OP04 the snapshot shows −100 after the assignment sold 100 shares. The assignment opens the short and nothing is seeded, so the position is −100, not −200.

**Brokers sign short positions differently.** Each import template converts to our signs and checks the result against the broker's own unrealized P&L. Migration 0009 can't catch a wrong sign here, because a short lot's cost may be positive.

**One trade that crosses zero** is split by quantity, if the broker marks it as both closing and opening. A stored transaction can't carry both marks, so the importer stores two rows, `sell_to_close` and `sell_to_open`, each with its own `seq`. Each `row_hash` is made from the original row plus which part it is, so a re-import finds both. Fees split like the amount, and both rows are saved or neither. A purchase that crosses zero works the same way, with `buy_to_close` and `buy_to_open`. If the file doesn't give the two quantities, the row waits for review. The part that closes gets its share of the net amount, rounded. The part that opens gets the remainder.

### 5. Holding period

| Case | `term` |
| --- | --- |
| Written equity option bought back or expired | Always `short` ([26 CFR 1.1234-3](https://www.law.cornell.edu/cfr/text/26/1.1234-3)) |
| Bought option sold or expired | By days held, like shares |
| Option assigned or exercised, shares delivered | Null: it has no gain or loss |
| Equity option assigned or exercised, settled in cash | Like a sale: `short` if written, by days held if bought |
| Section 1256 contract, such as an SPX option | Null with a flag: tax treats it as 60% long and 40% short term. The app takes every option whose underlying is an index (`asset_type` `index`) for one, and flags each closing transaction `unclear_term`. Lots and P&L are as usual (*added in #291*) |
| Shares sold through assignment or exercise | By days the shares were held |
| Short shares bought back | `short`. The tax rule looks at how long the delivered shares were held ([26 CFR 1.1233-1](https://www.law.cornell.edu/cfr/text/26/1.1233-1)), and shares bought to cover are normally delivered at once |
| Short shares, when the account also held long lots of the same security while the short was open | Null with a flag: special rules can make a loss long term |

**Not calculated in the MVP:** wash sales, constructive sales, straddles, qualified covered calls, settlement-date timing at year-end, dividends paid on a short that closes within 45 days (one year for an extraordinary dividend), which the IRS adds to its cost, substantially identical property (including the rule that buying a put can restart the holding period of shares), and the 60/40 rule for section 1256 contracts such as broad index options. The app must not call these figures tax results.

## Worked examples

All amounts are USD, with a multiplier of 100. Every case becomes a golden file, written before the code. Those for options are in `fixtures/lots/options/`, and later cases continue the numbers.

| ID | Case | Opening | Closing | Result |
| --- | --- | --- | --- | --- |
| SH01 | Short 100 shares at 50.00, fee 1.00; buy back 40 at 45.00, fee 1.00 | 4,999.00 in | 1,801.00 out | Proceeds share 1,999.60, P&L **198.60**. Left: 60 short, 2,999.40 |
| SH02 | Hold 100 shares that cost 4,500.00; sell 150 at 50.00, fee 1.00, marked as closing and opening | 7,499.00 in | | Closes 100: proceeds 4,999.333333, P&L **499.333333**. Opens 50 short: 2,499.666667 |
| SH03 | Short 100 shares for 4,999.00; a plain buy of 150 at 45.00, fee 1.50 | 4,999.00 in | 6,751.50 out | Closes the short: cost 4,501.00, P&L **498.00**. Opens 50 long: 2,250.50 |
| SH04 | Short 100 shares for 4,999.00; 2:1 split | 4,999.00 in | | 200 short, still 4,999.00 |
| SH05 | Short 100 shares for 4,999.00; the put from OP02 is assigned | 4,999.00 in | 4,800.65 out, premium included | Covers the short, P&L **198.35** |
| OP01 | Write 1 put at 2.00, fee 0.65; it expires | 199.35 in | 0 | P&L **199.35** |
| OP02 | Same put, strike 50.00, assigned | 199.35 in | 5,000.00 paid for shares | Option P&L **0**. 100 shares cost **4,800.65** |
| OP03 | Hold 100 shares that cost 4,500.00; write 1 call at 1.00, fee 0.65, strike 50.00, assigned | 99.35 in | 5,000.00 received for shares | Option P&L **0**. Stock proceeds 5,099.35, P&L **599.35** |
| OP04 | Same call, with a short stock position shown by the broker | 99.35 in | 5,000.00 received for shares | Option P&L **0**. Opens 100 short: 5,099.35 |
| OP05 | Buy 1 call at 2.00, fee 0.65, strike 50.00, exercised | 200.65 out | 5,000.00 paid for shares | Option P&L **0**. 100 shares cost **5,200.65** |
| OP06 | Hold 100 shares that cost 4,500.00; buy 1 put at 2.00, fee 0.65, strike 50.00, exercised | 200.65 out | 5,000.00 received for shares | Option P&L **0**. Stock proceeds 4,799.35, P&L **299.35** |
| OP07 | Write 1 put at 0.01, fee 1.30; it expires | 0.30 out | 0 | P&L **−0.30** |
| OP08 | Write 1 SPX call at 2.00, fee 0.65; assigned, pays 150.00 | 199.35 in | 150.00 out | P&L **49.35**, `term` null, nothing carried |
| OP09 | Hold 60 shares; the call from OP03 is assigned; no sign of a short | 99.35 in | 5,000.00 received for shares | 60 shares close with proceeds **3,059.61**. Flag: 40 shares and 2,039.74 not booked, no short lot |
| OP10 | Assigned put without a matching stock row | 199.35 in | | Option closes with null P&L, flagged |
| OP11 | Write 3 puts for 598.05, strike 50.00; assigned as 1 + 2 contracts, one purchase of 300 shares | 598.05 in | 15,000.00 paid for shares | One lot of 300 shares, cost **14,401.95** |
| OP12 | The put from OP07, strike 50.00, assigned | 0.30 out | 5,000.00 paid for shares | 100 shares cost **5,000.30** |
| OP13 | Write 3 puts at 0.01, fee 3.30 in total; buy them back one at a time at 0.01, no fee | 0.30 out | 1.00 out, three times | Each closure: proceeds **−0.10**, P&L **−1.10**. Left after each: −0.20, −0.10, 0 |

**Why OP02 matters.** If the assigned shares are later sold for 4,900.00, the cash is 199.35 − 5,000.00 + 4,900.00 = **+99.35**, and the lot says 4,900.00 − 4,800.65 = 99.35. With the stock lot at the strike and zero option P&L, the app would show a loss of 100.00.

## Consequences

- No migration changes `lots`, and the API's sign rules stay as they are. `premium_carried` is new on `lot_closures`; adding it when #185 creates the table saves a second migration.
- Code that reads lots must treat a negative quantity as short. Only the loader needs to know both forms.
- **Returns (#69, #71):** the carried premium moves value from the option to the stock without cash. At security level it must count as a flow, or the parts of the $ return won't add up. It adjusts the stock trade's own flow, as below. At underlying, group and account level the two cancel out, and cash still moves 5,000.00.

  | Event | Option flow | Stock flow |
  | --- | --- | --- |
  | Written put (OP02) | in 199.35 | in 4,800.65 |
  | Written call (OP03) | in 99.35 | out 5,099.35 |
  | Bought call (OP05) | out 200.65 | in 5,200.65 |
  | Bought put (OP06) | out 200.65 | out 4,799.35 |

- **P&L by contract** shows zero for an assigned option. P&L by underlying is complete, because it includes the stock.
- Linking rows by hand needs `row_overrides` from #55. Until then, unmatched rows stay flagged.
- #59 stays long-only and isn't affected.
- Short shares (#190) add work to S3, on the path to gate M1.
- #62 is probably more than one pull request. A natural split is short lots and expiry first, then assignment and exercise.
- The same pull request updates the Lots line and the % return rule in `architecture.md`, `lot_closures` and `position_snapshots` ("used only to reconcile") in `data-model.md`, and the flows and the lot engine paragraph in `analytics-methodology.md`.

## Open questions

| # | Question | Answer, or who settles it |
| --- | --- | --- |
| Q1 | Are short **shares** in the MVP? FR-22 covers short options only | Yes, decided by the maintainer on 2026-12-25. FR-05 now says so, and #190 builds them |
| Q2 | How do Schwab, IBKR and Fidelity show short positions, opening sales, trades that cross zero, and assignment rows? | Anonymized samples, #53, #54, #62 |
| Q3 | Are the assignment and exercise rules right for tax? | They match [IRS Publication 550 (2025)](https://www.irs.gov/publications/p550), "Puts and Calls" and Table 4-3, checked on 2026-12-25. A CPA should still confirm them before anything is labelled "tax" |
| Q4 | (Doesn't block this ADR.) What is the % return of a group that holds both long and short lots? Today it is P&L / \|net cost\|. With a long lot costing 5,001 and now worth 5,500, and a short of −4,999 now at −4,500, that is 998 / 2 = 49,900%. Dividing by the sum of each lot's \|remaining cost\| gives 9.98% | Maintainer. Proposed: the sum. It changes the API contract, so #191 settles it |
| Q5 | With HIFO, which short lot closes first: the one with the highest or the lowest proceeds per share? | #60 |

## Alternatives considered

| Alternative | Why not |
| --- | --- |
| A `side` column in the database and API, with positive numbers | Clearer to read, but it changes migration 0009, the API contract, the demo data and the sign rules that were just merged. A query that forgets `side` adds shorts to longs without an error, whereas signed numbers add up correctly |
| Signed numbers in the engine too | No conversion, but `allocate()`, the matching and the rounding rules would each need a second form for negative numbers |
| Stock lot at the strike, premium as option P&L on assignment | Totals are right in the end, but the shares' cost leaves out the premium, unlike the rule in IRS Publication 550 (Q3), and the profit shows too early |
| Open a short lot on every oversell | Turns missing history into a position that doesn't exist |
