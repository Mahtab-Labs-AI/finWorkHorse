# ADR-0004: Decimal money and golden-file tests

- Status: accepted
- Date: 2026-11-21

## Context

Users judge the product by whether its numbers match their broker to the cent. Floating-point rounding and silent regressions in lot or return logic would destroy that trust.

## Decision

- Money is `NUMERIC(20,6)`; prices and quantities are `NUMERIC(20,8)`; Python uses `Decimal`; the API serializes money as strings.
- Imports, lots, returns, cash and reconciliation are covered by golden-file tests: input broker files in `fixtures/` with expected outputs checked in.
- Money logic is written test-first, and golden files change only with a stated reason.

## Consequences

- Slightly slower arithmetic in Python; vectorized analytics convert to float only for statistics such as volatility, never for stored values.
- Design-partner files are needed early to build the golden set.
