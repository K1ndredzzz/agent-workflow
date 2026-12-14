# Local Multi-Agent Workflow (`agent-workflow`)

Version-controlled custom engineering skills, global Antigravity/Codex rules, and the cross-harness `agent-dispatch` orchestrator.

## Install / Relink

```bash
./install.sh
```

The installer creates the following links. Existing matching links keep their inode. Conflicting files or links receive timestamped backups outside discovery roots (`AGY_PLUGINS_BACKUP_DIR`, `AGENT_SKILLS_BACKUP_DIR`, `CODEX_SKILLS_BACKUP_DIR`).

- `skills/*` -> `/root/.agent/skills/*` and `/root/.codex/skills/*` (all 13 explicit-only skills: `grill`, `spec`, `slice`, `dispatch`, `diagnose`, `research`, `retro`, `handoff`, `create-verify`, `sharpen`, `reframe`, `bro`, `in-your-own-words`, each declaring `disable-model-invocation: true` and `agents/openai.yaml` `allow_implicit_invocation: false`)
- `agy/plugin` -> `/root/.gemini/config/plugins/agent-workflow` (global Antigravity engineering & dual-agent review convergence rules)
- `codex/AGENTS.md` -> `/root/.codex/AGENTS.md` (matching global Codex rules)
- `bin/agent-dispatch` -> `/usr/local/bin/agent-dispatch`

When overriding installation paths, keep `AGENT_SKILLS_DIR`, `CODEX_SKILLS_DIR`, and their backup directories separate. You can invoke the installer through a symlink to this checkout.

## Verify

```bash
make verify
RUN_LIVE_LINEAR_TESTS=1 PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest discover -s tests -v
agent-dispatch models
agent-dispatch doctor
agent-dispatch doctor --repo /path/to/repo
```

Unit and end-to-end tests use temporary homes, caches, local Git remotes and simulated harnesses. The opt-in live suite sends GraphQL queries to the official Linear endpoint. `models` lists discovered Harness catalogs and resolved GPT-first defaults; `doctor` checks the current repository, including its verification command and Linear project mapping. Use `--project <name-or-id>` when the repository and its Linear project have different names.

The CLI runs on Linux. The Pi adapter uses `memfd_create` and `/proc` to retain a redacted, resumable session. See [dispatch](skills/dispatch/SKILL.md) for model routing, delivery stages, and recovery.
