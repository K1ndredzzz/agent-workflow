"""Harness model spec parsing, discovery, and default routing."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from math import inf
from pathlib import Path
from typing import Any

from agent_dispatch import config
from agent_dispatch.process import build_child_env, run_cmd
from agent_dispatch.secrets import redact_data, redact_secrets


_VENDOR_PREFIXES = {
    "anthropic": ("claude", "opus", "sonnet", "haiku"),
    "google": ("gemini",),
    "openai": ("gpt", "o1", "o3", "o4", "codex"),
    "deepseek": ("deepseek",),
}
_CATALOG_ID = re.compile(r"[A-Za-z0-9][\w.+:@-]*(?:/[A-Za-z0-9][\w.+:@-]*)*")
_GPT_VERSION = re.compile(r"gpt-([0-9]+(?:\.[0-9]+)*)", re.I)


@dataclass(frozen=True)
class HarnessSpec:
    harness: str
    model: str
    effort: str

    @property
    def label(self) -> str:
        return f"{self.harness}:{self.model}@{self.effort}" if self.effort else f"{self.harness}:{self.model}"

    @property
    def vendor(self) -> str:
        model = self.model.rsplit("/", 1)[-1].lower()
        names = set(re.split(r"[-_.:]", model))
        for vendor, prefixes in _VENDOR_PREFIXES.items():
            if names.intersection(prefixes):
                return vendor
        return self.harness


def _safe_token(value: str) -> bool:
    return bool(value) and not value.startswith("-") and all(
        char.isprintable() and not char.isspace() for char in value
    )


def _codex_catalog() -> dict[str, float]:
    try:
        codex_home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser()
        cache = json.loads((codex_home / "models_cache.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, RuntimeError):
        return {}
    entries = cache.get("models") if isinstance(cache, dict) else None
    if not isinstance(entries, list):
        return {}
    catalog: dict[str, float] = {}
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("visibility") != "list":
            continue
        slug = entry.get("slug")
        if not isinstance(slug, str) or not _safe_token(slug):
            continue
        priority = entry.get("priority")
        rank = priority if type(priority) in (int, float) and 0 < priority < inf else inf
        catalog[slug] = min(catalog.get(slug, inf), rank)
    return catalog


def _probe_catalog(harness: str) -> tuple[str, ...]:
    executable = shutil.which(harness, path=build_child_env(role="orchestrator")["PATH"])
    if not executable:
        return ()
    arg = "--list-models" if harness == "pi" else "models"
    try:
        result = run_cmd([executable, arg], timeout=3)
    except (OSError, subprocess.TimeoutExpired):
        return ()
    if result.returncode:
        return ()

    models: list[str] = []
    for line in result.stdout.splitlines():
        fields = line.split()
        if harness == "pi" and len(fields) in (2, 6) and fields[:2] != ["provider", "model"]:
            candidate = f"{fields[0]}/{fields[1]}"
        elif len(fields) == 1:
            candidate = fields[0]
        else:
            continue
        if _CATALOG_ID.fullmatch(candidate) and (harness == "agy" or "/" in candidate):
            models.append(candidate)
    return tuple(dict.fromkeys(models))


def _gpt_version(slug: str) -> tuple[int, ...]:
    match = _GPT_VERSION.match(slug)
    return tuple(map(int, match[1].split("."))) if match else ()


def _rank_gpt(catalog: dict[str, float]) -> tuple[str, ...]:
    by_version = sorted(
        (slug for slug in catalog if slug.lower().startswith("gpt-") and not slug.lower().endswith("-reserve")),
        key=_gpt_version,
        reverse=True,
    )
    return tuple(sorted(by_version, key=catalog.__getitem__))


def _rank_live_gpt(opencode: Sequence[str], pi: Sequence[str]) -> tuple[str, ...]:
    return _rank_gpt({model.rsplit("/", 1)[-1]: inf for model in (*opencode, *pi)})


def discover_gpt_models() -> tuple[str, ...]:
    """Rank GPT slugs from the Codex cache, live catalogs, or static defaults."""
    return (
        _rank_gpt(_codex_catalog())
        or _rank_live_gpt(_probe_catalog("opencode"), _probe_catalog("pi"))
        or config.DEFAULT_GPT_FALLBACK_MODELS
    )


def discover_models() -> dict[str, Any]:
    """Return redacted public catalogs and the resolved Worker and Reviewer labels."""
    codex = _codex_catalog()
    catalogs = {harness: _probe_catalog(harness) for harness in ("agy", "opencode", "pi")}
    ranked = _rank_gpt(codex) or _rank_live_gpt(catalogs["opencode"], catalogs["pi"])
    worker = _resolve_worker(None, ranked)
    reviewer = _resolve_reviewer(None, worker, ranked)
    return redact_data({
        "codex": list(codex),
        **{harness: list(models) for harness, models in catalogs.items()},
        "default_worker": worker.label,
        "default_reviewer": reviewer.label,
    })


def _available_gpt(discovered_gpt: Sequence[str] | None) -> Sequence[str]:
    if discovered_gpt is None:
        return discover_gpt_models()
    return discovered_gpt or config.DEFAULT_GPT_FALLBACK_MODELS


def parse_harness_spec(raw: str, *, discovered_gpt: Sequence[str] | None = None) -> HarnessSpec:
    spec, at, effort = raw.rpartition("@")
    if not at:
        spec, effort = raw, ""
    harness, _, model = spec.partition(":")
    harness = harness.lower()
    if harness not in config.HARNESS_ALIASES:
        raise ValueError(f"Unsupported harness {redact_secrets(harness)!r}. Choose from: {', '.join(config.HARNESS_ALIASES)}")
    if model and not _safe_token(model):
        raise ValueError("Invalid harness model. Use a printable token without whitespace or a leading hyphen.")
    if at and not _safe_token(effort):
        raise ValueError("Invalid harness effort. Use a printable token without whitespace or a leading hyphen.")

    aliases = config.HARNESS_ALIASES[harness]
    if model in ("", "latest", "astra", "sol"):
        ranked = _available_gpt(discovered_gpt)
        if model in ("astra", "sol"):
            suffix = f"-{model}"
            model = next(slug for slug in (*ranked, *config.DEFAULT_GPT_FALLBACK_MODELS) if slug.endswith(suffix))
        else:
            model = ranked[0]
        if not at and harness != "agy":
            effort = "xhigh"
    else:
        model = aliases.get(model, model)

    if harness in ("opencode", "pi") and "/" not in model:
        model = f"sub2api/{model}"
    if harness == "agy" and effort == "med":
        effort = "medium"
    return HarnessSpec(harness, model, effort)


def _gpt_family(model: str) -> str:
    slug = model.rsplit("/", 1)[-1].lower()
    match = _GPT_VERSION.match(slug)
    if not match:
        return slug
    return slug[match.end():].lstrip("-") or f"gpt-{match[1].split('.')[0]}"


def default_reviewer_for(worker: HarnessSpec, *, discovered_gpt: Sequence[str] | None = None) -> HarnessSpec:
    ranked = _available_gpt(discovered_gpt)
    model = ranked[0]
    if worker.vendor == "openai":
        family = _gpt_family(worker.model)
        model = next((slug for slug in ranked if _gpt_family(slug) != family), model)
    return HarnessSpec("codex", model, "xhigh")


def _resolve_worker(raw: str | None, discovered_gpt: Sequence[str] | None) -> HarnessSpec:
    selected = raw if raw is not None else os.environ.get("AGENT_DISPATCH_WORKER") or "codex"
    return parse_harness_spec(selected, discovered_gpt=discovered_gpt)


def resolve_worker_spec(raw: str | None = None) -> HarnessSpec:
    return _resolve_worker(raw, None)


def _resolve_reviewer(
    raw: str | None, worker: HarnessSpec | None, discovered_gpt: Sequence[str] | None
) -> HarnessSpec:
    selected = raw if raw is not None else os.environ.get("AGENT_DISPATCH_REVIEWER") or None
    if selected is None and worker is not None:
        return default_reviewer_for(worker, discovered_gpt=discovered_gpt)
    return parse_harness_spec(selected if selected is not None else "codex", discovered_gpt=discovered_gpt)


def resolve_reviewer_spec(raw: str | None = None, *, worker: HarnessSpec | None = None) -> HarnessSpec:
    return _resolve_reviewer(raw, worker, None)
