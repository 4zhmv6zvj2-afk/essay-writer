"""Citation-aware free-edit section save engine for the Draft tab.

Strictly free of MCP, server, and ``sqlite3`` imports: validates writable
non-archived state, parses prose with ``parse_section_markdown``, preserves
locked headings and ``SectionIR.visuals`` verbatim, enforces fast deterministic
Gate 1 citation/source/quote integrity, and writes atomically via
``SequenceStore.save_manuscript_if_hash_matches``.
"""

from __future__ import annotations

import re
import unicodedata
from collections import deque
from datetime import UTC, datetime
from typing import Any, Final

from essay_writer.citations.writer_markers import check_writer_text, parse_markers
from essay_writer.domain.ir import (
    EvidenceCatalog,
    GateFinding,
    ManuscriptIR,
    RevisionDiff,
    SectionIR,
    SentenceUnit,
)
from essay_writer.domain.manuscript_codec import (
    extract_citation_anchors,
    parse_section_markdown,
)
from essay_writer.engine.evidence_verify import load_verified_source_texts
from essay_writer.engine.gates import run_gate1_citations
from essay_writer.engine.ui_draft import (
    INVISIBLE_FORMAT_AND_SEP_CHARS,
    MAX_ADVISORIES,
    MAX_ID_CHARS,
    SHA256_RE,
    DraftActionError,
    DraftState,
    has_forbidden_single_line_chars,
    load_draft_state,
    scrub_opt,
    validate_writable_essay,
)
from essay_writer.store.sequence_db import (
    ArchivedSequenceError,
    ManuscriptHashMismatchError,
)
from essay_writer.workspace.paths import is_archived

MAX_SECTION_MARKDOWN_CHARS: Final[int] = 60_000
MAX_GATE_WARNINGS: Final[int] = 10

_ATX_HEADING_RE: Final[re.Pattern[str]] = re.compile(r"^[ \t]{0,3}#{1,6}(?:[ \t]|$)")
_SETEXT_UNDERLINE_RE: Final[re.Pattern[str]] = re.compile(r"^[ \t]{0,3}(?:={3,}|-{3,})[ \t]*$")
_FULLWIDTH_AT_RE: Final[re.Pattern[str]] = re.compile(r"[\uff20\uff33]")
_SOFT_GATE1_CODES: Final[frozenset[str]] = frozenset({"citation-decorative"})


def _has_forbidden_multiline_chars(text: str) -> bool:
    for ch in text:
        if ch in ("\n", "\r", "\t"):
            continue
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


def _has_embedded_heading(normalized_markdown: str) -> bool:
    lines = normalized_markdown.split("\n")
    for idx, line in enumerate(lines):
        if _ATX_HEADING_RE.match(line) is not None:
            return True
        if idx > 0 and lines[idx - 1].strip() and _SETEXT_UNDERLINE_RE.match(line) is not None:
            return True
    return False


def _has_fullwidth_marker_spoof(text: str) -> bool:
    if _FULLWIDTH_AT_RE.search(text) is None:
        return False
    raw_scan = parse_markers(text)
    nfkc = unicodedata.normalize("NFKC", text)
    nfkc_scan = parse_markers(nfkc)
    return bool(nfkc_scan.broken) or len(nfkc_scan.spans) > len(raw_scan.spans)


def _rebuild_section_units(
    parsed_section: SectionIR,
    existing_section: SectionIR,
) -> SectionIR:
    """Apply free-edit IR invariants while carrying forward headings and visuals verbatim."""
    existing_by_text: dict[str, deque[SentenceUnit]] = {}
    for para in existing_section.paragraphs:
        for unit in para:
            existing_by_text.setdefault(unit.text, deque()).append(unit)

    rebuilt_paragraphs: list[tuple[SentenceUnit, ...]] = []
    for para in parsed_section.paragraphs:
        rebuilt_units: list[SentenceUnit] = []
        for unit in para:
            anchors = extract_citation_anchors(unit.text)
            prev_queue = existing_by_text.get(unit.text)
            if prev_queue:
                prev = prev_queue.popleft()
                rebuilt_units.append(
                    SentenceUnit(
                        sentence_id=unit.sentence_id,
                        text=unit.text,
                        origin=prev.origin,
                        locked_citations=anchors,
                        source_note_id=prev.source_note_id
                        if prev.source_note_id is not None
                        else unit.source_note_id,
                        source_note_text=prev.source_note_text
                        if prev.source_note_text is not None
                        else unit.source_note_text,
                    )
                )
            else:
                rebuilt_units.append(
                    SentenceUnit(
                        sentence_id=unit.sentence_id,
                        text=unit.text,
                        origin="student_repaired",
                        locked_citations=anchors,
                        source_note_id=unit.source_note_id,
                        source_note_text=unit.source_note_text,
                    )
                )
        if rebuilt_units:
            rebuilt_paragraphs.append(tuple(rebuilt_units))

    return SectionIR(
        section_id=existing_section.section_id,
        heading=existing_section.heading,
        heading_locked_by_outline=existing_section.heading_locked_by_outline,
        paragraphs=tuple(rebuilt_paragraphs),
        visuals=existing_section.visuals,
    )


def _serialize_gate_finding(finding: GateFinding) -> dict[str, Any]:
    return {
        "code": finding.code,
        "severity": finding.severity,
        "section_id": finding.section_id,
        "sentence_id": finding.sentence_id,
        "message": scrub_opt(finding.message),
        "remediation": scrub_opt(finding.remediation),
    }


def _next_step_for_finding(finding: GateFinding) -> str:
    cleaned = scrub_opt(finding.remediation).strip()
    if cleaned:
        return cleaned
    return "Fix the flagged citation issue and try saving this section again."


def save_draft_section_free_edit(
    *,
    essay_id: str,
    section_id: str,
    expected_ir_sha256: str,
    markdown: str,
) -> DraftState:
    """Validate, Gate 1-check, and atomically save a free-edited draft section."""
    cleaned_id, db_file, store, snapshot = validate_writable_essay(essay_id)
    phase = snapshot.phase

    if (
        not isinstance(section_id, str)
        or len(section_id) > MAX_ID_CHARS
        or not section_id.strip()
        or has_forbidden_single_line_chars(section_id)
    ):
        raise DraftActionError(
            "invalid-input",
            "Choose a valid section to edit.",
            "Refresh the Draft tab and select a section again.",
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

    if not isinstance(markdown, str):
        raise DraftActionError(
            "invalid-input",
            "Section prose must be plain text.",
            "Enter the updated section prose and try saving again.",
            essay_id=cleaned_id,
            phase=phase,
        )
    if len(markdown) > MAX_SECTION_MARKDOWN_CHARS:
        raise DraftActionError(
            "invalid-input",
            f"Section text exceeds the {MAX_SECTION_MARKDOWN_CHARS:,}-character limit.",
            "Shorten this section before saving again.",
            essay_id=cleaned_id,
            phase=phase,
        )
    if _has_forbidden_multiline_chars(markdown):
        raise DraftActionError(
            "invalid-input",
            "Section text contains invalid control or invisible formatting characters.",
            "Remove hidden control or directional characters and try saving again.",
            essay_id=cleaned_id,
            phase=phase,
        )

    normalized_md = markdown.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized_md:
        raise DraftActionError(
            "invalid-input",
            "Section text cannot be empty.",
            "Write at least one sentence for this section before saving.",
            essay_id=cleaned_id,
            phase=phase,
        )

    sec_id = section_id.strip()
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
            "draft-stale",
            "The draft was updated since you opened it.",
            "Refresh the Draft tab to view the latest text before saving your edit.",
            essay_id=cleaned_id,
            phase=phase,
        )

    existing_section = next((sec for sec in manuscript.sections if sec.section_id == sec_id), None)
    if existing_section is None:
        raise DraftActionError(
            "not-found",
            "That section could not be found in the saved draft.",
            "Refresh the Draft tab and select a section again.",
            essay_id=cleaned_id,
            phase=phase,
        )

    if _has_fullwidth_marker_spoof(normalized_md):
        raise DraftActionError(
            "citation-broken-marker",
            "Malformed or fullwidth citation marker found in section prose.",
            "Use standard verified citation markers such as [@S1] or [@S1, p. 14] and save again.",
            essay_id=cleaned_id,
            phase=phase,
        )

    # Check writer-authored References sections/lines before generic heading rejection so
    # ``## References`` always refuses with ``citation-references-from-model``.
    raw_ref_issue = check_writer_text(
        normalized_md,
        (),
        require_known_ids=False,
        forbid_author_year=False,
    )
    if raw_ref_issue is not None and raw_ref_issue.code == "references-from-model":
        raise DraftActionError(
            "citation-references-from-model",
            "Do not include a References heading or bibliography entries inside a draft section.",
            "Remove the References lines; Essay Writer compiles the reference list automatically.",
            essay_id=cleaned_id,
            phase=phase,
        )

    if _has_embedded_heading(normalized_md):
        raise DraftActionError(
            "invalid-input",
            "Section edits cannot include embedded headings; section headings stay locked.",
            "Remove the heading line and edit only the section body paragraphs.",
            essay_id=cleaned_id,
            phase=phase,
        )

    parsed_section = parse_section_markdown(
        existing_section.section_id,
        existing_section.heading,
        normalized_md,
        heading_locked=existing_section.heading_locked_by_outline,
        seed_notes=manuscript.seed_notes,
        visuals=existing_section.visuals,
    )
    if not parsed_section.paragraphs:
        raise DraftActionError(
            "invalid-input",
            "Section text must contain at least one readable sentence.",
            "Write at least one sentence for this section before saving.",
            essay_id=cleaned_id,
            phase=phase,
        )

    updated_section = _rebuild_section_units(parsed_section, existing_section)
    updated_sections = tuple(
        updated_section if sec.section_id == sec_id else sec for sec in manuscript.sections
    )

    new_rev = manuscript.revision + 1
    rev_entry = RevisionDiff(
        revision=new_rev,
        section_id=sec_id,
        actor="student",
        summary=f"Free-edited section {sec_id} in Draft tab",
        timestamp_utc=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
    )
    candidate_ms = ManuscriptIR(
        sequence_id=manuscript.sequence_id,
        revision=new_rev,
        contract_sha256=manuscript.contract_sha256,
        evidence_sha256=manuscript.evidence_sha256,
        title=manuscript.title,
        sections=updated_sections,
        rejected_source_ids=manuscript.rejected_source_ids,
        seed_notes=manuscript.seed_notes,
        student_revision_log=(*manuscript.student_revision_log, rev_entry),
    )

    # Load available verified source texts read-only for quote grounding and unquoted-copy checks.
    # Full disk completeness checks remain enforced by evaluate_sequence before review/compile.
    evidence_for_gate = (
        snapshot.evidence if snapshot.evidence is not None else EvidenceCatalog(records=())
    )
    loaded = load_verified_source_texts(
        cleaned_id,
        evidence_for_gate,
        base_dir=db_file.parent,
        read_only=True,
    )
    gate1_findings, _cited_ids = run_gate1_citations(
        candidate_ms,
        contract=snapshot.contract,
        evidence=evidence_for_gate,
        claim_graph=snapshot.claim_graph,
        gathered_texts=loaded.gathered_texts,
        source_texts_by_id=loaded.texts_by_source_id,
        edge_stripped_source_texts_by_id=loaded.edge_stripped_texts_by_source_id,
        disk_blockers=(),
    )

    hard_blockers: list[GateFinding] = []
    warnings: list[GateFinding] = []
    for finding in gate1_findings:
        if finding.section_id is not None and finding.section_id != sec_id:
            continue
        if finding.severity == "blocker" and finding.code not in _SOFT_GATE1_CODES:
            hard_blockers.append(finding)
        else:
            warnings.append(finding)

    if hard_blockers:
        first = hard_blockers[0]
        raise DraftActionError(
            first.code,
            scrub_opt(first.message),
            _next_step_for_finding(first),
            essay_id=cleaned_id,
            phase=phase,
            data={
                "gate_blockers": [_serialize_gate_finding(item) for item in hard_blockers[:10]],
            },
        )

    try:
        store.save_manuscript_if_hash_matches(
            candidate_ms,
            expected_ir_sha256=expected_sha,
            actor="student",
            summary=f"Student free-edited section {sec_id} in Draft tab",
        )
    except ArchivedSequenceError as exc:
        module_id = cleaned_id.rsplit("-", 1)[0]
        if is_archived(module_id):
            raise DraftActionError(
                "module-archived",
                "This module is archived and read-only.",
                "Unarchive the module or start a new essay project to make changes.",
                essay_id=cleaned_id,
                phase=phase,
            ) from exc
        raise DraftActionError(
            "version-archived-readonly",
            "This completed essay version is archived and read-only.",
            "Start a new version if you want to edit this draft.",
            essay_id=cleaned_id,
            phase=phase,
        ) from exc
    except ManuscriptHashMismatchError as exc:
        raise DraftActionError(
            "draft-stale",
            "The draft was updated since you opened it.",
            "Refresh the Draft tab to view the latest text before saving your edit.",
            essay_id=cleaned_id,
            phase=phase,
        ) from exc

    serialized_warnings = tuple(
        _serialize_gate_finding(item) for item in warnings[:MAX_GATE_WARNINGS]
    )
    warning_advisories = [
        str(item["message"])[:300]
        for item in serialized_warnings[:MAX_ADVISORIES]
        if item.get("message")
    ]
    refreshed = load_draft_state(
        essay_id=cleaned_id,
        section_id=sec_id,
        advisories=warning_advisories,
    )
    payload_dict = dict(refreshed.payload_dict)
    payload_dict["gate_warnings"] = list(serialized_warnings)
    return DraftState(
        payload=refreshed.payload,
        payload_dict=payload_dict,
        summary=refreshed.summary,
        active_essay_id=refreshed.active_essay_id,
        phase=refreshed.phase,
        gate_warnings=serialized_warnings,
    )
