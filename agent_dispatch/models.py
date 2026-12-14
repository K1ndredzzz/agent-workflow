"""Harness model spec parsing, discovery, and default routing."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cached_property
from math import inf
from pathlib import Path
from typing import Any

from agent_dispatch import config
from agent_dispatch.process import build_child_env, log, run_cmd
from agent_dispatch.secrets import redact_data, redact_secrets


_VENDOR_PREFIXES = {
    "anthropic": ("claude", "opus", "sonnet", "haiku"),
    "google": ("gemini",),
    "openai": ("gpt", "chatgpt", "o1", "o3", "o4", "codex"),
    "deepseek": ("deepseek",),
}
_CATALOG_ID = re.compile(r"[A-Za-z0-9][\w.+:@-]*(?:/[A-Za-z0-9][\w.+:@-]*)*")
_GPT_VERSION = re.compile(r"gpt-([0-9]+(?:\.[0-9]+)*)", re.I)
_DEFAULT_PROVIDER = "sub2api"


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
    executable = shutil.which(harness, path=build_child_env(role="probe")["PATH"])
    if not executable:
        return ()
    arg = "--list-models" if harness == "pi" else "models"
    extra_env: dict[str, str] | None = None
    if harness == "pi":
        pi_dir = os.environ.get("PI_CODING_AGENT_DIR", "").strip()
        if pi_dir:
            extra_env = {"PI_CODING_AGENT_DIR": str(Path(pi_dir).expanduser().resolve())}
    try:
        # Harness startup can migrate project files even for a catalog listing.
        with tempfile.TemporaryDirectory(prefix="agent-dispatch-probe-") as probe_cwd:
            result = run_cmd(
                [os.path.abspath(executable), arg], cwd=Path(probe_cwd),
                env_role="probe", extra_env=extra_env, timeout=10 if harness == "agy" else 5,
            )
    except (OSError, subprocess.TimeoutExpired):
        return ()
    if result.returncode:
        return ()

    models: list[str] = []
    for line in result.stdout.splitlines():
        fields = line.split()
        if harness == "pi" and len(fields) in (2, 6) and fields[:2] != ["provider", "model"]:
            candidate = f"{fields[0]}/{fields[1]}"
        elif fields and (harness == "agy" or len(fields) == 1):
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


@dataclass(frozen=True)
class _GptCatalog:
    slugs: tuple[str, ...]
    live_models: dict[str, tuple[str, ...]]


@dataclass(frozen=True)
class _CatalogSnapshot:
    """Read each source at most once per resolution, only when needed."""

    discovered_gpt: Sequence[str] | None = None

    @cached_property
    def codex(self) -> dict[str, float]:
        return _codex_catalog()

    @cached_property
    def live_models(self) -> dict[str, tuple[str, ...]]:
        return {harness: _probe_catalog(harness) for harness in ("opencode", "pi")}

    @cached_property
    def gpt(self) -> _GptCatalog:
        if self.discovered_gpt is not None:
            return _GptCatalog(tuple(self.discovered_gpt) or config.DEFAULT_GPT_FALLBACK_MODELS, {})
        ranked = _rank_gpt(self.codex)
        if len({_gpt_family(slug) for slug in ranked}) >= 2:
            return _GptCatalog(ranked, {})
        live = _rank_live_gpt(self.live_models["opencode"], self.live_models["pi"])
        ranked = tuple(dict.fromkeys((*ranked, *live)))
        return _GptCatalog(ranked or config.DEFAULT_GPT_FALLBACK_MODELS, self.live_models)


def discover_gpt_models() -> tuple[str, ...]:
    """Rank GPT slugs from the Codex cache, live catalogs, or static defaults."""
    return _CatalogSnapshot().gpt.slugs


def discover_models() -> dict[str, Any]:
    """Return redacted public catalogs and the resolved Worker and Reviewer labels."""
    snapshot = _CatalogSnapshot()
    worker, reviewer = _resolve_pair(None, None, snapshot)
    return redact_data({
        "codex": list(snapshot.codex),
        "agy": list(_probe_catalog("agy")),
        **{harness: list(models) for harness, models in snapshot.live_models.items()},
        "default_worker": worker.label,
        "default_reviewer": reviewer.label,
        "defaults": {
            "worker": worker.label,
            "reviewer": reviewer.label,
            "standalone_reviewer": reviewer.label,
        },
    })


def parse_harness_spec(raw: str, *, discovered_gpt: Sequence[str] | None = None) -> HarnessSpec:
    return _parse_harness_spec(raw, _CatalogSnapshot(discovered_gpt))


def _parse_harness_spec(raw: str, snapshot: _CatalogSnapshot) -> HarnessSpec:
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
    if harness != "agy" and model in ("", "latest", "astra", "sol"):
        catalog = snapshot.gpt
        ranked = catalog.slugs
        if model in ("astra", "sol"):
            suffix = f"-{model}"
            model = next(slug for slug in (*ranked, *config.DEFAULT_GPT_FALLBACK_MODELS) if slug.endswith(suffix))
        else:
            model = ranked[0]
        available = catalog.live_models.get(harness, ())
        default_model = f"{_DEFAULT_PROVIDER}/{model}"
        model = min(
            (entry for entry in available if entry.rsplit("/", 1)[-1] == model),
            key=lambda entry: (entry != default_model, entry),
            default=model,
        )
        if not at:
            effort = "xhigh"
    else:
        model = aliases.get(model, model)

    if harness in ("opencode", "pi") and "/" not in model:
        model = f"{_DEFAULT_PROVIDER}/{model}"
    if harness == "agy" and effort == "med":
        effort = "medium"
    return HarnessSpec(harness, model, effort)


def _gpt_family(model: str) -> str:
    slug = model.rsplit("/", 1)[-1].lower()
    slug = re.sub(r"-[0-9]{4}-[0-9]{2}-[0-9]{2}$", "", slug)
    match = _GPT_VERSION.match(slug)
    if not match:
        return slug
    return slug[match.end():].lstrip("-") or f"gpt-{match[1].split('.')[0]}"


def default_reviewer_for(worker: HarnessSpec, *, discovered_gpt: Sequence[str] | None = None) -> HarnessSpec:
    ranked = discover_gpt_models() if discovered_gpt is None else discovered_gpt or config.DEFAULT_GPT_FALLBACK_MODELS
    model = ranked[0]
    if worker.vendor == "openai":
        family = _gpt_family(worker.model)
        candidates = (*ranked, *config.DEFAULT_GPT_FALLBACK_MODELS)
        model = next((slug for slug in candidates if _gpt_family(slug) != family), model)
    return HarnessSpec("codex", model, "xhigh")


def _resolve_worker(raw: str | None, snapshot: _CatalogSnapshot) -> HarnessSpec:
    selected = raw if raw is not None else os.environ.get("AGENT_DISPATCH_WORKER") or "codex"
    return _parse_harness_spec(selected, snapshot)


def resolve_worker_spec(raw: str | None = None) -> HarnessSpec:
    return _resolve_worker(raw, _CatalogSnapshot())


def _reviewer_override(raw: str | None) -> str | None:
    return raw if raw is not None else os.environ.get("AGENT_DISPATCH_REVIEWER") or None


def _resolve_reviewer(raw: str | None, worker: HarnessSpec | None, snapshot: _CatalogSnapshot) -> HarnessSpec:
    selected = _reviewer_override(raw)
    if selected is None and worker is not None:
        return default_reviewer_for(worker, discovered_gpt=snapshot.gpt.slugs)
    return _parse_harness_spec(selected if selected is not None else "codex", snapshot)


def resolve_reviewer_spec(raw: str | None = None, *, worker: HarnessSpec | None = None) -> HarnessSpec:
    return _resolve_reviewer(raw, worker, _CatalogSnapshot())


def _resolve_pair(
    worker_raw: str | None, reviewer_raw: str | None, snapshot: _CatalogSnapshot
) -> tuple[HarnessSpec, HarnessSpec]:
    worker = _resolve_worker(worker_raw, snapshot)
    return worker, _resolve_reviewer(reviewer_raw, worker, snapshot)


def resolve_worker_and_reviewer(
    worker_raw: str | None = None, reviewer_raw: str | None = None
) -> tuple[HarnessSpec, HarnessSpec]:
    """Resolve both roles against one snapshot, including any live provider aliases."""
    worker, reviewer = _resolve_pair(worker_raw, reviewer_raw, _CatalogSnapshot())
    if worker.harness == reviewer.harness and worker.model == reviewer.model:
        log(f"Warning: Worker ({worker.label}) and Reviewer ({reviewer.label}) use the same model.")
    return worker, reviewer


def resolve_standalone_reviewer(reviewer_raw: str | None = None) -> HarnessSpec:
    """Use the same reference Worker as a run without --worker."""
    selected = _reviewer_override(reviewer_raw)
    if selected is not None:
        return parse_harness_spec(selected)
    return _resolve_pair(None, None, _CatalogSnapshot())[1]
