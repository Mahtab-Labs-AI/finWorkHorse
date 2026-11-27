# ADR-0001: Build our own app instead of forking an existing tracker

- Status: accepted
- Date: 2026-11-21

## Context

Wealthfolio and Ghostfolio are mature open-source trackers. Neither gives full control over lot methods, drill-down allocation across asset class, sector, industry and account, options as trades with rolls, or reconciliation to broker statements in a multi-user web app.

## Decision

Build a new application. Borrow ideas, not code, from existing trackers.

## Consequences

- We own the data model, so lots, trades, identifiers and reconciliation can be designed in from the start.
- More work up front; no inherited features such as multi-currency.
- No licence entanglement with forked code.
