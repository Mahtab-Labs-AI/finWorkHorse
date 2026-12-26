# Plan: read a bank's file after the bank changes its columns or wording (#50)

> Status: approved by the maintainer on 2026-12-25, with the answers and additions below. Part 1a is done (#215, #217, #223). The maintainer gave the go-ahead for part 1b on 2026-12-26 (#230).
> Goes to `docs/plans/50-column-mapping.md` with the PR of part 1a. All examples are made up.

## Context

The Schwab reader accepts one exact list of column names. If Schwab renames, moves, adds or removes one column, the whole file is refused. If it changes a word, such as "Buy" to "Bought", every such row goes to review. The user can fix neither. This plan lets the user match the columns and words once, and the app remembers it.

**Checked on 2026-12-25:** the worktree is at the latest `origin/main` (395aa23), there are no open PRs, and no other branch does this work. Migration 0013 is the newest, so 0014 is free.

**A finding that shapes the plan.** I ran made-up rows with swapped columns through today's reader. The quantity x price check (#52) does not catch every swap:

| Swapped columns | Result today |
| --- | --- |
| Price and Amount, Quantity and Amount, Price and Fees, Quantity and Fees | Caught |
| **Quantity and Price** | **Not caught.** 10 x 21.005 and 21.005 x 10 are the same, so the lot gets 21.005 shares |
| **Fees and Amount, on a sell with a fee** | **Not caught.** Amount plus fees is the same, so $210.03 of proceeds is saved as $0.02 |

Today that can't happen, because the column names must be exact. With a mapping it can, so mapped files get two extra checks (below).

## Decided by the maintainer (2026-12-25)

- **Q1, renamed words: A.** When the user says that "Bought" is the new name for "Buy", `row_hash` uses "Buy", so old rows are recognised as duplicates. The label is still saved as it came.
- **Q2, tax rows: A.** A user may map a tax row, such as "NRA Tax Adj", to dividend. It stays separate, negative and labelled. The app never suggests it.
- **Q3, more than three PRs: yes.** Part 1 is two PRs (columns, then wording), part 2 is one, and part 3 gets its own plan when sign-in is close.
- **Q4, the uploaded file: deleted** when the import is saved or cancelled, and after 24 hours at the latest. It is a requirement of part 3.

Added by the maintainer:
1. **Names and behaviour that `tools/schwab_check` uses stay as they are:** `read_schwab()`, `read_lines()`, `COLUMNS`, `TRADES`, `JOURNAL` and `_ticker()`. Its tests pass without changes.
2. **One bad trade doesn't stop a short file.** With fewer than 10 trades, one failed trade goes to review and the import continues, if at least 3 other trades pass.
3. **Ask before part 2 takes the migration slot,** because #48 needs a table too.
4. **One PR open at a time, and stop after each.** Report its number. Never merge.

## How it works

The mapping is a step **before** the bank's own rules. It turns the file into the layout that the bank's code already knows, and the code then runs as it does today.

```
file -> exact known layout? --yes--> Schwab's rules -> transactions + review
             |no                          ^
             +-> confirmed mapping? -yes-> reorder columns, translate words, extra checks
                      |no
                      +-> stop: "these columns are new, these are missing, this may match"
```

**What a mapping can change, and what stays in code**

| A mapping can | Only code can |
| --- | --- |
| Say which column holds each known field | Combine a split's two rows |
| Ignore a new column, or keep it as text | Newest-first order, and the order within a day |
| Say that a new word replaces a known one ("Bought" is "Buy") | Signs, and which types a row may have |
| Say which of our types a new word is | Formats of dates and numbers, "posted as of effective" |
| | Finding the heading row: title lines, total lines, sections |
| | Which fields are needed; options, mergers and bonds |

A known column name always means its own field, and a known word always keeps its meaning. A user can't remap "Sell to Open" to "sell" to get past the review. If a bank gives an old name a new meaning, that is a code change with golden files.

**Columns.** Schwab needs seven: Date, Action, Symbol, Quantity, Price, Fees & Comm and Amount. Description may be missing: then splits go to review, because their rows are paired by name.
- **Suggestion:** the same name apart from case, spaces and punctuation, or a name on a short list in code (such as "Transaction Type" for Action). If two columns could match, the app suggests neither. There are no "closest match" scores. A suggestion does nothing until the user confirms it, and that includes columns that only moved.
- **Missing:** the app names our field ("Fees & Comm is missing") and stops. It never assumes zero. The user can still pick another column for it.
- **Two columns for one field, or one column for two fields:** refused. So is a mapped column whose name appears twice in the file.
- **Fewer than seven columns:** refused as "not a Schwab export", as today, so a title line never shows up as column names.

**Words.** For each unknown word, the user picks one of these, or leaves it in review:
- **The new name for a known word**, such as "Bought" for "Buy". All rules of the known word apply, including splits.
- **A new kind of row, with one of our types.** Schwab offers only the types that its reader can check: buy, sell, dividend, interest, fee, return of capital, deposit and withdrawal. Deposits must be positive and withdrawals negative, neither may have a symbol, and a dividend or return of capital must have one.

`broker_label` always keeps the word as it came. Until now it could only hold words from our code. Now it can also hold a word that the user confirmed, so a word that looks like personal details (below) can't be mapped.

## Catching a wrong mapping

These run for every mapped file, also when the mapping was saved earlier:

1. **Every existing row check**, including quantity x price against the amount.
2. **The "$" check**, when Quantity, Price, Fees or Amount was renamed. Schwab writes "$" on prices, fees and amounts, and never on quantities. A file that doesn't is stopped. This catches Quantity and Price swapped.
3. **Fees above the amount:** such a sell goes to review. This catches Fees and Amount swapped.
4. **The trades must prove the mapping**, when one of those four was renamed. The import stops if the file has no trade, or if too many trades fail the number checks:

   | Trades in the file | Continues when |
   | --- | --- |
   | 10 or more | At least 9 in 10 pass |
   | Fewer than 10 | All pass, or one fails and at least 3 others pass |

   A failed trade always goes to review. A trade held back for another reason, such as a bond, isn't counted.
5. **The preview**, before anything is saved: the first rows as we read them, the total and number of rows for each word, and what is ignored, kept or in review.

**What no check can catch:** a date column with another meaning, such as the settlement date, and a word given the wrong cash type, such as a deposit called a dividend. Only the user can see these in the preview, so it shows both.

## Layout versions

- **Recognising a layout:** a fingerprint (SHA-256) of the column names in order, for each user and bank. The same fingerprint uses the saved mapping without asking. The preview still appears.
- **Versions are only added, never changed.** Each confirmed change is a new version. Older files keep matching their own version, and each import records which one it used.
- **Words belong to the bank, not to one layout,** because a bank can change a word and keep its columns. Each version holds all words so far.
- **A saved mapping that fits only partly is never applied.** Its matching columns are filled in as suggestions, the rest is asked, and the result becomes a new version.
- **Saved for next time only when the import is saved,** so an abandoned mapping is never reused.
- **A layout that many people meet** can be added to the code with a golden file.
- **To correct a saved import** after changing a mapping: undo it (#51), then import again.

## Extra fields and personal details

- **Default: ignore.** The user chooses each column to keep and can give it a label.
- **Stored** as text in one new column, `transactions.extra_fields`. The lot engine never reads it, and a test proves that the lots are the same with and without it.
- **Shown** in the preview and in a transaction's details, as plain text. It is left out of logs, error messages, the MCP server and the AI assistant.
- **Not part of `row_hash`.** Otherwise keeping one more column would make every old row look new. The hash is made from the values as read, after the mapping, so the same trade matches in any layout. Importing a row again doesn't add extra fields to it; that needs undo and import.
- **A field that should affect cost or profit** is added in code, with golden files. A CUSIP or ISIN isn't kept as an extra field either: that is #56.

A column can't be kept, and a word can't be mapped, when:
- its name or label contains description, memo, note, detail, comment, name, account or address;
- its name, its label or any value has an "@", seven digits in a row, or a hidden account ending such as "...123"; or
- a value is longer than 100 characters.

Also, if no column is matched to Description, the user must first say which column it is, or that it is gone. Only then can extra columns be kept. So a renamed description can't slip in.

**Limit:** no rule can recognise every name of a person. The app says so next to the "keep" choice.

**Column names** can hold personal details too. The names of ignored columns are never stored. A name that looks personal can only be ignored, and it counts as "?" in the fingerprint. Errors name our field, never the file's column.

## Other banks and positions

The mapping code knows nothing about Schwab: each bank's code passes in its columns, needed fields, words and "$" rule. The remarks on IBKR and Fidelity are general knowledge, to be checked with their samples.

| Issue | Can it use this? |
| --- | --- |
| #53 IBKR | Yes for a Flex CSV, where users choose their own columns. An activity statement holds several tables, so its code must first take out one table |
| #90 Fidelity | Yes for columns. Its code must first remove text above and below the table. Its Action may be a sentence with the security's name, which must not become the label, so code has to cut it down first |
| #54 Positions | Yes for columns; it has no words. Its title, cash and total lines stay in code. `tools/schwab_check` keeps its own strict reader and isn't touched |

## Part 1a: columns (#215 and #217, one PR each)

> **Changed on 2026-12-25:** part 1a came to about 800 changed lines, so it is split, as "Verification" says. #215 matches columns and ignores new ones. #217 keeps a new column as text: M03, `ImportedTransaction.extra` and the rules for personal details in kept columns. `apply` is called `map_columns`, and the "$" check works on each row, so that one odd row goes to review and a swap still stops the file through the check on the trades.
>
> **Changed after the code review of #215:** the user must always say which column is Description, or that there is none. The check on the trades looks only at their four numbers, so an empty symbol or a bad date doesn't count. **In a mapped file, a trade must match to the cent,** or it goes to review: the allowance of one cent (#52) could hide a fee of one cent in another column (M13). A file with a separate Trade Date column is stopped (M14), because Date is the posted date and lots need the trade date.
>
> **Added by the maintainer after the review of #218:** the preview (part 3) warns about every column that isn't matched to a field, whether ignored or kept as text, if it holds "$" amounts or its name suggests a fee, commission, tax or charge. It shows the column's total and says that it isn't in any calculation. With a test. A fee in such a column is lost when Amount is before fees, and no check can catch that.
>
> **Changed after the code review of #217:** a list of forbidden forms always misses some, so a kept value must now have a known harmless form: a date, an amount with "$", thousands commas or "%", a number of up to six digits, or words with at most two digits. One other value in the column, and it can't be kept. More names are refused too, such as Acct, Remarks, Phone, SSN and CUSIP. Rows of the wrong length don't count.
>
> **Added by the maintainer after #221 (#223):** a new column can change the result even when nothing uses it. In a mapped file, whether the column is ignored, kept, matched to Description or there twice, the whole file stops if an Account column has more than one value, a Currency column has a value other than USD, or a Status column has a value that isn't blank or a known word for a completed trade or payment. An account can't be matched to Description. The names and words are lists in code, so **a column with an unknown name isn't caught**. A Settlement Status may also be Pending, Unsettled or Open, because the trade itself is done. An Account Type may be any mix of Cash, Margin and Short, which one account can have together. Any other type, such as Individual, must be the only one in the column. Two accounts of the same type aren't caught when no other column tells them apart. Golden files M15 to M24.

No database. Files:
- **New `api/importers/mapping.py`:** `KnownLayout` (what a bank's code knows), `ColumnMap` (what the user confirmed), `suggest`, `apply`, `fingerprint`, `looks_private`, and `MappingNeededError` with the open columns. That error is a kind of `ImportFileError` with today's text, so existing callers and tests see no difference.
- **`api/importers/reader.py`:** take `read_table` (headings and rows) out of `read_lines`, which keeps its signature and errors. `Line` gains two optional fields: the original cells and the extra fields.
- **`api/importers/schwab.py`:** `read_schwab(data, mapping=None)`, so `read_schwab(data)` works as before. With the exact layout and no mapping it runs today's code. Reviewed rows still show the file's own cells.
- **`api/importers/rows.py`:** `ImportedTransaction.extra`, hidden from `repr`.
- **`docs/architecture.md`:** a short section on what a mapping can change.

Golden files first, in a new folder `fixtures/imports/mapping/`, each with `input.csv`, `mapping.json` and the expected result. S01 to S09 and their test don't change.

| Case | Covers |
| --- | --- |
| M01 | Columns moved: a buy, a sell with a fee, a dividend, an "as of" row and a split. The result equals the same rows in today's layout |
| M02 | Action, Fees & Comm and Amount renamed: the suggestions, then the result |
| M03 | Two new columns: one ignored, one kept with a label. Money values stay the same |
| M04 | Fees & Comm missing: stops and names it |
| M05 | Price and Amount swapped: stops |
| M06 | Quantity and Price swapped: stops, although every row passes quantity x price |
| M07 | Fees and Amount swapped, with only sells: stops |
| M08 | A short file with a renamed Amount: one bad trade goes to review, and the other three are read |

Unit tests: two possible matches, two columns for one field, repeated and empty column names, each personal-details rule, a renamed Description, the limits for a renamed number column (no trade; 1 of 1, 2 of 3, 3 of 4 and 7 of 9 trades pass; 9 of 10 and 8 of 10 pass), and no file text in any error or `repr`.

## Part 1b: wording (#230, one PR)

> **Decided while building:** the words are given to `read_schwab` apart from the column mapping, because they belong to the bank and not to one layout. In a file with the known columns, the extra checks for a mapped file don't run, because no column can be mixed up. A word that differs from a known one only in case, spaces or punctuation can only be matched to that known word.
>
> **Changed after the code review of #230:** a word with short, cover, open or close in it can't be a plain buy or sale (ADR-0014). Negative interest without a symbol goes to review, as for Bank Interest, so tax withheld on bank interest does too. When a number column was renamed and no trade has a known word, `WordsNeededError` gives the unknown words, instead of saying that the file has no trades.
>
> **Changed after the code review of #231:** a word is also refused when it names a payee, beneficiary, owner, holder, client or customer, or has remark, phone, birth, passport, IBAN, SSN or tax ID in it, as for a kept column. Words such as "Shareholder Distribution" and "Security Transfer" can still be matched.
>
> **Added by the maintainer after #225:** a currency column that spells out US dollars is read (M25), and the error for any other value now says that it "isn't clearly USD", which is also true for "$".

Files: `mapping.py`, `schwab.py`, `rows.py`. `ImportedTransaction` gains `hash_label`, the known word that #51 puts in `row_hash`.

| Case | Covers |
| --- | --- |
| M09 | "Bought" and "Sold" as new names for Buy and Sell, a renamed split pair, and one unknown word left in review. Labels stay as they came |
| M10 | New kinds of rows: a dividend, a fee, a deposit, and a withdrawal with the wrong sign, which goes to review |
| M11 | The same trades in the old and the new wording: the same transactions and `hash_label` |

Unit tests: a known word can't be remapped, "Sell to Open" stays in review, a type that the reader can't check is refused, and so is a word that looks personal.

## Part 2: saved mappings (one issue, one PR, label `schema-change`)

Migration 0014. **Ask the maintainer before taking the slot:** #48 needs a table too, so this may become 0015. It needs no sign-in: the tests set the user as they do today.

**New table `import_mappings`** (tenant, forced row-level security through `enable_tenant_rls`):

| Column | Notes |
| --- | --- |
| `id`, `user_id`, `created_at` | As in every tenant table, with `UNIQUE (id, user_id)` |
| `broker` | A code such as `schwab`, as in `security_identifiers` |
| `kind` | `transactions` or `positions` |
| `version` | From 1, unique per user, broker and kind |
| `fingerprint` | 64 hex characters |
| `columns`, `kept`, `words` | `jsonb` objects: field to column, column to label, word to known word or type. Checked in code against the bank's layout on every read |
| `confirmed_at` | Null until an import that uses it is saved. Only confirmed versions are reused |

The app may read, add and delete rows, and update only `confirmed_at`. That goes in the allowlist in `api/tests/db/test_guard.py`.

**Also in 0014:**
- `import_batches.mapping_id`: nullable, with a key on `(mapping_id, user_id)`, so an import can't use another user's mapping.
- `transactions.extra_fields`: nullable `jsonb`, an object with only text values and a size limit.

**Code:** `api/importers/saved_mappings.py` finds the mapping for a file, prefills one that fits partly, and adds a version. **Docs:** `docs/data-model.md`.

**Tests first:**
- M12: a file that fits version 1 only partly gives the prefilled suggestions and the open columns.
- An old and a new layout each find their own version. An unconfirmed version is never reused. Two saves at once can't create the same version.
- User A can't read, use or link user B's mapping.
- Numbers and nested values in `extra_fields` are refused.
- Rebuilding lots gives the same result with and without extra fields.

## Part 3: upload and the mapping screen (own plan later)

```
Your Schwab file has a new layout. Match its columns once.

  We need        Column in your file        First values
  Action         [Transaction Type v]       Buy, Sell            suggested
  Amount         [Choose a column  v]       -                    needed
  New column     Settle Date                03/06/2026           (o) Ignore  ( ) Keep as text

                                            [Cancel]  [Show preview]
```

It uses the routes already in `docs/architecture.md`: `POST /imports`, `/imports/{id}/mapping`, `/commit` and `/undo`. It is at least three PRs: upload and preview, save and undo, and the screen.

| Waits for | Why |
| --- | --- |
| #34, then #35 | Every route needs a signed-in user, and the screen needs the sign-in page |
| #49 | An import belongs to an account |
| #51 | `row_hash` can't be empty, so nothing can be saved before it exists |
| Its own plan | It must say where the uploaded file is kept until then |

**The uploaded file holds descriptions, so it is deleted** when the import is saved or cancelled, and after 24 hours at the latest. A test proves each case.

Saving also locks the account and rebuilds its lots, retries when the lock is busy, and tests that every saved row has its `broker_label`, as recorded on #50.

**Parts 1a and 1b wait for nothing except the maintainer's go-ahead for each. Part 2 also waits for the migration slot.**

## Verification

- Each PR: golden files fail first, then `make lint-python`, `make test-python` and `make golden`. `git diff` shows no change under `fixtures/imports/schwab/`, in `tests/golden/test_schwab_import.py` or in `tools/schwab_check/`.
- Part 2: `make migrations-check` on a throwaway `*_test` database, which steps 0014 up and down.
- `make openapi` changes nothing in parts 1 and 2.
- `/code-review` before each PR. Each PR is counted before it is opened, and split if it is over about 400 lines. Only the maintainer merges.

## Other choices in the approved plan

- A file with a renamed number column and no trades is stopped. That is strict on purpose: a longer export solves it.
- Reading stops if Schwab drops the "$" and renames a number column at the same time. That needs a code change.
- One saved table for both columns and words, instead of two.
- Recorded on #51 before part 1a starts: the hash uses the values after mapping, leaves out extra fields, and follows Q1.
- Each part gets its own issue under #50, and #50 stays open until part 3 is done. Only part 1a starts now.
- `analytics/`, `api/lots/`, `api/auth/`, `api/main.py`, compose and `tools/schwab_check/` aren't touched in parts 1 and 2.
