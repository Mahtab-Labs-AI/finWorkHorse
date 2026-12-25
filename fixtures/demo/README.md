# Demo portfolio

Invented data for building the UI before the backend exists (#44): names, tickers and prices are
made up, and the digit in each ticker keeps it from matching a real US one. Not an accuracy test.

- `accounts.csv`, `securities.csv`, `transactions.csv` and `prices.csv` are written by hand.
- `responses/<scope>.json` is built from them: `all`, `taxable` and `roth`, valued on 2026-11-30.
  Don't edit it; change a CSV and run `uv run python -m fixtures.demo.build`.
- Each file holds a `lots` page, a `transactions` page, the performance `summary` and `series`, the
  `allocation` history by asset class, and `tree`, one response per `node` that has children,
  grouped by asset class, sector and security.
- The period is 2026-01-01 to 2026-11-30, with one point per month-end, not one per day. Deposits
  fall on month-ends, and `prices.csv` has the day before the one in the period (2026-04-29), so the
  time-weighted return needs no other prices.
- Returns follow `docs/analytics-methodology.md`: a deposit counts from the start of its day.

`qty` and `amount` are signed as in the API (docs/architecture.md, "Signs and units"), not as in
`fixtures/lots/fifo/`. `lot` names the lot a row opens or closes, and a sale always closes all of it.
Prices are not adjusted for the split. An empty price means the last one is carried and marked stale.

## Mock server

`make mock` starts the web app on this data, on the usual ports; `make dev` switches back. Without
Docker, run `uv run uvicorn fixtures.demo.server:app --port 8001`, then in `web/`:
`API_URL=http://localhost:8001 VITE_DEMO_TODAY=2026-11-30 pnpm dev`.

- **"Today" is 2026-11-30.** Count date ranges back from `VITE_DEMO_TODAY` when it is set, in
  development builds only. Counted from the real date, YTD and 1Y soon leave the demo's period.
- It refuses what the real API refuses (422), and answers 501 naming the filter when the demo has no
  data for it. So 1M and 3M work only for transactions, `node` only on the holdings tree, and
  `interval` only as monthly.
- For Max, the summary and series start on 2026-01-01, although trades start in June 2025.
- No route lists accounts yet (#49):

| Account | Id |
| --- | --- |
| Demo Taxable | `7bf8d367-60f6-5ea7-87e8-67134e909c6b` |
| Demo Roth IRA | `8d246a33-4a0a-5576-8f42-2f8b1842421e` |

## Notes on the data

**Gaps on purpose:** the 100 put has no price on 2026-11-30, and Roth lot R4 has no cost basis.

**Worked out by hand**

- Taxable account costs: the 25.00 account fee on 2026-06-30, so -25.00.
- Roth income: 35.00 from BRY1, and 60.00 from WLD1 less 9.00 of foreign tax withheld (a row of its
  own), so 86.00.
- Closed put spread: received 358.70 - 181.30 = 177.40, paid 101.30 - 38.70 = 62.60, so it made
  114.80 after 5.20 of fees.
- ALD1: 50 shares for 7000.00, then a 2:1 split: 100 shares, still 7000.00.
- Taxable day change on 2026-11-30: ALD1 100 x 1.50, BRY1 100 x -0.60, BRD1 160 x 0.60 and the
  short 105 put 200 x 0.10: 150 - 60 + 96 + 20 = 206.00. The 100 put is stale, so it adds nothing.
- Taxable gain on 2026-04-30, the day of the 5000 deposit: ALD1 50 x 1.50, BRY1 100 x -0.25, BRD1
  120 x 0.60 and CED1 100 x 0.20: 75 - 25 + 72 + 20 = 142.00.
- Days held: 2025-12-31 to 2026-11-30 is 334, under a year, so there is no yearly rate.
- Money-weighted return for the period, from the yearly rate r as `(1 + r)^(334/365) - 1`: all
  9.95% to 9.07%, taxable 12.79% to 11.64%, Roth 5.23% to 4.77%. Roth has no deposits, so it equals
  the time-weighted return.
- Taxable realized P&L in the period: 114.80 from the spread and 5200 - 4500 = 700.00 from CED1.
