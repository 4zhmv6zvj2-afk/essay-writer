"""Bounded, symlink-guarded, float-free disk/memory cache for semantic decision audits."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Final, Literal

from decision_model import DEFAULT_SENTINEL_PROMPT_VERSION, scrub_local_paths
from decision_model.cache import has_any_float as _dm_has_any_float
from decision_model.cache import sha256_canonical as _dm_sha256_canonical
from essay_writer.decisions import adapter as decision_client
from essay_writer.decisions import cache_io
from essay_writer.decisions.cache_io import (
    AUDIT_CACHE_FILENAME,
    AUDIT_CACHE_NAMESPACE_CAPS,
    MAX_AUDIT_CACHE_BYTES,
    AuditKind,
)
from essay_writer.diagnostics import redaction
from essay_writer.domain.claim_audit import (
    CLAIM_VERDICT_LABELS,
    VALID_SEMANTIC_ADVISORY_FLAGS,
    ClaimVerdictLabel,
    normalize_claim_verdict_label,
)
from essay_writer.domain.ir import AssignmentContract, EvidenceRecord
from essay_writer.domain.source_identity import sanitize_remote_text
from essay_writer.workspace.paths import work_dir as _essay_work_dir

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


_CacheNamespaces = cache_io.CacheNamespaces
_LoadedDiskCache = cache_io.LoadedDiskCache


def reset_audit_cache_for_tests() -> None:
    """Clear the process-local in-memory audit LRU cache (used by pytest fixtures)."""
    cache_io.clear_mem_cache()


def scrub_audit_text(text: object, *, max_chars: int) -> str:
    """Scrub PII, secrets, paths, HTML/JATS, and BiDi/control chars while preserving academic tags."""
    if not isinstance(text, str) or not text or max_chars <= 0:
        return ""
    cleaned = text
    for _ in range(3):
        next_cleaned = sanitize_remote_text(cleaned)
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


def find_plan_verdicts_for_graph(
    cache_dir: Path,
    *,
    prompt_version: str,
    graph_sha256: str,
    provider_preference: str,
    expected_primary_provider: str | None = None,
) -> dict[str, str] | None:
    """Return validated plan verdicts matching ``prompt_version`` and ``graph_sha256``.

    Checks the on-disk schema-v2 cache when the cache file exists (failing closed on
    corrupt/unsafe files without consulting memory), otherwise searches the encapsulated
    in-memory cache for ``cache_dir``.
    """
    if not prompt_version or not graph_sha256 or not cache_io.is_safe_regular_dir(cache_dir):
        return None
    cache_path = cache_dir / AUDIT_CACHE_FILENAME
    try:
        cache_path.lstat()
        disk_cache_present = True
    except FileNotFoundError:
        disk_cache_present = False
    except OSError:
        return None

    candidates: list[Any]
    if disk_cache_present:
        loaded = read_disk_cache(cache_dir)
        if loaded is None:
            return None
        entries, order = loaded["plan"]
        candidates = [entries.get(cache_key) for cache_key in reversed(order)]
    else:
        candidates = [
            entry
            for _mem_key, entry in reversed(
                cache_io.snapshot_mem_items("plan", cache_dir=cache_dir)
            )
        ]

    for entry in candidates:
        if not isinstance(entry, dict):
            continue
        if entry.get("prompt_version") != prompt_version:
            continue
        if entry.get("graph_sha256") != graph_sha256:
            continue
        validated = _validate_cache_entry(
            entry,
            expected_kind="plan",
            provider_preference=provider_preference,
            expected_primary_provider=expected_primary_provider,
        )
        if validated is not None:
            return validated
    return None


def _cache_lookup_with_meta(
    cache_dir: Path,
    cache_key: str,
    *,
    audit_kind: AuditKind,
    provider_preference: str,
    expected_primary_provider: str | None = None,
) -> tuple[dict[str, str], tuple[str, ...]] | None:
    loaded = read_disk_cache(cache_dir)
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

    return cache_io.lookup_mem_entry(
        cache_dir,
        audit_kind,
        cache_key,
        lambda mem_entry: _validate_cache_entry_full(
            mem_entry,
            expected_kind=audit_kind,
            provider_preference=provider_preference,
            expected_primary_provider=expected_primary_provider,
        ),
    )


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

    return cache_io.lookup_mem_entry(
        cache_dir,
        audit_kind,
        cache_key,
        lambda mem_entry: _validate_single_claim_entry(
            mem_entry,
            expected_kind=audit_kind,
            provider_preference=provider_preference,
            expected_primary_provider=expected_primary_provider,
        ),
    )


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

    return cache_io.lookup_mem_sentinel_entry(
        cache_dir,
        sentinel_key,
        lambda mem_entry: _validate_sentinel_entry(
            mem_entry,
            audit_kind=audit_kind,
            provider_preference=provider_preference,
            expected_primary_provider=expected_primary_provider,
        ),
    )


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
    for _mem_key, entry in cache_io.snapshot_mem_sentinel_items(cache_dir=cache_dir):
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

    return cache_io.lookup_mem_entry(
        cache_dir,
        "claim_multimodal",
        cache_key,
        lambda mem_entry: _validate_failed_page_entry(
            mem_entry,
            provider_preference=provider_preference,
            expected_primary_provider=expected_primary_provider,
        ),
    )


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

    cache_io.write_disk_cache_many(
        cache_dir,
        essay_id,
        validated_items,
        validated_sentinel,
        force_memory_only=force_memory_only,
        max_bytes=MAX_AUDIT_CACHE_BYTES,
    )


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
AUDIT_CACHE_LOCK_FILENAME = cache_io.AUDIT_CACHE_LOCK_FILENAME
AUDIT_CACHE_SCHEMA_VERSION = cache_io.AUDIT_CACHE_SCHEMA_VERSION
MAX_PLAN_CACHE_ENTRIES = cache_io.MAX_PLAN_CACHE_ENTRIES
MAX_CLAIM_CACHE_ENTRIES = cache_io.MAX_CLAIM_CACHE_ENTRIES
MAX_MULTIMODAL_CACHE_ENTRIES = cache_io.MAX_MULTIMODAL_CACHE_ENTRIES
MAX_SENTINEL_CACHE_ENTRIES = cache_io.MAX_SENTINEL_CACHE_ENTRIES
SAFE_RHETORICAL_MOVES = _SAFE_RHETORICAL_MOVES
rendered_attachment_sha256 = _rendered_attachment_sha256
sha256_canonical = _sha256_canonical
resolve_cache_dir = _resolve_cache_dir
mem_cache_empty = cache_io.mem_cache_empty
is_safe_regular_dir = cache_io.is_safe_regular_dir
is_archived_dir = cache_io.is_archived_dir
has_any_float = _has_any_float
validate_cache_entry = _validate_cache_entry
parse_disk_cache_payload = cache_io.parse_disk_cache_payload


def read_disk_cache(cache_dir: Path) -> cache_io.LoadedDiskCache | None:
    return cache_io.read_disk_cache(cache_dir)


_read_disk_cache = read_disk_cache
read_bounded_json_dict = cache_io.read_bounded_json_dict


cache_lookup = _cache_lookup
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
