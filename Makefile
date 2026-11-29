# Local development commands. See AGENTS.md "Commands".
.DEFAULT_GOAL := help
.PHONY: help dev down logs clean test lint

COMPOSE := docker compose

help: ## list the targets
	@grep -E '^[a-z]+:.*## ' $(MAKEFILE_LIST) | awk -F ':.*## ' '{printf "  make %-6s %s\n", $$1, $$2}'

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

test: ## Python and web unit tests
	uv run pytest
	cd web && pnpm test

lint: ## ruff, mypy, eslint and tsc
	uv run ruff check .
	uv run ruff format --check .
	uv run mypy
	cd web && pnpm lint && pnpm typecheck
