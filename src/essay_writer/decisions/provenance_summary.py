"""Strictly read-only, float-free summaries of Decision AI provenance and cached checks."""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

from decision_model.cache import has_any_float
from essay_writer.decisions import audit_cache, cache_io, provenance_store
from essay_writer.domain.claim_audit import (
    CLAIM_VERDICT_LABELS,
    normalize_claim_verdict_label,
    parse_plan_verdict_key,
)
from essay_writer.workspace.paths import is_link, refuse_absolute_symlink_chain

_NAMESPACE_TO_STAGE: Final[dict[cache_io.AuditKind, str]] = {
    "plan": "plan_audit",
    "claim": "claim_audit_text",
    "claim_multimodal": "claim_audit_visual",
}


def _latest_plan_items_from_cache(
    loaded: cache_io.LoadedDiskCache | None,
    *,
    graph_sha256: str = "",
) -> list[dict[str, str]]:
    target_gsha = graph_sha256.strip().lower() if isinstance(graph_sha256, str) else ""
    if loaded is None or not provenance_store.IR_SHA256_RE.fullmatch(target_gsha):
        return []
    entries, order = loaded["plan"]
    for key in reversed(order):
        entry = entries.get(key)
        if not isinstance(entry, dict) or has_any_float(entry):
            continue
        raw_gsha = entry.get("graph_sha256")
        if not isinstance(raw_gsha, str) or raw_gsha.strip().lower() != target_gsha:
            continue
        raw_verdicts = entry.get("verdicts")
        if not isinstance(raw_verdicts, Mapping) or not raw_verdicts:
            continue
        items: list[dict[str, str]] = []
        for raw_pair_key, raw_label in raw_verdicts.items():
            if len(items) >= provenance_store.MAX_DRAFT_CLAIM_CHECKS:
                break
            parsed = parse_plan_verdict_key(raw_pair_key) if isinstance(raw_pair_key, str) else None
            if parsed is None or not isinstance(raw_label, str):
                continue
            label = audit_cache.LEGACY_PLAN_LABEL_ALIASES.get(raw_label, raw_label)
            if label not in audit_cache.PLAN_VERDICT_LABELS:
                continue
            claim_id, source_id = parsed
            clean_cid = provenance_store.clean_check_id(claim_id)
            if clean_cid is None or not provenance_store.SOURCE_ID_RE.fullmatch(source_id):
                continue
            items.append({"claim_id": clean_cid, "source_id": source_id, "label": label})
        if items:
            return items
    return []


def _cached_lane_counts(
    loaded: cache_io.LoadedDiskCache | None,
    ns: cache_io.AuditKind,
) -> dict[str, int]:
    if loaded is None:
        return {}
    s_entries, _s_order = loaded.sentinel
    if any(not (isinstance(s, dict) and s.get("flagged") is False) for s in s_entries.values()):
        return {}
    entries, _order = loaded[ns]
    counts: dict[str, int] = {}
    for entry in entries.values():
        if not isinstance(entry, dict) or has_any_float(entry):
            continue
        raw_verdicts = entry.get("verdicts")
        if isinstance(raw_verdicts, Mapping):
            for raw_label in raw_verdicts.values():
                norm = (
                    normalize_claim_verdict_label(raw_label) if isinstance(raw_label, str) else None
                )
                if norm is not None and norm in CLAIM_VERDICT_LABELS:
                    counts[norm] = counts.get(norm, 0) + 1
            continue
        raw_label = entry.get("verdict")
        norm = normalize_claim_verdict_label(raw_label) if isinstance(raw_label, str) else None
        if norm is not None and norm in CLAIM_VERDICT_LABELS:
            counts[norm] = counts.get(norm, 0) + 1
    return counts


def _read_check_detail_payloads(
    dir_abs: Path,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None] | None:
    if hasattr(os, "O_DIRECTORY"):
        try:
            dir_flags = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0)
            dfd = os.open(dir_abs, dir_flags)
        except OSError:
            return None
        try:
            prov_payload = cache_io.read_bounded_json_dict(
                provenance_store.PROVENANCE_RUNS_FILENAME,
                max_bytes=provenance_store.MAX_PROVENANCE_BYTES,
                dir_fd=dfd,
            )
            cache_payload = cache_io.read_bounded_json_dict(
                cache_io.AUDIT_CACHE_FILENAME,
                max_bytes=cache_io.MAX_AUDIT_CACHE_BYTES,
                dir_fd=dfd,
            )
            return prov_payload, cache_payload
        except (OSError, ValueError, RecursionError):
            return None
        finally:
            os.close(dfd)
    try:
        dir_resolved = dir_abs.resolve()
        prov_child = dir_abs / provenance_store.PROVENANCE_RUNS_FILENAME
        cache_child = dir_abs / cache_io.AUDIT_CACHE_FILENAME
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
            cache_io.read_bounded_json_dict(
                prov_child,
                max_bytes=provenance_store.MAX_PROVENANCE_BYTES,
                dir_fd=None,
            )
            if prov_confined
            else None
        )
        cache_payload = (
            cache_io.read_bounded_json_dict(
                cache_child,
                max_bytes=cache_io.MAX_AUDIT_CACHE_BYTES,
                dir_fd=None,
            )
            if cache_confined
            else None
        )
        return prov_payload, cache_payload
    except (OSError, ValueError, RecursionError):
        return None


def summarize_decision_check_details(
    cache_dir: Path | None,
    *,
    ir_sha256: str = "",
    graph_sha256: str = "",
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
    if is_link(dir_abs) or not cache_io.is_safe_regular_dir(dir_abs):
        return None
    payloads = _read_check_detail_payloads(dir_abs)
    if payloads is None:
        return None
    prov_payload, cache_payload = payloads
    try:
        runs, _verdicts, stored_checks = provenance_store.parse_provenance_payload(prov_payload)
        loaded = cache_io.parse_disk_cache_payload(cache_payload)
    except (OSError, ValueError, RecursionError):
        return None

    papers_ranked: int | None = None
    for run in reversed(runs):
        if run.get("stage") == "discovery_rerank":
            ic = run.get("items_checked")
            if type(ic) is int and 1 <= ic <= provenance_store.MAX_ITEMS_CHECKED:
                papers_ranked = ic
                break

    plan_items = _latest_plan_items_from_cache(loaded, graph_sha256=graph_sha256)

    target_sha = ir_sha256.strip().lower() if isinstance(ir_sha256, str) else ""
    draft_items: list[dict[str, Any]] = []
    if (
        stored_checks is not None
        and provenance_store.IR_SHA256_RE.fullmatch(target_sha)
        and stored_checks["ir_sha256"] == target_sha
    ):
        draft_items = [dict(item) for item in stored_checks["items"]]

    allow_unbound_counts = not target_sha and stored_checks is None
    cached_text_counts = _cached_lane_counts(loaded, "claim") if allow_unbound_counts else {}
    cached_visual_counts = (
        _cached_lane_counts(loaded, "claim_multimodal") if allow_unbound_counts else {}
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
    return None if has_any_float(result) else result


def summarize_decision_source_verdicts(
    cache_dir: Path | None,
    *,
    ir_sha256: str,
) -> dict[str, dict[str, int]] | None:
    """Strictly read-only lookup of per-source verdict counts matching ``ir_sha256``."""
    if cache_dir is None or not isinstance(ir_sha256, str):
        return None
    target_sha = ir_sha256.strip().lower()
    if not provenance_store.IR_SHA256_RE.fullmatch(target_sha):
        return None
    _runs, stored, _checks = provenance_store.read_provenance_state(Path(cache_dir))
    if stored is None or stored["ir_sha256"] != target_sha:
        return None
    return {sid: dict(counts) for sid, counts in stored["by_source"].items()}


def summarize_decision_audit_provenance(cache_dir: Path | None) -> dict[str, Any] | None:
    """Read-only summary aggregating cached audit entries and ``.decision-audit-provenance.json``."""
    if cache_dir is None:
        return None
    target_dir = Path(cache_dir)
    loaded = cache_io.read_disk_cache(target_dir)
    runs, _verdicts, _checks = provenance_store.read_provenance_state(target_dir)
    if loaded is None and not runs:
        return None
    lane_sets: dict[str, set[tuple[str, str, str]]] = {
        stage: set() for stage in provenance_store.PROVENANCE_STAGE_ORDER
    }
    if loaded is not None:
        for ns, stage in _NAMESPACE_TO_STAGE.items():
            entries, _order = loaded[ns]
            for entry in entries.values():
                if not isinstance(entry, dict) or has_any_float(entry):
                    continue
                cleaned = provenance_store.sanitize_provenance_provider_item(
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
    if len(hop_list) > provenance_store.MAX_PROVENANCE_RUNS:
        hop_list = hop_list[-provenance_store.MAX_PROVENANCE_RUNS :]

    lanes: dict[str, list[dict[str, str]]] = {}
    for stage in provenance_store.PROVENANCE_STAGE_ORDER:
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
