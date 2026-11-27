# Delivery plan

> Moved from the planning doc on 2026-11-21 (Delivery plan and Planning panel tabs). The GitHub milestones, epics and stories are the live version of this plan; this file explains how they fit together.

## The plan in brief

Build the Must tier in eight two-week sprints after a two-week setup sprint (S0), with one buffer week: about 16 weeks of build to the start of dogfooding. Should items are pulled in only when a sprint finishes early.

- **Critical path:** backlog ready (S0) → foundation (S1) → lot engine (S2–S3) → valuation and returns (S4) → reconciliation (S5) → hardening (S8). Any slip here slips the MVP. UI, MCP and analytics have slack.
- **Agents:** one lane in S0–S1, two in S2, up to three from S3. The money core (lots, returns, reconciliation) is always one agent at a time, tests first.
- **Guardrails:** branch protection, required CI, CODEOWNERS on money and security paths, Codex review on every PR, and only the maintainer merges.
- **Rhythm:** sprint goal on day 1, Friday review every week, demo and gate review at each milestone gate.

## Sprints and gates

| Sprint | Weeks | Sprint goal | Epics | Agent lanes |
| --- | --- | --- | --- | --- |
| S0 | Setup (2) | Backlog ready: every Must story has acceptance criteria; conventions files written; design partners recruited | E0 | Maintainer + 1 (docs) |
| S1 | 1–2 | A user signs in to an empty app; CI green; schema and row-level security in place (**gate M0**) | E1 | 2: infra, UI shell |
| S2 | 3–4 | Schwab CSV imports into lots with FIFO; identifiers resolve | E2, E3, E4 | 2: data, money core |
| S3 | 5–6 | IBKR import, options lots and trade links, corporate actions; Massive prices; UI shell on demo data (**gate M1**: cost basis matches the broker) | E2, E4, E5, E8 | 3: data, money core, UI |
| S4 | 7–8 | Daily valuation, TWR and XIRR, cash; total-return benchmarks; review page v1 | E5, E6, E8 | 3 |
| S5 | 9–10 | Reconciliation, data health, drill-down, allocation history (**gate M2**: value within 0.1% of broker statements) | E7, E8 | 3 |
| S6 | 11–12 | Core risk, concentration, options notional, expiry calendar; read-only MCP server | E9, E10 | 3: analytics, MCP, UI |
| S7 | 13–14 | Demo portfolio, self-host, Fidelity template; design partners run first-run (**gate M3**, week 13) | E11, E12 | 2–3 |
| S8 | 15–16 | Security review, performance, accessibility; buffer; IBKR MCP connector or Should items only if ahead (**gate M4**) | E12, E13 | 2 |

After S8: four weeks of dogfooding (four straight weekly reviews without opening a broker site or spreadsheet), then v1 sprints planned from the beta backlog.

| Gate | Exit criterion |
| --- | --- |
| M0 · Foundations | CI green on `main`; a user can sign in to an empty app |
| M1 · Data in | Cost basis matches the broker on real accounts |
| M2 · Weekly review | Portfolio value within 0.1% of broker statements |
| M3 · Risk + MCP | Design partners complete the first-run flow unaided |
| M4 · Harden | All MVP tests green; security page live |

## Epics

| Epic | Gate | Requirements | Lane | Parallel with agents? |
| --- | --- | --- | --- | --- |
| E0 · Setup and backlog | P0 | Cut line, issues, conventions, design partners, prototype | Maintainer + docs agent | Yes (docs) |
| E1 · Platform foundation | M0 | Repo, CI, auth, schema + row-level security, app shell, themes (FR-18), trust basics | Infra, UI | 2 lanes |
| E2 · Import pipeline | M1 | FR-01–04, 44, 52 | Data | Yes |
| E3 · Securities and identifiers | M1 | FR-56, 47, classification | Data | Yes |
| E4 · Lot engine and trades | M1 | FR-05, 06, 22, 31 (model) | Money core | No, sequential |
| E5 · Market data and benchmarks | M1–M2 | FR-19, 24, 15, 46 | Data | Yes |
| E6 · Valuation and returns | M2 | FR-09, 43, valuation_daily | Money core | No, sequential |
| E7 · Reconciliation and data health | M2 | FR-29, 45, 02 (reconcile) | Data + UI | Partly |
| E8 · Weekly review and drill-down UI | M1–M2 | FR-30, 07, 08, 10, 17, 59 | UI | Yes |
| E9 · Risk and analytics | M3 | FR-12 (core), 33, 34, 36 (calendar) | Analytics | Yes |
| E10 · MCP server | M3 | FR-25 | MCP | Yes |
| E11 · Onboarding and self-host | M3–M4 | FR-40, 53 | Infra | Yes |
| E12 · Hardening and launch readiness | M4 | Security review, performance, accessibility, FR-55, Fidelity template | QA, Infra | Partly |
| E13 · IBKR MCP connector | Should / v1 | FR-71 | MCP | Yes |

## How the work is organized in GitHub

| Agile | GitHub |
| --- | --- |
| Sprint | Milestone `S0` … `S8` (two weeks, due on the sprint's last Friday) |
| Gate | Named in the milestone title and description |
| Epic | Issue labelled `type:epic` (issue type Epic once the org defines it) |
| Story | Sub-issue of the epic, labelled `type:story`; one requirement or part of one |
| Task | Sub-issue of the story, labelled `type:task`; about a day, one branch, one PR |
| Tier | `must`, `should`, `later` |
| Size | `size:S`, `size:M`, `size:L` (L gets split before it enters a sprint) |
| Lane | `lane:money-core`, `lane:data`, `lane:analytics`, `lane:ui`, `lane:mcp`, `lane:infra`, `lane:qa` |
| Maintainer-only work | `maintainer` (accounts, settings, decisions) |

Should stories have no milestone; they are pulled into a sprint only when it finishes early.

## Agent operating model

| Lane | Paths | How agents work | Max at once | Maintainer review |
| --- | --- | --- | --- | --- |
| Money core | `analytics/lots/`, `analytics/returns/`, `analytics/reconciliation/` | Local worktree, plan approved first, failing golden-file test first | 1 | Line by line (CODEOWNERS) |
| Data and imports | `api/importers/`, `api/market_data/`, `api/identifiers/` | Local worktree or cloud session | 1 | Full review |
| Analytics | `analytics/risk/` | Local worktree or cloud session; unit tests on fixed series | 1 | Full review |
| UI | `web/` | Cloud sessions fine; works against the demo-data contract | 1–2 | Screenshots + diff skim |
| MCP and connectors | `mcp/`, `api/connectors/` | Local worktree; read-only tool allowlist tests required | 1 | Full review (CODEOWNERS) |
| Infra | `infra/`, `.github/` | Local worktree | 1 | Full review (CODEOWNERS) |
| QA and fixtures | `tests/`, `fixtures/`, `docs/` | `/batch`, `@claude` on issues | Any | Skim |

**Guardrails**

- `main` is protected: pull request required, CI must pass, maintainer approval required, no force pushes.
- `CODEOWNERS` requires maintainer review for money core, auth, key handling, connectors and infra.
- Agents never see production secrets; worktrees get only local development values.
- Staging deploys automatically on merge to `main`; production does not exist until v1.

**Branching and merging**

- Short-lived branches named after the task, e.g. `e4/fifo-partial-sells`; squash merge; delete after merge.
- One schema owner at a time: migrations are numbered and carry a `schema-change` label; two open schema PRs are never allowed.
- PRs under about 400 changed lines; bigger work is split into tasks first.
- Before opening a PR, Claude runs the test suite and `/code-review`; Codex reviews automatically after.

**Demo-data contract.** In S1 the backend publishes typed API schemas plus a demo portfolio fixture; the UI lane builds every page against it, so UI and backend proceed in parallel and meet in S4.

**Critical-path rule.** If the money core slips more than a week, move Should items and analytics polish out rather than adding agents to the money core.

## Definition of Ready

An issue may enter a sprint when:

- [ ] It is linked to its epic and requirement
- [ ] Acceptance criteria are written as checkboxes
- [ ] A test plan is stated (golden file for anything touching money)
- [ ] It has an out-of-scope line
- [ ] It is size S or M (L gets split first)
- [ ] Blocking issues are done
- [ ] It is labelled `agent-ready` only if all of the above are true and nothing needs the maintainer's judgment mid-task

## Definition of Done

An issue may close when:

- [ ] Every acceptance criterion is met
- [ ] Tests are added and passing; golden files are updated only with a stated reason
- [ ] CI is green; Codex findings are resolved or answered
- [ ] Docs or an ADR are updated when behaviour or architecture changed
- [ ] It was merged by the maintainer through a pull request
- [ ] A three-line note is on the issue: what changed, how to see it, anything left

## Cadence

| When | What |
| --- | --- |
| Each work session | One task start to finish; end with a 3-line comment on the issue: done, next, blocked |
| Every Friday (30 min) | Merge or close open PRs, triage new issues, check the sprint goal, write the build-in-public note |
| Every 2 weeks (45 min) | Sprint planning: pull Ready issues up to capacity; demo to one or two design partners |
| Each gate (1 hour) | Gate review against the exit criterion, tag a release (v0.1, v0.2 …), update `ROADMAP.md`, 3-bullet retro |
| Monthly (1 hour) | Refresh the roadmap and decisions log; re-estimate remaining sprints |

## Program risks and dependencies

| Dependency or risk | Needed by | If late |
| --- | --- | --- |
| Employment IP check, LLC | S0 | Repo stays private; no outside contributors |
| Design-partner broker files (Schwab, IBKR, Fidelity) | End of S1 | M1 gate tested only on the maintainer's own accounts |
| Massive options plan priced and active | Start of S3 | Options marks missing; options P&L slips to S4 |
| Single human reviewer | Ongoing | Cap stays at 3 lanes; drop to 2 if PRs wait more than 2 days |
| Desk and Breadth demands on the maintainer's time | Whole MVP | Feature freeze on both; security fixes only |
| IBKR terms for third-party MCP use | Before S8 | E13 waits for v1; Flex import remains |
| ETF holdings data source | v1 planning | Look-through and sector targets on ETFs stay approximate |
| CUSIP licensing (CGS) | Before commercial launch | Hosted version shows only user-provided identifiers |
| Holiday weeks (Dec 21 – Jan 1 falls in S2) | S2 | S2 goal shrinks to FIFO lots on Schwab; identifiers move to S3 |

## Rules for not losing track

1. If it is not in an issue, it does not exist. Ideas go to Discussions or the backlog.
2. At most two issues in progress at once. Finish before starting.
3. Every session ends with a note on the issue, so the next session (yours or Claude's) picks up exactly there.
4. Decisions get an ADR or a `needs-decision` label, never a mental note.
5. The Friday review happens even in a light week.
