# Holdings compared with Schwab's: golden files

Hand-computed cases for `python -m tools.schwab_check compare` (#207), specified in
[the plan](../../../docs/plans/186-schwab-holdings.md). Run them with `make golden`. **Every number,
date and ticker is made up.** An expected file changes only with a reason in the PR.

Each case has the files that a private folder would hold, in Schwab's layout, and
`expected.holdings.csv`: one row per security, on both sides.

- `schwab_lines` are the lines of `positions.csv`, from the top of the file.
- `our_lines` is 1 if our side has the security, else 0.
- Our cost isn't rounded. Our figures are empty for a security that is left out.

| ID | What it shows |
| --- | --- |
| H01 | A partial sale matches. A security that was sold completely has no line |
| H02 | FIFO: the oldest shares are sold first |
| H03 | Our 2 shares cost 10.03 - 6 x 1.25375 = 2.5075. Schwab's 2.52 is within a cent of 2.51. Rounding each sale to 1.25 leaves 2.53. Nothing explains 2.54 |
| H04 | A wash sale: Schwab adds the loss of 8.00 to the new shares. Only a fact hints at it |
| H05 | Schwab sold the newer lot first, so 5 shares at 10.00 are left there, and 5 at 20.00 here |
| H06 | Shares from before the file: only at Schwab, sold more than bought, and a holding that still matches |
| H07 | A ticker change is never linked, not even with equal figures. If a row names the old ticker, that one is left out |
| H08 | The reasons for leaving out a security. An option trade alone leaves the shares in, and so does a split that fits: 10 shares of `ALDX` for 100.00 become 1, still for 100.00. It was left out until splits were compared (#61) |
| H09 | Schwab shows no cost. Different quantities still count as unexplained |
| H10 | A wrong cost and a wrong quantity |
| H11 | A ticker in the private list, whose cost would be wrong |
| H12 | Two files, and a sale posted in the newer one with a date in the older one's range |
| H13 | H01 with a positions file without its title line |
| H14 | A spin-off names only the new company. The parent stays in with its old cost, so it is unexplained |
| H15 | Splits. `ELMX`: 15 shares for 160.00 become 30, and the 4 sold cost 100 x 4 / 20 = 20.00, so 26 are left for 140.00. `GUMX`: Schwab split 20 shares and we have 10, so older history is probably missing. `FIRX`: cash in lieu without a quantity can't be booked, so it waits in review |
| H16 | Confirmed ticker changes. `OAKX`: 10 bought as `ELMX` for 100.00 and 5 for 60.00. The 4 sold cost 40.00, so 11 are left for 120.00. `YEWX`: 30 `FIRX` for 300.00 become 3 on the first day of the new ticker |
| H17 | H16's changes, but a row in review names each old ticker. The lots may lack shares, so both tickers of each change are left out |
| H18 | The first day is after the first purchase of `OAKX`. The figures would be equal, but the change doesn't fit |
| H19 | No row names `OAKX` yet, the usual case for someone who only held the shares |
