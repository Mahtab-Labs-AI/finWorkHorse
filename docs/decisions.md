# Risks and decisions

> Moved from the planning doc on 2026-11-21. This file is now the source of truth; change it in the same PR as the code.

## Risks and open questions

**Biggest risk: data licensing for a multi-user product.** Market data you are allowed to use yourself is not always data you may show to other users.

| Risk | Impact | Mitigation |
| --- | --- | --- |
| Massive Starter is listed for individual use | Serving many users may breach terms | Fine for the personal phase; confirm the right tier with Massive before charging anyone |
| Yahoo data via `yfinance` is unofficial and not licensed for commercial use | Fallback could break or be disallowed | Acceptable in the personal phase; replace with a licensed second source (e.g. EODHD, Finnhub) before a commercial launch |
| Broker CSV formats differ and change | Import failures, wrong lots | Template per broker, mapping wizard, golden-file tests, clear error rows |
| Transferred-in positions lack original cost basis | Wrong returns and lots | Seed opening lots from the positions CSV cost basis; flag "basis unknown" |
| SIC codes map poorly to sectors for some companies | Misleading sector views | User override, Yahoo cross-check, "Unclassified" bucket shown prominently |
| Our returns differ from the broker's | Users distrust the app | Show the method on hover (TWR vs MWR vs simple); reconciliation report |
| Complex corporate actions (spin-offs, mergers) | Broken lots | Manual adjustment tool in MVP; automated in v1 |
| Storing financial data for many users | Breach exposure, compliance load | Encryption, RLS, MFA, audit log; plan SOC 2 if commercial |
| Copying AGPL code from Ghostfolio or Wealthfolio | Forces open-sourcing our code | Borrow concepts only; record this in an ADR |
| Analytics read as advice | Regulatory exposure | "Not investment advice" notice; no buy/sell recommendations |
| A BYOK key or broker token leaks | User's model or brokerage account misused | Vault + KMS envelope encryption, never logged, last 4 characters shown only, rotate and delete, read-only broker scopes |
| AI answer states a wrong number | User acts on a false figure | Numbers only from tool results, each linked to its chart; eval tests compare AI answers with API values |
| Prompt injection through CSV text or MCP inputs | Assistant misreports or exposes data | Imported text passed as data; read-only tools; per-user scoping inside every tool |
| Option events (assignment, exercise, expiry) parsed wrong | Wrong stock lots and P&L | Broker-specific parsers; golden files with real option histories from all three brokers |
| CUSIP data is licensed by CUSIP Global Services | License fees or a takedown demand once the hosted service shows CUSIPs to other users | Store only user-provided identifiers per tenant; no vendor CUSIP master; CGS license check is a gate before commercial launch |
| Broker MCP tool outputs change shape | Daily sync breaks or imports wrong data | Schema validation, pinned version, nightly paper-account contract test, Flex fallback |
| Connector calls a broker order tool | Unintended order instruction | Read-only allowlist in code; order tools blocked and tested; audit log of every call |
| IBKR terms may not cover third-party apps on its MCP endpoint | Connection disabled for hosted users | Confirm with IBKR before the hosted launch; Flex Web Service as fallback |

## Decisions

Answers to the open questions, Nov 21, 2026.

| Topic | Decision | Effect on the plan |
| --- | --- | --- |
| Brokers | Schwab now; Fidelity and IBKR next | CSV templates for all three in MVP. Schwab Trader API and IBKR Flex Web Service sync in v1. Fidelity has no public retail API: CSV now, SnapTrade later |
| Audience | Personal first, maybe commercial later | Massive Starter + Yahoo fallback are fine for the personal phase. A data-licensing review is a gate before any paid launch |
| Options | In scope | Option positions and lots in MVP; strategy grouping (spreads, covered calls) and Greeks in v1 |
| Currency | USD only for MVP | No FX tables yet; currency column kept on every money field |
| Benchmarks | SPY, QQQ, IWM, the 11 S&P sector ETFs, industry ETFs, risk-free rate | Benchmark library in MVP; each holding auto-compared to its sector and industry ETF |
| Pricing | Free tier + paid features | See Pricing and packaging |
| MCP | Provide an MCP connection | Read-only MCP server so Claude and other AI clients can query the portfolio |
| AI | Bring your own key (BYOK) | In-app assistant runs on the user's own model API key; available on every tier |
| Scope (panel review) | Narrow the MVP to the weekly review for multi-broker options investors | 14-week MVP; BYOK assistant, strategy scorecard and attribution move to v1; four-week founder dogfood before outside invites |
| Success review | Add 13 features drawn from Ghostfolio and Wealthfolio user issues | FR-43 to FR-55; MVP about 15 weeks; multi-currency stays deferred to v2 |
| Identifiers | Track CUSIP and ISIN in addition to ticker; placeholders when unknown | FR-56 in MVP; identifier history table; OpenFIGI resolver; CGS licensing check before commercial launch |
| Allocation targets | Keep target / min / max / current, but make the history of actual vs band the main view, by asset class, sector and industry | FR-67 in v1; versioned targets; rebalance advice stays out |
| IBKR connection | Pull positions, balances and trades through IBKR's official MCP server instead of file import; Flex for history | FR-71, MVP Should or first v1 item; read-only allowlist; confirm IBKR terms |
| Identifier scope (Nov 27) | CUSIP and ISIN are stored per user, never on the shared securities table, to avoid CUSIP licensing violations | `security_identifiers` tenant rows (ADR-0009); a shared licensed table for organization deployments is a Later item |
| Numeric precision (Nov 28) | Keep `NUMERIC(20,6)` money and `NUMERIC(20,8)` prices and quantities; add `NUMERIC(24,12)` FX rates; `NUMERIC(19,8)` rejected. Store half-even; display and broker matching half-up to each currency's minor unit | ADR-0010 (accepted after panel review: default-deny float zones, `Ratio` wrapper type, `calc_version` rebuilds); `currencies` table with ISO 4217 minor units; FX tables still v2 |
| Sign-in (Nov 28) | User-managed sign-in providers for self-service deployments (Google first, others by config), Auth0 for company deployments, behind one OIDC layer; invite-only allowlist in the MVP | ADR-0007: `user_identities` table in #37; MFA required on Auth0, recorded on self-service providers; our own MCP authorization server for self-service deployments in E10 |
| Navigation (Dec 24) | The eight areas in `docs/ux.md` are the UX baseline: Overview, Holdings, Allocation, Performance, Risk, Transactions, Imports, Settings | Built in #42; Reconciliation and Options become pages inside an existing area later. Settles only the navigation item in #17 |
