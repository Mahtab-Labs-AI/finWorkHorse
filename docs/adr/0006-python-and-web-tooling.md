# ADR-0006: Python and web tooling: uv, pnpm, ruff, mypy, pytest

- Status: accepted (2026-11-28)
- Date: 2026-11-28

## Context

S1 (#23) needs a place for Python code and one way to install, lint, type-check and test it. ADR-0002 fixes the stack (Python 3.12, FastAPI, React with Vite) but not the tooling. ADR-0010 asks for mypy strict on money-zone paths and an import contract, and `.github/CODEOWNERS` protects repo-root paths such as `/analytics/lots/` and `/api/migrations/`, so the package layout has to keep those paths.

## Decision

1. **uv** manages Python: one workspace at the repo root with three members, `api/`, `analytics/` and `workers/`. Python is pinned to 3.12 (`.python-version`, `requires-python = ">=3.12,<3.13"`). `uv.lock` is committed.
2. **Flat layout, no `src/`.** Each member folder is also the import package (`analytics/` is `import analytics`), so `analytics/numeric.py`, `analytics/lots/` and the CODEOWNERS paths stay valid. Each member's `pyproject.toml` uses hatchling with `dev-mode-dirs = [".."]`, so the editable install puts the repo root on `sys.path`.
3. **Dependencies follow the layers.** `api` and `workers` may depend on `analytics`. `analytics` depends on neither, and never on web, database or network libraries (AGENTS.md rule 7). Each package adds its runtime dependencies when its first code needs them.
4. **ruff** lints and formats Python; Markdown is excluded. `analytics/pyproject.toml` extends the root config with a banned-import list (fastapi, starlette, sqlalchemy, alembic, psycopg, redis, arq, httpx, httpx2, requests, aiohttp, urllib3, socket, `urllib.request`, `http.client`), so an impure import fails lint.
5. **mypy** runs in strict mode on `api/`, `analytics/`, `tools/` and `workers/`. Everything outside ADR-0010's float zones is a money zone, so strict everywhere is the simplest way to meet it.
6. **pytest** finds tests inside each package (`<package>/tests/`), with `--import-mode=importlib` so same-named test modules don't clash. Cross-package and end-to-end tests go in the root `tests/` folder.
7. **pnpm** manages the web app in `web/` (#25).

## Consequences

- Commands: `uv sync`, `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy`. The Makefile (#26) and CI (#28) wrap these.
- **Top-level folder names.** The repo root is on `sys.path` in development, so a top-level folder must not share its name with a stdlib module or an installed package. This applies to every new folder, for example `tests/`, `scripts/` or `tools/`. Planned `mcp/` already clashes with the `mcp` SDK, so the MCP lane must use another import name for our server.
- The banned-import list is lint only. The import-linter contract for the float zones (#116, ADR-0010) is a separate check and covers numpy, pandas and the other float libraries.
- Wheels are not built yet (`bypass-selection = true`); images install from the workspace with `uv sync`. Packaging gets its own decision if a package is ever published.
- Dependabot (#30) uses the uv ecosystem for Python and pnpm for `web/`.
