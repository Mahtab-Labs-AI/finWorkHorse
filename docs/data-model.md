# Data model

> Moved from the planning doc on 2026-11-21. This file is now the source of truth; change it in the same PR as the code.

## Data model

Transactions are the source of truth; lots, positions and daily valuations are derived from them and can be rebuilt at any time.

Schema conventions are in [ADR-0009](adr/0009-schema-conventions.md). In short: every Tenant table has `user_id` NOT NULL and forced row-level security; Shared + tenant tables have a nullable `user_id` (null = system row); Shared tables are read-only to tenants. Every parent tenant table has `UNIQUE (id, user_id)` and every child references `(parent_id, user_id)`. Every row that holds money has `currency char(3)` (USD only in the MVP). Primary keys are listed under Keys below.

| Table | Key columns | Scope | Notes |
| --- | --- | --- | --- |
| `users` | id, email, settings (jsonb: theme, mode, base currency, risk-free override), created\_at | Tenant | Keyed by its own `id`: the row-level security policy is on `id`, not `user_id`. Migration 0001 |
| `user_identities` | id, user\_id, issuer, subject, email, email\_verified, created\_at, last\_login\_at | Tenant | Unique (issuer, subject). Maps a sign-in token to `users.id`; resolved by the `auth_resolve_user` function (ADR-0007, ADR-0012), which is the only writer. issuer must match `^https://\S+$` and subject must not be empty. email, email\_verified and last\_login\_at are nullable. Nothing limits a user to one identity, but linking identities is not built (ADR-0007). `user_id` → `users.id` is ON DELETE NO ACTION, so a user with an identity cannot be deleted until account deletion is specified. Migrations 0002 and 0004 |
| `currencies` | code, minor\_unit | Shared | ISO 4217 code and decimal places, for display and reconciliation (ADR-0010 section 2). Read-only to the app. USD only until v2. Migration 0005 |
| `accounts` | id, user\_id, name, broker, type (`taxable`, `ira`, `roth`, `401k`, `hsa`), lot\_method (`FIFO`, `LIFO`, `HIFO`, `SPECIFIC_ID`, `AVERAGE_COST`), currency, archived\_at, created\_at | Tenant | lot\_method drives the lot engine and defaults to `FIFO`. `401k` includes PCRA. archived\_at is null while the account is active. Migration 0005 |
| `account_groups`, `account_group_members` | id, user\_id, name, created\_at; user\_id, group\_id, account\_id | Tenant | e.g. "Retirement" = IRA + 401(k). Deleting a group or an account deletes only its membership rows. Migration 0005 |
| `securities` | id, ticker, figi, name, asset\_type (`stock`, `etf`, `fund`, `option`, `bond`, `cash`, `crypto`, `index`), exchange, currency, sic\_code, multiplier (required; checked to be 1 except for options), occ\_symbol, underlying\_id, strike, expiry, option\_right (`C`, `P`), created\_at | Shared | One row per instrument, kept across a ticker change if the new ticker isn't a row of its own yet. Otherwise both stay, and each user's `ticker_changes` joins them ([ADR-0015](adr/0015-ticker-changes.md)). An `index`, such as SPX, is only the underlying of an option or a benchmark, never a holding. CUSIP and ISIN are not stored here; they live in tenant rows of `security_identifiers` (see Security identifiers). Check: an option has occ\_symbol, underlying\_id, strike, expiry and option\_right, and nothing else has any of them; standard options have multiplier 100, and an adjusted contract after a corporate action is its own security row. Read-only to the app. Migration 0006 |
| `taxonomy_schemes` | id, user\_id (null = system), name | Shared + tenant | System: Asset class, Sector/Industry, Region. Users add their own |
| `taxonomy_nodes` | id, scheme\_id, user\_id (null = system), parent\_id, name, path (ltree), level | Shared + tenant | Any depth: Equity → US → Large cap |
| `security_classifications` | security\_id, node\_id, weight, source (user, massive, yahoo), user\_id | Shared + tenant | Weights allow a fund split across nodes (look-through later); user rows override |
| `tags`, `security_tags` | id, user\_id, name; user\_id, security\_id, tag\_id | Tenant | Free-form groupings ("Dividend", "Speculative") |
| `import_batches` | id, user\_id, account\_id, file\_key, kind (`transactions`, `positions`), status (`preview`, `committed`, `undone`), row\_count, duplicate\_count, created\_at | Tenant | Supports preview and undo. A batch holds rows of one account. `duplicate_count` is how many rows of the file were already saved. It has no default, and is 0 for batches from before it existed. Migration 0008; `duplicate_count` in 0017 |
| `import_review_rows` | user\_id, account\_id, txn\_id, reason, line, symbol, qty, price, fees | Tenant | Why an imported transaction of type `other` needs a person, and what its row in the file said ([Rows in review](#rows-in-review)). One per transaction, deleted with it, never edited. Migration 0017 |
| `transactions` | id, user\_id, account\_id, security\_id (null for cash), type, broker\_label, trade\_date, posted\_date, executed\_at, seq, qty, qty\_before, price, amount, fees, accrued\_interest, currency, row\_hash, import\_batch\_id, created\_at | Tenant | `row_hash` unique per account = idempotent re-import ([Row hash](#row-hash)). Signed like the API ([Signs and units](architecture.md#signs-and-units)), and the database checks the signs of buys, sells and redemptions. Types are the API contract's. `broker_label` is the broker's own row type as it came (for Schwab, the Action), never a description, a name or an account number; null for a row without one. It tells tax withheld from a payment in lieu or a correction, which share a type. A `split` has only the change in `qty`; `qty_before` is the broker's own quantity before it, signed like the position, so a rebuild can tell whether our history is complete. It is null when the file doesn't say, and for every other type. Order within a day is executed\_at when the broker gives one, else seq, which is unique per account and day (ADR-0010 section 6). `posted_date` is the bank's posting date, never before the trade date. It helps to order a day whose rows come from two files. Null means not known: for a transaction from before the column existed, or that no file gave. Such a row counts as posted on its trade date. Migration 0008; `broker_label` in 0013, `qty_before` in 0015, `posted_date` in 0017 |
| `lots` | id, user\_id, account\_id, security\_id, open\_txn\_id, open\_date, qty\_open, qty\_remaining, cost\_total, cost\_remaining, currency, basis\_status (`known`, `seeded_from_snapshot`, `unknown`), status (`open`, `closed`), calc\_version, created\_at | Tenant | One per purchase or transfer in, and one per written option (`sell_to_open`). Quantities and costs are negative for a short lot. Both costs may be null only when basis\_status = unknown; such lots show a "basis unknown" flag (FR-05, FR-45). open\_txn\_id and open\_date may be null only when the basis isn't `known`. A closed lot has no quantity or cost left. A transaction opens at most one lot, in its own account, and deleting it deletes the lot, so undoing an import must be followed by a rebuild in the same transaction. A rebuild updates a lot in place, found by its open\_txn\_id, so its id stays the same, and deletes only lots that are gone; closures and flags are made anew. A split changes both quantities of an open lot, and neither its costs nor its open\_date. qty\_open then counts in shares after the split and closures keep the shares of their own sale, so qty\_open − qty\_remaining can differ from the sum of the closures ([ADR-0010](adr/0010-decimal-float-boundary.md) section 5). Anything that changes an account's transactions or lot method first calls `lock_account` (`api/lots/rebuild.py`), so that it can't deadlock with a rebuild. That call also rebuilds rows of older lot rules, before anything else changes (see Audit log), and refuses an account with rows of newer rules than the code has. calc\_version says which version of the rules made the row (ADR-0010 section 8). Migration 0009 |
| `lot_closures` | id, user\_id, account\_id, lot\_id, close\_txn\_id, close\_date, qty, proceeds, cost, premium\_carried, realized\_pnl, currency, term (`short`, `long` or null), basis\_status, calc\_version, created\_at | Tenant | Realized P&L by lot; Specific ID stores the chosen lot. The quantity is signed like its lot. Proceeds are money received and cost is money paid, for long and short lots alike. Realized P&L = proceeds − cost − premium\_carried, the option premium moved into the shares on assignment or exercise ([ADR-0014](adr/0014-short-lots-and-written-options.md)). When the basis is unknown, realized P&L is null and the other amounts may be; otherwise every amount is present. close\_date is when the closure takes effect: the closing transaction's trade date, or the stock trade's date for a paired assignment or exercise. The lot and the closing transaction are in the closure's account. Unique (lot\_id, close\_txn\_id, close\_date): one assignment can pair with stock trades on different dates, and each part closes on its own; those on the same date share one closure. Deleting the lot or the closing transaction deletes the closure, but the lot keeps its old remaining quantity until the rebuild. Migration 0012 |
| `lot_flags` | id, user\_id, account\_id, security\_id, txn\_id, reason (`insufficient_lots`, `unsupported_type`, `unsupported_asset`, `unpaired_event`, `unclear_term`, `needs_review`, `ticker_change`), row\_type, qty\_unmatched, proceeds\_unmatched, currency, calc\_version, created\_at | Tenant | Why a security's lots are incomplete, rebuilt with them. row\_type is the type of the transaction that caused it. An oversell keeps the unmatched quantity and its share of the net proceeds, which are in no closure or P&L (ADR-0010 section 6). For a `buy_to_close` beyond the open short, proceeds\_unmatched is the unmatched share of the money paid, as a negative number. It is null when the amount is unknown, for example when the carried premium is unknown, and never zero for unknown. The other reasons have no amounts. `unsupported_type` and `unsupported_asset`: the engine doesn't handle that type of row, or that kind of security, yet. That includes an option on a stock that has an `other` row in the same account. `unpaired_event` and `unclear_term` are for options and short lots (ADR-0014): an assignment or exercise without its stock trade, and a holding period the rules can't settle, as when an option on an index is closed. `unclear_term` withholds nothing: the closure is saved with an empty term. `needs_review` is for rows to check by hand: a split that has an amount, or whose qty\_before is missing or isn't what our lots add up to, an expiry that has an amount or no quantity, or an option contract that was open when its stock was split or reorganized, or that an open one can have become (txn\_id is then the split or reorganization). If older history is missing, importing it makes the split fit at the next rebuild. security\_id is null only when an unsupported row names no security. An assigned or exercised option can also flag its underlying stock. Unique (txn\_id, security\_id, reason). Deleted with its transaction. Migration 0012 |
| `ticker_changes` | id, user\_id, old\_security\_id, new\_security\_id, first\_day, created\_at | Tenant | A ticker change that the user confirmed: before first\_day, the old security counts as the new one. Unique (user, old, first\_day) and (user, new, first\_day), and the two securities differ. Added and deleted, never edited ([ADR-0015](adr/0015-ticker-changes.md)). Migration 0016 |
| `ticker_change_rows` | user\_id, change\_id, account\_id, txn\_id, created\_at | Tenant | Transactions under the old ticker that the user confirmed to be about another company. Deleted with the change or the transaction. Added and deleted, never edited. Migration 0016 |
| `position_snapshots` | user\_id, account\_id, security\_id, as\_of, qty, market\_value, cost\_basis, currency | Tenant | From positions CSV. Used to reconcile, to seed lots older than the import (ADR-0010 section 6), and as evidence of a short position ([ADR-0014](adr/0014-short-lots-and-written-options.md)) |
| `prices_daily` | security\_id, date, open, high, low, close, adj\_close, volume, currency, source, mark\_quality (last\_trade, close, mid, broker\_mark, stale, missing) | Shared | PK (security\_id, date), partitioned by year. mark\_quality matters for options, which often do not trade on a given day (FR-22) |
| `corporate_actions` | security\_id, type (split, dividend, symbol change, spin-off), ex\_date, ratio, cash\_amount, currency, new\_multiplier | Shared | Drives lot adjustments |
| `valuation_daily` | user\_id, account\_id, security\_id, date, qty, market\_value, cost\_basis, net\_flow, income, currency, mark\_quality | Tenant | Materialized; feeds every chart. Option market value = qty × price × multiplier; mark\_quality is copied from the price used (FR-22, FR-45) |
| `audit_log` | id, user\_id, action, entity, entity\_id, before, after, at | Tenant | What changed, for imports, edits, sign-ins and new lot rules. The app adds entries and reads the user's own, and can't change or delete one. See Audit log. Migration 0014 |

**Added for benchmarks, options, brokers, AI and MCP**

| Table | Key columns | Scope | Notes |
| --- | --- | --- | --- |
| `benchmarks` | id, user\_id (null = system), name, kind (broad, sector, industry, blend), components (security\_id, weight) | Shared + tenant | System rows: SPY, QQQ, IWM, 11 sector SPDRs, industry list |
| `benchmark_map` | user\_id (null = system), taxonomy\_node\_id, benchmark\_id | Shared + tenant | Sector or industry node → its ETF; user can remap |
| `rates_daily` | series (e.g. UST\_3M), date, value, source | Shared | Risk-free rate |
| `option_strategies`, `option_strategy_legs` | id, user\_id, account\_id, underlying\_id, type; user\_id, strategy\_id, lot\_id | Tenant | v1: groups legs into spreads |
| `broker_connections` | id, user\_id, broker, connector\_type (file, api, mcp), server\_url, allowed\_tools, auth\_type, secret\_ref, last\_sync\_at, status | Tenant | Secret lives in the key vault; row holds a reference only |
| `ai_provider_keys` | id, user\_id, provider, base\_url, secret\_ref, key\_last4, verified\_at | Tenant | Ciphertext in the vault; UI shows last 4 characters only |
| `ai_usage` | user\_id, month, requests, tokens\_in, tokens\_out | Tenant | Budgets and the user's usage page |
| `mcp_grants` | id, client\_id, user\_id, scopes, created\_at, last\_used\_at, revoked\_at | Tenant | OAuth grants for AI clients; user can revoke |
| `entitlements` | user\_id, plan, limits, renews\_at | Tenant | Checked by the API on every limited call |

**Added after the panel review**

| Table | Key columns | Scope | Notes |
| --- | --- | --- | --- |
| `trades` | id, user\_id, account\_id, underlying\_id, strategy, opened\_at, closed\_at, status, max\_loss, currency | Tenant | MVP model: one trade groups the legs of a spread or a stock position |
| `trade_legs` | user\_id, trade\_id, lot\_id, role (open, close, adjust) | Tenant | Links lots to trades |
| `trade_rolls` | id, user\_id, from\_trade\_id, to\_trade\_id, rolled\_at | Tenant | Roll chain: close and reopen on the same underlying |
| `reconciliations` | id, user\_id, account\_id, statement\_date, broker\_value, our\_value, broker\_cost, our\_cost, currency, status, differences | Tenant | Drives the Reconciliation page; each difference carries a reason code |
| `desk_scan_links` | user\_id, trade\_id, desk\_scan\_id | Tenant | v1: links a trade to the Desk scan that suggested it |
| `etf_holdings` | etf\_id, holding\_id, weight, as\_of, source | Shared | v1: look-through for the most-held ETFs |
| row\_overrides | user\_id, account\_id, row\_hash, field, value, note, created\_at | Tenant | FR-52: user fixes re-applied on every re-import |
| data\_health\_issues | id, user\_id, kind (stale price, missing mark, unclassified, failed sync), entity, detected\_at, resolved\_at | Tenant | FR-45: feeds the data-health page and the review's attention items |
| market\_calendar | date, market, is\_open, close\_time | Shared | FR-46: sync jobs and return calculations skip closed days |
| allocation\_targets | id, user\_id, scope (all, account group), dimension (asset class, sector, industry, security), node\_id, target\_pct, min\_pct, max\_pct, effective\_from, effective\_to | Tenant | FR-67: versioned; any field may be null (ceiling-only targets) |
| `security_identifiers` | id, security\_id, user\_id (null = public), id\_type, value, exchange, broker, valid\_from, valid\_to, source (`broker_file`, `user`, `openfigi`, `market_data`), verified, created\_at | Shared + tenant | FR-56, FR-47. Public rows: TICKER, FIGI, OCC. Tenant rows: CUSIP, ISIN, SEDOL and broker IDs from the user's own files. See Security identifiers. Migration 0007 |

### Keys

| Table | Primary key | Composite foreign keys (with user\_id) |
| --- | --- | --- |
| `account_group_members` | (group\_id, account\_id) | → account\_groups, → accounts |
| `security_tags` | (user\_id, security\_id, tag\_id) | → tags |
| `lot_closures` | id | → lots, → transactions (close\_txn\_id), both with account\_id |
| `lot_flags` | id | → transactions (txn\_id, with account\_id) |
| `ticker_change_rows` | (user\_id, change\_id, txn\_id) | → ticker\_changes, → transactions (txn\_id, with account\_id) |
| `import_review_rows` | (user\_id, txn\_id) | → transactions (txn\_id, with account\_id) |
| `option_strategy_legs` | (strategy\_id, lot\_id) | → option\_strategies, → lots |
| `trade_legs` | (trade\_id, lot\_id, role) | → trades, → lots |
| `trade_rolls` | id | → trades (from and to) |
| `desk_scan_links` | (trade\_id, desk\_scan\_id) | → trades |
| `position_snapshots` | (account\_id, security\_id, as\_of) | → accounts |
| `valuation_daily` | (account\_id, security\_id, date) | → accounts |
| `ai_usage` | (user\_id, month) | |
| `mcp_grants` | id; unique (client\_id, user\_id) | |
| `benchmark_map` | unique (user\_id, taxonomy\_node\_id), nulls not distinct | |

`currencies` is keyed by `code`. Every other table has `id` as its primary key. Parent tenant tables (accounts, account\_groups, tags, transactions, lots, ticker\_changes, trades, option\_strategies) also have `UNIQUE (id, user_id)` as the target of these foreign keys.

### Row hash

`transactions.row_hash` tells whether a row of a bank's file is already saved (#51, `api/importers/row_hash.py`). It is the SHA-256 of a JSON text with, in this order: the version of the rule, the reader (`schwab`), the values of the line, the currency, and which one it is among equal lines of the file, counted from the oldest. The hash of a split is made from the hashes of its two lines, so it is still recognised when a later file's lines can't be paired.

- **Values of a line:** posted date, trade date, the broker's action, symbol, quantity, price, fees and amount, as the file has them after the column mapping.
- **How they are written:** numbers without `$`, commas and extra zeros, and without the signs that we add. Empty fees are 0. Text without extra spaces, and the action with A to Z in lower case. A number that can't be read stays as written.
- **Left out:** our type and signs, the description, the line number, kept columns, the account and the security.
- **Never changed.** After the first saved import, another rule would make every saved row look new. A new rule needs a new version, and the import then compares both.
- A row without a readable date, or with the wrong number of columns, has no hash and can't be saved.
- The preview counts missing saved rows across the file's posted dates, including rows that stop the import because of an invalid or missing amount. Known purchases, sales and payments require an amount even if the action differs in case or spacing.

### Rows in review

A row of a bank's file that the importer can't read is saved as a transaction of type `other`, so that its security gets a flag and no lots. `import_review_rows` says why (#50).

- **`reason`** is one of the reader's reasons (`api/importers/rows.py`). A row with the wrong number of columns can't be saved, because it stops the file.
- **`symbol`** is a US ticker (also of a class, a warrant or a preferred share) or an option contract as Schwab writes it. The database refuses anything else, such as a CUSIP, an ISIN or a sentence. The name of an assigned or exercised option is needed later, if its shares come with another import.
- **`qty`, `price` and `fees`** are the file's numbers without the signs of the API, in the transaction's currency. They are numeric columns, so other text can't get in.
- A cell that doesn't fit stays null, and `line` points the user to it in their own file.
- **The description is never saved.** The table has no column for free text.
- **The action** is the transaction's `broker_label`, only if it is one that the app knows. Any other word could be private, also one that the user matched, so it stays null (#297).
- **A ticker that `security_for_ticker` can't settle** puts all its rows of the file in review (`unclear_ticker`).

**Saving an import (`api/importers/save.py`, #297).** One transaction holds the batch, the new rows, the rows in review, the lots and the audit entry. The tickers are looked up before it, in a transaction of their own. Nothing is written if the file has a line that can't be saved, if a question is open, if the account would have more than 5,000 transactions, or if all rows are already saved. The file isn't kept, so `file_key` is `not_kept`.

### Bonds

A bond follows the same formula as everything else, dollars = quantity × price × multiplier:

| Field | Stored as | Example |
| --- | --- | --- |
| Quantity | Face value in dollars, not the number of bonds | 10,000 |
| Price | Clean price (without accrued interest) as a fraction of face value; screens show it as quoted, 98.50 | 0.985 |
| Multiplier | Always 1, checked by the database | 1 |

So the example is worth 10,000 × 0.985 × 1 = $9,850.

- **Accrued interest is its own money field,** never part of the price or the lot cost: `transactions.accrued_interest`, part of `amount` and with the same sign ([ADR-0013](adr/0013-bond-transactions.md)).
- **A coupon is an `interest` transaction linked to the bond.** Maturity and calls are `redemption` transactions, which close the lots.
- **One tested function converts broker quotes.** A percent-of-par price is divided by 100 there and nowhere else, because a missed conversion is a 100x error. At eight decimals the rounding is at most half a cent per $1 million of face value.
- **The importer checks every bond trade** against the cash amount, allowing for accrued interest and fees. A row that doesn't match waits for review and is never corrected silently.
- **Until bonds are fully supported, the importer holds bond rows for review** and marks the account incomplete (FR-45). Full support needs sample files from Schwab, IBKR and Fidelity that show each broker's units.

How accrued interest enters valuation and returns is still open (ADR-0013). Inflation-linked and mortgage-backed bonds don't fit this formula, because their principal changes.

### Roles and row-level security

Two roles, set up by `api/db/roles.py` and never by a migration ([ADR-0011](adr/0011-database-access-and-migrations.md)). `fwh_owner` owns the tables and runs migrations. `fwh_app` is what the API and workers use. It has no superuser, `BYPASSRLS`, `CREATEROLE`, `CREATEDB` or `REPLICATION` attribute, belongs to no role and owns nothing. Every table with `user_id` (and `users`, on `id`) has row-level security enabled and forced, with one `tenant_isolation` policy on `NULLIF(current_setting('app.user_id', true), '')::uuid`. So a transaction that hasn't set the user sees no tenant rows. A Shared + tenant table adds two policies: `shared_read` lets everyone read the public rows, and `shared_write` lets only `fwh_owner` write them.

**Requests.** An API handler that reads or writes tenant data takes `TenantConnection` from `api/db/request.py`: one transaction per request, scoped to the signed-in user. It commits before the response is sent, so a failed commit is never reported as a success, and any error rolls it back. A handler that expects a statement to fail wraps it in `conn.begin_nested()`; catching the error without that fails the request, because PostgreSQL has already discarded its writes. So does calling `conn.rollback()` or `conn.commit()`: the dependency ends the transaction. A request that waits 10 seconds for a free connection gets a 503, connecting gives up after 5 seconds, a statement after 15 and a wait for a lock after 3. A connection whose network has gone is dropped after about 15 seconds. Someone who isn't signed in gets a 401 before it waits for a connection.

**IDs and functions (ADR-0012, migration 0003).** Every `id` defaults to `public.uuidv7()`: time-ordered UUIDv7, and the application may still supply one. No function in schema `public` is executable by PUBLIC. A global default-privilege revoke covers every new function `fwh_owner` creates, and each function grants `fwh_app` only what it needs. `fwh_app` has `EXECUTE` on `uuidv7()`, because column defaults run with the inserting role's privileges. Every function in `public` has `search_path = pg_catalog, pg_temp`, so a caller's temporary type can't replace a built-in one, and neither role can create temporary objects (migration 0010).

**Sign-in resolver (ADR-0012, migration 0004).** `public.auth_resolve_user(issuer, subject, email)` returns the `users.id` for a verified identity and creates the user on first sign-in. It is one of three `SECURITY DEFINER` functions; the others are `security_for_ticker` and `security_for_option`. It works under forced row-level security through `auth_resolver_*` policies that apply only to `fwh_owner`. `fwh_app` has only `SELECT` and `UPDATE (settings)` on `users`, and `SELECT` on `user_identities`. The resolver trusts its arguments, so the API must validate the token and check the allowlist first, and it must call the resolver in a `READ COMMITTED` transaction. An ordinary view reads its tables as `fwh_owner`, so one over these two tables would show every user's rows.

**Advisory locks.** Every user of advisory locks takes its own class ID, the first argument of `pg_advisory_xact_lock(class, key)`, and lists it here:

| Class ID | Used by | Key |
| --- | --- | --- |
| 1 | `auth_resolve_user` | hash of (issuer, subject) |
| 2 | `security_for_ticker` | hash of the ticker |
| 3 | `api/lots/rebuild.py` and `ticker_changes.py` | hash of the user id. Every rebuild shares it. Whoever changes the user's ticker changes takes it alone, before any other lock |
| 4 | `security_for_option` | hash of the OCC symbol |

The guard test (`api/tests/db/test_guard.py`, ADR-0009 rule 12) fails if a table outside the Shared list lacks `user_id`, if a tenant table lacks forced row-level security, or if any column is `real`, `double precision` or `money`. It also fails if an `id` doesn't default to `uuidv7()`, if PUBLIC can execute a function in `public`, or if a function doesn't set `search_path` to `pg_catalog, pg_temp`. Finally, it fails on any unexpected policy or `SECURITY DEFINER` function, and on any unexpected grant to `fwh_app` or PUBLIC on a relation, column or function in `public`, or on the schema itself. It doesn't read default privileges, types or database-level grants. By default it expects one `tenant_isolation` policy and full DML for `fwh_app` on each tenant table. Tables in `SHARED_TENANT` also have `shared_read` and `shared_write`, and only they may have a null `user_id`. Everything else is listed in `EXTRA_POLICIES`, `SECURITY_DEFINERS`, `GRANTS` (tables, views and columns) or `OTHER_GRANTS` (functions and the schema). The Shared list in the test is currently `alembic_version`, `currencies` and `securities`. Market data tables join it as they're created, with their `fwh_app` grant in `GRANTS`.

Benchmarks read `prices_daily.adj_close` so every comparison is total return.

**Grouping engine.** A view is defined by a grouping path: an ordered list of dimensions, e.g. `[asset_class, sector, industry, security, lot]` or `[account, sector, security]`. Dimensions = account, account group, any taxonomy scheme level, tag, asset type, holding term. The API aggregates `valuation_daily` along the path, splitting by classification weight, and returns a tree. Drill-down = asking for one node's children; the same tree powers the sunburst, the treemap, the table and the allocation-history chart.

### Audit log

`audit_log` (migration 0014) is written only through `record` in `api/audit.py`, in the same transaction as the change it describes. Both are saved, or neither is.

**Rights.** `fwh_app` can read a user's own entries and add to them. It has no right to change or delete one, and it can't set `id` or `at`, so app code can't backdate an entry. `fwh_owner` and the superuser still can: the log protects against bugs in the app, not against someone with their passwords.

**What an entry holds.** `entity` is the kind of thing, as its table's name in the singular, and `entity_id` is which one. `before` is null when it didn't exist yet, and `after` when it no longer does.

| Event | action / entity | before | after | Written by |
| --- | --- | --- | --- | --- |
| Import saved | `import_committed` / `import_batch` | null | status, account id, kind, row count | #50 |
| Import undone | `import_undone` / `import_batch` | status, account id, row count | status | #51 |
| Ticker change confirmed or undone | `created` or `deleted` / `ticker_change` | null, or both security ids and first day | both security ids and first day, or null | #285 |
| Edit | `created`, `edited` or `deleted` / the table | the changed fields | the changed fields | each edit feature |
| Realized P&L changed by new lot rules | `realized_pnl_recalculated` / `account` | the old closure | the new closure | #202 |
| Sign-in | `sign_in` / `user` | null | provider, whether MFA was reported | #48 |

A closure is its opening and closing transaction ids, closing date, security id, realized P&L, currency and calc\_version. An unknown P&L is a null inside `before` or `after`, never zero.

**Rules for every entry**

- **Money is text,** at the scale of its column (`"500.000000"`), next to its `currency`. The writer passes a `Decimal`. `record` refuses a float, NaN and infinity. A whole number is only for counts and versions, from 0 to 9,999,999.
- **Never in an entry:** tokens, keys, email addresses, account numbers, file names, broker descriptions, `broker_label`, or account names, broker names (`accounts.broker`) and notes. When such a field is edited, the entry only names it, in a `text_changed` list. `record` refuses any text that isn't a short code: letters, underscores and at most 3 digits, up to 40 characters. This catches mistakes, not everything: a one-word account name, a masked account number such as `x123` or a key made only of letters still passes. Whoever adds an action must keep them out.
- **Size.** `before` and `after` are JSON objects of at most 4,096 bytes each. A larger one fails the whole transaction.
- **Order.** `at` is when the entry was written, not when its transaction began, so a change that waited for another is logged after it.
- **A new action** goes in the list in `api/audit.py` and in the table above. The database checks only the format ([ADR-0009](adr/0009-schema-conventions.md) rule 7).
- **What it describes can be deleted.** `entity_id` has no foreign key, so deleting an account keeps its entries. A cascading key would let the app delete entries that way.
- **A user with entries can't be deleted** until account deletion is specified. It should delete the entries too, because they are that person's data.

**Realized P&L changed by new lot rules** (#202, `api/lots/rebuild.py`). A rebuild that replaces rows of an older `calc_version` logs one entry per closure whose stored P&L differs, by any amount.

- Closures are matched by opening transaction, closing transaction and closing date. One that appears or disappears is logged too, even at zero. Its other side is null, so the entry also has `other_calc_version`, the version of that side.
- Not logged: another quantity, cost or term with the same P&L, open lots, and flags.
- The log never mixes in the user's own changes, because `lock_account` rebuilds and logs old rows before an import or undo changes a transaction.
- Older code never replaces rows of newer rules: `lock_account` and `rebuild_lots` raise `NewerRulesError` and change nothing.

### Security identifiers

**A security is identified by CUSIP and ISIN where known, not by ticker alone; when neither is known, the security still works by ticker. CUSIP and ISIN are stored per user, in tenant rows of `security_identifiers`, never on the shared `securities` row (licensing, decided 2026-11-27; see ADR-0009).** Tickers get reused and renamed; CUSIP and ISIN follow the instrument.

| Field | Format | Rule |
| --- | --- | --- |
| CUSIP | 9 characters | Tenant row in `security_identifiers`; validated with the CUSIP mod-10 check digit before saving |
| ISIN | 12 characters | Tenant row in `security_identifiers`; validated with the ISIN check digit. For US and Canadian securities ISIN = country code + CUSIP + check digit, so either one fills in the other |
| `figi` | 12 characters | Composite and share-class FIGI, resolved through OpenFIGI |
| `ticker` | Text + exchange | Current symbol; history kept in `security_identifiers` |
| Identifier status | complete / partial / ticker\_only | Not stored on `securities`, because CUSIP and ISIN are private to each user: worked out per user from the `security_identifiers` rows they can see (#56). Drives a low-priority data-health item, "add CUSIP or ISIN", with a manual entry field |

**History table.** `security_identifiers` (id, security\_id, user\_id, id\_type, value, exchange, broker, valid\_from, valid\_to, source, verified). `user_id` is null for public identifiers (TICKER, FIGI, OCC) and set for identifiers taken from a user's files (CUSIP, ISIN, SEDOL, IBKR\_CONID, BROKER\_SYMBOL); a check ties the type to the scope. Two partial exclusion constraints (btree\_gist), one for public rows and one per user, stop two open rows with the same id\_type, value, exchange and broker from overlapping in time; a null exchange or broker is coalesced so it still collides. Only a TICKER or BROKER\_SYMBOL may have an exchange; on any other type it would let one identifier name two securities. A BROKER\_SYMBOL must say which `broker` it came from, and no other type may: two brokers can use the same symbol for different securities. `broker` is a lower-case code such as `schwab` or `ibkr`, not the free-text name in `accounts.broker`, so the importer maps one to the other. The overlap check compares text exactly, so `exchange` is an upper-case code, and every value is upper case except a TICKER or BROKER\_SYMBOL, which may use lower case. valid\_to is the first day the identifier no longer applies, and a null date is open. The app can't write public rows, so the importer adds a security through `security_for_ticker` or `security_for_option` (below). id\_type covers TICKER, CUSIP, ISIN, FIGI, SEDOL, OCC (option symbol), IBKR\_CONID and BROKER\_SYMBOL. A ticker change closes the old row and opens a new one on the same security, so lots and price history stay continuous (FR-47).

**Matching on import, in order:** ISIN → CUSIP → broker-native ID (e.g. IBKR conid) → FIGI → OCC symbol for options → ticker + exchange valid on the trade date → manual review queue. The importer never guesses: an unmatched row waits for the user rather than attaching to a similar-looking ticker.

**Adding a security on import (ADR-0012, migration 0011).** `public.security_for_ticker(ticker, exchange, asset_type, trade_date)` returns the stock, ETF or fund with that ticker, or creates it. Null means that the row needs a person.

- **What a file may add:** the ticker, the exchange if known, and the type. The name starts as the ticker, and nothing says which user added the row. The identifier has source `broker_file` and isn't verified. The `securities` row of an existing security is never changed.
- **What matches:** the security with that ticker and exchange on the trade date. If either side has no exchange, the only security with that ticker on that date matches. The first exchange a file then names is added as another TICKER row, so a later file with a different one needs a person. It must agree with the security's own exchange and with every one recorded for the ticker over the dates of the row it matches. An index never matches.
- **What needs a person:** a different exchange, several matches, a ticker known only for other dates, an index, or text that isn't a US ticker (`AAPL`, `ABCpA`, `BRK.B`). The importer must turn a broker's spelling, such as `BRK/B`, into this form first, and its exchange name into one of the ISO 10383 codes `XNAS`, `XNYS`, `XASE`, `ARCX`, `BATS`, `IEXG` or `OTCM`. Any other exchange needs a person. It must be the exchange that lists the security, never the venue where the trade was executed; if a file doesn't say which one it gives, the importer passes none.
- **How to call it:** in a short transaction of its own, before the import saves its rows. The lock on a ticker lasts until commit, so two long imports could otherwise block each other. Undoing an import leaves the security in place, because other users may rely on it.
- **When exchanges disagree,** one file may simply be wrong, and the function can't tell which. It picks review over a wrong match. Once a person confirms the security, the importer calls again without the exchange, which finds it.
  Until market data corrects the exchange, that review step applies to every user of the ticker, because the row is shared.
- **Known limit: a second company with the same ticker.** The function never creates a second security for a ticker it knows, on any exchange or date, and calling it without the exchange would return the first one. The review queue needs its own way to add a security that a person confirms is different (#56).
- **Known limit: the type.** The first file to name a ticker decides its type, and a later file's type is ignored. The importer can compare it with `securities.asset_type` and flag a difference. Classification from market data corrects it (#57).
- **Known limit: reused tickers.** A file shows that a ticker was valid on one day, not since when, so the new row has no dates. If another company used the ticker years earlier, its trades match the same security until someone dates the rows and moves those trades (#58). The rows stay unverified, which marks where to look.
- **Not covered:** bonds (ADR-0013).

**Adding an option contract on import (ADR-0012, migration 0018).** `public.security_for_option(root, expiry, strike, option_right, trade_date)` returns the contract, or creates it. Null means that the row needs a person. Nothing calls it yet: the importer can't read option rows.

- **What a file may add:** only the terms. `root` is the symbol that the option trades under, such as `ABC`, `BRK.B` or `SPXW`. The function makes the name (`ABC 2025-06-20 52.5 C`) and the OCC symbol, and sets the multiplier to 100. The identifier has source `broker_file` and isn't verified. An existing security is never changed.
- **The OCC symbol is the key,** because SPX and SPXW can have the same expiry, strike and right, and are two contracts.
- **The underlying** is the only stock, ETF, fund or index with the ticker `root` on the trade date. The function never creates it: the importer calls `security_for_ticker` first, each in a short transaction of its own. It must pass our form of a class share, `BRK.B`, also if the file has the option symbol `BRKB`. Otherwise that makes a wrong stock, which keeps the OCC symbol, and everyone's row for that contract needs a person.
- **What needs a person:** a `root` with a digit, an unknown or unclear underlying, a strike that isn't above 0 and below 100,000 with at most 3 decimals, and an OCC symbol that belongs to another underlying, multiplier, expiry or date.
- **Limits that are only for a new contract:** the trade date is at most tomorrow. The expiry is at most 10 days before it and 4 years after it (15 on an index). It isn't a Sunday, or a Saturday from 2018 on. A very late expiry row still finds its contract.
- **Indexes** come only from a migration, with a TICKER row for each symbol in this list. So no import can add `SPXW` as a stock. They are SPX (SPX, SPXO, SPXW, and SPXPM until May 2017), XSP, NDX (NDX, NDXP), XND, RUT (RUT, RUTW), MRUT, DJX (DJX, DJXW), OEX (OEX, XEO) and VIX (VIX, VIXW).
- **Contracts that the exchange adjusted** usually have a digit in their symbol, but not always, and the function can't see that. So the option reader must check that price × quantity × 100, with the fees, gives the row's amount. If not, the row needs a person. An adjusted contract can get a security of its own later.
- **Must be solved before option rows are read: a wrong "it's a stock".** The preview will ask a user whether an unknown ticker is a stock or an ETF. The list is shared, so one wrong answer about an index that isn't listed above gives everyone's options on it a wrong tax term, without a flag. The plan for option rows must say how this is prevented or corrected (#292).

**Sources.** First, whatever the broker file carries (CUSIP, ISIN, conid). Then OpenFIGI, which maps ISIN, CUSIP and tickers to FIGIs; it is free, with a limit of 5 requests a minute without an API key and 20 with one ([OpenFIGI docs](https://www.openfigi.com/api/documentation)). Lookups run in a background job and are cached. Options usually have no CUSIP in broker files; the OCC symbol is their primary key and CUSIP stays a placeholder.

**Licensing.** CUSIP data is licensed: CUSIP Global Services states that use outside clearing and settlement requires a CGS license and a usage-based fee ([FINRA disclaimer](https://www.finra.org/filing-reporting/trace/sample-files-usage-disclaimer)), and CGS also assigns all US ISINs ([Wikipedia](https://EN.wikipedia.com/wiki/CUSIP)). Storing identifiers that arrive in a user's own broker files, scoped to that user, is fine for the personal phase. An organization that deploys finWorkHorse under its own CGS license may later want one shared table of CUSIPs and ISINs; that is a Later item and needs its own ADR. Before the commercial launch, confirm with CGS; it reportedly waives the fee below 500 identifiers a year but still requires a license ([WatersTechnology](https://www.waterstechnology.com/node/7952504)). Never load or redistribute a vendor CUSIP master without one.

**API and MCP.** Every endpoint and MCP tool that takes a security accepts a ticker, a CUSIP or an ISIN (`/securities/lookup?cusip=…`), and returns all known identifiers.
