---
name: retro
description: Conduct a retrospective on recent sessions, agent-dispatch runs, or PRs to upgrade deterministic guardrails, CODING_STANDARDS.md, and lean agent docs. Not for debugging a single failure (use /diagnose).
disable-model-invocation: true
---

# Retro (Environment & Guardrail Improvement)

Read primary sources for the target session (transcripts, Run Directory logs, Git history, or PR review findings). Assume every contributor is an agent that sees only the files it opened, copies the nearest example, and takes the shortest path that compiles. Design the repo so a change that looks right from one file is right for the whole repo.

## Where to Look

Scan for recurring mistakes and environment friction across seven lenses:

- **Navigation:** hidden file dependencies or slow discovery that a short navigation pointer would fix.
- **Automated checks:** mistakes a linter, type check, test, or CI hook should have caught (including existing checks that sit unwired).
- **Coding standards:** classify first — mechanical violations get a deterministic check; reserve `CODING_STANDARDS.md` for genuine judgment calls enforced at review (where context pressure is lowest).
- **Global `AGENTS.md`:** bloated always-on instructions that belong in checks, `CODING_STANDARDS.md`, or on-demand skills.
- **Tool economy:** expensive or token-heavy CLI/MCP calls that can be streamlined.
- **No-ops:** steering prose that does not change agent behavior.
- **Information access:** missing logs, read-only diagnostics, or runtime visibility that blocked the agent.

## Inverted Pyramid

Choose the highest level that prevents the demonstrated mistake at a reasonable cost:

1. **Architecture** — give each state one owner and each task one supported way; delete old paths an agent would copy.
2. **Types** — make invalid inputs and states unrepresentable.
3. **Actionable Lint or CI Check** — catch mechanical violations with an error that names the file, type, or function to use instead.
4. **Behavior Tests** — protect an observable contract at its public seam.
5. **Docs Last** — record only irreducible judgment calls; nothing fails when an agent skips prose.

Prove each new deterministic check fails on a real past mistake (original revision or replay fixture) and passes on the fix.

## No-Prose Audit

1. Inventory agent-doc bytes by file and total across host rules, `AGENTS.md`, skills, and references.
2. Move mechanical rules to proven checks and delete duplicate prose completely.
3. For disputed prose, ablate the passage on a representative task with fresh sessions and keep only wording that changes the outcome. Record bytes before and after.

## Applying Approved Changes

- Apply approved edits to Protected Paths interactively or on a dedicated ticket with Authorized Gate/Test Changes, then run the repo's verification command (`make verify` for `agent-workflow`).
- Present ranked candidates with the past failure, chosen level (and why a higher level did not work), and verification evidence. Apply what the user approves.
