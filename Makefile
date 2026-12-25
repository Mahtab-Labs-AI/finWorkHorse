# Local development commands. See AGENTS.md "Commands".
.DEFAULT_GOAL := help
.PHONY: help dev down logs clean test test-python test-web test-visual update-visual golden lint lint-python lint-web build-web db-migrate migrations-check

COMPOSE := docker compose

help: ## list the targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F ':.*## ' '{printf "  make %-17s %s\n", $$1, $$2}'

# First run: start from the placeholder values. An existing .env is never overwritten.
.env:
	cp .env.example .env

dev: .env ## start Postgres, Redis, the API and the web app; returns once all are healthy
	$(COMPOSE) up --build --renew-anon-volumes --wait --detach
	@$(MAKE) --no-print-directory db-migrate
	@echo "API  http://$$($(COMPOSE) port api 8000)/health"
	@echo "Web  http://$$($(COMPOSE) port web 5173)/"

# --no-deps: the demo needs no database or Redis. `make dev` switches back to the real API.
mock: .env ## start the web app on the demo portfolio instead of the real API
	$(COMPOSE) -f docker-compose.yml -f docker-compose.mock.yml up \
		--build --renew-anon-volumes --no-deps --wait --detach api web
	@echo "Web, on demo data  http://$$($(COMPOSE) port web 5173)/"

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

# Runs in Playwright's image, so every machine has the same browser and fonts. The image tag comes from
# web/package.json. Runs as the calling user, so new images are not owned by root. No network.
# Runs the image by ID: another worktree's build can move the tag in between.
PLAYWRIGHT_VERSION = $(shell sed -n 's/.*"@playwright\/test": "\(.*\)".*/\1/p' web/package.json)
VISUAL = mkdir -p web/visual/results && \
	image="$$(docker build --quiet --platform linux/amd64 --build-arg PLAYWRIGHT_VERSION=$(PLAYWRIGHT_VERSION) \
		--file infra/docker/visual.Dockerfile --tag finworkhorse-visual .)" && \
	docker run --rm --init --ipc=host --network none --platform linux/amd64 --user "$$(id -u):$$(id -g)" \
		--volume "$(CURDIR)/web/visual:/app/web/visual" "$$image"

test-visual: ## compare screenshots of the web app with web/visual/screens/ (needs only Docker)
	$(VISUAL)

update-visual: ## rewrite the reference screenshots after an intended visual change
	$(VISUAL) --update-snapshots=all

# The FIFO cases are marked xfail until the lot engine lands (#59); --runxfail shows the failures.
golden: ## golden-file tests; the FIFO cases fail until #59
	uv run pytest tests/golden --runxfail -vv

lint: lint-python lint-web ## ruff, mypy, eslint and tsc

lint-python: ## ruff check, ruff format --check, mypy, import contracts, float scan
	uv run ruff check .
	uv run ruff format --check .
	uv run mypy
	uv run lint-imports --no-cache
	uv run python -m tools.check_float_boundary

lint-web: ## eslint and tsc
	cd web && pnpm lint && pnpm typecheck

openapi: ## write the API contract the web client is generated from
	uv run python -m api.openapi

build-web: ## full Vite and Tailwind production build to web/dist/
	cd web && pnpm build

db-migrate: .env ## create or check the database roles, then migrate the dev database (fwh_owner)
	$(COMPOSE) run --rm --build migrate

# Destroys data, so it runs only on a disposable database: MIGRATIONS_DATABASE_URL is the superuser
# URL of an empty database whose name ends in _test, with no query string. Steps (api/db/check.py): create
# or check the roles (never altered), upgrade one revision at a time as fwh_owner with a catalog
# snapshot before each, run the db tests as fwh_app and the owner tests as fwh_owner (at least one
# must pass, none may skip), downgrade one revision at a time, each matching its snapshot, check
# nothing is left, then the checker tests as the superuser. Fails if there are no migrations.
# Never prints a URL or a password.
migrations-check: ## migrate, test, then step down a disposable *_test database
	uv run python -m api.db.check
