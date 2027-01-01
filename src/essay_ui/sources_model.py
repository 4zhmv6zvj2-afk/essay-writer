"""Pure, zero-I/O view-model builder for the Sources & Citations companion view."""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from essay_ui._model_helpers import (
    as_mapping,
    as_seq,
    clean_opt_str,
    clean_str,
    clean_str_tuple,
    has_float_value,
    normalize_ui_language,
    short_hex_sha,
)
from essay_ui._sources_card_codec import (
    STYLE_LABELS,
    SourceCitationDiagnostic,
    SourceManualCitation,
    citation_meta_for,
    coerce_title_casing,
    title_casing_advisories_for,
)
from essay_ui._sources_codec import (
    coerce_ai_use_declaration,
    coerce_decision_ai_audit,
    coerce_nonneg_int,
    coerce_pdf_page_index_map,
    coerce_pos_int,
    coerce_project,
    coerce_source_decision_verdicts,
    parse_sources_view_fields,
    validate_pdf_file_uri,
)
from essay_ui._sources_types import (
    SOURCES_VIEW_SCHEMA_VERSION,
    DecisionAuditLane,
    DecisionAuditSummary,
    EssayProjectOption,
    SourceCardView,
    SourceDecisionVerdicts,
    SourceDraftCitation,
    SourceReviewNote,
    SourcesCounts,
    SourceStatus,
    SourceUsageClaim,
    SourceUsageSection,
    SourceVerificationStatus,
    SupportsToDict,
)
from essay_ui._sources_usage import (
    MAX_DRAFT_CITATION_CHARS,
    MAX_DRAFT_CITATIONS_PER_SOURCE,
    attach_backing_quotes,
    collect_draft_usage,
    collect_planned_claims,
    collect_review_notes,
    compute_verification_status,
    short_citation,
    source_sort_key,
)
from essay_ui.activity_model import ActivityViewPayload

_has_any_float = has_float_value

__all__ = [
    "MAX_DRAFT_CITATIONS_PER_SOURCE",
    "MAX_DRAFT_CITATION_CHARS",
    "SOURCES_VIEW_SCHEMA_VERSION",
    "DecisionAuditLane",
    "DecisionAuditSummary",
    "EssayProjectOption",
    "SourceCardView",
    "SourceCitationDiagnostic",
    "SourceDecisionVerdicts",
    "SourceDraftCitation",
    "SourceManualCitation",
    "SourceReviewNote",
    "SourceStatus",
    "SourceUsageClaim",
    "SourceUsageSection",
    "SourceVerificationStatus",
    "SourcesCounts",
    "SourcesViewPayload",
    "SupportsToDict",
    "build_sources_view",
]


@dataclass(frozen=True)
class SourcesViewPayload:
    schema_version: int
    active_essay_id: str | None
    essay_title: str
    essay_question: str
    phase: str
    referencing_style: str
    referencing_style_label: str
    read_only: bool
    review_passed: bool | None
    review_is_current: bool
    projects: tuple[EssayProjectOption, ...]
    counts: SourcesCounts
    sources: tuple[SourceCardView, ...]
    empty_reason: str | None
    manuscript_revision: int | None = None
    manuscript_sha_short: str = ""
    review_sha_short: str = ""
    decision_ai_audit: DecisionAuditSummary | None = None
    activity: ActivityViewPayload | None = None
    ui_language: str = "en"
    can_trash_archived: bool = False
    trash_scope: str = ""
    trash_state_sha256: str = ""
    ai_use_declaration: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "ui_language": self.ui_language,
            "active_essay_id": self.active_essay_id,
            "essay_title": self.essay_title,
            "essay_question": self.essay_question,
            "phase": self.phase,
            "referencing_style": self.referencing_style,
            "referencing_style_label": self.referencing_style_label,
            "read_only": self.read_only,
            "review_passed": self.review_passed,
            "review_is_current": self.review_is_current,
            "projects": [p.to_dict() for p in self.projects],
            "counts": self.counts.to_dict(),
            "sources": [s.to_dict() for s in self.sources],
            "empty_reason": self.empty_reason,
            "manuscript_revision": self.manuscript_revision,
            "manuscript_sha_short": self.manuscript_sha_short,
            "review_sha_short": self.review_sha_short,
            "decision_ai_audit": (
                self.decision_ai_audit.to_dict() if self.decision_ai_audit is not None else None
            ),
            "activity": self.activity.to_dict() if self.activity is not None else None,
            "can_trash_archived": self.can_trash_archived,
            "trash_scope": self.trash_scope,
            "trash_state_sha256": self.trash_state_sha256,
            "ai_use_declaration": (
                {
                    k: list(v) if isinstance(v, list) else v
                    for k, v in self.ai_use_declaration.items()
                }
                if self.ai_use_declaration is not None
                else None
            ),
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> SourcesViewPayload:
        """Parse a serialized ``SourcesViewPayload`` mapping, defaulting optional fields."""
        return cls(**parse_sources_view_fields(raw))


@dataclass(frozen=True)
class _CardBuildContext:
    draft_by_id: Mapping[str, tuple[SourceUsageSection, ...]]
    planned_by_id: Mapping[str, tuple[SourceUsageClaim, ...]]
    review_by_id: Mapping[str, tuple[SourceReviewNote, ...]]
    draft_citations_by_id: Mapping[str, tuple[SourceDraftCitation, ...]]
    refs_map: Mapping[str, str]
    short_map: Mapping[str, str]
    uris_map: Mapping[str, str | None]
    page_maps: Mapping[str, Mapping[str, int]]
    total_pages_map: Mapping[str, int | None]
    verdicts_map: Mapping[str, SourceDecisionVerdicts | Mapping[str, Any]]
    missing_set: frozenset[str]
    title_casing_advisories_by_id: Mapping[str, Sequence[str]] | None
    citation_meta_by_id: Mapping[str, Mapping[str, Any]] | None
    review_passed: bool | None
    review_is_current: bool
    use_localized: bool


def _resolve_essay_header(
    *,
    contract_map: Mapping[str, Any] | None,
    manuscript_map: Mapping[str, Any] | None,
    project_options: tuple[EssayProjectOption, ...],
    active_id: str | None,
    referencing_style: str | None,
    referencing_style_label: str | None,
    use_localized: bool,
) -> tuple[str, str, str, str]:
    active_project = next((p for p in project_options if p.essay_id == active_id), None)
    loc_title = ""
    loc_question = ""
    if use_localized and contract_map is not None:
        loc_title = clean_str(contract_map.get("title_localized")).strip()
        loc_question = clean_str(contract_map.get("question_localized")).strip()
    ms_title = clean_str(manuscript_map.get("title")).strip() if manuscript_map is not None else ""
    project_title = active_project.title if active_project is not None else ""
    essay_title = loc_title or ms_title or project_title
    contract_question = (
        clean_str(contract_map.get("question")).strip() if contract_map is not None else ""
    )
    essay_question = loc_question or contract_question
    contract_style = (
        clean_str(contract_map.get("referencing_style")).strip() if contract_map is not None else ""
    )
    resolved_style = clean_str(referencing_style).strip() or contract_style or "harvard_ctr"
    resolved_style_label = clean_str(referencing_style_label).strip() or STYLE_LABELS.get(
        resolved_style, resolved_style
    )
    return essay_title, essay_question, resolved_style, resolved_style_label


def _resolve_review_freshness(
    verdict_map: Mapping[str, Any] | None,
    manuscript_map: Mapping[str, Any] | None,
) -> tuple[bool | None, bool, str, str]:
    verdict_passed_raw = verdict_map.get("passed") if verdict_map is not None else None
    review_passed = verdict_passed_raw if isinstance(verdict_passed_raw, bool) else None
    raw_vsha = verdict_map.get("ir_sha256") if verdict_map is not None else None
    raw_msha = manuscript_map.get("ir_sha256") if manuscript_map is not None else None
    verdict_sha = raw_vsha.strip() if isinstance(raw_vsha, str) else ""
    manuscript_sha = raw_msha.strip() if isinstance(raw_msha, str) else ""
    review_is_current = bool(verdict_sha and manuscript_sha and verdict_sha == manuscript_sha)
    return review_passed, review_is_current, verdict_sha, manuscript_sha


def _source_status(
    draft_sections: tuple[SourceUsageSection, ...],
    planned_claims: tuple[SourceUsageClaim, ...],
) -> SourceStatus:
    if draft_sections:
        return "cited"
    if planned_claims:
        return "planned"
    return "unused"


def _build_source_card(raw_rec: object, ctx: _CardBuildContext) -> SourceCardView | None:
    rec = as_mapping(raw_rec)
    if rec is None:
        return None
    sid = clean_str(rec.get("source_id")).strip()
    if not sid:
        return None
    authors = clean_str_tuple(rec.get("authors"))
    year = clean_str(rec.get("year")).strip()
    draft_sections = ctx.draft_by_id.get(sid, ())
    planned_claims = ctx.planned_by_id.get(sid, ())
    review_notes = ctx.review_by_id.get(sid, ())
    draft_citations = attach_backing_quotes(ctx.draft_citations_by_id.get(sid, ()), planned_claims)
    status = _source_status(draft_sections, planned_claims)
    is_retracted = bool(rec.get("retracted", False))
    is_missing = sid in ctx.missing_set
    suppress_pages = is_missing or is_retracted
    pdf_total_pages = None if suppress_pages else coerce_pos_int(ctx.total_pages_map.get(sid))
    pdf_page_index_map: Mapping[str, int] = (
        MappingProxyType({})
        if suppress_pages
        else coerce_pdf_page_index_map(ctx.page_maps.get(sid), total_pages=pdf_total_pages)
    )
    return SourceCardView(
        source_id=sid,
        status=status,
        retracted=is_retracted,
        missing_pdf=is_missing,
        pdf_file_uri=None if is_missing else validate_pdf_file_uri(ctx.uris_map.get(sid)),
        title=clean_str(rec.get("title")).strip(),
        authors=authors,
        year=year,
        short_citation=clean_str(ctx.short_map.get(sid)).strip()
        or short_citation(sid, authors, year),
        doi=clean_opt_str(rec.get("doi")),
        journal=clean_opt_str(rec.get("journal")),
        locator=clean_str(rec.get("locator")).strip(),
        formatted_reference=clean_str(ctx.refs_map.get(sid)).strip(),
        key_findings=clean_str_tuple(rec.get("key_findings")),
        planned_claims=planned_claims,
        draft_sections=draft_sections,
        review_notes=review_notes,
        quotes=clean_str_tuple(rec.get("quotes")),
        printed_pages=clean_str_tuple(rec.get("printed_pages")),
        draft_citations=draft_citations,
        verification_status=compute_verification_status(
            status=status,
            review_notes=review_notes,
            review_passed=ctx.review_passed,
            review_is_current=ctx.review_is_current,
        ),
        decision_verdicts=coerce_source_decision_verdicts(ctx.verdicts_map.get(sid)),
        translated_title=clean_str(rec.get("translated_title")).strip()
        if ctx.use_localized
        else "",
        summary_localized=clean_str(rec.get("summary_localized")).strip()
        if ctx.use_localized
        else "",
        pdf_page_index_map=pdf_page_index_map,
        pdf_total_pages=pdf_total_pages,
        title_casing=coerce_title_casing(rec.get("title_casing")),
        title_casing_advisories=title_casing_advisories_for(ctx.title_casing_advisories_by_id, sid),
        **citation_meta_for(ctx.citation_meta_by_id, sid, fallback_origin=rec.get("source_origin")),
    )


def _summarize_counts(sources: tuple[SourceCardView, ...]) -> SourcesCounts:
    return SourcesCounts(
        total=len(sources),
        cited=sum(1 for c in sources if c.status == "cited"),
        planned=sum(1 for c in sources if c.status == "planned"),
        unused=sum(1 for c in sources if c.status == "unused"),
        retracted=sum(1 for c in sources if c.retracted),
        missing_pdf=sum(1 for c in sources if c.missing_pdf),
    )


def _resolve_empty_reason(
    sources: tuple[SourceCardView, ...],
    active_id: str | None,
    project_options: tuple[EssayProjectOption, ...],
) -> str | None:
    if sources:
        return None
    if active_id is None and not project_options:
        return "No essay projects found yet."
    if active_id is None:
        return "Select an essay project to view its sources."
    return "No verified sources have been saved for this essay yet."


def build_sources_view(
    *,
    contract: SupportsToDict | Mapping[str, Any] | None = None,
    evidence: SupportsToDict | Mapping[str, Any] | None = None,
    claim_graph: SupportsToDict | Mapping[str, Any] | None = None,
    manuscript: SupportsToDict | Mapping[str, Any] | None = None,
    review_verdict: SupportsToDict | Mapping[str, Any] | None = None,
    projects: Sequence[EssayProjectOption | SupportsToDict | Mapping[str, Any]] = (),
    formatted_references_by_id: Mapping[str, str] | None = None,
    short_citations_by_id: Mapping[str, str] | None = None,
    pdf_file_uris_by_id: Mapping[str, str | None] | None = None,
    missing_pdf_ids: Collection[str] | None = None,
    pdf_page_index_maps_by_id: Mapping[str, Mapping[str, int]] | None = None,
    pdf_total_pages_by_id: Mapping[str, int | None] | None = None,
    active_essay_id: str | None = None,
    phase: str = "",
    referencing_style: str | None = None,
    referencing_style_label: str | None = None,
    read_only: bool = False,
    decision_ai_audit: DecisionAuditSummary | Mapping[str, Any] | None = None,
    decision_verdicts_by_id: Mapping[str, SourceDecisionVerdicts | Mapping[str, Any]] | None = None,
    activity: ActivityViewPayload | None = None,
    ui_language: str = "en",
    can_trash_archived: bool = False,
    trash_scope: str = "",
    trash_state_sha256: str = "",
    ai_use_declaration: Mapping[str, Any] | None = None,
    title_casing_advisories_by_id: Mapping[str, Sequence[str]] | None = None,
    citation_meta_by_id: Mapping[str, Mapping[str, Any]] | None = None,
) -> SourcesViewPayload:
    """Build a JSON-safe Sources & Citations view model from IR mappings or models."""
    if isinstance(missing_pdf_ids, (str, bytes)):
        raise TypeError("missing_pdf_ids must be a collection of source ID strings, not str/bytes")

    contract_map = as_mapping(contract)
    evidence_map = as_mapping(evidence)
    manuscript_map = as_mapping(manuscript)
    verdict_map = as_mapping(review_verdict)
    project_options = tuple(opt for item in projects if (opt := coerce_project(item)) is not None)
    active_id = (
        active_essay_id.strip()
        if isinstance(active_essay_id, str) and active_essay_id.strip()
        else None
    )
    norm_lang = normalize_ui_language(ui_language)
    use_localized = norm_lang != "en"

    essay_title, essay_question, resolved_style, resolved_style_label = _resolve_essay_header(
        contract_map=contract_map,
        manuscript_map=manuscript_map,
        project_options=project_options,
        active_id=active_id,
        referencing_style=referencing_style,
        referencing_style_label=referencing_style_label,
        use_localized=use_localized,
    )
    review_passed, review_is_current, verdict_sha, manuscript_sha = _resolve_review_freshness(
        verdict_map, manuscript_map
    )
    draft_by_id, section_headings, draft_citations_by_id = collect_draft_usage(manuscript_map)
    card_ctx = _CardBuildContext(
        draft_by_id=draft_by_id,
        planned_by_id=collect_planned_claims(
            as_mapping(claim_graph), section_headings, use_localized=use_localized
        ),
        review_by_id=collect_review_notes(verdict_map),
        draft_citations_by_id=draft_citations_by_id,
        refs_map=formatted_references_by_id or {},
        short_map=short_citations_by_id or {},
        uris_map=pdf_file_uris_by_id or {},
        page_maps=pdf_page_index_maps_by_id or {},
        total_pages_map=pdf_total_pages_by_id or {},
        verdicts_map=decision_verdicts_by_id or {},
        missing_set=frozenset(missing_pdf_ids) if missing_pdf_ids is not None else frozenset(),
        title_casing_advisories_by_id=title_casing_advisories_by_id,
        citation_meta_by_id=citation_meta_by_id,
        review_passed=review_passed,
        review_is_current=review_is_current,
        use_localized=use_localized,
    )
    raw_records = as_seq(evidence_map.get("records")) if evidence_map is not None else ()
    cards = [
        card
        for raw_rec in raw_records
        if (card := _build_source_card(raw_rec, card_ctx)) is not None
    ]
    cards.sort(key=lambda c: source_sort_key(c.source_id))
    sources_tuple = tuple(cards)

    manuscript_revision = (
        coerce_nonneg_int(manuscript_map.get("revision")) if manuscript_map is not None else None
    )
    return SourcesViewPayload(
        schema_version=SOURCES_VIEW_SCHEMA_VERSION,
        active_essay_id=active_id,
        essay_title=essay_title,
        essay_question=essay_question,
        phase=clean_str(phase).strip(),
        referencing_style=resolved_style,
        referencing_style_label=resolved_style_label,
        read_only=bool(read_only),
        review_passed=review_passed,
        review_is_current=review_is_current,
        projects=project_options,
        counts=_summarize_counts(sources_tuple),
        sources=sources_tuple,
        empty_reason=_resolve_empty_reason(sources_tuple, active_id, project_options),
        manuscript_revision=manuscript_revision,
        manuscript_sha_short=short_hex_sha(manuscript_sha),
        review_sha_short=short_hex_sha(verdict_sha),
        decision_ai_audit=coerce_decision_ai_audit(decision_ai_audit),
        activity=activity,
        ui_language=norm_lang,
        can_trash_archived=bool(can_trash_archived),
        trash_scope=trash_scope if trash_scope in {"module", "version"} else "",
        trash_state_sha256=trash_state_sha256 if len(trash_state_sha256) == 64 else "",
        ai_use_declaration=coerce_ai_use_declaration(ai_use_declaration),
    )
