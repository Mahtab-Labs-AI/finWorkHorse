# Plan: ticker changes and delistings (#58)

**Goal:** after a ticker change, the shares keep their lots, purchase dates and cost under the new ticker, once the user has confirmed the change. The app never links two tickers by itself.

**Status:** approved by the maintainer on 2026-12-27, with all six suggested answers and the changes below, which are worked into the text. Nothing is open. Written against `main` at 6bc7e8e. Every company, date and number is made up.

**Changes with the approval:**

1. **PR 1b:** a split or corporate action under the old ticker that may still be about the shares that moved also withholds the new ticker's lots. On the first day and on every later one (rule 5, T09, T11, T12).
2. **PR 1a and 2:** cases for a new ticker without any transactions, the usual case for someone who only held the shares (T10, H19).
3. **PR 5:** a change that causes **any** new flag is refused. Confirming also returns the old ticker's rows from the first day on, so that the screen can show what stays behind.
4. **PR 5:** both securities must be a stock, ETF or fund.
5. **PR 5:** T06 to T09, T11 and T13 are refused, so the test list is corrected. Several changes can be confirmed in one step, and the result is checked as a whole.
6. **Migration number:** if #50 part 2 is ready before PR 3, it takes 0016, and PR 3 takes the next number.
7. **Reorganization rows** get an issue of their own, #268. The maintainer has answered section 3, except its 11th point: the rows follow spin-offs, and both are done in v1.
8. **Prices and the final value** get an issue of their own, a Must in S4. The acceptance criteria of #58 point to it.
9. **More, smaller PRs:** PR 1 is split into 1a and 1b, and later PR 5 into 5b and 5c. The old PR 4 is now PR 4, the rebuild reads the changes, and PR 5, confirm and undo. ADR-0015 moves from PR 1 to PR 3.

## Summary

- **A confirmed change is one private row:** "from this day on, AAA is called BBB". It belongs to one user and covers all their accounts.
- **Stored transactions never change.** The rebuild reads each row dated before that day as if it had the new ticker. So a re-import changes nothing, and undoing is deleting the row and rebuilding.
- **Nothing changes for other users.** The shared list of securities stays as it is.
- **A change that doesn't fit is refused or flagged,** for example if the new ticker belonged to another company before.
- **A migration is needed,** which the issue doesn't mention (question 2).
- **Schwab's reorganization rows stay in review.** They follow spin-offs, and both are done in v1 (#268, question 3).
- **Price history and the final value of a delisted stock can't be built yet.** There are no prices before #64 and no valuation before #69 (question 4).
- **Seven PRs, about 2,752 lines.** The one for the Schwab check, PR 2, is the first that helps a Schwab user.

## What we have today

| Part | Today |
| --- | --- |
| Lots | Grouped by security, not by ticker. Two tickers are two securities, so old shares stay under the old ticker and a sale under the new one is flagged as an oversell |
| `security_for_ticker` | Finds or creates one shared security per ticker. The app can't change shared rows in any other way |
| `transactions` | Holds the security, but **not the ticker** that the file showed |
| `security_identifiers` | Can hold tickers with dates. Tickers are public rows, which only `fwh_owner` writes |
| Prices, valuation, delisting date | Don't exist |

## 1. One security with two names, or lots that move?

| Choice | What one user's confirmation does to others | Undo | Verdict |
| --- | --- | --- | --- |
| A. Join the two shared securities, and move the transactions over | **Changes everyone's holdings.** One mistake would mix two companies for all users | Not possible: the ticker isn't stored, so nobody knows which row came from which | Refused |
| B. A private identifier: "my broker calls AAA BBB from this day". Needs no migration | Nothing | As in A: stored rows must be moved. It also needs one per broker, and the holding would still show the old ticker | Refused |
| C. Lots move from AAA to BBB on the day, as an event in the lot engine | Nothing, if the event is private | Easy | Right for mergers, where both companies existed. Too much for a new name: the engine works through one security at a time |
| **D. A private link: for this user, AAA before the day and BBB are one security** | **Nothing** | **Delete the link and rebuild** | **Suggested** |

D is "both tickers are names of one security", but per user, and applied when lots are calculated.

**The docs need a change.** `data-model.md` says "one row per instrument, kept across ticker changes". That works only if the shared list learns of the change before anyone imports the new ticker. Otherwise two rows exist, and joining them is choice A. The new text, with a short ADR-0015:

- If market data shows the change before the new ticker exists in our list, the security gets the new ticker, as the docs say today. No link is needed.
- If both exist, they stay two rows, and each user's link joins them. An existing ticker row is never pointed at another security.

**What others can see:** nothing about the link. If the new ticker isn't in the shared list yet, `security_for_ticker` adds it, as any import does.

### The rule

A change has three parts: old security, new security, and the **first day under the new ticker**.

1. A row of the old security **dated before** that day counts as the new security. A row dated on or after it doesn't.
2. Then look for the next change of the new security, but only one with a **later** first day. So chains work (AAA → BBB → CCC), and a loop is impossible.
3. The lots are saved under the last name, so the holding shows the current ticker. Opening date, cost and lot ids stay the same.
4. **It must fit.** If shares were traded under BBB before BBB became AAA's new name, BBB was another company or the day is wrong. BBB then gets the flag `ticker_change` and no lots. The same happens if two tickers would become one, which is a merger. In a chain, this is checked for every ticker that the shares had: T13.
5. **A split or corporate action under the old ticker, from the first day on,** may still be about the shares that moved to BBB. It is about another company only if the shares under AAA at that time fit: exactly the broker's number before a split, or for another action any shares, and at least as many as it takes away. If they don't fit, BBB gets the flag `ticker_change` on that row and no lots.
   - *Added in the code review of PR 1b:* "as many as it takes away"; if AAA was given up more than once, every new ticker is withheld; and an assigned or exercised option on AAA counts as an action too.
   - This covers every row of the old ticker that isn't a buy, a sale or plain cash, such as `split`, `reorganization` and `return_of_capital`. It comes before the trades of its day, so nothing can fit on the first day yet.
   - The row itself stays under AAA, where the existing rules apply to it.
   - The shares at that time are followed day by day under the ticker they had then. An oversold ticker has none, not fewer than none, and a ticker without lots still counts its known shares.
   - Usually the day is too early, and a later one fits: T09.
   - If older rows of the other company are missing, BBB is withheld without need, until they are imported. That is too careful, but not wrong.
   - **Decided on 2026-12-27** ([comment](https://github.com/Mahtab-Labs-AI/finWorkHorse/issues/58#issuecomment-8125436188)), because the rule was too careful in cases that no import can clear, and PR 5 refuses a change that causes a new flag:
     1. **A row that only brings shares in counts as a purchase:** a transfer in, and with the condition below an assigned put or an exercised call. It stays with AAA, doesn't withhold BBB, and confirming returns it as left behind. T14 and T15.
        - *Changed on 2026-12-27, after the code review of PR 4:* a reinvested dividend counts as a purchase only if AAA has shares at that time. Without any, the shares that moved to BBB may have paid it, and BBB would silently miss the new ones. So BBB is withheld until the user confirms the row, as in case 2.
        - *Changed on 2026-12-27, after the third code review of PR 4:* an assigned or exercised option belongs to AAA only if its shares were bought (assigned put, exercised call) or sold (assigned call, exercised put) under AAA on the same day. AAA shares held there don't replace that, and a sale needs them too. Otherwise the shares may be booked under BBB without the option's premium, so BBB is withheld until the user confirms the row. T17 and T18.
        - **Known limits:** an unrelated trade of AAA on the same day can still hide the case, and so can that of a second option, because one trade counts for all of them. Shares booked a day later withhold BBB without need.
     2. **For three other cases the user decides:** a return of capital after all shares of the other company were sold, a split of a short position, and an account that never held AAA before the first day. PR 5 shows the rows, and the user may confirm that they are about another company. Without that, BBB stays withheld. T16.

     PR 4 changes `build_lots` for both, before `CALC_VERSION` becomes 3. Until then the first version applies, and it is only too careful.
   - **Known limit:** a sale of more shares than AAA has flags only AAA, as in T07. That includes the sale of an assigned call, and a transfer out after a sale on the same day.

**How exact must the day be?** For lots, any day after the last row under the old ticker and up to the first under the new one gives the same result. The screen can show that range. The exact day matters for prices.

## 2. Changes that no row shows

- **Who says so:** only the user. The app may show the range of possible days. It never suggests a pair because the numbers are equal.
- **Where it is saved:** a new table, `ticker_changes`.

| Column | |
| --- | --- |
| `id`, `user_id`, `created_at` | Tenant table with row-level security |
| `old_security_id`, `new_security_id` | → `securities`, and they must differ |
| `first_day` | The first day under the new ticker |

Unique: (user, old, first day) and (user, new, first day). The app may add, read and delete rows, but not edit them: a wrong day is undone and confirmed again.

**Where it is stored that a row is about another company** (rule 5, case 2): *decided on 2026-12-27* in a second table, `ticker_change_rows`, with user, change, account and transaction. It holds only the rows that the user has seen and confirmed.

- A later import can't slip through: a new row that doesn't fit withholds BBB again. A yes or no on the whole change would have covered it unseen.
- Undoing the change or the import deletes its entries. After a new import, the user confirms the row again.
- It has the same row-level security. Entries are added and deleted, never edited.

| Event | What happens |
| --- | --- |
| Re-import | Rows are recognised as before, because no stored row changed |
| Import undone | The change stays, and does nothing without rows |
| Older history imported later | It joins at the rebuild. If it doesn't fit, `ticker_change` is flagged |
| Rebuild | Reads the changes each time, after locking the account |
| Change undone | The row is deleted and the accounts are rebuilt in one transaction. Lots are as before, with the same ids |

**Confirming, in one transaction:**

1. The user can confirm several changes together. All are saved, or none. A reused ticker needs this: T04 fits only with both of its changes.
2. Refuse them unless every security is a stock, ETF or fund.
3. Take the user's lock, then lock the affected accounts in id order, save the changes and rebuild those accounts.
4. **If that causes any new flag, roll everything back** and tell the user which rows are the reason. PR 5c adds the user's answers about single rows.
5. Write the audit entries, and return the old tickers' rows dated on or after the first day. A late purchase under the old ticker causes no flag, so only this list shows it. If another company uses the old ticker now, such rows are right.

**What counts as a new flag:** the transaction had no flag with that reason before, it doesn't fit another change than before, or an oversell now misses more shares than before. A flag that only moves to the new ticker with its row isn't new. Otherwise a holding with a row that the engine can't use yet could never be renamed.

**New ticker without transactions:** if it isn't in the shared list yet, `security_for_ticker` adds it first, in a short transaction of its own.

**Undoing** takes one change at a time. It always works, but can leave another change flagged if the two were a chain. **An import is never refused** because of a change: rows that don't fit are flagged at the rebuild.

**Audit log:** the existing actions `created` and `deleted`, entity `ticker_change`, with the two security ids and the day.

**#55 isn't needed first.** Its corrections belong to a row of a file, and here no row exists. A made-up transaction would also be wrong: it would belong to one account, and to no import.

**Every other reader of transactions needs the same rule:** positions snapshots (#54), opening lots (#194), valuation (#69), returns (#71). I'd leave a note on each. #56 also gets one: if a CUSIP finds the old security, a row that shows the new ticker must still be saved under the new one.

## 3. "Reorganized Issue" and "Mandatory Reorg Exc"

**Neither can be read safely today, so both stay in review.** The maintainer answered the points below on 2026-12-27: [the answers are on #268](https://github.com/Mahtab-Labs-AI/finWorkHorse/issues/268).

- **The rows seen so far follow a spin-off.** They aren't ordinary ticker changes, so this plan doesn't need them.
- One event is two rows, right below each other, with the new security on top. The quantity is plus 1 and minus 1. Whether that is the number of shares or always 1 isn't known.
- **They are done together with spin-offs, in v1 (#268).** Until then the Schwab check says "not compared", and ADR-0010 says so too.
- **Point 11 is still not known.**

The points were:

1. What was it: a new ticker, only a new security number, a merger, or something else?
2. How many rows did one event make? Were they right below each other?
3. Do both rows have the same action, or one action each?
4. Same date on both? Is there an "as of" date?
5. What is in Symbol on the old side and on the new side: a ticker, a nine-character number, or nothing?
6. Is Quantity the number of shares held, or always 1? Which side has the minus?
7. Are Price, Fees and Amount empty on both?
8. Does the description have a fixed phrase, as splits do? Only the phrase, without the name.
9. If the new side had a number, did later rows use a normal ticker?
10. Can two such events be on one day?
11. **After any ticker change:** does a fresh Schwab export show the older trades under the old or under the new ticker?

**Why point 11 matters:** if the export shows the new ticker, overlapping exports could bring in the same trade twice, once under each ticker (there is a note on #51). With a confirmed change, this isn't silent: the trades under the new ticker are dated before the first day, so the new ticker is flagged as in T06. Without one, both tickers would simply show the shares.

**What could be safe later:** a pair that names both tickers, has equal numbers of shares and no money. Even then it would only prefill the confirmation. A row with only a number for one side can't name both tickers.

**Until then,** a ticker with such a row stays "not compared" in the Schwab check, even after its change is confirmed. The plan helps first where Schwab shows no row, or a split under the new ticker.

## 4. Reverse split with a new ticker, and reused tickers

**Same day (from #248):** works without extra rules. The old shares are dated before the day, so they count as the new ticker. The split comes first on its day and finds the broker's number of shares: T05.

**A reused ticker (from #176):**

| Case | Result |
| --- | --- |
| The new ticker belonged to another company, which itself got a new ticker | Works: the dates keep them apart (T04) |
| Another company takes over the old ticker later | Works: rows from the first day on stay under the old ticker (T04) |
| The new ticker belonged to another company, and the user traded it then | Refused or flagged, never mixed (T06). Joining needs a second security for one ticker (#56) |
| Two companies with one ticker, years apart, and no ticker change | **Not solved here.** Nothing in a file shows it. #64 can notice it, and #56 can create the second security. The same table can then move the older rows (question 5) |

## 5. Delistings

| Need | Answer |
| --- | --- |
| History kept | Already true: securities and lots are never deleted |
| New activity accepted | Already true today. **One rule keeps it true:** a delisting never ends the dates of a ticker, or `security_for_ticker` would send later trades to review. Only a ticker change ends them. This goes into `data-model.md` and a note on #64 |
| Trading goes on under another ticker | An ordinary ticker change: T02 |
| Final value without a price | Rules below, built with #64 and #69 |

**Which value a day gets, in this order:**

1. The market price of that day.
2. **The user's final value:** a price per share from a day on, until a newer market price. Zero is allowed. It is the manual price that #64 plans anyway.
3. The last known price, marked `stale`.
4. Nothing: marked `missing`. The total says that it is incomplete, and the holding never counts as zero.

A final value closes no lot and books no loss. Only a row from the broker does that.

**Price history** follows the same rule as lots: the old security's prices before the day, the new one's from it.

## 6. The Schwab check

An optional file in the private folder, `ticker_changes.txt`, one change per line: old ticker, new ticker, first day.

```
ELMX OAKX 2026-02-02
```

- The check has no database, so this file is the confirmation. It uses the same function as the app.
- A confirmed pair becomes one line under the new ticker. The rest of the comparison doesn't change. Without the file, nothing is linked, as today.
- If a row in review leaves out one of the tickers, all tickers linked to it are left out. That can be too careful, but never wrong.
- A change that doesn't fit: "not compared", with the reason "ticker change that doesn't fit: check its first day".
- **Privacy:** the program never prints that the file exists. An unreadable line gives the same general sentence as the other private list.

Only the maintainer runs it on real files. I won't ask for the results.

## 7. Mergers later

**Reusable:** the confirmation with its day, confirming and undoing with a rebuild, the audit entry, and the file for the check.

**Not reusable:** the rule itself. A merger has a ratio, sometimes cash, and two companies with lots of their own. It needs choice C, an event that moves lots. Nothing is built for it here. A merger that is confirmed as a ticker change is refused if the user traded the new ticker before, and otherwise shows a wrong number of shares in the check.

## 8. The migration (0016, or the next free number)

- The tables `ticker_changes` and `ticker_change_rows`.
- One more reason in `lot_flags`: `ticker_change`. `needs_review` means "check this row", and here the confirmation is wrong, not the row.
- *Changed in PR 3:* the downgrade works with users' rows in the tables. It drops both tables, and what the users confirmed is lost. Flags with the new reason become `needs_review`, so a withheld ticker still has one. For that, the migration lifts forced row-level security on `lot_flags` for the table's owner, inside its own transaction and while the table is locked.

It carries `schema-change`, and only one such PR may be open. If #50 part 2 is ready before PR 3, it takes 0016, and PR 3 takes the next number.

**`CALC_VERSION` goes from 2 to 3** when the rebuild starts to read the changes. No result changes without a confirmed change, so nothing is logged. But older code would ignore the changes, and the version stops it.

## 9. Golden files, written first

New folder `fixtures/lots/renames/`, T01 to T13, in the format of `fixtures/lots/splits/` plus `changes.csv` (old, new, first day). The lots also name their security. I checked the figures with a throwaway script that runs today's engine on renamed rows.

### T01: a ticker change keeps date and cost

AAA → BBB on 2025-06-02.

| Txn | Date | Row | Amount |
| --- | --- | --- | --- |
| t1 | 2025-01-02 | buy 100 AAA | 1,001.00 |
| t2 | 2025-07-01 | buy 50 BBB | 600.00 |
| t3 | 2026-01-05 | sell 120 BBB | 1,800.00 |

- t1: 100 shares, proceeds 1,500.00, cost 1,001.00, P&L **499.000000**, `long` from the original date.
- t2: 20 shares, proceeds 300.00, cost 240.00, P&L **60.000000**, `short`. Left: 30 BBB, 360.000000.
- Without the change: 70 shares oversold, and 100 AAA that seem to be still held.

### T02: a rename and a delisting

AAA is delisted and trades on as BBB from 2025-02-03.

| Txn | Date | Row | Amount |
| --- | --- | --- | --- |
| t1 | 2024-03-01 | buy 10 AAA | 100.00 |
| t2 | 2024-09-03 | sell 4 AAA | 60.00 |
| t3 | 2025-03-03 | buy 2 BBB | 1.00 |
| t4 | 2025-04-01 | sell 3 BBB | 0.90 |

- t2: P&L **20.000000**, as before the change. t4: cost 30.00, P&L **−29.100000**, `long`.
- Left, all BBB: 3 shares for 30.000000 and 2 for 1.000000.

### T03: two changes in a row

AAA → BBB on 2025-02-03, BBB → CCC on 2025-08-01. Buy 10 AAA for 100.00 (2025-01-02), buy 10 BBB for 200.00 (2025-03-03), sell 15 CCC for 375.00 (2025-09-02).

P&L **150.000000** and **25.000000**. Left: 5 CCC for 100.000000.

### T04: a reused ticker

BBB → CCC on 2025-02-03, then AAA → BBB on 2025-07-01. Later a third company uses AAA.

| Txn | Date | Row | Amount | Counts as |
| --- | --- | --- | --- | --- |
| t1 | 2025-01-02 | buy 10 BBB | 100.00 | CCC |
| t2 | 2025-01-03 | buy 20 AAA | 500.00 | BBB |
| t3 | 2025-08-01 | sell 5 BBB | 200.00 | BBB |
| t4 | 2025-08-04 | sell 10 CCC | 130.00 | CCC |
| t5 | 2025-09-02 | buy 1 AAA | 7.00 | AAA |

- t3 closes 5 of t2: P&L **75.000000**. t4 closes t1: **30.000000**.
- Left: 15 BBB for 375.000000 and 1 AAA for 7.000000.
- Without the changes, t3 would close shares of the wrong company, with a P&L of 150.00.

### T05: a reverse split with a new ticker on the same day

AAA → BBB on 2025-06-02. Buy 100 AAA for 1,000.00 (t1, 2025-01-02) and 50 for 650.00 (t2, 2025-02-03). Split of BBB on 2025-06-02: 150 before, −135 (t3). Sell 12 BBB for 1,500.00 (t4, 2025-07-01).

- The lots become 10 and 5 shares. t4: P&L **250.000000** and **−10.000000**. Left: 3 BBB for 390.000000.
- Without the change: `needs_review` on t3, as today.

### T06 to T09 and T11: what must not work silently

| Case | Rows | Result |
| --- | --- | --- |
| T06: the new ticker was traded before the day | AAA → BBB on 2025-06-02. Buy 10 BBB for 100.00 (t1, 2024-05-01), buy 10 AAA for 50.00 (t2, 2025-01-02), sell 5 BBB for 40.00 (t3, 2025-07-01), buy 1 CCC for 9.00 (t4, 2025-07-02) | `ticker_change` on t1, no lots for BBB. CCC has its lot |
| T07: a trade under the old ticker on the first day | AAA → BBB on 2025-06-02. Buy 10 AAA for 100.00 (2025-01-02), sell 4 AAA for 60.00 (t2, 2025-06-02) | 10 BBB for 100.000000. t2 is `insufficient_lots` under AAA: 4 shares, 60.000000 |
| T08: two tickers become one | AAA → CCC on 2025-06-02 and BBB → CCC on 2025-07-01. Buy 10 AAA for 100.00 (t1), buy 5 BBB for 80.00 (t2) | `ticker_change` on t1, no lots for CCC |

**T09: a split under the old ticker on the first day.** AAA → BBB on 2025-06-02.

| Txn | Date | Row | Amount |
| --- | --- | --- | --- |
| t1 | 2025-01-02 | buy 100 AAA | 1,000.00 |
| t2 | 2025-02-03 | buy 50 AAA | 650.00 |
| t3 | 2025-06-02 | split of AAA, 150 before, −135 | |
| t4 | 2025-07-01 | sell 12 BBB | 1,500.00 |

| Flag on | Security | Reason | Why |
| --- | --- | --- | --- |
| t3 | BBB | `ticker_change` | **New.** The split may be about BBB's shares, so BBB has no lots and no closures |
| t3 | AAA | `needs_review` | The existing rule for splits: AAA has no shares left, not 150 |

- t4 has no flag of its own, because all of BBB is withheld.
- Without rule 5, BBB would show 138 shares where the broker has 3.
- With 2025-06-03 as the first day, everything fits, and the result is the one of T05.

**T11 and T12: a split under the old ticker after the first day.** AAA → BBB on 2025-06-02.

| Case | Rows | Result |
| --- | --- | --- |
| T11: it doesn't fit | T09 with the split on 2025-06-03. AAA holds 0 shares, not 150 | As T09 |
| T12: another company's split | Buy 10 AAA for 100.00 (t1, 2025-01-02), buy 20 AAA for 60.00 (t2, 2025-09-02), split of AAA with 20 before, +20 (t3, 2025-10-01) | 10 BBB for 100.000000 and 40 AAA for 60.000000, no flags |

### T13: the misfit is in the middle of a chain

*Added in the code review of PR 1a.* AAA → BBB on 2025-06-02, then BBB → CCC on 2025-08-01. Buy 10 BBB for 100.00 (t1, 2024-05-01), buy 10 AAA for 50.00 (t2, 2025-01-02), sell 5 CCC for 40.00 (t3, 2025-09-02). Result: `ticker_change` on t1, no lots for CCC. The first version checked only the last ticker, and mixed the shares of both companies.

### T14 to T16: rows that are about another company

*Added with the decision about rule 5, for PR 4.* In all three, AAA → BBB on 2025-06-02, and 10 AAA were bought for 100.00 on 2025-01-02.

- **T14:** 20 AAA are transferred in on 2025-08-01. BBB keeps its 10 shares for 100.00. AAA has no lots, with `unsupported_type`, as for every transfer today. It fails today: BBB is withheld.
- **T15:** a put on AAA is assigned on 2025-08-01, with a purchase of 100 AAA that day. The result for BBB is that of T14. For an assigned call, BBB is withheld as before.
- **T16:** 20 AAA are bought on 2025-08-01 and sold on 2025-08-08, and a return of capital under AAA is paid on 2025-09-01. BBB is withheld. With the user's word that the row is about another company, BBB keeps its 10 shares.

- **T17** (*added with PR 4*): the put was sold for 150.00 before the change, and its 100 shares are booked under BBB for 900.00. BBB is withheld, because the cost lacks the premium.
- **T18** (*added with PR 4*): the same with an assigned call. 100 AAA of the new company are held, but the sale is under BBB. BBB is withheld.

### T10: a new ticker without transactions

AAA → BBB on 2025-06-02. Buy 100 AAA for 1,001.00 (t1, 2025-01-02), and nothing after it. Result: 100 BBB for 1,001.000000, bought on 2025-01-02, no flags.

### The Schwab check

| Case | Rows | Expected |
| --- | --- | --- |
| H16 | ELMX → OAKX: buy 10 ELMX at 10.00, then 5 OAKX at 12.00, sell 4 OAKX for 30.00. FIRX → YEWX: buy 30 FIRX at 10.00, reverse split 30 to 3 under YEWX on the first day | Matched: 11 OAKX for 120.00, and 3 YEWX for 300.00 |
| H17 | ELMX → OAKX with a reinvested dividend under ELMX. FIRX → YEWX with a "Mandatory Reorg Exc" row under FIRX | All four not compared, with those reasons |
| H18 | ELMX → OAKX, but the day is after the first purchase of OAKX | Not compared: ticker change that doesn't fit |
| H19 | ELMX → OAKX: buy 10 ELMX at 10.00. No row names OAKX, and Schwab holds 10 OAKX for 100.00 | Matched: 10 OAKX for 100.00 |

H07 stays as it is: without a confirmation, nothing is linked.

### For the later price issue

| Case | Expected |
| --- | --- |
| V01: price history, 100 shares of T01 | AAA closes at 10.50 on 2025-05-30, BBB at 10.60 on 2025-06-02: 1,050.00, then 1,060.00, one line without a gap |
| V02: a final value, 10 shares | Last price 2.00: 20.00, then 20.00 as `stale`. From the user's day at 0.35: 3.50. With a final value of 0: 0.00 |
| V03: never a price | No value, `missing`, and the total is marked incomplete |

### Existing golden files

No value changes.

## 10. The PRs, in order

Each has its own branch, starts after the one before it is merged, and stops for the maintainer. Tests come first and must fail first.

```python
# analytics/lots/names.py
@dataclass(frozen=True, slots=True)
class TickerChange:
    old_security_id: str
    new_security_id: str
    first_day: date

def current_name(changes: Sequence[TickerChange], security_id: str, day: date) -> str
def fits(changes: Sequence[TickerChange], security_id: str, day: date) -> bool
    # False if one of the row's names was given to other shares while the row had it

# api/lots/stored.py
def build_lots(transactions: Iterable[StoredTransaction], changes: Sequence[TickerChange] = ()) -> LotRows

# api/lots/ticker_changes.py
class Confirmed(NamedTuple):
    change_ids: list[UUID]
    left_behind: list[UUID]  # The old tickers' transactions from the first day on
class ChangeRefusedError(Exception):
    txn_ids: list[UUID]  # The rows that got a new flag
def confirm_changes(conn: Connection, user_id: UUID, changes: Sequence[TickerChange]) -> Confirmed
def undo_change(conn: Connection, user_id: UUID, change_id: UUID) -> None
```

**PR 1a (part of #263): the rule and the lots.** Nothing in the app passes a change yet.

- [x] T01 to T08, T10 and T13 with their golden test, which must fail.
- [x] Failing unit tests: a cash row never withholds a ticker; every row that doesn't fit is flagged once; the underlying of an assigned option is renamed too; changes that contradict each other are refused; another company or a merger is noticed at every ticker of a chain.
- [x] A failing property test: a history with a change gives the same lots as one that had the new ticker from the start, with chains, splits, reused tickers and the changes in any order.
- [x] `names.py` and `build_lots`, until they pass. ADR-0010 section 6.

**PR 1b (closes #263): rule 5.** Until it is merged, a split or corporate action under the old ticker that doesn't fit isn't caught, so PR 2 waits for it.

- [x] T09, T11 and T12, failing first. T12 passes without rule 5 too: it guards against withholding too much.
- [x] Failing unit tests: in a chain, the last ticker is withheld and no other; another company with some shares, but not the broker's number; a ticker that comes back; the other company changes its ticker too; an old ticker that is oversold or has no lots, or was given up twice; more shares leaving than are held; an assigned option; short sales.
- [x] `build_lots`, until they pass. ADR-0010, section 6 and the open items.

**PR 2 (#264): the Schwab check. The first help for a Schwab user,** because the app can't save an import yet (#50, #51).

- [x] H16 to H19, failing first.
- [x] Failing tests: an unreadable line, the same line twice and an unknown date form are refused with the general sentence; the output is the same text with and without the file, apart from the counts.
- [x] `folder.py`, `ours.py` and `docs/schwab-check.md`, steps 2, 4, 5 and 6.

The decision about rule 5 doesn't affect the check. Schwab's transfers, reinvested dividends and assigned options wait in review and never reach `build_lots`, so both tickers of the change are "not compared". A return of capital does reach it, and gives the same: too careful, never a wrong match.

**PR 3 (#265): the migration** (`schema-change`)

- [x] Failing tests: another user can't see, add or delete a change or an entry, or learn of one by guessing IDs; no editing; both unique rules; the same security twice is refused; what is deleted with what; two transactions at the same moment; the downgrade with users' rows.
- [x] `ticker_change_rows` for the user's word about single rows (section 2).
- [x] The migration, the guard test's lists, `data-model.md`, and ADR-0015 for choice D.

**PR 4 (#269): the rebuild reads the changes**

- [x] T14 to T18 with their golden test, failing first. Then `build_lots`: rows that bring shares in count as purchases, and it takes the rows that the user confirmed. It needs to know whether an option is a put or a call, which `securities` has. ADR-0010 section 6.
- [x] A test that fails if, on a day with two changes, the shares move one after the other instead of all leaving first. An option assigned on the new ticker before the first day gets `ticker_change` too.
- [x] Failing tests on the database: T01 to T18 saved exactly, flags included, with the changes saved first; a change of one user leaves another user's lots alone; nothing is logged for an account without a change.
- [x] `rebuild.py`, `CALC_VERSION` 3. The tests of #202 that use version 3 as "newer" stay: they set the version of the code themselves.
- [ ] After the merge: notes on #54, #55, #56, #57, #64, #69, #71 and #194.

**PR 5b (closes #285): the lock per user, confirm and undo**

*Changed on 2026-12-27 ([decisions](https://github.com/Mahtab-Labs-AI/finWorkHorse/issues/58#issuecomment-8139005330)):* PR 5 is now 5b and 5c. There is no 5a. Three cases with options that the code review of PR 4 found move to #62, and the screen (#266) waits for it, so nobody can save a change before that. `CALC_VERSION` stays 3.

- [x] Failing tests of confirming, on the database:
  - T01, T02, T03, T05, T10, T12, T14 and T15 are confirmed, and return the rows that stay behind. T04 is confirmed with both changes together, and refused with either one alone.
  - T06 to T09, T11, T13 and T16 to T18 are refused, name the row and leave nothing behind.
  - Refused: an option, a bond or an index on either side, and a change that contradicts a saved one.
  - A flag that was there before doesn't refuse the change, but a larger oversell does, and so does a row that doesn't fit another change than before, even if it had a flag.
- [x] Failing tests of the rest: undo gives back the same lots with the same ids; several accounts; the audit entries; an account that is created and imported into at the same moment, in both orders; two changes at the same moment.
- [x] `ticker_changes.py`, and the lock per user in `rebuild.py`.
- [x] *Decided on 2026-12-28:* a change whose first day is in the future is refused. "Today" is the day in New York. If a change had removed the lots of a ticker, they come back with new ids after an undo.
- [x] *Found while building it:* an account is affected too if it only holds a ticker that a saved change turned into the old one.

**PR 5c (closes #58): the user's answers about single rows**

*Added on 2026-12-28 ([decision](https://github.com/Mahtab-Labs-AI/finWorkHorse/issues/58#issuecomment-8163577776)):* an old oversell that was only hidden, because its ticker had no lots, no longer refuses a change. A change is refused only if more shares are missing than before, also counting what was hidden. The oversell is still flagged after saving. Until then such a change is refused.

*Added on 2026-12-28, after the last code review of PR 5b ([decision](https://github.com/Mahtab-Labs-AI/finWorkHorse/issues/58#issuecomment-8173865983)):* the same goes for a split that didn't fit before, but was hidden behind an earlier one. *Found in the review of the date check:* the comparison must work the other way too. If the change itself causes an oversell or a split that doesn't fit, but its ticker has no lots because of another row, the change is saved today, and the flag appears only once that row can be used. And confirming also returns the tickers that lose their lots because a row that can't be used yet moves to them, so that the screen (#266) can warn.

- [ ] "It is about another company": T16 can be confirmed. Also for a row that is imported after the change.
- [ ] "It belongs to this holding", for every late row under the old ticker that raises the flag: the change is saved, and the new ticker stays withheld. Nothing extra is stored. Without this answer, a true change with a late row could never be saved. A row that doesn't fit because the new ticker was used earlier (T06) still refuses the change.
- [ ] If an old ticker was given up twice and both changes lead to the same ticker (A → B → A → C), one answer is saved for both.

| PR | Code | Tests | Fixtures | Docs | Total |
| --- | --- | --- | --- | --- | --- |
| 1a. Rule and lots | 116 | 188 | 145 | 1 | 450 |
| 1b. Rule 5 | 47 | 144 | 38 | 2 | 231 |
| 2. Schwab check | 60 | 130 | 65 | 34 | 289 |
| 3. Migration | 102 | 308 | 0 | 37 | 447 |
| 4. Rebuild | 48 | 324 | 71 | 7 | 450 |
| 5b. Confirm and undo | 222 | 372 | 0 | 6 | 600 |
| 5c. The user's answers | 90 | 185 | 0 | 10 | 285 |
| **Together** | 685 | 1651 | 319 | 97 | **2,752** |

Without this file. All but PR 5c are measured. PR 3 and 4 grew with the decision about rule 5.

**The lane:** #58 is labelled data, but PR 1a, 1b, 4, 5b and 5c change the money core. Nobody else works there now.

### New issues

| Issue | Waits for |
| --- | --- |
| #266: the screen and its API route: choose the holding, type the new ticker and the day, see the result before saving, undo | The import screens (#50 part 3), and #62 |
| #267: prices across a ticker change, and the final value: V01 to V03. A Must in S4 | #64 and #69 |
| #268: spin-offs, and the reorganization rows that follow them | Nothing. It is planned for v1, after the MVP |

### Left out

- Mergers (#261) and spin-offs, option contracts after a ticker change (#62), short lots (#190)
- Suggesting a change from market data (#64)
- Classifications and tags that the user gave the old ticker: they don't move by themselves (note on #57)
- **Known limit:** a dividend that is dated on or after the first day, but under the old ticker, stays with the old ticker. It changes no lot

## Questions, with the suggested answers as approved

1. **Should a confirmed change be a private link that joins the two tickers for that user only, and may I change the data model and add ADR-0015 for it?** The docs say one shared row per security, but joining shared rows would change other users' holdings and couldn't be undone. **Suggested: yes.**
2. **May I add migration 0016, with the table `ticker_changes` and the flag reason `ticker_change`?** The issue doesn't mention a migration. #50 part 2 is waiting for a number too. **Suggested: yes, as PR 3, when no other migration is open.** *Approved: whichever of the two is ready first takes 0016.*
3. **Can you answer the eleven points in section 3 in words, without tickers, dates, quantities or amounts?** Until then, "Reorganized Issue" and "Mandatory Reorg Exc" stay in review, and their tickers stay "not compared" in the check. **Suggested: yes, whenever it suits you. The PRs don't wait for it.** *Answered on #268, except point 11, which isn't known yet. The rows are done with spin-offs in v1.*
4. **May price history and the final value move to a new issue that waits for #64 and #69?** Its rules would be those in section 5: the user's final value may be zero, closes no lot and books no loss. #58 would then close with the last PR, with a note at those two points. **Suggested: yes.** *Approved: the new issue is a Must in S4.*
5. **May the case of two companies with one ticker, without a ticker change, move from here to #56 and #64?** A comment on #58 asks for it here, but it needs market data and a second security for one ticker. **Suggested: yes.**
6. **Are four PRs in this order fine, with the Schwab check second and the screen as an issue of its own?** Until the screen exists, only the check can use a confirmed change. **Suggested: yes.** *Approved, then made six.*

**Approved later the same day:**

- Several changes can be confirmed in one step, and the result is checked as a whole.
- Rule 5 holds for every day from the first one on, with T11 and T12.
- ADR-0015 moves to PR 3, the old PR 4 becomes PR 4 and PR 5, and PR 1 becomes 1a and 1b.
- A flag is new if its transaction had no flag with that reason before, or if more shares are now missing. A flag that only moves to the new ticker with its row isn't new.
- "Corporate action" includes `return_of_capital`.
