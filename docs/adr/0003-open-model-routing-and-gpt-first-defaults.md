---
status: accepted
---

# ADR-0003: Open Model Routing, GPT-First Dynamic Defaults, and L3 `models` Extraction

Static Harness model allowlists break whenever new models ship, misclassify multi-vendor models hosted behind a single CLI (such as Anthropic models served via `agy`), and route every default Two-Axis Review to scarce Antigravity (`agy`) quota despite abundant GPT subscription capacity. Consequently, `agent-dispatch` will adopt open `<harness>:<model>[@<effort>]` pass-through with minimal CLI-injection hygiene, dynamically discover and prefer the latest available GPT models for default Workers and cross-family Two-Axis Review, and extract a dedicated L3 `agent_dispatch/models.py` module.

## Decision

1. **Open Pass-Through with Convenience Aliases**:
   - Keep `HARNESS_ALIASES` purely as optional convenience shortcuts and static fallbacks rather than a blocking allowlist.
   - Accept any non-empty `<harness>:<model>[@<effort>]` for supported Harnesses (`codex`, `agy`, `opencode`, `pi`) after rejecting whitespace, control characters, and leading `-` flag-injection tokens.
   - Classify `HarnessSpec.vendor` from the model identifier first (`claude`/`opus`/`sonnet`/`haiku` -> `anthropic`, `gemini` -> `google`, `gpt`/`o1`/`o3`/`o4`/`codex` -> `openai`, `deepseek` -> `deepseek`), falling back to the Harness name only when unrecognized.
   - Pass explicit `@<effort>` through to the target Harness CLI; omit the effort flag when an explicit literal model spec leaves `@<effort>` unset so models without `xhigh` or with custom defaults are never broken.
2. **GPT-First Dynamic Discovery & Cross-Family Default Review**:
   - Discover available GPT models dynamically in priority order: (a) `${CODEX_HOME:-~/.codex}/models_cache.json` (`visibility == "list"`, excluding `*-reserve`, ranked by ascending positive `priority` then descending numeric version tuple), (b) live fallback parsing `opencode models` / `pi --list-models`, and (c) static fallback `("gpt-6.3-astra", "gpt-6.2-sol")`.
   - Resolve dynamic shortcuts (`latest`/bare Harness -> rank #1 GPT; `astra` -> latest `*-astra`; `sol` -> latest `*-sol`) and provide a read-only `agent-dispatch models` discovery subcommand.
   - Default Worker selects rank #1 latest GPT on `codex`; default Two-Axis Review (when `--reviewer` is omitted, and for standalone `review`) selects a distinct GPT family on `codex` (`--sandbox read-only`), consuming zero `agy` quota unless the operator explicitly requests `--worker agy:...`, `--reviewer agy:...`, or sets `AGENT_DISPATCH_WORKER` / `AGENT_DISPATCH_REVIEWER`.
3. **Acyclic L3 Layer Refinement to ADR-0002**:
   - Extract `HarnessSpec`, spec parsing, model discovery, and default routing into a dedicated L3 module `agent_dispatch/models.py` (allowed imports: `L0–L2`, i.e., `config`, `secrets`, `process`).
   - Amend ADR-0002's L3 rule to permit a single acyclic intra-layer edge `harness -> models` (`harness` allowed imports: `L0–L2 | {"models"}`), mirroring ADR-0002's L4 `gates -> review -> publish` chain while keeping `agent_dispatch/harness.py` comfortably under `CS-3`'s 600-line limit.
4. **Bidirectional Orchestration with Dual-Host Explicit-Only Skills**:
   - Install the full workflow skill roster to both Antigravity and Codex CLI, relying on native explicit-only invocation metadata (`disable-model-invocation: true` in `SKILL.md` and `policy.allow_implicit_invocation: false` in `agents/openai.yaml`) alongside runtime `AGENT_DISPATCH_CHILD=1` and disabled headless Codex Linear MCP to keep idle sessions and headless workers at zero skill-context overhead.

## Considered Options

- **Open pass-through + GPT-first cross-family default + L3 `models.py` (chosen)**: Eliminates manual allowlist churn when new models release, protects scarce `agy` quota while preserving independent fresh-context review across distinct GPT model families, keeps `harness.py` cohesive (`<= 600` lines), and preserves zero third-party dependencies (`CS-1`).
- **Maintain a static model allowlist and mandatory cross-vendor `agy` default reviewer (rejected)**: Breaks on every model release, rejects Anthropic models already exposed by `agy models`, and exhausts scarce `agy` quota on routine runs.
- **Pre-validate every model argument online before execution (rejected)**: Adds startup latency, fails offline and in isolated tests, and breaks for Harnesses lacking a uniform live model-list command; `agent-dispatch models` provides on-demand discovery instead.
- **Pack model discovery and routing directly into `agent_dispatch/harness.py` (rejected)**: `harness.py` sits near `CS-3`'s 600-line cap; adding discovery and ranking would breach module-size limits and mix catalog policy with subprocess protocol parsing.

## Consequences

- `GLOSSARY.md` updates **Two-Axis Review** from mandatory `cross-vendor` to independent fresh-context evaluation (`cross-model or cross-vendor`).
- `tests/test_architecture.py` updates `ALLOWED_IMPORTS` to register L3 `models` and `harness -> models` while keeping the DAG strictly acyclic.
- Operators retain full freedom to pass explicit `--reviewer agy:...` or `--worker agy:...` (including Gemini or Claude models on `agy`) whenever cross-vendor diversity justifies `agy` quota spend.
- **Known limitation (read-only discovery boundary)**: `agent-dispatch models` strips host credentials (`role="probe"`), avoids writing to the dispatch cache, and runs live CLI probes in an isolated empty temporary `cwd` so repository files cannot be migrated. Consistent with `ADR-0001` (no OS mount sandboxing), third-party Harness CLIs (`pi`, `opencode`, `agy`) remain responsible for their own user-profile or runtime caches under `$HOME` / `TMPDIR`.
