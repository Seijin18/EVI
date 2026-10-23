# EVI — Copilot project instructions

EVI is a local-first personal assistant: FastAPI + LangGraph ReAct, Windmill as the
Google-integration hub, WhatsApp via Evolution API, Telegram.

**The full project rules live in [`CLAUDE.md`](../CLAUDE.md) — read it before a
non-trivial change.** This file only adds what is specific to running agents in VS Code.

## Agents

Roles are defined once in [`.agents/roles.yaml`](../.agents/roles.yaml) with their
instructions in [`.agents/roles/`](../.agents/roles), and generated into
`.github/agents/` (Copilot) and `.claude/agents/` (Claude Code) by `./scripts/evi-agents`.

| Role | Tier | Use for |
|---|---|---|
| `planner` | deep | proposing an OpenSpec change (proposal/design/tasks) |
| `coder` | standard | code + tests for one task, until its `Verify:` passes |
| `reviewer` | deep | correctness/security review of a diff |
| `committer` | fast | staging exact paths and creating one local commit |
| `explorer` | fast | locating code (read-only) |
| `test-runner` | fast | running `Verify:`/gates and reporting pass/fail |

Never edit `.github/agents/` or `.claude/agents/` by hand — edit `.agents/` and run
`./scripts/evi-agents`. CI fails with `--check` when the generated files are stale.
See [`docs/agents.md`](../docs/agents.md).

## Planning

This project uses OpenSpec (`openspec/`). Read [`openspec/AGENTS.md`](../openspec/AGENTS.md)
and [`openspec/config.yaml`](../openspec/config.yaml) before proposing anything.
**One active change at a time** — `openspec list` must be empty before
`openspec new change <slug>`. `openspec/specs/` is the source of truth, not
`Progress.md` or `README.md`.

## Verification

```bash
PYTHONPATH=agent python3 -m pytest tests/unit -q   # Tier 1
./scripts/evi-test smoke                            # Tier 2 offline
openspec validate --specs
ruff check agent/ --select E,W,F --ignore E501
```

Never run `scripts/*-verify.sh` or any `--live-*` flag: they touch real accounts and
data. Behaviour changes only close with
`./scripts/evi-sim run --tag critical --repeat 3 --llm fill` green.

## Commits

Commit proactively when a coherent unit of work is verified (a finished `tasks.md`, a
fixed-and-verified bug). **Never `push`** without an explicit request. Follow the
`git log` style: `feat(escopo):`, `fix(escopo):`, `test:`, `docs:`, `chore:`.
