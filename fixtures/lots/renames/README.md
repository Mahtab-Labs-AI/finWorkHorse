# Golden files for ticker changes

Hand-computed, synthetic cases of what a confirmed ticker change does to lots (#58, ADR-0010 section 6).
Run them with `make golden`. A golden file changes only with a reason here and in the PR.

The files have the format of [splits](../splits/README.md), with these differences:

- `changes.csv` has the changes that the user confirmed. `first_day` is the first day under the new ticker.
- `expected.lots.csv` also has `security_id`: the ticker that the lot is under now.
- T15 and T17 to T19 have `option_right` instead of `qty_before`: `P` for a put, `C` for a call.
- T16's `changes.csv` has `other_company`: the transaction that the user confirmed to be about another company.

| Case | What it proves |
| --- | --- |
| T01 | The lots go on under the new ticker. The sale takes the 100 old shares first, and they are long term, because the holding period counts from the purchase |
| T02 | A delisted stock trades on under another ticker. The sale before the change keeps its P&L of 20.00. The one after it costs 100 × 3 / 10 = 30.00 |
| T03 | Two changes in a row: both purchases end up under the last ticker |
| T04 | A reused ticker. `BBB` was one company before 2025-02-03 (now `CCC`), and is another one from 2025-07-01 (before that `AAA`). A third company uses `AAA` later. None of their shares are mixed |
| T05 | A reverse split under the new ticker on the first day. The older shares count as `BBB`, so the split finds the broker's 150 |
| T06 | `BBB` was traded before the first day, so it was another company, or the day is wrong. `BBB` has no lots. `CCC` isn't affected |
| T07 | A sale under the old ticker on the first day stays there. No shares are left under it, so all 4 are missing |
| T08 | Two tickers can't become one: that is a merger. `t1` came to `CCC` first, and is flagged |
| T09 | A split under the old ticker on the first day may be about the shares that have just moved. `BBB` has no lots, instead of 138 shares where the broker has 3. With 2025-06-03 as the first day, the result is that of T05 |
| T10 | Nothing was traded under the new ticker yet |
| T11 | T09 with the split a day later. `AAA` has no shares, not 150, so the split may still be about those that moved |
| T12 | Another company uses `AAA` now, and its split finds its own 20 shares. `BBB` isn't affected |
| T13 | T06 with a second change. `t1` was another company's `BBB`, which must not be forgotten when `BBB` becomes `CCC` |
| T14 | Shares transferred in under `AAA` later are like a purchase, so `BBB` isn't affected. `AAA` has no lots, as after every transfer |
| T15 | T14 with an assigned put, which brings 100 `AAA` in as a purchase of its own |
| T16 | A payment under `AAA` after all its shares were sold could be about those that moved. The user confirmed that it isn't, so `BBB` keeps its lots. Without that it has none |
| T17 | T15 with the put sold before the change and its shares booked under `BBB`. Their cost of 900.00 lacks the premium of 150.00, so `BBB` has no lots |
| T18 | The same with an assigned call. The new company's 100 `AAA` could have been sold, but the sale is under `BBB`, and its gain lacks the premium |
| T19 | A put written on `AAA` and bought back under `BBB`. These are two contracts for us, so both are flagged and get no lots. The shares move to `BBB` as usual, and the option on `CCC` has its lot |

Changed in #290: in T17 and T18 the sale that opened the option (`t2`) is flagged `ticker_change` and no
longer `unsupported_type`. Such a row is supported now, and the ticker change is what stops it.
