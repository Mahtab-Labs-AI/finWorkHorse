# Roadmap

The MVP is built in a two-week setup sprint (S0) followed by eight two-week sprints (S1–S8). Each phase ends at a gate: it is done when its exit criterion passes, not when the calendar says so. The [milestones](../../milestones) and issues are the live version of this plan; [docs/planning.md](docs/planning.md) has the details.

| Phase | Sprints | What it delivers | Exit gate | Status |
| --- | --- | --- | --- | --- |
| P0 · Setup | S0 | Backlog with acceptance criteria, conventions files, docs in the repo, design partners | Every Must story is Ready | In progress |
| M0 · Foundations | S1 | Repo skeleton, CI, sign-in, schema with row-level security, app shell and themes | A user signs in to an empty app; CI green | Planned |
| M1 · Data in | S2–S3 | Schwab and IBKR CSV import, lots including options, identifiers, corporate actions, Massive prices | Cost basis matches the broker on real accounts | Planned |
| M2 · Weekly review | S4–S5 | Daily valuation, returns, cash, benchmarks, weekly review page, reconciliation, data health, drill-down, allocation history | Portfolio value within 0.1% of broker statements | Planned |
| M3 · Risk + MCP | S6–S7 | Core risk, concentration, options notional, expiry calendar, read-only MCP server, demo portfolio, self-host | Design partners complete the first-run flow unaided | Planned |
| M4 · Harden | S8 | Security review, performance, accessibility, trust page, Fidelity template | All MVP tests green; security page live | Planned |
| Dogfood | 4 weeks | The maintainer runs the weekly review in the app | Four straight weekly reviews without a broker site or spreadsheet | Planned |
| Beta (v1) | ~10 weeks | IBKR via MCP, Schwab API, strategy scorecard, targets and bands, bring-your-own-key AI assistant, attribution | Design partners use it weekly | Later |
| v2 | Later | Billing and hosted plans, Fidelity via aggregator, multi-currency | Commercial decision and licensing checks | Later |

## How to follow along

- **Milestones** show each sprint's progress.
- Issues labelled **`type:epic`** are the big pieces; their sub-issues are the stories.
- Issues labelled **`good first issue`** are open to contributors once the repository is public.
