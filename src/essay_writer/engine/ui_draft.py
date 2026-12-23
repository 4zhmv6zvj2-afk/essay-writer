"""Read/write engine projection and sentence editing for the Draft tab.

Strictly free of MCP, server, and ``sqlite3`` imports: reads open
``SequenceStore.open_readonly`` inside ``run_readonly_safe``, and writes
validate essay IDs, symlinks, archive state, citation-lock integrity, and
optimistic concurrency (``expected_ir_sha256``) atomically inside
``SequenceStore.save_manuscript_if_hash_matches``.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from camp_cite import SourceCard
from essay_ui import (
    DraftCitationRef,
    DraftFilterMode,
    DraftParagraphView,
    DraftReviewState,
    DraftSectionSummary,
    DraftSentenceNote,
    DraftSentenceView,
    DraftViewPayload,
    build_draft_view,
)
from essay_writer.citations.camp_cite_adapter import (
    evidence_record_to_source_card,
    get_essay_style,
    marker_span_to_cluster,
    normalize_essay_style,
)
from essay_writer.citations.writer_markers import (
    MarkerItem,
    MarkerSpan,
    check_writer_text,
    has_markers,
    parse_markers,
)
from essay_writer.decisions.provenance_store import summarize_decision_check_details
from essay_writer.diagnostics.redaction import scrub
from essay_writer.domain.claim_audit import short_citation_for_record
from essay_writer.domain.ir import (
    AssignmentContract,
    CitationAnchor,
    ClaimGraph,
    EvidenceCatalog,
    EvidenceRecord,
    ManuscriptIR,
    ReviewVerdict,
    RevisionDiff,
    SectionIR,
    SentenceUnit,
)
from essay_writer.domain.manuscript_codec import (
    extract_citation_anchors,
    strip_citation_markers,
)
from essay_writer.engine.evidence_verify import load_verified_pdf_ui_page_maps
from essay_writer.engine.gates import count_manuscript_word_breakdown
from essay_writer.engine.ui_sources import (
    DiscoveredProject,
    discover_projects_readonly,
    fast_db_phase,
    pick_default_project,
    project_title,
    validate_explicit_essay_id,
)
from essay_writer.store.sequence_db import (
    SEQUENCE_DB_NAME,
    ArchivedSequenceError,
    ManuscriptHashMismatchError,
    SequenceStore,
    run_readonly_safe,
)
from essay_writer.workspace.paths import (
    SEQUENCE_ID,
    is_archived,
    refuse_absolute_symlink_chain,
    work_dir,
)
from essay_writer.workspace.ui_language import load_ui_language

MAX_FILTERED_SENTENCES: Final[int] = 120
MAX_QUERY_CHARS: Final[int] = 200
MAX_ID_CHARS: Final[int] = 128
MAX_SENTENCE_TEXT_CHARS: Final[int] = 4_000
MAX_ADVISORIES: Final[int] = 5
_MAX_EXCERPT_CHARS: Final[int] = 500

SHA256_RE: Final[re.Pattern[str]] = re.compile(r"^[0-9a-f]{64}$")
# Reject raw/forged citation markers while allowing ordinary email addresses.
_INJECTED_MARKER_RE: Final[re.Pattern[str]] = re.compile(
    r"\[@|(?<![A-Za-z0-9._%+-])@S(?![A-Za-z])|(?<![A-Za-z0-9._%+-])@S\s*\d+|"
    r"(?<![A-Za-z0-9._%+-])@[A-Za-z]+\d+(?![A-Za-z0-9.-]*\.[A-Za-z]{2,})"
)
_SPACE_BEFORE_PUNCT_RE: Final[re.Pattern[str]] = re.compile(r"\s+([,.;:!?。，；：！？])")
_CLOSING_QUOTE_OR_PAREN_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:\.{3}|…|[.!?。！？]+)[”’\"'」』）)\]】]+$"
)
_ELLIPSIS_END_RE: Final[re.Pattern[str]] = re.compile(r"(?:\.{3}|…)$")
_TERMINAL_PUNCT_RE: Final[re.Pattern[str]] = re.compile(r"([.!?。！？]+)$")
_BIDI_CONTROL_CHARS: Final[frozenset[str]] = frozenset(
    "\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
)
INVISIBLE_FORMAT_AND_SEP_CHARS: Final[frozenset[str]] = (
    frozenset("\u00ad\u180e\u200b\u200c\u200d\u2060\ufeff\u2028\u2029") | _BIDI_CONTROL_CHARS
)

_DECISION_LABELS: Final[dict[str, tuple[str, str]]] = {
    "contradicted": ("Conflicts with source", "blocker"),
    "not_addressed": ("Not covered in source", "blocker"),
    "overclaims": ("Goes beyond source", "advisory"),
    "uncertain": ("Needs a closer look", "advisory"),
}


class DraftActionError(Exception):
    """Typed plain-language refusal raised by Draft tab engine actions."""

    def __init__(
        self,
        code: str,
        message: str,
        next_step: str,
        *,
        essay_id: str | None = None,
        phase: str | None = None,
        data: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.next_step = next_step
        self.essay_id = essay_id
        self.phase = phase
        self.data = dict(data) if data is not None else None


@dataclass(frozen=True)
class DraftState:
    """Projected Draft tab state plus concise summary metadata."""

    payload: DraftViewPayload
    payload_dict: dict[str, Any]
    summary: str
    active_essay_id: str | None
    phase: str
    gate_warnings: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True)
class DraftSnapshot:
    contract: AssignmentContract | None
    evidence: EvidenceCatalog | None
    claim_graph: ClaimGraph | None
    manuscript: ManuscriptIR | None
    verdict: ReviewVerdict | None
    draft_approved: bool
    is_compiled: bool
    version_archived: bool
    phase: str


def has_forbidden_single_line_chars(text: str) -> bool:
    for ch in text:
        code = ord(ch)
        if (
            code <= 0x1F
            or code == 0x7F
            or (0x80 <= code <= 0x9F)
            or ch in INVISIBLE_FORMAT_AND_SEP_CHARS
            or unicodedata.category(ch) == "Cf"
        ):
            return True
    return False


def _strip_cf_chars(text: str) -> str:
    return "".join(ch for ch in text if unicodedata.category(ch) != "Cf" and ch != "\u180e")


def _contains_forged_marker(text: str) -> bool:
    no_cf = _strip_cf_chars(text)
    nfkc = unicodedata.normalize("NFKC", no_cf)
    for candidate in (text, no_cf, nfkc):
        if has_markers(candidate):
            return True
        if parse_markers(candidate).broken:
            return True
        if _INJECTED_MARKER_RE.search(candidate) is not None:
            return True
    return False


def scrub_opt(text: str) -> str:
    return scrub(text) if text else ""


def _clean_prose_text(
    raw_text: str,
    *,
    render_narrative: Callable[[MarkerSpan], str] | None = None,
) -> str:
    if render_narrative is not None and "@S" in raw_text:
        scan = parse_markers(raw_text)
        if scan.spans:
            pieces: list[str] = []
            cursor = 0
            for span in scan.spans:
                if span.start > cursor:
                    pieces.append(raw_text[cursor : span.start])
                if span.form == "narrative":
                    pieces.append(render_narrative(span))
                else:
                    pieces.append(" ")
                cursor = span.end
            if cursor < len(raw_text):
                pieces.append(raw_text[cursor:])
            collapsed = _SPACE_BEFORE_PUNCT_RE.sub(r"\1", "".join(pieces))
            return " ".join(collapsed.split()).strip()
    stripped = strip_citation_markers(raw_text)
    collapsed = _SPACE_BEFORE_PUNCT_RE.sub(r"\1", stripped)
    return " ".join(collapsed.split()).strip()


def _format_fallback_anchor(
    source_id: str,
    page: str | None,
    rec: EvidenceRecord | None,
    *,
    narrative: bool = False,
) -> str:
    short = short_citation_for_record(rec, source_id).strip() or source_id
    if narrative:
        return short
    if page:
        locator = f"pp. {page}" if any(ch in page for ch in ("-", "–", "—")) else f"p. {page}"
        return f"({short}, {locator})"
    return f"({short})"


def _build_citation_formatter(
    referencing_style: str,
    evidence: EvidenceCatalog | None,
    spans_to_plan: Sequence[MarkerSpan],
) -> tuple[Any, Any, dict[str, EvidenceRecord]]:
    records_by_id: dict[str, EvidenceRecord] = {}
    cards: list[SourceCard] = []
    if evidence is not None:
        for rec in evidence.records:
            records_by_id[rec.source_id] = rec
            try:
                cards.append(evidence_record_to_source_card(rec))
            except (ValueError, TypeError):
                continue
    norm_style = normalize_essay_style(referencing_style or "harvard_ctr")
    plugin = get_essay_style(norm_style)
    clusters = []
    for idx, span in enumerate(spans_to_plan):
        try:
            clusters.append(
                marker_span_to_cluster(span, occurrence_id=f"d{idx}", position_index=idx)
            )
        except (ValueError, TypeError):
            continue
    try:
        plan = plugin.plan_document(cards, clusters)
    except (ValueError, TypeError, KeyError):
        plan = None
    return plugin, plan, records_by_id


def _render_span_text(
    span: MarkerSpan,
    *,
    pos_index: int,
    plugin: Any,
    plan: Any,
    records_by_id: Mapping[str, EvidenceRecord],
) -> str:
    if plan is not None:
        try:
            cluster = marker_span_to_cluster(
                span,
                occurrence_id=f"s{pos_index}",
                position_index=pos_index,
            )
            rendered = plugin.render_cluster(cluster, plan)
            text = str(getattr(rendered, "inline_text", "") or "").strip()
            if text:
                return text
        except (ValueError, TypeError, KeyError):
            pass
    parts: list[str] = []
    for item in span.items:
        rec = records_by_id.get(item.source_id)
        parts.append(
            _format_fallback_anchor(
                item.source_id,
                item.page or None,
                rec,
                narrative=(span.form == "narrative"),
            )
        )
    if span.form == "parenthetical" and len(parts) > 1:
        inner = "; ".join(p[1:-1] if p.startswith("(") and p.endswith(")") else p for p in parts)
        return f"({inner})"
    return " ".join(parts)


_PAGE_PREFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:(?:pp?\.|pages?)\s*|pp?\s+)", re.IGNORECASE
)
_PAGE_LIST_SPLIT_RE: Final[re.Pattern[str]] = re.compile(r"[,;]")
_PAGE_RANGE_SPLIT_RE: Final[re.Pattern[str]] = re.compile(r"[-–—\u2212]")


def _resolve_citation_pdf_page(
    source_id: str,
    page: str | None,
    *,
    pdf_page_maps_by_id: Mapping[str, Mapping[str, int]],
    pdf_total_pages_by_id: Mapping[str, int],
) -> tuple[int | None, int | None]:
    if not source_id or not isinstance(page, str):
        return None, None
    page_map = pdf_page_maps_by_id.get(source_id)
    if not page_map:
        return None, None
    total_pages = pdf_total_pages_by_id.get(source_id)
    cleaned_chars = "".join(
        ch for ch in _strip_cf_chars(page) if not (ord(ch) <= 0x1F or 0x7F <= ord(ch) <= 0x9F)
    )
    cleaned = " ".join(cleaned_chars.split()).strip()
    if not cleaned:
        return None, None
    candidates: list[str] = [cleaned]
    stripped = _PAGE_PREFIX_RE.sub("", cleaned).strip()
    if stripped and stripped not in candidates:
        candidates.append(stripped)
    first_part = _PAGE_LIST_SPLIT_RE.split(stripped or cleaned, maxsplit=1)[0].strip()
    first_part = _PAGE_PREFIX_RE.sub("", first_part).strip()
    if first_part and first_part not in candidates:
        candidates.append(first_part)
    leading = _PAGE_RANGE_SPLIT_RE.split(first_part, maxsplit=1)[0].strip()
    if leading and leading not in candidates:
        candidates.append(leading)
    for token in candidates:
        found = page_map.get(token)
        if found is None:
            found = page_map.get(token.lower())
        if found is not None:
            return found, total_pages
    return None, None


def _format_sentence_citations(
    sent: SentenceUnit,
    *,
    plugin: Any,
    plan: Any,
    records_by_id: Mapping[str, EvidenceRecord],
    use_localized: bool,
    span_offset: int,
    pdf_page_maps_by_id: Mapping[str, Mapping[str, int]] | None = None,
    pdf_total_pages_by_id: Mapping[str, int] | None = None,
) -> tuple[str, str, tuple[DraftCitationRef, ...], int]:
    """Return ``(display_text, citation_summary, citations, next_span_offset)``."""
    raw_text = sent.text
    scan = parse_markers(raw_text)
    rendered_by_span: list[str] = []
    if scan.spans:
        pieces: list[str] = []
        cursor = 0
        for span in scan.spans:
            if span.start > cursor:
                pieces.append(raw_text[cursor : span.start])
            rendered = _render_span_text(
                span,
                pos_index=span_offset,
                plugin=plugin,
                plan=plan,
                records_by_id=records_by_id,
            )
            span_offset += 1
            rendered_by_span.append(rendered)
            pieces.append(rendered)
            cursor = span.end
        if cursor < len(raw_text):
            pieces.append(raw_text[cursor:])
        display_text = " ".join("".join(pieces).split()).strip()
        display_text = _SPACE_BEFORE_PUNCT_RE.sub(r"\1", display_text)
    else:
        display_text = " ".join(raw_text.split()).strip()

    anchors: Sequence[CitationAnchor] = (
        sent.locked_citations if sent.locked_citations else extract_citation_anchors(raw_text)
    )
    citations: list[DraftCitationRef] = []
    formatted_seen: list[str] = []
    seen_summary: set[str] = set()
    for anchor in anchors:
        rec = records_by_id.get(anchor.source_id)
        item_span = MarkerSpan(
            0,
            0,
            "parenthetical",
            (
                MarkerItem(
                    anchor.source_id,
                    anchor.page or "",
                    primary_author=anchor.primary_author or "",
                    primary_year=anchor.primary_year or "",
                ),
            ),
            anchor.raw_marker or f"[@{anchor.source_id}]",
        )
        formatted = _render_span_text(
            item_span,
            pos_index=span_offset,
            plugin=plugin,
            plan=plan,
            records_by_id=records_by_id,
        )
        span_offset += 1
        if formatted and formatted not in seen_summary:
            seen_summary.add(formatted)
            formatted_seen.append(formatted)
        if rec is not None:
            raw_title = (
                rec.translated_title
                if use_localized and rec.translated_title.strip()
                else rec.title
            )
            title = scrub_opt(raw_title)
            summary = (
                scrub_opt(rec.summary_localized.strip())
                if use_localized and rec.summary_localized.strip()
                else ""
            )
            excerpt_raw = (
                rec.quotes[0].strip()
                if rec.quotes
                else (rec.key_findings[0].strip() if rec.key_findings else "")
            )
            excerpt = scrub_opt(excerpt_raw)
            if len(excerpt) > _MAX_EXCERPT_CHARS:
                excerpt = f"{excerpt[: _MAX_EXCERPT_CHARS - 1].rstrip()}…"
        else:
            title = ""
            summary = ""
            excerpt = ""
        pdf_page_index, pdf_total_pages = _resolve_citation_pdf_page(
            anchor.source_id,
            anchor.page,
            pdf_page_maps_by_id=pdf_page_maps_by_id or {},
            pdf_total_pages_by_id=pdf_total_pages_by_id or {},
        )
        citations.append(
            DraftCitationRef(
                source_id=anchor.source_id,
                formatted=scrub_opt(formatted),
                page=scrub_opt(anchor.page) if anchor.page else None,
                title=title,
                summary=summary,
                excerpt=excerpt,
                pdf_page_index=pdf_page_index,
                pdf_total_pages=pdf_total_pages,
            )
        )

    if not formatted_seen and rendered_by_span:
        for r in rendered_by_span:
            if r and r not in seen_summary:
                seen_summary.add(r)
                formatted_seen.append(r)

    citation_summary = "; ".join(formatted_seen)
    return display_text, citation_summary, tuple(citations), span_offset


def _read_snapshot(seq_id: str, db_file: Path) -> DraftSnapshot:
    if db_file.is_symlink():
        raise OSError("sequence.db cannot be a symlink.")
    refuse_absolute_symlink_chain(db_file)
    ro_store = SequenceStore.open_readonly(seq_id, db_path=db_file)

    def _read() -> DraftSnapshot:
        with ro_store._readonly_snapshot():
            contract = ro_store.load_contract()
            evidence = ro_store.load_evidence()
            claim_graph = ro_store.load_claim_graph()
            manuscript = ro_store.load_latest_manuscript()
            verdict = ro_store.load_latest_review_verdict()
            version_archived = ro_store.is_version_archived()
            plan_approved = ro_store.is_plan_approved()
            cur_sha = manuscript.ir_sha256 if manuscript is not None else ""
            draft_approved = bool(cur_sha and ro_store.is_draft_approved_for_compile(cur_sha))
            is_compiled = bool(cur_sha and ro_store.is_compiled_for(cur_sha))
            phase = fast_db_phase(
                ro_store,
                version_archived=version_archived,
                contract=contract,
                evidence=evidence,
                claim_graph=claim_graph,
                manuscript=manuscript,
                plan_approved=plan_approved,
            )
            return DraftSnapshot(
                contract=contract,
                evidence=evidence,
                claim_graph=claim_graph,
                manuscript=manuscript,
                verdict=verdict,
                draft_approved=draft_approved,
                is_compiled=is_compiled,
                version_archived=version_archived,
                phase=phase,
            )

    return run_readonly_safe(_read)


def _attach_exact_hash_notes(
    manuscript: ManuscriptIR,
    verdict: ReviewVerdict | None,
    decision_details: Mapping[str, Any] | None,
    records_by_id: Mapping[str, EvidenceRecord],
) -> tuple[dict[tuple[str, str], list[DraftSentenceNote]], int, int]:
    """Attach Reviewer (AI) and Decision Model notes strictly matching ``manuscript.ir_sha256``."""
    notes_by_key: dict[tuple[str, str], list[DraftSentenceNote]] = {}
    reviewer_count = 0
    decision_count = 0

    first_sent_by_sec: dict[str, str] = {}
    actual_sents_by_sec: dict[str, set[str]] = {}
    sent_texts_by_sec: dict[str, list[tuple[str, str]]] = {}
    first_drafted_target: tuple[str, str] | None = None
    for sec in manuscript.sections:
        entries: list[tuple[str, str]] = []
        sent_ids: set[str] = set()
        for para in sec.paragraphs:
            for sent in para:
                entries.append((sent.sentence_id, sent.text))
                sent_ids.add(sent.sentence_id)
        if entries:
            first_sent_by_sec[sec.section_id] = entries[0][0]
            actual_sents_by_sec[sec.section_id] = sent_ids
            sent_texts_by_sec[sec.section_id] = entries
            if first_drafted_target is None:
                first_drafted_target = (sec.section_id, entries[0][0])

    def _resolve_target(
        sec_id: str, sent_id: str | None, excerpt: str = ""
    ) -> tuple[str, str] | None:
        if sent_id and sent_id in actual_sents_by_sec.get(sec_id, ()):
            return (sec_id, sent_id)
        sec_entries = sent_texts_by_sec.get(sec_id, [])
        if sec_entries:
            if excerpt.strip():
                needle = excerpt.strip().casefold()
                for candidate_id, candidate_text in sec_entries:
                    if needle in candidate_text.casefold():
                        return (sec_id, candidate_id)
            return (sec_id, first_sent_by_sec[sec_id])
        return first_drafted_target

    if verdict is not None and verdict.ir_sha256 == manuscript.ir_sha256:
        for cs_note in verdict.claim_support_notes:
            target = _resolve_target(cs_note.section_id, cs_note.sentence_id, cs_note.essay_claim)
            if target is None:
                continue
            sev: str = "blocker" if cs_note.severity == "blocker" else "advisory"
            note = DraftSentenceNote(
                source_kind="reviewer",
                severity="blocker" if sev == "blocker" else "advisory",
                label="Claim support note",
                detail=scrub_opt(cs_note.essay_claim),
                source_says=scrub_opt(cs_note.source_says),
                suggested_fix=scrub_opt(cs_note.suggested_fix),
                source_id=cs_note.source_id,
            )
            notes_by_key.setdefault(target, []).append(note)
            reviewer_count += 1

        for ticket in verdict.revision_tickets:
            if ticket.status != "open":
                continue
            target = _resolve_target(ticket.section_id, ticket.sentence_id, ticket.excerpt)
            if target is None:
                continue
            note = DraftSentenceNote(
                source_kind="reviewer",
                severity="blocker",
                label="Revision needed",
                detail=scrub_opt(ticket.reason),
                source_says="",
                suggested_fix=scrub_opt(ticket.suggested_action),
                source_id=None,
            )
            notes_by_key.setdefault(target, []).append(note)
            reviewer_count += 1

    if isinstance(decision_details, Mapping):
        raw_draft = decision_details.get("draft_items")
        if isinstance(raw_draft, (list, tuple)):
            for entry in raw_draft:
                if not isinstance(entry, Mapping):
                    continue
                v_label = str(entry.get("verdict", "")).strip().lower()
                if not v_label or v_label == "supported":
                    continue
                sec_id = str(entry.get("section_id", "")).strip()
                sent_id = str(entry.get("sentence_id", "")).strip()
                if not sec_id or not sent_id:
                    continue
                label, sev_str = _DECISION_LABELS.get(v_label, ("Needs a closer look", "advisory"))
                raw_sids = entry.get("source_ids")
                first_sid: str | None = None
                if isinstance(raw_sids, (list, tuple)):
                    for s in raw_sids:
                        if isinstance(s, str) and s.strip():
                            first_sid = s.strip()
                            break
                rec = records_by_id.get(first_sid) if first_sid else None
                quote_raw = ""
                if rec is not None:
                    quote_raw = (
                        rec.quotes[0].strip()
                        if rec.quotes
                        else (rec.key_findings[0].strip() if rec.key_findings else "")
                    )
                if len(quote_raw) > _MAX_EXCERPT_CHARS:
                    quote_raw = f"{quote_raw[: _MAX_EXCERPT_CHARS - 1].rstrip()}…"
                detail_text = ""
                if first_sid:
                    short_cite = short_citation_for_record(rec, first_sid)
                    detail_text = f"Checked against {short_cite}."
                note = DraftSentenceNote(
                    source_kind="decision_model",
                    severity="blocker" if sev_str == "blocker" else "advisory",
                    label=label,
                    detail=scrub_opt(detail_text),
                    source_says=scrub_opt(quote_raw),
                    suggested_fix="",
                    source_id=first_sid,
                )
                target = _resolve_target(sec_id, sent_id)
                if target is None:
                    continue
                notes_by_key.setdefault(target, []).append(note)
                decision_count += 1

    return notes_by_key, reviewer_count, decision_count


def _empty_draft_state(
    *,
    active_essay_id: str | None = None,
    essay_title: str = "",
    essay_title_subtitle: str = "",
    referencing_style: str = "",
    phase: str = "",
    read_only: bool = False,
    advisories: Sequence[str] = (),
    summary: str = "No draft is available yet.",
) -> DraftState:
    ui_lang = load_ui_language()
    payload = build_draft_view(
        active_essay_id=active_essay_id,
        essay_title=scrub_opt(essay_title),
        essay_title_subtitle=scrub_opt(essay_title_subtitle),
        referencing_style=referencing_style,
        phase=phase,
        ui_language=ui_lang,
        read_only=read_only,
        advisories=advisories,
    )
    return DraftState(
        payload=payload,
        payload_dict=payload.to_dict(),
        summary=summary,
        active_essay_id=payload.active_essay_id,
        phase=payload.phase,
    )


def load_draft_state(
    essay_id: str | None = None,
    *,
    section_id: str | None = None,
    flagged_only: bool = False,
    query: str = "",
    advisories: Sequence[str] = (),
) -> DraftState:
    """Load the on-demand single-section (or filtered cross-section) Draft tab state."""
    projects = discover_projects_readonly()
    selected: DiscoveredProject | None

    if essay_id is not None:
        req_id = validate_explicit_essay_id(essay_id)
        selected = next((p for p in projects if p.option.essay_id == req_id), None)
        if selected is None:
            return _empty_draft_state(
                active_essay_id=None,
                summary=f"No readable essay project found for {req_id}.",
            )
    else:
        selected = pick_default_project(projects)
        if selected is None:
            return _empty_draft_state(summary="No essay projects found yet.")

    seq_id = selected.option.essay_id
    try:
        snapshot = _read_snapshot(seq_id, selected.db_file)
    except (OSError, ValueError):
        return _empty_draft_state(
            active_essay_id=None,
            read_only=True,
            summary=f"Could not read saved data for {seq_id}.",
        )

    contract = snapshot.contract
    evidence = snapshot.evidence
    claim_graph = snapshot.claim_graph
    manuscript = snapshot.manuscript
    read_only = bool(selected.is_effectively_archived or snapshot.version_archived)
    ui_lang = load_ui_language()
    use_localized = ui_lang.strip().lower() not in {"", "en"}
    referencing_style = contract.referencing_style if contract is not None else "harvard_ctr"

    english_title = project_title(manuscript, contract)
    loc_title = (
        contract.title_localized.strip()
        if use_localized and contract is not None and contract.title_localized.strip()
        else ""
    )
    essay_title = loc_title or english_title
    essay_title_subtitle = english_title if loc_title and loc_title != english_title else ""

    if manuscript is None or not manuscript.sections:
        return _empty_draft_state(
            active_essay_id=seq_id,
            essay_title=essay_title,
            essay_title_subtitle=essay_title_subtitle,
            referencing_style=referencing_style,
            phase=snapshot.phase,
            read_only=read_only,
            advisories=advisories,
            summary=f"No drafted sections exist yet for {seq_id}.",
        )

    try:
        decision_details = summarize_decision_check_details(
            selected.db_file.parent,
            ir_sha256=manuscript.ir_sha256,
        )
    except (OSError, ValueError, RecursionError):
        decision_details = None

    records_by_id: dict[str, EvidenceRecord] = (
        {rec.source_id: rec for rec in evidence.records} if evidence is not None else {}
    )
    notes_by_key, reviewer_note_count, decision_note_count = _attach_exact_hash_notes(
        manuscript,
        snapshot.verdict,
        decision_details,
        records_by_id,
    )
    total_note_count = reviewer_note_count + decision_note_count

    loc_headings: dict[str, str] = {}
    if use_localized and claim_graph is not None:
        for node in claim_graph.nodes:
            if node.section_id and node.heading_localized.strip():
                loc_headings.setdefault(node.section_id, node.heading_localized.strip())

    # Compute canonical rendered body word counts across ALL sections.
    exclude_cites = contract.word_band.exclude_in_text_citations if contract is not None else False
    total_word_count, section_word_counts = count_manuscript_word_breakdown(
        manuscript,
        evidence=evidence,
        referencing_style=referencing_style,
        exclude_in_text_citations=exclude_cites,
    )
    section_summaries: list[DraftSectionSummary] = []
    sec_index_map: dict[str, int] = {}
    sec_display_heading_map: dict[str, str] = {}
    note_count_by_sec: dict[str, int] = {}
    for (n_sec_id, _n_sent_id), n_list in notes_by_key.items():
        note_count_by_sec[n_sec_id] = note_count_by_sec.get(n_sec_id, 0) + len(n_list)

    for idx, sec in enumerate(manuscript.sections, start=1):
        eng_heading = sec.heading.strip() or sec.section_id
        loc_heading = loc_headings.get(sec.section_id, "")
        display_heading = loc_heading or eng_heading
        heading_subtitle = eng_heading if loc_heading and loc_heading != eng_heading else ""
        wc = section_word_counts.get(sec.section_id, 0)
        sec_index_map[sec.section_id] = idx
        sec_display_heading_map[sec.section_id] = scrub_opt(display_heading) or sec.section_id
        section_summaries.append(
            DraftSectionSummary(
                section_id=sec.section_id,
                index=idx,
                heading=scrub_opt(display_heading) or sec.section_id,
                heading_subtitle=scrub_opt(heading_subtitle),
                word_count=wc,
                note_count=note_count_by_sec.get(sec.section_id, 0),
                drafted=any(bool(p) for p in sec.paragraphs),
            )
        )

    # Validate raw bounds BEFORE stripping or scanning.
    raw_query = query or ""
    if not isinstance(raw_query, str) or len(raw_query) > MAX_QUERY_CHARS:
        raise DraftActionError(
            "invalid-input",
            f"Search text must be under {MAX_QUERY_CHARS} characters.",
            "Shorten your search text and try again.",
        )
    if has_forbidden_single_line_chars(raw_query):
        raise DraftActionError(
            "invalid-input",
            "Search text contains invalid control characters.",
            "Enter plain search text and try again.",
        )
    clean_query = raw_query.strip()

    raw_section_id: str | None = None
    if section_id is not None:
        if not isinstance(section_id, str) or len(section_id) > MAX_ID_CHARS:
            raise DraftActionError(
                "invalid-input",
                "Section ID was invalid or too long.",
                "Refresh the Draft tab and try again.",
            )
        if has_forbidden_single_line_chars(section_id):
            raise DraftActionError(
                "invalid-input",
                "Section ID contains invalid control characters.",
                "Refresh the Draft tab and try again.",
            )
        raw_section_id = section_id.strip() or None

    filter_mode: DraftFilterMode
    if clean_query:
        filter_mode = "search"
    elif flagged_only:
        filter_mode = "flagged"
    else:
        filter_mode = "section"

    # Choose selected section for single-section view.
    chosen_sec: SectionIR | None = None
    if raw_section_id:
        chosen_sec = next((s for s in manuscript.sections if s.section_id == raw_section_id), None)
    if chosen_sec is None:
        chosen_sec = next(
            (s for s in manuscript.sections if any(bool(p) for p in s.paragraphs)),
            manuscript.sections[0],
        )
    selected_section_id = chosen_sec.section_id
    selected_section_word_count = section_word_counts.get(selected_section_id, 0)

    # Collect target (section, para_idx, sent_idx, sent, notes) ONLY for returned prose.
    selected_rows: list[
        tuple[SectionIR, int, int, SentenceUnit, tuple[DraftSentenceNote, ...]]
    ] = []
    truncated = False

    if filter_mode == "section":
        for p_idx, para in enumerate(chosen_sec.paragraphs, start=1):
            for s_idx, sent in enumerate(para, start=1):
                s_notes = tuple(notes_by_key.get((chosen_sec.section_id, sent.sentence_id), ()))
                selected_rows.append((chosen_sec, p_idx, s_idx, sent, s_notes))
    else:
        q_folded = clean_query.casefold()
        for sec in manuscript.sections:
            for p_idx, para in enumerate(sec.paragraphs, start=1):
                for s_idx, sent in enumerate(para, start=1):
                    s_notes = tuple(notes_by_key.get((sec.section_id, sent.sentence_id), ()))
                    if flagged_only and not s_notes:
                        continue
                    if q_folded:
                        prose_folded = _clean_prose_text(sent.text).casefold()
                        raw_folded = sent.text.casefold()
                        if q_folded not in prose_folded and q_folded not in raw_folded:
                            continue
                    if len(selected_rows) >= MAX_FILTERED_SENTENCES:
                        truncated = True
                        break
                    selected_rows.append((sec, p_idx, s_idx, sent, s_notes))
                if truncated:
                    break
            if truncated:
                break

    # Pre-plan citations using ALL manuscript spans so year-disambiguation (2022a/2022b)
    # matches the full document deterministically across single-section loads and edits.
    spans_to_plan: list[MarkerSpan] = []
    for sec in manuscript.sections:
        for para in sec.paragraphs:
            for sent in para:
                spans_to_plan.extend(parse_markers(sent.text).spans)
    plugin, plan, records_by_id = _build_citation_formatter(
        referencing_style, evidence, spans_to_plan
    )

    paged_source_ids: set[str] = set()
    for _sec, _p_idx, _s_idx, sent, _s_notes in selected_rows:
        row_anchors = (
            sent.locked_citations if sent.locked_citations else extract_citation_anchors(sent.text)
        )
        for anchor in row_anchors:
            if anchor.source_id and anchor.page and anchor.page.strip():
                paged_source_ids.add(anchor.source_id)
    if paged_source_ids and evidence is not None:
        pdf_page_maps_by_id, pdf_total_pages_by_id = load_verified_pdf_ui_page_maps(
            seq_id,
            evidence,
            only_source_ids=paged_source_ids,
        )
    else:
        pdf_page_maps_by_id, pdf_total_pages_by_id = {}, {}

    # Group returned sentences into DraftParagraphViews preserving order.
    paragraphs_out: list[DraftParagraphView] = []
    current_key: tuple[str, int] | None = None
    current_sents: list[DraftSentenceView] = []
    span_offset = 0

    def _flush_para() -> None:
        if current_key is not None and current_sents:
            sec_id_k, p_idx_k = current_key
            paragraphs_out.append(
                DraftParagraphView(
                    section_id=sec_id_k,
                    section_index=sec_index_map.get(sec_id_k, 1),
                    section_heading=sec_display_heading_map.get(sec_id_k, sec_id_k),
                    paragraph_index=p_idx_k,
                    sentences=tuple(current_sents),
                )
            )

    for sec, p_idx, s_idx, sent, s_notes in selected_rows:
        key = (sec.section_id, p_idx)
        if key != current_key:
            _flush_para()
            current_key = key
            current_sents = []

        def _render_narr(span: MarkerSpan, _pos_index: int = span_offset) -> str:
            return _render_span_text(
                span,
                pos_index=_pos_index,
                plugin=plugin,
                plan=plan,
                records_by_id=records_by_id,
            )

        prose_text = _clean_prose_text(sent.text, render_narrative=_render_narr)
        display_text, citation_summary, citations, span_offset = _format_sentence_citations(
            sent,
            plugin=plugin,
            plan=plan,
            records_by_id=records_by_id,
            use_localized=use_localized,
            span_offset=span_offset,
            pdf_page_maps_by_id=pdf_page_maps_by_id,
            pdf_total_pages_by_id=pdf_total_pages_by_id,
        )
        current_sents.append(
            DraftSentenceView(
                section_id=sec.section_id,
                section_index=sec_index_map.get(sec.section_id, 1),
                section_heading=sec_display_heading_map.get(sec.section_id, sec.section_id),
                sentence_id=sent.sentence_id,
                paragraph_index=p_idx,
                sentence_index=s_idx,
                prose_text=scrub_opt(prose_text),
                display_text=scrub_opt(display_text),
                citation_summary=scrub_opt(citation_summary),
                citations=citations,
                origin=sent.origin,
                notes=s_notes,
            )
        )
    _flush_para()

    verdict = snapshot.verdict
    verdict_is_current = verdict is not None and verdict.ir_sha256 == manuscript.ir_sha256
    has_open_tickets = (
        verdict_is_current
        and verdict is not None
        and any(t.status == "open" for t in verdict.revision_tickets)
    )
    review_state: DraftReviewState
    if (
        total_note_count > 0
        or (verdict_is_current and verdict is not None and not verdict.passed)
        or has_open_tickets
    ):
        review_state = "flagged"
    elif verdict_is_current and verdict is not None and verdict.passed:
        review_state = "clear"
    else:
        review_state = "unreviewed"

    payload = build_draft_view(
        active_essay_id=seq_id,
        essay_title=scrub_opt(essay_title),
        essay_title_subtitle=scrub_opt(essay_title_subtitle),
        referencing_style=referencing_style,
        phase=snapshot.phase,
        ui_language=ui_lang,
        read_only=read_only,
        ir_sha256=manuscript.ir_sha256,
        total_word_count=total_word_count,
        selected_section_id=selected_section_id,
        selected_section_word_count=selected_section_word_count,
        review_state=review_state,
        draft_approved_for_compile=snapshot.draft_approved,
        total_note_count=total_note_count,
        reviewer_note_count=reviewer_note_count,
        decision_note_count=decision_note_count,
        filter_mode=filter_mode,
        query=clean_query,
        truncated=truncated,
        sections=section_summaries,
        paragraphs=paragraphs_out,
        advisories=[scrub_opt(a) for a in advisories if a and a.strip()],
    )
    summary = (
        f"Loaded draft for {seq_id} ({total_word_count:,} body words, "
        f"{len(section_summaries)} sections, review: {review_state})."
    )
    return DraftState(
        payload=payload,
        payload_dict=payload.to_dict(),
        summary=summary,
        active_essay_id=payload.active_essay_id,
        phase=payload.phase,
    )


def _format_anchor_as_bracket(anchor: CitationAnchor) -> str:
    if anchor.primary_author and anchor.primary_year:
        base = f"{anchor.primary_author}, {anchor.primary_year}, cited in @{anchor.source_id}"
    else:
        base = f"@{anchor.source_id}"
    if anchor.page:
        sep = "pp." if any(ch in anchor.page for ch in ("-", "–", "—")) else "p."
        return f"[{base}, {sep} {anchor.page}]"
    return f"[{base}]"


def _insert_markers_with_punctuation(clean_prose: str, marker_block: str) -> str:
    """Attach ``marker_block`` cleanly relative to ellipses, quotes, CJK, and ASCII periods."""
    if _CLOSING_QUOTE_OR_PAREN_RE.search(clean_prose) is not None:
        return f"{clean_prose} {marker_block}"
    if _ELLIPSIS_END_RE.search(clean_prose) is not None:
        return f"{clean_prose} {marker_block}"
    match = _TERMINAL_PUNCT_RE.search(clean_prose)
    if match is not None:
        head = clean_prose[: match.start()].rstrip()
        tail = match.group(1)
        if head:
            return f"{head} {marker_block}{tail}"
        return f"{marker_block}{tail}"
    return f"{clean_prose} {marker_block}."


def _canonical_marker_key(
    source_id: str,
    page: str | None = None,
    primary_author: str | None = None,
    primary_year: str | None = None,
) -> tuple[str, str | None, str | None, str | None]:
    return (source_id, page or None, primary_author or None, primary_year or None)


def _reattach_locked_markers(
    prose: str,
    target: SentenceUnit,
    *,
    referencing_style: str = "harvard_ctr",
    evidence: EvidenceCatalog | None = None,
    all_manuscript_spans: Sequence[MarkerSpan] | None = None,
) -> str:
    """Re-attach ``target``'s locked citation marker(s) cleanly, preserving narrative spans."""
    clean_prose = " ".join(prose.split()).strip()
    scan = parse_markers(target.text)

    # Plan narrative labels so narrative citations (e.g. @S1) stay in-place cleanly.
    narrative_spans = [sp for sp in scan.spans if sp.form == "narrative"]
    placed_keys: set[tuple[str, str | None, str | None, str | None]] = set()
    seen_markers: set[str] = set()

    if narrative_spans:
        plan_spans = all_manuscript_spans if all_manuscript_spans is not None else narrative_spans
        plugin, plan, records_by_id = _build_citation_formatter(
            referencing_style, evidence, plan_spans
        )
        for idx, span in enumerate(narrative_spans):
            span_keys = {
                _canonical_marker_key(a.source_id, a.page, a.primary_author, a.primary_year)
                for a in extract_citation_anchors(span.raw)
            }
            if span_keys and span_keys.issubset(placed_keys):
                continue
            rendered_label = _render_span_text(
                span,
                pos_index=idx,
                plugin=plugin,
                plan=plan,
                records_by_id=records_by_id,
            )
            candidates = [rendered_label]
            for item in span.items:
                rec = records_by_id.get(item.source_id)
                short_lbl = short_citation_for_record(rec, item.source_id).strip()
                if short_lbl and short_lbl not in candidates:
                    candidates.append(short_lbl)
            for label in candidates:
                if label and label in clean_prose:
                    clean_prose = clean_prose.replace(label, span.raw, 1)
                    placed_keys.update(span_keys)
                    seen_markers.add(span.raw.strip())
                    break

    # Collect remaining unplaced markers deduplicated by canonical citation key.
    markers: list[str] = []
    for span in scan.spans:
        span_anchors = extract_citation_anchors(span.raw)
        span_keys = {
            _canonical_marker_key(a.source_id, a.page, a.primary_author, a.primary_year)
            for a in span_anchors
        }
        if span_keys and span_keys.issubset(placed_keys):
            continue
        raw_marker = span.raw.strip()
        if not raw_marker:
            continue
        candidate = (
            f"[{raw_marker}]"
            if span.form == "narrative" and not raw_marker.startswith("[")
            else raw_marker
        )
        if candidate not in seen_markers:
            seen_markers.add(candidate)
            markers.append(candidate)
        placed_keys.update(span_keys)

    for anchor in target.locked_citations:
        a_key = _canonical_marker_key(
            anchor.source_id, anchor.page, anchor.primary_author, anchor.primary_year
        )
        if a_key in placed_keys:
            continue
        raw_m = anchor.raw_marker.strip()
        if raw_m.startswith("[") and raw_m.endswith("]"):
            candidate = raw_m
        else:
            candidate = _format_anchor_as_bracket(anchor)
        if candidate not in seen_markers:
            seen_markers.add(candidate)
            markers.append(candidate)
        placed_keys.add(a_key)

    if not markers:
        return clean_prose
    return _insert_markers_with_punctuation(clean_prose, " ".join(markers))


def validate_writable_essay(
    essay_id: object,
) -> tuple[str, Path, SequenceStore, DraftSnapshot]:
    if not isinstance(essay_id, str) or has_forbidden_single_line_chars(essay_id):
        raise DraftActionError(
            "invalid-input",
            "Use a valid essay ID such as URB7010-1.",
            "Choose a valid essay project ID such as URB7010-1 and try again.",
        )
    if any(ch in essay_id for ch in ("/", "\\")) or ".." in essay_id:
        raise DraftActionError(
            "invalid-input",
            "Use a valid essay ID such as URB7010-1.",
            "Choose a valid essay project ID such as URB7010-1 and try again.",
        )
    cleaned = essay_id.strip()
    if not cleaned or not SEQUENCE_ID.fullmatch(cleaned):
        raise DraftActionError(
            "invalid-input",
            "Use a valid versioned essay ID such as URB7010-1.",
            "Choose a versioned essay project ID such as URB7010-1 and try again.",
        )

    seq_folder = work_dir(cleaned)
    try:
        refuse_absolute_symlink_chain(seq_folder)
    except OSError as exc:
        raise DraftActionError(
            "invalid-input",
            "This essay folder could not be verified safely.",
            "Choose a valid essay project from the list and try again.",
            essay_id=cleaned,
        ) from exc

    if seq_folder.is_symlink() or not seq_folder.is_dir():
        raise DraftActionError(
            "not-found",
            f"Essay project {cleaned} was not found.",
            "Refresh the essay list and select an existing project.",
            essay_id=cleaned,
        )

    db_file = seq_folder / SEQUENCE_DB_NAME
    try:
        refuse_absolute_symlink_chain(db_file)
    except OSError as exc:
        raise DraftActionError(
            "invalid-input",
            "This essay database path could not be verified safely.",
            "Choose a valid essay project from the list and try again.",
            essay_id=cleaned,
        ) from exc

    if db_file.is_symlink():
        raise DraftActionError(
            "invalid-input",
            "This essay database path cannot be a symlink.",
            "Choose a valid essay project from the list and try again.",
            essay_id=cleaned,
        )

    if not db_file.is_file():
        raise DraftActionError(
            "not-found",
            f"No saved database was found for {cleaned}.",
            "Refresh the essay list and select an existing project.",
            essay_id=cleaned,
        )

    module_id = cleaned.rsplit("-", 1)[0]
    if is_archived(module_id):
        raise DraftActionError(
            "module-archived",
            "This module is archived and read-only.",
            "Unarchive the module or start a new essay project to make changes.",
            essay_id=cleaned,
        )

    try:
        snapshot = _read_snapshot(cleaned, db_file)
    except (OSError, ValueError) as exc:
        raise DraftActionError(
            "not-found",
            f"Could not read saved data for {cleaned}.",
            "Refresh the essay list and try again.",
            essay_id=cleaned,
        ) from exc

    if snapshot.version_archived:
        raise DraftActionError(
            "version-archived-readonly",
            "This completed essay version is archived and read-only.",
            "Start a new version if you want to edit this draft.",
            essay_id=cleaned,
            phase=snapshot.phase,
        )

    store = SequenceStore(cleaned, db_path=db_file)
    return cleaned, db_file, store, snapshot


def edit_draft_sentence(
    *,
    essay_id: str,
    section_id: str,
    sentence_id: str,
    expected_ir_sha256: str,
    text: str,
) -> DraftState:
    """Validate and save a single student sentence edit with citation-lock preservation."""
    cleaned_id, _db_file, store, snapshot = validate_writable_essay(essay_id)
    phase = snapshot.phase

    if not isinstance(section_id, str) or len(section_id) > MAX_ID_CHARS or not section_id.strip():
        raise DraftActionError(
            "invalid-input",
            "Choose a valid section to edit.",
            "Refresh the Draft tab and select a sentence again.",
            essay_id=cleaned_id,
            phase=phase,
        )
    if has_forbidden_single_line_chars(section_id):
        raise DraftActionError(
            "invalid-input",
            "Choose a valid section to edit.",
            "Refresh the Draft tab and select a sentence again.",
            essay_id=cleaned_id,
            phase=phase,
        )
    if (
        not isinstance(sentence_id, str)
        or len(sentence_id) > MAX_ID_CHARS
        or not sentence_id.strip()
        or has_forbidden_single_line_chars(sentence_id)
    ):
        raise DraftActionError(
            "invalid-input",
            "Choose a valid sentence to edit.",
            "Refresh the Draft tab and select a sentence again.",
            essay_id=cleaned_id,
            phase=phase,
        )
    if not isinstance(expected_ir_sha256, str) or not SHA256_RE.fullmatch(
        expected_ir_sha256.strip().lower()
    ):
        raise DraftActionError(
            "invalid-input",
            "The draft version token was missing or invalid.",
            "Refresh the Draft tab and try saving again.",
            essay_id=cleaned_id,
            phase=phase,
        )
    if not isinstance(text, str):
        raise DraftActionError(
            "invalid-input",
            "Sentence text must be plain text.",
            "Enter the edited sentence text and try again.",
            essay_id=cleaned_id,
            phase=phase,
        )
    if len(text) > MAX_SENTENCE_TEXT_CHARS:
        raise DraftActionError(
            "invalid-input",
            f"Sentence text exceeds the {MAX_SENTENCE_TEXT_CHARS:,}-character limit.",
            "Shorten this sentence and try saving again.",
            essay_id=cleaned_id,
            phase=phase,
        )
    # Check forged/homoglyph/zero-width-obfuscated citation markers BEFORE rejecting Cf chars.
    if _contains_forged_marker(text):
        raise DraftActionError(
            "citation-marker-not-allowed",
            "Citations are kept automatically. Edit only the sentence text without citation markers.",
            "Remove the citation marker and save your sentence text again.",
            essay_id=cleaned_id,
            phase=phase,
        )
    if has_forbidden_single_line_chars(text):
        raise DraftActionError(
            "invalid-input",
            "Sentence text contains invalid control characters or line breaks.",
            "Edit this as a single sentence of plain text and try again.",
            essay_id=cleaned_id,
            phase=phase,
        )
    stripped_prose = text.strip()
    if not stripped_prose:
        raise DraftActionError(
            "invalid-input",
            "Sentence text cannot be empty.",
            "Enter your updated sentence before saving.",
            essay_id=cleaned_id,
            phase=phase,
        )

    sec_id = section_id.strip()
    sent_id = sentence_id.strip()
    expected_sha = expected_ir_sha256.strip().lower()

    manuscript = snapshot.manuscript
    if manuscript is None:
        raise DraftActionError(
            "not-found",
            "No saved draft exists yet for this essay.",
            "Finish drafting the section first, then edit it here.",
            essay_id=cleaned_id,
            phase=phase,
        )
    if manuscript.ir_sha256 != expected_sha:
        raise DraftActionError(
            "stale-draft",
            "The draft was updated since you opened it.",
            "Refresh the Draft tab to view the latest text before saving your edit.",
            essay_id=cleaned_id,
            phase=phase,
        )

    ref_style = (
        snapshot.contract.referencing_style if snapshot.contract is not None else "harvard_ctr"
    )
    all_ms_spans: list[MarkerSpan] = []
    for sec in manuscript.sections:
        for para in sec.paragraphs:
            for sent in para:
                all_ms_spans.extend(parse_markers(sent.text).spans)
    target_unit: SentenceUnit | None = None
    rebuilt_saved_text = ""
    updated_sections: list[SectionIR] = []
    for sec in manuscript.sections:
        if sec.section_id != sec_id:
            updated_sections.append(sec)
            continue
        new_paras: list[tuple[SentenceUnit, ...]] = []
        for para in sec.paragraphs:
            new_sents: list[SentenceUnit] = []
            for sent in para:
                if sent.sentence_id == sent_id and target_unit is None:
                    target_unit = sent
                    rebuilt_text = _reattach_locked_markers(
                        stripped_prose,
                        sent,
                        referencing_style=ref_style,
                        evidence=snapshot.evidence,
                        all_manuscript_spans=all_ms_spans,
                    )
                    rebuilt_saved_text = rebuilt_text
                    new_sents.append(
                        SentenceUnit(
                            sentence_id=sent.sentence_id,
                            text=rebuilt_text,
                            origin="student_repaired",
                            locked_citations=sent.locked_citations,
                            source_note_id=sent.source_note_id,
                            source_note_text=sent.source_note_text,
                        )
                    )
                else:
                    new_sents.append(sent)
            new_paras.append(tuple(new_sents))
        updated_sections.append(
            SectionIR(
                section_id=sec.section_id,
                heading=sec.heading,
                heading_locked_by_outline=sec.heading_locked_by_outline,
                paragraphs=tuple(new_paras),
                visuals=sec.visuals,
            )
        )

    if target_unit is None:
        raise DraftActionError(
            "not-found",
            "That sentence could not be found in the saved draft.",
            "Refresh the Draft tab and select a sentence again.",
            essay_id=cleaned_id,
            phase=phase,
        )

    new_rev = manuscript.revision + 1
    rev_entry = RevisionDiff(
        revision=new_rev,
        section_id=sec_id,
        actor="student",
        summary=f"Edited sentence {sent_id} in Draft tab",
        timestamp_utc=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
    )
    updated_ms = ManuscriptIR(
        sequence_id=manuscript.sequence_id,
        revision=new_rev,
        contract_sha256=manuscript.contract_sha256,
        evidence_sha256=manuscript.evidence_sha256,
        title=manuscript.title,
        sections=tuple(updated_sections),
        rejected_source_ids=manuscript.rejected_source_ids,
        seed_notes=manuscript.seed_notes,
        student_revision_log=(*manuscript.student_revision_log, rev_entry),
    )

    try:
        store.save_manuscript_if_hash_matches(
            updated_ms,
            expected_ir_sha256=expected_sha,
            actor="student",
            summary=f"Student edited {sec_id}/{sent_id} in Draft tab",
        )
    except ArchivedSequenceError as exc:
        raise DraftActionError(
            "version-archived-readonly",
            "This completed essay version is archived and read-only.",
            "Start a new version if you want to edit this draft.",
            essay_id=cleaned_id,
            phase=phase,
        ) from exc
    except ManuscriptHashMismatchError as exc:
        raise DraftActionError(
            "stale-draft",
            "The draft was updated since you opened it.",
            "Refresh the Draft tab to view the latest text before saving your edit.",
            essay_id=cleaned_id,
            phase=phase,
        ) from exc

    # Fast deterministic citation check on the saved sentence.
    advisories: list[str] = []
    source_records = (
        [
            {
                "short_id": rec.source_id,
                "source_id": rec.source_id,
                "authors": list(rec.authors),
                "year": rec.year,
            }
            for rec in snapshot.evidence.records
        ]
        if snapshot.evidence is not None
        else []
    )
    saved_sentence_text = rebuilt_saved_text or _reattach_locked_markers(
        stripped_prose,
        target_unit,
        referencing_style=ref_style,
        evidence=snapshot.evidence,
        all_manuscript_spans=all_ms_spans,
    )
    issue = check_writer_text(
        saved_sentence_text,
        source_records,
        require_known_ids=bool(source_records),
        forbid_author_year=True,
    )
    if issue is not None:
        advisories.append(scrub_opt(issue.reason)[:300])

    return load_draft_state(
        essay_id=cleaned_id,
        section_id=sec_id,
        advisories=advisories[:MAX_ADVISORIES],
    )
