# Plan: splits and reverse splits (#61)

**Goal:** a split changes the number of shares in each open lot and nothing else: not the total cost, not the opening date. If the broker's number of shares before the split isn't ours, the security is flagged and shows no lots.

**Status:** approved by the maintainer on 2026-12-26, with all four suggested answers. PR 1 is #246, PR 2 #247 and PR 3 #248; PR 4 closes #61. Written against `main` at d0dc9d0. Every number, date and ticker is made up.

## Summary

- **A migration is needed: one nullable column, `transactions.qty_before`.** It holds the broker's own number of shares before the split. Schwab's file has it, but our reader throws it away today. Without it, a wrong ratio can't be noticed.
- **No ratio is stored or guessed.** The broker says "150 before, 300 after". If we also hold 150, the 300 are shared out over our open lots. If we don't, nothing is applied.
- **On a mismatch, the security gets the flag `needs_review` and no lots.** The flag's reason already exists in the database.
- **Cash in lieu is a sale of the fraction,** which the engine can already do. Schwab gives only the dollars and not the size of the fraction, so its rows stay in review until someone supplies it (question 3).
- **Four small PRs, about 900 lines together** (question 4).
- **Nothing has to be done for accounts that nobody rebuilds before #203.** The app can't save an import yet, so there are no such accounts.

## What we have today

| Part | Today |
| --- | --- |
| Schwab's file | Two rows: +300 new shares under the ticker, −150 old shares under a security number |
| The reader (`_split`) | Joins them into one transaction: quantity +150, amount 0. **The 150 before and the 300 after are lost.** The file gives no ratio |
| `transactions` | The change in quantity, amount 0, no price |
| `build_lots` | Flags the row `unsupported_type` and withholds the security's lots, closures and other flags |
| `corporate_actions` | Planned in `data-model.md`. The table doesn't exist |

## Where the new quantity comes from

| Choice | Migration | Finds missing history? | Verdict |
| --- | --- | --- | --- |
| A. Ratio from the shares we hold: (held + change) / held | No | **No.** We hold 100, but the broker had 150 before a 2:1 split. (100 + 150) / 100 = 2.5, which looks like a normal 5:2 split | Refused: silently wrong |
| B. A stored ratio | Yes | Yes, but Schwab gives none. Brokers also round: 70 shares can become 3, which is no real ratio | Refused |
| C. The shared `corporate_actions` table | Yes, plus market data (#64) | Only indirectly. It says what the company announced, not what this account received | Later, as a second check and for fractions |
| D. Store the split as two transactions, −150 and +300 | No | Yes | Possible, but undoes the decision in #181 that a split is one transaction. The engine would have to pair rows, and every list would show two |
| **E. The broker's quantity before the split, `qty_before`** | **Yes, one column** | **Yes** | **Suggested** |

**The column (migration 0015):** `qty_before NUMERIC(20,8)`, nullable, signed like the position, so negative for a short one. A check allows it only on a `split` that has a quantity, and only if `qty_before × (qty_before + qty) > 0`: the position isn't zero before or after, and stays on the same side. It also refuses NaN. The quantity after is `qty_before + qty`. Downgrade drops the column. Existing rows keep null, which means "unknown".

**Other brokers:** #53 and #90 fill the column if the file gives the quantity, or a ratio that leads to it exactly. If not, they leave it null, and the split is flagged.

## The rules

These go into ADR-0010, sections 5 and 6.

1. **Compare first.** The open lots of the security must add up to `qty_before` exactly, to 8 decimals.
2. **Share out the new quantity.** Each open lot gets `quantity after × its shares / qty_before`, rounded half-even to 8 decimals. The last lot, the newest, takes the remainder, so the lots always add up to the broker's number.
3. **Cost isn't touched.** `cost_total` and `cost_remaining` keep every digit, so the total is unchanged to the cent and to 0.000001.
4. **The opening date isn't touched,** so the holding period is the original one. This also applies to a fraction sold for cash.
5. **`qty_open` changes too,** or a lot could have more shares left than it opened with, which the database refuses. The new `qty_open` is the new remaining quantity plus the shares already sold × after / before, rounded. A later partial sale then takes `cost_total × q / qty_open`, as ADR-0010 says.
6. **Earlier closures keep their quantity,** because that is what the broker's sale says. So after a split, `qty_open − qty_remaining` can differ from the sum of the closures. Cost still adds up exactly.
7. **Closed lots are left alone.**
8. **A lot that would round to zero shares,** or to less, isn't kept with a cost and no shares. The split is flagged instead. This needs a lot of about 0.00000001 shares.

### Order

- **A split comes before every trade of its date** (ADR-0010 section 6). The engine applies this itself, whatever the row's `seq` or execution time. A split has no say in whether the trades of a date are ordered by time.
- **If a broker dates the split a day late,** trades at the new price come before it in our order. Then our quantity isn't the broker's, and the split is flagged.
- **Two splits of one security** are applied one after the other, each with its own check.

### When the quantities don't match

| Situation | Result |
| --- | --- |
| We hold more or fewer shares than `qty_before` | Flag `needs_review` on the split. No lots, closures or other flags for this security |
| A split before our first purchase, or after we sold everything | The same. The broker only reports a split for shares it holds, so our history is incomplete |
| `qty_before` is null, or the split has no quantity | The same |
| A split without a security | As today: a warning for the account, `unsupported_type` (L05) |
| Another security of the account | Not affected |

- **Why no lots at all, and not only those before the split:** if purchases are missing, FIFO may also have closed the wrong lots earlier. This is today's rule for every row that the engine can't use.
- **One flag per security:** the first split that doesn't fit. After it, nothing is known.
- **What the user can do:** import the missing older file. The next rebuild then fits and the lots appear, without further steps. Later also: opening lots from a positions snapshot (#194), or a corrected row (#55).
- **What this can't find:** two mistakes that cancel out, so that the number of shares is right by chance.
- **It also finds other gaps,** such as a reinvested dividend that is still in review (#192).

**#194 fits.** Its rule is snapshot minus the net of the stored transactions. Example: the import has a purchase of 40, then a split of 100 to 200, and the snapshot shows 200. The opening lot is 200 − (40 + 100) = 60 shares, in shares before the split. 60 + 40 = 100, which is `qty_before`.

## Fractions and cash in lieu

**The rule:** the split gives the whole new quantity, fraction included. The cash is a `sell` of the fraction on the cash row's own date, usually some days later. It closes the oldest lot, like any FIFO sale. It has a cost, a realized P&L and that lot's original holding period. The engine needs nothing new. FIFO for the fraction is our convention, and a broker may choose another lot.

| What the broker reports | What happens |
| --- | --- |
| The fraction as shares, then a row with a quantity and cash | Works: P05 |
| Less than one share after a reverse split, paid out in cash with a quantity | The lot closes completely: the second part of P03 |
| Rounded up to a whole share, no cash | Works: the whole cost stays in the shares |
| **Schwab: whole shares only, then a cash row without a quantity** | **Can't be booked.** See below |
| No shares left after the split at all | The reader finds no pair of rows, so they stay in review, as today |

**Why Schwab's cash row can't be booked.** 70 shares become 3, and later 90.00 arrives. If it was 1:20, the fraction was 0.5 of 3.5 shares. If it was 1:21, it was 0.333 of 3.333. The file doesn't say which. With a cost of 700.00, the fraction's cost is 100.00 in the first case and 70.00 in the second. So:

- The reader keeps "Cash In Lieu" in review, as today.
- Once the size is known, the split becomes 70 to 3.5 and the cash a sale of 0.5. #55 can store that correction. Market data (#64) can suggest the ratio.
- **Until the cash row arrives,** the 3 shares carry the full 700.00. Nothing in the file shows that a payment is coming.
- **A row in review isn't stored, so `build_lots` can't see it.** Whoever saves an import (#50) must treat its security as incomplete. The Schwab check already does. I'd note this on #50 and #55.

## New symbols and CUSIPs

| Case | Here | #58 or #56 |
| --- | --- | --- |
| Reverse split, same ticker, new CUSIP | Works: we match by ticker, and Schwab shows the old shares under a number anyway | #56 stores the CUSIPs |
| Reverse split and a new ticker on the same day | The new ticker holds 0 shares, not `qty_before`, so it is flagged | #58 puts both tickers on one security, and the split then fits |
| Only a new ticker or CUSIP | Nothing | #58 |

**Known limit until #58:** in the second case, the old ticker keeps its open lots, because no row names it. The two are never linked by guessing.

## Short lots and options

- **Prepared:** `qty_before` can be negative, and rule 2 works on positive quantities, as ADR-0014 wants for both sides. SH04 (100 short for 4,999.00, 2:1, gives 200 short, still 4,999.00) needs no other rule.
- **Waits for #62 and #190:** the engine has no short lots, so a split with a negative `qty_before` stays flagged `unsupported_type`. SH04 is written there.
- **Options:** a split of an option contract stays flagged `unsupported_type`, as today.

## `CALC_VERSION` 2 and the audit log

It goes from 1 to 2 in PR 3, the first one that changes a stored result. An account with a withheld split, such as P01 below:

| | Saved by version 1 | After the next rebuild |
| --- | --- | --- |
| Flag | t2, `unsupported_type` | None |
| Lots | None | t1: 150 shares, 750.75 |
| Closures | None | t1, t3: P&L 149.75 |
| `audit_log` | | One entry for the closure |

```json
before: null
after:  {"open_txn_id": "…", "close_txn_id": "…", "close_date": "2026-01-05", "security_id": "…",
         "realized_pnl": "149.750000", "currency": "USD", "calc_version": 2, "other_calc_version": 1}
```

- **One entry per closure that appears.** The new lot and the flag that goes away aren't logged, as decided in #202.
- **A split saved before the column existed** has `qty_before` null. It stays withheld, its flag's reason becomes `needs_review`, and nothing is logged. A normal re-import skips known rows, so the fix is to undo the import and import again.
- **Accounts that nobody rebuilds before #203:** nothing in the app writes to `transactions` yet, only tests do, so there are none. Afterwards, the next import or undo brings an account up to date (#202).
- **This gives an order:** PR 1 should be merged before #50 saves its first import. Then no row ever lacks the column.

## Golden files, written first

New folder `fixtures/lots/splits/`, P01 to P07, in the format of `fixtures/lots/stored/` plus a last column `qty_before`. PR 2 runs them through the engine, and PR 3 through `build_lots` and the database, from the same files. I checked the numbers with a throwaway script that uses the engine's rounding rules, not with the engine.

### P01: 2:1, and the holding period

| Txn | Date | Row | Amount |
| --- | --- | --- | --- |
| t1 | 2025-01-02 | buy 100 | 1,001.00 |
| t2 | 2025-06-02 | split, 100 before, +100 | |
| t3 | 2026-01-05 | sell 50 | 400.00 |

- Cost of the sale: 1,001.00 × 50 / 200 = 250.25. P&L **149.750000**, `long`. Counted from the split it would be `short`.
- Left: 150 of 200 shares, cost 750.750000 of 1,001.000000.

### P02: 1:10 reverse split after a partial sale

| Txn | Date | Row | Amount |
| --- | --- | --- | --- |
| t1 | 2025-01-02 | buy 10 | 50.00 |
| t2 | 2025-01-03 | buy 100 | 1,000.00 |
| t3 | 2025-02-03 | sell 50 | 750.00 |
| t4 | 2025-03-03 | split, 60 before, −54 | |
| t5 | 2025-04-01 | sell 1 | 180.00 |

- t3 closes t1 (150 − 50 = 100.00) and 40 shares of t2 (600 − 400 = 200.00). The closure keeps its 40 shares.
- t4: the 60 shares left of t2 become 6. The 40 sold count as 4, so `qty_open` is 10. t1 is closed and stays at 10 shares opened.
- t5: cost 1,000 × 1 / 10 = 100, P&L **80.000000**. Left: 5 shares, 500.000000.

### P03: a 3:2 split with a fraction, and less than one share

| Security | Rows | Result |
| --- | --- | --- |
| AAA | buy 5 for 50.00; split, 5 before, +2.5; sell 7.5 for 90.00 | 7.5 shares, still 50.00. P&L **40.000000** |
| BBB | buy 7 for 70.00; 1:10 split, 7 before, −6.3; cash of 65.00 for 0.7 | 0.7 shares, still 70.00. The lot closes completely, P&L **−5.000000** |

### P04: several lots, and the last one takes the remainder

Buy 1 share three times, for 10.00, 20.00 and 30.00 (t1, t2, t3). A 1:3 split, 3 before, −2 (t4). Sell 0.5 for 45.00 (t5).

| Lot | After the split | Closed by t5 | P&L | Left |
| --- | --- | --- | --- | --- |
| t1 | 0.33333333, cost 10 | 0.33333333, proceeds 30, cost 10 | 20.000000 | 0 |
| t2 | 0.33333333, cost 20 | 0.16666667, proceeds 15, cost 10 | 5.000000 | 0.16666666, cost 10.000000 |
| t3 | 0.33333334, cost 30 | | | 0.33333334, cost 30.000000 |

The shares add up to 1 after the split and to 0.5 at the end. The cost adds up to 60, then 40.

### P05: cash in lieu

| Txn | Date | Row | Amount |
| --- | --- | --- | --- |
| t1 | 2024-03-01 | buy 10 | 100.00 |
| t2 | 2025-03-03 | buy 5 | 60.00 |
| t3 | 2025-06-02 | 3:2 split, 15 before, +7.5 | |
| t4 | 2025-06-10 | sell 0.5, the cash in lieu | 5.00 |

- t1 becomes 15 shares and t2 7.5. t4 closes 0.5 of t1: cost 100 × 0.5 / 15 = 3.333333, P&L **1.666667**, `long`.
- Left: 14.5 shares for 96.666667 and 7.5 for 60.000000. Together 22 whole shares.

### P06: quantities that don't match

| Security | Rows | Result |
| --- | --- | --- |
| AAA | buy 100 for 1,000.00; split, **150** before, +150; sell 50 for 300.00 | `needs_review` on the split, nothing else. A ratio from our shares would have been 2.5 |
| BBB | buy 10 for 100.00 | Its lot is there as usual |
| CCC | split, 10 before, +10; buy 5 for 25.00 | `needs_review`: a split before the first purchase |
| DDD | buy 10 for 100.00; sell 10 for 120.00; split, 10 before, +10 | `needs_review`: a split with no open lots. The earlier P&L of 20.00 is withheld too |

### P07: two splits, and trades on the day of one

| Txn | Date | Order | Row | Amount |
| --- | --- | --- | --- | --- |
| t1 | 2025-01-02 | 1 | buy 10 | 90.00 |
| t2 | 2025-02-03 | 1 | 2:1 split, 10 before, +10 | |
| t3 | 2025-03-03 | 1 | buy 6 | 12.00 |
| t4 | 2025-03-03 | 2 | 3:1 split, 20 before, +40 | |
| t5 | 2025-03-03 | 3 | sell 40 | 100.00 |

- t4 comes before t3 although its number is higher. Otherwise we'd hold 26, not 20, and it would be flagged.
- t1 has 60 shares for 90.00. t5 takes 40: cost 60, P&L **40.000000**. Left: 20 shares for 30.000000, and t3's 6 for 12.000000.

### C05: the audit log

P01 again, in `fixtures/lots/changes/`. The made-up rule `withhold_splits` removes `qty_before`, which is what version 1 did. The closure goes from 149.750000 to `none`, and the existing test then runs it backwards, from `none` to 149.750000: the entry shown above.

### Existing golden files

| File | Change | Reason |
| --- | --- | --- |
| L03, `expected.flags.csv` and README | t2: `unsupported_type` becomes `needs_review` | The engine now knows splits, but this row doesn't say how many shares there were before. Still no lots |
| `changes/README.md`, C03 | One sentence. **No value changes** | Its split has no quantity, so it is still withheld |
| H08, `expected.holdings.csv` and README | ALDX: "left out: split" becomes matched, 1 share, 100.00 (PR 4) | Splits are compared now |
| F01 to F16, L01, L02, L04, L05, C01, C02, C04, S01 to S09 | None | |

## The Schwab check (`tools/schwab_check/`)

A PR of its own, the last one. Until then the tool passes no `qty_before`, so a split stays "not compared", exactly as now.

- `ours.py` passes the reader's `qty_before`. That alone makes splits compared.
- A split that doesn't fit gets its own reason, "split of a different number of shares", and stays "not compared". Split rows that don't pair up keep "split". A cash in lieu row still leaves its security out as "corporate action".
- `compare.py` needs no change: its second count adds up the transactions, and a split's change in quantity is one of them.
- `docs/schwab-check.md`: splits are compared, what the new reason means, and a ticker change with a split.
- **New golden case H15:**

| Ticker | Rows | Expected |
| --- | --- | --- |
| ELMX | buy 10 at 10.00 and 5 at 12.00; 2:1 split, 15 to 30; sell 4 for 30.00 | Matched: 26 shares, 140.00 |
| GUMX | buy 10 at 10.00; split, 20 to 40 | Not compared: split of a different number of shares |
| FIRX | buy 25 at 10.00; reverse split, 25 to 2; cash in lieu 45.00 | Not compared: corporate action |

Only the maintainer runs it on real files, after PR 4. Its results stay off GitHub, and I won't ask for them.

## The code

```python
# analytics/money.py
def allocate_qty(total: Qty, qtys: Sequence[Qty], whole: Qty) -> list[Qty]   # as allocate, 8 places

# analytics/lots/fifo.py
@dataclass(frozen=True, slots=True)
class Split:
    """The broker's shares before and after. Both are positive."""
    txn_id: str
    security_id: str
    trade_date: date
    seq: int
    qty_before: Qty
    qty_after: Qty

def match_fifo(events: Iterable[Trade | Split]) -> LotBook

class LotFlag:  # the two amounts may now be None; flag is "insufficient_lots" or "needs_review"
```

- `match_fifo` works through one security at a time, so a split that doesn't fit drops only that security.
- `StoredTransaction`, `ImportedTransaction` and the query in `rebuild.py` gain `qty_before`. In `StoredTransaction` it has no default, so no caller can forget it.
- `FlagRow.reason` gains `needs_review`. The database already allows it, without amounts.
- **No change to the API.** `openapi.json` stays as it is.

## Steps

Each PR has its own issue and branch, starts after the one before it is merged, and stops for the maintainer. Tests come first and must fail first.

**PR 1: keep the broker's quantity before a split** (`schema-change`)

- [x] Failing tests of the column: a split with 10 before and +10, one with −10 before and −10, and null are saved. Refused: `qty_before` on a buy, zero, without a quantity, NaN, and a position that ends at zero or changes side.
- [x] Failing test of the reader: S08 gives 5 (ELMX), 70 (BIRX) and 300 (ALDX), and null on every row that isn't a split. The expected values are in a new file, `S08/qty_before.csv`.
- [x] Migration 0015, then `ImportedTransaction.qty_before`, filled in `_split`.
- [x] `data-model.md`: the column. **Also the small fix:** move "Realized P&L changed by new lot rules" below the general audit log rules.
- [x] A note on #50 and #51: save the column, and merge this first.

*Added while building:* two pairs of rows for one ticker on the same day, such as cash and margin shares apart, go to review. Neither pair has all the shares before the split, and adding them up would be a guess.

**PR 2: splits in the engine.** Nothing calls it with a split yet

- [x] P01 to P07 and their golden test, which must fail on all seven.
- [x] Failing unit tests: a lot that rounds to zero is flagged, quantities of zero or below or with 9 decimals are refused, and the largest stored quantities keep every digit.
- [x] Two failing property tests. After any split, the lots add up to the broker's quantity and cost is unchanged. And a history with a 2:1 split gives the same proceeds, cost and P&L as one whose earlier quantities were doubled from the start.
- [x] `allocate_qty`, `Split` and `match_fifo`, until they pass. F01 to F16 don't change.
- [x] ADR-0010 sections 5 and 6, and the lot engine paragraph in `analytics-methodology.md`.

*Changed while building:* the engine uses `scale_qty(qty, after, before)` for one lot instead of `allocate_qty`, because the shares already sold need the same scaling.

**PR 3: use it for stored transactions** (`CALC_VERSION` 2)

- [x] C05, the new L03, and P01 to P07 through `build_lots`: failing first.
- [x] Failing unit tests of what stays flagged: no `qty_before`, no quantity, a negative one, an option, no security.
- [x] Failing database tests: P01 to P07 saved exactly, and C05 in `audit_log`, there and back. The tests of #202 start from version 1 explicitly, because the real version is now 2.
- [x] `stored.py`, `rebuild.py`, `version.py`. The Schwab check passes `None`, and H08 must not change.
- [x] `data-model.md`: `qty_open` after a split, and `needs_review`. Notes on #50, #55, #58, #62 and #194.

*Added while building:* a split row with an amount is flagged `needs_review`, because the engine would lose the money. Schwab's splits never have one.

**PR 4: compare splits in the Schwab check**

- [x] H15 and the new H08, failing first, then `ours.py` and `docs/schwab-check.md`.

*Changed while building:* the new reason also says "older history is probably missing". It isn't shown if a row in review already leaves the ticker out, because the missing shares may be in that row.

**Each PR:** `make golden`, `make lint-python test-python`, for PR 1 and 3 also `make migrations-check` on an empty throwaway database, then `/code-review`. Never merge.

## Size

| PR | Code | Tests | Fixtures | Docs | Total |
| --- | --- | --- | --- | --- | --- |
| 1. Column and reader | 40 | 70 | 5 | 30 | 145 |
| 2. Engine | 95 | 140 | 150 | 20 | 405 |
| 3. Stored transactions | 45 | 150 | 30 | 25 | 250 |
| 4. Schwab check | 15 | 30 | 40 | 20 | 105 |
| **Together** | 195 | 390 | 225 | 95 | **905** |

Without this file. The tests of #202 took twice the estimate, so 1,300 in total is possible. PR 2 is the one that can grow too large. If it passes 450, I stop and propose moving the property tests and P07 to a PR of their own.

## Left out

- Spin-offs, mergers, option contract adjustments and shares paid as a dividend
- Prices adjusted for splits
- **Quantities on past days (#69, #71):** `lots` holds today's shares only. A day before a split needs the shares of that day
- Changes of ticker or CUSIP (#58, #56), short lots (#62, #190), opening lots (#194), correcting a row (#55)
- The job that rebuilds every account (#203), and partial rebuilds (#201)

## Questions, with the suggested answers as approved

1. **May I add the column `qty_before`, as migration 0015?** Without it, a wrong ratio can't be noticed. No other pull request is open now, so the slot is free. The way without a migration is choice D, two transactions per split. **Suggested: yes, the column.**
2. **When our shares aren't the broker's, should the security show no lots at all, only the flag?** The other choice is to show the lots up to the split, which may already be wrong. **Suggested: yes, no lots,** and any difference counts, even 0.00000001.
3. **Is it enough for "cash in lieu handled" that a fraction with a known size is booked, while Schwab's rows without one wait in review?** Booking them needs the ratio, from you (#55) or from market data (#64). A guess could be wrong by a large part of a share's cost. **Suggested: yes.** The box in #61 is then ticked with that note, and #55 gets the Schwab case.
4. **Are four PRs fine, with a new task issue for each of the first three, and the last one closing #61?** **Suggested: yes.**
