"""Confirm-gated Word export. Draft writes nothing. Confirm writes .docx only."""

from __future__ import annotations

import copy
import io
import json
import posixpath
import re
import zipfile
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypeGuard

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from lxml import etree

import essay_writer.word.gates as gates
from essay_writer.brief.assignment_gate import (
    accept_draft,
    assignment_requirements,
    body_is_justified,
    cover_field_rows,
    cover_lines_from_field_rows,
    gate_content_words,
    layout_for,
    pack_with_registration,
    resolve_cover_spec,
    sequence_registration,
    student_fields_label,
)
from essay_writer.brief.cover_spec import cover_stored_title
from essay_writer.brief.outline_primary import apply_outline_primary
from essay_writer.brief.programme import STYLE_ID
from essay_writer.citations.citation_limits import withhold_body_cites
from essay_writer.citations.harvard import format_reference
from essay_writer.citations.textutil import (
    complete_citation_sources,
    is_reference_heading,
    without_surname_stub_lists,
)
from essay_writer.citations.writer_markers import (
    MarkerScan,
    check_writer,
    marker_issue_next,
    parse_markers,
)
from essay_writer.domain.manuscript_codec import pack_to_manuscript
from essay_writer.research.saved_sources import (
    list_written,
    load_citation_list,
    writer_sources_lines,
)
from essay_writer.stages.stage7 import rewrite_first_draft_md, stage7_edited
from essay_writer.stages.stage_llm import UNTRUSTED_FENCE
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.student_voice import (
    prose_for_surface,
    say,
    strip_word_labels,
)
from essay_writer.word.docx_primitives import (
    DOCX_OPEN_ERRORS,
    MAX_DOCX_ENTRIES,
    MAX_DOCX_MEMBER_BYTES,
    MAX_FOOTER_XML_BYTES,
    WORD_TITLE_LIMIT,
    WORD_TITLE_SPARE,
    EmptyFooter,
    document_title,
    docx_style_names,
    drop_stale_styles_with_effects,
    flat_title,
    font,
    hanging_paragraph,
    open_docx_safe,
    paragraph,
    paragraph_style_name,
    paragraph_text,
    read_docx_bytes_bounded,
    read_zip_member_bounded,
    style_document,
)
from essay_writer.word.draft_from_review import CRITICAL_REVIEW
from essay_writer.word.draft_record import (
    PreparedDraft,
    WordHydration,
    apply_opened_citation_cached,
    prepare_draft,
    record_from_pack,
    resolve_saved_sources,
    word_hydration,
)
from essay_writer.word.essay_draft import attach_word_chat
from essay_writer.word.reference_gates import resolve_sequence_references
from essay_writer.word.review_state import eqr_record, eqr_verdict
from essay_writer.word.saved_draft import draft_json_in, intact_saved_first_draft, load_draft_json
from essay_writer.word.validate import (
    TOOL as VALIDATE_TOOL,
)
from essay_writer.word.validate import (
    inspect_pack,
    pack_assignment_text,
    pack_identity,
    validate_table_grid,
    word_contract_refusal,
)
from essay_writer.word.word_log import (
    log_word_docx_written,
    log_word_manifest,
    quiet_word_step,
    word_pack,
)
from essay_writer.workspace.confirm import (
    NO_MATCHING_DRAFT,
    PERSON_BLOCK,
    PREVIEW,
    SAVE,
    confirm_ready,
    consume_draft,
    guard_write_door,
    latest_draft,
    load_draft_by_digest,
    now,
    phase_refusal,
    refuse,
    save_draft,
    writer_clears_left,
)
from essay_writer.workspace.durable import (
    RepoSaveRefused,
    refuse_repo_write,
    replace_bytes,
    repo_save_refused,
)
from essay_writer.workspace.fingerprint import digest
from essay_writer.workspace.paths import (
    module_code,
    relative,
    sequence_number,
    sequence_write_error,
    work_dir,
)
from essay_writer.workspace.state import (
    guard_damaged_records,
    load_state,
    research_index,
    save_state,
    state_lock,
)

if TYPE_CHECKING:
    from docx.document import Document as DocumentType

TOOL = "essay_draft_render_word"


_R_ID_ATTR = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
_MAX_FOOTER_MEMBERS = 16


def _default_footer_members(archive: zipfile.ZipFile) -> tuple[bool, list[str]]:
    """Resolve main (default) section footer archive members from document.xml and rels."""
    parser = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False)
    try:
        doc_bytes = read_zip_member_bounded(archive, "word/document.xml", MAX_DOCX_MEMBER_BYTES)
        doc_root = etree.fromstring(doc_bytes, parser=parser)
    except (KeyError, ValueError, etree.LxmlError):
        return False, []
    footer_refs = doc_root.findall(".//" + qn("w:footerReference"))
    if not footer_refs:
        return False, []
    default_rids = list(
        dict.fromkeys(
            rid.strip()
            for ref in footer_refs
            if (ref.get(qn("w:type")) or "default") == "default"
            and isinstance((rid := ref.get(_R_ID_ATTR)), str)
            and rid.strip()
        )
    )
    if not default_rids:
        return True, []
    try:
        rels_bytes = read_zip_member_bounded(
            archive, "word/_rels/document.xml.rels", MAX_FOOTER_XML_BYTES
        )
        rels_root = etree.fromstring(rels_bytes, parser=parser)
    except (KeyError, ValueError, etree.LxmlError):
        return True, []
    targets_by_id: dict[str, str] = {}
    for rel in rels_root:
        rel_id = rel.get("Id")
        target = rel.get("Target")
        if isinstance(rel_id, str) and isinstance(target, str):
            targets_by_id[rel_id] = target
    raw_members: list[str] = []
    for rid in default_rids:
        raw_target = targets_by_id.get(rid)
        if not raw_target:
            continue
        cleaned = raw_target.lstrip("/")
        joined = cleaned if cleaned.startswith("word/") else posixpath.join("word", cleaned)
        normalized = posixpath.normpath(joined)
        if normalized.startswith("word/") and ".." not in normalized.split("/"):
            raw_members.append(normalized)
    members = list(dict.fromkeys(raw_members))[:_MAX_FOOTER_MEMBERS]
    return True, members


def empty_footer_refusal(path) -> dict[str, object] | None:
    """Refuse a Word file whose main section footer has no PAGE field."""
    reason = "The page number is missing. An empty footer is refused."
    try:
        raw_bytes = read_docx_bytes_bounded(Path(path))
        with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as archive:
            if len(archive.infolist()) > MAX_DOCX_ENTRIES:
                raise ValueError("Word document has too many ZIP members.")
            has_refs, targets = _default_footer_members(archive)
            if has_refs:
                if not targets:
                    return refuse(
                        "footer",
                        reason,
                        next="Ask me to rebuild the Word file with page numbers in the footer.",
                        wrote=False,
                    )
                for member in targets:
                    xml = read_zip_member_bounded(archive, member, MAX_FOOTER_XML_BYTES).decode(
                        "utf-8"
                    )
                    if "PAGE" in xml and "instrText" in xml:
                        return None
                return refuse(
                    "footer",
                    reason,
                    next="Ask me to rebuild the Word file with page numbers in the footer.",
                    wrote=False,
                )
            xml = read_zip_member_bounded(archive, "word/footer1.xml", MAX_FOOTER_XML_BYTES).decode(
                "utf-8"
            )
    except (KeyError, OSError, ValueError, UnicodeDecodeError, zipfile.BadZipFile):
        return refuse(
            "footer",
            reason,
            next="Ask me to rebuild the Word file with page numbers in the footer.",
            wrote=False,
        )
    if "PAGE" not in xml or "instrText" not in xml:
        return refuse(
            "footer",
            reason,
            next="Ask me to rebuild the Word file with page numbers in the footer.",
            wrote=False,
        )
    return None


def _footer_has_page(document: DocumentType) -> bool:
    xml = document.sections[0].footer._element.xml
    return "PAGE" in xml and "instrText" in xml


def cover_lines(essay_id: str, pack: dict[str, Any], report: dict[str, Any]) -> list[str]:
    """One cover for stages 6, 7, 9, and the stage 10 final. All of them call write_docx."""

    record = assignment_requirements(essay_id)
    lock = record.get("lock")
    if isinstance(lock, str) and lock not in {"thesis", "purpose_and_scope"}:
        essay = False
    else:
        essay = True
    rows = cover_field_rows(essay_id, pack, report, essay=essay)
    lines = cover_lines_from_field_rows(essay_id, pack, rows)
    sections = report.get("sections")
    if not _first_essay_paragraph(sections):
        sections = pack.get("sections")
    return _cover_without_opening(lines, sections)


def word_manifest(
    essay_id: str,
    pack: dict[str, Any],
    *,
    product_log: bool = True,
    hydration: WordHydration | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Shared cover and Reference List door for stages 6, 7, 9, and 10.

    A body-only pack picks up gathered sources here, then the same house cover
    lines every stage Word file prints. Stages do not keep a second pack builder.
    Submitted sentences stay as written: no section is lifted from the brief,
    a short body is not stretched from gathered files, and a cited stretch is
    not shortened.

    When the student supplied an outline or base prose, its headings and order
    stay, and any section the outline does not name is reported.
    """
    with word_hydration(essay_id, hydration=hydration) as active_hydration:
        prepared = pack_with_registration(essay_id, word_pack(essay_id, pack))
        pinned = apply_outline_primary(essay_id, prepared)
        prepared = pinned["pack"]
        report = inspect_pack(essay_id, prepared, hydration=active_hydration)
        kept_sources, kept_sections = withhold_body_cites(
            essay_id,
            list(report.get("sources") or []),
            list(report.get("sections") or []),
        )
        report = dict(report)
        report["sources"] = kept_sources
        report["sections"] = kept_sections
        stamped = dict(report)
        reference_lines = resolve_sequence_references(
            list(report.get("sources") or []),
            prepared,
            essay_id=essay_id,
            opened_citation_fn=lambda src, eid: apply_opened_citation_cached(
                src, eid, hydration=active_hydration
            ),
        )
    stamped["references"] = reference_lines
    if resolve_sequence_references(
        [],
        prepared,
        essay_id=essay_id,
        drop_withheld=False,
        include_saved_sources=False,
    ):
        prepared = dict(prepared)
        if reference_lines:
            prepared["references_markdown"] = "\n".join(reference_lines)
        else:
            prepared.pop("references_markdown", None)
    stamped["cover"] = cover_lines(essay_id, prepared, report)
    if pinned.get("applied") is True:
        outline: dict[str, Any] = {}
        raw_outline = pinned.get("outline")
        if isinstance(raw_outline, dict):
            outline = raw_outline
        stamped["student_outline"] = {
            "headings": list(outline.get("headings") or []),
            "used": list(pinned.get("used") or []),
            "off_outline": list(pinned.get("off_outline") or []),
            "sources": list(outline.get("files") or []),
            "invented_lift": False,
            "untrusted": True,
            "untrusted_notice": str(outline.get("untrusted_notice") or UNTRUSTED_FENCE),
        }
    log_word_manifest(
        essay_id,
        prepared,
        stamped,
        product_log=product_log,
    )
    return prepared, stamped


def _planned(essay_id: str) -> str:
    number = sequence_number(essay_id)
    module = module_code(essay_id)
    if number is None:
        return ""
    return f"Essay-writer/{module}/versions/{number}/output/{essay_id}.docx"


def _validation_stamp(record: object) -> dict[str, object] | None:
    if not isinstance(record, dict):
        return None
    return {
        "ok": bool(record.get("ok")),
        "files": record.get("files") or {},
        "confirmed_at": record.get("confirmed_at"),
    }


def _first_essay_paragraph(sections: object) -> str:
    """The paragraph the essay body starts with.

    A short section heading is not that paragraph. A heading longer than
    the Word title limit is the opening paragraph itself.
    """
    if not isinstance(sections, list):
        return ""
    for section in sections:
        if not isinstance(section, dict):
            continue
        heading = flat_title(section.get("heading"))
        if is_reference_heading(heading):
            continue
        if len(heading) > WORD_TITLE_LIMIT:
            return heading
        body = section.get("body")
        if not isinstance(body, str):
            continue
        for line in body.splitlines():
            flat = flat_title(line)
            if flat:
                return flat
    return ""


def _cover_without_opening(lines: list[str], sections: object) -> list[str]:
    """Leave the essay's first paragraph out of the cover.

    That paragraph stays in the essay, once. A short cover line that is not
    the same paragraph stays. Stages 6, 7, 9, and the stage 10 final share this.
    """
    opening = _first_essay_paragraph(sections)
    if not opening:
        return list(lines)
    kept: list[str] = []
    dropped = False
    for line in lines:
        if not dropped and flat_title(line) == opening:
            dropped = True
            continue
        kept.append(line)
    return kept


def _title_and_opening(path: Path) -> tuple[str, str]:
    """Document title and first paragraph already stored on a Word file."""
    if not path.is_file():
        return "", ""
    try:
        document = open_docx_safe(path)
    except DOCX_OPEN_ERRORS:
        return "", ""
    raw = document.core_properties.title
    stored = raw if isinstance(raw, str) else ""
    opening = ""
    for para in document.paragraphs:
        flat = flat_title(para.text)
        if flat:
            opening = flat
            break
    return stored, opening


def _section_opening(sections: object) -> str:
    """First essay paragraph. A section heading is not that paragraph."""
    return _first_essay_paragraph(sections)


def _word_document_title(
    essay_id: str,
    pack: dict[str, Any],
    report: dict[str, Any],
    path: Path,
) -> str:
    """Title for a student Word file. Never the opening paragraph.

    Order: the short title already stored on the first-draft Word file, then
    the assessment id, then the file name without .docx. A pack or report
    title is a cover line, not this property.
    """
    raw_stored, file_opening = _title_and_opening(
        work_dir(essay_id) / "output" / f"{essay_id}.docx"
    )
    stored = cover_stored_title(raw_stored)
    if len(stored) > WORD_TITLE_LIMIT:
        stored = ""
    section_opening = _section_opening(report.get("sections")) or _section_opening(
        pack.get("sections")
    )
    if len(flat_title(file_opening)) > WORD_TITLE_LIMIT:
        opening = file_opening
    else:
        opening = section_opening
    if stored and flat_title(stored) == flat_title(opening):
        stored = ""
    stem = ""
    if path.suffix.lower() == ".docx" and not path.name.startswith("."):
        stem = path.stem
    return document_title(
        stored,
        str(essay_id),
        stem,
        opening=opening,
        fallback=str(essay_id) or stem,
    )


def write_docx(
    essay_id: str,
    pack: dict[str, Any],
    report: dict[str, Any],
    path,
    *,
    product_log: bool = True,
) -> None:
    """Delegate sequence Word export through the unified render_word document builder."""
    pack = pack_with_registration(essay_id, pack)
    allowed, _digests = research_index(load_state(essay_id))
    completed = complete_citation_sources(list(report["sources"]), allowed)
    prepared_sections = without_surname_stub_lists(list(report["sections"]), completed)
    printed_sources, printed_sections = withhold_body_cites(essay_id, completed, prepared_sections)
    destination = Path(path)
    refuse_repo_write(destination)

    layout = dict(layout_for(essay_id))
    layout["justify"] = body_is_justified(essay_id)
    stored_cover = report.get("cover")
    lines = stored_cover if isinstance(stored_cover, list) else cover_lines(essay_id, pack, report)
    lines = _cover_without_opening(lines, printed_sections)

    figures = _visual_entries(report.get("figures"))
    tables = _visual_entries(report.get("tables"))
    draft_record = record_from_pack({**pack, "sections": printed_sections})
    if figures:
        draft_record["figures"] = figures
    if tables:
        draft_record["tables"] = tables

    has_marker_text = any(
        "@S" in str(sec.get("heading") or "") or "@S" in str(sec.get("body") or "")
        for sec in printed_sections
        if isinstance(sec, Mapping)
    ) or any(
        "@S" in chunk
        for vis in (*figures, *tables)
        for chunk in (
            str(vis.get("label") or ""),
            *(vis.get("headers") or ()),
            *(cell for row in (vis.get("rows") or ()) for cell in row),
        )
    )
    if has_marker_text and list_written(essay_id):
        render_sources = _resolve_word_render_sources(
            essay_id,
            {"sources": printed_sources},
            written=True,
        )
    else:
        render_sources = [
            apply_opened_citation_cached(dict(source), essay_id)
            for source in printed_sources
            if isinstance(source, dict)
        ]

    has_markdown = bool(
        resolve_sequence_references(
            [],
            pack,
            essay_id=essay_id,
            drop_withheld=False,
            include_saved_sources=False,
        )
    )
    markdown_lines = (
        resolve_sequence_references(
            printed_sources,
            pack,
            essay_id=essay_id,
            drop_withheld=True,
            include_saved_sources=False,
        )
        if has_markdown
        else []
    )
    requirements: dict[str, Any] = {
        "module_code": module_code(essay_id),
        "page_layout": layout,
        "cover_lines": lines,
        "document_title": _word_document_title(essay_id, pack, report, destination),
        "include_empty_references_heading": True,
    }
    if markdown_lines:
        requirements["references_markdown"] = markdown_lines
    else:
        fallback_refs = [
            styled.text
            for src in render_sources
            if src.get("omit_reference") is not True and (styled := format_reference(src)).text
        ]
        if fallback_refs:
            requirements["fallback_references"] = fallback_refs

    docx_bytes, _counted = _render_word_document(
        draft_record,
        render_sources,
        requirements,
        strict_body_markers=False,
    )
    destination.parent.mkdir(parents=True, exist_ok=True)
    replace_bytes(destination, docx_bytes)
    log_word_docx_written(essay_id, pack, report, lines, destination, product_log=product_log)


_RENDER_COUNT_SLOT: ContextVar[list[int] | None] = ContextVar("_RENDER_COUNT_SLOT", default=None)


@contextmanager
def _capture_render_word_count() -> Iterator[list[int]]:
    slot: list[int] = []
    token = _RENDER_COUNT_SLOT.set(slot)
    try:
        yield slot
    finally:
        _RENDER_COUNT_SLOT.reset(token)


def _cover_counted_words(docx_bytes: bytes) -> int:
    """Read the Word count cover line written by render_word (or a saved Counted words line)."""
    try:
        document = open_docx_safe(docx_bytes)
    except DOCX_OPEN_ERRORS:
        return 0
    for para in document.paragraphs:
        text = para.text.strip()
        if text.startswith(("Word count:", "Counted words:")):
            tail = text.split(":", 1)[1].strip()
            if tail.isdigit():
                return int(tail)
    return 0


def write_first_draft_word(essay_id: str) -> dict[str, object]:
    """Write the first-draft Word file and draft record from the intact saved draft.

    A later rewrite is not read. A missing, broken, or short draft writes nothing.
    An existing file is left as it is.
    """

    text = intact_saved_first_draft(essay_id)
    target = work_dir(essay_id) / "output" / f"{essay_id}.docx"
    if text is None:
        return {"wrote": False, "path": "", "reason": "not-intact"}
    if target.is_file():
        return {"wrote": False, "path": relative(target), "reason": "already-saved"}
    draft = record_from_pack(None, text)
    sources = resolve_saved_sources(essay_id, None)
    requirements = _enrich_word_requirements(essay_id, assignment_requirements(essay_id))
    try:
        with _capture_render_word_count() as counted_slot:
            docx_bytes = save_draft_word_pair(essay_id, draft, sources, requirements)
    except ValueError as exc:
        reason = str(exc).strip() or "invalid-draft"
        return {"wrote": False, "path": "", "reason": reason}
    except EmptyFooter:
        return {
            "wrote": False,
            "path": "",
            "reason": "The page number is missing. An empty footer is refused.",
        }
    counted = counted_slot[-1] if counted_slot else _cover_counted_words(docx_bytes)
    return {
        "wrote": True,
        "path": relative(target),
        "counted_words": counted,
    }


def _gate_failure_body(
    body: dict[str, Any], gate_report: dict[str, Any], failed: list[dict[str, Any]]
) -> dict[str, Any]:
    """Attach the mechanical gate failure fields to a Word render reply."""
    body["ok"] = False
    body["refused"] = "gates"
    body["failed_gates"] = failed
    prefix = "Mechanical gates 1–11 did not pass. Word was not written."
    if failed:
        detail = "; ".join(
            f"gate {item['number']} ({item['name']}): {item['reason']}" for item in failed[:4]
        )
        body["reason"] = say(f"{prefix} {detail}")
    else:
        body["reason"] = say(prefix)
    return body


def _reviewer_holds_word(
    essay_id: str,
    stage: str | None,
    planned: str,
    identity: str,
    draft_record: Mapping[str, Any] | None = None,
) -> dict[str, object] | None:
    """The reviewer refusal for stages 6 and 7, or nothing when the write may continue."""
    if stage in {"6", "7"}:
        from essay_writer.tool_reply import attach_eqr_first_run_speech

        verdict = eqr_verdict(essay_id, "6")
        if verdict != "PASS":
            return attach_eqr_first_run_speech(
                refuse(
                    "eqr",
                    f"The first Word file is waiting on the reviewer. {PERSON_BLOCK}",
                    next="Complete the independent review first, then ask for the Word file again.",
                    writer_clears_left=writer_clears_left(),
                    path=planned,
                    pack_digest=identity,
                    stage=stage,
                    eqr=verdict or "missing",
                )
            )
        if stage == "6":
            record = eqr_record(essay_id, "6") or {}
            if (
                record.get("word_opened") is True
                and (work_dir(essay_id) / "output" / f"{essay_id}.docx").is_file()
            ):
                return refuse(
                    "eqr",
                    "This Word file already passed independent review. "
                    "Use stage 7 after edits or ask the reviewer to review the updated draft.",
                    path=planned,
                    pack_digest=identity,
                    stage=stage,
                    eqr=verdict,
                    next="Run the independent review on the updated draft, or use stage 7 after edits.",
                )
            if record.get("word_opened") is not True and draft_record is not None:
                draft_text = record.get("draft_text")
                if isinstance(draft_text, str) and draft_text.strip():
                    draft_words = set(gate_content_words(draft_text))
                    prose = " ".join(
                        str(p)
                        for sec in (draft_record.get("sections") or ())
                        if isinstance(sec, Mapping)
                        for p in (sec.get("paragraphs") or ())
                    )
                    pack_words = set(gate_content_words(prose))
                    if draft_words and (
                        not (draft_words & pack_words)
                        or (
                            len(draft_words) >= 30
                            and len(draft_words & pack_words) / len(draft_words) < 0.35
                        )
                    ):
                        return refuse(
                            "eqr",
                            "This draft does not match the Stage 6 reviewed draft. "
                            "Ask the reviewer to review the updated draft.",
                            path=planned,
                            pack_digest=identity,
                            stage=stage,
                            eqr=verdict,
                            next="Run the independent review on the updated draft.",
                        )
    return None


def _visual_entries(items: object) -> list[dict[str, Any]]:
    """Copy validated figure or table entries as label/source_line dicts plus optional table grid."""
    if not _is_seq(items):
        return []
    entries: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, Mapping):
            continue
        label = item.get("label")
        if not isinstance(label, str) or not label.strip():
            continue
        entry: dict[str, Any] = {"label": label.strip()}
        source_line = item.get("source_line")
        if isinstance(source_line, str) and source_line.strip():
            entry["source_line"] = source_line.strip()
        if item.get("headers") is not None or item.get("rows") is not None:
            headers, rows = _validate_table_grid(
                item.get("headers"), item.get("rows"), strict=False
            )
            if headers is not None:
                entry["headers"] = headers
            if rows is not None:
                entry["rows"] = rows
        entries.append(entry)
    return entries


_HARD_WORD_BLOCKERS = frozenset(
    {
        "not-in-sources",
        "cross-essay",
        "word-only",
        "measurement",
        "title-page",
        "named-parts",
        "brief-mapping",
        CRITICAL_REVIEW,
    }
)


@dataclass(frozen=True)
class _WordPreflight:
    written: bool
    raw_draft: dict[str, Any]
    pack: dict[str, Any]
    report: dict[str, Any]
    hydration: WordHydration


@dataclass(frozen=True)
class _WordConfirmReady:
    digest: object


def _load_latest_validated_draft(
    essay_id: str,
) -> tuple[dict[str, Any] | None, dict[str, object] | None]:
    """Load the latest saved passing validated draft pack from disk (never unvalidated files)."""
    state = load_state(essay_id)
    validations = state.get("validations")
    planned = _planned(essay_id)
    if not isinstance(validations, dict) or not validations:
        return None, refuse(
            "validate",
            "Validate this draft, show it, then save, before Word preview.",
            path=planned,
            next="Validate this draft, show it, and save it, then ask me to preview the Word file again.",
        )
    best_key: tuple[str, int, int] | None = None
    best_digest = ""
    best_item: dict[str, Any] | None = None
    best_record: Mapping[str, Any] | None = None
    for idx, (key, item) in enumerate(validations.items()):
        if not isinstance(item, dict):
            continue
        raw_digest = item.get("pack_digest")
        val_digest = (
            raw_digest
            if isinstance(raw_digest, str) and raw_digest.strip()
            else (key if isinstance(key, str) else "")
        )
        if not val_digest:
            continue
        record = load_draft_by_digest(essay_id, VALIDATE_TOOL, val_digest)
        raw_ns = record.get("written_ns") if isinstance(record, dict) else None
        written_ns = raw_ns if isinstance(raw_ns, int) else 0
        confirmed_at = item.get("confirmed_at")
        stamp = confirmed_at if isinstance(confirmed_at, str) else ""
        order = (stamp, written_ns, idx)
        if best_key is None or order >= best_key:
            best_key = order
            best_digest = val_digest
            best_item = item
            best_record = record
    if best_item is None or not best_digest:
        return None, refuse(
            "validate",
            "Validate this draft, show it, then save, before Word preview.",
            path=planned,
            next="Validate this draft, show it, and save it, then ask me to preview the Word file again.",
        )
    if best_item.get("ok") is not True:
        return None, refuse(
            "validate",
            "The latest saved validation did not pass. Word was not written.",
            blockers=best_item.get("blockers") or [],
            path=planned,
            pack_digest=best_digest,
            next="Fix the blockers, validate and save again, then ask me to preview the Word file again.",
        )
    if isinstance(best_record, Mapping):
        payload = best_record.get("payload")
        pack = payload.get("pack") if isinstance(payload, Mapping) else None
        if isinstance(pack, dict) and pack_identity(essay_id, pack) == best_digest:
            return copy.deepcopy(pack), None
    saved_pack = state.get("saved_pack")
    if isinstance(saved_pack, dict) and pack_identity(essay_id, saved_pack) == best_digest:
        return copy.deepcopy(saved_pack), None
    candidate = load_draft_json(essay_id)
    if isinstance(candidate, dict):
        if pack_identity(essay_id, candidate) == best_digest:
            return copy.deepcopy(candidate), None
        normalized = pack_with_registration(essay_id, word_pack(essay_id, candidate))
        if pack_identity(essay_id, normalized) == best_digest:
            return copy.deepcopy(candidate), None
    return None, refuse(
        "validate",
        "No saved validated draft matching the latest validation was found on disk.",
        path=planned,
        pack_digest=best_digest,
        next="Send the draft, or ask me to validate and save it again.",
    )


def _load_pending_word_preview(
    essay_id: str,
    *,
    stage: str | None,
    preview_fingerprint: str | None,
) -> tuple[dict[str, Any] | None, dict[str, object] | None]:
    """Load the pending render-word preview pack from disk, verifying fingerprint and stage."""
    planned = _planned(essay_id)
    if preview_fingerprint is not None:
        fp = preview_fingerprint.strip() if isinstance(preview_fingerprint, str) else ""
        record = load_draft_by_digest(essay_id, TOOL, fp) if fp else None
    else:
        record = latest_draft(essay_id, TOOL, stage=stage, include_consumed=True)
    if record is None or record.get("consumed") is True:
        return None, refuse(
            "preview",
            NO_MATCHING_DRAFT,
            step=SAVE,
            wrote=False,
            path=planned,
            next="Ask me to preview the Word file again, then save.",
        )
    payload = record.get("payload")
    if not isinstance(payload, dict) or payload.get("essay_id") not in (None, essay_id):
        return None, refuse(
            "preview",
            NO_MATCHING_DRAFT,
            step=SAVE,
            wrote=False,
            path=planned,
            next="Ask me to preview the Word file again, then save.",
        )
    if stage is not None and payload.get("stage") != stage:
        return None, refuse(
            "preview",
            NO_MATCHING_DRAFT,
            step=SAVE,
            wrote=False,
            path=planned,
            next="Ask me to preview the Word file again, then save.",
        )
    pack = payload.get("pack")
    if not isinstance(pack, dict):
        return None, refuse(
            "preview",
            NO_MATCHING_DRAFT,
            step=SAVE,
            wrote=False,
            path=planned,
            next="Ask me to preview the Word file again, then save.",
        )
    return copy.deepcopy(pack), None


def _lookup_validation(
    essay_id: str,
    state: Mapping[str, Any],
    raw_draft: Mapping[str, Any],
    prepared_pack: dict[str, Any],
) -> tuple[str, object]:
    """Find the saved validation matching the prepared or original validated draft."""
    validations = state.get("validations")
    identity = pack_identity(essay_id, prepared_pack)
    if not isinstance(validations, Mapping):
        return identity, None
    found = validations.get(identity)
    if found is not None:
        return identity, found
    raw_id = pack_identity(essay_id, dict(raw_draft))
    raw_found = validations.get(raw_id)
    if raw_found is not None:
        return raw_id, raw_found
    for key, item in validations.items():
        if not isinstance(item, Mapping) or item.get("ok") is not True:
            continue
        raw_digest = item.get("pack_digest")
        val_id = (
            raw_digest
            if isinstance(raw_digest, str) and raw_digest.strip()
            else (key if isinstance(key, str) else "")
        )
        if not val_id:
            continue
        rec = load_draft_by_digest(essay_id, VALIDATE_TOOL, val_id)
        if not isinstance(rec, Mapping):
            continue
        payload = rec.get("payload")
        saved_pack = payload.get("pack") if isinstance(payload, Mapping) else None
        if not isinstance(saved_pack, dict):
            continue
        normalized = apply_outline_primary(
            essay_id, pack_with_registration(essay_id, word_pack(essay_id, saved_pack))
        )["pack"]
        if pack_identity(essay_id, normalized) == identity:
            return val_id, item
    return identity, None


def _preflight_word_render(
    essay_id: str,
    draft: object,
    step: str | None,
    stage: str | None,
    *,
    preview_fingerprint: str | None = None,
    use_saved_draft: bool = False,
) -> _WordPreflight | dict[str, object]:
    """Run phase, path, marker, manifest, contract, draft-gate, and stage checks."""
    id_error = sequence_write_error(essay_id)
    if id_error:
        return refuse(
            "essay-id",
            id_error,
            next="Choose an existing essay ID, then ask for the Word file again.",
        )
    phase = phase_refusal(step)
    if phase:
        return phase
    blocked = guard_write_door(work_dir(essay_id))
    if blocked:
        return blocked
    if draft is None or use_saved_draft:
        if stage not in {"6", "7"}:
            return refuse(
                "stage",
                "Word stage is 6 for the first Word file or 7 after the questions and edits.",
                next="Send stage 6 or stage 7.",
            )
        if step == PREVIEW:
            loaded_draft, refusal = _load_latest_validated_draft(essay_id)
        else:
            loaded_draft, refusal = _load_pending_word_preview(
                essay_id,
                stage=stage,
                preview_fingerprint=preview_fingerprint,
            )
        if refusal is not None:
            return refusal
        draft = loaded_draft
    if not isinstance(draft, dict):
        return refuse(
            "draft",
            "The draft was not sent in a form I can read.",
            next="Send the draft again.",
        )
    if draft.get("format", "docx") != "docx":
        return refuse(
            "word-only",
            "Word .docx is the only output. PDF is refused.",
            wrote=False,
            next="Send a Word .docx file.",
        )
    written = list_written(essay_id)
    listed_entries = load_citation_list(essay_id)["entries"] if written else []
    saved_sources = writer_sources_lines(essay_id) if written else []
    marker_issue = check_writer(
        draft,
        listed_entries,
        require_known_ids=written,
        forbid_author_year=written,
    )
    if marker_issue is not None:
        extra: dict[str, Any] = {
            "wrote": False,
            "stored": False,
            "found": list(marker_issue.found),
        }
        if saved_sources:
            extra["saved_sources"] = saved_sources
        return refuse(
            marker_issue.code,
            marker_issue.reason,
            next=marker_issue_next(marker_issue.code, action="ask for the Word file again"),
            **extra,
        )
    hydration = WordHydration(written=written)
    pack, report = word_manifest(essay_id, draft, hydration=hydration)
    blocked_contract = word_contract_refusal(essay_id, pack, report)
    if blocked_contract:
        blocked_contract["path"] = _planned(essay_id)
        return blocked_contract
    blocked_gate = accept_draft(essay_id, pack_assignment_text(pack))
    if blocked_gate:
        return blocked_gate
    if stage not in {"6", "7"}:
        return refuse(
            "stage",
            "Word stage is 6 for the first Word file or 7 after the questions and edits.",
            next="Send stage 6 or stage 7.",
        )
    if stage == "7" and not stage7_edited(essay_id):
        return refuse(
            "stage",
            "Ask, then edit from the answers, before this Word save.",
            next=(
                "Answer the stage 7 questions and edit the draft first, "
                "then ask for the Word file again."
            ),
        )
    return _WordPreflight(
        written=written,
        raw_draft=draft,
        pack=pack,
        report=report,
        hydration=hydration,
    )


def _build_word_render_body(
    essay_id: str,
    pack: dict[str, Any],
    report: dict[str, Any],
    step: str | None,
    stage: str | None,
    identity: str,
    validation: object,
    planned: str,
    hard: list[dict[str, Any]],
    cover: list[str],
) -> dict[str, Any]:
    """Assemble the baseline Word render reply before gate evaluation and write."""
    body: dict[str, Any] = {
        "ok": not hard,
        "essay_id": essay_id,
        "step": step,
        "wrote": False,
        "stored": False,
        "format": "docx",
        "path": planned,
        "pack_digest": identity,
        "passed": report["passed"],
        "blockers": report["blockers"],
        "notes": report["notes"],
        "cover": cover,
        "headings": [section["heading"] for section in report["sections"]],
        "references": report["references"],
        "figures": report["figures"],
        "tables": report["tables"],
        "word_count": report["word_count"],
        "section_budgets": report.get("section_budgets") or [],
        "brief_contradictions": report.get("brief_contradictions") or [],
        "safe_default": report.get("safe_default"),
        "simulation_events": report.get("simulation_events") or {"noticed": False},
        "validation_confirmed": bool(isinstance(validation, dict) and validation.get("ok")),
        "student_fields": student_fields_label(essay_id, pack),
        "referencing": STYLE_ID,
        "genre": report.get("genre"),
        "same_arguments_required": True,
    }
    if stage is not None:
        body["stage"] = stage
    return body


def _evaluate_word_gates(
    essay_id: str,
    stage: str | None,
    validated_pack: dict[str, Any],
    body: dict[str, Any],
    *,
    hydration: WordHydration | None = None,
) -> tuple[dict[str, Any] | None, dict[str, object] | None]:
    """Run mechanical gates and plagiarism checks for stages 6 and 7."""
    if stage not in {"6", "7"}:
        return None, None

    with word_hydration(essay_id, hydration=hydration):
        gate_report = gates.evaluate_gates(essay_id, validated_pack)
    body["gates"] = {"passed": gate_report["passed"], "gates": gate_report["gates"]}
    body["plagiarism"] = gate_report["plagiarism"]
    flagged = gate_report.get("questionable_citations")
    if isinstance(flagged, list) and flagged:
        body["questionable_citations"] = flagged
    body["eqr"] = eqr_verdict(essay_id, "6") or "missing"
    if not gate_report["plagiarism"]["passed"]:
        body["ok"] = False
        code = gate_report["plagiarism"].get("code")
        body["refused"] = code if isinstance(code, str) and code.strip() else "unquoted-exact"
        reason = gate_report["plagiarism"]["reason"]
        body["reason"] = say(reason) if isinstance(reason, str) else reason
        return gate_report, body
    if stage == "6" and not gate_report["passed"]:
        return gate_report, _gate_failure_body(
            body, gate_report, gates.failed_gate_summaries(gate_report)
        )
    return gate_report, None


def _handle_word_preview(
    essay_id: str,
    pack: dict[str, Any],
    stage: str | None,
    payload: dict[str, Any],
    fingerprint: dict[str, Any],
    body: dict[str, Any],
) -> dict[str, object]:
    """Save the preview draft card and attach the next-step reply without writing .docx."""
    body["ok"] = True
    draft_digest = save_draft(essay_id, TOOL, payload, fingerprint)
    body["digest"] = draft_digest
    body["previewFingerprint"] = draft_digest
    if stage in {"6", "7"} and body.get("eqr") != "PASS":
        from essay_writer.tool_reply import attach_eqr_first_run_speech

        body["writer_clears_left"] = writer_clears_left()
        body["next"] = say(f"The first Word file is not written yet. {PERSON_BLOCK}")
        attach_eqr_first_run_speech(body)
    else:
        body["next"] = say("No file has been written yet. Say yes to keep this step.")
    if stage is None:
        return quiet_word_step(body, pack)
    return body


def _confirm_word_save(
    essay_id: str,
    stage: str | None,
    payload: dict[str, Any],
    fingerprint: dict[str, Any],
    report: dict[str, Any],
    validation: object,
    identity: str,
    planned: str,
    gate_report: dict[str, Any] | None,
    body: dict[str, Any],
) -> _WordConfirmReady | dict[str, object]:
    """Verify confirm readiness, prior validation, file freshness, and stage-7 gates."""
    ready = confirm_ready(essay_id, TOOL, payload, fingerprint)
    if ready.get("ok") is False:
        ready["step"] = SAVE
        ready["wrote"] = False
        ready["path"] = planned
        return ready
    if not report["passed"]:
        return refuse(
            "validate",
            "This draft did not pass validation. Word was not written.",
            blockers=report["blockers"],
            path=planned,
            pack_digest=identity,
            next="Fix the draft, then ask me to write the Word file again.",
        )
    if not isinstance(validation, dict) or not validation.get("ok"):
        return refuse(
            "validate",
            "Validate this draft, show it, then save, before Word save. "
            "A changed draft needs both steps again.",
            next="Validate and save the draft first, then ask for the Word file again.",
            path=planned,
            pack_digest=identity,
        )
    if (validation.get("files") or {}) != report["files"]:
        return refuse(
            "preview",
            "Gathered files changed after validation. Fresh validate preview required.",
            path=planned,
            pack_digest=identity,
            next="Ask me to validate again, then save.",
        )
    if stage == "7" and gate_report is not None and not gate_report["passed"]:
        return _gate_failure_body(body, gate_report, gates.failed_gate_summaries(gate_report))
    return _WordConfirmReady(digest=ready["digest"])


def _resolve_word_render_sources(
    essay_id: str,
    report: Mapping[str, Any],
    *,
    written: bool,
    hydration: WordHydration | None = None,
) -> list[dict[str, Any]]:
    """Resolve saved or report sources and mark withheld references as omitted."""
    if written:
        base_sources = resolve_saved_sources(essay_id, None, hydration=hydration)
    else:
        raw_sources = [
            dict(item) for item in (report.get("sources") or ()) if isinstance(item, Mapping)
        ]
        base_sources = resolve_saved_sources(essay_id, raw_sources, hydration=hydration)
    sources_arg: list[object] = list(base_sources)
    kept_for_refs, _ = withhold_body_cites(essay_id, sources_arg, [])
    kept_ids = {id(item) for item in kept_for_refs}
    return [
        {**source, "omit_reference": True} if id(source) not in kept_ids else dict(source)
        for source in base_sources
    ]


def _enrich_word_requirements(
    essay_id: str,
    requirements: Mapping[str, Any],
    *,
    pack: Mapping[str, Any] | None = None,
    report: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Attach cover fields, stored registration, brief assignment title, and layout to requirements."""
    enriched = dict(requirements)
    tp_spec = enriched.get("title_page")
    tp_fields = set(tp_spec.get("fields") or ()) if isinstance(tp_spec, Mapping) else set()
    tp_labels = (
        {str(lbl).casefold() for lbl in (tp_spec.get("labels") or ())}
        if isinstance(tp_spec, Mapping)
        else set()
    )
    tp_prog = isinstance(tp_spec, Mapping) and (
        tp_spec.get("programme") is True or "programme" in tp_labels
    )
    tp_wants_module_title = isinstance(tp_spec, Mapping) and (
        "module_title" in tp_fields or "module title" in tp_labels
    )
    resolved_cover = resolve_cover_spec(
        essay_id,
        dict(pack) if isinstance(pack, Mapping) else {},
        dict(report) if isinstance(report, Mapping) else {},
    )
    if tp_wants_module_title:
        mod_title = _clean_text(resolved_cover.module_title)
        if mod_title:
            enriched["module_title"] = mod_title
    else:
        enriched.pop("module_title", None)
    if tp_prog and not _clean_text(enriched.get("programme")):
        prog = _clean_text(resolved_cover.programme)
        if prog:
            enriched["programme"] = prog
    if not _clean_text(enriched.get("assignment_title")):
        assign_title = _clean_text(resolved_cover.assignment_title)
        if assign_title:
            enriched["assignment_title"] = assign_title
    reg = _clean_text(enriched.get("registration_number"))
    if not reg and isinstance(pack, Mapping):
        reg = _clean_text(pack.get("registration_number")) or _clean_text(
            pack.get("student_number")
        )
    if not reg:
        reg = _clean_text(sequence_registration(essay_id))
    if reg and isinstance(tp_spec, Mapping) and tp_spec.get("registration"):
        enriched["registration_number"] = reg
    if (
        isinstance(pack, Mapping)
        and tp_labels
        and isinstance(pack.get("title_page_fields"), Mapping)
    ):
        supplied_fields = {
            str(k).strip(): str(v).strip()
            for k, v in pack["title_page_fields"].items()
            if isinstance(k, str)
            and isinstance(v, str)
            and k.strip().casefold() in tp_labels
            and v.strip()
        }
        if supplied_fields:
            enriched["title_page_fields"] = supplied_fields
    merged_layout = dict(layout_for(essay_id))
    raw_req_layout = enriched.get("page_layout")
    if isinstance(raw_req_layout, Mapping):
        merged_layout.update(raw_req_layout)
    if "justify" not in merged_layout:
        merged_layout["justify"] = body_is_justified(essay_id)
    enriched["page_layout"] = merged_layout
    raw_refs_md = pack.get("references_markdown") if isinstance(pack, Mapping) else None
    if raw_refs_md:
        enriched["references_markdown"] = raw_refs_md
    elif isinstance(report, Mapping):
        raw_report_refs = report.get("references")
        if isinstance(raw_report_refs, list) and any(
            isinstance(line, str) and line.strip() for line in raw_report_refs
        ):
            enriched["fallback_references"] = [
                line.strip() for line in raw_report_refs if isinstance(line, str) and line.strip()
            ]
    return enriched


def _write_word_pair(
    essay_id: str,
    draft_record: dict[str, Any],
    report: Mapping[str, Any],
    planned: str,
    *,
    written: bool,
    pack: Mapping[str, Any] | None = None,
    hydration: WordHydration | None = None,
) -> dict[str, object] | None:
    """Attach visuals/layout, resolve sources, and write the draft.json + .docx pair."""
    try:
        figures = _visual_entries(report.get("figures"))
        if figures:
            draft_record["figures"] = figures
        tables = _visual_entries(report.get("tables"))
        if tables:
            draft_record["tables"] = tables
        render_sources = _resolve_word_render_sources(
            essay_id,
            report,
            written=written,
            hydration=hydration,
        )
        requirements = _enrich_word_requirements(
            essay_id,
            assignment_requirements(essay_id),
            pack=pack,
            report=report,
        )
        save_draft_word_pair(essay_id, draft_record, render_sources, requirements)
    except ValueError as exc:
        reason = str(exc).strip() or "The draft record could not be rendered."
        return refuse(
            "render-word",
            reason,
            next="Fix the draft issue noted above, then ask me to build the Word file again.",
            path=planned,
            wrote=False,
            stored=False,
        )
    except EmptyFooter:
        return refuse(
            "footer",
            "The page number is missing. An empty footer is refused.",
            path=planned,
            wrote=False,
            stored=False,
            next="Add the page number, then save the Word file again.",
        )
    return None


def _sync_manuscript_to_sequence_db(
    essay_id: str,
    pack: Mapping[str, Any],
    *,
    summary: str,
) -> None:
    """Non-breaking dual-write of ManuscriptIR into sequence.db for real sequences."""
    if not isinstance(essay_id, str) or sequence_number(essay_id) is None:
        return
    try:
        folder = work_dir(essay_id)
    except ValueError:
        return
    if not folder.is_dir() or repo_save_refused(folder):
        return
    raw_sections = pack.get("sections")
    if not isinstance(raw_sections, Sequence) or isinstance(raw_sections, (str, bytes)):
        return
    normalized_sections: list[dict[str, Any]] = []
    for sec in raw_sections:
        if not isinstance(sec, Mapping):
            continue
        if isinstance(sec.get("body"), str):
            normalized_sections.append(dict(sec))
        elif isinstance(sec.get("paragraphs"), Sequence) and not isinstance(
            sec.get("paragraphs"), (str, bytes)
        ):
            body_text = "\n\n".join(
                p.strip() for p in sec["paragraphs"] if isinstance(p, str) and p.strip()
            )
            normalized_sections.append({**dict(sec), "body": body_text})
        else:
            normalized_sections.append(dict(sec))
    normalized_pack = {**dict(pack), "sections": normalized_sections}
    try:
        manuscript = pack_to_manuscript(essay_id, normalized_pack)
        store = SequenceStore(essay_id)
        if store.exists():
            latest = store.load_latest_manuscript()
            if (
                latest is not None
                and latest.title == manuscript.title
                and latest.sections == manuscript.sections
                and latest.rejected_source_ids == manuscript.rejected_source_ids
                and latest.seed_notes == manuscript.seed_notes
            ):
                return
        store.save_manuscript(
            manuscript,
            actor="assistant",
            summary=summary,
        )
    except (ValueError, TypeError, OSError, RepoSaveRefused, RuntimeError):
        return


def _finalize_word_save(
    essay_id: str,
    pack: dict[str, Any],
    report: dict[str, Any],
    stage: str | None,
    identity: str,
    target: Path,
    digest: object,
    payload: dict[str, Any],
    body: dict[str, Any],
) -> dict[str, object]:
    """Update stage-7 draft notes, persist state, consume preview, and attach chat lines."""
    if stage == "7":
        rewrite_first_draft_md(essay_id, target)
        body["draft_note_rewritten"] = True
        body["file_work"] = "grok_build"
    with state_lock(essay_id):
        state = load_state(essay_id)
        state["word"][identity] = {
            "path": relative(target),
            "pack_digest": identity,
            "confirmed_at": now(),
            "files": report["files"],
        }
        state["saved_pack"] = pack
        save_state(essay_id, state)
    _sync_manuscript_to_sequence_db(
        essay_id,
        pack,
        summary=f"Confirmed Word save (stage {stage or 'direct'})",
    )
    body["ok"] = True
    body["wrote"] = True
    body["stored"] = True
    body["path"] = relative(target)
    body["digest"] = digest

    attach_word_chat(body, target)
    body["next"] = say(
        "Word is written. A later change goes through revise, then validation and Word again."
    )
    consume_draft(essay_id, TOOL, payload)
    if stage is None:
        body = quiet_word_step(body, pack)
    return body


@guard_damaged_records
def essay_pack_render_word(
    essay_id: str,
    draft: dict[str, Any] | None = None,
    step: str | None = None,
    stage: str | None = None,
    previewFingerprint: str | None = None,
    use_saved_draft: bool = False,
) -> dict[str, object]:
    preflight = _preflight_word_render(
        essay_id,
        draft,
        step,
        stage,
        preview_fingerprint=previewFingerprint,
        use_saved_draft=use_saved_draft,
    )
    if not isinstance(preflight, _WordPreflight):
        return preflight
    written, raw_draft, pack, report, hydration = (
        preflight.written,
        preflight.raw_draft,
        preflight.pack,
        preflight.report,
        preflight.hydration,
    )
    hard = [item for item in report["blockers"] if item["code"] in _HARD_WORD_BLOCKERS]
    state = load_state(essay_id)
    identity, validation = _lookup_validation(essay_id, state, raw_draft, pack)
    payload: dict[str, Any] = {"essay_id": essay_id, "pack": pack, "format": "docx"}
    if stage is not None:
        payload["stage"] = stage
    fingerprint = {
        "files": report["files"],
        "research": report["research"],
        "validation": _validation_stamp(validation),
    }
    planned = _planned(essay_id)
    cover = (
        report["cover"]
        if isinstance(report.get("cover"), list)
        else cover_lines(essay_id, pack, report)
    )
    body = _build_word_render_body(
        essay_id,
        pack,
        report,
        step,
        stage,
        identity,
        validation,
        planned,
        hard,
        cover,
    )
    if hard:
        body["refused"] = hard[0]["code"]
        reason = hard[0]["reason"]
        body["reason"] = say(reason) if isinstance(reason, str) else reason
        return body
    gate_sources = (
        resolve_saved_sources(essay_id, None, hydration=hydration)
        if written
        else list(report.get("sources") or ())
    )
    validated_pack: dict[str, Any] = {
        **pack,
        "title": report.get("title") or pack.get("title") or "",
        "sections": list(report["sections"]),
        "sources": gate_sources,
    }
    gate_report, gate_refusal = _evaluate_word_gates(
        essay_id,
        stage,
        validated_pack,
        body,
        hydration=hydration,
    )
    if gate_refusal is not None:
        return gate_refusal
    if step == PREVIEW:
        return _handle_word_preview(essay_id, pack, stage, payload, fingerprint, body)
    if previewFingerprint is not None:
        caller_fp = previewFingerprint.strip() if isinstance(previewFingerprint, str) else ""
        if caller_fp != digest(payload):
            return refuse(
                "preview",
                NO_MATCHING_DRAFT,
                step=SAVE,
                wrote=False,
                path=planned,
                next="Ask me to preview the Word file again, then save.",
            )
    confirmed = _confirm_word_save(
        essay_id,
        stage,
        payload,
        fingerprint,
        report,
        validation,
        identity,
        planned,
        gate_report,
        body,
    )
    if not isinstance(confirmed, _WordConfirmReady):
        return confirmed
    target = work_dir(essay_id) / "output" / f"{essay_id}.docx"
    draft_record = record_from_pack(validated_pack)
    held = _reviewer_holds_word(essay_id, stage, planned, identity, draft_record=draft_record)
    if held is not None:
        return held
    with state_lock(essay_id):
        write_refusal = _write_word_pair(
            essay_id,
            draft_record,
            report,
            planned,
            written=written,
            pack=pack,
            hydration=hydration,
        )
        if write_refusal is not None:
            return write_refusal
        return _finalize_word_save(
            essay_id, pack, report, stage, identity, target, confirmed.digest, payload, body
        )


def _clean_text(v: object) -> str:
    return str(v).strip() if isinstance(v, (int, str)) and not isinstance(v, bool) else ""


def _is_seq(v: object) -> TypeGuard[Sequence[Any]]:
    return isinstance(v, Sequence) and not isinstance(v, (str, bytes))


def _validate_table_grid(
    raw_headers: object,
    raw_rows: object,
    *,
    strict: bool = True,
) -> tuple[list[str] | None, list[list[str]] | None]:
    """Validate optional structured table headers and rows."""
    clean_headers, clean_rows, error = validate_table_grid(
        raw_headers, raw_rows, allow_sequence=True
    )
    if error is not None:
        if strict:
            raise ValueError(error)
        return None, None
    return clean_headers, clean_rows


def _style_table_header_row(row: Any) -> None:
    """Mark a table header row to repeat across pages and give it light neutral shading."""
    tr_pr = row._tr.get_or_add_trPr()
    if tr_pr.find(qn("w:tblHeader")) is None:
        tr_pr.append(OxmlElement("w:tblHeader"))
    for cell in row.cells:
        tc_pr = cell._tc.get_or_add_tcPr()
        if tc_pr.find(qn("w:shd")) is None:
            shd = OxmlElement("w:shd")
            shd.set(qn("w:val"), "clear")
            shd.set(qn("w:color"), "auto")
            shd.set(qn("w:fill"), "EDEDED")
            tc_pr.append(shd)


def _render_visual_table(
    document: DocumentType,
    headers: Sequence[str] | None,
    rows: Sequence[Sequence[str]] | None,
    body_pt: int,
    *,
    prepared: PreparedDraft | None = None,
    strict_markers: bool = True,
) -> None:
    """Render a styled python-docx table with optional bold header row and cell citation support."""
    cols = len(headers) if headers else (len(rows[0]) if rows else 0)
    total_rows = (1 if headers else 0) + (len(rows) if rows else 0)
    if cols <= 0 or total_rows <= 0:
        return
    table = document.add_table(rows=total_rows, cols=cols)
    if "Table Grid" in document.styles:
        table.style = "Table Grid"

    def _fill_row(doc_row: Any, values: Sequence[str], *, bold: bool) -> None:
        for col_idx, raw_value in enumerate(values[:cols]):
            cell = doc_row.cells[col_idx]
            para = cell.paragraphs[0]
            para.alignment = WD_ALIGN_PARAGRAPH.LEFT
            para.paragraph_format.line_spacing = 1.15
            cleaned = prose_for_surface(raw_value, "word")
            if not cleaned:
                continue
            if prepared is not None:
                _render_span_text(
                    para,
                    cleaned,
                    prepared,
                    body_pt,
                    bold=bold,
                    strict_markers=strict_markers,
                )
            else:
                font(para.add_run(cleaned), body_pt, bold=bold)

    row_offset = 0
    if headers:
        _style_table_header_row(table.rows[0])
        _fill_row(table.rows[0], headers, bold=True)
        row_offset = 1
    if rows:
        for idx, data_row in enumerate(rows):
            _fill_row(table.rows[row_offset + idx], data_row, bold=False)


def _validate_draft(draft: object) -> tuple[str, list[dict[str, Any]], list[dict[str, Any]]]:
    if not isinstance(draft, Mapping):
        raise ValueError("The draft record is not readable.")
    title, raw_sec = draft.get("title"), draft.get("sections")
    if not isinstance(title, str) or not _is_seq(raw_sec):
        raise ValueError("The draft record is not readable.")
    sections: list[dict[str, Any]] = []
    for sec in raw_sec:
        if not isinstance(sec, Mapping) or not isinstance(sec.get("heading"), str):
            raise ValueError("The draft record is not readable.")
        paras = sec.get("paragraphs")
        if not _is_seq(paras) or any(not isinstance(p, str) for p in paras):
            raise ValueError("The draft record is not readable.")
        sections.append({"heading": sec["heading"], "paragraphs": list(paras)})
    visuals: list[dict[str, Any]] = []
    for kind in ("figures", "tables"):
        raw = draft.get(kind)
        if raw is None:
            continue
        if not _is_seq(raw):
            raise ValueError(f"Draft {kind} must be a sequence.")
        for item in raw:
            if not isinstance(item, Mapping):
                raise ValueError(f"Draft {kind} entries must be objects.")
            label = _clean_text(item.get("label"))
            if not label or not isinstance(item.get("label"), str):
                raise ValueError(f"Draft {kind} entry is invalid.")
            entry: dict[str, Any] = {"label": label}
            src_line = item.get("source_line")
            if isinstance(src_line, str) and src_line.strip():
                entry["source_line"] = src_line.strip()
            if kind == "tables" and (
                item.get("headers") is not None or item.get("rows") is not None
            ):
                headers, rows = _validate_table_grid(
                    item.get("headers"), item.get("rows"), strict=True
                )
                if headers is not None:
                    entry["headers"] = headers
                if rows is not None:
                    entry["rows"] = rows
            visuals.append(entry)
    return title.strip(), sections, visuals


def _render_span_text(
    para: Any,
    text: str,
    prepared: PreparedDraft,
    size: int,
    *,
    bold: bool = False,
    scan: MarkerScan | None = None,
    strict_markers: bool = True,
) -> None:
    active_scan = scan if scan is not None else parse_markers(text)
    if active_scan.broken:
        if strict_markers:
            raise ValueError(f"Unreadable citation marker: {active_scan.broken[0]}")
        font(para.add_run(text), size, bold=bold)
        return
    q = lambda s: s.replace("\\", "\\\\").replace('"', '\\"')  # noqa: E731
    cursor = 0
    for span in active_scan.spans:
        if span.start > cursor:
            font(para.add_run(text[cursor : span.start]), size, bold=bold)
        try:
            citation = prepared.render_span(span)
        except ValueError:
            if strict_markers:
                raise
            font(para.add_run(text[span.start : span.end]), size, bold=bold)
            cursor = span.end
            continue
        items = citation.field_items
        parts = [f'CITATION "{q(items[0][0])}" \\p "{q(items[0][1])}"']
        parts.extend(f'\\m "{q(sid)}" \\p "{q(pg)}"' for sid, pg in items[1:])
        for kind, node in (
            ("begin", None),
            (None, " " + " ".join(parts) + " "),
            ("separate", None),
        ):
            el = OxmlElement("w:fldChar" if kind else "w:instrText")
            el.set(qn("w:fldCharType" if kind else "xml:space"), kind or "preserve")
            if node is not None:
                el.text = node
            para.add_run()._r.append(el)
        font(para.add_run(citation.visible), size, bold=bold)
        end_el = OxmlElement("w:fldChar")
        end_el.set(qn("w:fldCharType"), "end")
        para.add_run()._r.append(end_el)
        cursor = span.end
    if cursor < len(text):
        font(para.add_run(text[cursor:]), size, bold=bold)


def _render_cover_lines(
    title: str, sections: Sequence[Mapping[str, Any]], req: Mapping[str, Any], counted: int
) -> list[str]:
    """Cover lines from requirements: title, programme, module, and counted words (never a student name)."""
    alts = (
        cover_stored_title(req.get(k)) or _clean_text(req.get(k))
        for k in ("title", "assignment_title", "question")
    )
    resolved = cover_stored_title(title) or next((v for v in alts if v), "") or _clean_text(title)
    programme_raw = _clean_text(req.get("programme"))
    programme = (
        programme_raw
        if not programme_raw or programme_raw.casefold().startswith("programme:")
        else f"Programme: {programme_raw}"
    )
    mod_base = _clean_text(req.get("module")) or _clean_text(req.get("module_code"))
    mod_title = _clean_text(req.get("module_title"))
    if mod_base and mod_title and mod_title.casefold() not in mod_base.casefold():
        mod = f"{mod_base} {mod_title}"
    else:
        mod = mod_base or mod_title
    candidates = [item for item in dict.fromkeys((resolved, programme, mod)) if item]
    tp = req.get("title_page")
    if isinstance(tp, Mapping) and tp.get("registration"):
        reg = _clean_text(req.get("registration_number")) or _clean_text(req.get("student_number"))
        if reg:
            candidates.append(f"Registration number: {reg}")
    if isinstance(tp, Mapping) and tp.get("name") == "required":
        candidates.append("Name:")
    if isinstance(tp, Mapping):
        raw_fields = req.get("title_page_fields")
        if isinstance(raw_fields, Mapping):
            by_lower = {
                str(k).strip().casefold(): _clean_text(v)
                for k, v in raw_fields.items()
                if isinstance(k, str)
            }
            for label in tp.get("labels") or ():
                if not isinstance(label, str) or not label.strip():
                    continue
                val = by_lower.get(label.strip().rstrip(":").strip().casefold())
                if val and val not in candidates:
                    candidates.append(val)
    candidates.append(f"Word count: {counted}")
    sec_dicts = [
        {"heading": str(s.get("heading") or ""), "body": "\n".join(s.get("paragraphs") or ())}
        for s in sections
    ]
    return _cover_without_opening(candidates, sec_dicts)


def _extract_reference_lines(
    raw: object,
) -> list[str]:
    if isinstance(raw, str) and raw.strip():
        return [line.strip() for line in raw.splitlines() if line.strip()]
    if _is_seq(raw):
        return [item.strip() for item in raw if isinstance(item, str) and item.strip()]
    return []


def _render_references_section(
    document: DocumentType,
    prepared: PreparedDraft,
    draft: Mapping[str, Any],
    requirements: Mapping[str, Any],
    *,
    head_pt: int,
    body_pt: int,
) -> None:
    """Emit References from explicit markdown, cited markers, or marker-less fallback references."""
    explicit_markdown = _extract_reference_lines(
        draft.get("references_markdown")
    ) or _extract_reference_lines(requirements.get("references_markdown"))
    listed_ids = prepared.listed_reference_ids()
    run_rows: list[tuple[tuple[str, bool], ...]] = []
    if explicit_markdown:
        for raw_line in explicit_markdown:
            cleaned = strip_word_labels(raw_line)
            if not cleaned.strip():
                continue
            run_rows.append(tuple(prepared.catalog.style_saved_line(cleaned).runs))
    elif listed_ids:
        for entry in prepared.catalog.reference_entries(listed_ids):
            if strip_word_labels(entry.text).strip():
                run_rows.append(tuple(entry.runs))
    elif not prepared.cited_ids:
        fallback_lines = _extract_reference_lines(requirements.get("fallback_references"))
        for raw_line in fallback_lines:
            cleaned = strip_word_labels(raw_line)
            if not cleaned.strip():
                continue
            run_rows.append(tuple(prepared.catalog.style_saved_line(cleaned).runs))
    if not run_rows and requirements.get("include_empty_references_heading") is not True:
        return
    ref_h = document.add_heading("References", level=1)
    ref_h.alignment, ref_h.paragraph_format.line_spacing = WD_ALIGN_PARAGRAPH.LEFT, 1.5
    for run in ref_h.runs:
        font(run, head_pt, bold=True)
    for runs in run_rows:
        para = hanging_paragraph(document)
        for piece_text, italic in runs:
            piece = strip_word_labels(piece_text)
            if piece:
                font(para.add_run(piece), body_pt, italic=italic)


def _render_word_document(
    draft: Mapping[str, Any],
    sources: Sequence[Mapping[str, Any]],
    requirements: Mapping[str, Any],
    *,
    strict_body_markers: bool = True,
) -> tuple[bytes, int]:
    """Build an essay .docx in memory and return `(docx_bytes, counted_words)`."""
    if not isinstance(requirements, Mapping):
        raise ValueError("Requirements must be an object.")
    title, sections, visuals = _validate_draft(draft)

    excl = requirements.get("exclude_in_text_citations")
    if not isinstance(excl, bool):
        band = requirements.get("word_band")
        excl = band.get("exclude_in_text_citations") if isinstance(band, Mapping) else False

    prepared = prepare_draft(
        {"title": title, "sections": sections},
        sources=sources,
        visuals=visuals,
        exclude_citations=excl is True,
        sources_hydrated=True,
    )
    if strict_body_markers:
        prepared = prepared.require_renderable()
    counted = prepared.word_count

    raw_layout = requirements.get("page_layout")
    layout = dict(raw_layout) if isinstance(raw_layout, Mapping) else {}
    body_pt, head_pt = int(layout.get("body_pt") or 12), int(layout.get("heading_pt") or 14)
    justify = layout.get("justify") is True

    explicit_cover = requirements.get("cover_lines")
    if _is_seq(explicit_cover):
        sec_dicts = [
            {"heading": str(s.get("heading") or ""), "body": "\n".join(s.get("paragraphs") or ())}
            for s in sections
        ]
        cover = _cover_without_opening([str(item) for item in explicit_cover], sec_dicts)
    else:
        cover = _render_cover_lines(title, sections, requirements, counted)
    document = Document()
    style_document(document, page_layout=layout, different_first_page=bool(cover))
    if not _footer_has_page(document):
        raise EmptyFooter()

    explicit_title = requirements.get("document_title")
    if isinstance(explicit_title, str) and explicit_title.strip():
        doc_t = explicit_title
    else:
        first = next((p for s in sections for p in s["paragraphs"] if p.strip()), "")
        q_txt = _clean_text(requirements.get("question"))
        mod_fb = _clean_text(requirements.get("module_code")) or _clean_text(
            requirements.get("module")
        )
        doc_t = document_title(title, q_txt, mod_fb, opening=first, fallback=WORD_TITLE_SPARE)
    document.core_properties.title = doc_t
    for idx, line in enumerate(cover):
        paragraph(document, line, center=True, size=16 if idx == 0 else 14, bold=True)
    if cover:
        document.add_page_break()

    for sec in prepared.sections:
        if sec.heading_surface.strip():
            hpara = document.add_heading("", level=sec.heading_level)
            hpara.alignment, hpara.paragraph_format.line_spacing = WD_ALIGN_PARAGRAPH.LEFT, 1.5
            _render_span_text(
                hpara,
                sec.heading_surface,
                prepared,
                head_pt,
                bold=True,
                scan=sec.heading_surface_scan,
                strict_markers=strict_body_markers,
            )
        for para_block in sec.paragraphs:
            if para_block.kind == "empty":
                continue
            if para_block.kind == "heading":
                hpara = document.add_heading("", level=para_block.heading_level)
                hpara.alignment, hpara.paragraph_format.line_spacing = WD_ALIGN_PARAGRAPH.LEFT, 1.5
                _render_span_text(
                    hpara,
                    para_block.surface_text,
                    prepared,
                    head_pt,
                    bold=True,
                    scan=para_block.surface_scan,
                    strict_markers=strict_body_markers,
                )
                continue
            if para_block.kind == "bullet":
                bpara = document.add_paragraph(style="List Bullet")
                bpara.alignment = WD_ALIGN_PARAGRAPH.LEFT
                bpara.paragraph_format.line_spacing = 1.5
                _render_span_text(
                    bpara,
                    para_block.surface_text,
                    prepared,
                    body_pt,
                    scan=para_block.surface_scan,
                    strict_markers=strict_body_markers,
                )
                continue
            para = document.add_paragraph()
            para.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY if justify else WD_ALIGN_PARAGRAPH.LEFT
            para.paragraph_format.line_spacing = 1.5
            _render_span_text(
                para,
                para_block.surface_text,
                prepared,
                body_pt,
                scan=para_block.surface_scan,
                strict_markers=strict_body_markers,
            )

    for visual in visuals:
        label_text = prose_for_surface(visual["label"], "word")
        if label_text and label_text.strip():
            vpara = document.add_paragraph()
            vpara.alignment = WD_ALIGN_PARAGRAPH.LEFT
            vpara.paragraph_format.line_spacing = 1.5
            _render_span_text(
                vpara,
                label_text,
                prepared,
                body_pt,
                bold=True,
                strict_markers=True,
            )
        if visual.get("headers") is not None or visual.get("rows") is not None:
            _render_visual_table(
                document,
                visual.get("headers"),
                visual.get("rows"),
                body_pt,
                prepared=prepared,
                strict_markers=True,
            )
        if visual.get("source_line"):
            paragraph(document, visual["source_line"], size=body_pt)

    _render_references_section(
        document,
        prepared,
        draft,
        requirements,
        head_pt=head_pt,
        body_pt=body_pt,
    )

    drop_stale_styles_with_effects(document)
    buffer = io.BytesIO()
    document.save(buffer)
    slot = _RENDER_COUNT_SLOT.get()
    if slot is not None:
        slot.append(counted)
    return buffer.getvalue(), counted


def render_word(
    draft: Mapping[str, Any], sources: Sequence[Mapping[str, Any]], requirements: Mapping[str, Any]
) -> bytes:
    """Render an essay .docx from a marker draft record, sources, and requirements."""
    docx_bytes, _counted = _render_word_document(
        draft,
        sources,
        requirements,
        strict_body_markers=True,
    )
    return docx_bytes


def commit_draft_word_pair(
    draft_path: Path,
    word_path: Path,
    draft: Mapping[str, Any],
    sources: Sequence[Mapping[str, Any]],
    requirements: Mapping[str, Any],
) -> bytes:
    """Publish draft.json and its .docx together. A failed save restores the first file."""
    draft_path, word_path = Path(draft_path), Path(word_path)
    refuse_repo_write(draft_path)
    refuse_repo_write(word_path)
    docx_bytes = render_word(draft, sources, requirements)
    draft_bytes = (json.dumps(dict(draft), ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    for parent in (draft_path.parent, word_path.parent):
        if not parent.is_dir():
            raise FileNotFoundError(parent)
    previous = draft_path.read_bytes() if draft_path.is_file() else None
    replace_bytes(draft_path, draft_bytes)
    try:
        replace_bytes(word_path, docx_bytes)
    except BaseException:
        if previous is None:
            draft_path.unlink(missing_ok=True)
        else:
            replace_bytes(draft_path, previous)
        raise
    return docx_bytes


def save_draft_word_pair(
    essay_id: str,
    draft: Mapping[str, Any],
    sources: Sequence[Mapping[str, Any]],
    requirements: Mapping[str, Any],
) -> bytes:
    """Save draft.json and output/<essay_id>.docx in the work folder as one pair."""
    folder = work_dir(essay_id)
    draft_path = draft_json_in(folder)
    word_path = folder / "output" / f"{essay_id}.docx"
    refuse_repo_write(draft_path)
    refuse_repo_write(word_path)
    word_path.parent.mkdir(exist_ok=True)
    return commit_draft_word_pair(draft_path, word_path, draft, sources, requirements)


_INSTR_TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)"|(\S+)')
_PAGE_PREFIX = re.compile(r"^pp?\.\s*", re.IGNORECASE)
_PAGE_RANGE_SEP = re.compile(r"[-–—]|,")


@dataclass(frozen=True)
class MatchedField:
    marker: str
    source_ids: tuple[str, ...]
    pages: tuple[str, ...]
    visible: str
    paragraph_index: int


@dataclass(frozen=True)
class UnmatchedField:
    source_id: str
    page: str
    visible: str
    paragraph_index: int


@dataclass(frozen=True)
class PlainCitation:
    text: str
    paragraph_index: int


@dataclass(frozen=True)
class CitationFieldRead:
    paragraphs: tuple[str, ...]
    markers: tuple[str, ...]
    matched: tuple[MatchedField, ...]
    unmatched: tuple[UnmatchedField, ...]
    plain_citations: tuple[PlainCitation, ...]


def _open_docx(docx: bytes | bytearray | Path | str | DocumentType) -> DocumentType:
    if isinstance(docx, (bytes, bytearray, Path, str)):
        return open_docx_safe(docx)
    if hasattr(docx, "paragraphs"):
        return docx
    raise ValueError("Word document must be bytes, a path, or a Document.")


def _index_saved_sources(sources: object) -> dict[str, str]:
    if not _is_seq(sources):
        raise ValueError("Sources must be a sequence.")
    rows: list[tuple[str, str]] = []
    sid_counts: dict[str, int] = {}
    short_counts: dict[str, int] = {}
    for src in sources:
        if not isinstance(src, Mapping):
            raise ValueError("Each source must be an object.")
        short_id = _clean_text(src.get("short_id"))
        canon = _clean_text(src.get("source_id")) or _clean_text(src.get("id")) or short_id
        if canon:
            sid_counts[canon] = sid_counts.get(canon, 0) + 1
        if short_id:
            short_counts[short_id] = short_counts.get(short_id, 0) + 1
        rows.append((canon, short_id))
    labels: dict[str, str] = {}
    for canon, short_id in rows:
        if not canon or sid_counts.get(canon, 0) != 1:
            continue
        label = short_id if short_id and short_counts.get(short_id, 0) == 1 else canon
        labels[canon] = label
    return labels


def _parse_citation_instruction(instr: str) -> list[tuple[str, str]]:
    tokens: list[tuple[bool, str]] = []
    for match in _INSTR_TOKEN.finditer(instr):
        if match.group(1) is not None:
            tokens.append((True, re.sub(r"\\(.)", r"\1", match.group(1))))
        else:
            tokens.append((False, match.group(2)))
    if len(tokens) < 2 or tokens[0][0] or tokens[0][1].casefold() != "citation":
        return []
    if not tokens[1][0] and tokens[1][1].startswith("\\"):
        return []
    items: list[list[str]] = [[tokens[1][1], ""]]
    idx = 2
    while idx < len(tokens):
        is_quoted, tok = tokens[idx]
        if is_quoted or not tok.startswith("\\"):
            idx += 1
            continue
        flag = tok.casefold()
        has_arg = idx + 1 < len(tokens) and (
            tokens[idx + 1][0] or not tokens[idx + 1][1].startswith("\\")
        )
        if flag == "\\p":
            if has_arg:
                items[-1][1] = tokens[idx + 1][1]
                idx += 2
            else:
                idx += 1
        elif flag == "\\m":
            if has_arg:
                items.append([tokens[idx + 1][1], ""])
                idx += 2
            else:
                idx += 1
        elif flag in {"\\l", "\\f", "\\s"} and has_arg:
            idx += 2
        else:
            idx += 1
    return [(sid.strip(), pg.strip()) for sid, pg in items if sid.strip()]


def _format_citation_marker(items: Sequence[tuple[str, str]]) -> str:
    parts: list[str] = []
    for label, raw_page in items:
        page = _PAGE_PREFIX.sub("", raw_page.strip())
        if not page:
            parts.append(f"@{label}")
        elif _PAGE_RANGE_SEP.search(page):
            parts.append(f"@{label}, pp. {page}")
        else:
            parts.append(f"@{label}, p. {page}")
    return "[" + "; ".join(parts) + "]"


def _run_visible_text(run: Any) -> str:
    parts: list[str] = []
    for child in run:
        if child.tag == qn("w:t") and child.text:
            parts.append(child.text)
        elif child.tag == qn("w:tab"):
            parts.append("\t")
        elif child.tag in {qn("w:br"), qn("w:cr")}:
            parts.append("\n")
    return "".join(parts)


def _iter_para_children(element: Any) -> list[Any]:
    nodes: list[Any] = []
    for child in element:
        if child.tag in {qn("w:r"), qn("w:fldSimple")}:
            nodes.append(child)
        elif child.tag in {qn("w:hyperlink"), qn("w:ins")}:
            nodes.extend(_iter_para_children(child))
    return nodes


def paragraph_segments(para: Any) -> list[tuple[str, Any]]:
    segments: list[tuple[str, Any]] = []
    plain_parts: list[str] = []
    instr_parts: list[str] = []
    vis_parts: list[str] = []
    depth = 0
    in_result = False

    def flush_plain() -> None:
        if plain_parts:
            segments.append(("text", "".join(plain_parts)))
            plain_parts.clear()

    for node in _iter_para_children(para._p):
        if node.tag == qn("w:fldSimple"):
            visible = "".join(_run_visible_text(r) for r in node.findall(".//" + qn("w:r")))
            items = _parse_citation_instruction(node.get(qn("w:instr")) or "")
            if depth == 0 and items:
                flush_plain()
                segments.append(("field", (items, visible)))
            elif depth > 0 and in_result:
                vis_parts.append(visible)
            elif depth == 0:
                plain_parts.append(visible)
            continue

        for child in node:
            if child.tag == qn("w:fldChar"):
                kind = child.get(qn("w:fldCharType"))
                if kind == "begin":
                    if depth == 0:
                        flush_plain()
                        instr_parts.clear()
                        vis_parts.clear()
                        in_result = False
                    depth += 1
                elif kind == "separate" and depth == 1:
                    in_result = True
                elif kind == "end" and depth > 0:
                    depth -= 1
                    if depth == 0:
                        items = _parse_citation_instruction("".join(instr_parts))
                        visible = "".join(vis_parts)
                        if items:
                            segments.append(("field", (items, visible)))
                        else:
                            plain_parts.append(visible)
                        instr_parts.clear()
                        vis_parts.clear()
                        in_result = False
            elif child.tag == qn("w:instrText"):
                if depth == 1 and not in_result and child.text:
                    instr_parts.append(child.text)
            else:
                text = ""
                if child.tag == qn("w:t") and child.text:
                    text = child.text
                elif child.tag == qn("w:tab"):
                    text = "\t"
                elif child.tag in {qn("w:br"), qn("w:cr")}:
                    text = "\n"
                if not text:
                    continue
                if depth > 0:
                    if in_result:
                        vis_parts.append(text)
                else:
                    plain_parts.append(text)

    if depth > 0 and vis_parts:
        plain_parts.extend(vis_parts)
    flush_plain()
    return segments


def _find_plain_citations(chunk: str) -> list[str]:
    if not chunk or not chunk.strip():
        return []
    return list(parse_markers(chunk).author_year_hits())


def read_citation_fields(
    docx: bytes | bytearray | Path | str | DocumentType,
    sources: Sequence[Mapping[str, Any]],
) -> CitationFieldRead:
    """Read Word CITATION fields back into markers when ids match saved sources."""
    document = _open_docx(docx)
    labels = _index_saved_sources(sources)

    paragraphs: list[str] = []
    markers: list[str] = []
    matched: list[MatchedField] = []
    unmatched: list[UnmatchedField] = []
    plain_citations: list[PlainCitation] = []

    style_names = docx_style_names(document)
    for para_idx, para in enumerate(document.paragraphs):
        style_name = paragraph_style_name(para, style_names)
        if style_name.startswith("Heading") and is_reference_heading(paragraph_text(para)):
            break

        rebuilt: list[str] = []
        for kind, payload in paragraph_segments(para):
            if kind == "text":
                rebuilt.append(payload)
                for cite_text in _find_plain_citations(payload):
                    plain_citations.append(PlainCitation(cite_text, para_idx))
                continue

            items, visible = payload
            if all(sid in labels for sid, _pg in items):
                marker = _format_citation_marker([(labels[sid], pg) for sid, pg in items])
                rebuilt.append(marker)
                markers.append(marker)
                matched.append(
                    MatchedField(
                        marker=marker,
                        source_ids=tuple(sid for sid, _pg in items),
                        pages=tuple(pg for _sid, pg in items),
                        visible=visible,
                        paragraph_index=para_idx,
                    )
                )
            else:
                rebuilt.append(visible)
                for sid, pg in items:
                    if sid not in labels:
                        unmatched.append(
                            UnmatchedField(
                                source_id=sid,
                                page=pg,
                                visible=visible,
                                paragraph_index=para_idx,
                            )
                        )
        paragraphs.append("".join(rebuilt))

    return CitationFieldRead(
        paragraphs=tuple(paragraphs),
        markers=tuple(markers),
        matched=tuple(matched),
        unmatched=tuple(unmatched),
        plain_citations=tuple(plain_citations),
    )
