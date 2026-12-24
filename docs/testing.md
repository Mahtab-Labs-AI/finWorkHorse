# Testing strategy

> Moved from the planning doc on 2026-11-21. This file is now the source of truth; change it in the same PR as the code.

## Testing strategy

**Financial correctness is the highest-risk area, so it gets golden-file tests against hand-computed and broker-reported numbers before any UI test.**

| Layer | What is tested | Tools | Gate |
| --- | --- | --- | --- |
| Unit: lot engine | FIFO, LIFO, HIFO, Spec ID, Avg cost; partial sells; splits and reverse splits; transfers between accounts | pytest, Hypothesis (property tests: total qty and total cost are conserved) | 100% branch coverage of `analytics/lots` |
| Unit: returns | TWR and XIRR vs worked examples (spreadsheet-verified); zero-flow case where TWR = simple return | pytest | Exact to 1e-8 |
| Unit: risk | Sharpe, Sortino, drawdown, VaR vs QuantStats on the same series; normal/lognormal fit parameters | pytest | Within 1e-6 |
| Golden files | Real (anonymized) broker CSVs → expected lots, realized P&L, year-end value from statements | pytest + fixtures | Cost basis exact; value within 0.1% |
| Import | Each broker template, malformed rows, duplicate re-import, undo | pytest | No duplicates after re-import |
| Market data | Massive and Yahoo clients against recorded responses; rate limiter; fallback when Massive returns 404 or 429 | pytest + VCR.py | Fallback exercised in CI |
| API contract | Every endpoint vs OpenAPI schema; tenant isolation (user A can never read user B) | Schemathesis, pytest | Isolation test blocks release |
| Frontend unit | Chart data transforms, drill-down state, theme switch | Vitest, React Testing Library |  |
| End to end | Upload CSV → dashboard → drill to lot → change range → switch theme | Playwright | Runs on every PR |
| Visual | Key screens in light and dark themes | Playwright screenshots (`make test-visual`) | Runs on every PR; any difference fails until the new images are committed and reviewed |
| Accessibility | Contrast, keyboard navigation, chart table fallback | axe-core in Playwright | WCAG 2.1 AA |
| Performance | 5 accounts, 500 lots, 3 years of daily data | k6, pytest-benchmark | Dashboard p95 < 1.5 s |
| Security | Dependency scan, OWASP top 10, secrets scan, RLS policy review | Dependabot, ZAP, gitleaks | No high findings at beta |
| Unit: options | Long and short opens and closes, expiry at zero, assignment and exercise into stock lots, 100 multiplier | pytest, golden files per broker | Matches broker realized P&L |
| MCP server | OAuth discovery, scope enforcement, tool outputs equal REST API values, revoked grant blocked | MCP Inspector, pytest | Isolation test blocks release |
| AI assistant | Fixed question set: every number equals the API value and cites a tool; injection strings in CSV fields ignored | pytest eval harness, recorded model responses | No unsourced numbers |
| Reconciliation | Value, cost basis and realized P&L vs broker statements on golden files; every difference gets a reason code | pytest + golden files | No unexplained differences |
| Benchmarks | Total-return series match the funds' published annual total returns for sample years | pytest | Within 0.1% per year |
| Trades and rolls | Leg grouping and roll detection on real Schwab and IBKR option histories | pytest + hand-labeled fixtures | Matches the hand-labeled sample |
| Upgrades | Every release migrates a copy of the previous release's database; images built and smoke-tested on amd64 and arm64 | GitHub Actions matrix | Blocks release |
| Missing data | Remove a price, a rate or a mark in fixtures: every page renders with a flag instead of crashing | Playwright | No crash |
| Identifiers | CUSIP and ISIN check digits (valid and corrupted samples), US ISIN ↔ CUSIP derivation, ticker change keeps lots and price history on one security, matching order on golden files | pytest, Hypothesis | No mismatched or duplicate securities |
| Broker MCP connector | Recorded IBKR MCP responses, schema validation, dedupe by trade ID, MCP snapshot vs our lots, allowlist blocks order tools; nightly contract test on a paper account | pytest + recorded fixtures | Order tools never callable |

**Test data.** A synthetic portfolio generator creates accounts with known answers (e.g. one buy, one 2:1 split, one sale) so every metric has an exact expected value; real broker exports, anonymized, cover the messy cases.

## Development plan

After the panel review the MVP takes about 15 weeks for one full-stack engineer, followed by four weeks in which the founder runs the weekly review in the app before anyone else is invited; each milestone ends in something usable, and two accuracy gates must pass before charts are built on the numbers.

The sprint-by-sprint plan that replaced this estimate is in [planning.md](planning.md).

Weeks are planning estimates for one engineer; a second engineer on the frontend lets M2 and M3 run partly in parallel.

**Repository layout (monorepo)**

- `api/` FastAPI app, domain services, SQLAlchemy models, Alembic migrations
- `analytics/` pure-Python package (lot engine, returns, risk) with no web or database imports, so it is unit-testable in isolation
- `workers/` ARQ jobs: imports, price sync, valuation rebuild, broker sync; \`tools/\` the portfolio tool layer; \`mcp/\` MCP server (HTTP + stdio); \`ai/\` BYOK gateway
- `web/` React app, generated API client, chart components
- `infra/` Terraform, Dockerfiles, GitHub Actions
- `fixtures/` sample broker CSVs and golden expected results

**Practices.** Architecture decision records (ADRs) for each major choice; feature flags for Advanced-mode and v1 features; three environments (dev, staging, prod) with staging fed by anonymized fixtures; every PR runs lint, type checks, unit and integration tests.
