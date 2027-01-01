"""Verified PDF path mapping, private evidence map HTML, and provenance payloads."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from essay_ui.evidence_map import (
    EvidenceMapEntry,
    EvidenceMapExcerpt,
    EvidenceMapPageRef,
    build_evidence_map_html,
    validate_relative_pdf_href,
)
from essay_writer.citations.camp_cite_adapter import style_display_name
from essay_writer.domain.claim_audit import short_citation_for_record
from essay_writer.domain.ir import (
    SCHEMA_VERSION,
    AssignmentContract,
    CitationAnchor,
    EvidenceCatalog,
    EvidenceRecord,
    ManuscriptIR,
    ReviewVerdict,
)
from essay_writer.domain.manuscript_codec import (
    collect_manuscript_cited_source_ids,
    collect_visual_anchors,
    extract_citation_anchors,
)
from essay_writer.engine.compiler_paths import format_evidence_map_references
from essay_writer.engine.evidence_verify import (
    load_verified_pdf_page_index_maps,
    resolve_verified_pdf_uri,
)
from essay_writer.engine.gates import GateReport
from essay_writer.workspace.fingerprint import file_sha256
from essay_writer.workspace.paths import (
    has_symlink_ancestor,
    module_code,
    path_has_symlink_from,
)

_EVIDENCE_MAP_PAGE_RANGE_RE = re.compile(r"[-–—]")


def _parse_confined_pdf_locator_parts(raw_locator: str) -> list[str] | None:
    if not raw_locator or "\\" in raw_locator or ":" in raw_locator:
        return None
    if raw_locator.startswith(("/", "~")) or any(ch in raw_locator for ch in ("\x00", "?", "#")):
        return None
    parts = [part for part in raw_locator.split("/") if part not in ("", ".")]
    if not parts or any(part == ".." or part.startswith(".") for part in parts):
        return None
    return parts


def _verify_resolved_pdf_target(
    essay_id: str,
    record: EvidenceRecord,
    raw_locator: str,
    *,
    seq_dir: Path,
    seq_resolved: Path,
    cand_resolved: Path,
) -> str | None:
    if not cand_resolved.is_relative_to(seq_resolved):
        return None
    if not cand_resolved.is_file() or cand_resolved.suffix.lower() != ".pdf":
        return None
    uri, missing = resolve_verified_pdf_uri(
        essay_id,
        raw_locator,
        source_id=record.source_id,
        base_dir=seq_dir,
    )
    if uri is None or missing:
        return None
    if record.file_sha256:
        try:
            actual_sha = file_sha256(cand_resolved)
        except OSError:
            return None
        if actual_sha != record.file_sha256:
            return None
    try:
        rel_posix = cand_resolved.relative_to(seq_resolved).as_posix()
    except ValueError:
        return None
    return rel_posix if validate_relative_pdf_href(rel_posix) is not None else None


def resolve_verified_relative_pdf_path(
    essay_id: str,
    record: EvidenceRecord,
    *,
    seq_dir: Path,
) -> str | None:
    """Return a safe relative POSIX PDF path inside ``seq_dir``, or ``None`` if unsafe/unverified.

    Refuses retracted records, symlinks, path traversal, paths outside ``seq_dir``,
    non-PDF files, and SHA-256 tampered files.
    """
    if record.retracted:
        return None
    raw_locator = record.locator.strip()
    parts = _parse_confined_pdf_locator_parts(raw_locator)
    if parts is None:
        return None
    if has_symlink_ancestor(seq_dir) or not seq_dir.is_dir():
        return None
    candidate = seq_dir.joinpath(*parts)
    if has_symlink_ancestor(candidate) or path_has_symlink_from(candidate, seq_dir):
        return None
    try:
        seq_resolved = seq_dir.resolve()
        cand_resolved = candidate.resolve(strict=True)
    except OSError:
        return None
    return _verify_resolved_pdf_target(
        essay_id,
        record,
        raw_locator,
        seq_dir=seq_dir,
        seq_resolved=seq_resolved,
        cand_resolved=cand_resolved,
    )


def _resolve_physical_pdf_page(
    printed_page: str | None,
    page_index_map: Mapping[str, tuple[int, int]],
) -> int | None:
    if not printed_page or not page_index_map:
        return None
    cleaned = " ".join(printed_page.strip().split())
    if not cleaned:
        return None
    hit = page_index_map.get(cleaned)
    if hit is None:
        parts = [
            part.strip() for part in _EVIDENCE_MAP_PAGE_RANGE_RE.split(cleaned) if part.strip()
        ]
        if parts:
            hit = page_index_map.get(parts[0])
    if hit is None:
        return None
    page_idx = hit[0]
    if isinstance(page_idx, int) and not isinstance(page_idx, bool) and page_idx >= 0:
        return page_idx + 1
    return None


def _group_anchor_pages(anchors: Iterable[CitationAnchor]) -> dict[str, list[str | None]]:
    grouped: dict[str, list[str | None]] = {}
    for anchor in anchors:
        bucket = grouped.setdefault(anchor.source_id, [])
        cleaned_page = (
            " ".join(anchor.page.strip().split())
            if isinstance(anchor.page, str) and anchor.page.strip()
            else None
        )
        if cleaned_page is not None:
            if cleaned_page not in bucket:
                bucket.append(cleaned_page)
        elif not bucket:
            bucket.append(None)
    return grouped


def _record_usage_pages(
    pages_by_sid: dict[str, list[str]],
    seen_pages_by_sid: dict[str, set[str]],
    sid: str,
    page: str | None,
) -> None:
    cleaned = " ".join(page.strip().split()) if isinstance(page, str) else ""
    if not cleaned:
        return
    seen = seen_pages_by_sid.setdefault(sid, set())
    if cleaned not in seen:
        seen.add(cleaned)
        pages_by_sid.setdefault(sid, []).append(cleaned)


def _record_grouped_usage(
    grouped: Mapping[str, Sequence[str | None]],
    *,
    heading: str,
    excerpt_text: str,
    kind: str,
    pages_by_sid: dict[str, list[str]],
    seen_pages_by_sid: dict[str, set[str]],
    excerpts_by_sid: dict[str, list[tuple[str, str, str | None, str]]],
) -> None:
    for sid, pages in grouped.items():
        concrete = [p for p in pages if p is not None]
        for page in concrete:
            _record_usage_pages(pages_by_sid, seen_pages_by_sid, sid, page)
        if excerpt_text:
            first_page = concrete[0] if concrete else None
            excerpts_by_sid.setdefault(sid, []).append((heading, excerpt_text, first_page, kind))


def collect_manuscript_evidence_usage(
    manuscript: ManuscriptIR,
) -> tuple[dict[str, list[str]], dict[str, list[tuple[str, str, str | None, str]]]]:
    """Collect cited printed pages and sentence/visual excerpts per ``source_id``."""
    pages_by_sid: dict[str, list[str]] = {}
    seen_pages_by_sid: dict[str, set[str]] = {}
    excerpts_by_sid: dict[str, list[tuple[str, str, str | None, str]]] = {}

    for section in manuscript.sections:
        heading = section.heading.strip() or section.section_id
        if section.heading:
            for anchor in extract_citation_anchors(section.heading):
                _record_usage_pages(pages_by_sid, seen_pages_by_sid, anchor.source_id, anchor.page)
        for para in section.paragraphs:
            for unit in para:
                grouped = _group_anchor_pages(
                    (*unit.locked_citations, *extract_citation_anchors(unit.text))
                )
                _record_grouped_usage(
                    grouped,
                    heading=heading,
                    excerpt_text=unit.text.strip(),
                    kind="sentence",
                    pages_by_sid=pages_by_sid,
                    seen_pages_by_sid=seen_pages_by_sid,
                    excerpts_by_sid=excerpts_by_sid,
                )
        for visual in section.visuals:
            grouped = _group_anchor_pages(collect_visual_anchors(visual, include_axes=True))
            vis_text = next(
                (
                    part.strip()
                    for part in (visual.caption, visual.label, visual.source_note)
                    if part.strip()
                ),
                "",
            )
            _record_grouped_usage(
                grouped,
                heading=heading,
                excerpt_text=vis_text,
                kind="visual",
                pages_by_sid=pages_by_sid,
                seen_pages_by_sid=seen_pages_by_sid,
                excerpts_by_sid=excerpts_by_sid,
            )

    return pages_by_sid, excerpts_by_sid


def _collect_cited_records(
    manuscript: ManuscriptIR,
    evidence: EvidenceCatalog | None,
    gate_report: GateReport,
) -> list[EvidenceRecord]:
    if evidence is None:
        return []
    cited_ids: list[str] = []
    seen_sids: set[str] = set()
    for sid in (*collect_manuscript_cited_source_ids(manuscript), *gate_report.cited_ids):
        if sid not in seen_sids:
            seen_sids.add(sid)
            cited_ids.append(sid)
    records: list[EvidenceRecord] = []
    for sid in cited_ids:
        rec = evidence.get(sid)
        if rec is not None and not rec.retracted:
            records.append(rec)
    return records


def _build_evidence_map_entry(
    essay_id: str,
    rec: EvidenceRecord,
    *,
    seq_dir: Path,
    dest_dir: Path,
    same_output_dir: bool,
    formatted_refs: Mapping[str, str],
    pages_by_sid: Mapping[str, Sequence[str]],
    excerpts_by_sid: Mapping[str, Sequence[tuple[str, str, str | None, str]]],
    page_index_maps: Mapping[str, Mapping[str, tuple[int, int]]],
) -> EvidenceMapEntry:
    rel_pdf = resolve_verified_relative_pdf_path(essay_id, rec, seq_dir=seq_dir)
    if rel_pdf is not None and not same_output_dir:
        rel_pdf = resolve_verified_relative_pdf_path(essay_id, rec, seq_dir=dest_dir)
    idx_map = page_index_maps.get(rec.source_id, {}) if rel_pdf is not None else {}

    page_refs = tuple(
        EvidenceMapPageRef(
            printed_page=page_tok,
            pdf_page=_resolve_physical_pdf_page(page_tok, idx_map),
        )
        for page_tok in pages_by_sid.get(rec.source_id, ())
    )
    excerpts = tuple(
        EvidenceMapExcerpt(
            text=ex_text,
            section_heading=sec_heading,
            page=ex_page,
            pdf_page=_resolve_physical_pdf_page(ex_page, idx_map),
            kind=ex_kind,
        )
        for sec_heading, ex_text, ex_page, ex_kind in excerpts_by_sid.get(rec.source_id, ())
    )
    return EvidenceMapEntry(
        source_id=rec.source_id,
        formatted_reference=formatted_refs.get(rec.source_id, rec.title),
        title=rec.title,
        short_citation=short_citation_for_record(rec, rec.source_id),
        local_pdf_path=rel_pdf,
        cited_pages=page_refs,
        excerpts=excerpts,
        quotes=tuple(q for q in rec.quotes if q.strip()),
        cited=True,
    )


def render_private_evidence_map_html(
    *,
    essay_id: str,
    seq_dir: Path,
    dest_dir: Path,
    manuscript: ManuscriptIR,
    contract: AssignmentContract | None,
    evidence: EvidenceCatalog | None,
    gate_report: GateReport,
    referencing_style: str,
    compiled_at: str,
    manual_citations: Mapping[str, Mapping[str, Mapping[str, str]]] | None = None,
) -> str:
    """Render the local-only private evidence map HTML linking cited claims to verified PDFs."""
    cited_records = _collect_cited_records(manuscript, evidence, gate_report)
    formatted_refs = format_evidence_map_references(
        cited_records, referencing_style, manual_citations=manual_citations
    )
    pages_by_sid, excerpts_by_sid = collect_manuscript_evidence_usage(manuscript)

    page_index_maps: dict[str, dict[str, tuple[int, int]]] = {}
    if evidence is not None and cited_records:
        _pdf_paths, page_index_maps = load_verified_pdf_page_index_maps(
            essay_id,
            evidence,
            base_dir=seq_dir,
            only_source_ids=tuple(rec.source_id for rec in cited_records),
        )

    try:
        same_output_dir = dest_dir.resolve() == seq_dir.resolve()
    except OSError:
        same_output_dir = False

    entries = tuple(
        _build_evidence_map_entry(
            essay_id,
            rec,
            seq_dir=seq_dir,
            dest_dir=dest_dir,
            same_output_dir=same_output_dir,
            formatted_refs=formatted_refs,
            pages_by_sid=pages_by_sid,
            excerpts_by_sid=excerpts_by_sid,
            page_index_maps=page_index_maps,
        )
        for rec in cited_records
    )

    return build_evidence_map_html(
        essay_title=manuscript.title or module_code(essay_id),
        essay_id=essay_id,
        referencing_style_label=style_display_name(referencing_style),
        compiled_at=compiled_at,
        entries=entries,
        essay_question=contract.question if contract is not None else "",
        word_count=gate_report.word_count,
    )


def build_provenance_payload(
    *,
    sequence_id: str,
    manuscript: ManuscriptIR,
    docx_sha256: str,
    contract: AssignmentContract | None,
    evidence: EvidenceCatalog | None,
    verdict: ReviewVerdict,
    gate_report: GateReport,
    provenance_events: Sequence[dict[str, Any]],
    compiled_at: str,
    decision_ai_audit: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the JSON provenance record sealed alongside compiled deliverables."""
    opened_sources = (
        [
            {
                "source_id": rec.source_id,
                "title": rec.title,
                "authors": list(rec.authors),
                "year": rec.year,
                "doi": rec.doi,
                "locator": rec.locator,
                "printed_pages": list(rec.printed_pages),
            }
            for rec in evidence.records
        ]
        if evidence is not None
        else []
    )
    payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "sequence_id": sequence_id,
        "ir_sha256": manuscript.ir_sha256,
        "docx_sha256": docx_sha256,
        "contract_sha256": (
            contract.content_sha256() if contract is not None else manuscript.contract_sha256
        ),
        "evidence_sha256": (
            evidence.catalog_sha256 if evidence is not None else manuscript.evidence_sha256
        ),
        "word_count": gate_report.word_count,
        "cited_source_ids": list(gate_report.cited_ids),
        "opened_sources": opened_sources,
        "writing_sheet_seed_count": len(manuscript.seed_notes),
        "student_approved_ir_sha256": manuscript.ir_sha256,
        "revision_log": [diff.to_dict() for diff in manuscript.student_revision_log],
        "review_seal": verdict.to_dict(),
        "compiled_at": compiled_at,
        "provenance_events": [
            event for event in provenance_events if event.get("event_type") != "gate_blockers"
        ],
    }
    if decision_ai_audit is not None:
        payload["decision_ai_audit"] = decision_ai_audit
    return payload
