# Demo portfolio

Invented data for building the UI before the backend exists (#44): names, tickers and prices are
made up, and the digit in each ticker keeps it from matching a real US one. Not an accuracy test.

- `accounts.csv`, `securities.csv`, `transactions.csv` and `prices.csv` are written by hand.
- `responses/<scope>.json` is built from them: `all`, `taxable` and `roth`, valued on 2026-11-30.
  Don't edit it; change a CSV and run `uv run python -m fixtures.demo.build`.
- Each file holds a `lots` page, a `transactions` page and `tree`, one response per `node` that has
  children, grouped by asset class, sector and security.

`qty` and `amount` are signed as in the API (docs/architecture.md, "Signs and units"), not as in
`fixtures/lots/fifo/`. `lot` names the lot a row opens or closes, and a sale always closes all of it.
Prices are not adjusted for the split. An empty price means the last one is carried and marked stale.

**Gaps on purpose:** the 100 put has no price on 2026-11-30, and Roth lot R4 has no cost basis.

**Worked out by hand**

- Closed put spread: received 358.70 - 181.30 = 177.40, paid 101.30 - 38.70 = 62.60, so it made
  114.80 after 5.20 of fees.
- ALD1: 50 shares for 7000.00, then a 2:1 split: 100 shares, still 7000.00.
