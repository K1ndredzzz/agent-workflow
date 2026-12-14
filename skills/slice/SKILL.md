---
name: slice
description: Break a Linear Spec or settled design into small, end-to-end verifiable vertical slices with durable Agent Briefs and native Linear blockedBy edges. Use after /spec or directly after /grill for small clear features. Not for executing tickets (use /dispatch).
disable-model-invocation: true
---

# Slice (Vertical Tickets -> Linear)

Use `/slice` in Antigravity or `$slice` in Codex CLI to decompose a Parent Spec or settled design into end-to-end verifiable vertical slices. Publish the linked child issues via the interactive host's configured Linear MCP.

## Global Linear Convention
Resolve Team (from `list_teams`) and Project (from `.linear-project` or git repo name match in `list_projects`) automatically.

## Process

### 1. Gather context
Use current conversation context, or if given a Linear issue ID (e.g., `K1N-10`), fetch it via `get_issue` + `list_comments`. Respect `GLOSSARY.md` and active `docs/adr/`. Identify prefactoring slices first ("make the change easy, then make the easy change").

### 2. Draft vertical slices
- Each slice cuts a narrow, **end-to-end verifiable** path across all required layers (schema -> logic -> API/UI -> seam test), targeting roughly **1 public seam, 1–3 modules, and <= ~400 lines of diff** so a fresh headless worker finishes reliably.
- **Wide refactor exception**: sequence mechanical repo-wide refactors as **expand -> migrate batches -> contract** so checks stay green at every slice.
- Declare **blocking edges** (`Blocked by`) only for genuine technical gates. When a docs or skill slice documents new CLI flags, defaults, or installer behavior introduced by sibling code slices, mark it `Blocked by` those code slices rather than running parallel in Wave 1 so it documents the final behavior once without transitional sediment.
- Declare **`Touches`** (module/resource-level, e.g., `migrations`, `src/routes`, `package.json`, `auth`) so `agent-dispatch` knows which parallel slices share hot files. Before marking slices parallel, audit shared composition roots (e.g., app entrypoints, DI containers, root build files) for hidden overlap, and explicitly list tempting adjacent modules in each brief's **`## Out of Scope`** to prevent scope creep.

### 3. Confirm breakdown (1 round)
Present a compact table: **# | Title | Blocked by | Touches | Deliverable**. Wait for user confirmation before publishing.

### 4. Publish to Linear (graph-first, then open to `Todo`)
1. Create tickets in topological order (blockers first) via `save_issue` with `parentId` (when slicing a Spec), `project`, native **`blockedBy`** relations, and initial state **`Backlog`** while building the dependency graph (so no partial graph is picked up mid-publish).
2. Each ticket description **must** follow [dispatch/references/agent-brief.md](../dispatch/references/agent-brief.md).
3. Read back all created tickets to verify `parentId`, `project`, and `blockedBy` edges are intact, then transition **every slice in the completed graph** (both unblocked and blocked slices) to state **`Todo`** with label **`agent-ready`**. Dependencies are gated by `blockedBy`, so downstream waves unlock automatically once upstream PRs merge and reach `Done`. Leave the Parent Spec issue in `Backlog` with label `spec`.

### 5. Completion & Next-Step Router
Print the Linear IDs, dependency graph, and immediately runnable **Frontier Wave**. Recommend `/dispatch` in Antigravity or `$dispatch` in Codex CLI (`agent-dispatch spec <PARENT_ID>`, `agent-dispatch run <ID>`, or `agent-dispatch frontier`). Start dispatch only when the user explicitly requests it for that scope.

Before selecting `--worker` or `--reviewer`, use `agent-dispatch models` to compare models and resolved routes. If work is already dispatched, use its CLI resume commands on either host and include Antigravity conversation links when available. [Model routing](../dispatch/SKILL.md#model-routing) · [Session handoff](../dispatch/SKILL.md#session-handoff)
