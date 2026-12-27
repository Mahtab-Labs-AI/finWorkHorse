# Golden files for splits

Hand-computed, synthetic cases of what a split does to open lots (#61, ADR-0010 sections 5 and 6). Run
them with `make golden`. A golden file changes only with a reason here and in the PR.

They run through the engine alone, through `build_lots` and through the database (#248).

The files have the format of [stored](../stored/README.md). `transactions.csv` has one more column:
`qty_before`, the broker's shares before a split, whose `qty` is only the change.

| Case | What it proves |
| --- | --- |
| P01 | 2:1. The sale costs 1,001 × 50 / 200 = 250.25. It is long term, because the holding period counts from the purchase and not from the split |
| P02 | 1:10 after a partial sale. `t2` has 60 shares left, which become 6, and its 40 sold shares count as 4, so it opened with 10. `t5` costs 1,000 × 1 / 10 = 100. The earlier closure keeps its 40 shares, and the closed lot `t1` its 10 |
| P03 | `AAA`: 3:2 gives 7.5 shares, still for 50.00. `BBB`: 1:10 leaves 0.7 shares, still for 70.00, and the cash for them closes the lot |
| P04 | Three lots of 1 share share 1 new share: 0.33333333, 0.33333333, and the remainder of 0.33333334 for the newest. The cost adds up to 60, and to 40 after the sale |
| P05 | Cash in lieu is a sale of the fraction. It closes 0.5 of the oldest lot, at 100 × 0.5 / 15 = 3.333333, and is long term. 22 whole shares are left |
| P06 | Splits that don't fit our shares: too few (`AAA`), before the first purchase (`CCC`), after everything was sold (`DDD`). Each has one flag and nothing else, and `BBB` isn't affected. With our 100 shares instead of the broker's 150, `AAA` would have looked like a 5:2 split |
| P07 | Two splits. `t4` comes before the purchase `t3` of its date, although its `seq` is higher. 60 of the 66 shares cost 90, so the sale of 40 costs 60 |
