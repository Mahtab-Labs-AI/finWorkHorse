# Plan: from an uploaded Schwab file to saved transactions (the rest of #50, and #51)

**Approved by the maintainer on 2026-12-30**, with the suggested answer to all eight questions and one addition. Every ticker, number and date here is made up.

- **The uploaded file is never kept.** The browser sends it again when the user saves. This replaces the 24 hours in the [plan for the mapping](50-column-mapping.md).
- **Addition:** an assignment and its shares can be in different files (section 3).
- **Still open:** question 8, the comparison of two exports. #302 isn't merged before it is answered, because the rule for the hash only becomes permanent with the first saved import.

## In short

| Question | Answer |
| --- | --- |
| Must the saved mappings (part 2) come first? | **No.** Schwab's known layout is read today without any mapping. If Schwab changes a column, the file is refused and nothing wrong is saved |
| How many PRs until the first import? | **12, about 2,900 lines.** If they grow like the recent ones, up to 4,400 |
| When can a user save something? | With the last of them. Undo is ready before that, because it is the only way to correct an import |
| What does the user see then? | The preview, the result, the list of imports, and which tickers are incomplete. **Not yet a list of transactions or lots:** those pages aren't built |
| Changes to the lot engine or `api/lots`? | **None.** So nothing here waits for "#62 option lots" |
| Migrations | One before the first import: 0017 |
| Workers (ARQ)? | Not needed, with a limit of 5,000 rows per account |

**What was tried** in a throwaway copy with its own temporary database, now removed:

- 200 random histories, each cut into overlapping files and imported in random order. Every one gave the same transactions, order, lots and flags as one single file.
- The same file twice, two saves at the same moment, undo, undo with a confirmed ticker change, and undo of overlapping imports.
- How long a save takes.

Not tried: the questions in section 2, the replacement of a review row (section 3) or the screens.

## 1. The PRs, in order

One PR per issue. "Up to" adds half, because recent PRs grew by more than half. Screenshots and the generated `openapi.json` aren't counted. If a PR passes 400 lines, I stop and propose a split before opening it.

| Issue | What | Code | Tests, fixtures | Docs | Total | Up to |
| --- | --- | --- | --- | --- | --- | --- |
| #294 | The row hash, from the values that the reader read | 80 | 150 | 30 | 260 | 390 |
| #295 | Migration 0017 (section 7) | 90 | 140 | 40 | 270 | 400 |
| #296 | Compare a file with the saved rows: new, already saved, or a question | 100 | 150 | 15 | 265 | 400 |
| #297 | Save: securities, rows, order within a day, rows in review, lots, audit log | 110 | 140 | 15 | 265 | 400 |
| #298 | Undo, and trying again when the account is locked. The last part of #51 without a screen | 70 | 130 | 20 | 220 | 330 |
| #299 | A size limit for every request, before it is read (also on #92) | 45 | 80 | 15 | 140 | 210 |
| #300 | API: create and list accounts | 90 | 120 | 20 | 230 | 345 |
| #301 | API: upload and preview | 120 | 130 | 25 | 275 | 410 |
| #302 | API: save, undo and list | 110 | 140 | 15 | 265 | 400 |
| #303 | Screen: add an account, choose a file | 140 | 110 | 10 | 260 | 390 |
| #304 | Screen: the preview | 150 | 110 | 10 | 270 | 400 |
| #305 | Screen: save, result, list of imports, undo. **First working import** | 140 | 110 | 10 | 260 | 390 |

- **Each is safe on its own.** #294 to #298 are functions that no route calls. No route saves anything before #302, and no screen before #305.
- **What could run at the same time:** #299 and #300 share no files with #294 to #298, so a second session could build them.
- **What waits until after the first import:** saved mappings and extra fields, the mapping screen, answering a row in review, option rows, IBKR and Fidelity, renaming and archiving accounts, and account groups.

## 2. The row hash (#51)

The hash is what tells the app that it already has a row.

**What goes in**, always in this order:

| Value | Written as |
| --- | --- |
| Version of the hash rule, and the reader (`schwab`) | `1`, `schwab` |
| Posted date and trade date | As 2026-06-10. Both, because Schwab can show "posted as of effective" |
| Schwab's action (`hash_label`) | Without extra spaces, and upper and lower case of A to Z count as the same. The rules for other letters can change with Python |
| Symbol, quantity, price, fees, amount | As in the file, before we give them a sign. `$1,010.50` and `1010.5` are equal. Empty fees count as 0 |
| Currency | `USD` |
| **Which one it is among equal rows of the file** | 1, 2, 3 … |

**What stays out:** our own type and signs, the description, the line number, extra fields, the account (the database already keeps hashes apart per account) and our id for the security. If we later correct how a row is read, its hash stays the same. So a row that waits in review today is recognised once the app can read it.

A split has two lines. Each has its own hash, and the split's hash is made from those two.

**Two cases for #296 and #297**, because the hash of a saved row in review can differ from the later one:

- A split whose lines were saved in review, and that can be read later as one row. The other way round is possible too: another split of that day in a later file makes both uncertain. `joined_hash` gives the split's hash from its lines, so both can be recognised.
- A new word that was saved in review, and that the user later matches to a known one. The hash then has the known word.

**Two equal rows on one day.** You really bought 10 AAA at 5.00 twice on 10 June:

| File | Rows in it | Result |
| --- | --- | --- |
| Exported at noon | One purchase | Saved as number 1 |
| Exported in the evening | Both purchases | Number 1 is known, **number 2 is new and saved** |
| The evening file again | Both purchases | Both known, nothing changes |

**Limit:** if two files each hold only a part of one day, and each has one of two equal purchases, the second counts as known. The preview shows the number of known rows, and importing the whole day fixes it.

**What must never change after the first import:** the values, their order and how they are written. The exact hashes of made-up rows are in `fixtures/imports/row_hash/`, and the rule is in the [data model](../data-model.md#row-hash). If the rule must change one day, the new code calculates the old and the new hash for each row of a file and accepts either one.

### When a row is almost the same as a saved one

I tried a new export in which the bank shows an old purchase under a new ticker. **It was saved as a second purchase, without a flag.** So the preview asks in these cases, and nothing is saved until the user answers:

| Case | Example | When it asks |
| --- | --- | --- |
| Only the action differs (decided on #51) | Saved: "Cash Dividend" 12.00 for AAA. New: "Qualified Dividend" 12.00, same day | Always |
| Only the ticker, the posted date or the trade date differs (trade date added on 2027-01-02) | Saved: 10 AAA bought on 2 March. New: 10 BBB bought on 2 March | If the saved row isn't in the file, also when it is from before the file's first day. If both are in the file, both are real |
| Nothing that is saved differs | Saved: 10 shares with one CUSIP. New: with another. Or the user removed the match of a word | As above, without saying what differs |
| Half a split | One file has only one of a split's two lines, another has both | Always, whichever was saved first, also if one of its two dates differs |

The answers are "It is the same, leave it out" and "It is another one, add it". The answer isn't stored, so a later file with the same row asks again.

- **One question per pair of tickers or actions, not one per row,** if it can show what differs. Otherwise each row has its own, because one answer could be wrong for some of them.
- **A row can be in more than one question,** if it resembles more than one saved row, up to about 10 of each kind. If any answer is "It is the same", the row is left out.
- **"It is the same" leaves out as many rows as the question lists,** one for each saved row. If two such answers list the same line, the second leaves out another of the equal rows. Example: two saved purchases of 10 AAA are now two purchases of 10 BBB. That is one question with two lines, and the answer leaves out both.
- **If the similar saved row is also in the file,** it is a question of its own, marked as such, because the two are probably really different.
- **If half of a split is already saved,** leaving out the whole split isn't enough. The app stops and explains how to fix it with undo (#297, #298).

A row that was saved without its action could have had any, so all of these cases count for it.

If a day lies inside the file's dates and a saved row of that day is missing from the file, the preview says how many are missing, those in a question too. Usually the export was filtered.

### Order within a day

When new rows fall on a day that already has rows, the day is numbered again: splits first, then by posted date, then as in the file. This needs the posted date, which isn't stored today. Without it, importing an older file second could put two trades of one day in the wrong order, and FIFO would close the wrong lot.

## 3. Rows that need review

**Today such a row isn't stored, so the lots can look right and be wrong.** I suggest saving it as a transaction of our existing type `other`, with a second row that says why.

The lot engine already refuses to build lots for a security that has an `other` row, and flags it (`unsupported_type`). So this needs **no change in the money code**, and every later rebuild keeps the flag.

**Example.** A made-up file:

| Row | Saved as | Effect on lots |
| --- | --- | --- |
| Buy 10 AAA for 210.00 | `buy` | |
| Sell to Open 1 put on AAA, 99.35 | `other`, no security | Warning for the account |
| Assigned: 1 put on AAA | `other`, **on AAA** | **AAA gets no lots at all**, with a flag |
| Buy 100 AAA for 2,000.00, from the assignment | `buy` | None, because AAA is flagged. Its real cost is 1,900.65 |
| Buy 10 BBB for 50.00 | `buy` | One normal lot |

I tried a file with the same kinds of rows. The lots and flags came out like this.

| Row in review | Security that is flagged |
| --- | --- |
| It names a ticker: a merger, a spin-off, cash in lieu, a reinvested dividend, a tax row, or an amount that doesn't match | That ticker |
| An option that was bought, sold, closed or expired | None yet: the app has no option contracts (#292). The account shows "1 option row isn't counted" |
| An assigned or exercised option | The stock, if exactly one ticker of the file or the account fits the option's name. Otherwise only a warning for the account, **until a later import adds the ticker** |
| A bond, or a security number | None. The account shows the warning |
| A bank transfer with an unknown action | None. The account shows the warning |

- **An assignment and its shares in different files (addition, #297):** a later import also checks the saved assignments and exercises that have no security. If it adds the ticker that fits, that ticker is flagged and gets no lots, instead of lots with a wrong cost. A test covers both orders.
- **This is strict.** One tax row on AAA hides all lots of AAA until the app can read tax rows. The Schwab check already works this way.
- **What is stored:** the reason, the line number, and the quantity, price and fees if they are numbers, without our signs. The amount goes with the transaction, because that cash did move. **Never the Description.** The action is stored only if it passes the existing check for personal details (`can_match`). The symbol is stored only if it is a ticker or an option contract. A CUSIP isn't, because ADR-0009 allows it only in `security_identifiers`; the screen then points to the line in the user's own file.
- **When the app learns to read such a row,** the same file is imported again. The hash matches, and the review row is replaced. That code comes with the first new kind of row, not now.
- **Rows that can't be stored at all stop the file:** the wrong number of columns, a date or an amount that can't be read, or a purchase, sale or payment without an amount. The preview shows the lines. Nothing is guessed and nothing is dropped.
- **A ticker that the shared list can't settle** (`security_for_ticker` returns nothing): all its rows go to review with a new reason, and the account shows the warning.

**For the "#62 option lots" session:** `other` must keep its flag in the lot engine. A test in #297 checks it.

**For whoever builds the pages:** a flagged ticker has no lots, so a page must read `lot_flags` and say "incomplete", never show zero. The API contract has no field for that yet (section 12).

## 4. The uploaded file and the preview

**The file is never kept.** The browser still has it, and sends it again when the user presses Save. Our side has the personal details in it only while a request runs.

- **The preview isn't stored.** It is calculated from the file, and never contains the Description. It carries a short code for exactly what it showed. Saving sends the file and that code. If the file or the account has changed since, nothing is saved and the user sees the new preview.
- **After a reload, or a session that ended,** the user chooses the file again.
- **Routes:** the preview has no id, and saving is `POST /imports` with the file. #301 and #302 change `architecture.md`.
- **The mapping screen later** also sends the file with each step.

## 5. Accounts (#49)

**Today nobody can create an account:** there is no route and no screen. The first import needs only:

- `GET /accounts` and `POST /accounts`, with a name and a type (taxable, IRA, Roth, 401(k), HSA)
- the broker, where only Schwab can be chosen, because it is the only one with a reader
- FIFO, without a choice: the lot engine has nothing else yet, and saving into another kind of account would fail

**Not needed:** renaming, archiving, groups, other lot methods and combined views. #49 stays open for them.

**The wrong account** is the easiest mistake, because Schwab's file doesn't name the account. So the preview shows the account's name in its heading, and warns if rows of the file are already saved in another account of the user.

## 6. Without workers

Everything happens while the user waits. What I measured, on a busy computer:

| Rows | Save | Undo |
| --- | --- | --- |
| 1,200 | about 3 seconds | under 1 second |
| 5,000 | 11 to 15 seconds | 2 to 5 seconds |
| 10,000 | 27 seconds | 3 seconds |

- **The limit: 5,000 transactions per account, and 2 MB per file.** Above it, the preview says so and nothing can be saved. The time depends on the whole account, because its lots are always rebuilt as a whole.
- **Where the time goes:** calculating the lots of 5,000 rows takes 0.3 seconds. Most of the rest, about 7 seconds, is saving them one by one in `api/lots/rebuild.py`. Saving them in one go would raise the limit. That is money code, so it is a small task for after #62.
- **A file with exactly 1,500 or 10,000 rows** is refused, because Schwab may have cut it off. The Schwab check has the same rule.
- **A locked account:** the app tries three times, each in a new transaction, then says "The account is busy. Nothing was saved".
- **Nothing new in the file:** nothing is written, and no lots are rebuilt.
- **When workers are needed:** for larger accounts, prices (#64), and rebuilding every account (#203). ARQ needs the Python package `redis` below version 6, which is already pinned. #184 must come before the first job.

## 7. Migrations

One open at a time, in this order:

| Number | What | When |
| --- | --- | --- |
| **0017** | `transactions.posted_date`. New table `import_review_rows` (transaction, account, reason, line, symbol, qty, price, fees). `import_batches.duplicate_count` | #295 |
| **0018** | **#292, option contracts in the securities list** | After #295 is merged. #296 to #305 need no migration, so the slot is free, and another session can build it |
| **0019** | Part 2 of #50: `import_mappings`, `import_batches.mapping_id`, `transactions.extra_fields` | After the first import |

**Why #292 before the mappings:** gate M1 needs options, and mappings are needed only when Schwab changes its file. #292 doesn't help a user by itself: the reader must also read option rows, and that waits for the samples. If #292's own plan takes longer, 0018 and 0019 can swap.

Going back from 0017 loses the reasons and posted dates. The `other` rows stay, so their tickers stay flagged.

## 8. Security

| Topic | Rule |
| --- | --- |
| Other users | `import_review_rows` gets forced row-level security through the existing helper, with `user_id` in every key. Tests: user B can't see or undo user A's import, and gets the same 404 as for an unknown id |
| Size limit | FastAPI reads a JSON body **before** it checks the sign-in. I tested it: it read everything, then refused. #299 counts the bytes as they arrive and stops with 413: 64 KB for every route, 2 MB for the upload |
| Upload | The route takes the file as the plain body. I tested that a request from someone who isn't signed in is then refused **without reading any of it**. It also means that the file's name, which can hold an account number, is never sent |
| Sign-in and CSRF | The new routes are on the protected router, so `test_every_route.py` covers them |
| Logs and errors | Fixed sentences only, with line numbers and never a cell. A test uploads a file full of made-up private text, makes each step fail, and searches the log and the answers for it |
| Odd characters | A zero character in a cell crashed the save in my trial. Control characters in a stored text are refused, so that row goes to review without its text |
| Formulas | An action such as `=1+1` was saved in my trial. An action that doesn't start with a letter isn't stored. The app shows text and never runs it. **#108 (CSV and Excel export) must add its own protection;** To be noted there |

## 9. Undo

Undo locks the account, deletes the import's transactions, marks the import as undone, rebuilds the lots and writes the audit entry. All of it happens, or nothing.

| What | After an undo |
| --- | --- |
| Lots, closures and flags | As if the import had never happened. If the lot rules changed since, that is logged first, apart from the undo (#202) |
| Rows in review | Deleted with their transactions |
| Audit log | `import_undone`, with the status, account id and row count. The entry for the save stays |
| Securities that the import added | They stay, because other users may use them |
| A confirmed ticker change | It stays. I tried it: after the undo the account was empty, and the same import gave the same lots under the new ticker |
| Confirmed rows of a ticker change ("about another company") | Deleted with the row. After a new import the user confirms them again (ADR-0015) |
| Undo pressed twice | The second one changes nothing and gives the same answer |
| Lot rules that fail, or are newer than the code | Nothing is changed, and the screen says so |

**Overlapping imports.** Import 1 has 1 to 4 March, and import 2 has 3 to 6 March. The rows of 3 and 4 March belong to import 1, because import 2 skipped them. Undoing import 1 removes them too. So the app says: "Rows from 3 and 4 March may also be in a later file. Import that file again to get them back." I tried it, and importing file 2 again restored them.

## 10. The screens

All on the Imports page. No new package is needed.

```
Import into: Main account (Schwab, taxable)

  118 new        3 already saved       2 need review       1 question

  By action       Rows        Total
  Buy               70     -8,400.00
  Sell              40      9,120.00
  Cash Dividend      8         96.00

  Incomplete after saving: AAA (line 14: an assigned option)
  Not counted: 1 option row (line 31)

  Is this the same dividend?   AAA, 2 March, 12.00
    Saved as "Cash Dividend", now "Qualified Dividend"
    ( ) The same, leave it out    ( ) Another one, add it

                                       [Cancel]  [Save 120 rows]
```

The 120 rows are the new ones and the two that need review. A yes to "Another one" makes it 121. The same file a second time says "Nothing new. All rows are already saved", without a Save button.

| Screen | States |
| --- | --- |
| Accounts | None yet ("Add your first account"), loading, form, refused name, can't be loaded |
| Choose a file | Ready, reading, too large, not a Schwab file, columns changed, too many rows |
| Preview | New rows, nothing new, rows in review, questions still open, lines that stop the file, account changed since |
| Saving | Busy with the button off, saved, account busy, connection lost ("Look at the list to see whether it was saved") |
| List of imports | None yet, loading, saved, undone, undo with a confirmation, undo failed |

**What proves it:**

| Kind | What |
| --- | --- |
| Golden files, written first, in `fixtures/imports/save/` | The same file twice. Two equal rows, in a part of the day and the whole day. Overlapping files in both orders, with an "as of" row. A split with `qty_before`. The option example above. A changed action. A changed ticker. The exact hashes |
| Random histories | Cut into overlapping files, in any order: the same result as one file |
| Database tests | Every saved row has its `broker_label`, and every split its `qty_before`. Another user. Two saves at once. A lock that is busy. Undo in each case of section 9 |
| Web tests | Every state in the table, and that Save stays off while a question is open |
| Screenshots | No account, choose a file, preview with questions, stopped file, result, list. Each on desktop and phone, light and dark |

The demo (`make mock`) shows the page with its two accounts, and says that the demo can't import.

## 11. What stays open

**#51** can be closed with #305. **#50** stays open for the mapping. **#49** stays open for the rest of the accounts.

| Issue | For |
| --- | --- |
| #294 to #305 | The first import |
| Saved mappings (0019) | Part 2 of #50, as already approved |
| Mapping screen for columns, words and extra fields, with the warning about "$" columns | Part 3 of #50. Needs two or three PRs |
| #306: show the saved transactions (`GET /transactions` and a simple list) | The next useful step after the first import. #108 is a Should, with filters and export |
| Settle a row in review by hand | Partly in #55. It must say whether #55 covers a row that the app can't read at all |
| Save lots in one go in `api/lots/rebuild.py` | Raises the limit in section 6. Money code, after #62. It could also be a comment on #201 |

Only the numbered ones exist.

## 12. Where the docs, the issues and the code disagree

As found on 2026-12-30. Where the plan needs an answer, it says which one it assumes.

1. **Workers.** `architecture.md` says that imports run in background workers. `workers/` is empty, and this plan saves within the request.
2. **Routes.** `architecture.md` has no route to list imports, says "multipart" for the upload, and gives a preview an id. The plan adds the list, sends the file as the plain body (section 8) and gives a preview no id (section 4).
3. **Order within a day.** ADR-0010 section 6 says that `seq` is kept when a file is imported again. Migration 0008 expects that a day can be renumbered. The plan renumbers a day only when it gets new rows, and would say so in the ADR.
4. **Migration number.** The plan for #50 gives the mappings 0014. That number is taken.
5. **Rows in review.** #50 says that they are listed and never dropped, but the schema has no place for them. FR-44 lets a row wait for the user, and no issue has a screen where the user settles it.
6. **`file_key`** can't be empty, and no document says what it holds once the file is deleted. The plan writes `not_kept`.
7. **CUSIP.** ADR-0009 allows one only in `security_identifiers`. A row in review can have one as its symbol, so the plan doesn't store it.
8. **Speed.** #201 says that a rebuild of 10,000 transactions takes about 2 seconds. I measured 7 to 8 seconds for 5,000 on a busy computer. Mine may be too slow, but the difference is large.
9. **Type of a security.** `security_for_ticker` wants stock, ETF or fund, and Schwab's file doesn't say which. Every new ticker would be saved as a stock for all users until #57 corrects it. Lots don't depend on it.
10. **Broker.** `accounts.broker` is free text, while the importer needs a code such as `schwab`. No document says how one becomes the other. The plan allows only "Schwab".
11. **No field in the API contract** says that a ticker has no lots because of a flag, or that a transaction is in review. The plan for #62 found the first part too. It must be settled before the pages for lots and holdings.

## Decisions (2026-12-30)

1. The plan and its order are approved, one issue for each PR.
2. The uploaded file is never kept. The browser sends it again when the user saves.
3. A row in review that names a ticker hides all lots of that ticker, with a flag, even if it is only a tax row.
4. A file is refused as a whole if a line has the wrong number of columns, or no readable date or amount. The preview shows the lines.
5. Saving works without workers at first, with at most 5,000 transactions per account.
6. Migrations: 0017 for the import, 0018 for option contracts (#292), 0019 for the saved mappings.
7. Creating and listing accounts is enough for the first import, only for Schwab and with FIFO.
8. **Open:** the maintainer compares two Schwab exports of the same period on their own computer, and says in words whether both dates, the action, the ticker and the amounts are the same. Needed before #302 (decided on 2026-12-31).
