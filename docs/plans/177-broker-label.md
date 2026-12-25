# Plan: keep the broker's own label on imported transactions (#177)

> Status: approved by the maintainer on 2026-12-25. Branch: `e2/broker-row-type`. One PR, about 200 changed lines plus this file, label `schema-change`.
> Copied here from plan mode when it was approved.
> For agentic workers: use superpowers:executing-plans, task by task.

## Context

A stored transaction keeps our type but not the broker's. A −9 `dividend` row could be tax withheld, a dividend owed on short shares, or a correction. Importing the file again can't add the label later, so the column must exist before the first real import (#50, #53).

**Checked on 2026-12-25:** #197 is merged, the worktree is at the latest `origin/main` (4ef4d08), 0012 is the newest migration, there are no open PRs, and no other branch adds a migration that isn't already on main.

## Decided by the maintainer

- No new transaction types. Tax withheld and payments in lieu stay `dividend` or `interest`.
- Always save the label. For Schwab it is the Action text only, never the Description.
- Signs are kept: tax withheld and payments in lieu paid on short shares are negative, payments received are positive.
- Tax withheld stays a row of its own and is never netted into the dividend.
- The docs say that payments in lieu are not qualified dividends.

## Answers from the maintainer (2026-12-25)

Plan approved.

- **Q1: A.** Tax rows keep going to review until there is a real sample.
- **Q2: yes,** the label is part of `row_hash`. For the hash only, trim extra spaces and ignore upper and lower case; the label itself is saved exactly as it came.
- **Added:** a new row that matches a saved row in everything except the label goes to review. It is never added silently, because that would count the income twice. That check belongs in the import step, which doesn't exist yet, so it is recorded on #51 as an acceptance criterion, together with the Q2 answer, and not built here.

## Questions, as asked

**Q1. Should the Schwab reader also start reading tax rows in this PR?** Your 1,200-row export had no action for tax withheld or payments in lieu, so today such a row goes to review as `unknown_action`. Several public Schwab parsers list tax actions ("NRA Tax Adj", "NRA Withholding", "Foreign Tax Paid"). I found no Schwab action for payments in lieu in any of them.
- **A (recommended, and what this plan does):** no. The rows keep going to review until we have a real sample, which is the reader's rule today. The three cases are tested in the database and the API, and the reader is tested to never net tax into a dividend.
- **B:** yes, for those three tax actions only: `dividend` if the row has a symbol, `interest` if it has none. This adds golden case S10 (a dividend with its tax row, tax on bank interest, a tax refund), about 30 lines. Payments in lieu still go to review.

**Q2. Should the label be part of `row_hash`?** Nothing computes the hash yet, so this PR has no code for it. I would record the answer on #51.
- **Yes (recommended):** ADR-0014 already makes the hash "from the original row". Two rows that differ only in their action stay two rows. The cost: if Schwab ever renames an action, importing an old period again shows those rows as new in the preview.
- **No:** a renamed action changes nothing, but two rows that differ only in their action are kept apart only by #51's count of identical rows.

## Design

**Column:** `transactions.broker_label`, `text`, nullable, no default. Not `row_type`, because `lot_flags.row_type` already means our own type.
- `transactions_broker_label_not_blank_ck`: not blank. Null passes.
- `transactions_broker_label_length_ck`: at most 100 characters, so a description pasted in by a later importer is likely to fail.
- Null means that the row didn't come from a file with a label, such as one entered by hand. The reader's field is required, so an importer can't forget it.

**No existing rule rejects the negative amounts** (read in the code, and tested below):
- Migration 0008's sign check covers only buys, sells and redemptions.
- `MoneyStr` in the API accepts a minus sign.
- One reader rule does stop a row: a negative "Bank Interest" row goes to review, because it could be a charge (a `fee`) or a reversal (`interest`). It stays. Tax on bank interest has its own action in the public samples.

**Schwab reader:** `broker_label` is the row's Action. Spaces around it are already trimmed; nothing else changes.
- Only actions listed in `schwab.py` become transactions, so the label is always one of our known words. No name or account number can get in.
- A split is one transaction from two rows. It keeps the action of the **new shares' row**, the one that also gives the symbol and description: "Stock Split" or "Reverse Split", never "Stock Split Adj".

**Not in this PR:** showing the label, and adding it to the API contract. It joins the contract when `/transactions` is built, as ADR-0013 decided for `accrued_interest`. Saving imported rows is #50 part 2, which must copy the label.

**Known limit:** if Schwab books a dividend owed on short shares as a plain negative "Cash Dividend", the label won't tell it from a correction. Only the Description might, and we don't save that. A sample with short shares would show it.

## Tasks

### 1. The column

Files: create `api/migrations/versions/0013_broker_label.py`; change `api/tests/owner/test_transactions.py`, `docs/data-model.md`.

- [x] Failing tests in `test_transactions.py`:
  - `test_tax_and_payments_in_lieu_keep_their_sign_and_label`: insert each row, read `amount` and `broker_label` back, both unchanged:

    | type | security | amount | broker_label |
    | --- | --- | --- | --- |
    | `dividend` (tax withheld) | yes | −9 | `NRA Tax Adj` |
    | `interest` (tax withheld) | none | −0.24 | `NRA Tax Adj` |
    | `dividend` (in lieu, paid on short shares) | yes | −20 | `Payment In Lieu` (made up) |
    | `dividend` (in lieu, received) | yes | 20 | `Payment In Lieu` (made up) |

  - `test_tax_withheld_is_a_row_of_its_own`: a dividend of 60 and its tax of −9 on one day are two rows with those amounts.
  - `test_bad_transactions_are_refused` gains `{"broker_label": " "}` and `{"broker_label": "x" * 101}`, each with its constraint's name.
  - `test_numbers_are_exact_and_defaults_apply` also checks that `broker_label` is null when left out.
- [x] Run `make migrations-check` and see them fail on the missing column.
- [x] Migration 0013 (`down_revision = "0012"`): `op.add_column`, then two `op.create_check_constraint` calls. Downgrade: `op.drop_column`, which drops both checks.
- [x] `docs/data-model.md`, `transactions` row: add `broker_label` and what it holds: the broker's own row type as it came, never a description, name or account number; null when there is none. Migration 0013.
- [x] `make migrations-check` passes. Commit.

### 2. The Schwab reader

Files: change `api/importers/rows.py`, `api/importers/schwab.py`, `tests/golden/test_schwab_import.py`, `api/tests/importers/test_schwab.py`, `fixtures/imports/schwab/`.

- [x] Golden files first: add a `broker_label` column after `type` in all nine `transactions.csv` files (S01 to S09) and in `as_row`. **Reason for the PR:** the reader now returns the label. No other value changes, and no `input.csv` or `review.csv` changes. S02 covers four dividend labels, one with a negative amount, and S08 covers both kinds of split.
- [x] Failing tests in `test_schwab.py`:
  - `test_the_label_is_the_action_and_never_the_description`: a `Cash Dividend` row whose description is `SECRET12345678` gives the label `Cash Dividend`, and `SECRET12345678` isn't in `repr` of the result.
  - `test_a_split_keeps_the_new_shares_label`: a forward split gives `Stock Split`.
  - `test_tax_is_never_netted_into_the_dividend`: a `Cash Dividend` of $1.00 and an `NRA Tax Adj` of −$0.15 for one symbol and day give one dividend of 1.00, and one review row with reason `unknown_action` and all its cells.
- [x] Run the two test files and see them fail.
- [x] `ImportedTransaction` gains `broker_label: str` after `type`. `_make` fills it with `row.action`. `_split` needs no change, because it already builds from the new shares' row.
- [x] `fixtures/imports/schwab/README.md`: say what `broker_label` is, and which row a split takes it from.
- [x] Tests pass. Commit.

### 3. The API check and the methodology

Files: change `api/tests/test_activity.py`, `docs/analytics-methodology.md`.

- [x] `test_a_negative_dividend_or_interest_is_valid`: `Transaction` accepts a `dividend` of −9, an `interest` of −0.24, and a `dividend` of −20 and of 20, and writes the same amounts back. It should pass at once, because it guards a rule that already holds.
- [x] `docs/analytics-methodology.md`, `dividend`, `interest` row: add payments in lieu of dividends, negative when paid on short shares and positive when received. Below the table: "A payment in lieu of a dividend is not a qualified dividend, although its type is `dividend`. The type never says whether a dividend is qualified. Tax withheld is always a row of its own, never netted into the dividend."
- [x] Commit.

No money-core file is touched (`analytics/lots`, `analytics/returns`, `analytics/reconciliation`, `api/lots`).

## Verification

- [x] `make lint-python`, `make test-python` and `make golden`.
- [x] `make migrations-check` on a throwaway database of our own (`finworkhorse_177_test`). It steps 0013 up and down and compares the catalog.
- [x] `make openapi` changes nothing, because the contract is the same.
- [x] `git diff` on the golden files shows only the new column.
- [ ] Before opening the PR: fetch again and confirm that 0013 is still free and that no other schema PR is open. Then run `/code-review` and fix what it finds.
- [ ] Open the PR with `Closes #177`, comment three lines on #177, and record the Q2 answer and the new acceptance criterion on #51. Send the PR number and head commit to the manager session. Never merge.
