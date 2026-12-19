"""Bounded, symlink-guarded, float-free Decision AI run-provenance sidecar store."""

from __future__ import annotations

import json
import stat
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from decision_model import scrub_local_paths
from decision_model.runtime import DecisionFallbackTracker
from decision_model.types import ALLOWED_DIAG_OUTCOMES, ALLOWED_DIAG_PROVIDERS
from essay_writer.decisions import adapter as decision_client
from essay_writer.decisions import audit_cache
from essay_writer.diagnostics import redaction
from essay_writer.workspace import durable
from essay_writer.workspace.paths import ARCHIVED_NAME

PROVENANCE_RUNS_FILENAME: Final[str] = ".decision-audit-provenance.json"
PROVENANCE_RUNS_LOCK_FILENAME: Final[str] = ".decision-audit-provenance.lock"
PROVENANCE_RUNS_SCHEMA_VERSION: Final[int] = 1
MAX_PROVENANCE_RUNS: Final[int] = 32
MAX_PROVENANCE_BYTES: Final[int] = 32 * 1024

_PROVENANCE_STAGE_ORDER: Final[tuple[str, ...]] = (
    "discovery_rerank",
    "plan_audit",
    "claim_audit_text",
    "claim_audit_visual",
)
PROVENANCE_STAGES: Final[frozenset[str]] = frozenset(_PROVENANCE_STAGE_ORDER)
_NAMESPACE_TO_STAGE: Final[dict[audit_cache.AuditKind, str]] = {
    "plan": "plan_audit",
    "claim": "claim_audit_text",
    "claim_multimodal": "claim_audit_visual",
}
_CANONICAL_PROVIDERS: Final[frozenset[str]] = frozenset(
    {"google_cloud", "gemini", "typesafe", "openrouter"}
)


def _canonical_provenance_provider(raw: object) -> str | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    canonical = decision_client.normalize_provider_preference(raw)
    return canonical if canonical in _CANONICAL_PROVIDERS else None


def _scrub_provenance_token(raw: object, *, max_chars: int) -> str | None:
    if not isinstance(raw, str):
        return None
    cleaned = scrub_local_paths(redaction.scrub(raw))
    cleaned = " ".join(cleaned.split()).strip()
    return cleaned[:max_chars]


def _sanitize_provenance_provider_item(raw: object) -> dict[str, str] | None:
    if not isinstance(raw, Mapping) or audit_cache.has_any_float(raw):
        return None
    provider = _canonical_provenance_provider(raw.get("provider"))
    if provider is None:
        return None
    model = _scrub_provenance_token(raw.get("model"), max_chars=80)
    if model is None:
        return None
    item: dict[str, str] = {"provider": provider, "model": model}
    if "prompt_version" in raw and raw.get("prompt_version") is not None:
        pv = _scrub_provenance_token(raw.get("prompt_version"), max_chars=64)
        if pv is None:
            return None
        if pv:
            item["prompt_version"] = pv
    return item


def _sanitize_provenance_hop_item(raw: object) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping) or audit_cache.has_any_float(raw):
        return None
    failed_provider = _canonical_provenance_provider(raw.get("failed_provider"))
    outcome = raw.get("outcome")
    fallback_to_local = raw.get("fallback_to_local")
    if (
        failed_provider is None
        or not isinstance(outcome, str)
        or outcome not in ALLOWED_DIAG_OUTCOMES
        or outcome in {"ok", "fallback_local"}
        or type(fallback_to_local) is not bool
    ):
        return None
    raw_backup = raw.get("backup_used")
    if raw_backup is None:
        backup_used: str | None = None
    else:
        backup_used = _canonical_provenance_provider(raw_backup)
        if backup_used is None or backup_used == failed_provider:
            return None
    if not fallback_to_local and backup_used is None:
        return None
    return {
        "failed_provider": failed_provider,
        "outcome": outcome,
        "backup_used": backup_used,
        "fallback_to_local": fallback_to_local,
    }


def _sanitize_provenance_run(raw: object) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping) or audit_cache.has_any_float(raw):
        return None
    stage = raw.get("stage")
    if not isinstance(stage, str) or stage not in PROVENANCE_STAGES:
        return None
    clean_providers: list[dict[str, str]] = []
    seen_providers: set[tuple[str, str, str]] = set()
    raw_providers = raw.get("providers_used", ())
    if isinstance(raw_providers, (list, tuple)):
        for p_item in raw_providers:
            cleaned_p = _sanitize_provenance_provider_item(p_item)
            if cleaned_p is None:
                continue
            pkey = (
                cleaned_p["provider"],
                cleaned_p["model"],
                cleaned_p.get("prompt_version", ""),
            )
            if pkey not in seen_providers:
                seen_providers.add(pkey)
                clean_providers.append(cleaned_p)
    clean_hops: list[dict[str, Any]] = []
    seen_hops: set[tuple[str, str, str | None, bool]] = set()
    raw_hops = raw.get("fallback_hops", ())
    if isinstance(raw_hops, (list, tuple)):
        for h_item in raw_hops:
            cleaned_h = _sanitize_provenance_hop_item(h_item)
            if cleaned_h is None:
                continue
            hkey = (
                cleaned_h["failed_provider"],
                cleaned_h["outcome"],
                cleaned_h["backup_used"],
                cleaned_h["fallback_to_local"],
            )
            if hkey not in seen_hops:
                seen_hops.add(hkey)
                clean_hops.append(cleaned_h)
    if not clean_providers and not clean_hops:
        return None
    out: dict[str, Any] = {"stage": stage}
    if clean_providers:
        out["providers_used"] = clean_providers
    if clean_hops:
        out["fallback_hops"] = clean_hops
    return None if audit_cache.has_any_float(out) else out


def _validate_provenance_runs(raw: object) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    cleaned = [run for item in raw if (run := _sanitize_provenance_run(item)) is not None]
    if len(cleaned) > MAX_PROVENANCE_RUNS:
        cleaned = cleaned[-MAX_PROVENANCE_RUNS:]
    return cleaned


def fallback_hops_from_tracker(tracker: DecisionFallbackTracker) -> list[dict[str, Any]]:
    """Build allowlisted, float-free fallback hop records from a ``DecisionFallbackTracker``."""
    snap = tracker.snapshot()
    raw_failures = snap.get("failures")
    raw_successes = snap.get("success_providers")
    fell_back_to_local = snap.get("fell_back_to_local") is True
    if not isinstance(raw_failures, list) or not raw_failures:
        return []
    success_providers = (
        [p for p in raw_successes if isinstance(p, str) and p in ALLOWED_DIAG_PROVIDERS]
        if isinstance(raw_successes, list)
        else []
    )
    hops: list[dict[str, Any]] = []
    for item in raw_failures:
        if not isinstance(item, Mapping):
            continue
        failed_p = item.get("provider")
        outcome = item.get("outcome")
        if (
            not isinstance(failed_p, str)
            or not isinstance(outcome, str)
            or failed_p not in ALLOWED_DIAG_PROVIDERS
            or outcome not in ALLOWED_DIAG_OUTCOMES
            or outcome in {"ok", "fallback_local"}
        ):
            continue
        backup_used = next((p for p in success_providers if p != failed_p), None)
        if not fell_back_to_local and backup_used is None:
            continue
        canon_failed = _canonical_provenance_provider(failed_p)
        canon_backup = _canonical_provenance_provider(backup_used) if backup_used else None
        if canon_failed is None or (backup_used is not None and canon_backup is None):
            continue
        if canon_backup == canon_failed:
            canon_backup = None
        if not fell_back_to_local and canon_backup is None:
            continue
        hops.append(
            {
                "failed_provider": canon_failed,
                "outcome": outcome,
                "backup_used": canon_backup,
                "fallback_to_local": fell_back_to_local,
            }
        )
    return hops


def _read_provenance_runs(cache_dir: Path) -> list[dict[str, Any]]:
    if not audit_cache.is_safe_regular_dir(cache_dir):
        return []
    payload = audit_cache.read_bounded_json_dict(
        cache_dir / PROVENANCE_RUNS_FILENAME,
        max_bytes=MAX_PROVENANCE_BYTES,
    )
    if (
        payload is None
        or type(payload.get("schema_version")) is not int
        or payload.get("schema_version") != PROVENANCE_RUNS_SCHEMA_VERSION
    ):
        return []
    return _validate_provenance_runs(payload.get("provenance_runs"))


def _serialize_and_fit_provenance_runs(
    provenance_runs: Sequence[Mapping[str, Any]],
) -> str | None:
    clean_runs = _validate_provenance_runs(list(provenance_runs))
    if not clean_runs:
        return None

    def _encode() -> str:
        doc: dict[str, Any] = {
            "schema_version": PROVENANCE_RUNS_SCHEMA_VERSION,
            "provenance_runs": clean_runs,
        }
        return json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n"

    payload_text = _encode()
    while len(payload_text.encode("utf-8")) > MAX_PROVENANCE_BYTES:
        if not clean_runs:
            return None
        clean_runs.pop(0)
        if not clean_runs:
            return None
        payload_text = _encode()
    return payload_text


def _target_is_archived(target_dir: Path, essay_id: str | None) -> bool:
    if essay_id is not None:
        return audit_cache.is_archived_dir(target_dir, essay_id)
    try:
        return (target_dir / ARCHIVED_NAME).exists()
    except OSError:
        return True


def record_decision_provenance_run(
    cache_dir: Path | None,
    *,
    stage: str,
    providers_used: Sequence[Mapping[str, str]] = (),
    fallback_hops: Sequence[Mapping[str, Any]] = (),
    is_archived: bool = False,
    essay_id: str | None = None,
) -> None:
    """Append a bounded, secret-free, float-free Decision AI run to ``.decision-audit-provenance.json``."""
    if cache_dir is None or is_archived:
        return
    sanitized_run = _sanitize_provenance_run(
        {
            "stage": stage,
            "providers_used": list(providers_used),
            "fallback_hops": list(fallback_hops),
        }
    )
    if sanitized_run is None:
        return
    target_dir = Path(cache_dir)
    prov_path = target_dir / PROVENANCE_RUNS_FILENAME
    lock_path = target_dir / PROVENANCE_RUNS_LOCK_FILENAME
    if (
        _target_is_archived(target_dir, essay_id)
        or not audit_cache.is_safe_regular_dir(target_dir)
        or durable.repo_save_refused(prov_path)
    ):
        return
    for candidate in (prov_path, lock_path):
        try:
            st = candidate.lstat()
        except FileNotFoundError:
            continue
        except OSError:
            return
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            return
    try:
        durable.refuse_repo_write(prov_path)
        with durable.file_lock(lock_path, file_mode=0o600):
            if not audit_cache.is_safe_regular_dir(target_dir):
                return
            try:
                st_after = prov_path.lstat()
                if stat.S_ISLNK(st_after.st_mode) or not stat.S_ISREG(st_after.st_mode):
                    return
            except FileNotFoundError:
                pass
            runs = _read_provenance_runs(target_dir)
            runs.append(sanitized_run)
            payload_text = _serialize_and_fit_provenance_runs(runs)
            if payload_text is None:
                return
            durable.replace_secret_text(prov_path, payload_text)
    except (OSError, durable.RepoSaveRefused, RuntimeError):
        return


def summarize_decision_audit_provenance(cache_dir: Path | None) -> dict[str, Any] | None:
    """Read-only summary aggregating cached audit entries and ``.decision-audit-provenance.json``."""
    if cache_dir is None:
        return None
    target_dir = Path(cache_dir)
    loaded = audit_cache.read_disk_cache(target_dir)
    runs = _read_provenance_runs(target_dir)
    if loaded is None and not runs:
        return None
    lane_sets: dict[str, set[tuple[str, str, str]]] = {
        stage: set() for stage in _PROVENANCE_STAGE_ORDER
    }
    if loaded is not None:
        for ns, stage in _NAMESPACE_TO_STAGE.items():
            entries, _order = loaded[ns]
            for entry in entries.values():
                if not isinstance(entry, dict) or audit_cache.has_any_float(entry):
                    continue
                cleaned = _sanitize_provenance_provider_item(
                    {
                        "provider": entry.get("resolved_provider"),
                        "model": entry.get("resolved_model", ""),
                        "prompt_version": entry.get("prompt_version"),
                    }
                )
                if cleaned is not None:
                    lane_sets[stage].add(
                        (cleaned["provider"], cleaned["model"], cleaned.get("prompt_version", ""))
                    )

    hop_list: list[dict[str, Any]] = []
    seen_hops: set[tuple[str, str, str, str | None, bool]] = set()
    for run in runs:
        stage = run["stage"]
        for p_item in run.get("providers_used", ()):
            lane_sets[stage].add(
                (p_item["provider"], p_item["model"], p_item.get("prompt_version", ""))
            )
        for hop in run.get("fallback_hops", ()):
            hkey = (
                stage,
                hop["failed_provider"],
                hop["outcome"],
                hop["backup_used"],
                hop["fallback_to_local"],
            )
            if hkey not in seen_hops:
                seen_hops.add(hkey)
                hop_list.append(
                    {
                        "stage": stage,
                        "failed_provider": hop["failed_provider"],
                        "outcome": hop["outcome"],
                        "backup_used": hop["backup_used"],
                        "fallback_to_local": hop["fallback_to_local"],
                    }
                )
    if len(hop_list) > MAX_PROVENANCE_RUNS:
        hop_list = hop_list[-MAX_PROVENANCE_RUNS:]

    lanes: dict[str, list[dict[str, str]]] = {}
    for stage in _PROVENANCE_STAGE_ORDER:
        tuples = sorted(lane_sets[stage])
        if not tuples:
            continue
        stage_items: list[dict[str, str]] = []
        for provider, model, pv in tuples:
            item: dict[str, str] = {"provider": provider, "model": model}
            if pv:
                item["prompt_version"] = pv
            stage_items.append(item)
        lanes[stage] = stage_items

    if not lanes and not hop_list:
        return None
    summary: dict[str, Any] = {"lanes": lanes}
    if hop_list:
        summary["fallback_hops"] = hop_list
    return summary
