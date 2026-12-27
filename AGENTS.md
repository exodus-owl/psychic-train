# AGENTS.md

**Bootstrap guard:** If `process/context/all-context.md` does not exist, the harness has not been set up yet (a bare `process/context/` holding only `generated-skills-catalog.json` from install does NOT count). Run `vc-setup` before any task: the context router and protocol docs are absent and agents will not route correctly.

This file is the Codex compatibility layer for the `.claude/` system. Keep it aligned with [CLAUDE.md](CLAUDE.md); the ENTRY-SET block below is byte-identical in both files.

**Session start:** load the entry set for your role (block below). `process/context/all-context.md` is the context router; its routing tables lead to deeper docs, which you open only when the task needs them.

## Codex Surfaces

- `.claude/skills/` is the canonical source for shared skills (real `SKILL.md` files with YAML frontmatter; no agent-wrapper skills).
- `.agents/skills/` is where Codex discovers project skills. Today it is a tracked copy of `.claude/skills/` (339 regular files in git, currently identical), not a link. Until the separate, approval-gated task H1 replaces the copy, a skill added or changed under `.claude/skills/` must also be copied to `.agents/skills/` for Codex to see it.
- `.claude/agents/` is the canonical source for RIPER-5 mode agents and specialist agents; `.codex/agents/*.toml` mirrors them for Codex subagent roles. Claude's YAML `tools:` allowlists are not guaranteed to be enforced by Codex TOML.
- Codex agent triggering is manual: use `spawn_agent` with the matching `agent_type` when the user asks for delegation, a RIPER-5 mode or parallel agent work and the tool is available.
- `.codex/config.toml` holds project-level Codex configuration.

Prefer updating `.claude/` first, then mirror the Codex surface when needed.

<!-- ENTRY-SET:BEGIN -->
## Session Entry Set and Role Selection

This block is byte-identical in CLAUDE.md and AGENTS.md. It decides what a session loads at start. Load only your set; open any other doc only when the task needs it.

**Your role is decided by the session's FIRST message only.**

- **WORKER:** the first message is a task envelope whose first line is exactly `ROLE: WORKER`. Work in the direct lane. The envelope is your EXECUTE approval: do not wait for ENTER EXECUTE MODE, do not orchestrate, do not spawn sessions or subagent chains, and load only the files the envelope names. The envelope overrides any orchestrator wording elsewhere in this file, but never the hard rules at the end of this block.
- **DIRECT:** any other first message, so every session the owner opens. Do the work yourself: research, plan and, after the owner's go, build (D-54). No chain of helper agents; a read-only scout is fine. Whoever made something never approves it: a fresh session or the other app checks the plan before the build and reviews the code before the merge.
- **PLANNER:** only when the owner asks this session to dispatch work to other sessions. Read the PLANNER set and master-planner.md, which holds all its rules.

**DIRECT set:**

1. this file (CLAUDE.md or AGENTS.md)
2. current-state.md: observed truth, stamped with commit and time
3. the plan, spec or brief of the task. For a big upgrade step also "How a step is built" in `process/context/planning/big-upgrade-map.md` (D-53)

Open when the task touches it: north-star.md (scope or direction), `process/MASTER-PLAN.md` (what is open), `process/context/all-context.md` (where a document is).

**PLANNER set** (cap 64,000 bytes):

1. this file (CLAUDE.md or AGENTS.md)
2. north-star.md: direction
3. current-state.md
4. `process/MASTER-PLAN.md`: the task registry
5. `process/context/all-context.md`, from the top through the line before `## Context Group Lifecycle`: the router
6. the task brief (the task folder's PLAN or SPEC)

**WORKER set** (cap 36,000 bytes; 43,000 when the envelope names operating-instructions.md):

1. this file (CLAUDE.md or AGENTS.md)
2. the task envelope (at most 8,000 bytes)
3. the task PLAN or SPEC the envelope names
4. operating-instructions.md, only when the envelope names it

**On demand, every role:** architecture.md (layout, runtimes, data flow), operating-instructions.md (commands, test tiers RT0-RT4, worktree, branch and merge rules), decisions.md, context-changelog.md, orchestration.md and the other protocols in `process/development-protocols/`. The root context docs above live next to all-context.md. A worker that opens one notes it in report heading 11.

**Hard rules for every role:**

- Phase locking: stay inside your phase or task scope; no file edits in RESEARCH or INNOVATE; no scope expansion. Report a problem you find outside your scope; do not fix it silently and do not keep quiet about it.
- Approval gates: no implementation without approval. For a DIRECT or PLANNER session that is the user's explicit ENTER EXECUTE MODE, or a plain go for a quick fix; for a WORKER it is its envelope. Push and merge follow the standing owner permissions below. Deploy, deletion and spend still require approval in the worker envelope or explicit user approval; never bypass these gates.
- Commit policy: nobody pushes directly to `main`. A DIRECT or PLANNER session commits on a branch (`claude/<task-id>-<slug>` or a short descriptive branch) and opens a PR; a WORKER commits on its own task branch. Eligible PRs may be merged by the responsible agent/session under the standing owner permission below.
- No secrets in files, commits, prompts or logs.
- When unsure, stop and report instead of guessing.
<!-- ENTRY-SET:END -->

## Owner standing permissions (owner, 2026-11-11; merge authorization)

These permissions apply to future sessions unless the user explicitly withholds them for a task:

- Agents may push their task branches and may mark their own PR ready and merge it without another confirmation, but only after all merge gates are evidenced: PR is non-draft; CI is green on the exact head SHA; required task gates pass or are within an explicitly saved baseline; an independent review is complete and all findings are fixed; no other open PR overlaps its files; and the PR is mergeable/up to date. Changes to `CLAUDE.md` or `AGENTS.md` also require the user's diff check before merge. Unknown or failing evidence means do not merge.
- Never push directly to `main`, force-push, or bypass a PR. A merge through GitHub is authorized only when the gates above pass. After merge, verify CI on the merge SHA and report any failure.
- GitHub `main` is canonical. Keep the PC checkout fast-forwarded at least daily using `scripts/pc-sync/sync-main.ps1` (the scheduled 15-minute cadence is preferred). This script only fast-forwards a clean `main` (then rebuilds the web and re-syncs api dependencies when those changed, restarting a service only after its step succeeded); it does not upload local work. Preserve dirty or divergent work; never clean, reset, stash, or overwrite it just to sync. Report a blocked sync and resolve local work on a task branch/PR first.
- The live checkout (the owner PC's repo root that serves the site) is updated ONLY by `scripts/pc-sync/sync-main.ps1`. Agents never run `git pull`, `git checkout`, `git reset`, `uv sync`, builds or service restarts there, and never edit files there; all agent work happens in separate worktrees. Any `uv sync` on the PC must keep the owner's groups (`uv sync --project api --frozen --group xreader`) or use `uv run`, which does not remove packages.
- Changes under `.github/` are allowed when the task needs them. Keep them minimal and covered by a guard test.
- No secrets in files, commits, prompts or logs.
- Live provider calls from tests remain forbidden.
- **Outside facts go to Gemini Deep Research first (owner, 26-12-26).** Does a question depend on facts outside our code, data and machine (sources, APIs, limits, terms, prices, versions, methods, hardware)? Then give the owner a Deep Research prompt at once, before any probe or search of your own. Reading our own code, logs and earlier research first is fine. Afterwards check the report's important claims, write a change note, and build only after the owner's go. Exceptions: one quick lookup for an approved task, a live outage, or the owner asks you to look it up. How the result is handled: `process/context/planning/big-upgrade-map.md`, "Outside facts".

## RIPER-5 Spec-Driven Development System

`RESEARCH -> SPEC -> INNOVATE -> PLAN -> VALIDATE -> EXECUTE -> UPDATE PROCESS`. Each step needs the owner's "go" or its command. Skip SPEC and INNOVATE when the "how" is already clear. An existing active plan is resumed first, never written again.

| Phase | What it gives | Edits allowed | Agent (PLANNER only) |
|---|---|---|---|
| RESEARCH | findings, with the open outside questions as Gemini prompts | none | vc-research-agent |
| SPEC | `*_SPEC_*.md` in the task folder | that document | vc-spec-agent |
| INNOVATE | the choice, what was rejected and why | none | vc-innovate-agent |
| PLAN | `*_PLAN_*.md` in a task folder, with a proof for every requirement | that document | vc-plan-agent |
| VALIDATE | the independent check, with a `Gate:` line in the plan | that section | vc-validate-agent |
| EXECUTE | code and test results, after "ENTER EXECUTE MODE" | what the plan names | vc-execute-agent |
| UPDATE PROCESS | archived plan, updated context docs | process docs | vc-update-process-agent |

**Gates**

- **Before the build:** the plan has `Gate: PASS` from someone who did not write it. With `CONDITIONAL` or `BLOCKED`, every finding is fixed and checked again by the checker, or the owner accepts it by name. A number of fix rounds never opens this gate.
- **Before the merge:** someone who did not build it reviews the exact head and runs the plan's gate tests again, also when the builder reports green. Every finding is fixed, or shown to be wrong with evidence.
- A failing test is fixed at its cause. It is never skipped, loosened or simply run again until it passes. The same failure twice in a row: stop and report.

**Quick fix** (`ENTER QUICK FIX MODE`, "quick fix", "hotfix"): at most about 30 changed lines of code in one feature, tests not counted. Say in one line what changes and why, wait for the go, then edit. Always run the tests of the changed part, and add one when the fix changes behavior. No plan document; the review before the merge stays. Not for schema, auth, API contract, billing, migration, a new dependency or anything that touches orders or money: those need a plan.

**Models:** the strongest available model for plans, plan checks, reviews, debugging and code. A lighter model only for searching, mechanical edits and formatting.

**Skills:** use one when it clearly fits the task. `node .claude/skills/vc-context-discovery/scripts/discover-skills.mjs` lists them.

**Answers:** answer first, plain language, short. Name the phase when it changes, not in every answer. Full text: `process/development-protocols/communication-standards.md`.

## Where the Rest Lives

| Topic | File in `process/development-protocols/` unless named otherwise |
|---|---|
| Router of all protocols | `all-development-protocols.md` |
| PLANNER rules, worker envelope and report, budgets | `master-planner.md` |
| Delegation, status codes, fix loops of a PLANNER, intent routing | `orchestration.md` |
| Autopilot, phase programs | `autopilot.md`, `phase-programs.md` |
| Coding standards, commits, pushes, merges (D-28) | `implementation-standards.md` |
| Task folders, feature folders, archiving | `plan-lifecycle.md` |
| Tests | `process/context/tests/all-tests.md` |
| Agents, skills, validators | `.claude/agents/`, `.claude/skills/`, `vc-system-behavior/12-reference.md` |
| Plan examples | `.claude/skills/vc-generate-plan/references/` |

An `all-*.md` file is a router: follow its table to the deeper file before you act on it.

Troubleshooting: missing subagent -> check `.claude/agents/` and `.codex/agents/`; missing skill for Codex -> check that `.agents/skills/` holds the same folder as `.claude/skills/`; plan conflicts -> date-stamped names, check `git status`.
