"""Read/write imperative shell and sentence editing for the Draft tab.

Strictly free of MCP, server, and ``sqlite3`` imports: reads go through
``engine.ui_access.read_readonly_sequence``, pure view projection lives in
``engine.ui_draft_projection``, and writes validate essay IDs, symlinks or
junctions, archive state, citation-lock integrity, and optimistic concurrency
(``expected_ir_sha256``) atomically inside
``SequenceStore.save_manuscript_if_hash_matches``.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from essay_writer.citations.writer_markers import (
    check_writer_text,
    has_markers,
    parse_markers,
)
from essay_writer.decisions.provenance_summary import summarize_decision_check_details
from essay_writer.domain.ir import (
    AssignmentContract,
    ClaimGraph,
    EvidenceCatalog,
    ManuscriptIR,
    ReviewVerdict,
    RevisionDiff,
    SectionIR,
    SentenceUnit,
)
from essay_writer.domain.manuscript_codec import extract_citation_anchors
from essay_writer.engine.evidence_verify import load_verified_pdf_ui_page_maps
from essay_writer.engine.sequence_eval import derive_phase, load_sequence_snapshot
from essay_writer.engine.ui_access import (
    has_forbidden_single_line_chars,
    read_readonly_sequence,
    resolve_draft_approved,
    select_project,
    strip_invisible_format_chars,
)
from essay_writer.engine.ui_draft_guard import MAX_ID_CHARS as MAX_ID_CHARS
from essay_writer.engine.ui_draft_guard import DraftActionError as DraftActionError
from essay_writer.engine.ui_draft_guard import (
    draft_err,
    require_draft_id,
    require_expected_sha,
    require_manuscript_matching_sha,
    save_draft_manuscript_checked,
)
from essay_writer.engine.ui_draft_guard import validate_writable_essay as validate_writable_essay
from essay_writer.engine.ui_draft_markers import (
    reattach_locked_markers,
    verify_reattached_citations,
)
from essay_writer.engine.ui_draft_notes import collect_manuscript_spans
from essay_writer.engine.ui_draft_projection import MAX_FILTERED_SENTENCES as MAX_FILTERED_SENTENCES
from essay_writer.engine.ui_draft_projection import (
    DraftProjectionInput,
    PdfPageMapLoader,
    build_empty_draft_state,
    project_draft_state,
)
from essay_writer.engine.ui_draft_projection import DraftState as DraftState
from essay_writer.engine.ui_sources_scrub import scrub_ui_text
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.workspace.ui_language import load_ui_language

MAX_QUERY_CHARS: Final[int] = 200
MAX_SENTENCE_TEXT_CHARS: Final[int] = 4_000
MAX_ADVISORIES: Final[int] = 5

# Reject raw/forged citation markers while allowing ordinary email addresses.
_INJECTED_MARKER_RE: Final[re.Pattern[str]] = re.compile(
    r"\[@|(?<![A-Za-z0-9._%+-])@S(?![A-Za-z])|(?<![A-Za-z0-9._%+-])@S\s*\d+|"
    r"(?<![A-Za-z0-9._%+-])@[A-Za-z]+\d+(?![A-Za-z0-9.-]*\.[A-Za-z]{2,})"
)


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
    manual_citations: Mapping[str, Mapping[str, Mapping[str, str]]] = field(default_factory=dict)


def _contains_forged_marker(text: str) -> bool:
    no_cf = strip_invisible_format_chars(text)
    nfkc = unicodedata.normalize("NFKC", no_cf)
    for candidate in (text, no_cf, nfkc):
        if has_markers(candidate):
            return True
        if parse_markers(candidate).broken:
            return True
        if _INJECTED_MARKER_RE.search(candidate) is not None:
            return True
        if extract_citation_anchors(candidate):
            return True
    return False


def scrub_opt(text: str, *, allow_multiline_ws: bool = True) -> str:
    return scrub_ui_text(text, allow_multiline_ws=allow_multiline_ws)


def _read_snapshot(seq_id: str, db_file: Path) -> DraftSnapshot:
    def _read(ro_store: SequenceStore) -> DraftSnapshot:
        snap = load_sequence_snapshot(ro_store, include_profile=False)
        verdict = (
            ro_store.load_latest_review_verdict() if snap.version_archived else snap.latest_verdict
        )
        draft_approved = resolve_draft_approved(ro_store, snap)
        return DraftSnapshot(
            contract=snap.contract,
            evidence=snap.evidence,
            claim_graph=snap.claim_graph,
            manuscript=snap.manuscript,
            verdict=verdict,
            draft_approved=draft_approved,
            is_compiled=snap.compiled,
            version_archived=snap.version_archived,
            phase=derive_phase(snap).value,
            manual_citations=snap.manual_citations,
        )

    return read_readonly_sequence(seq_id, db_file, _read)


def _check_query_param(
    raw: object,
    max_len: int,
    len_msg: str,
    ctrl_msg: str,
    len_step: str,
    ctrl_step: str | None = None,
) -> str:
    if not isinstance(raw, str) or len(raw) > max_len:
        raise DraftActionError("invalid-input", len_msg, len_step)
    if has_forbidden_single_line_chars(raw):
        raise DraftActionError("invalid-input", ctrl_msg, ctrl_step or len_step)
    return raw.strip()


def load_draft_state(
    essay_id: str | None = None,
    *,
    section_id: str | None = None,
    flagged_only: bool = False,
    query: str = "",
    advisories: Sequence[str] = (),
) -> DraftState:
    """Load the on-demand single-section (or filtered cross-section) Draft tab state."""
    _projects, selected, missing_reason = select_project(essay_id)
    if selected is None:
        return build_empty_draft_state(
            active_essay_id=None,
            ui_language=load_ui_language(),
            summary=missing_reason or "No essay projects found yet.",
            scrub_text=scrub_opt,
        )

    seq_id = selected.option.essay_id
    try:
        snapshot = _read_snapshot(seq_id, selected.db_file)
    except (OSError, ValueError):
        return build_empty_draft_state(
            active_essay_id=None,
            ui_language=load_ui_language(),
            read_only=True,
            summary=f"Could not read saved data for {seq_id}.",
            scrub_text=scrub_opt,
        )

    manuscript = snapshot.manuscript
    read_only = bool(selected.is_effectively_archived or snapshot.version_archived)
    ui_lang = load_ui_language()

    clean_query = ""
    raw_section_id: str | None = None
    decision_details: Mapping[str, Any] | None = None
    if manuscript is not None and manuscript.sections:
        clean_query = _check_query_param(
            query or "",
            MAX_QUERY_CHARS,
            f"Search text must be under {MAX_QUERY_CHARS} characters.",
            "Search text contains invalid control characters.",
            "Shorten your search text and try again.",
            "Enter plain search text and try again.",
        )
        raw_section_id = (
            _check_query_param(
                section_id,
                MAX_ID_CHARS,
                "Section ID was invalid or too long.",
                "Section ID contains invalid control characters.",
                "Refresh the Draft tab and try again.",
            )
            or None
            if section_id is not None
            else None
        )
        try:
            decision_details = summarize_decision_check_details(
                selected.db_file.parent,
                ir_sha256=manuscript.ir_sha256,
            )
        except (OSError, ValueError, RecursionError):
            decision_details = None

    load_pdf_maps: PdfPageMapLoader | None = None
    if snapshot.evidence is not None:
        evidence_ref = snapshot.evidence

        def _load_pdf_maps(
            source_ids: set[str],
        ) -> tuple[Mapping[str, Mapping[str, int]], Mapping[str, int]]:
            return load_verified_pdf_ui_page_maps(
                seq_id,
                evidence_ref,
                only_source_ids=source_ids,
            )

        load_pdf_maps = _load_pdf_maps

    return project_draft_state(
        DraftProjectionInput(
            essay_id=seq_id,
            manuscript=manuscript,
            contract=snapshot.contract,
            evidence=snapshot.evidence,
            claim_graph=snapshot.claim_graph,
            verdict=snapshot.verdict,
            decision_details=decision_details,
            draft_approved=snapshot.draft_approved,
            phase=snapshot.phase,
            read_only=read_only,
            ui_language=ui_lang,
            section_id=raw_section_id,
            flagged_only=flagged_only,
            query=clean_query,
            advisories=advisories,
            manual_citations=snapshot.manual_citations,
            load_pdf_page_maps=load_pdf_maps,
            scrub_text=scrub_opt,
        )
    )


def edit_draft_sentence(
    *,
    essay_id: str,
    section_id: str,
    sentence_id: str,
    expected_ir_sha256: str,
    text: str,
) -> DraftState:
    """Validate and save a single student sentence edit with citation-lock preservation."""
    writable = validate_writable_essay(essay_id)
    cleaned_id, phase = writable.essay_id, writable.phase
    sec_id = require_draft_id(
        section_id,
        message="Choose a valid section to edit.",
        next_step="Refresh the Draft tab and select a sentence again.",
        essay_id=cleaned_id,
        phase=phase,
    )
    sent_id = require_draft_id(
        sentence_id,
        message="Choose a valid sentence to edit.",
        next_step="Refresh the Draft tab and select a sentence again.",
        essay_id=cleaned_id,
        phase=phase,
    )
    expected_sha = require_expected_sha(expected_ir_sha256, essay_id=cleaned_id, phase=phase)

    def _err(code: str, message: str, next_step: str) -> DraftActionError:
        return draft_err(code, message, next_step, essay_id=cleaned_id, phase=phase)

    if not isinstance(text, str):
        raise _err(
            "invalid-input",
            "Sentence text must be plain text.",
            "Enter the edited sentence text and try again.",
        )
    if len(text) > MAX_SENTENCE_TEXT_CHARS:
        raise _err(
            "invalid-input",
            f"Sentence text exceeds the {MAX_SENTENCE_TEXT_CHARS:,}-character limit.",
            "Shorten this sentence and try saving again.",
        )
    # Check forged/homoglyph/zero-width-obfuscated citation markers BEFORE rejecting Cf chars.
    if _contains_forged_marker(text):
        raise _err(
            "citation-marker-not-allowed",
            "Citations are kept automatically. Edit only the sentence text without citation markers.",
            "Remove the citation marker and save your sentence text again.",
        )
    if has_forbidden_single_line_chars(text):
        raise _err(
            "invalid-input",
            "Sentence text contains invalid control characters or line breaks.",
            "Edit this as a single sentence of plain text and try again.",
        )
    stripped_prose = text.strip()
    if not stripped_prose:
        raise _err(
            "invalid-input",
            "Sentence text cannot be empty.",
            "Enter your updated sentence before saving.",
        )

    snapshot = writable.snapshot
    manuscript = require_manuscript_matching_sha(
        snapshot.manuscript,
        expected_sha,
        stale_code="stale-draft",
        essay_id=cleaned_id,
        phase=phase,
    )
    ref_style = (
        snapshot.contract.referencing_style if snapshot.contract is not None else "harvard_ctr"
    )
    all_ms_spans = collect_manuscript_spans(manuscript)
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
                    rebuilt_text = reattach_locked_markers(
                        stripped_prose,
                        sent,
                        referencing_style=ref_style,
                        evidence=snapshot.evidence,
                        all_manuscript_spans=all_ms_spans,
                        manual_citations=snapshot.manual_citations,
                    )
                    verify_error = verify_reattached_citations(rebuilt_text, sent)
                    if verify_error is not None:
                        raise _err(
                            "citation-marker-not-allowed",
                            verify_error,
                            "Remove unmatched brackets or citation-like text and save your sentence again.",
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
        raise _err(
            "not-found",
            "That sentence could not be found in the saved draft.",
            "Refresh the Draft tab and select a sentence again.",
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

    save_draft_manuscript_checked(
        writable.store,
        updated_ms,
        expected_sha=expected_sha,
        summary=f"Student edited {sec_id}/{sent_id} in Draft tab",
        stale_code="stale-draft",
        essay_id=cleaned_id,
        phase=phase,
    )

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
    issue = check_writer_text(
        rebuilt_saved_text,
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
