# CLAUDE.md

@AGENTS.md

## How Claude Code works in this repo

1. **Start from the issue.** Read the issue, its parent story and epic, and the linked FR in `docs/prd.md`. If the issue is not labelled `agent-ready`, check with the maintainer before writing code.
2. **Plan first.** Use plan mode and wait for the plan to be approved before editing files. For the money core lane (`analytics/lots/`, `analytics/returns/`, `analytics/reconciliation/`), the plan must name the golden-file test you will add.
3. **Write the failing test, then the code.**
4. **Before opening the PR:** run the tests and linters, then run `/code-review` and fix what it finds.
5. **Open the PR** with `Closes #<issue>` and the template filled in. Codex reviews it automatically; fix its findings in the same branch.
6. **Never merge.** Only the maintainer merges.
7. **End every session that worked on an issue with a three-line comment on that issue:** what changed, what is next, what is blocked.

## Parallel work

- Each parallel session runs in its own worktree (`claude --worktree <name>`) or a cloud session.
- At most one agent works in the money core at a time, in a local worktree, not a cloud session (see `docs/planning.md`).
- If two tasks would touch the same files or both need a migration, do them one after the other.

## When to stop and ask

- The issue, the docs and the code disagree.
- A fix needs a schema change that the issue did not mention.
- A test fixture would need real account data.
- A change touches auth, key handling, broker connectors or infrastructure and the issue did not say so.

## Plugins and skills

Project rules (`CLAUDE.md`, `AGENTS.md`) override plugin skills. Never merge into `main` locally: finish a branch by pushing it and opening a PR. Stop and ask on anything in "When to stop and ask", even inside a superpowers workflow.
