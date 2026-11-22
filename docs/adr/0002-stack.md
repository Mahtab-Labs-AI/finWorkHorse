# ADR-0002: Python API with a React front end on PostgreSQL

- Status: accepted
- Date: 2026-11-21

## Context

The analytics (returns, risk, distributions, GARCH) are best served by the Python finance ecosystem. The app is multi-user and runs in the cloud.

## Decision

FastAPI, Pydantic v2, SQLAlchemy 2 and Alembic on PostgreSQL 16 with row-level security; ARQ workers on Redis; React 18 with TypeScript, Vite and Apache ECharts. Details are in [docs/architecture.md](../architecture.md).

## Consequences

- One language for API and analytics; `analytics/` is a pure package that is easy to test.
- Two toolchains (Python and Node) in CI.
- TimescaleDB stays optional; plain partitioned PostgreSQL is the baseline.
