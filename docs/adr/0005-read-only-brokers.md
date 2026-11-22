# ADR-0005: Read-only toward brokers

- Status: accepted
- Date: 2026-11-21

## Context

The app connects to brokers (IBKR through its MCP server, later the Schwab API) and exposes its own MCP server to AI clients. Some broker MCP servers also offer order tools.

## Decision

The app, its connectors and its MCP server never place, modify or cancel orders. Broker MCP tools are called only through an allowlist in code, with a test proving order tools are blocked. Our MCP server exposes read-only tools with the `portfolio:read` scope.

## Consequences

- No trading features in this product; trade ideas live in the Desk.
- A smaller security and compliance surface.
