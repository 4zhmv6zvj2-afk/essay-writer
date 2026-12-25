"""Bounded, symlink-guarded, float-free Decision AI run-provenance sidecar store."""

from __future__ import annotations

import json
import re
import stat
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from decision_model import scrub_local_paths
from decision_model.cache import has_any_float
from decision_model.runtime import DecisionFallbackTracker
from decision_model.types import ALLOWED_DIAG_OUTCOMES, ALLOWED_DIAG_PROVIDERS
from essay_writer.decisions import adapter as decision_client
from essay_writer.decisions import cache_io
from essay_writer.diagnostics import redaction
from essay_writer.domain.claim_audit import CLAIM_VERDICT_LABELS
from essay_writer.workspace import durable
from essay_writer.workspace.paths import ARCHIVED_NAME, is_link

PROVENANCE_RUNS_FILENAME: Final[str] = ".decision-audit-provenance.json"
PROVENANCE_RUNS_LOCK_FILENAME: Final[str] = ".decision-audit-provenance.lock"
PROVENANCE_RUNS_SCHEMA_VERSION: Final[int] = 1
MAX_PROVENANCE_RUNS: Final[int] = 32
MAX_PROVENANCE_BYTES: Final[int] = 32 * 1024
MAX_DRAFT_SOURCE_VERDICTS: Final[int] = 500
MAX_ITEMS_CHECKED: Final[int] = 10_000
MAX_DRAFT_CLAIM_CHECKS: Final[int] = 40
MAX_CHECK_SOURCES_PER_CLAIM: Final[int] = 8
IR_SHA256_RE: Final[re.Pattern[str]] = re.compile(r"\A[0-9a-f]{64}\Z")
SOURCE_ID_RE: Final[re.Pattern[str]] = re.compile(r"\AS[1-9]\d{0,9}\Z")
_CHECK_ID_RE: Final[re.Pattern[str]] = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}\Z")
_CHECK_LANES: Final[frozenset[str]] = frozenset({"text", "visual"})

PROVENANCE_STAGE_ORDER: Final[tuple[str, ...]] = (
    "discovery_rerank",
    "plan_audit",
    "claim_audit_text",
    "claim_audit_visual",
)
PROVENANCE_STAGES: Final[frozenset[str]] = frozenset(PROVENANCE_STAGE_ORDER)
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
    return " ".join(cleaned.split()).strip()[:max_chars]


def sanitize_provenance_provider_item(raw: object) -> dict[str, str] | None:
    """Validate and redact a single provider/model/prompt-version provenance record."""
    if not isinstance(raw, Mapping) or has_any_float(raw):
        return None
    provider = _canonical_provenance_provider(raw.get("provider"))
    model = _scrub_provenance_token(raw.get("model"), max_chars=80)
    if provider is None or model is None:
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
    if not isinstance(raw, Mapping) or has_any_float(raw):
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
    backup_used = None if raw_backup is None else _canonical_provenance_provider(raw_backup)
    if (
        (raw_backup is not None and backup_used is None)
        or backup_used == failed_provider
        or (not fallback_to_local and backup_used is None)
    ):
        return None
    return {
        "failed_provider": failed_provider,
        "outcome": outcome,
        "backup_used": backup_used,
        "fallback_to_local": fallback_to_local,
    }


def _dedupe_sanitized(
    raw_items: object,
    sanitizer: Any,
    key_fields: tuple[str, ...],
) -> list[dict[str, Any]]:
    if not isinstance(raw_items, (list, tuple)):
        return []
    out: list[dict[str, Any]] = []
    seen: set[tuple[Any, ...]] = set()
    for raw in raw_items:
        cleaned = sanitizer(raw)
        if cleaned is None:
            continue
        key = tuple(
            cleaned.get(field, "" if field == "prompt_version" else None) for field in key_fields
        )
        if key not in seen:
            seen.add(key)
            out.append(cleaned)
    return out


def _sanitize_provenance_run(raw: object) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping) or has_any_float(raw):
        return None
    stage = raw.get("stage")
    if not isinstance(stage, str) or stage not in PROVENANCE_STAGES:
        return None
    clean_providers = _dedupe_sanitized(
        raw.get("providers_used", ()),
        sanitize_provenance_provider_item,
        ("provider", "model", "prompt_version"),
    )
    clean_hops = _dedupe_sanitized(
        raw.get("fallback_hops", ()),
        _sanitize_provenance_hop_item,
        ("failed_provider", "outcome", "backup_used", "fallback_to_local"),
    )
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
    return None if has_any_float(out) else out


def _validate_provenance_runs(raw: object) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    cleaned = [run for item in raw if (run := _sanitize_provenance_run(item)) is not None]
    return cleaned[-MAX_PROVENANCE_RUNS:] if len(cleaned) > MAX_PROVENANCE_RUNS else cleaned


def fallback_hops_from_tracker(tracker: DecisionFallbackTracker) -> list[dict[str, Any]]:
    """Build allowlisted, float-free fallback hop records from a ``DecisionFallbackTracker``."""
    snap = tracker.snapshot()
    raw_failures, raw_successes = snap.get("failures"), snap.get("success_providers")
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
        failed_p, outcome = item.get("provider"), item.get("outcome")
        if not isinstance(failed_p, str) or failed_p not in ALLOWED_DIAG_PROVIDERS:
            continue
        canon_failed = _canonical_provenance_provider(failed_p)
        backup_used = next((p for p in success_providers if p != failed_p), None)
        canon_backup = _canonical_provenance_provider(backup_used) if backup_used else None
        if canon_failed is None or (backup_used is not None and canon_backup is None):
            continue
        canon_backup = None if canon_backup == canon_failed else canon_backup
        hop = _sanitize_provenance_hop_item(
            {
                "failed_provider": canon_failed,
                "outcome": outcome,
                "backup_used": canon_backup,
                "fallback_to_local": fell_back_to_local,
            }
        )
        if hop is not None:
            hops.append(hop)
    return hops


def sanitize_draft_source_verdicts(raw: object) -> dict[str, Any] | None:
    """Validate float-free per-source verdict counts tied to a 64-hex ``ir_sha256``."""
    if not isinstance(raw, Mapping) or has_any_float(raw):
        return None
    raw_sha, raw_by_source = raw.get("ir_sha256"), raw.get("by_source")
    if (
        not isinstance(raw_sha, str)
        or not IR_SHA256_RE.fullmatch(raw_sha)
        or not isinstance(raw_by_source, Mapping)
    ):
        return None
    clean_by_source: dict[str, dict[str, int]] = {}
    for sid, raw_counts in raw_by_source.items():
        if len(clean_by_source) >= MAX_DRAFT_SOURCE_VERDICTS:
            break
        if (
            not isinstance(sid, str)
            or not SOURCE_ID_RE.fullmatch(sid)
            or not isinstance(raw_counts, Mapping)
        ):
            continue
        clean_counts = {
            label: count
            for label, count in raw_counts.items()
            if isinstance(label, str)
            and label in CLAIM_VERDICT_LABELS
            and type(count) is int
            and count > 0
        }
        if clean_counts:
            clean_by_source[sid] = clean_counts
    if not clean_by_source or has_any_float(clean_by_source):
        return None
    return {"ir_sha256": raw_sha, "by_source": clean_by_source}


def clean_check_id(raw: object) -> str | None:
    """Return ``raw`` when it matches the strict allowlisted check-ID token pattern."""
    return raw if isinstance(raw, str) and _CHECK_ID_RE.fullmatch(raw) else None


def _sanitize_draft_claim_checks(raw: object) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping) or has_any_float(raw):
        return None
    raw_sha, raw_items = raw.get("ir_sha256"), raw.get("items")
    if (
        not isinstance(raw_sha, str)
        or not IR_SHA256_RE.fullmatch(raw_sha)
        or not isinstance(raw_items, (list, tuple))
    ):
        return None
    clean_items: list[dict[str, Any]] = []
    for entry in raw_items:
        if len(clean_items) >= MAX_DRAFT_CLAIM_CHECKS:
            break
        if not isinstance(entry, Mapping) or has_any_float(entry):
            continue
        sec_id = clean_check_id(entry.get("section_id"))
        sent_id = clean_check_id(entry.get("sentence_id"))
        verdict, lane, raw_sids = entry.get("verdict"), entry.get("lane"), entry.get("source_ids")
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
        clean_sids = list(
            dict.fromkeys(
                sid for sid in raw_sids if isinstance(sid, str) and SOURCE_ID_RE.fullmatch(sid)
            )
        )[:MAX_CHECK_SOURCES_PER_CLAIM]
        if clean_sids:
            clean_items.append(
                {
                    "section_id": sec_id,
                    "sentence_id": sent_id,
                    "source_ids": clean_sids,
                    "verdict": verdict,
                    "lane": lane,
                }
            )
    if not clean_items or has_any_float(clean_items):
        return None
    return {"ir_sha256": raw_sha, "items": clean_items}


def parse_provenance_payload(
    payload: dict[str, Any] | None,
) -> tuple[list[dict[str, Any]], dict[str, Any] | None, dict[str, Any] | None]:
    """Parse a decoded schema-v1 provenance sidecar object into validated components."""
    if (
        payload is None
        or type(payload.get("schema_version")) is not int
        or payload.get("schema_version") != PROVENANCE_RUNS_SCHEMA_VERSION
    ):
        return [], None, None
    runs = _validate_provenance_runs(payload.get("provenance_runs"))
    if has_any_float(payload):
        return runs, None, None
    return (
        runs,
        sanitize_draft_source_verdicts(payload.get("draft_source_verdicts")),
        _sanitize_draft_claim_checks(payload.get("draft_claim_checks")),
    )


def read_provenance_state(
    cache_dir: Path,
) -> tuple[list[dict[str, Any]], dict[str, Any] | None, dict[str, Any] | None]:
    """Load and parse ``.decision-audit-provenance.json`` from ``cache_dir`` if safe."""
    if not cache_io.is_safe_regular_dir(cache_dir):
        return [], None, None
    payload = cache_io.read_bounded_json_dict(
        cache_dir / PROVENANCE_RUNS_FILENAME,
        max_bytes=MAX_PROVENANCE_BYTES,
    )
    return parse_provenance_payload(payload)


def _serialize_and_fit_provenance_runs(
    provenance_runs: Sequence[Mapping[str, Any]],
    *,
    draft_source_verdicts: Mapping[str, Any] | None = None,
    draft_claim_checks: Mapping[str, Any] | None = None,
) -> str | None:
    clean_runs = _validate_provenance_runs(list(provenance_runs))
    clean_verdicts = sanitize_draft_source_verdicts(draft_source_verdicts)
    clean_claim_checks = _sanitize_draft_claim_checks(draft_claim_checks)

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

    while clean_runs or clean_verdicts is not None or clean_claim_checks is not None:
        payload_text = _encode()
        if len(payload_text.encode("utf-8")) <= MAX_PROVENANCE_BYTES:
            return payload_text
        if clean_runs:
            clean_runs.pop(0)
        elif clean_verdicts is not None:
            clean_verdicts = None
        else:
            clean_claim_checks = None
    return None


def _target_is_archived(target_dir: Path, essay_id: str | None) -> bool:
    if essay_id is not None:
        return cache_io.is_archived_dir(target_dir, essay_id)
    marker = target_dir / ARCHIVED_NAME
    try:
        return is_link(marker) or marker.exists()
    except OSError:
        return True


def _is_regular_or_missing(path: Path) -> bool:
    if is_link(path):
        return False
    try:
        st = path.lstat()
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return not stat.S_ISLNK(st.st_mode) and stat.S_ISREG(st.st_mode)


def _update_provenance_file(
    target_dir: Path,
    *,
    essay_id: str | None,
    new_run: dict[str, Any] | None = None,
    new_verdicts: dict[str, Any] | None = None,
    new_claim_checks: dict[str, Any] | None = None,
) -> None:
    """Atomically read-modify-write the provenance sidecar under a 0600 file lock."""
    prov_path = target_dir / PROVENANCE_RUNS_FILENAME
    lock_path = target_dir / PROVENANCE_RUNS_LOCK_FILENAME
    if (
        _target_is_archived(target_dir, essay_id)
        or not cache_io.is_safe_regular_dir(target_dir)
        or durable.repo_save_refused(prov_path)
        or not _is_regular_or_missing(prov_path)
        or not _is_regular_or_missing(lock_path)
    ):
        return
    try:
        durable.refuse_repo_write(prov_path)
        with durable.file_lock(lock_path, file_mode=0o600):
            if (
                _target_is_archived(target_dir, essay_id)
                or not cache_io.is_safe_regular_dir(target_dir)
                or not _is_regular_or_missing(prov_path)
            ):
                return
            runs, existing_verdicts, existing_checks = read_provenance_state(target_dir)
            if new_run is not None:
                runs.append(new_run)
            payload_text = _serialize_and_fit_provenance_runs(
                runs,
                draft_source_verdicts=(existing_verdicts if new_verdicts is None else new_verdicts),
                draft_claim_checks=existing_checks
                if new_claim_checks is None
                else new_claim_checks,
            )
            if payload_text is not None:
                durable.replace_secret_text(prov_path, payload_text)
    except (OSError, durable.RepoSaveRefused, RuntimeError):
        return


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
        "items_checked": items_checked,
    }
    sanitized_run = _sanitize_provenance_run(run_payload)
    sanitized_verdicts = sanitize_draft_source_verdicts(draft_source_verdicts)
    sanitized_checks = _sanitize_draft_claim_checks(draft_claim_checks)
    if sanitized_run is None and sanitized_verdicts is None and sanitized_checks is None:
        return
    _update_provenance_file(
        Path(cache_dir),
        essay_id=essay_id,
        new_run=sanitized_run,
        new_verdicts=sanitized_verdicts,
        new_claim_checks=sanitized_checks,
    )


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
    sanitized_verdicts = sanitize_draft_source_verdicts(
        {"ir_sha256": ir_sha256, "by_source": verdicts_by_source}
    )
    target_sha = ir_sha256.strip().lower() if isinstance(ir_sha256, str) else ""
    sanitized_checks: dict[str, Any] | None = None
    if isinstance(draft_claim_checks, Mapping):
        candidate_checks = _sanitize_draft_claim_checks(draft_claim_checks)
        if candidate_checks is not None and candidate_checks["ir_sha256"] == target_sha:
            sanitized_checks = candidate_checks
    elif isinstance(draft_claim_checks, (list, tuple)):
        sanitized_checks = _sanitize_draft_claim_checks(
            {"ir_sha256": ir_sha256, "items": list(draft_claim_checks)}
        )
    if sanitized_verdicts is None and sanitized_checks is None:
        return
    _update_provenance_file(
        Path(cache_dir),
        essay_id=essay_id,
        new_verdicts=sanitized_verdicts,
        new_claim_checks=sanitized_checks,
    )
