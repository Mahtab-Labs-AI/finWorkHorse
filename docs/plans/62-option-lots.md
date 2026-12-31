# Plan: option lots that are bought, sold or expire (#62, part 1)

> Status: approved by the maintainer on 2026-12-30, with yes to all six questions at the end and two additions:
>
> 1. **Part 2 must bring back what question 3 hides.** An option on a ticker with a confirmed change stays flagged, also if it was closed before the change. Its P&L was right, so part 2 must show it again. #266 waits for that.
> 2. **#292 (option contracts in the securities list)** also says how index options are recognised.
>
> The four PRs are #288, #289, #290 and #291, one after the other. The ten questions about assigned options are still open, and part 2 waits for the answers.

Assignment and exercise are part 2 and wait for broker samples. Every number, ticker and date here is made up. One contract is 100 shares.

## In short

| Question | Answer |
| --- | --- |
| Migration, new table or new right? | **No.** The tables from 0009, 0012 and 0016 already hold everything. 0017 stays free |
| API change? | **No** |
| New `CALC_VERSION`? | **Yes: 4 in PR 3, and 5 in PR 4.** PR 1 and PR 2 change no result |
| What does a user see after this part? | **Nothing new yet.** The rules are ready, but no option can get into the app: see "What is still missing" |
| Size | Four PRs, about 870 lines together. If they grow like the last ones, about 1,300 |

I tried the finished rules in a throwaway copy, with its own temporary database, now removed. All cases below except C06 gave the results I had worked out by hand, and the database saved OP01, OP07 and OP13 to OP20 without a migration. I haven't tried C06, or the steps between the four PRs. None of that code is in the repo.

## The rules, with an example and its golden file

The rules are those of ADR-0014. New golden files go in `fixtures/lots/options/`, and the numbers continue after the ADR's OP13. Each PR starts with its golden files.

| File | Rule | Example | Result |
| --- | --- | --- | --- |
| OP01 | A written option that expires earns all it brought in | Write 1 put for 199.35. It expires | P&L **199.35** |
| OP07 | Fees can be more than the premium | Write 1 put at 0.01 with a fee of 1.30: −0.30. It expires | P&L **−0.30** |
| OP13 | A partial close takes its share of the opening amount, also when that is negative | Write 3 puts for −0.30 in total. Buy back one at a time for 1.00 | P&L **−1.10** each time. Left: −0.20, −0.10, 0 |
| OP14 | A bought option sold in parts. The last part takes the rounding | Buy 3 calls for 601.96. Sell one at a time for 249.35 | Costs 200.653333, 200.653333 and 200.653334. P&L 48.696667, 48.696667 and **48.696666** |
| OP15 | A bought option that expires loses its whole cost. Its term goes by days held. A written option is always short term | Buy a call for 200.65 and write a put for 99.35. Both expire after more than a year | Call **−200.65**, long. Put **99.35**, short |
| OP16 | One purchase closes several short lots, the oldest first | Write 1 put for 199.35, then 2 for 498.70. Buy back 2 for 101.30 | P&L **148.70** and **198.70**. 1 contract is left, with 249.35 |
| OP17 | Closing more than is open: the matched part counts, the rest is flagged, and no lot opens on the other side | Write 1 put for 199.35. Buy back 3 for 151.95 | P&L **148.70**. Flag: 2 contracts, −101.30 |
| | The same for a bought option | Buy 1 call for 200.65. Sell 3 for 298.05 | P&L **−101.30**. Flag: 2 contracts, 198.70 |
| | The same for an expiry | Write 1 put for 99.35. 2 expire | P&L **99.35**. Flag: 1 contract, 0.00 |
| OP18 | An expiry comes after all trades of its day, whatever the order in the file | The file lists the expiry first, then the sale of the same day for 49.35 | P&L **49.35**, no flag |
| OP19 | An option on an index has a P&L, but no short or long term, and a flag (`unclear_term`) | Buy an index call for 200.65 and sell it for 299.35 | P&L **98.70**, term empty |
| OP20 | A split of the stock while an option on it is open: that contract is flagged (`needs_review`) and gets no lots | 100 shares and 1 call. The stock splits 2:1 | The stock has 200 shares. The call is flagged. A put closed before the split keeps its P&L of 78.70 |
| T19 | An option on a ticker with a confirmed change is flagged (`ticker_change`) and gets no lots | Write a put on AAA. AAA becomes BBB. Buy the put back under BBB | Both contracts are flagged. The stock's lots move to BBB as today |
| C06 | New lots from new rules are logged (#202) | OP01 and OP14's first sale, saved by version 3 and rebuilt by version 4 | The log has two closures that weren't there before |

**Rows that still can't be used** withhold their contract, as today. Unit tests cover them:

- an expiry without a quantity or with an amount, such as one settled in cash (`needs_review`)
- a plain `buy` or `sell` of an option, because it doesn't say whether it opens or closes (`unsupported_asset`)
- a split row or a transfer of the option itself (`unsupported_type`)

**Order within a day.** Options are put in order apart from shares. Otherwise one option without a time could change the order of the shares, and with it numbers that are right today.

## Assignment and exercise until part 2

Nothing changes: such a row flags the contract **and** its stock (`unsupported_type`), and neither gets any lots.

**Example.** Write 1 put on ABC for 199.35. It is assigned, and 100 ABC are bought for 5,000.00.

| | What is saved |
| --- | --- |
| The put | No lot and no P&L, with a flag that names the assignment |
| All ABC shares, older ones too | The same. Their real cost is 4,800.65, so 5,000.00 would be wrong |
| Other contracts on ABC, and other stocks | Their normal lots |

A page must later show these flags instead of zero. The pages for lots and holdings aren't built (they answer 501), so today nobody sees either.

**One gap stays open, and no user can reach it.** In the three ticker-change cases on #62, a wrong number can still be saved without a flag. The maintainer decided on 2026-12-27 to solve them with the pairing rules and not with temporary ones, so I don't add any. It can't reach a user, because no route or screen can confirm a ticker change, and #266 waits for all of #62. The Schwab check isn't affected: it leaves out an assigned option, its stock, and both tickers of a change.

## Ticker changes and splits

| | In this part | Later |
| --- | --- | --- |
| **Ticker change, options** | An option on either ticker is flagged and gets no lots. The AAA put and the BBB put are two securities for us. Without the flag, the first would stay open forever, and a purchase could close the wrong lot | Part 2 joins two contracts with the same strike, expiry date and call or put. It also brings back the P&L of an option that was closed before the change |
| **Ticker change, stock** | As today. An option doesn't stop the user from confirming the change | |
| **Split of the stock** | An option that was open is flagged. The exchange changes its strike and quantity, and our rows don't show how. The same goes for a reorganization of the stock | Needs a sample |
| **Split row of an option** | Flagged, as today | Needs a sample |
| **Split of a short stock position** | Flagged, as today | #190 (SH04) |

**Known limit:** if an account holds only the option and not the stock, its file may not show the split. The old contract then stays open without a flag.

## Saved lots, closures, the P&L log and the API

| | Already works with short lots | Must change |
| --- | --- | --- |
| `lots` (0009) | Accepts negative quantities, and a cost of either sign | Nothing |
| `lot_closures` (0012) | Quantity signed like its lot, `premium_carried`, an empty term | Nothing |
| `lot_flags` (0012, 0016) | All reasons used here, and a negative amount for money paid | Nothing |
| P&L log (#202) | Finds a closure by its two transactions and its date, never by quantity | Only a golden case (C06) |
| `api/lots/stored.py` | | It saves the engine's positive numbers as they are. It gets one tested function for the signs |
| API contract | Says that quantity, cost and value are negative for a short lot | Nothing now. See "Where the docs, the issues and the code disagree" |

## The four PRs

Each gets its own issue and branch. They come one after the other, because they touch the same files.

| PR | What | Safe on its own because | Lines | If it grows by half |
| --- | --- | --- | --- | --- |
| 1 (#288) | **Names and signs.** `Trade.side` (buy or sell) becomes `Trade.action`. `Lot.side` (long or short) is new. One function turns a short lot into negative numbers | No result changes | 150 | 225 |
| 2 (#289) | **The engine:** open, close and partly close short lots. OP01, OP07, OP13, OP14, OP16, OP17 | `stored.py` still flags every option row | 290 | 435 |
| 3 (#290) | **Option rows get lots,** through `build_lots` and the database. OP15, OP18, T19, C06, and PR 2's cases again. `CALC_VERSION` 4 | Options on an index, on a changed ticker, or on a stock with a split or reorganization stay flagged | 270 | 405 |
| 4 (#291) | **Index options and splits.** OP19, OP20. `CALC_VERSION` 5 | It only replaces PR 3's broad flags with exact ones | 160 | 240 |

If PR 2 or PR 3 passes 400 lines, I stop and propose a split before opening it. PR 2 can be split anywhere, because nothing uses it before PR 3.

**Files:** `analytics/lots/`, `api/lots/`, their tests and fixtures, and the type of a lot in `tools/schwab_check/compare.py`. Its results don't change.

**Docs:** ADR-0010 section 6 (order within a day), ADR-0014 (a pointer to the new cases, and what "adjusted contracts" does), ADR-0015 (options), `data-model.md`, `analytics-methodology.md` and the fixture READMEs.

### Existing golden files and tests that change

| File | Change | Why |
| --- | --- | --- |
| `stored/L04/expected.flags.csv` | The flag on the sale that opened the put goes away | That row is supported now. The put is still withheld, because of its assignment |
| `renames/T17` and `T18`, `expected.flags.csv` | The flag on the sale that opened the option changes from `unsupported_type` to `ticker_change` | The reason is now the ticker change. With the old reason, the app would refuse the whole change |
| `test_the_shares_are_counted_in_the_order_of_the_lots` | Its option is no longer flagged | It checks the order of shares. Its option has no stock, which the database never allows |
| `test_without_a_change_only_the_version_is_new` | Compares with `CALC_VERSION` instead of a fixed 3 | New version |
| `tests/golden/test_lots_fifo.py`, `analytics/tests/test_lots_fifo.py` | `side` becomes `action` | Rename only |

No existing lot, closure or P&L in a golden file changes.

### More tests

- Random histories of short lots: the amounts always add up, and the P&L is exactly the opposite of the same trades on the long side.
- Long and short lots of one contract never close each other.
- Every golden case is saved and read back from the database.

## P&L by contract and by underlying

**Not here. I suggest its own part after assignment and exercise.**

- After PR 3, the realized P&L of each contract is in `lot_closures`, so per contract it is a simple sum. No API route shows it yet.
- By underlying it is only complete once an assigned option's premium is in the shares. Before that, the total would leave out exactly those cases.
- The unrealized part needs option prices (#66).

## What this prepares for #190 (short sales of shares)

**Ready afterwards:** short lots in the engine, closing them, the signs and the flags. **Still open there:** accepting such rows for shares, a plain `buy` that closes a short first (SH03), trades that cross zero, opening lots from a positions file, splits (SH04), and the term when long and short lots are held together.

## Which option rows the Schwab reader understands today

**None.** It knows seven actions, and sends each to review with "Option rows can't be read yet":

`Buy to Open` · `Sell to Open` · `Buy to Close` · `Sell to Close` · `Expired` · `Assigned` · `Exchange or Exercise`

- Any other wording goes to review as an unknown action. A user can match new wording to one of these seven, but the row then still waits in review.
- The real export that the reader was checked against had no option rows. The option rows in our fixtures (S04, H08) are made up. So we don't know yet how Schwab writes them, not even whether an expiry has a minus sign.
- The Schwab check leaves out a contract with such a row. For `Assigned` and `Exchange or Exercise` it leaves out the stock too. This part doesn't change that.

### What is still missing before a user sees option lots

1. **The reader** must read option rows. **All seven in one PR, or none:** if it read the sales but left "Assigned" in review, the option would look open and the shares would have the wrong cost.
2. **Contracts in the securities list.** The app can only add stocks, ETFs and funds (`security_for_ticker`). Contracts need a similar database function, so a migration. That is #292.
3. **Saving an import** (#50 and #51) and **the pages**.
4. **An option past its expiry date without an expiry row** would look open. The page or the import must flag it, because the lots don't know today's date.

## What part 2 needs from broker samples

Any broker helps, but Schwab and IBKR most. **The easiest way: no file at all, only answers.** Look at one assignment in your own export and answer in words, without tickers, dates or amounts:

1. How many rows belong to one assignment, and what does "Action" say in each?
2. Do the option's row and the shares' row have the same date? If not, how many days apart, and which comes first? Does a date have "as of"?
3. Is the shares' row a plain "Buy" or "Sell", or does it say that it comes from an option?
4. Is its price exactly the strike?
5. Which cells are empty in the option's row: quantity, price, fees, amount?
6. Does a quantity have a minus sign? The same question for an **expired** option, once written and once bought.
7. Is there a fee, and in which row?
8. If two options on one stock were assigned on one day: one shares' row or two?
9. Is there an exercised option? The same questions for it.
10. Is there an index option that was settled in cash, or an option whose stock split? What do its rows look like?

**If you would rather give rows,** these are the ones, in order of importance:

| # | Event | Rows |
| --- | --- | --- |
| 1 | A written put that was assigned | The sale that opened it, the assignment, the purchase of the shares |
| 2 | A written call that was assigned | The same, with the sale of the shares |
| 3 | An expired option, one written and one bought | The opening trade and the expiry |
| 4 | An exercised call and an exercised put | The opening trade, the exercise, the shares |
| 5 | Two assignments on one stock on one day, or one assignment of several contracts | All rows |
| 6 | An index option settled in cash, and an option after a split or a ticker change | All rows |

**Columns:** all eight, in their order: Date, Action, Symbol, Description, Quantity, Price, Fees & Comm, Amount.

**How to anonymize,** in a text editor, on a copy outside the repo:

| Column | What to do |
| --- | --- |
| Date | Move every date of one event by the same number of weeks, also the expiry date in Symbol. Keep "as of" |
| Action | Keep it exactly |
| Symbol | Use a made-up ticker, the same in all rows of the event. Use a made-up strike such as 25.00. Keep the form, spaces and C or P |
| Description | Write `X` if it has text. Leave it empty if it is empty |
| Quantity | Use 1 contract and 100 shares, or 2 and 200. Keep a minus sign |
| Price, Fees & Comm, Amount | Use made-up numbers. The shares' price is the made-up strike **only if** it was the strike before. Keep empty cells empty, and keep `$`, commas and minus signs |

Check it once more, and paste only the changed rows. For IBKR, #53 needs a sample of its own, and the same ten questions apply.

**Part 2 then covers:** pairing an option with its shares, moving the premium, the three ticker-change cases, contracts after a ticker change, the P&L of options closed before one, and settlement in cash. That is OP02 to OP06 and OP08 to OP12, without what belongs to #190.

## Where the docs, the issues and the code disagree

I changed nothing here. Where the plan needs an answer, it says which one it assumes.

1. **SH04 (split of a short position):** a comment on #62 puts it here, and #190 has it as its own point. The plan assumes #190.
2. **Order within a day:** ADR-0010 section 6 says that times count only if *every* buy and sell of the day has one. Read literally, an option without a time would change the order of shares. The plan orders them apart and says so in the ADR.
3. **"Golden files per broker's option rows"** in #62's test plan can't be met without samples. This part has golden files of our own stored rows only.
4. **`term` in the API contract** is described as "Holding period for tax". ADR-0014 says the app must not call these figures tax results.
5. **No flag in the API contract** can say that lots are withheld, that the term is unclear, or that a % return is empty because fees were more than the premium. `architecture.md` and `data-model.md` require such flags. This has to be settled before `/lots` and the holdings pages are built.
6. **`data-model.md`** says "one lot per buy (or transfer in)". A written option opens one by a sale. PR 3 corrects this.
7. **#62 isn't labelled `agent-ready`,** which `CLAUDE.md` asks for before code.

## Questions, with a suggested answer (all answered yes)

1. **Do you approve this plan with its four PRs, one issue for each, and the label `agent-ready` on #62?** *Suggested: yes.*
2. **A stock splits or is reorganized while an option on it is open. Should that contract be flagged and get no lots until we have a sample?** *Suggested: yes. The old strike and quantity would be wrong, and our rows don't show the new ones.*
3. **Should options on a ticker with a confirmed change stay flagged, without lots, until part 2 joins the old and the new contract?** *Suggested: yes. Nobody can confirm a change before #266, which waits for part 2.*
4. **Should P&L by contract and by underlying be its own part, after assignment and exercise?** *Suggested: yes. Before that, the totals by underlying would leave out the assigned options.*
5. **Should there be a new issue for adding option contracts to the securities list? It needs a migration, and without it no import can save an option.** *Suggested: yes, planned separately and not part of #62.*
6. **For the samples: will you answer the ten questions above in words first, instead of preparing a file?** *Suggested: yes. It needs no anonymizing, and it is probably enough to write the golden files for part 2.*

🤖 Generated with [Claude Code](https://claude.com/claude-code)
