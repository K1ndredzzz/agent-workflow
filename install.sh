#!/usr/bin/env bash
set -euo pipefail
shopt -s extglob  # Strip all trailing slashes before appending .bak.

ROOT="$(dirname -- "$(realpath -e -- "${BASH_SOURCE[0]}")")"
TS="$(date +%Y%m%d-%H%M%S)"

AGENT_SKILLS_DIR="${AGENT_SKILLS_DIR:-/root/.agent/skills}"
AGENT_SKILLS_BACKUP_DIR="${AGENT_SKILLS_BACKUP_DIR:-${AGENT_SKILLS_DIR%%+(/)}.bak}"
AGY_PLUGINS_DIR="${AGY_PLUGINS_DIR:-/root/.gemini/config/plugins}"
AGY_PLUGINS_BACKUP_DIR="${AGY_PLUGINS_BACKUP_DIR:-$(dirname -- "$AGY_PLUGINS_DIR")/plugins.bak}"
CODEX_SKILLS_DIR="${CODEX_SKILLS_DIR:-/root/.codex/skills}"
CODEX_SKILLS_BACKUP_DIR="${CODEX_SKILLS_BACKUP_DIR:-${CODEX_SKILLS_DIR%%+(/)}.bak}"
CODEX_AGENTS_MD="${CODEX_AGENTS_MD:-/root/.codex/AGENTS.md}"
BIN_TARGET="${BIN_TARGET:-/usr/local/bin/agent-dispatch}"

SKILL_ROSTER=(grill spec slice dispatch diagnose research retro handoff create-verify sharpen reframe bro in-your-own-words)

sources=(
  "$ROOT/codex/AGENTS.md"
  "$ROOT/agy/plugin/plugin.json"
  "$ROOT/agy/plugin/rules/AGENTS.md"
  "$ROOT/bin/agent-dispatch"
)
for s in "${SKILL_ROSTER[@]}"; do
  sources+=("$ROOT/skills/$s/SKILL.md" "$ROOT/skills/$s/agents/openai.yaml")
done
for src in "${sources[@]}"; do
  if [[ ! -f "$src" ]]; then
    echo "Missing installation source: $src" >&2
    exit 1
  fi
done

mkdir -p -- "$AGENT_SKILLS_DIR" "$AGY_PLUGINS_DIR" "$CODEX_SKILLS_DIR" "$(dirname "$CODEX_AGENTS_MD")" "$(dirname "$BIN_TARGET")"
if [[ "$CODEX_SKILLS_DIR" -ef "$AGENT_SKILLS_DIR" || "$CODEX_SKILLS_DIR" -ef "$ROOT/skills" ]]; then
  echo "CODEX_SKILLS_DIR must be separate from AGENT_SKILLS_DIR and $ROOT/skills." >&2
  exit 1
fi
plugins_real="$(realpath -m -- "$AGY_PLUGINS_DIR")"
plugins_bak_real="$(realpath -m -- "$AGY_PLUGINS_BACKUP_DIR")"
if [[ "$plugins_bak_real" = "$plugins_real" || "$plugins_bak_real" = "$plugins_real/"* ]]; then
  echo "AGY_PLUGINS_BACKUP_DIR must be outside AGY_PLUGINS_DIR ($AGY_PLUGINS_DIR)." >&2
  exit 1
fi

agent_real="$(realpath -m -- "$AGENT_SKILLS_DIR")"
codex_real="$(realpath -m -- "$CODEX_SKILLS_DIR")"
source_real="$(realpath -m -- "$ROOT/skills")"
AGENT_SKILLS_BACKUP_DIR="$(realpath -m -- "$AGENT_SKILLS_BACKUP_DIR")"
CODEX_SKILLS_BACKUP_DIR="$(realpath -m -- "$CODEX_SKILLS_BACKUP_DIR")"
for key in AGENT_SKILLS_BACKUP_DIR CODEX_SKILLS_BACKUP_DIR; do
  for root in "$agent_real" "$codex_real" "$source_real"; do
    if [[ "${!key}" = "$root" || "${!key}" = "${root%/}/"* ]]; then
      echo "$key must be outside the skill directory $root." >&2
      exit 1
    fi
  done
done

# Check both hosts before moving any local skill. Clean installs need no backup storage.
prepare_skill_backup() {
  local skills_dir="$1" key="$2" s dst probe
  local backup_dir="${!key}"
  for s in "${SKILL_ROSTER[@]}"; do
    dst="$skills_dir/$s"
    if [[ ( -e "$dst" || -L "$dst" ) && ! "$dst" -ef "$ROOT/skills/$s" ]]; then
      if ! mkdir -p -- "$backup_dir" || ! probe="$(mktemp -- "$backup_dir/.install.XXXXXX")"; then
        echo "Cannot write skill backups in $backup_dir. Set $key to a writable directory." >&2
        exit 1
      fi
      rm -- "$probe"
      return
    fi
  done
}

prepare_skill_backup "$AGENT_SKILLS_DIR" AGENT_SKILLS_BACKUP_DIR
prepare_skill_backup "$CODEX_SKILLS_DIR" CODEX_SKILLS_BACKUP_DIR

link_managed() {
  local src="$1"
  local dst="$2"
  local backup_dir="${3:-}"
  if [[ -e "$dst" && "$(realpath -- "$dst")" = "$src" ]]; then
    return
  fi
  if [ -L "$dst" ] || [ -e "$dst" ]; then
    local base_bak
    if [[ -n "$backup_dir" ]]; then
      mkdir -p -- "$backup_dir"
      base_bak="${backup_dir}/$(basename -- "$dst").bak.${TS}"
    else
      base_bak="${dst}.bak.${TS}"
    fi
    local bak="$base_bak"
    local n=0
    while [ -e "$bak" ] || [ -L "$bak" ]; do
      n=$((n + 1))
      bak="${base_bak}.${n}"
    done
    mv -T -- "$dst" "$bak"
    echo "Backed up $dst -> $bak"
  fi
  ln -sT -- "$src" "$dst"
}

for s in "${SKILL_ROSTER[@]}"; do
  link_managed "$ROOT/skills/$s" "$AGENT_SKILLS_DIR/$s" "$AGENT_SKILLS_BACKUP_DIR"
  link_managed "$ROOT/skills/$s" "$CODEX_SKILLS_DIR/$s" "$CODEX_SKILLS_BACKUP_DIR"
done

link_managed "$ROOT/agy/plugin" "$AGY_PLUGINS_DIR/agent-workflow" "$AGY_PLUGINS_BACKUP_DIR"
link_managed "$ROOT/codex/AGENTS.md" "$CODEX_AGENTS_MD"
link_managed "$ROOT/bin/agent-dispatch" "$BIN_TARGET"

echo "Installed workflow from $ROOT (non-destructive, preserving unrelated skills/files)"
