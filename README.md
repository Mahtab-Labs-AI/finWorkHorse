# finWorkHorse

**A portfolio tracker for self-directed investors who trade options across several brokers: every account and lot in one view, options tracked as trades, and numbers that reconcile to your broker statements.**

> Status: **planning (sprint S0)**. There is no runnable code yet. See the [roadmap](ROADMAP.md) for what is being built and when.

## What it will do

- **Import** transactions and positions from broker CSVs (Schwab and IBKR first, Fidelity before launch), with a column-mapping wizard, duplicate detection and undo.
- **Track lots** for stocks, ETFs and options with FIFO, LIFO, HIFO, Specific ID or average cost, including splits, symbol changes, assignments and expirations.
- **Reconcile** market value, cost basis and realized P&L against each broker statement, with every difference explained.
- **Drill down** from asset class to sector, industry, holding and lot, with $ and % returns, TWR and money-weighted returns for any range.
- **Show allocation history** by any grouping, with trades marked on the timeline.
- **Measure risk** (volatility, Sortino, drawdown, Sharpe, beta, VaR) against total-return benchmarks (SPY, QQQ, IWM, sector SPDRs).
- **Connect AI clients** through a read-only MCP server.
- **Self-host** with `docker compose up`, or use the hosted version later.

Light and dark themes, plus Simple and Advanced modes. USD only for the MVP.

## Documentation

| Doc | What is in it |
| --- | --- |
| [docs/prd.md](docs/prd.md) | Problem, users, competitive analysis, functional requirements (FR-01 …), pricing |
| [docs/architecture.md](docs/architecture.md) | System architecture, market data, AI and MCP, API design |
| [docs/data-model.md](docs/data-model.md) | Tables, identifiers (ticker, CUSIP, ISIN, FIGI, OCC) |
| [docs/analytics-methodology.md](docs/analytics-methodology.md) | Formulas for returns, risk, relative metrics, attribution |
| [docs/ux.md](docs/ux.md) | Weekly review, drill-down, chart catalog, targets and bands |
| [docs/testing.md](docs/testing.md) | Test strategy and golden files |
| [docs/planning.md](docs/planning.md) | Sprints, epics, gates, agent lanes, Definitions of Ready and Done |
| [docs/decisions.md](docs/decisions.md) and [docs/adr/](docs/adr/) | Risks, open questions and decision records |

## Contributing

The repository is private while the foundations are set up. Once it opens, read [CONTRIBUTING.md](CONTRIBUTING.md). Broker CSV templates, docs and tests are the best first contributions.

## License

[GNU Affero General Public License v3.0](LICENSE). Contributions require agreeing to the [Contributor License Agreement](CLA.md).

This software reports on your own data. It is not investment, tax or legal advice.
