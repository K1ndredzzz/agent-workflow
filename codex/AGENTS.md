# Global Engineering Rules

Repository-local instructions take precedence.

- **Interactive Planner**. Use `agent-dispatch` from Antigravity or Codex CLI for authorized ticket work. Use feature branches. Require an explicit user request for `git push`, direct changes to `main` or `master`, or deployment.
- **Headless work**. In `AGENT_DISPATCH_CHILD=1` sessions, use the supplied Agent Brief or review task and redacted Baseline Standards in the assigned worktree. Leave commits and Draft PR Delivery to the orchestrator. Nested `agent-dispatch` calls are blocked.
- **Implementation**. Make the smallest complete change. Report independent issues separately. For runtime changes, demonstrate a failing test at the public seam before the fix and preserve assertion strength.
- **Repository context**. For interactive work, read applicable `CODING_STANDARDS.md`, `CONTRIBUTING.md`, `GLOSSARY.md` (or `GLOSSARY-MAP.md`), and active ADRs. Redact secrets from reports and keep them out of commits. Define the threat model and non-goals before designing guardrails.
- **Review convergence**. Start with a read-only audit of the requested diff for accidental bugs, regressions, false positives, and leaks. Include a reproduction and realistic non-adversarial trigger for every P0/P1. On round two, verify prior fixes and inspect their diff for regressions. Return `APPROVE (no changes needed)` when no in-scope P0/P1 remains. Escalate unresolved P0s after round two. If heuristic workarounds add more than 30 net lines across both rounds, propose simplification, a deterministic tool, or a documented limitation. Follow `skills/dispatch/references/review-convergence.md` in the `agent-workflow` checkout.
