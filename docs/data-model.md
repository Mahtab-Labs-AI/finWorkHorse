# Data model

> Moved from the planning doc on 2026-11-21. This file is now the source of truth; change it in the same PR as the code.

## Data model

Transactions are the source of truth; lots, positions and daily valuations are derived from them and can be rebuilt at any time.

| Table | Key columns | Scope | Notes |
| --- | --- | --- | --- |
| `users` | id, email, settings (theme, mode, base currency, risk-free override) | Tenant |  |
| `accounts` | id, user\_id, name, broker, type (taxable, IRA, Roth, 401k/PCRA, HSA), lot\_method, currency | Tenant | lot\_method drives the lot engine |
| `account_groups`, `account_group_members` | id, user\_id, name; group\_id, account\_id | Tenant | e.g. "Retirement" = IRA + 401(k) |
| `securities` | id, ticker, cusip (nullable), isin (nullable), figi, name, asset\_type (stock, ETF, fund, option, bond, cash, crypto), exchange, currency, sic\_code | Shared | One row per instrument, kept across ticker changes; CUSIP and ISIN are placeholders until known (see Security identifiers); options add underlying, strike, expiry, right |
| `taxonomy_schemes` | id, user\_id (null = system), name | Shared + tenant | System: Asset class, Sector/Industry, Region. Users add their own |
| `taxonomy_nodes` | id, scheme\_id, parent\_id, name, path (ltree), level | Shared + tenant | Any depth: Equity → US → Large cap |
| `security_classifications` | security\_id, node\_id, weight, source (user, massive, yahoo), user\_id | Shared + tenant | Weights allow a fund split across nodes (look-through later); user rows override |
| `tags`, `security_tags` | id, user\_id, name; security\_id, tag\_id | Tenant | Free-form groupings ("Dividend", "Speculative") |
| `import_batches` | id, user\_id, account\_id, file\_key, kind, status, row\_count | Tenant | Supports preview and undo |
| `transactions` | id, user\_id, account\_id, security\_id, type, trade\_date, qty, price, amount, fees, row\_hash, import\_batch\_id | Tenant | `row_hash` unique per account = idempotent re-import |
| `lots` | id, user\_id, account\_id, security\_id, open\_txn\_id, open\_date, qty\_open, qty\_remaining, cost\_total, status | Tenant | One per buy (or transfer in) |
| `lot_closures` | id, lot\_id, close\_txn\_id, qty, proceeds, cost, realized\_pnl, term | Tenant | Realized P&L by lot; Specific ID stores the chosen lot |
| `position_snapshots` | user\_id, account\_id, security\_id, as\_of, qty, market\_value, cost\_basis | Tenant | From positions CSV; used only to reconcile |
| `prices_daily` | security\_id, date, open, high, low, close, adj\_close, volume, source | Shared | PK (security\_id, date), partitioned by year |
| `corporate_actions` | security\_id, type (split, dividend, symbol change, spin-off), ex\_date, ratio, cash\_amount | Shared | Drives lot adjustments |
| `valuation_daily` | user\_id, account\_id, security\_id, date, qty, market\_value, cost\_basis, net\_flow, income | Tenant | Materialized; feeds every chart |
| `audit_log` | id, user\_id, entity, action, before, after, at | Tenant | Every import, edit, override |

**Added for benchmarks, options, brokers, AI and MCP**

| Table | Key columns | Scope | Notes |
| --- | --- | --- | --- |
| `benchmarks` | id, user\_id (null = system), name, kind (broad, sector, industry, blend), components (security\_id, weight) | Shared + tenant | System rows: SPY, QQQ, IWM, 11 sector SPDRs, industry list |
| `benchmark_map` | taxonomy\_node\_id, benchmark\_id | Shared + tenant | Sector or industry node → its ETF; user can remap |
| `rates_daily` | series (e.g. UST\_3M), date, value, source | Shared | Risk-free rate |
| `option_strategies`, `option_strategy_legs` | id, user\_id, account\_id, underlying\_id, type; strategy\_id, lot\_id | Tenant | v1: groups legs into spreads |
| `broker_connections` | id, user\_id, broker, connector\_type (file, api, mcp), server\_url, allowed\_tools, auth\_type, secret\_ref, last\_sync\_at, status | Tenant | Secret lives in the key vault; row holds a reference only |
| `ai_provider_keys` | id, user\_id, provider, base\_url, secret\_ref, key\_last4, verified\_at | Tenant | Ciphertext in the vault; UI shows last 4 characters only |
| `ai_usage` | user\_id, month, requests, tokens\_in, tokens\_out | Tenant | Budgets and the user's usage page |
| `mcp_grants` | client\_id, user\_id, scopes, created\_at, last\_used\_at, revoked\_at | Tenant | OAuth grants for AI clients; user can revoke |
| `entitlements` | user\_id, plan, limits, renews\_at | Tenant | Checked by the API on every limited call |

**Added after the panel review**

| Table | Key columns | Scope | Notes |
| --- | --- | --- | --- |
| `trades` | id, user\_id, account\_id, underlying\_id, strategy, opened\_at, closed\_at, status, max\_loss | Tenant | MVP model: one trade groups the legs of a spread or a stock position |
| `trade_legs` | trade\_id, lot\_id, role (open, close, adjust) | Tenant | Links lots to trades |
| `trade_rolls` | from\_trade\_id, to\_trade\_id, rolled\_at | Tenant | Roll chain: close and reopen on the same underlying |
| `reconciliations` | id, user\_id, account\_id, statement\_date, broker\_value, our\_value, broker\_cost, our\_cost, status, differences | Tenant | Drives the Reconciliation page; each difference carries a reason code |
| `desk_scan_links` | trade\_id, desk\_scan\_id | Tenant | v1: links a trade to the Desk scan that suggested it |
| `etf_holdings` | etf\_id, holding\_id, weight, as\_of, source | Shared | v1: look-through for the most-held ETFs |
| row\_overrides | user\_id, account\_id, row\_hash, field, value, note, created\_at | Tenant | FR-52: user fixes re-applied on every re-import |
| data\_health\_issues | id, user\_id, kind (stale price, missing mark, unclassified, failed sync), entity, detected\_at, resolved\_at | Tenant | FR-45: feeds the data-health page and the review's attention items |
| market\_calendar | date, market, is\_open, close\_time | Shared | FR-46: sync jobs and return calculations skip closed days |
| allocation\_targets | id, user\_id, scope (all, account group), dimension (asset class, sector, industry, security), node\_id, target\_pct, min\_pct, max\_pct, effective\_from, effective\_to | Tenant | FR-67: versioned; any field may be null (ceiling-only targets) |

Benchmarks read `prices_daily.adj_close` so every comparison is total return.

**Grouping engine.** A view is defined by a grouping path: an ordered list of dimensions, e.g. `[asset_class, sector, industry, security, lot]` or `[account, sector, security]`. Dimensions = account, account group, any taxonomy scheme level, tag, asset type, holding term. The API aggregates `valuation_daily` along the path, splitting by classification weight, and returns a tree. Drill-down = asking for one node's children; the same tree powers the sunburst, the treemap, the table and the allocation-history chart.

### Security identifiers

**A security is identified by CUSIP and ISIN where known, not by ticker alone; when neither is known, the fields stay as empty placeholders and the security still works by ticker.** Tickers get reused and renamed; CUSIP and ISIN follow the instrument.

| Field | Format | Rule |
| --- | --- | --- |
| `cusip` | 9 characters | Nullable; validated with the CUSIP mod-10 check digit before saving |
| `isin` | 12 characters | Nullable; validated with the ISIN check digit. For US and Canadian securities ISIN = country code + CUSIP + check digit, so either one fills in the other |
| `figi` | 12 characters | Composite and share-class FIGI, resolved through OpenFIGI |
| `ticker` | Text + exchange | Current symbol; history kept in `security_identifiers` |
| `identifier_status` | complete / partial / ticker\_only | Drives a low-priority data-health item, "add CUSIP or ISIN", with a manual entry field |

**History table.** `security_identifiers` (security\_id, id\_type, value, exchange, valid\_from, valid\_to, source, verified). id\_type covers TICKER, CUSIP, ISIN, FIGI, SEDOL, OCC (option symbol), IBKR\_CONID and BROKER\_SYMBOL. A ticker change closes the old row and opens a new one on the same security, so lots and price history stay continuous (FR-47).

**Matching on import, in order:** ISIN → CUSIP → broker-native ID (e.g. IBKR conid) → FIGI → OCC symbol for options → ticker + exchange valid on the trade date → manual review queue. The importer never guesses: an unmatched row waits for the user rather than attaching to a similar-looking ticker.

**Sources.** First, whatever the broker file carries (CUSIP, ISIN, conid). Then OpenFIGI, which maps ISIN, CUSIP and tickers to FIGIs; it is free, with a limit of 5 requests a minute without an API key and 20 with one ([OpenFIGI docs](https://www.openfigi.com/api/documentation)). Lookups run in a background job and are cached. Options usually have no CUSIP in broker files; the OCC symbol is their primary key and CUSIP stays a placeholder.

**Licensing.** CUSIP data is licensed: CUSIP Global Services states that use outside clearing and settlement requires a CGS license and a usage-based fee ([FINRA disclaimer](https://www.finra.org/filing-reporting/trace/sample-files-usage-disclaimer)), and CGS also assigns all US ISINs ([Wikipedia](https://EN.wikipedia.com/wiki/CUSIP)). Storing identifiers that arrive in a user's own broker files is fine for the personal phase. Before the commercial launch, confirm with CGS; it reportedly waives the fee below 500 identifiers a year but still requires a license ([WatersTechnology](https://www.waterstechnology.com/node/7952504)). Never load or redistribute a vendor CUSIP master without one.

**API and MCP.** Every endpoint and MCP tool that takes a security accepts a ticker, a CUSIP or an ISIN (`/securities/lookup?cusip=…`), and returns all known identifiers.
