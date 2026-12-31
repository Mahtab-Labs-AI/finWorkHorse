# Golden files for changed lot rules

Hand-computed, synthetic cases of what `audit_log` must hold when new lot rules replace saved closures
(#241, ADR-0010 section 8). The new rules are made up, in `tests/golden/changed_rules.py`; the real
ones don't change. Run them with `make golden`; #202 runs them through the database too. A golden file
changes only with a reason here and in the PR.

- `transactions.csv` has the format of [stored](../stored/README.md).
- `expected.log.csv` has one row per logged closure, with its realized P&L before and after. `none`
  means that there was no closure, and `unknown` that its P&L is null.

## C01: `last_first` sells the newest lot of a date first

A sale of `AAA` brings in 15.00 a share on Feb 3 (`t3`) and 16.00 on Feb 4 (`t4`).

| Lot, sale | Old: proceeds − cost | New: proceeds − cost | Logged |
| --- | --- | --- | --- |
| t1, t3 | 10 shares: 150 − 100 = 50 | 5 shares: 75 − 50 = 25 | changed |
| t2, t3 | 5 shares: 75 − 60 = 15 | 10 shares: 150 − 120 = 30 | changed |
| t1, t4 | no closure | 5 shares: 80 − 50 = 30 | new |
| t2, t4 | 5 shares: 80 − 60 = 20 | no closure | gone |
| t5, t7 | 10 shares: 100 − 100 = 0 | 5 shares: 50 − 50 = 0 | no: only quantity and cost changed |
| t6, t7 | 5 shares: 50 − 50 = 0 | 10 shares: 100 − 100 = 0 | no |
| t8, t9 | 70 − 50 = 20 | the same | no |

The total of `AAA` is 85.00 under both rules, so a total alone would hide all four changes.

## C02: `last_first` moves 0.000001

Three shares that cost 30.00 each are sold for 100.00. Each lot gets 33.333333, and the last one
matched takes the remainder, 33.333334: `t3` under the old rules, `t1` under the new ones.

## C03: `ignore_splits` releases the closures of a flagged security

Today the split withholds `AAA`, so the account has a flag and no lots or closures. Without it, `t3`
gains 60 − 40 = 20 and `t4` 60 − 60 = 0. The zero is logged too: a closure that wasn't there appears.
Splits are supported since #248, but this one has no quantity, so it still withholds `AAA`.

## C04: `free_is_unknown` makes a P&L unknown

`AAA` was received for 0.00, so today its sale gains 50 − 0 = 50. Under the new rules its basis is
unknown, and so is its P&L. `BBB` gains 70 − 50 = 20 under both.

## C05: `withhold_splits` takes back what the support for splits gave

The transactions are P01 of [splits](../splits/README.md), with its column `qty_before`. Version 1 of the
real rules withheld every security with a split, and this rule does the same by removing `qty_before`.
The closure of 400 − 250.25 = 149.75 goes away. Run backwards, it is what an account saved by version 1
logs at its next rebuild (#248).

## C06: `withhold_options` takes back what the support for options gave

Version 3 of the real rules withheld every option, and this rule does the same. The put written for 199.35
expired, so its P&L was 199.35 − 0 = 199.35. One of three calls that cost 601.96 was sold for 249.35:
249.35 − 200.653333 = 48.696667. Both closures go away. Run backwards, it is what an account saved by
version 3 logs at its next rebuild (#290): two closures that weren't there before.
