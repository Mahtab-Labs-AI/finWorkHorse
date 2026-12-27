# Schwab import golden files

Made-up files in the layout of Schwab's transactions export, read by `api/importers/schwab.py`. No
row, amount or company comes from a real account. A golden file changes only with a reason in the PR.

- `input.csv` is the export: newest row first. Line 1 is the header.
- `transactions.csv` is what must be read, in order. `lines` are the lines it came from; a split
  uses two. Numbers are written as Schwab gives them, with the stored signs. `broker_label` is the
  Action as Schwab wrote it; a split has the action of the new shares' line.
- `qty_before.csv` (S08 only) has the shares before each split: the old shares' row, without its minus
  sign. No other row has a value.
- `review.csv` lists every other line, with the reason it needs a person.

| Case | Covers |
| --- | --- |
| S01 | Buys and sells, with and without fees, a class share, thousands separators |
| S02 | Dividends of each kind, interest and its correction, return of capital |
| S03 | Cash moved in and out, and a fee |
| S04 | Options, which wait for a sample of Schwab's option rows |
| S05 | A row dated "posted as of effective" |
| S06 | Several trades on one day |
| S07 | Reorganizations, a bond, and an action the importer doesn't know |
| S08 | Forward and reverse splits, two on one day, a trade on the day of a split, and a split without its second row |
| S09 | Amounts checked against quantity x price and fees: a half-cent, one cent off (read), two cents off (review) |
