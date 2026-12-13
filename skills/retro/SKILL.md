---
name: retro
description: Conduct a retrospective on recent sessions, agent-dispatch runs, or PRs to upgrade deterministic guardrails, CODING_STANDARDS.md, and lean agent docs. Not for debugging a single failure (use /diagnose).
disable-model-invocation: true
---

# Retro (Environment & Guardrail Improvement)

Inspect recent session transcripts, Run Directory logs, Git history, or PR review findings. Rank recurring mistakes by frequency, cost, and the risk of false positives.

## Inverted Pyramid

Choose the first level that prevents the demonstrated mistake at a reasonable cost.

1. **Architecture** makes the unsafe or incorrect path unavailable.
2. **Types** make invalid inputs and states unrepresentable.
3. **Actionable Lint or CI Check** catches a mechanical violation and tells the author where and how to fix it.
4. **Behavior Tests** protect an observable contract at its public seam.
5. **Docs Last** records judgment calls and context the earlier levels cannot enforce.

Prove each new deterministic check detects a real past mistake. Run it against the original revision or replay the actual failure as a fixture. Record the targeted failure on the broken case and the pass on the fixed case.

## No-Prose Audit

1. Inventory agent-doc bytes by file and total for the audit scope, including applicable host rules, `AGENTS.md`, skills, and their references.
2. Move mechanical rules to deterministic checks and prove them against past mistakes. Delete duplicate prose where configuration or verified checks already enforce the rule.
3. For disputed prose, ablate the specific passage. Give fresh sessions the same representative task with and without the passage, then compare behavior against the same success criteria. Keep the smallest wording that changes the outcome. Record byte totals before and after.

Reduce **context load** by keeping entrypoints short and linking to one authoritative reference with a cue for when to open it. Reduce **cognitive load** by giving retained instructions one clear action, its trigger, and any necessary exception. Use glossary terms and put detailed examples where the relevant task will find them.

## Applying Approved Governance Changes

- Apply approved edits to Protected Paths interactively or on a dedicated ticket with Authorized Gate/Test Changes.
- Run the repository's verification command, `make verify` for `agent-workflow`.

## Output
Present ranked candidates with the past failure, proposed control, and verification evidence. Apply the approved changes.
