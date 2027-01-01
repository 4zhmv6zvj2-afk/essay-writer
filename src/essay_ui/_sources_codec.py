"""Pure coercion and deserialization helpers for ``SourcesViewPayload``."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any, Final

from essay_ui._model_helpers import (
    as_mapping,
    as_seq,
    clean_archive_reason,
    clean_int,
    clean_opt_str,
    clean_str,
    has_float_value,
    normalize_ui_language,
    short_hex_sha,
)
from essay_ui._sources_card_codec import (
    AUDIT_STAGE_ORDER,
    coerce_decision_verdict_counts,
    parse_source_card_fields,
)
from essay_ui._sources_card_codec import (
    coerce_ai_use_declaration as _coerce_ai_use_declaration_impl,
)
from essay_ui._sources_types import (
    SOURCES_VIEW_SCHEMA_VERSION,
    DecisionAuditLane,
    DecisionAuditSummary,
    EssayProjectOption,
    SourceCardView,
    SourceDecisionVerdicts,
    SourcesCounts,
    SupportsToDict,
)
from essay_ui.activity_text import (
    has_forbidden_control_or_bidi,
    strip_control_and_bidi,
    validate_local_file_uri,
)

_HEX_DIGITS: Final[frozenset[str]] = frozenset("0123456789abcdefABCDEF")
_MAX_AUDIT_TOKEN_CHARS: Final[int] = 128
_MAX_PDF_PAGE_INDEX_ENTRIES: Final[int] = 1024
_MAX_PDF_PAGE_NUMBER: Final[int] = 10_000
_MAX_PDF_PAGE_LABEL_CHARS: Final[int] = 32
_AUDIT_STAGE_RANK: Final[dict[str, int]] = {
    stage: idx for idx, stage in enumerate(AUDIT_STAGE_ORDER)
}


def validate_pdf_file_uri(raw: object) -> str | None:
    return validate_local_file_uri(raw, suffix=".pdf")


def coerce_nonneg_int(raw: object) -> int | None:
    return clean_int(raw)


def coerce_pos_int(raw: object, *, max_value: int = _MAX_PDF_PAGE_NUMBER) -> int | None:
    return clean_int(raw, min_value=1, max_value=max_value)


def coerce_project(
    item: EssayProjectOption | SupportsToDict | Mapping[str, Any],
) -> EssayProjectOption | None:
    m = as_mapping(item)
    if m is None:
        return None
    essay_id = clean_str(m.get("essay_id")).strip()
    if not essay_id:
        return None
    return EssayProjectOption(
        essay_id=essay_id,
        module=clean_str(m.get("module")).strip(),
        title=clean_str(m.get("title")).strip(),
        phase=clean_str(m.get("phase")).strip(),
        version_archived=bool(m.get("version_archived", False)),
        status_label=clean_str(m.get("status_label")).strip(),
        read_only=bool(m.get("read_only", False)),
        version_archived_reason=clean_archive_reason(m.get("version_archived_reason")),
    )


def _clean_audit_token(raw: object) -> str:
    if not isinstance(raw, str):
        return ""
    if has_forbidden_control_or_bidi(raw):
        return ""
    cleaned = raw.strip()
    if len(cleaned) > _MAX_AUDIT_TOKEN_CHARS:
        return cleaned[:_MAX_AUDIT_TOKEN_CHARS]
    return cleaned


def _normalize_audit_lane(
    stage: object,
    provider: object,
    model: object,
    prompt_version: object = "",
) -> DecisionAuditLane | None:
    if not isinstance(stage, str) or stage not in _AUDIT_STAGE_RANK:
        return None
    clean_provider = _clean_audit_token(provider)
    clean_model = _clean_audit_token(model)
    if not clean_provider or not clean_model:
        return None
    return DecisionAuditLane(
        stage=stage,
        provider=clean_provider,
        model=clean_model,
        prompt_version=_clean_audit_token(prompt_version),
    )


def _finalize_audit_summary(
    raw_lanes: list[DecisionAuditLane],
    hop_count: int,
    local_count: int,
) -> DecisionAuditSummary | None:
    deduped: list[DecisionAuditLane] = []
    seen: set[tuple[str, str, str, str]] = set()
    for lane in raw_lanes:
        key = (lane.stage, lane.provider, lane.model, lane.prompt_version)
        if key in seen:
            continue
        seen.add(key)
        deduped.append(lane)
    deduped.sort(key=lambda lane: _AUDIT_STAGE_RANK[lane.stage])
    safe_hop = max(0, hop_count)
    safe_local = min(max(0, local_count), safe_hop)
    if not deduped and safe_hop == 0:
        return None
    return DecisionAuditSummary(
        lanes=tuple(deduped),
        fallback_hop_count=safe_hop,
        fallback_to_local_count=safe_local,
    )


def _coerce_audit_from_summary(raw: DecisionAuditSummary) -> DecisionAuditSummary | None:
    lanes: list[DecisionAuditLane] = []
    for entry in as_seq(raw.lanes):
        if not isinstance(entry, DecisionAuditLane):
            continue
        normalized = _normalize_audit_lane(
            entry.stage,
            entry.provider,
            entry.model,
            entry.prompt_version,
        )
        if normalized is not None:
            lanes.append(normalized)
    hop_int = coerce_nonneg_int(raw.fallback_hop_count)
    local_int = coerce_nonneg_int(raw.fallback_to_local_count)
    return _finalize_audit_summary(
        lanes,
        hop_int if hop_int is not None else 0,
        local_int if local_int is not None else 0,
    )


def _coerce_audit_from_mapping(raw: Mapping[str, Any]) -> DecisionAuditSummary | None:
    lanes_out: list[DecisionAuditLane] = []
    raw_lanes = raw.get("lanes")
    if isinstance(raw_lanes, Mapping):
        for stage in AUDIT_STAGE_ORDER:
            for item in as_seq(raw_lanes.get(stage)):
                if not isinstance(item, Mapping):
                    continue
                normalized = _normalize_audit_lane(
                    stage,
                    item.get("provider"),
                    item.get("model"),
                    item.get("prompt_version"),
                )
                if normalized is not None:
                    lanes_out.append(normalized)

    hop_count = 0
    local_count = 0
    for hop in as_seq(raw.get("fallback_hops")):
        if not isinstance(hop, Mapping):
            continue
        hop_count += 1
        if hop.get("fallback_to_local") is True:
            local_count += 1

    return _finalize_audit_summary(lanes_out, hop_count, local_count)


def coerce_decision_ai_audit(raw: object) -> DecisionAuditSummary | None:
    if raw is None or has_float_value(raw):
        return None
    if isinstance(raw, DecisionAuditSummary):
        return _coerce_audit_from_summary(raw)
    if not isinstance(raw, Mapping):
        return None
    return _coerce_audit_from_mapping(raw)


def coerce_pdf_page_index_map(
    raw: object,
    *,
    total_pages: int | None = None,
) -> Mapping[str, int]:
    if not isinstance(raw, Mapping) or has_float_value(raw):
        return MappingProxyType({})
    out: dict[str, int] = {}
    for raw_key, raw_val in raw.items():
        if not isinstance(raw_key, str):
            continue
        label = strip_control_and_bidi(raw_key).strip()
        if not label or len(label) > _MAX_PDF_PAGE_LABEL_CHARS:
            continue
        page_num = coerce_pos_int(raw_val)
        if page_num is None:
            continue
        if total_pages is not None and page_num > total_pages:
            continue
        out[label] = page_num
        if len(out) >= _MAX_PDF_PAGE_INDEX_ENTRIES:
            break
    return MappingProxyType(out)


def coerce_ai_use_declaration(raw: object) -> dict[str, Any] | None:
    return _coerce_ai_use_declaration_impl(raw, coerce_nonneg_int=coerce_nonneg_int)


def coerce_source_decision_verdicts(raw: object) -> SourceDecisionVerdicts | None:
    if (
        raw is None
        or has_float_value(raw)
        or not isinstance(raw, (SourceDecisionVerdicts, Mapping))
    ):
        return None
    counts = coerce_decision_verdict_counts(raw, coerce_nonneg_int=coerce_nonneg_int)
    return SourceDecisionVerdicts(*counts) if counts is not None else None


def _coerce_sources_counts(raw: object) -> SourcesCounts:
    raw_counts = as_mapping(raw) or {}
    return SourcesCounts(
        total=coerce_nonneg_int(raw_counts.get("total")) or 0,
        cited=coerce_nonneg_int(raw_counts.get("cited")) or 0,
        planned=coerce_nonneg_int(raw_counts.get("planned")) or 0,
        unused=coerce_nonneg_int(raw_counts.get("unused")) or 0,
        retracted=coerce_nonneg_int(raw_counts.get("retracted")) or 0,
        missing_pdf=coerce_nonneg_int(raw_counts.get("missing_pdf")) or 0,
    )


def _coerce_trash_fields(raw: Mapping[str, Any]) -> tuple[bool, str, str]:
    raw_scope = clean_str(raw.get("trash_scope")).strip()
    trash_scope = raw_scope if raw_scope in {"module", "version"} else ""
    raw_trash_sha = clean_str(raw.get("trash_state_sha256")).strip().lower()
    is_valid_sha = len(raw_trash_sha) == 64 and all(ch in _HEX_DIGITS for ch in raw_trash_sha)
    trash_sha = raw_trash_sha if is_valid_sha else ""
    can_trash = bool(raw.get("can_trash_archived", False)) and bool(trash_scope and trash_sha)
    if not can_trash:
        return False, "", ""
    return True, trash_scope, trash_sha


def _parse_source_cards(raw_sources: object) -> tuple[SourceCardView, ...]:
    empty_page_map: Mapping[str, int] = MappingProxyType({})
    cards: list[SourceCardView] = []
    for item in as_seq(raw_sources):
        parsed = parse_source_card_fields(
            item,
            coerce_pos_int=coerce_pos_int,
            coerce_page_map=coerce_pdf_page_index_map,
            validate_pdf_uri=validate_pdf_file_uri,
            empty_page_map=empty_page_map,
        )
        if parsed is not None:
            cards.append(SourceCardView(**parsed))
    return tuple(cards)


def parse_sources_view_fields(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Parse serialized ``SourcesViewPayload`` fields with backward-compatible defaults."""
    projects = tuple(
        opt for item in as_seq(raw.get("projects")) if (opt := coerce_project(item)) is not None
    )
    raw_passed = raw.get("review_passed")
    review_passed = raw_passed if isinstance(raw_passed, bool) else None
    can_trash, trash_scope, trash_sha = _coerce_trash_fields(raw)
    ref_style = clean_str(raw.get("referencing_style"), "harvard_ctr").strip() or "harvard_ctr"
    return {
        "schema_version": coerce_nonneg_int(raw.get("schema_version"))
        or SOURCES_VIEW_SCHEMA_VERSION,
        "active_essay_id": clean_opt_str(raw.get("active_essay_id")),
        "essay_title": clean_str(raw.get("essay_title")).strip(),
        "essay_question": clean_str(raw.get("essay_question")).strip(),
        "phase": clean_str(raw.get("phase")).strip(),
        "referencing_style": ref_style,
        "referencing_style_label": clean_str(raw.get("referencing_style_label")).strip(),
        "read_only": bool(raw.get("read_only", False)),
        "review_passed": review_passed,
        "review_is_current": bool(raw.get("review_is_current", False)),
        "projects": projects,
        "counts": _coerce_sources_counts(raw.get("counts")),
        "sources": _parse_source_cards(raw.get("sources")),
        "empty_reason": clean_opt_str(raw.get("empty_reason")),
        "manuscript_revision": coerce_nonneg_int(raw.get("manuscript_revision")),
        "manuscript_sha_short": short_hex_sha(raw.get("manuscript_sha_short")),
        "review_sha_short": short_hex_sha(raw.get("review_sha_short")),
        "ui_language": normalize_ui_language(raw.get("ui_language", "en")),
        "can_trash_archived": can_trash,
        "trash_scope": trash_scope,
        "trash_state_sha256": trash_sha,
        "ai_use_declaration": coerce_ai_use_declaration(raw.get("ai_use_declaration")),
    }
