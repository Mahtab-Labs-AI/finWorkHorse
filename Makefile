# Local development commands. See AGENTS.md "Commands".
.DEFAULT_GOAL := help
.PHONY: help dev down logs clean test test-python test-web lint lint-python lint-web build-web migrations-check

COMPOSE := docker compose

help: ## list the targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F ':.*## ' '{printf "  make %-17s %s\n", $$1, $$2}'

# First run: start from the placeholder values. An existing .env is never overwritten.
.env:
	cp .env.example .env

dev: .env ## start Postgres, Redis, the API and the web app; returns once all are healthy
	$(COMPOSE) up --build --renew-anon-volumes --wait --detach
	@echo "API  http://$$($(COMPOSE) port api 8000)/health"
	@echo "Web  http://$$($(COMPOSE) port web 5173)/"

down: ## stop the stack (the database volume is kept)
	$(COMPOSE) down

logs: ## follow the logs of every service
	$(COMPOSE) logs --follow

clean: ## stop the stack and delete the local database volume
	$(COMPOSE) down --volumes

test: test-python test-web ## Python and web unit tests

test-python: ## pytest
	uv run pytest

test-web: ## vitest
	cd web && pnpm test

lint: lint-python lint-web ## ruff, mypy, eslint and tsc

lint-python: ## ruff check, ruff format --check, mypy
	uv run ruff check .
	uv run ruff format --check .
	uv run mypy

lint-web: ## eslint and tsc
	cd web && pnpm lint && pnpm typecheck

build-web: ## full Vite and Tailwind production build to web/dist/
	cd web && pnpm build

# Upgrade to head, then downgrade to base. This destroys data, so it runs only against a disposable
# database: MIGRATIONS_DATABASE_URL must be set and name a database ending in _test. It never uses
# DATABASE_URL or the development database, and never prints the URL (it holds the password).
# For #37: env.py reads DATABASE_URL. Run the schema and RLS tests (ADR-0009 guard, cross-tenant
# tests) against the migrated database between the upgrade and the downgrade, so the downgrade
# runs only after they pass.
migrations-check: ## alembic upgrade head, then downgrade base, on a disposable *_test database
	@if [ -z "$${MIGRATIONS_DATABASE_URL:-}" ]; then \
	  echo "MIGRATIONS_DATABASE_URL is not set. Point it at a disposable database whose name ends in _test." >&2; exit 1; \
	fi; \
	db="$${MIGRATIONS_DATABASE_URL##*/}"; db="$${db%%\?*}"; \
	case "$$db" in *_test) ;; *) echo "MIGRATIONS_DATABASE_URL must name a database ending in _test, not '$$db'." >&2; exit 1;; esac; \
	if [ ! -d api/migrations ]; then echo "::notice::No Alembic environment yet (#37); nothing to check."; exit 0; fi; \
	DATABASE_URL="$$MIGRATIONS_DATABASE_URL" uv run alembic upgrade head && \
	DATABASE_URL="$$MIGRATIONS_DATABASE_URL" uv run alembic downgrade base
