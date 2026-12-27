# Check our lots against Schwab

`tools/schwab_check` compares the shares and the cost basis of what you still hold with Schwab's own figures. You run it yourself, on your own machine. The plan behind it is in [plans/186-schwab-holdings.md](plans/186-schwab-holdings.md).

> **Two outputs, two rules**
>
> - **What the program prints** is only fixed sentences, column headings and counts. It is safe to paste.
> - **`details.csv` is private.** It has your tickers, quantities and costs. Never paste from it or attach it: not to an issue, a pull request or a Claude session. Only the IDs, such as D12, are safe to mention.

## 1. Export from Schwab

The menu names come from third-party guides, so they may differ a little.

1. Choose a time with no trades still pending, such as a weekend. Export everything on the same day, for **the same single account**. The program can't check the account, because the transactions file doesn't name it.
2. **Transactions:** Accounts → History → Transactions. All types, no symbol filter, the longest range offered. Export as CSV.
3. **Positions:** Accounts → Positions, the one account, Export.

Don't open and save the files in a spreadsheet first. That can change dates and numbers.

### If you need several transactions files

Schwab limits how many rows one export has. A file with exactly 1,500 or 10,000 rows may be cut off, so the program refuses it.

- **Split by date.** Export shorter ranges. Each one starts the day after the one before it ended.
- **Overlaps are refused.** No day may be in two files.
- **Check for gaps yourself.** Write the ranges down and check that no day is missing. The file doesn't state its range, so the program can't see a gap.
- **A range without any activity** gives an empty file, which is refused. Make it part of the next range.

## 2. Make the folder

Use a folder **outside every git repo**, with only these files:

| File | Needed |
| --- | --- |
| `transactions.csv`, or `transactions-1.csv`, `transactions-2.csv` … | Yes |
| `positions.csv` | Yes |
| `average_cost.txt`: securities that use average cost, one ticker per line | Optional. They are left out |
| `ticker_changes.txt`: ticker changes that you have confirmed, one per line | Optional. See below |

Any other file or folder is refused, so that an export with another name isn't missed. Move the original downloads elsewhere. `details.csv` and hidden files are fine.

### If a ticker has changed

The program never links two tickers by itself. If you know that a holding got a new ticker, write it in `ticker_changes.txt`: the old ticker, the new ticker and the first day under the new one, as year-month-day. With made-up tickers:

```
ELMX OAKX 2026-02-02
```

Everything dated before that day then counts as `OAKX`, and the two tickers become one line.

- **Which day:** the first day of trading under the new ticker. If you don't know it, take any day **after the last row under the old ticker, and up to the first row under the new one**. They all give the same result. If no row names the new ticker yet, any day after the last row under the old one is right.
- **A date with "as of":** the second date counts.
- **A split that came with the new ticker** is a row under the new ticker, so the day is at most the day of the split.
- **Several changes** go on several lines, in any order.
- **A ticker that changed twice** needs two lines, and the second change needs a **later day** than the first. With the same day on both, the program doesn't join them: the shares stay under the middle ticker, and both lines are unexplained.
- **Only for a new name of the same shares.** Not for a merger or a spin-off.

If a line can't be read, or two lines contradict each other, the program says only that a file in the folder can't be used. It never prints that this file exists or what is in it.

## 3. Run it

From the repo folder, **in an ordinary terminal, not in a Claude session and not with `!`**:

```
uv run python -m tools.schwab_check columns <folder>             # are the layouts known?
uv run python -m tools.schwab_check compare <folder>             # the counts
uv run python -m tools.schwab_check compare <folder> --details   # also write details.csv
```

## 4. Read the counts

| Count | Meaning |
| --- | --- |
| Matched | The same number of shares, and a cost within one cent |
| Explained | The difference is exactly the rounding of earlier sales |
| Not compared | Something can't be read or isn't supported yet, such as options, bonds, reinvested dividends and cash in lieu, or a split or a confirmed ticker change doesn't fit our shares (see step 5) |
| Unexplained | Everything else. It isn't always a bug: see step 6 |

- **Schwab** counts the lines of `positions.csv`. **Ours** counts our securities, also those that were left out and sold long ago. So the two columns can differ.
- **Compared** is the share of lines that isn't "not compared", rounded down.
- **Futures and cash** aren't compared or counted.

| Exit code | Meaning |
| --- | --- |
| 0 | Something was compared, and nothing is unexplained |
| 1 | Something is unexplained |
| 2 | A file, the folder or the command was refused |
| 3 | The counts don't add up. Tell the developer |
| 4 | Nothing was compared |
| 5 | The program stopped. The line that it prints is safe to paste |

## 5. Open details.csv

`--details` writes `details.csv` **into the same folder as your exports**, and only your user account may read it. Each run with `--details` replaces it, and the IDs can change. If the program doesn't print "Details written.", the file is still the old one. Close it in your spreadsheet before you run the program again.

To keep a copy, save it in another private folder, outside every git repo. A copy in the same folder makes the program refuse the next run.

The column "What" says what a row is:

| What | Meaning |
| --- | --- |
| holding | A security that doesn't match, with both sides' figures. A match is listed only if it has a fact |
| left out | Why a security is not compared, one row for each reason |
| may affect another ticker | A merger, a spin-off, a new name or something similar. Such a row can name only one of its tickers. A spin-off names the new company, so the old one stays in with its old cost |
| row without a security | A row that may have moved shares, but doesn't show of which ticker |

**Splits are compared.** Two kinds of "left out" are about a split that couldn't be used:

| Kind | What it means, and what to do |
| --- | --- |
| split of a different number of shares: older history is probably missing | Before the split, Schwab had more or fewer shares than your files lead to. Export the older transactions too, and run the program again. If you have them all, look for a gap between two files. If the split came with a new ticker, no file is missing: the older shares are still under the old one. Confirm the change (see step 2) |
| split | Schwab's rows for the split aren't one clear pair, for example two splits of one ticker on the same day. Nothing you can do yet |

**"ticker change that doesn't fit: check its first day"** is about a line in `ticker_changes.txt`. "File" and "Line" show the row that doesn't fit:

- **A row under the new ticker before the first day:** the day is too late, or the new ticker belonged to another company then.
- **A split or another action under the old ticker, on or after the first day:** the day is probably too early.

If a row leaves out one ticker of a confirmed change, such as a reinvested dividend, the other ticker is left out for the same reason.

For a split: if something else also leaves the ticker out, such as a reinvested dividend, only that is shown, because it can be why the shares differ. **Cash in lieu** still leaves its ticker out, as a "corporate action": Schwab gives the dollars, but not the fraction of a share.

"File" and "Line" say where to look, and lines count from the top of the file. (`columns` and `compare` print only "Transactions file 1" and so on, in the order of the numbers in the file names, because a number could be private.) The last two kinds of row are facts from your own transactions, and so is the column "Facts". They never change a count.

## 6. Look into an unexplained line

| Kind | What it can be |
| --- | --- |
| only at Schwab | Shares from before the first file, shares moved in, a missing file, or **the new ticker after a change** |
| only on our side | Shares moved out, a missing sale, or **the old ticker after a change**. With the fact "sold more than the files bought", the purchase is missing |
| quantity | A missing file, shares moved in or out, or shares from before the first file |
| cost | A wash sale, lots that you picked by hand, average cost, a spin-off that moved part of the cost, or **a split whose cash in lieu isn't in the file yet or doesn't name the ticker**. Our shares then still have the cost of the fraction that Schwab paid out |

**A confirmed change with a day that is too early** leaves later purchases under the old ticker. Then the old one is "only on our side", and the new one differs in quantity.

**A line that is only on one side often has a partner.** After a ticker change or a merger, the old ticker is "only on our side" and the new one is "only at Schwab". The program doesn't link them unless you confirm it, not even if the figures are equal, because that would be a guess. To check it yourself:

1. Look for a line of the other kind with the same number of shares, or a number that fits the terms of the merger. After a plain ticker change, the cost is the same too.
2. Look at the rows "may affect another ticker" and "row without a security". They often show the change.
3. If it was a ticker change, confirm it in `ticker_changes.txt` (see step 2) and run the program again. After a merger, the two lines stay unexplained. Neither is a bug in our lots.

If a row names the old ticker, that one is "not compared" instead, and only the new one is unexplained. If a split came with the new ticker, the new one is "not compared" and only the old one is unexplained.

**The fact "a sale at a loss with another purchase within 30 days"** is a hint at a wash sale. Schwab then adds the loss to the cost of the new shares.

### Report a possible bug

Give the ID, and describe the pattern in words: how many purchases and sales, the same day or not, a partial sale or not, fees or not, which figure differs, and whether by cents or more. **No tickers, dates, quantities or amounts.** The developer then builds a case with invented numbers.

## What a match proves

**It checks** that the transactions lead to Schwab's number of shares, and that FIFO leaves lots with Schwab's total cost.

**It doesn't check:**

- the gain or loss of a sale, short or long term, or wash sales
- securities that were sold completely
- the purchase date and cost of each single lot, because Schwab's file has only the total
- purchases and sales that are both missing and cancel out
