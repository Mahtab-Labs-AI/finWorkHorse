# Plan: compare our holdings with Schwab's first (#186)

> Status: **waiting for the maintainer's approval.** No code until then.
> This changes the order and part of the content of [186-schwab-check.md](186-schwab-check.md). Where the two differ, this plan applies. The first PR adds a note about that to the old plan.
> PR #209 (#205) is merged. #186 stays open.

## Why it changes

The first plan compared sales with Schwab's realized gain/loss export, and then holdings. No such export is available for now, but a transactions file and a positions file are enough to compare holdings. So holdings come first, and the comparison of sales (#206) waits.

**Checked on 2026-12-25:** `main` is at 395aa23, with no open PRs. I tried the planned rules on made-up files. No migration is needed, and `api/` and `analytics/` don't change.

## What stays as approved

- Four counts (matched, explained, not compared, unexplained) and the percentage compared. If nothing was compared, the program never exits 0.
- `positions.csv` is always required.
- Several transactions files whose dates don't overlap, and the limits of 1,500 and 10,000 rows.
- The private folder outside every git repo, the optional private ticker list, `details.csv` only for the maintainer, and all privacy rules and tests.
- A security is left out completely if any row could make its lots wrong.
- A real bug becomes a golden case with invented numbers. The engine or an expected file is never changed just to make the numbers match.
- One PR at a time, and never merge. No average cost, splits or options here.

## The files

| File | Needed |
| --- | --- |
| `transactions.csv`, or `transactions-1.csv`, `transactions-2.csv` … | Yes |
| `positions.csv` | Yes |
| `realized.csv` | Optional. If it is there, `columns` checks it as it does today |
| `average_cost.txt` | Optional |

### A positions file without its title line

The title gives the account and the date. Without it:

| Check | How |
| --- | --- |
| **Layout** | The first line with text must be the headings, with Symbol, quantity and Cost Basis exactly once each |
| **Date** | A column "Snapshot Date" (YYYY-MM-DD) is needed. Every holding must have the same date, or the file is refused. If a file has a title too, both dates must agree. A file with neither is refused |
| **Account** | Nothing in the file shows it, so the program always prints "Check that all files are of the same account" |
| **All accounts** | An export of all accounts has one block per account, each with its own total line. So a file with more than one total line is refused |
| **Older than the transactions** | Refused, as today |
| **Newer than the transactions** | The program can't tell whether transactions are missing or there were none. It prints "Check that the transactions go up to the day of positions.csv", without any date |
| **Total line missing** | See question 2 |

### Column mapping

There is none here. An unknown layout is refused. Mapping columns belongs to the app (#50), and `api/importers/` isn't touched. The program uses `read_schwab()`, `COLUMNS`, `TRADES`, `JOURNAL` and `_ticker()` from there, so if #50 changes one of them, our tests show it.

## Comparing holdings

Each security is one line on our side: the open lots added up, unrounded. Schwab has one line per holding. If it shows a security twice, its lines are added up. The first rule that fits decides:

| # | If | Count | Kind in `details.csv` |
| --- | --- | --- | --- |
| 1 | Schwab's line can't be read, or its symbol isn't a ticker (an option, a bond, a preferred share) | Not compared | Unreadable, or not a ticker |
| 2 | The security is left out on our side | Not compared, on both sides | The reason, and Schwab's action name |
| 3 | The quantities differ, or only one side has the security | **Unexplained** | Quantity, or one side only |
| 4 | Schwab shows no cost | Not compared | No cost at Schwab |
| 5 | The costs are within one cent, ours rounded to cents | Matched | |
| 6 | Rounding the cost of each earlier sale to cents gives exactly Schwab's cost | Explained | Rounding of earlier sales |
| 7 | Anything else | **Unexplained** | Cost |

- **Our lines** are the securities with open lots, those that sold more than the files bought, and those left out. A security left out years ago still counts, so our percentage can be lower than Schwab's.
- **Sold completely on both sides:** no line. It would raise the percentage without checking any cost.
- **Adds up:** both totals are counted before comparing. Every security in the transactions must have a line or be sold completely, and every row must be read or on the review list. If not, no counts are printed.
- **A row that names no security** may have moved shares. The program then prints "Some rows don't say which security they belong to", and `details.csv` lists them.

### What can be proven without Schwab's realized lines

| Difference | First plan | Now |
| --- | --- | --- |
| Rounding | Explained | Explained, by rule 6 |
| Wash sale | Explained, by Schwab's disallowed loss | **Unexplained.** Our transactions can only suggest it |
| Shares from before the file | Explained, by Schwab's opened date | **Unexplained.** A transfer, a ticker change or a missing file looks the same |
| Other lots than FIFO | Explained, by Schwab's lines | **Unexplained.** Trying lots until the cost fits is a guess |
| Ticker change, merger | Unexplained, or left out if a row names the ticker | The same. The new and the old ticker each stay visible in their own line. The program never links them, even if quantity and cost are equal |

So on a real account, more lines will be unexplained than in the first plan. To help the maintainer look into them, `details.csv` adds **facts from our own transactions**. They never change a count:

- sold more than the files bought
- a sale at a loss, with a purchase of the same security within 30 days before or after it
- only in one of the two files

A line with "sold more than the files bought" is listed there even if its holding matches.

### The output

```
Schwab check. Counts only: safe to paste. (invented counts)
Holdings          Schwab     Ours
  Matched             31       31
  Explained            2        2
  Not compared         6        9
  Unexplained          1        1
  Compared           85%      79%
Closed lots: not checked
Every line is counted once: yes
```

The exit codes stay as they are: 0 something was compared and nothing is unexplained, 1 unexplained, 2 refused, 3 doesn't add up, 4 nothing compared, 5 crashed. In `compare`, lines that can't be read count as not compared and don't cause exit 2.

## What a holdings match proves

**It does check,** for each matched security:

- The quantity: the transactions are read completely enough to end at Schwab's number of shares.
- The total cost of the shares still held, with fees, and that FIFO leaves lots with that cost.

**It doesn't check:**

- The gain or loss of any single sale.
- Short or long term.
- Wash sales: which losses Schwab disallowed.
- Securities that were sold completely.
- The purchase date and cost of each lot. The positions file has only the total, so two lots with the same cost per share can be swapped without a difference.
- Purchases and sales that are both missing and cancel out.

### Gate M1

`docs/planning.md` says: "Cost basis matches the broker on real accounts". The first plan asked for zero unexplained differences after #61, #62, #192, #193 and #194. Two things change:

- Holdings can cover the cost basis of what is still held, but no gains.
- **Zero unexplained may be out of reach** with these two files: one wash sale or hand-picked lot is enough. #194 will help with shares from before the file.

What this means for the gate is the maintainer's decision: question 4.

## What happens to the parts of #209 for realized files

They stay as they are: `read_realized()`, its data classes, `same_account()` and their tests. They run only if `realized.csv` is in the folder. They read the public made-up samples of 2018 and 2026 (schwab-mcp), and #206 needs them later. Removing them would mean reviewing them again. If #206 is dropped for good, they go too.

`compare` runs the same checks on the folder as `columns`, so they move into one shared function.

## Golden cases, written first

**On hold with #206:** C01 to C17 of the first plan, because each one compares sales. The rules for wash sales, older shares and other lots also belong to #206 now. The new cases have no realized file, so #206 won't change what they expect.

**New, for #207:** `fixtures/lots/schwab/H01` to `H13`, each with its input files and `expected.holdings.csv`. All numbers and tickers are invented. For H01 to H06, I ran the purchases and sales through today's engine, and it gives the figures shown for our side.

| ID | Case | Expected |
| --- | --- | --- |
| H01 | Buy 10 for 100.00, sell 4: we hold 6 at 60.00, like Schwab. A second security was bought and sold completely | Matched; no line for the second |
| H02 | Buy 10 for 100.00 and 10 for 200.00, sell 15: 5 left at 100.00 | Matched: FIFO |
| H03 | Buy 8 for 10.03, sell 1 six times. Our 2 shares cost 2.5075. Three securities, where Schwab shows 2.52, 2.53 and 2.54 | 2.52 matched; 2.53 explained, because each sale rounds to 1.25; 2.54 unexplained |
| H04 | Buy 4 for 44.00, sell for 36.00, buy 4 for 40.00; Schwab's cost is 48.00 | Unexplained, with the fact about a sale at a loss |
| H05 | Buy 10 for 100.00 and 10 for 200.00, sell 10, then 5; Schwab sold the second lot first and shows 50.00, we have 100.00 | Unexplained |
| H06 | (a) Buy 10, sell 10, and Schwab still holds 10. (b) Buy 10, sell 15, and Schwab holds none. (c) Sell 5, then buy 10 for 100.00; Schwab shows 10 at 100.00 | (a) and (b) unexplained, on one side each. (c) matched, and listed as sold more than bought |
| H07 | Buy 10 of one ticker for 100.00; Schwab holds 10 of another at 100.00. In a second pair, a merger row names the old ticker | First pair: both unexplained, not linked. Second: the old one is not compared, the new one unexplained |
| H08 | A split, a reinvested dividend, a return of capital, a merger, shares moved between accounts, an option trade, an assigned put with its shares, a bond, a preferred share, and one ordinary stock | Each is not compared, with its reason. The stock matches, and so does the one that only had an option trade |
| H09 | Schwab's cost is `--` or `Incomplete`: once with equal quantities, once with different ones | Not compared; unexplained |
| H10 | Schwab's cost is 90.00 where ours is 100.00; and 9 shares where we have 10 | Both unexplained |
| H11 | One ticker in `average_cost.txt` whose figures would fail, and one that isn't | Not compared; matched |
| H12 | Two transactions files, and a row in the newer one with an "as of" date in the older one's range | Matched |
| H13 | H01 with a positions file without its title line, with "Snapshot Date" | The same as H01 |

A property test shuffles the lines and splits the transactions into files at random days: the counts must stay the same, with each line counted once.

## Issues and pull requests, in this order

The sizes are code and tests, without golden files and docs. My earlier estimates were too low, so these include some room.

| PR | Issue | Content | Lines |
| --- | --- | --- | --- |
| 1 | **New** | **Accept the two files.** `realized.csv` optional, and a positions file without its title line, with the checks above. Then the maintainer can already run `columns` on the two files, before more is built on their layout | about 180 |
| 2 | #208, smaller | **Build our lots.** `ours.py` from commit 38a4003, with the changes listed on #208, without the several realized files. New: a symbol that isn't a ticker, such as a bond's, leaves out that symbol instead of counting as a row without a security | about 330 |
| 3 | #207, larger | **Compare holdings.** H01 to H13, `compare.py`, the four counts, the adds-up check, `--details`, the guide `docs/schwab-check.md`, and the command in `AGENTS.md`. ADR-0010 section 5 gets rule 6 | about 500 |
| On hold | #206 | **Compare sales,** when a real realized file is available: C01 to C17, several realized files, wash sales, older shares and other lots | not estimated again |

PR 3 is over the 400 lines. Counts without `details.csv` can't be looked into, so I'd keep them together. If the maintainer prefers two, `--details` and the guide become a PR of their own.

After each PR I give its number and stop. The next one starts only when the maintainer says so:

- **After PR 1:** the maintainer runs `columns`. PR 2 needs a known layout.
- **After PR 3:** the maintainer runs `compare`. I record the four counts on #186.

**Changes to issues, once this plan is approved:** create the new one; move the several realized files from #208 to #206; replace the criteria of #207; mark #206 as on hold.

## Verification

As in the first plan, for each PR: the new tests fail first; then `make golden`, `make test` and `make lint` pass; the existing lot cases pass unchanged; every command is run on the made-up cases and its output is read for anything private; `/code-review` runs before the PR opens.

New privacy tests: marker words in a file without a title, in the "Snapshot Date" column and in every field of `details.csv`. None may appear in the output.

## Questions

**1. Do the two files still fit together?** Are the quantities, costs, dates and tickers unchanged, or at least changed in the same way in both files? And do the tickers still look like tickers, with one to five capital letters? If only one file was changed, a difference says nothing about our lots. *Please answer only yes or no, without examples.*
Suggested answer: check this first. If the answer is no, the comparison has to wait for files that fit together.

**2. Does the first column of `positions.csv` say "Account Total" or "Positions Total" in one of the last lines?** The program refuses a file without that line today, because it may be cut off.
Suggested answer: if there is no such line, accept the file and print "Check that positions.csv has all your holdings". This is safe, because a missing holding shows as unexplained and never as a match.

**3. Is the stricter rule for rounding right?** The approved rule allows one cent for each line added. The positions file has only one total per holding, so with many sales that rule could hide a real error of several cents. Rule 6 accepts a larger difference only if rounding each earlier sale gives exactly Schwab's cost.
Suggested answer: yes.

**4. What should gate M1 need, now that sales can't be compared?**
- **A.** M1 waits until sales are compared too (#206). This is the safest choice, but it blocks the gate for an unknown time.
- **B.** M1 can pass on holdings alone. The check is run again after #61, #62, #192, #193 and #194, every bug is fixed, and the maintainer looks into and accepts each line that is still unexplained or not compared. `docs/planning.md` then says that gains per sale, short or long term and wash sales haven't been compared with the broker, and #206 stays open.

Suggested answer: B. It fits the gate's own words, "cost basis matches the broker", and says openly what is missing. It can also wait until the first real counts are known.
