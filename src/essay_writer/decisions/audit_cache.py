"""Bounded, symlink-guarded, float-free disk/memory cache for semantic decision audits."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import threading
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Final, Literal

from decision_model import DEFAULT_SENTINEL_PROMPT_VERSION, scrub_local_paths
from decision_model.cache import has_any_float as _dm_has_any_float
from decision_model.cache import sha256_canonical as _dm_sha256_canonical
from decision_model.runtime import DecisionFallbackTracker
from decision_model.types import ALLOWED_DIAG_OUTCOMES, ALLOWED_DIAG_PROVIDERS
from essay_writer.decisions import adapter as decision_client
from essay_writer.diagnostics import redaction
from essay_writer.domain.claim_audit import (
    CLAIM_VERDICT_LABELS,
    VALID_SEMANTIC_ADVISORY_FLAGS,
    ClaimVerdictLabel,
    normalize_claim_verdict_label,
)
from essay_writer.domain.ir import AssignmentContract, EvidenceRecord
from essay_writer.domain.source_relevance import sanitize_decision_text
from essay_writer.workspace import durable
from essay_writer.workspace.paths import ARCHIVED_NAME
from essay_writer.workspace.paths import is_archived as _is_archived_essay
from essay_writer.workspace.paths import work_dir as _essay_work_dir

AuditKind = Literal["plan", "claim", "claim_multimodal"]

AUDIT_CACHE_FILENAME: Final[str] = ".decision-audit-cache.json"
AUDIT_CACHE_LOCK_FILENAME: Final[str] = ".decision-audit-cache.lock"
PROVENANCE_RUNS_FILENAME: Final[str] = ".decision-audit-provenance.json"
PROVENANCE_RUNS_LOCK_FILENAME: Final[str] = ".decision-audit-provenance.lock"
AUDIT_CACHE_SCHEMA_VERSION: Final[int] = 2
PROVENANCE_RUNS_SCHEMA_VERSION: Final[int] = 1
MAX_PLAN_CACHE_ENTRIES: Final[int] = 64
MAX_CLAIM_CACHE_ENTRIES: Final[int] = 512
MAX_MULTIMODAL_CACHE_ENTRIES: Final[int] = 128
MAX_SENTINEL_CACHE_ENTRIES: Final[int] = 256
MAX_PROVENANCE_RUNS: Final[int] = 32
MAX_PROVENANCE_BYTES: Final[int] = 32 * 1024
MAX_AUDIT_CACHE_ENTRIES: Final[int] = MAX_PLAN_CACHE_ENTRIES
AUDIT_CACHE_NAMESPACE_CAPS: Final[dict[AuditKind, int]] = {
    "plan": MAX_PLAN_CACHE_ENTRIES,
    "claim": MAX_CLAIM_CACHE_ENTRIES,
    "claim_multimodal": MAX_MULTIMODAL_CACHE_ENTRIES,
}
_CACHE_NAMESPACES: Final[tuple[AuditKind, ...]] = ("plan", "claim", "claim_multimodal")
_PROVENANCE_STAGE_ORDER: Final[tuple[str, ...]] = (
    "discovery_rerank",
    "plan_audit",
    "claim_audit_text",
    "claim_audit_visual",
)
PROVENANCE_STAGES: Final[frozenset[str]] = frozenset(_PROVENANCE_STAGE_ORDER)
_NAMESPACE_TO_STAGE: Final[dict[AuditKind, str]] = {
    "plan": "plan_audit",
    "claim": "claim_audit_text",
    "claim_multimodal": "claim_audit_visual",
}
_CANONICAL_PROVIDERS: Final[frozenset[str]] = frozenset(
    {"google_cloud", "gemini", "typesafe", "openrouter"}
)
MAX_AUDIT_CACHE_BYTES: Final[int] = 256 * 1024
MAX_AUDIT_ITEMS: Final[int] = 20
MAX_RANGE_PAGES: Final[int] = 3
PLAN_AUDIT_PROMPT_VERSION: Final[str] = "plan_audit_v4"
CLAIM_AUDIT_PROMPT_VERSION: Final[str] = "claim_audit_v5"
MULTIMODAL_CLAIM_AUDIT_PROMPT_VERSION: Final[str] = "claim_multimodal_audit_v4"
SENTINEL_PROMPT_VERSION: Final[str] = DEFAULT_SENTINEL_PROMPT_VERSION

PLAN_VERDICT_LABELS: Final[frozenset[str]] = frozenset(
    {"supports_claim", "partial_or_weak", "not_addressed", "contradicts_claim"}
)
LEGACY_PLAN_LABEL_ALIASES: Final[dict[str, str]] = {"weak_or_tangential": "partial_or_weak"}

_PDF_TRAILER_ID_RE: Final[re.Pattern[bytes]] = re.compile(
    rb"/ID\s*+\[\s*+<[0-9A-Fa-f]{1,64}>\s*+<[0-9A-Fa-f]{1,64}>\s*+\]"
)
_PDF_META_DATE_RE: Final[re.Pattern[bytes]] = re.compile(
    rb"/(?:CreationDate|ModDate)\s*+\([^)]{1,40}\)"
)


def _rendered_attachment_sha256(mime_type: str, raw_bytes: bytes) -> str:
    """Hash rendered PDF slice / PNG bytes deterministically across save timestamps and IDs."""
    if mime_type == "application/pdf":
        payload = _PDF_META_DATE_RE.sub(b"", _PDF_TRAILER_ID_RE.sub(b"/ID[]", raw_bytes))
    else:
        payload = raw_bytes
    return hashlib.sha256(payload).hexdigest()


_CacheNamespaceState = tuple[dict[str, dict[str, Any]], list[str]]
_CacheNamespaces = dict[AuditKind, _CacheNamespaceState]


class _LoadedDiskCache(dict[AuditKind, _CacheNamespaceState]):
    """Namespace mapping carrying optional top-level ``sentinel`` state from one disk read."""

    def __init__(
        self,
        namespaces: Mapping[AuditKind, _CacheNamespaceState],
        sentinel: _CacheNamespaceState | None = None,
    ) -> None:
        super().__init__(namespaces)
        self.sentinel: _CacheNamespaceState = sentinel if sentinel is not None else ({}, [])


_MEM_CACHE_LOCK = threading.Lock()
_MEM_CACHE: dict[AuditKind, OrderedDict[tuple[str, str], dict[str, Any]]] = {}
_MEM_SENTINEL_CACHE: OrderedDict[tuple[str, str], dict[str, Any]] = OrderedDict()


def reset_audit_cache_for_tests() -> None:
    """Clear the process-local in-memory audit LRU cache (used by pytest fixtures)."""
    with _MEM_CACHE_LOCK:
        _MEM_CACHE.clear()
        _MEM_SENTINEL_CACHE.clear()


def scrub_audit_text(text: object, *, max_chars: int) -> str:
    """Scrub PII, secrets, paths, HTML/JATS, and BiDi/control chars while preserving academic tags."""
    if not isinstance(text, str) or not text or max_chars <= 0:
        return ""
    pre_limit = max(max_chars * 2, 4096)
    cleaned = text
    for _ in range(3):
        next_cleaned = sanitize_decision_text(cleaned, max_chars=pre_limit)
        if not next_cleaned:
            return ""
        if next_cleaned == cleaned:
            break
        cleaned = next_cleaned
    cleaned = redaction.scrub(cleaned)
    cleaned = scrub_local_paths(cleaned)
    cleaned = " ".join(cleaned.split()).strip()
    if len(cleaned) <= max_chars:
        return cleaned
    if max_chars <= 3:
        return cleaned[:max_chars]
    return cleaned[: max_chars - 3].rstrip() + "..."


def _sha256_canonical(obj: object) -> str:
    return _dm_sha256_canonical(obj)


def _resolve_cache_dir(essay_id: str, cache_dir: Path | None) -> Path:
    if cache_dir is not None:
        return Path(cache_dir)
    return _essay_work_dir(essay_id)


def _is_safe_regular_dir(directory: Path) -> bool:
    try:
        st = directory.lstat()
    except OSError:
        return False
    return stat.S_ISDIR(st.st_mode) and not stat.S_ISLNK(st.st_mode)


def _is_archived_dir(cache_dir: Path, essay_id: str) -> bool:
    try:
        if (cache_dir / ARCHIVED_NAME).exists():
            return True
    except OSError:
        return True
    try:
        return _is_archived_essay(essay_id)
    except ValueError:
        return False


def _allowed_labels_for_kind(audit_kind: AuditKind) -> frozenset[str]:
    if audit_kind == "plan":
        return PLAN_VERDICT_LABELS
    return CLAIM_VERDICT_LABELS


def _has_any_float(obj: object) -> bool:
    return _dm_has_any_float(obj)


def _is_provider_compatible_with_preference(
    canonical_resolved: str | None,
    *,
    audit_kind: AuditKind,
    provider_preference: str,
    expected_primary_provider: str | None = None,
) -> bool:
    if canonical_resolved not in {"google_cloud", "gemini", "typesafe", "openrouter"}:
        return False
    if audit_kind == "claim_multimodal" and canonical_resolved not in {"google_cloud", "gemini"}:
        return False
    canonical_pref = decision_client.normalize_provider_preference(provider_preference)
    if canonical_pref in {"google_cloud", "gemini", "typesafe", "openrouter"}:
        return canonical_resolved == canonical_pref
    if canonical_pref == "auto":
        canonical_expected = decision_client.normalize_provider_preference(
            expected_primary_provider
        )
        return (
            canonical_expected in {"google_cloud", "gemini", "typesafe", "openrouter"}
            and canonical_resolved == canonical_expected
        )
    return False


def _validate_cache_entry_full(
    entry: object,
    *,
    expected_kind: AuditKind,
    provider_preference: str,
    expected_primary_provider: str | None = None,
) -> tuple[dict[str, str], tuple[str, ...]] | None:
    if not isinstance(entry, dict) or _has_any_float(entry):
        return None
    if entry.get("audit_kind") != expected_kind:
        return None
    resolved_provider = entry.get("resolved_provider")
    if not isinstance(resolved_provider, str) or not resolved_provider.strip():
        return None
    canonical_resolved = decision_client.normalize_provider_preference(resolved_provider)
    if not _is_provider_compatible_with_preference(
        canonical_resolved,
        audit_kind=expected_kind,
        provider_preference=provider_preference,
        expected_primary_provider=expected_primary_provider,
    ):
        return None
    raw_verdicts = entry.get("verdicts")
    if not isinstance(raw_verdicts, dict) or not raw_verdicts:
        return None
    allowed = _allowed_labels_for_kind(expected_kind)
    validated: dict[str, str] = {}
    for k, v in raw_verdicts.items():
        if not isinstance(k, str) or not k or not isinstance(v, str):
            return None
        canon_v = (
            LEGACY_PLAN_LABEL_ALIASES.get(v, v)
            if expected_kind == "plan"
            else (normalize_claim_verdict_label(v) or v)
        )
        if canon_v not in allowed:
            return None
        validated[k] = canon_v
    failed_pages: tuple[str, ...] = ()
    if "render_failed_pages" in entry:
        raw_failed = entry.get("render_failed_pages")
        if not isinstance(raw_failed, list):
            return None
        cleaned_failed: list[str] = []
        for item in raw_failed:
            if not isinstance(item, str) or not item.strip():
                return None
            cleaned_failed.append(item.strip())
        failed_pages = tuple(sorted(set(cleaned_failed)))
    return validated, failed_pages


def _validate_cache_entry(
    entry: object,
    *,
    expected_kind: AuditKind,
    provider_preference: str,
    expected_primary_provider: str | None = None,
) -> dict[str, str] | None:
    validated = _validate_cache_entry_full(
        entry,
        expected_kind=expected_kind,
        provider_preference=provider_preference,
        expected_primary_provider=expected_primary_provider,
    )
    return validated[0] if validated is not None else None


def _empty_cache_namespaces() -> _CacheNamespaces:
    return {ns: ({}, []) for ns in _CACHE_NAMESPACES}


def _prune_cache_state(
    entries: Mapping[str, Any],
    order: Sequence[Any],
) -> _CacheNamespaceState:
    clean_entries = {k: v for k, v in entries.items() if isinstance(k, str) and isinstance(v, dict)}
    seen_order: set[str] = set()
    clean_order_rev: list[str] = []
    for k in reversed(order):
        if isinstance(k, str) and k in clean_entries and k not in seen_order:
            seen_order.add(k)
            clean_order_rev.append(k)
    clean_order_rev.reverse()
    pruned_entries = {k: clean_entries[k] for k in clean_order_rev}
    return pruned_entries, clean_order_rev


def _canonical_claim_advisory_flags(raw: object) -> tuple[str, ...] | None:
    if raw is None:
        return ()
    if not isinstance(raw, (list, tuple)):
        return None
    present: set[str] = set()
    for item in raw:
        if not isinstance(item, str) or item not in VALID_SEMANTIC_ADVISORY_FLAGS:
            return None
        present.add(item)
    return tuple(
        flag for flag in ("secondary_citation_risk", "close_paraphrase_verify") if flag in present
    )


def _validate_single_claim_entry(
    entry: object,
    *,
    expected_kind: Literal["claim", "claim_multimodal"],
    provider_preference: str,
    expected_primary_provider: str | None = None,
) -> tuple[ClaimVerdictLabel, tuple[str, ...], str, str] | None:
    if not isinstance(entry, dict) or _has_any_float(entry):
        return None
    if entry.get("audit_kind") != expected_kind:
        return None
    resolved_provider = entry.get("resolved_provider")
    if not isinstance(resolved_provider, str) or not resolved_provider.strip():
        return None
    canonical_resolved = decision_client.normalize_provider_preference(resolved_provider)
    if canonical_resolved is None or not _is_provider_compatible_with_preference(
        canonical_resolved,
        audit_kind=expected_kind,
        provider_preference=provider_preference,
        expected_primary_provider=expected_primary_provider,
    ):
        return None
    raw_model = entry.get("resolved_model", "")
    if not isinstance(raw_model, str):
        return None
    verdict = normalize_claim_verdict_label(entry.get("verdict"))
    if verdict is None or verdict not in CLAIM_VERDICT_LABELS:
        return None
    advisory_flags: tuple[str, ...] = ()
    if "advisory_flags" in entry:
        parsed_adv = _canonical_claim_advisory_flags(entry.get("advisory_flags"))
        if parsed_adv is None:
            return None
        advisory_flags = parsed_adv
    return verdict, advisory_flags, canonical_resolved, raw_model.strip()[:80]  # type: ignore[return-value]


def _validate_sentinel_entry(
    entry: object,
    *,
    audit_kind: Literal["claim", "claim_multimodal"],
    provider_preference: str,
    expected_primary_provider: str | None = None,
) -> bool | None:
    if not isinstance(entry, dict) or _has_any_float(entry):
        return None
    flagged = entry.get("flagged")
    if type(flagged) is not bool:
        return None
    resolved_provider = entry.get("resolved_provider")
    if not isinstance(resolved_provider, str) or not resolved_provider.strip():
        return None
    canonical_resolved = decision_client.normalize_provider_preference(resolved_provider)
    if not _is_provider_compatible_with_preference(
        canonical_resolved,
        audit_kind=audit_kind,
        provider_preference=provider_preference,
        expected_primary_provider=expected_primary_provider,
    ):
        return None
    resolved_model = entry.get("resolved_model")
    if not isinstance(resolved_model, str):
        return None
    return flagged


def _validate_failed_page_entry(
    entry: object,
    *,
    provider_preference: str,
    expected_primary_provider: str | None = None,
) -> tuple[str, ...] | None:
    if not isinstance(entry, dict) or _has_any_float(entry):
        return None
    if entry.get("audit_kind") != "claim_multimodal":
        return None
    resolved_provider = entry.get("resolved_provider")
    if not isinstance(resolved_provider, str) or not resolved_provider.strip():
        return None
    canonical_resolved = decision_client.normalize_provider_preference(resolved_provider)
    if not _is_provider_compatible_with_preference(
        canonical_resolved,
        audit_kind="claim_multimodal",
        provider_preference=provider_preference,
        expected_primary_provider=expected_primary_provider,
    ):
        return None
    raw_failed = entry.get("render_failed_pages")
    if not isinstance(raw_failed, list) or not raw_failed:
        return None
    cleaned_failed: list[str] = []
    for item in raw_failed:
        if not isinstance(item, str) or not item.strip():
            return None
        cleaned_failed.append(item.strip())
    return tuple(sorted(set(cleaned_failed)))


def _sanitize_cache_entry_for_write(
    audit_kind: AuditKind,
    raw_entry: Mapping[str, Any],
    *,
    provider_preference: str,
    expected_primary_provider: str | None = None,
) -> dict[str, Any] | None:
    if audit_kind not in AUDIT_CACHE_NAMESPACE_CAPS:
        return None
    if not isinstance(raw_entry, Mapping) or _has_any_float(raw_entry):
        return None
    if raw_entry.get("audit_kind") != audit_kind:
        return None
    resolved_provider = raw_entry.get("resolved_provider")
    if not isinstance(resolved_provider, str) or not resolved_provider.strip():
        return None
    canonical_provider = decision_client.normalize_provider_preference(resolved_provider)
    if not _is_provider_compatible_with_preference(
        canonical_provider,
        audit_kind=audit_kind,
        provider_preference=provider_preference,
        expected_primary_provider=expected_primary_provider,
    ):
        return None
    resolved_model = str(raw_entry.get("resolved_model", "")).strip()[:80]
    out: dict[str, Any] = {
        "audit_kind": audit_kind,
        "resolved_provider": canonical_provider,
        "resolved_model": resolved_model,
    }
    raw_pv = raw_entry.get("prompt_version")
    if isinstance(raw_pv, str) and raw_pv.strip():
        out["prompt_version"] = raw_pv.strip()
    raw_gsha = raw_entry.get("graph_sha256")
    if isinstance(raw_gsha, str) and raw_gsha.strip():
        out["graph_sha256"] = raw_gsha.strip()

    allowed = _allowed_labels_for_kind(audit_kind)
    has_payload = False
    if "verdicts" in raw_entry:
        raw_verdicts = raw_entry.get("verdicts")
        if not isinstance(raw_verdicts, Mapping):
            return None
        clean_verdicts = {
            str(k): str(v)
            for k, v in raw_verdicts.items()
            if isinstance(k, str) and k and isinstance(v, str) and v in allowed
        }
        if not clean_verdicts:
            return None
        out["verdicts"] = clean_verdicts
        has_payload = True
    elif "verdict" in raw_entry and audit_kind in {"claim", "claim_multimodal"}:
        verdict = normalize_claim_verdict_label(raw_entry.get("verdict"))
        if verdict is None or verdict not in CLAIM_VERDICT_LABELS:
            return None
        out["verdict"] = verdict
        has_payload = True

    if "advisory_flags" in raw_entry and audit_kind in {"claim", "claim_multimodal"}:
        parsed_adv = _canonical_claim_advisory_flags(raw_entry.get("advisory_flags"))
        if parsed_adv is None:
            return None
        if parsed_adv:
            out["advisory_flags"] = list(parsed_adv)

    if "render_failed_pages" in raw_entry:
        raw_failed = raw_entry.get("render_failed_pages")
        if not isinstance(raw_failed, (list, tuple)):
            return None
        clean_failed = sorted({p.strip() for p in raw_failed if isinstance(p, str) and p.strip()})
        if clean_failed:
            out["render_failed_pages"] = clean_failed
            if audit_kind == "claim_multimodal":
                has_payload = True

    if not has_payload or _has_any_float(out):
        return None
    return out


def _sanitize_sentinel_entry_for_write(
    raw_entry: Mapping[str, Any],
    *,
    audit_kind: Literal["claim", "claim_multimodal"],
    provider_preference: str,
    expected_primary_provider: str | None = None,
) -> dict[str, Any] | None:
    if not isinstance(raw_entry, Mapping) or _has_any_float(raw_entry):
        return None
    flagged = raw_entry.get("flagged")
    if type(flagged) is not bool:
        return None
    resolved_provider = raw_entry.get("resolved_provider")
    if not isinstance(resolved_provider, str) or not resolved_provider.strip():
        return None
    canonical_provider = decision_client.normalize_provider_preference(resolved_provider)
    if not _is_provider_compatible_with_preference(
        canonical_provider,
        audit_kind=audit_kind,
        provider_preference=provider_preference,
        expected_primary_provider=expected_primary_provider,
    ):
        return None
    raw_model = raw_entry.get("resolved_model", "")
    if not isinstance(raw_model, str):
        return None
    out: dict[str, Any] = {
        "flagged": flagged,
        "resolved_provider": canonical_provider,
        "resolved_model": raw_model.strip()[:80],
    }
    if _has_any_float(out):
        return None
    return out


def _canonical_provenance_provider(raw: object) -> str | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    canonical = decision_client.normalize_provider_preference(raw)
    return canonical if canonical in _CANONICAL_PROVIDERS else None


def _scrub_provenance_token(raw: object, *, max_chars: int) -> str | None:
    if not isinstance(raw, str):
        return None
    cleaned = " ".join(redaction.redact_text(raw).split()).strip()
    return cleaned[:max_chars]


def _sanitize_provenance_provider_item(raw: object) -> dict[str, str] | None:
    if not isinstance(raw, Mapping) or _has_any_float(raw):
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
    if not isinstance(raw, Mapping) or _has_any_float(raw):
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
    if not isinstance(raw, Mapping) or _has_any_float(raw):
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
    return None if _has_any_float(out) else out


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


def _read_bounded_json_dict(path: Path, *, max_bytes: int) -> dict[str, Any] | None:
    try:
        st = path.lstat()
    except OSError:
        return None
    if (
        stat.S_ISLNK(st.st_mode)
        or not stat.S_ISREG(st.st_mode)
        or st.st_size <= 0
        or st.st_size > max_bytes
    ):
        return None
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return None
    try:
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode) or fst.st_size <= 0 or fst.st_size > max_bytes:
            return None
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, 8192)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                return None
            chunks.append(chunk)
        raw_bytes = b"".join(chunks)
    except OSError:
        return None
    finally:
        os.close(fd)
    try:
        payload = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict) or _has_any_float(payload):
        return None
    return payload


def _read_disk_cache(cache_dir: Path) -> _LoadedDiskCache | None:
    if not _is_safe_regular_dir(cache_dir):
        return None
    payload = _read_bounded_json_dict(
        cache_dir / AUDIT_CACHE_FILENAME,
        max_bytes=MAX_AUDIT_CACHE_BYTES,
    )
    if payload is None or payload.get("schema_version") != AUDIT_CACHE_SCHEMA_VERSION:
        return None
    raw_namespaces = payload.get("namespaces")
    if not isinstance(raw_namespaces, dict):
        return None
    parsed = _empty_cache_namespaces()
    for ns in _CACHE_NAMESPACES:
        ns_obj = raw_namespaces.get(ns)
        if not isinstance(ns_obj, dict):
            continue
        entries = ns_obj.get("entries")
        order = ns_obj.get("order")
        if not isinstance(entries, dict) or not isinstance(order, list):
            continue
        parsed[ns] = _prune_cache_state(entries, order)

    sentinel_state: _CacheNamespaceState = ({}, [])
    raw_sentinel = payload.get("sentinel")
    if isinstance(raw_sentinel, dict):
        s_entries = raw_sentinel.get("entries")
        s_order = raw_sentinel.get("order")
        if isinstance(s_entries, dict) and isinstance(s_order, list):
            sentinel_state = _prune_cache_state(s_entries, s_order)
    return _LoadedDiskCache(parsed, sentinel_state)


def _read_provenance_runs(cache_dir: Path) -> list[dict[str, Any]]:
    if not _is_safe_regular_dir(cache_dir):
        return []
    payload = _read_bounded_json_dict(
        cache_dir / PROVENANCE_RUNS_FILENAME,
        max_bytes=MAX_PROVENANCE_BYTES,
    )
    if payload is None or payload.get("schema_version") != PROVENANCE_RUNS_SCHEMA_VERSION:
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


def _evict_one_sentinel_entry(
    s_entries: dict[str, dict[str, Any]],
    s_order: list[str],
) -> bool:
    for idx, key in enumerate(s_order):
        ent = s_entries.get(key)
        if not (isinstance(ent, dict) and ent.get("flagged") is True):
            s_order.pop(idx)
            s_entries.pop(key, None)
            return True
    if s_order:
        key = s_order.pop(0)
        s_entries.pop(key, None)
        return True
    return False


def _serialize_and_fit_cache_v2(
    namespaces: _CacheNamespaces,
    sentinel: _CacheNamespaceState | None = None,
) -> str | None:
    for ns in _CACHE_NAMESPACES:
        entries, order = namespaces[ns]
        pruned_entries, clean_order = _prune_cache_state(entries, order)
        cap = AUDIT_CACHE_NAMESPACE_CAPS[ns]
        while len(clean_order) > cap:
            evicted = clean_order.pop(0)
            pruned_entries.pop(evicted, None)
        namespaces[ns] = (pruned_entries, clean_order)

    if sentinel is not None:
        s_entries, s_order = _prune_cache_state(sentinel[0], sentinel[1])
        while len(s_order) > MAX_SENTINEL_CACHE_ENTRIES:
            if not _evict_one_sentinel_entry(s_entries, s_order):
                break
    else:
        s_entries, s_order = {}, []

    def _encode() -> str:
        doc: dict[str, Any] = {
            "schema_version": AUDIT_CACHE_SCHEMA_VERSION,
            "namespaces": {
                ns: {
                    "entries": namespaces[ns][0],
                    "order": namespaces[ns][1],
                }
                for ns in _CACHE_NAMESPACES
            },
        }
        if s_order:
            doc["sentinel"] = {
                "entries": s_entries,
                "order": s_order,
            }
        return json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n"

    payload_text = _encode()
    while len(payload_text.encode("utf-8")) > MAX_AUDIT_CACHE_BYTES:
        victim_ns: AuditKind | None = None
        best_score: tuple[int, int, str] | None = None
        for ns in _CACHE_NAMESPACES:
            _entries, order = namespaces[ns]
            if not order:
                continue
            score = (len(order), AUDIT_CACHE_NAMESPACE_CAPS[ns], ns)
            if best_score is None or score > best_score:
                best_score = score
                victim_ns = ns
        if victim_ns is not None:
            v_entries, v_order = namespaces[victim_ns]
            evicted_key = v_order.pop(0)
            v_entries.pop(evicted_key, None)
        elif s_order:
            if not _evict_one_sentinel_entry(s_entries, s_order):
                return None
        else:
            return None
        payload_text = _encode()
    return payload_text


def _mem_cache_key(cache_dir: Path, cache_key: str) -> tuple[str, str]:
    try:
        dir_key = str(cache_dir.resolve())
    except OSError:
        dir_key = str(cache_dir)
    return dir_key, cache_key


def _cache_lookup_with_meta(
    cache_dir: Path,
    cache_key: str,
    *,
    audit_kind: AuditKind,
    provider_preference: str,
    expected_primary_provider: str | None = None,
) -> tuple[dict[str, str], tuple[str, ...]] | None:
    loaded = _read_disk_cache(cache_dir)
    if loaded is not None:
        entries, _order = loaded[audit_kind]
        hit = _validate_cache_entry_full(
            entries.get(cache_key),
            expected_kind=audit_kind,
            provider_preference=provider_preference,
            expected_primary_provider=expected_primary_provider,
        )
        if hit is not None:
            return hit

    mem_key = _mem_cache_key(cache_dir, cache_key)
    with _MEM_CACHE_LOCK:
        ns_mem = _MEM_CACHE.get(audit_kind)
        if ns_mem is None:
            return None
        mem_entry = ns_mem.get(mem_key)
        if mem_entry is None:
            return None
        hit = _validate_cache_entry_full(
            mem_entry,
            expected_kind=audit_kind,
            provider_preference=provider_preference,
            expected_primary_provider=expected_primary_provider,
        )
        if hit is not None:
            ns_mem.move_to_end(mem_key)
            return hit
    return None


def _lookup_single_claim_from_snapshot(
    disk_snapshot: _CacheNamespaces | None,
    cache_dir: Path,
    cache_key: str,
    *,
    audit_kind: Literal["claim", "claim_multimodal"],
    provider_preference: str,
    expected_primary_provider: str | None = None,
) -> tuple[ClaimVerdictLabel, tuple[str, ...], str, str] | None:
    if disk_snapshot is not None:
        entries, _order = disk_snapshot[audit_kind]
        hit = _validate_single_claim_entry(
            entries.get(cache_key),
            expected_kind=audit_kind,
            provider_preference=provider_preference,
            expected_primary_provider=expected_primary_provider,
        )
        if hit is not None:
            return hit

    mem_key = _mem_cache_key(cache_dir, cache_key)
    with _MEM_CACHE_LOCK:
        ns_mem = _MEM_CACHE.get(audit_kind)
        if ns_mem is None:
            return None
        mem_entry = ns_mem.get(mem_key)
        if mem_entry is None:
            return None
        hit = _validate_single_claim_entry(
            mem_entry,
            expected_kind=audit_kind,
            provider_preference=provider_preference,
            expected_primary_provider=expected_primary_provider,
        )
        if hit is not None:
            ns_mem.move_to_end(mem_key)
            return hit
    return None


def _lookup_sentinel_from_snapshot(
    disk_snapshot: _CacheNamespaces | None,
    cache_dir: Path,
    sentinel_key: str,
    *,
    audit_kind: Literal["claim", "claim_multimodal"],
    provider_preference: str,
    expected_primary_provider: str | None = None,
) -> bool | None:
    sentinel_state = getattr(disk_snapshot, "sentinel", None) if disk_snapshot is not None else None
    if isinstance(sentinel_state, tuple) and len(sentinel_state) == 2:
        s_entries = sentinel_state[0]
        hit = _validate_sentinel_entry(
            s_entries.get(sentinel_key),
            audit_kind=audit_kind,
            provider_preference=provider_preference,
            expected_primary_provider=expected_primary_provider,
        )
        if hit is not None:
            return hit

    mem_key = _mem_cache_key(cache_dir, sentinel_key)
    with _MEM_CACHE_LOCK:
        mem_entry = _MEM_SENTINEL_CACHE.get(mem_key)
        if mem_entry is None:
            return None
        hit = _validate_sentinel_entry(
            mem_entry,
            audit_kind=audit_kind,
            provider_preference=provider_preference,
            expected_primary_provider=expected_primary_provider,
        )
        if hit is not None:
            _MEM_SENTINEL_CACHE.move_to_end(mem_key)
            return hit
    return None


def _has_any_flagged_sentinel_in_snapshot(
    disk_snapshot: _CacheNamespaces | None,
    cache_dir: Path,
    *,
    audit_kind: Literal["claim", "claim_multimodal"],
    provider_preference: str,
    expected_primary_provider: str | None = None,
) -> bool:
    sentinel_state = getattr(disk_snapshot, "sentinel", None) if disk_snapshot is not None else None
    if isinstance(sentinel_state, tuple) and len(sentinel_state) == 2:
        for entry in sentinel_state[0].values():
            if (
                _validate_sentinel_entry(
                    entry,
                    audit_kind=audit_kind,
                    provider_preference=provider_preference,
                    expected_primary_provider=expected_primary_provider,
                )
                is True
            ):
                return True
    try:
        dir_key = str(cache_dir.resolve())
    except OSError:
        dir_key = str(cache_dir)
    with _MEM_CACHE_LOCK:
        for (entry_dir, _key), entry in _MEM_SENTINEL_CACHE.items():
            if entry_dir != dir_key:
                continue
            if (
                _validate_sentinel_entry(
                    entry,
                    audit_kind=audit_kind,
                    provider_preference=provider_preference,
                    expected_primary_provider=expected_primary_provider,
                )
                is True
            ):
                return True
    return False


def _lookup_failed_page_from_snapshot(
    disk_snapshot: _CacheNamespaces | None,
    cache_dir: Path,
    cache_key: str,
    *,
    provider_preference: str,
    expected_primary_provider: str | None = None,
) -> tuple[str, ...] | None:
    if disk_snapshot is not None:
        entries, _order = disk_snapshot["claim_multimodal"]
        hit = _validate_failed_page_entry(
            entries.get(cache_key),
            provider_preference=provider_preference,
            expected_primary_provider=expected_primary_provider,
        )
        if hit is not None:
            return hit

    mem_key = _mem_cache_key(cache_dir, cache_key)
    with _MEM_CACHE_LOCK:
        ns_mem = _MEM_CACHE.get("claim_multimodal")
        if ns_mem is None:
            return None
        mem_entry = ns_mem.get(mem_key)
        if mem_entry is None:
            return None
        hit = _validate_failed_page_entry(
            mem_entry,
            provider_preference=provider_preference,
            expected_primary_provider=expected_primary_provider,
        )
        if hit is not None:
            ns_mem.move_to_end(mem_key)
            return hit
    return None


def _cache_lookup(
    cache_dir: Path,
    cache_key: str,
    *,
    audit_kind: AuditKind,
    provider_preference: str,
    expected_primary_provider: str | None = None,
) -> dict[str, str] | None:
    hit = _cache_lookup_with_meta(
        cache_dir,
        cache_key,
        audit_kind=audit_kind,
        provider_preference=provider_preference,
        expected_primary_provider=expected_primary_provider,
    )
    return hit[0] if hit is not None else None


def _store_mem_cache(
    cache_dir: Path,
    audit_kind: AuditKind,
    cache_key: str,
    entry: dict[str, Any],
) -> None:
    mem_key = _mem_cache_key(cache_dir, cache_key)
    cap = AUDIT_CACHE_NAMESPACE_CAPS[audit_kind]
    with _MEM_CACHE_LOCK:
        ns_mem = _MEM_CACHE.setdefault(audit_kind, OrderedDict())
        ns_mem[mem_key] = entry
        ns_mem.move_to_end(mem_key)
        while len(ns_mem) > cap:
            ns_mem.popitem(last=False)


def _store_mem_sentinel_cache(
    cache_dir: Path,
    sentinel_key: str,
    entry: dict[str, Any],
) -> None:
    mem_key = _mem_cache_key(cache_dir, sentinel_key)
    with _MEM_CACHE_LOCK:
        existing = _MEM_SENTINEL_CACHE.get(mem_key)
        merged = dict(entry)
        if (
            isinstance(existing, dict)
            and type(existing.get("flagged")) is bool
            and existing["flagged"] is True
            and merged.get("flagged") is False
        ):
            merged["flagged"] = True
        _MEM_SENTINEL_CACHE[mem_key] = merged
        _MEM_SENTINEL_CACHE.move_to_end(mem_key)
        while len(_MEM_SENTINEL_CACHE) > MAX_SENTINEL_CACHE_ENTRIES:
            evict_key: tuple[str, str] | None = None
            for k, val in _MEM_SENTINEL_CACHE.items():
                if not (isinstance(val, dict) and val.get("flagged") is True):
                    evict_key = k
                    break
            if evict_key is None:
                _MEM_SENTINEL_CACHE.popitem(last=False)
            else:
                _MEM_SENTINEL_CACHE.pop(evict_key, None)


def _store_mem_cache_many(
    cache_dir: Path,
    validated_items: Sequence[tuple[AuditKind, str, dict[str, Any]]],
    validated_sentinel: Sequence[tuple[str, dict[str, Any]]] = (),
) -> None:
    for audit_kind, cache_key, entry in validated_items:
        _store_mem_cache(cache_dir, audit_kind, cache_key, entry)
    for s_key, s_entry in validated_sentinel:
        _store_mem_sentinel_cache(cache_dir, s_key, s_entry)


def _cache_store_many(
    cache_dir: Path,
    essay_id: str,
    items: Sequence[tuple[AuditKind, str, Mapping[str, Any]]],
    *,
    sentinel_items: Sequence[
        tuple[Literal["claim", "claim_multimodal"], str, Mapping[str, Any]]
    ] = (),
    provider_preference: str = "",
    expected_primary_provider: str | None = None,
    expected_multimodal_primary_provider: str | None = None,
    force_memory_only: bool = False,
) -> None:
    validated_items: list[tuple[AuditKind, str, dict[str, Any]]] = []
    for audit_kind, cache_key, raw_entry in items:
        if not isinstance(cache_key, str) or not cache_key:
            continue
        item_expected_primary = (
            expected_multimodal_primary_provider
            if audit_kind == "claim_multimodal" and expected_multimodal_primary_provider is not None
            else expected_primary_provider
        )
        sanitized = _sanitize_cache_entry_for_write(
            audit_kind,
            raw_entry,
            provider_preference=provider_preference,
            expected_primary_provider=item_expected_primary,
        )
        if sanitized is not None:
            validated_items.append((audit_kind, cache_key, sanitized))

    validated_sentinel: list[tuple[str, dict[str, Any]]] = []
    for s_kind, s_key, raw_s_entry in sentinel_items:
        if not isinstance(s_key, str) or not s_key:
            continue
        s_expected_primary = (
            expected_multimodal_primary_provider
            if s_kind == "claim_multimodal" and expected_multimodal_primary_provider is not None
            else expected_primary_provider
        )
        sanitized_s = _sanitize_sentinel_entry_for_write(
            raw_s_entry,
            audit_kind=s_kind,
            provider_preference=provider_preference,
            expected_primary_provider=s_expected_primary,
        )
        if sanitized_s is not None:
            validated_sentinel.append((s_key, sanitized_s))

    if not validated_items and not validated_sentinel:
        return

    cache_path = cache_dir / AUDIT_CACHE_FILENAME
    lock_path = cache_dir / AUDIT_CACHE_LOCK_FILENAME
    if (
        force_memory_only
        or not _is_safe_regular_dir(cache_dir)
        or _is_archived_dir(cache_dir, essay_id)
        or durable.repo_save_refused(cache_path)
    ):
        _store_mem_cache_many(cache_dir, validated_items, validated_sentinel)
        return

    for candidate in (cache_path, lock_path):
        try:
            st = candidate.lstat()
        except FileNotFoundError:
            continue
        except OSError:
            _store_mem_cache_many(cache_dir, validated_items, validated_sentinel)
            return
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            _store_mem_cache_many(cache_dir, validated_items, validated_sentinel)
            return

    try:
        durable.refuse_repo_write(cache_path)
        with durable.file_lock(lock_path, file_mode=0o600):
            if not _is_safe_regular_dir(cache_dir):
                _store_mem_cache_many(cache_dir, validated_items, validated_sentinel)
                return
            try:
                st_after = cache_path.lstat()
                if stat.S_ISLNK(st_after.st_mode) or not stat.S_ISREG(st_after.st_mode):
                    _store_mem_cache_many(cache_dir, validated_items, validated_sentinel)
                    return
            except FileNotFoundError:
                pass

            loaded = _read_disk_cache(cache_dir)
            namespaces: _CacheNamespaces = (
                dict(loaded) if loaded is not None else _empty_cache_namespaces()
            )
            raw_sent: tuple[dict[str, dict[str, Any]], list[str]] = (
                loaded.sentinel if isinstance(loaded, _LoadedDiskCache) else ({}, [])
            )
            s_entries: dict[str, dict[str, Any]] = dict(raw_sent[0])
            s_order: list[str] = list(raw_sent[1])

            for audit_kind, cache_key, entry in validated_items:
                entries, order = namespaces[audit_kind]
                entries[cache_key] = entry
                order = [k for k in order if k != cache_key and k in entries]
                order.append(cache_key)
                namespaces[audit_kind] = (entries, order)

            for s_key, s_entry in validated_sentinel:
                existing_s = s_entries.get(s_key)
                merged_s = dict(s_entry)
                if (
                    isinstance(existing_s, dict)
                    and type(existing_s.get("flagged")) is bool
                    and existing_s["flagged"] is True
                    and merged_s.get("flagged") is False
                ):
                    merged_s["flagged"] = True
                s_entries[s_key] = merged_s
                s_order = [k for k in s_order if k != s_key and k in s_entries]
                s_order.append(s_key)

            payload_text = _serialize_and_fit_cache_v2(namespaces, (s_entries, s_order))
            if payload_text is None:
                _store_mem_cache_many(cache_dir, validated_items, validated_sentinel)
                return
            durable.replace_secret_text(cache_path, payload_text)
    except (OSError, durable.RepoSaveRefused, RuntimeError):
        _store_mem_cache_many(cache_dir, validated_items, validated_sentinel)


def record_decision_provenance_run(
    cache_dir: Path | None,
    *,
    stage: str,
    providers_used: Sequence[Mapping[str, str]] = (),
    fallback_hops: Sequence[Mapping[str, Any]] = (),
    is_archived: bool = False,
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
    try:
        if (target_dir / ARCHIVED_NAME).exists():
            return
    except OSError:
        return
    if not _is_safe_regular_dir(target_dir) or durable.repo_save_refused(prov_path):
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
            if not _is_safe_regular_dir(target_dir):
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
    loaded = _read_disk_cache(target_dir)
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
                if not isinstance(entry, dict) or _has_any_float(entry):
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


def _cache_store(
    cache_dir: Path,
    essay_id: str,
    cache_key: str,
    *,
    audit_kind: AuditKind,
    resolved_provider: str,
    resolved_model: str,
    verdicts: Mapping[str, str],
    provider_preference: str = "",
    expected_primary_provider: str | None = None,
    prompt_version: str | None = None,
    graph_sha256: str | None = None,
    render_failed_pages: Sequence[str] = (),
    force_memory_only: bool = False,
) -> None:
    entry: dict[str, Any] = {
        "audit_kind": audit_kind,
        "resolved_provider": resolved_provider,
        "resolved_model": str(resolved_model).strip()[:80],
        "verdicts": dict(verdicts),
    }
    if isinstance(prompt_version, str) and prompt_version.strip():
        entry["prompt_version"] = prompt_version.strip()
    if isinstance(graph_sha256, str) and graph_sha256.strip():
        entry["graph_sha256"] = graph_sha256.strip()
    clean_failed_pages = sorted(
        {p.strip() for p in render_failed_pages if isinstance(p, str) and p.strip()}
    )
    if clean_failed_pages:
        entry["render_failed_pages"] = clean_failed_pages
    _cache_store_many(
        cache_dir,
        essay_id,
        [(audit_kind, cache_key, entry)],
        provider_preference=provider_preference,
        expected_primary_provider=expected_primary_provider,
        force_memory_only=force_memory_only,
    )


def _lookup_page_map_text(page_map: Mapping[str, str] | None, token: str) -> str | None:
    if not page_map or not token:
        return None
    direct = page_map.get(token)
    if isinstance(direct, str) and direct.strip():
        return direct
    folded = token.casefold()
    for k, v in page_map.items():
        if k.casefold() == folded and isinstance(v, str) and v.strip():
            return v
    return None


def _normalize_fingerprints(
    fingerprints: Sequence[tuple[str, str, int, int]],
    cited_source_ids: set[str],
) -> list[list[object]]:
    rows: list[list[object]] = []
    for sid, _path, mtime_ns, size in fingerprints:
        if sid in cited_source_ids:
            rows.append([sid, int(mtime_ns), int(size)])
    rows.sort(key=lambda item: str(item[0]))
    return rows


def _build_cache_key(
    *,
    audit_kind: AuditKind,
    prompt_version: str,
    provider_preference: str,
    model_override: str,
    primary_hash: str,
    contract_sha256: str,
    catalog_sha256: str,
    cited_file_fingerprints: Sequence[list[object]],
    canonical_input_digest: str,
) -> str:
    return _sha256_canonical(
        [
            audit_kind,
            prompt_version,
            provider_preference,
            model_override,
            primary_hash,
            contract_sha256,
            catalog_sha256,
            list(cited_file_fingerprints),
            canonical_input_digest,
        ]
    )


def _questions_digest(
    input_text: str,
    questions: Sequence[decision_client.DecisionQuestion],
) -> str:
    return _sha256_canonical(
        {
            "input": input_text,
            "questions": [
                {
                    "id": q.question_id,
                    "kind": q.kind,
                    "instructions": q.instructions,
                    "criteria": dict(q.criteria)
                    if isinstance(q.criteria, Mapping)
                    else list(q.criteria)
                    if q.criteria is not None
                    else None,
                }
                for q in questions
            ],
        }
    )


def _contract_digest(contract: AssignmentContract | None) -> str:
    if contract is None:
        return ""
    return _sha256_canonical(
        {
            "brief_sha256": contract.brief_sha256,
            "rubric_sha256": contract.rubric_sha256,
            "question": contract.question,
        }
    )


_SAFE_YEAR_RE: Final[re.Pattern[str]] = re.compile(r"^[0-9]{4}(?:[a-z])?(?:-[0-9]{2,4})?$")
_SAFE_YEAR_LITERALS: Final[frozenset[str]] = frozenset({"n.d.", "in press", "forthcoming"})
_SAFE_RHETORICAL_MOVES: Final[frozenset[str]] = frozenset(
    {"argument", "counter_evidence", "method_critique", "case_analysis", "synthesis"}
)


def _source_year_safe(rec: EvidenceRecord) -> str:
    raw = rec.year if isinstance(rec.year, str) else ""
    collapsed = " ".join(raw.split())
    if not collapsed:
        return ""
    cleaned = scrub_audit_text(raw, max_chars=24)
    if not cleaned or cleaned != collapsed:
        return ""
    folded = cleaned.casefold()
    if folded in _SAFE_YEAR_LITERALS or _SAFE_YEAR_RE.fullmatch(folded):
        return folded
    return ""


def _has_verified_source_text(
    source_id: str,
    source_texts_by_id: Mapping[str, str] | None,
    page_maps_by_source_id: Mapping[str, Mapping[str, str]] | None,
) -> bool:
    if source_texts_by_id is not None:
        txt = source_texts_by_id.get(source_id)
        if isinstance(txt, str) and txt.strip():
            return True
    if page_maps_by_source_id is not None:
        pmap = page_maps_by_source_id.get(source_id)
        if pmap:
            return True
    return False


# Public names for sibling modules inside essay_writer.decisions (avoiding cross-module _ imports).
CACHE_NAMESPACES = _CACHE_NAMESPACES
LoadedDiskCache = _LoadedDiskCache
MEM_CACHE = _MEM_CACHE
MEM_CACHE_LOCK = _MEM_CACHE_LOCK
SAFE_RHETORICAL_MOVES = _SAFE_RHETORICAL_MOVES
rendered_attachment_sha256 = _rendered_attachment_sha256
sha256_canonical = _sha256_canonical
resolve_cache_dir = _resolve_cache_dir
is_safe_regular_dir = _is_safe_regular_dir
is_archived_dir = _is_archived_dir
has_any_float = _has_any_float
validate_cache_entry = _validate_cache_entry
validate_sentinel_entry = _validate_sentinel_entry
empty_cache_namespaces = _empty_cache_namespaces
serialize_and_fit_cache_v2 = _serialize_and_fit_cache_v2


def read_disk_cache(cache_dir: Path) -> _LoadedDiskCache | None:
    return _read_disk_cache(cache_dir)


cache_lookup = _cache_lookup
cache_lookup_with_meta = _cache_lookup_with_meta
lookup_single_claim_from_snapshot = _lookup_single_claim_from_snapshot
lookup_sentinel_from_snapshot = _lookup_sentinel_from_snapshot
has_any_flagged_sentinel_in_snapshot = _has_any_flagged_sentinel_in_snapshot
lookup_failed_page_from_snapshot = _lookup_failed_page_from_snapshot
cache_store = _cache_store
cache_store_many = _cache_store_many
lookup_page_map_text = _lookup_page_map_text
normalize_fingerprints = _normalize_fingerprints
build_cache_key = _build_cache_key
questions_digest = _questions_digest
contract_digest = _contract_digest
source_year_safe = _source_year_safe
has_verified_source_text = _has_verified_source_text
