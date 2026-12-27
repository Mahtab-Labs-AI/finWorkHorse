# AGENTS.md

Shared rules for every coding agent working in this repository (Claude Code, Codex and others). `CLAUDE.md` imports this file.

## What this project is

finWorkHorse is a multi-user web app that imports broker transactions and positions, tracks lots (including options), reconciles to broker statements and reports returns, allocation and risk. Requirements are numbered FR-01, FR-02 … in [docs/prd.md](docs/prd.md). The data model is in [docs/data-model.md](docs/data-model.md) and the formulas are in [docs/analytics-methodology.md](docs/analytics-methodology.md). If code and docs disagree, stop and ask; do not guess which one is right.

## Stack

- **Backend:** Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2, Alembic, ARQ on Redis
- **Database:** PostgreSQL 16 with row-level security
- **Analytics:** pandas, NumPy, scipy, pyxirr, quantstats-lumi, arch
- **Frontend:** React 18, TypeScript, Vite, TanStack Query and Table, Tailwind, shadcn/ui, Apache ECharts
- **Infra:** Docker, GitHub Actions, Terraform

## Repository layout

```
api/              FastAPI app: routers, services, SQLAlchemy models, Alembic migrations
  schemas/        request and response models: the API contract (docs/architecture.md, API design)
  importers/      broker CSV templates, mapping wizard, import batches
  lots/           stored transactions through the lot engine, and back
  market_data/    Massive client, Yahoo fallback, market calendar
  identifiers/    CUSIP, ISIN, FIGI, OCC symbol handling
  connectors/     broker connectors (IBKR MCP client, Flex)
analytics/        pure Python, no web or database imports
  lots/           lot engine and trades
  returns/        valuation, TWR, XIRR, cash
  reconciliation/ comparison with broker statements
  risk/           risk and relative metrics
workers/          ARQ jobs: imports, price sync, valuation rebuild, broker sync
tools/            portfolio tool layer shared by the API, MCP server and AI assistant; repo checks
mcp/              our read-only MCP server (Streamable HTTP and stdio)
web/              React app
infra/            Dockerfiles, Terraform
fixtures/         anonymized broker files and golden expected results
tests/            cross-package and end-to-end tests
docs/             PRD, architecture, data model, ADRs, planning
```

Folders are created by the sprint that first needs them.

## Commands

Python tooling is uv, ruff, mypy and pytest ([ADR-0006](docs/adr/0006-python-and-web-tooling.md)):

```
uv sync                    # install Python 3.12, the workspace packages and dev tools
uv run pytest              # tests
uv run ruff check .        # lint (analytics/ also bans web, database and network imports)
uv run ruff format --check .
uv run mypy                # strict type check of api/, analytics/, tools/ and workers/
uv run lint-imports        # import contracts: float libraries only in the float zones (ADR-0010)
uv run python -m tools.check_float_boundary  # float scan: no float() and similar outside the float zones
uv run python -m tools.schwab_check compare <folder>  # our holdings against Schwab's: only the maintainer runs it on real files (docs/schwab-check.md)
```

The web app in `web/` uses pnpm with Node 22.22.2 or later (`web/.nvmrc`; install refuses older versions). Run these inside `web/`:

```
pnpm install               # install from pnpm-lock.yaml
pnpm dev                   # Vite dev server on http://localhost:5173
pnpm test                  # Vitest and Testing Library
pnpm lint                  # eslint
pnpm generate              # write src/api/schema.d.ts from openapi.json (typecheck and build run it)
pnpm typecheck             # tsc in strict mode
pnpm build                 # type check, then production build to web/dist/
```

The `Makefile` wraps these. `make dev` needs only Docker; `make test` and `make lint` run on the host, so they need uv and Node with `corepack enable` (for pnpm):

```
make dev               # docker compose: Postgres 16, Redis, API and web, then make db-migrate
make db-migrate        # create or check the roles, then migrate the dev database as fwh_owner
make mock              # the web app on the demo portfolio (fixtures/demo/) instead of the real API; make dev switches back
make down              # stop the stack (make clean also deletes the local database volume)
make logs              # follow the logs of every service
make test              # test-python (pytest), then test-web (vitest)
make test-visual       # compare screenshots of the web app with web/visual/screens/ (needs only Docker)
make update-visual     # rewrite those reference screenshots
make golden            # golden-file tests only
make lint              # lint-python (ruff check, ruff format --check, mypy, lint-imports, float scan), then lint-web (eslint, tsc)
make openapi           # write web/src/api/openapi.json; run it after any change to the API contract
make build-web         # full Vite and Tailwind production build
make migrations-check  # step up, db tests as fwh_app, owner tests as fwh_owner, step down, on a *_test database
```

**Database ([ADR-0011](docs/adr/0011-database-access-and-migrations.md)).** Migrations live in `api/migrations/` (numbered `0001_…`) and run as `fwh_owner`. The API and workers connect as `fwh_app`, which has no superuser, `BYPASSRLS` or role membership and owns nothing, so row-level security always applies. Every tenant table goes through `api/db/rls.py`, every other policy, `SECURITY DEFINER` function or grant is added to the allowlists in `api/tests/db/test_guard.py` on purpose, and each transaction is scoped with `api.db.session.set_current_user`. The roles are created when missing, never altered: they keep the passwords (`FWH_OWNER_PASSWORD`, `FWH_APP_PASSWORD` in `.env`) they were created with, so change one with `ALTER ROLE … PASSWORD` as the superuser. An `.env` from before #37 needs those two lines from `.env.example`.

Tests that need the database are marked `db` and run as `fwh_app`. Tests of what only the table owner can do are marked `owner` and run as `fwh_owner`; that URL is built inside the checker and never goes in `.env`, compose or CI. Tests of the checker and the role bootstrap are marked `checker` and run as the superuser. `make test` skips all three markers, and `make migrations-check` runs them. `make migrations-check` destroys data, so `MIGRATIONS_DATABASE_URL` must be the superuser URL of a database whose name ends in `_test`, with no query string. To run it locally, create a throwaway database first (`docker compose exec db createdb -U finworkhorse finworkhorse_test`) and set the two `FWH_*` passwords. The database must start empty; after a failed run, drop and recreate it. It fails if there are no migrations, if any test in a pass fails or is skipped, if none pass, if a downgrade doesn't restore the catalog snapshot taken before its migration ran (ADR-0012), or if anything is left behind.

**Screenshots.** `make test-visual` runs `web/visual/*.visual.ts` against the production build in Playwright's Docker image, so every machine has the same browser and fonts, and any differing pixel fails. The expected, actual and diff images are in `web/visual/results/`; in CI, download the `screenshot-differences` artifact of the failed run. Run `make update-visual` only for an intended visual change, and commit the new images in the same PR so they are reviewed. An upgrade of `@playwright/test` (pinned to an exact version, which also picks the image) may need it too.

CI (`.github/workflows/ci.yml`) runs on every pull request and every push to `main`, as four jobs that call these targets: `python` (`uv sync --locked`, `lint-python`, `test-python`), `web` (`pnpm install --frozen-lockfile`, `lint-web`, `test-web`, `build-web`, `test-visual`), `compose-smoke` (`make dev`, `/health`, the sign-in page in headless Chrome, then demo data and the app itself through `make mock`) and `migrations`. To cover the same ground locally, run `uv sync --locked`, `make lint test build-web test-visual` and `make dev`. Branch protection on `main` requires all four.

**API client.** `web/src/api/client.ts` is typed from the API contract. The contract file `web/src/api/openapi.json` is committed, and a Python test fails when it is out of date. The types, `schema.d.ts`, are git-ignored, so run `pnpm generate` once after a fresh clone for your editor. Vite forwards `/api` to `API_URL` (default `http://localhost:8000`).

`make dev` copies `.env.example` to `.env` on first run (placeholder values only; `.env` is git-ignored). With those values nobody can sign in, so the web app shows only "Sign-in isn't set up": fill in the `AUTH_*` lines, or run `make mock` to open the app on demo data. The stack listens on 127.0.0.1 only: API on 8000 (`/health`), web on 5173, Postgres on 5432 and Redis on 6379; change a port in `.env` if it's taken. Source folders are bind-mounted, so the API and web reload on save. Images are in `infra/docker/`.

## Rules that always apply

1. **Money is never a float.** Use `decimal.Decimal` in Python, `NUMERIC(20,6)` for money, `NUMERIC(20,8)` for prices and quantities and `NUMERIC(24,12)` for FX rates in PostgreSQL, and strings or a decimal library in TypeScript. Float is allowed only in the analytics zones listed in [ADR-0010](docs/adr/0010-decimal-float-boundary.md). Every money column has a currency code (USD for the MVP).
2. **Tests first for money logic.** Any change to imports, lots, returns, cash or reconciliation starts with a failing golden-file test in `fixtures/`. Golden files change only with a reason stated in the PR.
3. **Every tenant table has `user_id`, and row-level security is on.** Never bypass it with a superuser session in application code. Market data tables are shared and read-only to tenants.
4. **Brokers are read-only.** Connectors and our MCP server never place, modify or cancel orders. Broker MCP tools are called only through an explicit allowlist in code, and the allowlist has a test proving order tools are blocked.
5. **Secrets stay secret.** Broker tokens and AI keys are encrypted per user, never logged, never returned to the browser, and redacted from error messages. Do not commit `.env` files or real credentials.
6. **No real customer data in the repo.** Fixtures are synthetic or anonymized with the owner's permission.
7. **`analytics/` stays pure.** No FastAPI, SQLAlchemy or network imports there; it takes plain data in and returns plain data out.
8. **Missing data never crashes a page.** Show a flag and a fix action instead (FR-45).
9. **One schema change at a time.** Migrations are numbered, the PR carries the `schema-change` label, and two open schema PRs are never allowed.
10. **Descriptive, not advice.** The app reports on the user's own data. No buy or sell recommendations in code, copy or AI prompts.

## Working on an issue

- One task issue = one branch = one pull request. Name branches `<epic>/<short-task>`, e.g. `e4/fifo-partial-sells`.
- Keep pull requests under about 400 changed lines. If the work is bigger, split the task first.
- The PR body says `Closes #<issue>` and fills in the PR template.
- Update docs in the same PR when behaviour changes. Add an ADR in `docs/adr/` when a decision changes the architecture.
- Stay inside your lane's paths (see [docs/planning.md](docs/planning.md)). If you need to touch another lane's code, say so in the PR.

## Code Review Rules

Reviewers (Codex, Claude `/code-review` and humans) must flag these as serious:

- A float, `double` or JavaScript `number` used for money, prices or quantities in storage or calculations
- A Decimal-to-float conversion outside `analytics/numeric.py`, or a float result flowing into a stored or reconciled money value (ADR-0010)
- Money logic changed without a new or updated golden-file test
- A golden file changed without a stated reason
- A query on a tenant table that could return another user's rows, or a missing `user_id` or row-level security policy
- Any code path that could call a broker order tool, or a broker MCP tool missing from the allowlist
- Secrets, tokens or API keys in code, logs, error messages, fixtures or API responses
- Real account numbers, names or other personal data in fixtures
- Web, database or network imports inside `analytics/`
- A migration that is not reversible, or a second open schema change
- A page or API that crashes or returns 500 on missing prices, marks or classifications
- Text that reads as investment advice

Do not flag style issues that the linters already enforce.
