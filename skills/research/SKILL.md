---
name: research
description: Evidence-based technical research, large-project fog-of-war mapping (Wayfinder), and codebase architecture audits. Not for active bug debugging (use /diagnose) or settling a clear feature design (use /grill).
disable-model-invocation: true
---

# Research, Wayfinder & Architecture Audit

Select the branch matching the user's request. Delegate heavy reading to read-only subagents so main context stays sharp.

## Branch A — Evidence Research (Read-Only Default)
Use for library evaluation, API/protocol investigation, or technical writing:
1. Dispatch read-only subagent(s) to verify **primary sources** (source code, official docs, specs, benchmarks).
2. Deliver a crisp report: **TL;DR**, **Verified Evidence & Citations**, **Trade-offs / Risks**, and **Recommendation**.
3. Only create a Linear Document if the user asks to persist it.

## Branch B — Wayfinder (Explicit Fog-of-War Planning)
Use **only** when the user explicitly wants to map a large ambiguous effort before grilling:
1. Define the **destination** first.
2. Propose a Linear **Map Parent Issue** (`Backlog`, label `spec`) + child **Decision Tickets** (`Backlog`, titled `[Research] ...`, `[Prototype] ...`, `[Grill] ...`, or `[Task] ...`) linked via native `blockedBy` edges. Wait for confirmation before writing to Linear.
3. Because decision tickets stay in `Backlog` with explicit prefixes (`[Research]`/`[Prototype]`/`[Grill]`/`[Task]`/`[Map]`), `agent-dispatch frontier` will never mis-dispatch them.
4. Resolve ready decision tickets sequentially in the same session (recording settled conclusions and ADRs) until fog clears, then convert settled areas via `/spec` -> `/slice` -> `/dispatch`.

## Branch C — Architecture Deepening Audit (Read-Only)

Use for periodic tech-debt scans or pre-refactor analysis.

1. Scope the audit with recent `git log` history. Start with `git log -n 100 --format= --name-only` and tally changed paths by module. Read `GLOSSARY.md` and active `docs/adr/`, then inspect frequently changed modules first. Focus on observed friction in active code and defer speculative changes to stable modules.
2. Look for shallow pass-through modules, changes that repeatedly span the same files, duplicated logic, and awkward seams. Apply the deletion test to shallow modules by asking where their complexity would go if removed.
3. Rank candidates as **Strong**, **Worth Exploring**, or **Speculative** with evidence of friction, the proposed public seam, and the expected benefit. When a diagram would clarify the trade-off, show the current and proposed dependency or call paths side by side and mark the seam.
4. Take user-selected candidates into **`/grill`** → **`/slice`** → **`/dispatch`**.
