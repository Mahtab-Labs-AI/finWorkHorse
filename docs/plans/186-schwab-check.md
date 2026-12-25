# Plan: compare our lots and realized P&L with Schwab's, part 1 (#186)

> Status: approved by the maintainer on 2026-12-25, with changes that are worked in below. **Only PR 1 may start.**
> Copied here from plan mode when it was approved.
> Four PRs, one at a time, each with its own issue: #205, #208, #206, #207. #186 stays open.
> **Holdings are compared first (2026-12-25).** [186-schwab-holdings.md](186-schwab-holdings.md) changes the order and part of the content. Where the two differ, that plan applies. PR 2 here (#206) is on hold.
> **Changed on 2026-12-25:** PR 1 came to 993 lines, so the maintainer split it. `ours.py` has its own PR (1b, #208).

## Context

Gate M1 needs our cost basis to match the broker. The lot engine passes its synthetic cases, but nobody has compared it with real Schwab figures. #186 does that for a real account. This part covers stocks, ETFs and funds. Splits (#61) and options (#62) aren't built, so those securities are only counted.

The result is a small program that the maintainer runs on their own machine. It prints counts that are safe in a public issue. The details go to a private file next to their Schwab files.

**Checked on 2026-12-25:** the worktree is at the latest `origin/main` (f95cb75), there are no open PRs, and no other branch does this work. No migration is needed. I found no bug in the engine or the reader.

## Decided by the maintainer (2026-12-25)

- **Paths:** `tools/schwab_check/`, `tests/`, `docs/schwab-check.md`, one line in `AGENTS.md` and this plan may be touched, besides `fixtures/lots/` and ADR-0010. `api/` and `analytics/` don't change.
- **Combined lines:** a total over several lines must also be within one cent to match. If it is off by more, but by no more than one cent for each line, it is "rounding over several lines", which is neither a match nor a bug.
- **Output:** four counts, matched, explained, not compared and unexplained, and the percentage compared. The kinds go only in `details.csv`. If nothing was compared, the program never exits 0.
- **Average cost:** an optional private list of tickers leaves those securities out as not compared. Average cost itself isn't built here (#60). The output never says that the list exists or was used.
- **Several transactions files** are accepted if their dates don't overlap.
- **Several realized gain/loss files** are accepted too (*added after the review of PR 1*). Overlaps and gaps are refused, by the date range in each file's title line.
- **`positions.csv` is always required** (*added after the review of PR 1*).
- **"Shares from before the file"** needs proof from Schwab's own dates. A ticker change or a merger can look the same, so anything else is unexplained.
- **The data folder** may not be inside any git repo or worktree.
- **Never change the engine or an expected file just to make the numbers match.**
- **One PR at a time:** give the maintainer its number, then stop. Never merge. #61 and #62 come first if they compete for the same session.
- **Finishing part 1 doesn't pass gate M1** (see the end).

## Where the code lives

| Way | For and against |
| --- | --- |
| **`tools/schwab_check/` (chosen)** | It may import both `read_schwab()` and `build_lots()`, it gets the same type, lint and float checks, and it isn't part of the app |
| `analytics/reconciliation/` | Meant for the product's reconciliation page (#72), and it can't import the reader. #72 can take over the matching later if it fits |
| A script outside the repo | No review and no tests, so nobody could trust its counts |

It reuses `read_schwab()`, `build_lots()`, `read_lines()`, `money()`, `quantity()`, `us_date()` and `install_context()`. It uses no database and no network.

| File | Job |
| --- | --- |
| `folder.py` | Find the files, and refuse an unsafe folder |
| `files.py` | Read Schwab's realized gain/loss and positions files, or refuse them |
| `ours.py` | Transactions files → our lots, closures and flags, and the securities to leave out |
| `compare.py` | Match both sides and give every line one kind |
| `report.py` | The counts, the adds-up check and `details.csv` |
| `__main__.py` | The commands and the safe error messages |

## How the maintainer runs it

`<folder>` is one private folder, outside every git repo, with these files:

| File | Needed |
| --- | --- |
| `transactions.csv`, or several: `transactions-1.csv`, `transactions-2.csv` … | Yes |
| `realized.csv`, or several from PR 1b on: `realized-1.csv`, `realized-2.csv` … | Yes |
| `positions.csv` | Yes, always |
| `average_cost.txt`: one ticker per line | Optional |

From the repo folder, **in an ordinary terminal, not in a Claude session and not with `!`:**

```
uv run python -m tools.schwab_check columns <folder>             # is the layout known?
uv run python -m tools.schwab_check compare <folder>             # the counts
uv run python -m tools.schwab_check compare <folder> --details   # also write details.csv there
```

**An unsafe folder is refused.** The program resolves links, then looks for `.git` in the folder and in every folder above it. `.git` can be a folder (a repo) or a file (a worktree). Files in the folder that are links are refused too, and so is any other file or folder in it, because an export that wasn't renamed would be missed. `details.csv` and hidden files are ignored.

## What to export from Schwab

The menu names come from third-party guides, so they may differ a little. `docs/schwab-check.md` will hold these steps.

1. Choose a time with no trades still pending, such as a weekend. Export everything on the same day, for **the same single account**.
2. **Transactions:** Accounts → History → Transactions. All types, no symbol filter, the longest range offered. Export as CSV.
3. **If a file has 1,500 or 10,000 rows, or is empty, it may have been cut off,** and the program refuses it. Export shorter ranges instead: each one starts the day after the one before it ended. Write the ranges down and check that no day is missing or in two files. If one range had no activity, make it part of the next one.
4. **Realized gain/loss:** Accounts → History → Realized Gain/Loss. From the start of the oldest transactions range to today. Show the **lot details**, not the summary, and export as CSV. The limits of step 3 apply here too. If you export several ranges, each one starts the day after the one before it ended.
5. **Cost basis of what is still held:** Accounts → Positions, the one account, Export. It has one line per holding.
6. Rename the files as above. Don't open and save them in a spreadsheet first, because that can change dates and numbers.

**How far back:** as far as Schwab allows. Third parties say about four years; I found no Schwab page that states it.

**The program can't see a gap between two files,** because a transactions file doesn't state its range. A gap that matters shows up as unexplained lines.

## Checks on the transactions files

- Files are put in order by the dates on which Schwab posted the rows. The newest date in one must be before the oldest date in the next. A shared day is an overlap, and is refused.
- A file with exactly 1,500 or 10,000 rows is refused, and so is an empty one or one with only headings. The same goes for the realized gain/loss files.
- A row posted in one file can have an earlier "as of" trade date that falls in the range of the file before it. So `ours.py` numbers the rows within each trade date again over all files: splits first, then older file before newer, then the reader's own order. Otherwise `build_lots()` would refuse two rows with the same date and number.

## Checks on the realized gain/loss files (PR 1b)

- The title line gives each file's range. In order of date, each range must start the day after the one before it ended. A shared day is an overlap and a missing day is a gap: both are refused.
- All the files must be of the same account, as far as their titles show it.
- Until PR 1b, only one `realized.csv` can be read.

## The layout of Schwab's files

We have no sample. All of this comes from public projects, not from Schwab.

| File | What I found | Source | How sure |
| --- | --- | --- | --- |
| Realized gain/loss, lot details | A title line with the account and the dates, then 25 columns: Symbol, Name, Closed Date, Opened Date, Quantity, Proceeds Per Share, Cost Per Share, Proceeds, Cost Basis (CB), Gain/Loss ($), Gain/Loss (%), Long Term Gain/Loss, Short Term Gain/Loss, Term, Unadjusted Cost Basis, Wash Sale?, Disallowed Loss, Transaction Closed Date, Transaction Cost Basis, and six more "Transaction" gain columns. One line per closed lot. Older files say "Cost Basis" | [schwab-mcp's notes](https://github.com/dterei/schwab-mcp/blob/main/docs/schwab-exports.md), based on real exports up to July 2026, and [net_alpha's](https://github.com/chen-star/net_alpha) parser | Good |
| Positions | A title line with the account and date, then a table with Symbol, Description, Qty (Quantity), Price, Mkt Val (Market Value), Cost Basis, Security Type and others; a cash line and an "Account Total" line at the end. The columns and their order differ between versions | A made-up sample in [holdview](https://github.com/ourarash/holdview) and an older layout in [beancount-import](https://github.com/jbms/beancount-import) | Fair |

**Assumed, and tested by the comparison itself:**

- "Closed Date" and "Opened Date" are trade dates, as in our lots.
- "Proceeds" is after fees and "Cost Basis" includes fees. One sample supports this.
- On a wash sale, "Gain/Loss ($)" is either proceeds − cost + disallowed loss, or plain proceeds − cost. Public samples show both.
- The meaning of "Unadjusted Cost Basis" and "Transaction Cost Basis" isn't documented. They are used only as evidence of a wash sale, never for a match.

If one of the first two is wrong, almost everything shows as unexplained, not as matched.

**Confirming it safely.** `columns` prints the headings it knows. For one that it doesn't know, it prints only "unknown heading in column 7", because a title line can hold a name or account number. The maintainer then reads that one heading on their own screen and passes on just that heading.

**Refusing.** The realized file needs its title line and exactly the 25 known headings. The positions file needs its title line, one account, and each column we use exactly once. Anything else is refused with a fixed message. So is a positions file without its total line or older than the last transaction, a realized file with no dates in common with the transactions, or two files whose account endings differ. The program doesn't show the endings. If a title has no ending, such as a nickname, it asks the maintainer to check the account. It always asks that for the transactions files, because they don't name their account. A file of all accounts is refused, such as "All Brokerage Accounts".

## Securities that are left out: "not compared"

A security is left out completely if any row could make its lots wrong. Its transactions aren't given to `build_lots()`, and its lines on both sides count as not compared.

| Cause | Effect |
| --- | --- |
| A split that the reader understood, or a return of capital | Left out by `build_lots()` already |
| Any row on the reader's review list that names a ticker, such as a reinvested dividend, a merger, an unreadable buy or an unknown action | Leaves out that ticker. **This is new here**, because `build_lots()` never sees those rows |
| An option trade or expiry | Leaves out the option only |
| An option assigned or exercised | Leaves out the option **and** its underlying shares, whose cost depends on the premium (ADR-0014) |
| Listed in `average_cost.txt` | Leaves out that ticker |

`details.csv` lists each of these securities with its ticker, every reason, and Schwab's action name if a row caused it. It also lists the review rows whose security can't be read, such as one with a CUSIP: they can't be tied to a ticker, so the result may be incomplete.

Every other security with a readable ticker is given to the engine as a `stock`. The reader accepts only tickers, and the lot rules are the same for stocks, ETFs and funds.

## Matching

1. **Dates.** Only sales that both sides cover are compared. The rest is not compared.
2. **Group** both sides by security, closed date and opened date. This works when either side splits a sale into more lines, because Schwab's lines don't say which sale they belong to.
3. **Pair single lines** in a group first: same quantity, and proceeds, cost and gain each within one cent after rounding ours to cents.
4. **Add up what is left** in the group on each side. Our side is added unrounded, then rounded. If the quantities are equal, compare the totals.
5. **If the quantities differ, the two sides sold different lots.** Then compare everything left for that security and closed date, including shares that we couldn't match to a lot. Quantity and proceeds must agree, and the reason must be proven as in the next table.
6. **Holdings (PR 3):** our open lots are added up per security and compared with Schwab's one line per holding: quantity exactly, cost within one cent, with the rule for combined lines.

## Kinds, and the count they belong to

A kind is given only when the numbers prove it. If any line in a compared set isn't proven, the whole set is **unexplained**. The kind is shown only in `details.csv`.

| Count | Kind | Proof needed |
| --- | --- | --- |
| **Matched** | Within one cent | Quantity equal; proceeds, cost and gain within one cent; same holding period |
| **Explained** | Rounding over several lines | As decided above |
| | Wash sale | Schwab's lines for the security show a disallowed loss, and our figures match Schwab's before the adjustment |
| | Shares from before the file (PR 3) | A Schwab line for the security has an opened date before our oldest transaction, and Schwab's holding + all sales − all purchases is above zero. Every other Schwab line in the set was also opened before that, or its cost matches our purchase of that date |
| | Other lots than FIFO, such as hand-picked lots (PR 3) | The history is complete: Schwab's holding + all sales − all purchases is zero. Each Schwab line's cost matches our purchase of its opened date, and by Schwab's own lines an older purchase still had shares left at this sale or an earlier one |
| **Not compared** | Left out | One of the causes in the section above |
| | No cost at Schwab | Schwab shows `--`, `N/A`, `Missing` or `Incomplete` |
| | Not a ticker, outside the dates, or a Schwab line that can't be read | |
| **Unexplained** | Holding period | The money matches, but short or long term differs. No proven reason, so it counts here |
| | Unexplained | Everything else, including a sale found on one side only |

If the lots differ but Schwab's own choice was FIFO, that is unexplained, because it could be a bug in our engine.

**Holdings** use one check for wash sales and for other lots: our purchases + disallowed losses − the cost of the lots Schwab closed = Schwab's cost basis, allowing one cent per Schwab line added. This only names a difference; it never makes a match.

**Known limits, all counted as unexplained:**

- **A holding from before the file, if none of its old shares were sold.** The positions file has no purchase dates, so nothing from Schwab proves it. #194 solves this with opening lots.
- A wash sale caused by a purchase in another account.
- A security that uses average cost but isn't in the private list.
- **After PR 2 only:** shares from before the file, and other lots than FIFO. Their proof needs the comparison with the positions file, which PR 3 adds. So the first run can show more unexplained lines than the final one.

## The output

```
Schwab check. Counts only: safe to paste. (invented counts)
Closed lots       Schwab     Ours
  Matched            210      214
  Explained           15       15
  Not compared         4        5
  Unexplained          1        1
  Compared           98%      97%
Holdings          Schwab     Ours
  Matched             31       58
  ...
Every line is counted once: yes
```

- **Schwab** counts its lines. **Ours** counts closures, sales that found too few shares, and the sales of securities that were left out. For holdings, ours counts open lots and the left-out securities that still have shares by our transactions.
- **Compared** is matched + explained + unexplained, as a share of all lines. It is rounded down, so 100% means all of them.
- **Adds up:** the totals are counted from the files and from `build_lots()` before matching. The four counts must equal them on both sides. Every sale in the transactions files must be in our side's lines, and every row must be either read or on the review list. If not, no counts are printed.
- `average_cost.txt` is never mentioned. Its securities are simply part of "not compared". If the list itself can't be read, the message is the general one: "A file in the folder can't be used. See the guide."

| Exit | Meaning |
| --- | --- |
| 0 | Something was compared in each part that has lines, and nothing is unexplained |
| 1 | Something is unexplained |
| 2 | A file, the folder or the command was refused |
| 3 | The counts don't add up |
| 4 | Nothing was compared: no lines at all, or a part with lines but none compared |

If several apply, 3 comes before 4, and 4 before 1. Until PR 3, the output says "Holdings: not checked yet".

## Privacy

- **Output:** fixed sentences, the four counts and the percentages. Never an amount, account, name, ticker, date, description, line content, path or kind.
- **Errors:** wrong arguments give a fixed message, because Python's own would repeat the path. Any other failure prints only the error's type and the line in our code, such as `KeyError at tools/schwab_check/compare.py:88`, with no message or traceback.
- **Single differences:** `--details` writes `details.csv` into `<folder>`, readable only by its owner. Each difference has an ID such as D12, the kind, and both sides' figures. The program prints only "Details written". The maintainer opens it on their own machine and doesn't paste from it. IDs are safe to mention.
- **Tests** put marker words in every field of the input, trigger each kind of failure, and check that no marker, kind or path is in the output. Another test runs the same data with a ticker left out by `average_cost.txt` and with it left out by a review row: the output must be identical.
- No session opens, lists or searches that folder. The maintainer can also block it in their own Claude settings with a deny rule. I won't change their settings.
- **This plan, the issues and the PRs** hold no real Schwab data, no cost basis method of the maintainer's, and no names, email addresses or local paths.

## How a real bug becomes a golden case

1. The maintainer looks up the ID in `details.csv` and describes only the pattern in words: how many purchases and sales, the same day or not, a partial sale or not, fees or not, which figure differs, and whether by cents or more.
2. I write a case with invented tickers, dates and numbers that shows the same difference, starting from hand-computed figures. I never scale or disguise real ones.
3. The maintainer confirms that the pattern is right. If my case doesn't show the difference, we go back to step 1.
4. I open an issue with the synthetic case. An engine bug gets its case in `fixtures/lots/`, a reader bug in `fixtures/imports/schwab/`. The case is committed with the fix, in its own PR. **If the fix changes a lot rule, it waits for #202.**

## Golden cases, written first

In `fixtures/lots/schwab/C01` to `C17`, described in one README. Each has the input files in Schwab's layout and `expected.closed.csv`: every line of both sides with its count and kind. The input files include `positions.csv` with its total line, because the program always requires it. PR 3 adds `expected.holdings.csv` as a new file, so no expected file from PR 2 changes. All numbers and tickers are invented. The tests copy only the input files of each case to a temporary folder, because the program refuses a folder in a repo and any file that it doesn't use.

| ID | Case | Expected | PR |
| --- | --- | --- | --- |
| C01 | Buy 10 for 100.00, sell 4 for 48.00 | Gain 8.00: matched. PR 3: 6 left costing 60.00, matched | 2 |
| C02 | Buy 10 for 100.00, sell 10 for 120.00; Schwab shows lines of 6 and 4 | One closure matches two lines | 2 |
| C03 | Two sales of 5 on one day, 60.00 and 60.50; Schwab shows one line of 10 | Two closures match one line | 2 |
| C04 | 3 shares for 100.00, sold one a day; Schwab's costs are 33.33, 33.33 and 33.34. A second security has 33.35 for the last one | All three match. The 33.35 is two cents off: unexplained | 2 |
| C05 | As C02, but Schwab's three lines cost 99.98 in total | Explained: rounding over several lines | 2 |
| C06 | Buy 4 for 44.00, sell for 36.00, buy 4 for 40.00; Schwab shows a gain of 0.00 and 8.00 disallowed | Explained: wash sale. PR 3: the holding costs 48.00 at Schwab, also a wash sale | 2 |
| C07 | As C06, but Schwab shows the gain as −8.00. A second security sells the replacement shares too | The first line matches; the replacement's line is a wash sale | 2 |
| C08 | Buy 10 for 100.00 and 10 for 200.00; Schwab sells the second lot first, then 5 of the first | Explained: other lots than FIFO | 3 |
| C09 | Buy 10 for 100.00, sell 10 for 150.00; Schwab closed older shares, by its own opened date, and still holds 10. A second security sells more than the file has bought. A third has the same quantities as the first, but no Schwab date before the file | The first two are explained: shares from before the file. The third is unexplained | 3 |
| C10 | Schwab's cost is 90.00 where ours is 100.00; and lots that differ although Schwab's choice was FIFO | Unexplained | 2 |
| C11 | A split, a reinvested dividend, a return of capital, a merger, an option trade, an assigned put with its shares, a bond, and one ordinary stock | Each is not compared, with its reason and Schwab's action name; the stock matches, and so does the stock that only had an option trade | 2 |
| C12 | Sales before and after the dates that both sides cover | Not compared, on both sides | 2 |
| C13 | A sale only in Schwab's file, and one only in ours | Unexplained, once on each side | 2 |
| C14 | Schwab shows "Various" as the opened date and `--` as the cost | Not compared: no cost at Schwab | 2 |
| C15 | A sale one year after purchase, where Schwab says long term and we say short | Unexplained: holding period | 2 |
| C16 | One ticker in `average_cost.txt` whose figures would fail, and one that isn't | Not compared; the other matches | 2 |
| C17 | Two transactions files, and a row in the newer one with an "as of" date in the older one's range | Both files count as one history; the sale matches | 2 |

Tests: `tests/golden/test_schwab_check.py` (run by `make golden`) and `tests/test_schwab_check.py` (refusals, privacy, exit codes). A property test shuffles and splits lines at random, and checks that every line is counted exactly once.

## Issues and pull requests, in this order

One issue per PR, created as sub-issues of #5 once this plan is confirmed. Each PR says "Closes" its own issue and "Refs #186". The sizes leave out the golden case files and this plan, as those are data to check, not code. With its cases, PR 2 comes to about 600 lines, like #189.

**PR 1: read the files (#205, `e4/schwab-check-files`, about 1,100 lines after its reviews).** `folder.py`, `files.py`, the `columns` command, the safe errors and this plan. Its tests are written first:
- known and unknown layouts, unreadable cells, empty files, and files with exactly 1,500 and 10,000 rows (and 1,499 and 1,501, which are accepted)
- a folder in a repo, in a worktree and in a folder below one; linked files
- the marker words

→ *I give the number and stop. After the merge, the maintainer runs `columns`. The next PR starts only when the maintainer says so.*

**PR 1b: build our lots (#208, `e4/schwab-check-history`, about 350 lines).** `ours.py` and its tests: several transactions files in any order, overlapping by one day, and the "as of" row from C17; securities left out by a review row, an assignment or `average_cost.txt`. `columns` then also checks for overlapping dates. It also reads several realized gain/loss files, and refuses overlaps and gaps.
→ *I give the number and stop. PR 2 starts only when the maintainer says so and the layout is confirmed.*

**PR 2: compare closed lots, with details (#206, `e4/schwab-check-closures`, about 400 lines).** The cases marked 2, then `compare.py`, the four counts, the adds-up check and `--details`. A short `docs/schwab-check.md` with the export steps, the split by date, the check for gaps and what is safe to paste. ADR-0010 section 5 gains the rule for combined lines, and `AGENTS.md` the command.
→ *I give the number and stop. After the merge, the maintainer runs the first real check.*

**PR 3: holdings, and the two kinds that need them (#207, `e4/schwab-check-holdings`, about 350 lines).** C08 and C09, the holdings part of the other cases, and the guide's part on holdings.
→ *I give the number and stop. After the merge, the maintainer runs the full check. I record the four counts on #186, and on ADR-0010 what they show about its assumptions.*

`CALC_VERSION` doesn't change, because no lot rule does.

## Verification

For each PR:

- The new tests are seen to fail before the code exists, then `make golden`, `make test` and `make lint` pass.
- F01–F16, L01–L05 and S01–S09 pass with no changes to their files.
- I run every command on the synthetic cases from a temporary folder outside the repo and read the output for anything private.
- `/code-review`, fix what it finds, then open the PR. Never merge.
- The session ends with a three-line comment on the PR's issue.

## When part 1 is finished, and what gate M1 still needs

**Part 1 is finished** when the maintainer's full run adds up, and every unexplained line has been looked into and has an issue, new or existing.

**That doesn't pass gate M1.** For M1:

1. The check is run again after #61, #62, #192, #193 and #194.
2. It shows zero unexplained differences.
3. Every bug that it found is fixed.
4. The maintainer accepts what is still not compared.

Each of those issues also has to stop leaving out what it now supports, so the program changes a little with it.
