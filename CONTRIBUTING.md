# Contributing to finWorkHorse

Thanks for your interest. The repository is private during setup; this guide applies once it opens.

## Ways to help

- **Broker CSV templates.** Add or fix an import template for your broker. Use the "Broker template" issue form, and attach only anonymized sample rows.
- **Docs and tests.** Issues labelled `good first issue` have clear acceptance criteria.
- **Ideas and questions** go to GitHub Discussions, not issues. Good ideas are promoted to issues during the weekly triage.

## Before you start

1. Comment on the issue to say you are working on it, so two people do not do the same work.
2. Read [AGENTS.md](AGENTS.md). Its rules apply to people as well as AI agents, especially: no floats for money, tests first for money logic, brokers are read-only, and no real account data in fixtures.
3. Sign the [Contributor License Agreement](CLA.md). The CLA bot asks on your first pull request.

## Development setup

The skeleton lands in sprint S1. Setup instructions will be added here then (`make dev`, `make test`).

## Pull requests

- One issue per pull request, ideally under about 400 changed lines.
- Branch name: `<epic>/<short-task>`, for example `e2/schwab-dividend-rows`.
- The PR body says `Closes #<issue>` and completes the checklist in the template.
- CI must be green. Every PR gets an automated Codex review and a maintainer review.
- Changes to money logic need a golden-file test. Changes to golden files need a stated reason.
- Update docs in the same PR when behaviour changes.

## Reporting bugs

Use the Bug issue form. Include the version, how you run it (self-hosted or hosted), and steps to reproduce. Remove account numbers and personal data from any file or screenshot.

Security problems are not bugs to file in public: see [SECURITY.md](SECURITY.md).

## Code of conduct

Everyone taking part follows the [Code of Conduct](CODE_OF_CONDUCT.md).
