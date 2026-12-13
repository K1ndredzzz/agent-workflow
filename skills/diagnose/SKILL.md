---
name: diagnose
description: Read-only root-cause investigation for bugs, test failures, crashes, or regressions. Produces a verified Root Cause Report and proposes creating a Linear Bug ticket without editing production source code. Not for implementing fixes (use /dispatch) or broad library research (use /research).
disable-model-invocation: true
---

# Diagnose (Root Cause Investigation)

Investigate failures rigorously and stop at a verified root-cause report. **Do not edit production source code**—actual TDD fixes belong in `/dispatch`.

## Allowed Side Effects & Environment Discipline
- Run read-only inspection commands, isolated unit/integration tests, and minimal repro scripts written under `/tmp/repro-<slug>/`.
- Verify test/repro commands point to isolated local/test data—never mutate production databases, external services, or tracked repo files.

## Process

1. **Reproduce tightly**. Run an existing test or build a minimal repro under `/tmp/repro-<slug>/`. Capture the command, triggering conditions, and expected and observed behavior. For production-only failures, use observed runtime evidence such as a trace or correlated logs from the failing path. Delegate large log reviews to a read-only subagent when authorized.
2. **Prove the root cause before drafting an Agent Brief**. Trace the failing code path and consult recent `git log` for regressions. Require a failing reproduction test or observed runtime evidence that ties the symptom to the proposed cause. If the evidence cannot establish that link, report **Insufficient Evidence** and name the exact reproduction, logs, or instrumentation needed.
3. **Redact secrets**: Strip tokens, API keys, passwords, and private headers before printing or writing to Linear.
4. **Deliver a Root Cause Report formatted as an Agent Brief** (compatible with [dispatch/references/agent-brief.md](../dispatch/references/agent-brief.md)):
   - Include: `Symptom`, `Reproduction`, `Root Cause (with evidence)`, `Blast Radius`, followed by `## What to Build`, `## Key Interfaces & Contracts`, `## Touches`, `## Testing Seam & Acceptance Criteria`, `## Authorized Gate/Test Changes`, and `## Out of Scope`.
5. **Next-Step Router**:
   - Ask whether to publish this as a Linear Bug Issue (via global `linear` MCP, matched to this repo's Linear Project, initial state **`Backlog`** so `frontier` does not auto-run it before your review).
   - Once approved and moved to `Todo` with label `agent-ready` (or explicitly named), recommend **`/dispatch <ID>`** (or **`/slice <ID>`** for multi-module fixes).
