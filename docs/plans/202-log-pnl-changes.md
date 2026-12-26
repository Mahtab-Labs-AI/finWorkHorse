# Plan: log realized P&L changes when the lot rules change (#241, #202)

**Goal:** when new lot rules replace an account's saved closures, every closure whose realized P&L changed gets one entry in `audit_log`, saved together with the new rows or not at all.

**Status:** approved by the maintainer on 2026-12-26, with the suggested answers and two changes, which are worked into the text below:

1. **Never go backwards, in this PR** (question 3). If an account has any saved lot, closure or flag with a newer `calc_version` than the code's, `lock_account` and `rebuild_lots` raise `NewerRulesError` and change nothing. The error names the versions, never amounts. So #61 and #62 need #202, but don't wait for #203.
2. **One PR** (question 5). Propose a split only if it grows well beyond about 450 changed lines, without this file.

**Split, approved the same day.** The work came to 647 changed lines, so it is two PRs, one after the other: the comparison and its golden files (#241), then saving to the log (#202). Sizes are under "Size".

The plan was written against `main` at 06a6dfb.

## Summary

- **Two PRs, no migration:** #241, then #202. `audit_log` (#236) already has everything needed.
- **The comparison is a pure function in `analytics/lots/`.** `api/lots/rebuild.py` reads the closures before and after the rebuild, and writes the entries.
- **Any difference in the stored value counts,** down to 0.000001.
- **`lock_account` brings an account up to date before an import or undo can change it.** Both must already call it first, so neither can forget this step.
- **No change to the lot rules, `CALC_VERSION` or an existing golden file.**
- **#184 isn't needed first.** It matters only for worker jobs, and #203 adds the first one. This plan has no worker code.

## How it works

`rebuild_lots`, on an account whose saved rows are older than `CALC_VERSION`:

1. Lock the account.
2. Read the `calc_version` of its saved lots, closures **and flags**. If any is newer than the code's, stop with `NewerRulesError`. If none is older, rebuild as today and log nothing.
3. Read the old closures.
4. Rebuild: delete, update and insert, as today.
5. Read the new closures with the same query.
6. Compare the two, and write the entries with `record` from `api/audit.py`.

All six steps are in the caller's transaction.

- **Why flags count in step 2:** an account whose only security had a split has a flag and no lots or closures. When #61 supports splits, its closures appear, and they must be logged.
- **Why the new closures are read back** and not taken from the engine: both sides are then exactly what is stored, at the column's scale. #62 can change the engine's types without touching this.
- **An account with no saved rows** logs nothing. Every trade leaves a lot, a closure or a flag, so such an account was never rebuilt or holds only cash rows.

### The pure part

New file `analytics/lots/changes.py`. It uses only the standard library and `analytics.money`, and ids are plain text, as in the engine.

```python
@dataclass(frozen=True, slots=True)
class RealizedPnl:
    """What the log says about one closure. A P&L of None is unknown, never zero."""
    open_txn_id: str | None
    close_txn_id: str
    close_date: date
    security_id: str
    realized_pnl: Money | None
    currency: str
    calc_version: int

type Change = tuple[RealizedPnl | None, RealizedPnl | None]  # before, after; None: no closure

def pnl_changes(before: Iterable[RealizedPnl], after: Iterable[RealizedPnl]) -> list[Change]
```

The result is sorted by closing date, closing transaction and opening transaction, so the same change always gives the same list.

### In `api/lots/rebuild.py`

```python
def lock_account(conn: Connection, account_id: UUID) -> Account   # same signature; now also updates old rows
def rebuild_lots(conn: Connection, account_id: UUID) -> None      # same signature
```

Both raise `NewerRulesError`, a type of its own, so that a job can tell it from a lock timeout: trying again doesn't help.

The lock itself and the rebuild itself move into two private functions that both of these call. So an old account is rebuilt once by `rebuild_lots`, not twice.

## Matching closures

**Key:** opening transaction, closing transaction and closing date.

| Case | Result |
| --- | --- |
| One sale closes parts of several lots | Each part has its own opening transaction, so the keys differ. Each part is compared, and logged, on its own |
| New rules make a sale close another lot | The old closure disappears and a new one appears: two entries |
| New rules move the closing date, as #62 may for a paired assignment | Also two entries. The date decides the tax year, so it shouldn't change silently |
| The same key twice on one side | `pnl_changes` raises an error and the transaction rolls back. It never guesses |

**Can a key repeat?** Not today. The database allows one lot per opening transaction, and one closure per lot, closing transaction and date. The exception is a lot without an opening transaction, seeded from a positions snapshot. Nothing creates those yet. Two of them closed by one sale would share a key, so the work that adds them must decide what identifies them. The error makes sure that isn't missed.

## What counts as a difference

**The exact stored value (6 decimals), not the rounded cent.**

- Totals add up unrounded stored values (ADR-0010 section 5), so many tiny changes can move a total by cents.
- A rounding rule is itself a lot rule. Rounding to cents first would hide the very change it made.
- "Same" then has one meaning, with no tolerance to choose.
- **The cost:** a new rounding rule can log many entries of 0.000001. A page can hide those later; what isn't logged can't be recovered.

| What changed | Logged? |
| --- | --- |
| Realized P&L, by any amount | Yes |
| Known to unknown P&L, or back | Yes. The unknown side has `"realized_pnl": null` |
| A closure appears or disappears, even with a P&L of 0 or unknown | Yes. The missing side is null as a whole |
| Quantity, cost, proceeds, carried premium or `term`, with the same P&L | No. #202 is about realized P&L |
| Cost or quantity of an open lot | No. Nothing is realized |
| A flag appears, disappears or changes | Not by itself. If it withholds or releases closures, those are logged |
| Nothing but `calc_version` | No |

## What an entry holds

One entry per changed closure: `realized_pnl_recalculated` / `account`, with the account's id. The fields are those in `docs/data-model.md`, "Audit log". For the first row of C01 below:

```json
before: {"open_txn_id": "…", "close_txn_id": "…", "close_date": "2025-02-03", "security_id": "…",
         "realized_pnl": "50.000000", "currency": "USD", "calc_version": 1}
after:  the same, with "realized_pnl": "25.000000" and "calc_version": 2
```

**The docs and the issue disagree on one point.** #202 asks for both versions in every entry. But when a closure appears or disappears, one side is null, and its version is lost with it. I suggest one extra field on the side that exists, `other_calc_version`, only in those entries (question 2).

## An import or undo that finds older rows

| Step | What happens |
| --- | --- |
| 1. `lock_account` | Locks the account, finds old rows, rebuilds them with the new rules and logs. The user's transactions are still unchanged, so the log holds rule changes only |
| 2. The import adds rows, or the undo deletes them | As today |
| 3. `rebuild_lots` | The rows now have the current version, so it logs nothing |

- **Why inside `lock_account`:** #50 and #51 are already told to call it before they change anything. A separate function would be one more thing to forget, and an undo would then delete the old closures before anyone compared them.
- **The same rule for #60:** changing an account's lot method is the user's own change, so it must also call `lock_account` first. I'd add that to the docs.

**What a failure leaves behind.** Everything is one transaction, so a failure at any step, including the import's own later steps, leaves the old transactions, lots, closures and flags with their old version, and no entries. The next attempt starts again from there.

**One consequence:** if new rules crash on an account, an undo fails too, because step 1 comes first. The engine is meant to flag what it can't handle, not to crash.

## Two rebuilds at once

The second waits for the account's lock, and only then reads the saved version. It finds the new one and logs nothing. I tried this with a rough version: one rebuild logged 100 entries and the other none.

A rebuild that waits more than 3 seconds fails, as today, and leaves nothing behind. The caller retries in a new transaction. A rebuild that logs takes longer, so this will happen more often just after a rule change.

## Many differences at once

**One entry per changed closure, with no limit and no summary.** The most possible is the number of old closures plus the number of new ones. An entry's side takes about 260 bytes of the 4,096 allowed.

Measured with a rough version on a throwaway PostgreSQL 16, on a busy machine, with every closure changed:

| | 1,000 transactions, 1,000 entries | 10,000 transactions, 10,000 entries |
| --- | --- | --- |
| Rebuild, as today | 0.9 s | 8.9 s |
| Reading and comparing | 0.04 s | 0.4 s |
| Writing the log | 0.5 s | 4.6 s |
| **Total** | **1.4 s** | **13.9 s** |

- 10,000 entries take about 6.5 MB.
- On an account that is up to date, the extra check takes about 0.01 s.
- An import that finds old rows rebuilds twice: about 23 s in this worst case (added up, not measured). #203 is there to rebuild accounts before a user meets this.
- **The rebuild is slower here than the 2 seconds noted in #201.** Nearly all of it is saving rows one by one. This machine was under load, so #201 should measure it again. I wouldn't change it here.

## A changed rule, without changing the real rules

Tests replace two names in `api.lots.rebuild`, and pytest puts them back: `CALC_VERSION` becomes 2, and `build_lots` becomes a made-up rule. Each rule is a few lines around the real `build_lots`, in `tests/golden/changed_rules.py`:

| Made-up rule | What it does |
| --- | --- |
| `last_first` | Reverses the order of trades on the same date |
| `ignore_splits` | Drops split rows, so their security is no longer withheld |
| `free_is_unknown` | Shares bought for 0.00 have an unknown basis, so their closures have no P&L |

## Golden files, written first

New folder `fixtures/lots/changes/`. Each case has `transactions.csv`, in the format of `fixtures/lots/stored/`, and `expected.log.csv`. One `README.md` holds the working below. In the expected file, `none` means that there was no closure and `unknown` that its P&L is null.

I ran all four cases through today's engine with the made-up rules, and the numbers match.

### C01: `last_first`. Changed, gone, new and unchanged closures

| Txn | Date | Order | Trade | Net amount |
| --- | --- | --- | --- | --- |
| t1 | 2025-01-02 | 1 | buy 10 AAA | 100.00 |
| t2 | 2025-01-02 | 2 | buy 10 AAA | 120.00 |
| t3 | 2025-02-03 | 1 | sell 15 AAA | 225.00 |
| t4 | 2025-02-04 | 1 | sell 5 AAA | 80.00 |
| t5 | 2025-01-03 | 1 | buy 10 BBB | 100.00 |
| t6 | 2025-01-03 | 2 | buy 10 BBB | 100.00 |
| t7 | 2025-02-05 | 1 | sell 15 BBB | 150.00 |
| t8 | 2025-01-06 | 1 | buy 10 CCC | 50.00 |
| t9 | 2025-02-06 | 1 | sell 10 CCC | 70.00 |

Old rules sell t1 first; the made-up rule sells t2 first. t3 brings in 15.00 a share and t4 16.00.

| Lot, sale | Old: proceeds − cost | New: proceeds − cost | Log |
| --- | --- | --- | --- |
| t1, t3 | 10 shares: 150 − 100 = 50 | 5 shares: 75 − 50 = 25 | 50.000000 → 25.000000 |
| t2, t3 | 5 shares: 75 − 60 = 15 | 10 shares: 150 − 120 = 30 | 15.000000 → 30.000000 |
| t2, t4 | 5 shares: 80 − 60 = 20 | no closure | 20.000000 → `none` |
| t1, t4 | no closure | 5 shares: 80 − 50 = 30 | `none` → 30.000000 |
| t5, t7 | 10 shares: 100 − 100 = 0 | 5 shares: 50 − 50 = 0 | nothing: only quantity and cost changed |
| t6, t7 | 5 shares: 50 − 50 = 0 | 10 shares: 100 − 100 = 0 | nothing |
| t8, t9 | 70 − 50 = 20 | the same | nothing |

AAA's total is 85.00 under both rules, so a total alone would have hidden all four changes.

### C02: `last_first`. A difference of 0.000001

Buy 1 AAA for 30.00 three times on 2025-01-02 (t1, t2, t3), then sell 3 for 100.00 on 2025-02-03 (t4). Each lot gets 33.333333, and the last lot matched takes the remainder, 33.333334.

| Lot, sale | Old | New | Log |
| --- | --- | --- | --- |
| t1, t4 | 33.333333 − 30 | 33.333334 − 30 | 3.333333 → 3.333334 |
| t2, t4 | 33.333333 − 30 | the same | nothing |
| t3, t4 | 33.333334 − 30 | 33.333333 − 30 | 3.333334 → 3.333333 |

### C03: `ignore_splits`. Closures appear where there was only a flag

Buy 10 AAA for 100.00 on 2025-01-02 (t1), a split on 2025-01-15 (t2), sell 4 for 60.00 on 2025-02-03 (t3), sell 6 for 60.00 on 2025-02-04 (t4). Today the split withholds AAA, so the account has one flag and nothing else.

| Lot, sale | Old | New | Log |
| --- | --- | --- | --- |
| t1, t3 | withheld | 60 − 40 = 20 | `none` → 20.000000 |
| t1, t4 | withheld | 60 − 60 = 0 | `none` → 0.000000 |

### C04: `free_is_unknown`. Known to unknown

Buy 10 AAA for 0.00 (t1) and 10 BBB for 100.00 (t2) on 2025-01-02. On 2025-02-03, sell 5 AAA for 50.00 (t3) and 5 BBB for 70.00 (t4).

| Lot, sale | Old | New | Log |
| --- | --- | --- | --- |
| t1, t3 | 50 − 0 = 50 | unknown | 50.000000 → `unknown` |
| t2, t4 | 70 − 50 = 20 | the same | nothing |

**Each case also runs backwards** in the database test: version 3 brings the real rules back, and the log must hold the same rows with the sides swapped. That covers unknown to known, and closures that disappear because their security gets a flag.

## Files

| File | Change |
| --- | --- |
| `analytics/lots/changes.py`, `analytics/lots/__init__.py` | New comparison, exported |
| `api/lots/rebuild.py` | Read, compare and log; `lock_account` updates old rows |
| `fixtures/lots/changes/` | README and C01 to C04 |
| `tests/golden/changed_rules.py`, `tests/golden/test_lots_changes.py` | Made-up rules; golden test without a database |
| `api/tests/owner/test_log_pnl_changes.py` | Tests on the real database, as `fwh_app` |
| `docs/data-model.md`, ADR-0010 section 8 | What is logged and what isn't; `lock_account` first |

`analytics/lots/` and `tests/golden/` aren't in the issue's list of paths. Both are in the money core lane.

## Steps

- [x] **1. Golden files and their test.** Write C01 to C04, the made-up rules and `test_lots_changes.py`. With a `pnl_changes` that returns an empty list, `make golden` must fail on all four cases and on nothing else.
- [x] **2. Tests for the comparison:**
  - no closures on either side gives no changes
  - the same closures with another `calc_version` give no changes
  - unknown on both sides gives no change
  - the same key twice on one side raises an error, also when the opening transaction is null
- [x] **3. Write `pnl_changes`** until steps 1 and 2 pass.
- [x] **4. Failing database tests** in `test_log_pnl_changes.py`:

| Test | Proves |
| --- | --- |
| C01 to C04, forwards and backwards | `audit_log` holds exactly the expected entries, with both versions and P&L as text or null |
| Rebuilding twice on the same version | The second logs nothing |
| An import after a version change | On C01: call `lock_account`, add a sale that changes the closures, rebuild. The log is exactly C01's, and the new sale isn't in it |
| An undo after a version change | The same, deleting a batch that holds t4. t2/t4 and t1/t4 are still logged, although t4 is gone afterwards |
| `lock_account` on an account that is up to date | No row changes and nothing is logged |
| Three failures: while saving the new rows, after the entries are written, and in the import after `lock_account` | Nothing is logged. The old rows keep their ids and version, and the import's rows are gone |
| Two rebuilds at once | The second is shown to wait, and the entries are there once |
| Another account of the same user | Its rows keep the old version, and no entry names it |
| Another user | Can't read the entries |
| Newer rows in one table or in all, with older ones in the others | `lock_account` and `rebuild_lots` both refuse. The same rows, ids and versions, and no entry |
| Old rows, and a lot method the engine doesn't support | `lock_account` refuses and changes nothing |

- [x] **5. Change `rebuild.py`** until they pass. The existing tests in `test_rebuild_lots.py` must still pass. *Changed while building:* their `broken` fixture made a rebuild fail by setting `CALC_VERSION` to 0, which now counts as older code. It breaks an insert instead; the tests are the same.
- [x] **6. Update the docs.**
- [x] **7. Check:** `make golden`, `make lint-python test-python`, `make migrations-check` on an empty throwaway database, then `/code-review`. Each PR closes its own issue, and I stop after each. No merging. Step 7 applies to both PRs; only the second needs `make migrations-check`.

## Size

The estimate was 380 changed lines, and the result 647, without this file: code 147, tests 410, fixtures 79, docs 11. The tests were twice the estimate. The split:

| PR | Content | Steps | Changed lines |
| --- | --- | --- | --- |
| 1, #241 | The comparison, the made-up rules and the golden files. Nothing uses it yet | 1 to 3 | 269 |
| 2, #202 | Reading, logging, `lock_account`, refusing to go backwards, the database tests and the docs. Opened after PR 1 is merged | 4 to 6 | 378 |

**No migration:** the table, its rights and the action name `realized_pnl_recalculated` are already on `main`.

## Limits

- **Old code can't import into an account that newer code already rebuilt,** for example during a deploy or after going back to an earlier release. It gets `NewerRulesError` until the newer code runs.
- **An account with old rows and a lot method that the engine doesn't support** can't be brought up to date, so an import or undo is refused. A rebuild already refuses that lot method today.
- **A changed security type looks like a rule change.** If a shared security goes from bond to stock between two rebuilds, and the version changes too, the log can't tell the two causes apart.

## Left out

- The job that rebuilds every account (#203)
- Rebuilding only from the first changed date, and faster saving (#201)
- The "recalculated" flag on the page, and any page that shows the log
- Worker code (#184)
- Logging changes to open lots, flags, quantity, cost or `term`

## Questions, with the suggested answers as approved

1. **Should any change in the stored value be logged, even 0.000001?** The other choice is only changes of a cent or more. **Suggested: yes, any change.**
2. **Should an entry for a closure that appears or disappears also name the other version?** #202 asks for both versions, but the format in `docs/data-model.md` has no place for the second one. **Suggested: yes,** in one extra field, `other_calc_version`, and I'd update the doc.
3. **Is it right to log only changes from older to newer rules here,** and to leave refusing the other direction to #203? Suggested: yes. **Decided: no, refuse it in this PR.**
4. **Should `lock_account` do the rebuild and the logging itself,** so that an import or undo can't forget it? The other choice is a separate function that #50 and #51 must call. **Suggested: yes, inside `lock_account`.**
5. **Is one PR of about 380 lines fine,** with the split above only if it goes over 400? Suggested: yes. **Decided: yes, up to about 450.** At 647 lines, the split was approved.
