"""Deterministic edited Word (``.docx``) importer with author-date-to-``@S#`` citation re-linking.

Converts a student-edited Word manuscript back into a typed ``ManuscriptIR`` for
roll-forward into a new version without touching the archived parent version:
- Delegates all OOXML/ZIP/XML/comment/style plumbing to ``word.docx_primitives`` and
  ``word.render.paragraph_segments`` (zero ``zipfile``, ``lxml``, or ``docx`` imports).
- Delegates author-date parsing primitives and planned citation surfaces to
  ``citations.camp_cite_adapter``.
- Strips cover metadata lines and the compiled References / Bibliography list.
- Maps headings back to ``parent_manuscript`` / ``contract.required_headings`` section IDs
  while assigning fresh ``sec-<n>`` IDs to newly added headings.
- Deterministically re-links Word ``CITATION`` fields and typed author-date citations
  (parenthetical, multi-source semicolon lists, narrative, single/range pages) back to
  exact ``@S#`` markers ONLY when they match a single active ``EvidenceRecord`` unambiguously.
- Leaves ambiguous or unrecognized citations untouched in prose and records them in
  ``unrecognized_citations`` so Stage 4 Gate 1 catches and reports them honestly.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from essay_writer.citations.camp_cite_adapter import normalize_essay_style
from essay_writer.domain.ir import (
    AssignmentContract,
    EvidenceCatalog,
    ManuscriptIR,
    RevisionDiff,
    SectionIR,
    StudentSeedNote,
)
from essay_writer.domain.manuscript_codec import parse_section_markdown
from essay_writer.engine.word_import_extract import (
    extract_paragraphs as _extract_paragraphs,
)
from essay_writer.engine.word_import_extract import (
    extract_single_paragraph,
    strip_cover_and_references,
)
from essay_writer.engine.word_import_lookup import (
    build_citation_lookup as _build_citation_lookup,
)
from essay_writer.engine.word_import_narrative import relink_paragraph_citations
from essay_writer.engine.word_import_ooxml import extract_note_entries
from essay_writer.engine.word_import_relink import format_marker_item
from essay_writer.store.sequence_codecs import utc_now_iso
from essay_writer.word.docx_primitives import (
    MAX_COMMENTS_XML_BYTES,
    MAX_STYLES_XML_BYTES,
    MAX_TUTOR_AUTHOR_CHARS,
    MAX_TUTOR_COMMENT_CHARS,
    MAX_TUTOR_COMMENTS,
    MAX_TUTOR_DATE_CHARS,
    MAX_TUTOR_EXCERPT_CHARS,
    MAX_TUTOR_HEADING_CHARS,
    docx_style_names,
    extract_docx_comments,
    extract_docx_comments_from_bytes,
    normalize_heading_key,
    open_docx_safe,
    read_docx_bytes_bounded,
)
from essay_writer.word.tutor_comments import TutorComment

__all__ = [
    "MAX_COMMENTS_XML_BYTES",
    "MAX_STYLES_XML_BYTES",
    "MAX_TUTOR_AUTHOR_CHARS",
    "MAX_TUTOR_COMMENT_CHARS",
    "MAX_TUTOR_COMMENTS",
    "MAX_TUTOR_DATE_CHARS",
    "MAX_TUTOR_EXCERPT_CHARS",
    "MAX_TUTOR_HEADING_CHARS",
    "TutorComment",
    "WordImportResult",
    "extract_docx_comments",
    "import_edited_word_manuscript",
]

_format_marker_item = format_marker_item


@dataclass(frozen=True)
class WordImportResult:
    """Result of importing a student-edited ``.docx`` into a fresh ``ManuscriptIR``."""

    manuscript: ManuscriptIR
    docx_sha256: str
    relinked_citations: int
    unrecognized_citations: tuple[str, ...]
    stripped_cover_lines: int
    stripped_reference_lines: int
    tutor_comments: tuple[TutorComment, ...] = ()


def _build_section_id_resolver(
    *,
    contract: AssignmentContract | None,
    parent_manuscript: ManuscriptIR | None,
) -> tuple[
    dict[str, tuple[str, bool]],
    dict[str, tuple[StudentSeedNote, ...]],
    set[str],
]:
    by_heading: dict[str, tuple[str, bool]] = {}
    seeds_by_sec_id: dict[str, tuple[StudentSeedNote, ...]] = {}
    used_ids: set[str] = set()

    if parent_manuscript is not None:
        for sec in parent_manuscript.sections:
            used_ids.add(sec.section_id)
            key = normalize_heading_key(sec.heading)
            if key and key not in by_heading:
                by_heading[key] = (sec.section_id, sec.heading_locked_by_outline)
            sec_seeds = tuple(
                n for n in parent_manuscript.seed_notes if n.section_id == sec.section_id
            )
            if sec_seeds:
                seeds_by_sec_id[sec.section_id] = sec_seeds

    if contract is not None:
        for idx, req in enumerate(contract.required_headings, start=1):
            key = normalize_heading_key(req)
            if key and key not in by_heading:
                cand_id = f"sec-{idx}"
                while cand_id in used_ids:
                    idx += 1
                    cand_id = f"sec-{idx}"
                used_ids.add(cand_id)
                by_heading[key] = (cand_id, False)

    return by_heading, seeds_by_sec_id, used_ids


def _resolve_import_referencing_style(
    referencing_style: str | None,
    contract: AssignmentContract | None,
) -> str | None:
    if referencing_style is not None:
        return referencing_style
    if contract is not None:
        return contract.referencing_style
    return None


def _resolve_imported_title(
    parent_manuscript: ManuscriptIR | None,
    *,
    cover_title: str,
    contract: AssignmentContract | None,
    sequence_id: str,
) -> str:
    if parent_manuscript is not None and parent_manuscript.title.strip():
        return parent_manuscript.title.strip()
    if cover_title.strip():
        return cover_title.strip()
    if contract is not None and contract.question.strip():
        return contract.question.strip()
    return sequence_id.strip()


def _resolve_imported_contract_sha(
    contract: AssignmentContract | None,
    parent_manuscript: ManuscriptIR | None,
) -> str:
    if contract is not None:
        return contract.content_sha256()
    if parent_manuscript is not None:
        return parent_manuscript.contract_sha256
    return ""


def import_edited_word_manuscript(
    docx_path: Path,
    *,
    sequence_id: str,
    contract: AssignmentContract | None,
    evidence: EvidenceCatalog,
    parent_manuscript: ManuscriptIR | None,
    referencing_style: str | None = None,
    docx_bytes: bytes | None = None,
    manual_citations: Mapping[str, Mapping[str, Mapping[str, str]]] | None = None,
) -> WordImportResult:
    """Import a student-edited ``.docx`` file into a clean, re-linked ``ManuscriptIR``."""
    if not isinstance(sequence_id, str) or not sequence_id.strip():
        raise ValueError("sequence_id must be a non-empty string.")
    if not isinstance(evidence, EvidenceCatalog):
        raise TypeError(f"evidence must be EvidenceCatalog, got {type(evidence).__name__}")

    target = Path(docx_path)
    if target.suffix.lower() != ".docx":
        raise ValueError("Edited draft must be a Word (.docx) file.")

    raw_bytes = bytes(docx_bytes) if docx_bytes is not None else read_docx_bytes_bounded(target)
    docx_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    document = open_docx_safe(raw_bytes)
    style_names = docx_style_names(document)

    active_style = normalize_essay_style(
        _resolve_import_referencing_style(referencing_style, contract)
    )
    lookup = _build_citation_lookup(
        evidence, referencing_style=active_style, manual_citations=manual_citations
    )
    extracted, field_relinked = _extract_paragraphs(document, lookup)
    note_items, note_field_relinked = extract_note_entries(
        raw_bytes,
        extract_para=lambda para, allow: extract_single_paragraph(
            para, lookup, style_names, allow_heading_and_break=allow
        ),
    )
    body_paragraphs, cover_title, stripped_cover, stripped_refs = strip_cover_and_references(
        extracted,
        contract=contract,
        parent_manuscript=parent_manuscript,
    )
    if note_items:
        body_paragraphs.extend(note_items)
        field_relinked += note_field_relinked

    if not body_paragraphs:
        raise ValueError(
            "No essay body paragraphs were found in that Word document after removing cover and reference lines."
        )

    by_heading, seeds_by_sec_id, used_ids = _build_section_id_resolver(
        contract=contract,
        parent_manuscript=parent_manuscript,
    )
    known_headings_set = frozenset(by_heading.keys())
    tutor_comments = extract_docx_comments_from_bytes(
        raw_bytes,
        document=document,
        known_headings=known_headings_set,
    )

    grouped: list[tuple[str, list[str]]] = []
    current_heading = ""
    current_paras: list[str] = []
    relinked_text_total = 0
    unrecognized_all: list[str] = []

    for item in body_paragraphs:
        norm_h = normalize_heading_key(item.text)
        is_heading = item.is_heading_style or (
            norm_h in known_headings_set and len(item.text.split()) <= 20
        )
        if is_heading:
            if current_heading or current_paras:
                grouped.append((current_heading, current_paras))
            current_heading = item.text.strip()
            current_paras = []
            continue

        relinked_para, relinked_n, unrec = relink_paragraph_citations(item.text, lookup)
        relinked_text_total += relinked_n
        for hit in unrec:
            if hit not in unrecognized_all:
                unrecognized_all.append(hit)
        current_paras.append(relinked_para)

    if current_heading or current_paras:
        grouped.append((current_heading, current_paras))

    non_empty_groups = [(h, ps) for h, ps in grouped if any(p.strip() for p in ps)]
    if not non_empty_groups:
        raise ValueError(
            "No essay body paragraphs were found in that Word document after removing cover and reference lines."
        )

    assigned_ids: set[str] = set()
    next_sec_counter = 1

    def _allocate_fresh_sec_id() -> str:
        nonlocal next_sec_counter
        while True:
            cand = f"sec-{next_sec_counter}"
            next_sec_counter += 1
            if cand not in assigned_ids and cand not in used_ids:
                assigned_ids.add(cand)
                return cand

    sections_ir: list[SectionIR] = []
    for idx, (heading_text, para_list) in enumerate(non_empty_groups):
        resolved_heading = heading_text
        if not resolved_heading:
            if parent_manuscript is not None and idx < len(parent_manuscript.sections):
                resolved_heading = parent_manuscript.sections[idx].heading
            elif contract is not None and idx < len(contract.required_headings):
                resolved_heading = contract.required_headings[idx]
            else:
                resolved_heading = "Main Body"

        norm_h = normalize_heading_key(resolved_heading)
        if norm_h in by_heading and by_heading[norm_h][0] not in assigned_ids:
            sec_id, heading_locked = by_heading[norm_h]
            assigned_ids.add(sec_id)
        else:
            sec_id = _allocate_fresh_sec_id()
            heading_locked = False

        sec_seeds = seeds_by_sec_id.get(sec_id, ())
        sections_ir.append(
            parse_section_markdown(
                sec_id,
                resolved_heading,
                "\n\n".join(para_list),
                heading_locked=heading_locked,
                seed_notes=sec_seeds,
            )
        )

    resolved_title = _resolve_imported_title(
        parent_manuscript,
        cover_title=cover_title,
        contract=contract,
        sequence_id=sequence_id,
    )
    contract_sha = _resolve_imported_contract_sha(contract, parent_manuscript)
    prior_log = parent_manuscript.student_revision_log if parent_manuscript is not None else ()
    import_diff = RevisionDiff(
        revision=1,
        section_id="all",
        actor="student",
        summary=f"Imported edited Word draft ({target.name})",
        timestamp_utc=utc_now_iso(),
    )

    manuscript = ManuscriptIR(
        sequence_id=sequence_id.strip(),
        revision=1,
        contract_sha256=contract_sha,
        evidence_sha256=evidence.catalog_sha256,
        title=resolved_title,
        sections=tuple(sections_ir),
        rejected_source_ids=(
            parent_manuscript.rejected_source_ids if parent_manuscript is not None else ()
        ),
        seed_notes=parent_manuscript.seed_notes if parent_manuscript is not None else (),
        student_revision_log=(*prior_log, import_diff),
    )

    return WordImportResult(
        manuscript=manuscript,
        docx_sha256=docx_sha256,
        relinked_citations=field_relinked + relinked_text_total,
        unrecognized_citations=tuple(unrecognized_all),
        stripped_cover_lines=stripped_cover,
        stripped_reference_lines=stripped_refs,
        tutor_comments=tutor_comments,
    )
