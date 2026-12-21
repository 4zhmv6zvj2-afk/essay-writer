"""Bounded, symlink-guarded, float-free Decision AI run-provenance sidecar store."""

from __future__ import annotations

import json
import os
import re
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
from essay_writer.domain.claim_audit import CLAIM_VERDICT_LABELS, parse_plan_verdict_key
from essay_writer.workspace import durable
from essay_writer.workspace.paths import ARCHIVED_NAME, is_link, refuse_absolute_symlink_chain

PROVENANCE_RUNS_FILENAME: Final[str] = ".decision-audit-provenance.json"
PROVENANCE_RUNS_LOCK_FILENAME: Final[str] = ".decision-audit-provenance.lock"
PROVENANCE_RUNS_SCHEMA_VERSION: Final[int] = 1
MAX_PROVENANCE_RUNS: Final[int] = 32
MAX_PROVENANCE_BYTES: Final[int] = 32 * 1024
MAX_DRAFT_SOURCE_VERDICTS: Final[int] = 500
MAX_ITEMS_CHECKED: Final[int] = 10_000
MAX_DRAFT_CLAIM_CHECKS: Final[int] = 40
MAX_CHECK_SOURCES_PER_CLAIM: Final[int] = 8
MAX_CHECK_ID_CHARS: Final[int] = 80
_IR_SHA256_RE: Final[re.Pattern[str]] = re.compile(r"\A[0-9a-f]{64}\Z")
_SOURCE_ID_RE: Final[re.Pattern[str]] = re.compile(r"\AS[1-9]\d{0,9}\Z")
_CHECK_ID_RE: Final[re.Pattern[str]] = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}\Z")
_CHECK_LANES: Final[frozenset[str]] = frozenset({"text", "visual"})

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
    raw_items_checked = raw.get("items_checked")
    if type(raw_items_checked) is int and 1 <= raw_items_checked <= MAX_ITEMS_CHECKED:
        out["items_checked"] = raw_items_checked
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


def _sanitize_draft_source_verdicts(raw: object) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping) or audit_cache.has_any_float(raw):
        return None
    raw_sha = raw.get("ir_sha256")
    if not isinstance(raw_sha, str) or not _IR_SHA256_RE.fullmatch(raw_sha):
        return None
    raw_by_source = raw.get("by_source")
    if not isinstance(raw_by_source, Mapping):
        return None
    clean_by_source: dict[str, dict[str, int]] = {}
    for sid, raw_counts in raw_by_source.items():
        if len(clean_by_source) >= MAX_DRAFT_SOURCE_VERDICTS:
            break
        if not isinstance(sid, str) or not _SOURCE_ID_RE.fullmatch(sid):
            continue
        if not isinstance(raw_counts, Mapping):
            continue
        clean_counts: dict[str, int] = {}
        for label, count in raw_counts.items():
            if not isinstance(label, str) or label not in CLAIM_VERDICT_LABELS:
                continue
            if type(count) is not int or count <= 0:
                continue
            clean_counts[label] = count
        if clean_counts:
            clean_by_source[sid] = clean_counts
    if not clean_by_source:
        return None
    out: dict[str, Any] = {"ir_sha256": raw_sha, "by_source": clean_by_source}
    return None if audit_cache.has_any_float(out) else out


def _clean_check_id(raw: object) -> str | None:
    if not isinstance(raw, str):
        return None
    if not _CHECK_ID_RE.fullmatch(raw):
        return None
    return raw


def _sanitize_draft_claim_checks(raw: object) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping) or audit_cache.has_any_float(raw):
        return None
    raw_sha = raw.get("ir_sha256")
    if not isinstance(raw_sha, str) or not _IR_SHA256_RE.fullmatch(raw_sha):
        return None
    raw_items = raw.get("items")
    if not isinstance(raw_items, (list, tuple)):
        return None
    clean_items: list[dict[str, Any]] = []
    for entry in raw_items:
        if len(clean_items) >= MAX_DRAFT_CLAIM_CHECKS:
            break
        if not isinstance(entry, Mapping) or audit_cache.has_any_float(entry):
            continue
        sec_id = _clean_check_id(entry.get("section_id"))
        sent_id = _clean_check_id(entry.get("sentence_id"))
        verdict = entry.get("verdict")
        lane = entry.get("lane")
        raw_sids = entry.get("source_ids")
        if (
            sec_id is None
            or sent_id is None
            or not isinstance(verdict, str)
            or verdict not in CLAIM_VERDICT_LABELS
            or not isinstance(lane, str)
            or lane not in _CHECK_LANES
            or not isinstance(raw_sids, (list, tuple))
        ):
            continue
        clean_sids: list[str] = []
        for sid in raw_sids:
            if len(clean_sids) >= MAX_CHECK_SOURCES_PER_CLAIM:
                break
            if isinstance(sid, str) and _SOURCE_ID_RE.fullmatch(sid) and sid not in clean_sids:
                clean_sids.append(sid)
        if not clean_sids:
            continue
        clean_items.append(
            {
                "section_id": sec_id,
                "sentence_id": sent_id,
                "source_ids": clean_sids,
                "verdict": verdict,
                "lane": lane,
            }
        )
    if not clean_items:
        return None
    out: dict[str, Any] = {"ir_sha256": raw_sha, "items": clean_items}
    return None if audit_cache.has_any_float(out) else out


def _parse_provenance_payload(
    payload: dict[str, Any] | None,
) -> tuple[list[dict[str, Any]], dict[str, Any] | None, dict[str, Any] | None]:
    if (
        payload is None
        or type(payload.get("schema_version")) is not int
        or payload.get("schema_version") != PROVENANCE_RUNS_SCHEMA_VERSION
    ):
        return [], None, None
    runs = _validate_provenance_runs(payload.get("provenance_runs"))
    if audit_cache.has_any_float(payload):
        return runs, None, None
    verdicts = _sanitize_draft_source_verdicts(payload.get("draft_source_verdicts"))
    claim_checks = _sanitize_draft_claim_checks(payload.get("draft_claim_checks"))
    return runs, verdicts, claim_checks


def _read_provenance_state(
    cache_dir: Path,
) -> tuple[list[dict[str, Any]], dict[str, Any] | None, dict[str, Any] | None]:
    if not audit_cache.is_safe_regular_dir(cache_dir):
        return [], None, None
    payload = audit_cache.read_bounded_json_dict(
        cache_dir / PROVENANCE_RUNS_FILENAME,
        max_bytes=MAX_PROVENANCE_BYTES,
    )
    return _parse_provenance_payload(payload)


def _read_provenance_runs(cache_dir: Path) -> list[dict[str, Any]]:
    return _read_provenance_state(cache_dir)[0]


def _serialize_and_fit_provenance_runs(
    provenance_runs: Sequence[Mapping[str, Any]],
    *,
    draft_source_verdicts: Mapping[str, Any] | None = None,
    draft_claim_checks: Mapping[str, Any] | None = None,
) -> str | None:
    clean_runs = _validate_provenance_runs(list(provenance_runs))
    clean_verdicts = (
        _sanitize_draft_source_verdicts(draft_source_verdicts)
        if draft_source_verdicts is not None
        else None
    )
    clean_claim_checks = (
        _sanitize_draft_claim_checks(draft_claim_checks) if draft_claim_checks is not None else None
    )
    if not clean_runs and clean_verdicts is None and clean_claim_checks is None:
        return None

    def _encode() -> str:
        doc: dict[str, Any] = {
            "schema_version": PROVENANCE_RUNS_SCHEMA_VERSION,
            "provenance_runs": clean_runs,
        }
        if clean_verdicts is not None:
            doc["draft_source_verdicts"] = clean_verdicts
        if clean_claim_checks is not None:
            doc["draft_claim_checks"] = clean_claim_checks
        return json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n"

    payload_text = _encode()
    while len(payload_text.encode("utf-8")) > MAX_PROVENANCE_BYTES:
        if clean_runs:
            clean_runs.pop(0)
        elif clean_verdicts is not None:
            clean_verdicts = None
        elif clean_claim_checks is not None:
            clean_claim_checks = None
        else:
            return None
        if not clean_runs and clean_verdicts is None and clean_claim_checks is None:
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
    items_checked: int | None = None,
    draft_source_verdicts: Mapping[str, Any] | None = None,
    draft_claim_checks: Mapping[str, Any] | None = None,
    is_archived: bool = False,
    essay_id: str | None = None,
) -> None:
    """Append a bounded, secret-free, float-free Decision AI run to ``.decision-audit-provenance.json``."""
    if cache_dir is None or is_archived:
        return
    run_payload: dict[str, Any] = {
        "stage": stage,
        "providers_used": list(providers_used),
        "fallback_hops": list(fallback_hops),
    }
    if items_checked is not None:
        run_payload["items_checked"] = items_checked
    sanitized_run = _sanitize_provenance_run(run_payload)
    sanitized_verdicts = (
        _sanitize_draft_source_verdicts(draft_source_verdicts)
        if draft_source_verdicts is not None
        else None
    )
    sanitized_claim_checks = (
        _sanitize_draft_claim_checks(draft_claim_checks) if draft_claim_checks is not None else None
    )
    if sanitized_run is None and sanitized_verdicts is None and sanitized_claim_checks is None:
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
        if is_link(candidate):
            return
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
            if is_link(prov_path):
                return
            try:
                st_after = prov_path.lstat()
                if stat.S_ISLNK(st_after.st_mode) or not stat.S_ISREG(st_after.st_mode):
                    return
            except FileNotFoundError:
                pass
            runs, existing_verdicts, existing_checks = _read_provenance_state(target_dir)
            if sanitized_run is not None:
                runs.append(sanitized_run)
            payload_text = _serialize_and_fit_provenance_runs(
                runs,
                draft_source_verdicts=(
                    sanitized_verdicts if sanitized_verdicts is not None else existing_verdicts
                ),
                draft_claim_checks=(
                    sanitized_claim_checks
                    if sanitized_claim_checks is not None
                    else existing_checks
                ),
            )
            if payload_text is None:
                return
            durable.replace_secret_text(prov_path, payload_text)
    except (OSError, durable.RepoSaveRefused, RuntimeError):
        return


def record_decision_source_verdicts(
    cache_dir: Path | None,
    *,
    ir_sha256: str,
    verdicts_by_source: Mapping[str, Mapping[str, int]],
    draft_claim_checks: Sequence[Mapping[str, Any]] | Mapping[str, Any] | None = None,
    is_archived: bool = False,
    essay_id: str | None = None,
) -> None:
    """Persist float-free per-source Decision Model verdict counts tied to ``ir_sha256``."""
    if cache_dir is None or is_archived:
        return
    sanitized_verdicts = _sanitize_draft_source_verdicts(
        {
            "ir_sha256": ir_sha256,
            "by_source": verdicts_by_source,
        }
    )
    target_sha = ir_sha256.strip().lower() if isinstance(ir_sha256, str) else ""
    sanitized_checks: dict[str, Any] | None = None
    if isinstance(draft_claim_checks, Mapping):
        candidate_checks = _sanitize_draft_claim_checks(draft_claim_checks)
        if (
            candidate_checks is not None
            and _IR_SHA256_RE.fullmatch(target_sha)
            and candidate_checks["ir_sha256"] == target_sha
        ):
            sanitized_checks = candidate_checks
    elif isinstance(draft_claim_checks, (list, tuple)):
        sanitized_checks = _sanitize_draft_claim_checks(
            {"ir_sha256": ir_sha256, "items": list(draft_claim_checks)}
        )
    if sanitized_verdicts is None and sanitized_checks is None:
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
        if is_link(candidate):
            return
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
            if is_link(prov_path):
                return
            try:
                st_after = prov_path.lstat()
                if stat.S_ISLNK(st_after.st_mode) or not stat.S_ISREG(st_after.st_mode):
                    return
            except FileNotFoundError:
                pass
            runs, existing_verdicts, existing_checks = _read_provenance_state(target_dir)
            payload_text = _serialize_and_fit_provenance_runs(
                runs,
                draft_source_verdicts=(
                    sanitized_verdicts if sanitized_verdicts is not None else existing_verdicts
                ),
                draft_claim_checks=(
                    sanitized_checks if sanitized_checks is not None else existing_checks
                ),
            )
            if payload_text is None:
                return
            durable.replace_secret_text(prov_path, payload_text)
    except (OSError, durable.RepoSaveRefused, RuntimeError):
        return


def _latest_plan_items_from_cache(
    loaded: audit_cache._LoadedDiskCache | None,
) -> list[dict[str, str]]:
    if loaded is None:
        return []
    entries, order = loaded["plan"]
    for key in reversed(order):
        entry = entries.get(key)
        if not isinstance(entry, dict) or audit_cache.has_any_float(entry):
            continue
        raw_verdicts = entry.get("verdicts")
        if not isinstance(raw_verdicts, Mapping) or not raw_verdicts:
            continue
        items: list[dict[str, str]] = []
        for raw_pair_key, raw_label in raw_verdicts.items():
            if len(items) >= MAX_DRAFT_CLAIM_CHECKS:
                break
            parsed = parse_plan_verdict_key(raw_pair_key) if isinstance(raw_pair_key, str) else None
            if parsed is None or not isinstance(raw_label, str):
                continue
            label = audit_cache.LEGACY_PLAN_LABEL_ALIASES.get(raw_label, raw_label)
            if label not in audit_cache.PLAN_VERDICT_LABELS:
                continue
            claim_id, source_id = parsed
            clean_cid = _clean_check_id(claim_id)
            if clean_cid is None or not _SOURCE_ID_RE.fullmatch(source_id):
                continue
            items.append({"claim_id": clean_cid, "source_id": source_id, "label": label})
        if items:
            return items
    return []


def _cached_lane_counts(
    loaded: audit_cache._LoadedDiskCache | None,
    ns: audit_cache.AuditKind,
) -> dict[str, int]:
    if loaded is None:
        return {}
    entries, _order = loaded[ns]
    counts: dict[str, int] = {}
    for entry in entries.values():
        if not isinstance(entry, dict) or audit_cache.has_any_float(entry):
            continue
        raw_verdicts = entry.get("verdicts")
        if isinstance(raw_verdicts, Mapping):
            for raw_label in raw_verdicts.values():
                norm = (
                    audit_cache.normalize_claim_verdict_label(raw_label)
                    if isinstance(raw_label, str)
                    else None
                )
                if norm is not None and norm in CLAIM_VERDICT_LABELS:
                    counts[norm] = counts.get(norm, 0) + 1
            continue
        raw_label = entry.get("verdict")
        norm = (
            audit_cache.normalize_claim_verdict_label(raw_label)
            if isinstance(raw_label, str)
            else None
        )
        if norm is not None and norm in CLAIM_VERDICT_LABELS:
            counts[norm] = counts.get(norm, 0) + 1
    return counts


def summarize_decision_check_details(
    cache_dir: Path | None,
    *,
    ir_sha256: str = "",
) -> dict[str, Any] | None:
    """Strictly read-only, float-free summary of Decision AI check details for UI projection."""
    if cache_dir is None:
        return None
    target_dir = Path(cache_dir)
    dir_abs = target_dir if target_dir.is_absolute() else Path(os.path.abspath(target_dir))
    try:
        refuse_absolute_symlink_chain(dir_abs)
    except OSError:
        return None
    if is_link(dir_abs) or not audit_cache.is_safe_regular_dir(dir_abs):
        return None
    if hasattr(os, "O_DIRECTORY"):
        try:
            dir_flags = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0)
            dfd = os.open(dir_abs, dir_flags)
        except OSError:
            return None
        try:
            prov_payload = audit_cache.read_bounded_json_dict(
                PROVENANCE_RUNS_FILENAME,
                max_bytes=MAX_PROVENANCE_BYTES,
                dir_fd=dfd,
            )
            cache_payload = audit_cache.read_bounded_json_dict(
                audit_cache.AUDIT_CACHE_FILENAME,
                max_bytes=audit_cache.MAX_AUDIT_CACHE_BYTES,
                dir_fd=dfd,
            )
            runs, _verdicts, stored_checks = _parse_provenance_payload(prov_payload)
            loaded = audit_cache.parse_disk_cache_payload(cache_payload)
        except (OSError, ValueError, RecursionError):
            return None
        finally:
            os.close(dfd)
    else:
        try:
            dir_resolved = dir_abs.resolve()
            prov_child = dir_abs / PROVENANCE_RUNS_FILENAME
            cache_child = dir_abs / audit_cache.AUDIT_CACHE_FILENAME
            prov_confined = (
                not is_link(prov_child)
                and prov_child.exists()
                and prov_child.resolve(strict=True).is_relative_to(dir_resolved)
            )
            cache_confined = (
                not is_link(cache_child)
                and cache_child.exists()
                and cache_child.resolve(strict=True).is_relative_to(dir_resolved)
            )
            prov_payload = (
                audit_cache.read_bounded_json_dict(
                    prov_child,
                    max_bytes=MAX_PROVENANCE_BYTES,
                    dir_fd=None,
                )
                if prov_confined
                else None
            )
            cache_payload = (
                audit_cache.read_bounded_json_dict(
                    cache_child,
                    max_bytes=audit_cache.MAX_AUDIT_CACHE_BYTES,
                    dir_fd=None,
                )
                if cache_confined
                else None
            )
            runs, _verdicts, stored_checks = _parse_provenance_payload(prov_payload)
            loaded = audit_cache.parse_disk_cache_payload(cache_payload)
        except (OSError, ValueError, RecursionError):
            return None

    papers_ranked: int | None = None
    for run in reversed(runs):
        if run.get("stage") == "discovery_rerank":
            ic = run.get("items_checked")
            if type(ic) is int and 1 <= ic <= MAX_ITEMS_CHECKED:
                papers_ranked = ic
                break

    plan_items = _latest_plan_items_from_cache(loaded)

    target_sha = ir_sha256.strip().lower() if isinstance(ir_sha256, str) else ""
    draft_items: list[dict[str, Any]] = []
    if (
        stored_checks is not None
        and _IR_SHA256_RE.fullmatch(target_sha)
        and stored_checks["ir_sha256"] == target_sha
    ):
        draft_items = [dict(item) for item in stored_checks["items"]]

    has_text_items = any(item.get("lane") == "text" for item in draft_items)
    has_visual_items = any(item.get("lane") == "visual" for item in draft_items)
    cached_text_counts = {} if has_text_items else _cached_lane_counts(loaded, "claim")
    cached_visual_counts = (
        {} if has_visual_items else _cached_lane_counts(loaded, "claim_multimodal")
    )

    if (
        papers_ranked is None
        and not plan_items
        and not draft_items
        and not cached_text_counts
        and not cached_visual_counts
    ):
        return None
    result: dict[str, Any] = {
        "papers_ranked": papers_ranked,
        "plan_items": plan_items,
        "draft_items": draft_items,
        "cached_text_counts": cached_text_counts,
        "cached_visual_counts": cached_visual_counts,
    }
    return None if audit_cache.has_any_float(result) else result


def summarize_decision_source_verdicts(
    cache_dir: Path | None,
    *,
    ir_sha256: str,
) -> dict[str, dict[str, int]] | None:
    """Strictly read-only lookup of per-source verdict counts matching ``ir_sha256``."""
    if cache_dir is None or not isinstance(ir_sha256, str):
        return None
    target_sha = ir_sha256.strip().lower()
    if not _IR_SHA256_RE.fullmatch(target_sha):
        return None
    target_dir = Path(cache_dir)
    if not audit_cache.is_safe_regular_dir(target_dir):
        return None
    payload = audit_cache.read_bounded_json_dict(
        target_dir / PROVENANCE_RUNS_FILENAME,
        max_bytes=MAX_PROVENANCE_BYTES,
    )
    if (
        payload is None
        or type(payload.get("schema_version")) is not int
        or payload.get("schema_version") != PROVENANCE_RUNS_SCHEMA_VERSION
        or audit_cache.has_any_float(payload)
    ):
        return None
    stored = _sanitize_draft_source_verdicts(payload.get("draft_source_verdicts"))
    if stored is None or stored["ir_sha256"] != target_sha:
        return None
    return {sid: dict(counts) for sid, counts in stored["by_source"].items()}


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
