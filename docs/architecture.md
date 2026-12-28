# Architecture

> Moved from the planning doc on 2026-11-21. This file is now the source of truth; change it in the same PR as the code.

## System architecture

A single FastAPI service backs the React app; heavy work (imports, price backfills, analytics recompute) runs in background workers so the UI never waits on Massive.

```mermaid
flowchart TB
  subgraph Client
    WEB[React SPA<br/>TypeScript + Vite + ECharts]
    AIC[AI clients<br/>Claude, ChatGPT, IDEs]
  end
  subgraph API["FastAPI service"]
    REST[REST API<br/>OpenAPI]
    MCP[MCP server<br/>Streamable HTTP + OAuth]
    TOOLS[Portfolio tool layer<br/>read-only]
    AN[analytics/ package<br/>lots, returns, risk]
  end
  subgraph Workers["ARQ workers on Redis"]
    IMP[Imports]
    PX[Price sync<br/>Massive, Yahoo fallback]
    VAL[Valuation recompute]
    BRK[Broker sync<br/>IBKR MCP + Flex]
  end
  DB[(PostgreSQL 16<br/>row-level security)]
  WEB --> REST
  AIC --> MCP
  REST --> TOOLS
  MCP --> TOOLS
  TOOLS --> AN
  TOOLS --> DB
  IMP --> DB
  PX --> DB
  VAL --> DB
  BRK --> DB
```

Requests flow top-down; workers write prices and recomputed valuations into the same PostgreSQL database the API reads.

| Layer | Choice | Why |
| --- | --- | --- |
| Frontend | React 18 + TypeScript + Vite, TanStack Query/Table, Tailwind + shadcn/ui | Typed, fast, large ecosystem; tables with grouping and expandable rows |
| Charts | Apache ECharts | Sunburst, treemap, scatter, histogram, stacked area, dark theme built in |
| API | FastAPI + Pydantic v2 + SQLAlchemy 2 + Alembic | Python keeps analytics and API in one language; OpenAPI generated |
| Analytics | pandas, NumPy, quantstats-lumi, scipy, arch, pyxirr | Proven finance libraries; avoids re-implementing metrics |
| Jobs | ARQ on Redis (Celery if job volume grows) | Async, light, fits FastAPI |
| Database | PostgreSQL 16 (managed: RDS, Neon or Supabase); prices partitioned by year | Daily prices for thousands of tickers over years stay in the tens of millions of rows — plain Postgres handles it. TimescaleDB is optional (not available on RDS) |
| Auth | One OIDC layer: user-managed sign-in providers (Google first) for self-service deployments, Auth0 for company deployments ([ADR-0007](adr/0007-sign-in-and-identity-provider.md)) | No passwords stored; MFA policy and SSO for companies |
| Hosting | Containers on AWS ECS Fargate (or Fly.io / Render early on); SPA on S3 + CloudFront | Scale API and workers separately |
| Ops | GitHub Actions, Terraform, Sentry, OpenTelemetry | CI/CD, infrastructure as code, error and trace visibility |

**Multi-tenancy.** Shared schema; every tenant table has `user_id`; the API sets `app.user_id` per request and PostgreSQL row-level security policies filter rows. Market data tables (securities, prices, corporate actions) are shared and read-only to tenants.

**Performance.** Daily valuations per account and asset are materialized in `valuation_daily` after each import or price sync, so charts read pre-computed rows. Group-level series are aggregated on request and cached in Redis keyed by (user, grouping, range).

## Market data strategy

**Massive (formerly Polygon) is the primary source; every price is fetched once and stored, so the app never depends on live calls to render.** Polygon rebranded as Massive on Oct 30, 2025; `api.polygon.io` keeps working and `api.massive.com` is the new base ([CB Insights](https://www.cbinsights.com/investor/polygonio)).

| Need | Massive endpoint | Fallback |
| --- | --- | --- |
| Daily OHLC history | `GET /v2/aggs/ticker/{ticker}/range/1/day/{from}/{to}` | Yahoo (`yfinance`) |
| Daily close for all tickers on one date | `GET /v2/aggs/grouped/locale/us/market/stocks/{date}` | Per-ticker calls |
| Name, type, SIC code, market cap | `GET /v3/reference/tickers/{ticker}` ([docs](https://massive.com/docs/rest/stocks/tickers/ticker-overview.md)) | Yahoo `info` |
| Splits, dividends | `/v3/reference/splits`, `/v3/reference/dividends` | Yahoo actions |
| Options, indices, FX, crypto | Massive per-asset APIs | Manual |

**Plan limits drive the sync design** ([Massive pricing](https://massive.com/stocks)):

| Plan | Price | Calls | History |
| --- | --- | --- | --- |
| Stocks Basic | $0/mo | 5 / minute | 2 years, end of day |
| Stocks Starter | $29/mo | Unlimited | 5 years, 15-min delayed |
| Stocks Business | Contact sales | Unlimited | All history; Starter is listed as individual use, so serving other users likely needs this tier (confirm with Massive) |

Sync rules:

1. **Backfill** a new ticker once, oldest-first, from its first lot date.
2. **Nightly job** (after 6 pm ET) pulls one grouped-daily call for the whole US market and upserts closes for every ticker any user holds — one call, regardless of user count.
3. **Rate limiter** (token bucket per provider) + retry with backoff; on Massive failure or missing ticker, fall back to Yahoo and tag the row `source = 'yahoo'`.
4. Prices are shared across tenants (market data is not user data); positions and lots are per tenant.

**Classification.** Massive returns an SEC SIC code, not GICS sector/industry. Resolution order:

1. User override (always wins).
2. Our mapping table SIC → sector → industry (SEC SIC list into the 11 GICS-style sectors).
3. Yahoo `sector` / `industry` fields.
4. "Unclassified" bucket, shown prominently so the user can fix it.

ETFs and mutual funds get an asset class (e.g. equity, fixed income, commodity) from the ticker type plus user override. **Look-through** (splitting an ETF into its sector weights) needs a fund-holdings provider and is v2.

### Benchmarks and risk-free rate

Benchmarks are ordinary securities in the shared price table, synced nightly like holdings.

| Set | Tickers | Used for |
| --- | --- | --- |
| Broad market | SPY (S&P 500), QQQ (Nasdaq-100), IWM (Russell 2000) | Portfolio and account comparison; beta and alpha |
| S&P sectors (Select Sector SPDRs) | XLC, XLY, XLP, XLE, XLF, XLV, XLI, XLB, XLRE, XLK, XLU | Each holding and sector group vs its sector ETF |
| Industries (starter list, user-editable) | e.g. SMH semiconductors, IGV software, XBI biotech, KRE regional banks, ITA aerospace & defense, ITB homebuilders, XOP oil & gas E&P, XRT retail, IYT transports | Each holding vs its industry ETF; mapped from the industry node |
| Custom blend (v1) | Any weighted mix, e.g. 60% SPY / 40% AGG | Policy benchmark for the whole portfolio |

**Peer comparison.** Every asset row shows "vs sector" and "vs industry" excess return for the selected range, using the mapping from the classification tree. A group (e.g. Technology) compares to its sector ETF by default.

**Risk-free rate.** 3-month US Treasury yield, daily. Source: Massive's Treasury yields data (listed in its MCP server's coverage, [mcp\_massive](https://mcpservers.org/vi/servers/polygon-io/mcp_polygon)); fallback: FRED series DGS3MO. Converted to a daily rate for Sharpe and Sortino; users can override with a fixed rate.

### Options data

- **Contracts.** Stored as securities with OCC symbol, underlying, expiry, strike, call/put, multiplier (100). Massive options data comes from OPRA and includes Greeks, IV and open interest ([Massive options](https://massive.com/options)).
- **Plan.** Options data is a separate Massive subscription from Stocks; price to confirm on Massive's pricing page.
- **Lots.** Buy-to-open and sell-to-open create lots (short lots carry negative quantity). Closes, expirations (close at 0), assignments and exercises close the option lot. An assignment or exercise that delivers shares also opens or closes a stock lot, and the option's premium moves into the shares' cost or proceeds ([ADR-0014](adr/0014-short-lots-and-written-options.md)).
- **Grouping.** An option rolls up under its underlying's sector and industry; an "Options" asset class is also available. Exposure views show notional and (v1) delta-adjusted exposure.
- **Strategies (v1).** Legs opened together on one underlying are grouped as a strategy (vertical, iron condor, covered call); P&L reported per strategy and per leg.

### Broker connections

| Broker | MVP | Automated sync | Notes |
| --- | --- | --- | --- |
| Schwab | Transactions + positions CSV templates | v1: Schwab Trader API (OAuth 2.0; accounts, positions, transactions) ([Schwab developer](https://github.com/api-evangelist/charles-schwab)) | Needs a registered Schwab individual developer app |
| IBKR | Activity Flex Query CSV template | IBKR's MCP server for daily positions, balances and new trades (FR-71), plus Flex Web Service for history — token + query ID, two calls (SendRequest, GetStatement), XML back ([IBKR docs](https://www.interactivebrokers.com/campus/ibkr-api-page/flex-web-service)) | Flex query includes trades, open positions, cash flows, corporate actions |
| Fidelity | Positions and history CSV templates | v2: aggregator (SnapTrade) | Fidelity exports account history as CSV from the History page ([Fidelity FAQ](https://www.fidelity.com/customer-service/faqs-exporting-account-information)); no public retail API |

Broker tokens are stored like AI keys: encrypted per user, never returned to the browser.

## AI and MCP integration

**Both features share one set of portfolio tools: outside AI clients reach them through the MCP server, and the in-app assistant reaches them through the user's own model key.** The tools only read computed results; they never run free-form SQL.

```mermaid
flowchart LR
  EXT[Outside AI client] -->|OAuth token, portfolio:read| MCPS[Our MCP server]
  USER[User in the app] --> ASSIST[In-app assistant<br/>user's own model key]
  MCPS --> TL[Shared portfolio tools<br/>read computed results only]
  ASSIST --> TL
  TL --> DB[(PostgreSQL)]
```

A tool is written once and exposed to both paths.

### MCP server

- **Transport and auth.** Remote server over Streamable HTTP. Under the MCP authorization spec, HTTP servers must publish OAuth 2.0 Protected Resource Metadata (RFC 9728) so clients can find the authorization server ([MCP spec 2025-11-25](https://modelcontextprotocol.io/specification/2025-11-25/basic/authorization)). The tokens are issued for our MCP server: by Auth0 on company deployments, and by our own OAuth 2.1 server, which signs people in through the configured providers, on self-service deployments (ADR-0007). A stdio build runs locally for the personal phase.
- **Scopes.** `portfolio:read` in MVP. Write scopes (`imports:write`) only later, behind explicit consent.
- **Tools (read-only):** `get_portfolio_summary`, `get_holdings_tree(group_path, node)`, `get_allocation_history(group_path, from, to)`, `get_performance(nodes, from, to, benchmark)`, `get_risk_metrics(node, from, to)`, `get_return_distribution(node)`, `list_lots(security)`, `list_transactions(filters)`, `compare_to_benchmarks(node)`, `list_options_positions(underlying)`.
- **Resources:** account list and classification tree, so a client can learn the portfolio's shape before calling tools.
- **Prompts:** "Monthly review", "Concentration check", "Options expiring this month".
- **Pairs with Massive's MCP server.** Massive publishes an MIT-licensed, experimental MCP server for market data ([mcp\_massive](https://github.com/massive-com/mcp_massive)). A user can connect both: ours for their portfolio, Massive's for market context.

### BYOK AI assistant (v1, after the MCP server)

- **Providers.** Anthropic, OpenAI, Google, and any OpenAI-compatible endpoint (local models via Ollama). The user pastes a key; we test it with one cheap call and store it.
- **Key handling.** Envelope-encrypted with a KMS key per environment; decrypted only inside the AI gateway for the request; never logged or returned to the browser; user can rotate or delete at any time.
- **Features.** "Explain my portfolio" summary; chat Q&A answered through the tool layer; insight cards (concentration, drift since last month, largest drawdowns, options near expiry); CSV column-mapping helper for unknown broker files; sector and industry suggestions for unclassified tickers (user confirms).
- **Guardrails.** Every number in an answer comes from a tool result and links to the chart it came from; CSV text fields are passed as data, never as instructions; per-user monthly token budget; a "not investment advice" line on every AI answer.

### Broker connections over MCP (our app as an MCP client)

**Our app can connect to a broker's MCP server the way Claude does: the user signs in once, and a background job pulls positions, balances and new trades every day, with no file uploads.** IBKR comes first. Its hosted MCP endpoint uses Streamable HTTP and OAuth ([mcpservers.org](https://mcpservers.org/remote-mcp-servers/ibkr)), and IBKR says clients can connect their account to any MCP-compatible application ([FX News Group](https://fxnewsgroup.com/forex-news/retail-forex/interactive-brokers-enables-traders-to-connect-their-accounts-to-any-mcp-compatible-ai-application/)).

What IBKR's read tools return, per their tool definitions, and what still needs Flex:

| Data we need | IBKR MCP | IBKR Flex | Plan |
| --- | --- | --- | --- |
| Open positions with cost basis, P&L | Yes | Yes | MCP, daily |
| Cash by currency; net liquidation, margin, buying power | Yes | Yes | MCP, daily |
| Trades (ID, symbol, side, size, price, commission, time) | Today through year-to-date and the last four completed quarters | Full history | MCP for new trades |
| Trades older than about five quarters | No | Yes | Flex once at setup |
| Dividends, interest, fees, deposits, withdrawals | Not in the trade tool | Yes | Flex, weekly |
| Corporate actions, option exercise and assignment detail | Not listed | Yes | Flex, weekly |
| Broker-reported performance (TWR or MWR series) | Yes | Partly | MCP, as a reconciliation check against our own TWR |

**Sync design**

1. **Connect:** OAuth sign-in to IBKR's MCP server, plus a Flex token and query ID for history.
2. **Backfill once** from Flex: full trades, cash events, corporate actions.
3. **Daily after the close:** MCP positions, balances, account summary and the last 7 days of trades; dedupe by IBKR trade ID.
4. **Reconcile automatically:** compare the MCP position snapshot with our lots; differences go to the Reconciliation page with no upload.
5. **Weekly:** a Flex pull for dividends, fees and corporate actions.

**Safety.** IBKR's server also offers order-instruction tools ([mcpservers.org](https://mcpservers.org/de/servers/adwiteeymauriya/ibkr-portfolio-builder-mcp)). Our connector calls only an allowlist of read tools, enforced in code and tests, never just configuration. Tokens live in the key vault; every tool call is logged; the user can disconnect at any time.

**Robustness.** MCP tool outputs are written for AI assistants and can change without notice. Every response is checked against a schema, the connector pins a known version, a nightly contract test runs against a paper account, and the sync falls back to Flex if the shape changes.

**One interface for every broker.** File import, broker API and MCP connectors all implement the same calls (positions, trades, cash events), so another broker's MCP server can be added when it appears. Schwab stays on the Trader API and CSV; Fidelity on CSV.

**To confirm:** that IBKR's terms allow a third-party portfolio app, not only an AI assistant, to use the MCP endpoint, and whether a hosted multi-user service needs IBKR approval. Flex remains the fallback either way.

## API design

REST under `/api/v1`, JSON, OpenAPI-generated TypeScript client. Every analytics call takes the same filter block: `accounts` or `account_group`, `from`, `to`, `group_path`, `node` (drill-down position), `benchmark`. `accounts` and `group_path` take several values by repeating the parameter (`accounts=A&accounts=B`). An unknown, contradictory or wrongly repeated filter returns 422, so a typo never shows the whole portfolio under one account's label. The published contract is `api/schemas/`; until an endpoint is built, its route returns 501. Every endpoint except the three that sign someone in answers 401 to someone who isn't signed in, whatever the filters say.

| Method | Path | Purpose |
| --- | --- | --- |
| GET / POST / PATCH | `/accounts`, `/account-groups` | Manage accounts and groups, set lot method |
| POST | `/imports` | Upload CSV (multipart) → returns batch id + column-mapping guess |
| POST | `/imports/{id}/mapping` | Confirm mapping; returns preview (new, duplicate, error rows) |
| POST | `/imports/{id}/commit`, `/imports/{id}/undo` | Apply or roll back a batch |
| GET | `/transactions`, `/lots`, `/lots/{id}/closures` | Paged lists with filters (`cursor`, `limit`); lots are as of the end of the period, even if sold since |
| GET | `/holdings/tree` | Grouping tree for one level: value, weight, cost, $ and % return per node |
| GET | `/allocation/history` | Weight and $ per node for a date range, by `interval` (daily, weekly, monthly) |
| GET | `/performance/series` | TWR index, $ value, net contributions and drawdown for `node`, or for up to 8 `nodes` to compare (FR-11); not both |
| GET | `/performance/summary` | TWR, XIRR, $ return split (unrealized, realized, income, account costs) |
| GET | `/risk/metrics` | Volatility, Sharpe, Sortino, drawdown, beta, VaR, skew, kurtosis (+ rolling) |
| GET | `/risk/distribution` | Histogram bins, normal fit, lognormal fit, Q-Q points |
| GET | `/risk/scatter` | Risk vs return per node, with weight |
| GET | `/risk/volatility-model` | EWMA / GARCH forecast vs realized (v1) |
| GET / PUT | `/securities/{id}/classification` | Read or override sector, industry, asset class |
| POST | `/admin/market-data/sync` | Trigger a backfill (admin) |

**Added endpoints**

| Method | Path | Purpose |
| --- | --- | --- |
| GET / PUT | `/benchmarks`, `/benchmark-map` | List benchmarks; remap a sector or industry to an ETF |
| GET | `/options/positions`, `/options/strategies` | Option positions by underlying; strategies (v1) |
| POST / DELETE | `/broker-connections` | Connect or disconnect Schwab API / IBKR Flex (v1) |
| POST / DELETE | `/ai/keys` | Add, verify, rotate or delete a BYOK key |
| POST | `/ai/chat` | Assistant turn; streams the answer with tool-call citations |
| GET | `/ai/insights` | Insight cards for the current scope |
| GET / DELETE | `/mcp/grants` | List and revoke AI clients connected over MCP |
| GET | `/auth/providers` | Names of the configured sign-in providers; works signed out |
| GET | `/auth/{provider}/sign-in`, `/auth/{provider}/callback` | Browser navigation, not in the OpenAPI contract: go to the provider, and come back with a session |
| GET | `/auth/session` | The sign-in provider, its reported methods, the CSRF token and when the session ends; 401 when signed out |
| POST | `/auth/sign-out` | End this browser's session |
| — | `/mcp` | MCP Streamable HTTP endpoint; `/.well-known/oauth-protected-resource` for discovery |

Responses carry `as_of` (last price date) and `data_sources` so the UI can show where every number came from. Long-running work returns `202` + a job id; the UI polls `/jobs/{id}` or listens on a server-sent-events stream.

### Changed bank files

Banks rename, move, add and remove columns, and change the words for kinds of rows. The user then says once which column is which and what a new word means (#50, [plan](plans/50-column-mapping.md)). `api/importers/mapping.py` puts the rows in the layout that the bank's code knows, and that code runs unchanged. A file in the known layout and wording needs no mapping.

- **A mapping can** say which column holds each field. A known column name always means its own field.
- **A new word can be matched** to the known word that it replaces ("Bought" is "Buy"), with all of that word's rules, or to one of our types, if the bank's code can check such a row. For Schwab: buy, sell, dividend, interest, fee, return of capital, deposit and withdrawal. A word belongs to the bank and not to one layout, so it also works when the columns are the known ones. A known word always keeps its meaning, whatever its case, spaces and punctuation, so "SELL TO OPEN" can't become a sell. Nor can a new word that names a short position, such as "Sell Short". Interest without a symbol goes to review when it is negative, because a charge is a fee. A word that isn't matched, or that may hold personal details, stays in review. `broker_label` keeps the word as it came, and `hash_label` has the known word, so that `row_hash` (#51) recognises rows that were imported before.
- **Only code can** read a separate trade date (Schwab gives both dates in one column, so such a file is stopped), pair a split's two rows, order the rows, decide signs, types and which columns are needed, and read dates and numbers.
- **Nothing is guessed.** A suggestion does nothing until the user confirms it, a missing column stops the import, and a mapping is only used for exactly the layout it was made for. Columns that aren't matched are ignored.
- **A new column can be kept as text** under a label that the user chooses. It comes with each transaction to be shown, and no calculation uses it. Its values may only be dates, amounts, numbers of up to six digits, or words with at most two digits, so that numbers of accounts, people and securities stay out. Names such as Account, Remarks or CUSIP are refused. No rule recognises every name of a person.
- **A wrong match is caught** by more than quantity × price, which stays the same when quantity and price are swapped, and for a sell also when fees and amount are. After a number column was renamed, prices, fees and amounts must have the bank's "$" and quantities must not, and enough trades must pass. If no trade has a known word, the app asks for the new words first. In every mapped file, a trade must match to the cent, because one cent off could be a fee in another column, and a sell with fees above its amount goes to review.
- **Some columns change the result even when they aren't used,** so they are always checked: ignored, kept as text, matched to Description, or in the file twice. The whole file is stopped if an Account column has more than one value, a Currency column has a value that isn't clearly USD (such as "USD", "US$" or "US Dollar"; "$" alone isn't clear), or a Status column has a value that isn't a known word for a completed trade or payment. A Settlement Status may also be Pending, Unsettled or Open, because the trade itself is done. An Account Type may be any mix of Cash, Margin and Short, which one account can have together. Any other type, such as Individual, must be the only one in the column. Blanks are fine, and rows of the wrong length don't count. Other common names, such as Acct, Sub Account, Currency Code and Trade Status, are on a list in code. Upper and lower case count as the same value. An account's name or number can't be matched to Description.
- **Not caught,** so the preview has to show them:
  - A date with another meaning, such as the settlement date.
  - A new word with the wrong type, when the row fits both, such as a deposit called interest.
  - An account, currency or status column with a name that isn't on the list in code.
  - Two accounts of the same type, when no other column tells them apart.
  - A new fee column that the user ignores or keeps as text, when Amount is before fees. The trade matches to the cent and the fee is lost. Example: a sell of 5 × $20.00 with Amount $100.00 and an ignored "Reg Fee" of $0.01.
- **Column names can hold personal details,** so errors and logs name our field, never the file's column. They never show a word either.

### Logs

**The first rule is never to log a secret.** As a second layer, `api/log_redaction.py` replaces secrets with `[redacted]` in the finished text of every log line, tracebacks and uvicorn's own lines included. It starts before the settings are read.

- **By exact value:** every environment variable whose name ends in `SECRET`, `PASSWORD`, `TOKEN`, `KEY` or `KEYS`, and the password in every `*_URL`. Also percent-encoded, escaped in JSON or a Python string, or split over several lines.
- **By shape or name:** `Bearer` and `Basic` credentials, ID tokens, AI keys, passwords in URLs, our cookies and CSRF header, email addresses, and values named like a secret in a query string, a form, JSON or a Python object, such as `code`, `state` or `access_token`. `code`, `state` and `nonce` are also ordinary words, so `code=400` with nothing around it stays.
- **PostgreSQL's `DETAIL:` and `CONTEXT:`,** which can quote a saved value.
- **Weak passwords.** One with fewer than 8 characters, or only lower-case letters and fewer than 16, isn't hidden by its value: `postgres` would blank out ordinary words. It is still hidden in a URL.
- **Long lines.** A visitor chooses the address in the access line, and it is written on the event loop, so a slow pattern would hold everyone up. Every pattern takes linear time, and a new one needs a case in `test_a_long_line_is_quick`. As a safety net, a line over 10,000 characters is cut to about its first 9,000, with a note. Who sent a request and how it ended stay.
- **When a line can't be shown,** such as a log call with wrong arguments, the log names only the place and the kind of error. A line that can't be written, for example to a full disk, is lost without a message.

**Not covered:** a secret with no known value, shape or name; a token of a known shape that is split over two lines; the part of an email address before a `/`; `print` and Python warnings, which don't use the log; a log handler added after the start, such as SQLAlchemy's `echo=True`; and the logs of other programs, such as PostgreSQL or a proxy.

### Sign-in sessions

The API keeps each session in Redis, and the browser holds only a random ID in an `HttpOnly`, `Secure`, `SameSite=Lax` cookie ([ADR-0007](adr/0007-sign-in-and-identity-provider.md)). The email allowlist applies to every provider.

- **Signing in.** `/auth/{provider}/sign-in` keeps a one-time `state`, nonce and PKCE verifier in Redis for 10 minutes, under a cookie of its own, and redirects to the provider. The callback refuses an answer that this browser didn't ask for before it sends anything to the provider. Then it exchanges the code, checks the ID token and the allowlist, and only then calls `auth_resolve_user`. The new session replaces the browser's old one in one Redis transaction.
- **Which account.** Google is asked to show its account choice every time (`prompt=select_account`), or it may go on with the account that is signed in there. The app recognises Google by its fixed issuer address, not by the provider's configured name. Other providers don't get this setting until their documentation confirms that they support it.
- **After signing in** the API always returns to the start page, so no link or request carries a return address that could lead to another site. The web app then opens the page the person wanted (`web/src/auth/wantedPage.ts`). Pressing a sign-in button saves the page and date range in `sessionStorage`, for this tab only. The app deletes them the next time it finds a session, and uses them only if they are one of our own areas and presets.
- **A failed sign-in** goes to `/sign-in?error=` with `try_again`, `cancelled`, `not_allowed`, `mfa_required` or `unavailable`, and never with the provider's text. A session that was there stays, unless the new one had already started when its answer was lost. The web app only looks the code up (`web/src/auth/signInFailure.ts`), and never shows it.
- **In the web app,** `web/src/auth/SessionGate.tsx` asks `GET /auth/session` before the router starts, so no page and no request for data exists while nobody is signed in. A 401 shows the sign-in page in place, and the address stays. Any other failure says that the app can't be reached.
- **Signing out in the web app** hides the app first, then sends `POST /auth/sign-out`, and reloads the page once the API has confirmed it. The reload empties the page's memory, so no data and no cache of the old session is left. A page that the browser kept in memory and shows again with Back reloads too.
- **When a session ends in the web app** (`web/src/auth/useSessionEnd.ts`), the app is removed from the page first. Then the page reloads, or waits for the person.
  - **The time is over:** the page counts `idle_seconds` from when the last successful request was sent, and `seconds_left` from when it asked for the session. Then it hides everything and offers Continue, and asks nothing until someone presses it. It looks at the clock every second and when the tab is shown again. After the computer wakes up with the tab on screen, the old picture can stay for about a second, because the browser doesn't tell the page.
  - **A request gets a 401, or a 403 to a change:** the page asks once who is signed in. Nobody or another session: it reloads. The same session: the page shows its own error. No answer: "finWorkHorse can't be reached".
  - **A tab is shown again:** the page asks the same, but stays if there is no answer.
  - **Someone signs in or out in another tab:** the tabs tell each other on a `BroadcastChannel` (`web/src/auth/otherTabs.ts`). A message is one of three fixed words and holds nothing about the person or the session.
    - `changed`, after a confirmed sign-out: the others end at once.
    - `maybe`, at every start of the app, because a sign-in may have ended there, and after a sign-out that wasn't confirmed: the others ask who is signed in. If there is no answer, they stay, and ask again at the next answer with data.
    - `soon`, when a sign-out isn't confirmed or its page is closed first: the others ask after 2 and after 12 seconds, because the API may still be busy with it. The tab itself does the same if it is reloaded meanwhile.
    - No tab sends a message because of a message: when the app restarts itself, it marks that in the history entry and tells nobody.
    - Without the channel, a tab finds out when it is shown or used.
  - **An answer for another session:** all tabs share the cookie, so after another person signs in, an old tab's next request gets that person's data. `web/src/api/client.ts` compares each answer's `X-Session-Mark` (below) with the session that the page started with, before anything reads the answer.
    - Another mark: the page gets only a fixed error, and everything is hidden at once. The app restarts if `GET /auth/session` confirms another session. If not, it says that the app can't be reached, so a cache with old answers can't cause one restart after another.
    - No mark, for example from a proxy while the API is down: the page gets only a fixed error, and asks who is signed in. Without an answer it stays, except after a 401, and asks again at the next answer with data.
    - No mark on the session itself, from an API older than #279: the app doesn't open. So a deploy updates the API first, or both together.
    - The figures from before can stay until the tab hears of the change or is used. They belong to the person who opened it.
- **Rules for pages with data.** Asking the API keeps a session alive for another hour, so a page never asks by itself: no polling, and no retry after a 401. Use the shared client in `web/src/api/client.ts`, which refuses answers for another session. A lint rule stops `fetch` and similar elsewhere. It can't see a link or an image that points to the API: download files through the client too. Never save answers to browser storage. A cache such as TanStack Query's stays in memory, where the reload empties it.
- **Logs** hold no code, `state`, token, email or subject. The API cuts the query string from uvicorn's access log for `/api/v1/auth/`; a proxy in front of it must do the same. The redaction below is a second layer.

- **Expiry.** A session ends after 1 hour without a request, and always after 12 hours. Signing out ends it at once. It also ends when the API restarts with other providers, another allowlist, another `AUTH_REQUIRE_MFA` or another client secret. `GET /auth/session` gives both limits: `idle_seconds` is always 3600, and `seconds_left` counts down the 12 hours, which nothing extends. The session ends after the smaller of the two.
- **Signing out after the settings changed.** The API refuses such a session but keeps it in Redis, because during a deploy it can belong to a newer server. Signing out is the one request that still accepts it, with the session's own CSRF token, and deletes it. Otherwise it would work again if the settings changed back. Two cases aren't covered, and there the session stays until it expires, at most an hour later: every provider was turned off, or another version of the app stored the session with other fields.
- **Caching.** Every answer under `/api/v1` has `Cache-Control: no-store`, also a refusal or a crash, so no portfolio data stays in a browser's cache after a sign-out. `api/no_store.py` adds it for the whole app, so a new route needs nothing.
- **Naming the session.** Every answer under `/api/v1` to a request with a session cookie has the header `X-Session-Mark`, also a refusal, a crash or an outage of Redis. It is calculated from that cookie with a one-way function and isn't stored, so it always names the session that the answer is for. It isn't secret: the API accepts it for nothing, and it can't be turned back into the cookie. It says nothing about whether the session is still valid. `api/no_store.py` adds it next to `no-store`, and `test_every_route.py` and `test_session_mark.py` check every route. Like `no-store`, it isn't in `openapi.json`. The demo server sends a fixed one.
- **CSRF.** Any request other than GET, HEAD or OPTIONS needs the token from `GET /auth/session` in the `X-CSRF-Token` header, or it gets a 403. The web client (`web/src/api/client.ts`) keeps the token in a variable only and adds it to these requests.
- **Redis down.** Requests get a 503, not a 401, so the web app doesn't treat an outage as a sign-out. `/health` says only that the process is up, and still answers while requests wait for Redis.
- **New routes.** A route on the `/api/v1` router in `api/main.py` is protected by default. The routes under `/api/v1/auth` are not, because some must work while signed out: each one that needs a session asks for it. `api/tests/test_every_route.py` calls every route the app has, and fails if one answers without a sign-in and isn't on its short public list, or changes data without the CSRF token.

### Signs and units

These apply to API responses. Money, prices, quantities and ratios are JSON strings (ADR-0010 section 4 rule 7). Stored transactions, lots and closures have the same signs. The lot engine doesn't: it takes positive quantities and a side, and `api/lots/stored.py` is the only code that converts between the two (#196).

| Value | Rule |
| --- | --- |
| Quantity | Shares, contracts for options (never times 100), or face value in dollars for bonds. Negative for a short lot. On a transaction, positive adds to the position and negative removes from it |
| Price | Per share, also for an option premium, and per dollar of face value for a bond ([Bonds](data-model.md#bonds)). Dollars = quantity × price × multiplier |
| Lot cost and market value | Negative for a short lot, like its quantity |
| Unrealized P&L | Market value − remaining cost, for long and short lots. The % return divides by the absolute remaining cost. It is null with a flag when the remaining cost is zero, for a long or short lot, and for a short lot whose fees were more than the premium or sale price ([ADR-0014](adr/0014-short-lots-and-written-options.md)) |
| Transaction `amount` | Effect on cash, net of fees: a purchase is negative, a sale positive, and zero when no cash moves |
| Transaction `fees` | A positive cost, already inside `amount` |
| Ratio | Signed fraction: `0.05` is 5% |
| Weight | Share of net market value; negative for a short position, so other weights can be above 1 |
| Missing value | Null with a flag or a count, never zero (FR-45) |

Example: two SPY puts sold to open at 3.00, without fees, give a transaction with quantity −2 and amount +600, and a lot with quantity −2 and cost −600. At a price of 2.00 the lot's market value is −400, so unrealized P&L is −400 − (−600) = +200, a return of 200 / 600 = 33.3%.

**Stored transactions use the same signs** (decided in #38, migration 0008). The lot engine's golden fixtures differ: they keep `qty` and `amount` positive for `buy` and `sell`, and the type gives the direction (`fixtures/lots/fifo/README.md`). The code that loads stored transactions into the engine converts them (#185).
