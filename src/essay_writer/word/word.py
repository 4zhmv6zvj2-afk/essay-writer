"""Confirm-gated Word export. Draft writes nothing. Confirm writes .docx only."""

from __future__ import annotations

import copy
import io
import json
import posixpath
import re
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypeGuard

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from lxml import etree

from essay_writer.brief.assignment_gate import assignment_requirements, gate_content_words
from essay_writer.brief.assignment_handoff import attach_word_chat
from essay_writer.brief.brief_contract import (
    pack_with_registration,
    student_fields_label,
    word_contract_refusal,
)
from essay_writer.brief.cover_spec import _cover_stored_title
from essay_writer.brief.diary import (
    conclusion_chat_line,
    cover_field_rows,
    cover_lines_from_field_rows,
    layout_for,
)
from essay_writer.brief.outline_primary import apply_outline_primary
from essay_writer.brief.programme import STYLE_ID
from essay_writer.citations.citation_limits import withhold_body_cites
from essay_writer.citations.cite_open import apply_opened_citation
from essay_writer.citations.harvard import HarvardCatalog, format_reference
from essay_writer.citations.textutil import (
    complete_citation_sources,
    without_surname_stub_lists,
)
from essay_writer.citations.writer_markers import (
    _author_year_hits,
    check_writer_pack,
    mask_markers,
)
from essay_writer.research.saved_sources import (
    list_written,
    load_citation_list,
    writer_sources_lines,
)
from essay_writer.specialists.writer import (
    accept_draft,
    body_is_justified,
    first_draft_below_minimum,
    first_draft_unreadable,
)
from essay_writer.stages.stage7 import rewrite_first_draft_md, stage7_edited
from essay_writer.student_voice import (
    prose_for_surface,
    say,
    strip_word_labels,
)
from essay_writer.word.docx_primitives import (
    DOCX_OPEN_ERRORS,
    HASH_HEADING,
    MAX_DOCX_MEMBER_BYTES,
    MAX_FOOTER_XML_BYTES,
    WORD_TITLE_LIMIT,
    WORD_TITLE_SPARE,
    EmptyFooter,
    add_heading,
    document_title,
    docx_style_names,
    drop_stale_styles_with_effects,
    flat_title,
    font,
    hanging_paragraph,
    heading_parts,
    open_docx_safe,
    paragraph,
    paragraph_style_name,
    read_zip_member_bounded,
    save_docx,
    style_document,
    write_body,
)
from essay_writer.word.draft_from_review import CRITICAL_REVIEW
from essay_writer.word.draft_record import (
    read_markers,
    record_from_pack,
    resolve_saved_sources,
)
from essay_writer.word.reference_gates import resolve_sequence_references
from essay_writer.word.validate import (
    TOOL as VALIDATE_TOOL,
)
from essay_writer.word.validate import (
    _pack_assignment_text,
    inspect_pack,
    pack_identity,
    research_index,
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
    latest_draft,
    load_draft_by_digest,
    now,
    phase_refusal,
    refuse,
    save_draft,
    writer_clears_left,
)
from essay_writer.workspace.durable import replace_bytes
from essay_writer.workspace.fingerprint import digest
from essay_writer.workspace.known_paths import guard_write_door, refuse_repo_write
from essay_writer.workspace.paths import (
    module_code,
    relative,
    sequence_number,
    sequence_write_error,
    work_dir,
)
from essay_writer.workspace.state import guard_damaged_records, load_state, save_state

if TYPE_CHECKING:
    from docx.document import Document as DocumentType

TOOL = "essay_draft_render_word"


_R_ID_ATTR = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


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
    default_rids: list[str] = []
    for ref in footer_refs:
        ref_type = ref.get(qn("w:type")) or "default"
        rid = ref.get(_R_ID_ATTR)
        if ref_type == "default" and isinstance(rid, str) and rid.strip():
            default_rids.append(rid.strip())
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
    members: list[str] = []
    for rid in default_rids:
        raw_target = targets_by_id.get(rid)
        if not raw_target:
            continue
        cleaned = raw_target.lstrip("/")
        joined = cleaned if cleaned.startswith("word/") else posixpath.join("word", cleaned)
        normalized = posixpath.normpath(joined)
        if normalized.startswith("word/") and ".." not in normalized.split("/"):
            members.append(normalized)
    return True, members


def empty_footer_refusal(path) -> dict[str, object] | None:
    """Refuse a Word file whose main section footer has no PAGE field."""
    reason = "The page number is missing. An empty footer is refused."
    try:
        with zipfile.ZipFile(path, "r") as archive:
            has_refs, targets = _default_footer_members(archive)
            if has_refs:
                if not targets:
                    return refuse("footer", reason, wrote=False)
                for member in targets:
                    xml = read_zip_member_bounded(archive, member, MAX_FOOTER_XML_BYTES).decode(
                        "utf-8"
                    )
                    if "PAGE" in xml and "instrText" in xml:
                        return None
                return refuse("footer", reason, wrote=False)
            xml = read_zip_member_bounded(archive, "word/footer1.xml", MAX_FOOTER_XML_BYTES).decode(
                "utf-8"
            )
    except (KeyError, OSError, ValueError, UnicodeDecodeError, zipfile.BadZipFile):
        return refuse("footer", reason, wrote=False)
    if "PAGE" not in xml or "instrText" not in xml:
        return refuse("footer", reason, wrote=False)
    return None


def _footer_has_page(document: DocumentType) -> bool:
    xml = document.sections[0].footer._element.xml
    return "PAGE" in xml and "instrText" in xml


def attach_conclusion_chat(body: dict[str, Any], pack: dict[str, Any]) -> dict[str, Any]:
    """Say the pack conclusion in chat once Word is written. It is not a cover line."""
    if body.get("wrote") is not True:
        return body
    line = say(conclusion_chat_line(pack))
    if not line:
        return body
    body["conclusion_line"] = line
    for key in ("next", "chat"):
        current = body.get(key)
        if isinstance(current, str) and current.strip():
            if line not in current:
                body[key] = f"{current.rstrip()} {line}"
        elif key == "chat":
            body["chat"] = line
    return body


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
    prepared = pack_with_registration(essay_id, word_pack(essay_id, pack))
    pinned = apply_outline_primary(essay_id, prepared)
    prepared = pinned["pack"]
    report = inspect_pack(essay_id, prepared)
    kept_sources, kept_sections = withhold_body_cites(
        essay_id,
        list(report.get("sources") or []),
        list(report.get("sections") or []),
    )
    report = dict(report)
    report["sources"] = kept_sources
    report["sections"] = kept_sections
    _sync_rendered_word_count(essay_id, prepared, report)
    stamped = dict(report)
    reference_lines = resolve_sequence_references(
        list(report.get("sources") or []),
        prepared,
        essay_id=essay_id,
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
        if heading.casefold() == "references":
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
    stored = _cover_stored_title(raw_stored)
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


def write_critical_review_docx(path: Path, prose: str) -> None:
    """One critical-review note as Word for the student zip."""
    from essay_writer.word.draft_length import student_review_text

    prose = student_review_text(prose)
    document = Document()
    style_document(document)
    document.core_properties.title = document_title("Critical review", fallback="Critical review")
    document.core_properties.author = ""
    document.core_properties.last_modified_by = ""
    if prose:
        for line in prose.splitlines():
            if not line.strip():
                continue
            paragraph(document, line.rstrip(), justify=True, clean=False)
    save_docx(path, document)


def write_docx(
    essay_id: str,
    pack: dict[str, Any],
    report: dict[str, Any],
    path,
    *,
    product_log: bool = True,
) -> None:
    pack = pack_with_registration(essay_id, pack)
    allowed, _digests = research_index(load_state(essay_id))
    completed = complete_citation_sources(list(report["sources"]), allowed)
    prepared_sections = without_surname_stub_lists(list(report["sections"]), completed)
    printed_sources, printed_sections = withhold_body_cites(essay_id, completed, prepared_sections)
    refuse_repo_write(Path(path))
    justify = body_is_justified(essay_id)

    layout = layout_for(essay_id)
    body_pt = int(layout.get("body_pt") or 12)
    heading_size = int(layout.get("heading_pt") or 14)
    stored_cover = report.get("cover")
    lines = stored_cover if isinstance(stored_cover, list) else cover_lines(essay_id, pack, report)
    lines = _cover_without_opening(lines, printed_sections)
    document = Document()
    style_document(document, essay_id, different_first_page=bool(lines))
    if not _footer_has_page(document):
        raise EmptyFooter()
    document.core_properties.title = _word_document_title(essay_id, pack, report, Path(path))
    for index, line in enumerate(lines):
        paragraph(document, line, center=True, size=16 if index == 0 else 14, bold=True)
    document.add_page_break()
    for section in printed_sections:
        if not isinstance(section, Mapping):
            continue
        add_heading(document, str(section["heading"]), size=heading_size)
        write_body(document, str(section["body"]), justify=justify, heading_size=heading_size)
    for visual in list(report["figures"]) + list(report["tables"]):
        paragraph(document, visual["label"], size=body_pt, bold=True)
        if visual.get("headers") is not None or visual.get("rows") is not None:
            headers, rows = _validate_table_grid(
                visual.get("headers"), visual.get("rows"), strict=False
            )
            if headers is not None or rows is not None:
                tbl_lookup: Mapping[str, Any] | None = None
                tbl_prepared: Any = None
                tbl_cited: Sequence[str] = ()
                cells_iter = [*(headers or ()), *(c for r in (rows or ()) for c in r)]
                if any("@S" in cell for cell in cells_iter):
                    try:
                        fallback_sources: list[dict[str, Any]] | None = (
                            None
                            if list_written(essay_id)
                            else [
                                dict(item) for item in printed_sources if isinstance(item, Mapping)
                            ]
                        )
                        resolved_tbl_sources = resolve_saved_sources(essay_id, fallback_sources)
                        tbl_prepared, tbl_lookup, tbl_cited = _prepare_render_sources(
                            resolved_tbl_sources,
                            [],
                            visuals=[{"headers": headers, "rows": rows}],
                        )
                    except ValueError:
                        tbl_lookup = None
                        tbl_prepared = None
                        tbl_cited = ()
                _render_visual_table(
                    document,
                    headers,
                    rows,
                    body_pt,
                    by_lookup=tbl_lookup,
                    prepared=tbl_prepared,
                    cited_ids=tbl_cited,
                )
        if visual.get("source_line"):
            paragraph(document, visual["source_line"], size=body_pt)
    reference_heading = document.add_heading("References", level=1)
    reference_heading.alignment = WD_ALIGN_PARAGRAPH.LEFT
    for run in reference_heading.runs:
        font(run, heading_size, bold=True)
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
    opened_printed = [
        apply_opened_citation(dict(source), essay_id)
        for source in printed_sources
        if isinstance(source, dict)
    ]

    if markdown_lines:
        catalog = HarvardCatalog.from_sources(opened_printed)
        for line in markdown_lines:
            cleaned = strip_word_labels(line)
            if not cleaned.strip():
                continue
            para = hanging_paragraph(document)
            for text, italic in catalog.style_saved_line(cleaned).runs:
                piece = strip_word_labels(text)
                if not piece:
                    continue
                run = para.add_run(piece)
                font(run, 12, italic=italic)
    else:
        for source in opened_printed:
            styled = format_reference(source)
            if not styled.text:
                continue
            para = hanging_paragraph(document)
            for text, italic in styled.runs:
                run = para.add_run(strip_word_labels(text))
                font(run, 12, italic=italic)
    save_docx(path, document)
    log_word_docx_written(essay_id, pack, report, lines, path, product_log=product_log)


def saved_first_draft_text(essay_id: str) -> str | None:
    """Final stage 5 look, when that stage was saved. A working note is not saved."""
    from essay_writer.stages.stage_notes import note_look
    from essay_writer.stages.stage_state import load_pointer, note_path

    pointer = load_pointer(essay_id)
    if "5" not in (pointer.get("saved") or []):
        return None
    try:
        path = note_path(essay_id, "5")
    except KeyError:
        return None
    if not path.is_file():
        return None
    raw = path.read_text(encoding="utf-8")
    status_head = raw.split("## ", 1)[0]
    if "Status: final" not in status_head or "## Final look\n\n" not in raw:
        return None
    look = note_look(essay_id, "5")
    if not isinstance(look, str) or not look.strip():
        return None
    return look


def intact_saved_first_draft(essay_id: str) -> str | None:
    """Saved stage 5 look that is still readable and inside a stated word band."""
    look = saved_first_draft_text(essay_id)
    if look is None:
        return None
    if first_draft_unreadable(look) is not None:
        return None
    if first_draft_below_minimum(essay_id, look) is not None:
        return None
    return look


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
    requirements = assignment_requirements(essay_id)
    try:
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
    return {
        "wrote": True,
        "path": relative(target),
        "counted_words": _cover_counted_words(docx_bytes),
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
        from essay_writer.specialists.grok_bot import attach_eqr_first_run_speech
        from essay_writer.word.review import eqr_record, eqr_verdict

        verdict = eqr_verdict(essay_id, "6")
        if verdict != "PASS":
            return attach_eqr_first_run_speech(
                refuse(
                    "eqr",
                    f"The first Word file is waiting on the reviewer. {PERSON_BLOCK}",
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
                    next="Ask the reviewer to review the updated draft, or use stage 7 after edits.",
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
                            next="Ask the reviewer to review the updated draft.",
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
    draft_path = work_dir(essay_id) / "draft.json"
    if draft_path.is_file() and not draft_path.is_symlink():
        try:
            candidate = json.loads(draft_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            candidate = None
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
        return refuse("essay-id", id_error)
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
    marker_issue = check_writer_pack(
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
        return refuse(marker_issue.code, marker_issue.reason, **extra)
    pack, report = word_manifest(essay_id, draft)
    blocked_contract = word_contract_refusal(essay_id, pack, report)
    if blocked_contract:
        blocked_contract["path"] = _planned(essay_id)
        return blocked_contract
    blocked_gate = accept_draft(essay_id, _pack_assignment_text(pack))
    if blocked_gate:
        return blocked_gate
    if stage not in {"6", "7"}:
        return refuse(
            "stage",
            "Word stage is 6 for the first Word file or 7 after the questions and edits.",
            next="Send stage 6 or stage 7.",
        )
    if stage == "7" and not stage7_edited(essay_id):
        return refuse("stage", "Ask, then edit from the answers, before this Word save.")
    return _WordPreflight(written=written, raw_draft=draft, pack=pack, report=report)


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
) -> tuple[dict[str, Any] | None, dict[str, object] | None]:
    """Run mechanical gates and plagiarism checks for stages 6 and 7."""
    if stage not in {"6", "7"}:
        return None, None
    import essay_writer.word.gates as gates
    from essay_writer.word.review import eqr_verdict

    try:
        gate_report = gates.evaluate_gates(essay_id, validated_pack, span_renderer=_span_in_text)
    except TypeError:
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
        from essay_writer.specialists.grok_bot import attach_eqr_first_run_speech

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
        import essay_writer.word.gates as gates

        return _gate_failure_body(body, gate_report, gates.failed_gate_summaries(gate_report))
    return _WordConfirmReady(digest=ready["digest"])


def _resolve_word_render_sources(
    essay_id: str,
    report: Mapping[str, Any],
    *,
    written: bool,
) -> list[dict[str, Any]]:
    """Resolve saved or report sources and mark withheld references as omitted."""
    if written:
        base_sources = resolve_saved_sources(essay_id, None)
    else:
        raw_sources = [
            dict(item) for item in (report.get("sources") or ()) if isinstance(item, Mapping)
        ]
        base_sources = resolve_saved_sources(essay_id, raw_sources)
    sources_arg: list[object] = list(base_sources)
    kept_for_refs, _ = withhold_body_cites(essay_id, sources_arg, [])
    kept_ids = {id(item) for item in kept_for_refs}
    return [
        {**source, "omit_reference": True} if id(source) not in kept_ids else dict(source)
        for source in base_sources
    ]


def _write_word_pair(
    essay_id: str,
    draft_record: dict[str, Any],
    report: Mapping[str, Any],
    planned: str,
    *,
    written: bool,
    pack: Mapping[str, Any] | None = None,
) -> dict[str, object] | None:
    """Attach visuals/layout, resolve sources, and write the draft.json + .docx pair."""
    try:
        figures = _visual_entries(report.get("figures"))
        if figures:
            draft_record["figures"] = figures
        tables = _visual_entries(report.get("tables"))
        if tables:
            draft_record["tables"] = tables
        render_sources = _resolve_word_render_sources(essay_id, report, written=written)
        requirements = dict(assignment_requirements(essay_id))
        tp_spec = requirements.get("title_page")
        tp_labels = (
            {str(lbl).casefold() for lbl in (tp_spec.get("labels") or ())}
            if isinstance(tp_spec, Mapping)
            else set()
        )
        tp_prog = isinstance(tp_spec, Mapping) and (
            tp_spec.get("programme") is True or "programme" in tp_labels
        )
        if isinstance(pack, Mapping):
            if tp_prog and not _clean_text(requirements.get("programme")):
                prog = _clean_text(pack.get("programme"))
                if prog:
                    requirements["programme"] = prog
            reg = _clean_text(pack.get("registration_number")) or _clean_text(
                pack.get("student_number")
            )
            if reg and not _clean_text(requirements.get("registration_number")):
                requirements["registration_number"] = reg
            if tp_labels and isinstance(pack.get("title_page_fields"), Mapping):
                supplied_fields = {
                    str(k).strip(): str(v).strip()
                    for k, v in pack["title_page_fields"].items()
                    if isinstance(k, str)
                    and isinstance(v, str)
                    and k.strip().casefold() in tp_labels
                    and v.strip()
                }
                if supplied_fields:
                    requirements["title_page_fields"] = supplied_fields
        merged_layout = dict(layout_for(essay_id))
        raw_req_layout = requirements.get("page_layout")
        if isinstance(raw_req_layout, Mapping):
            merged_layout.update(raw_req_layout)
        if "justify" not in merged_layout:
            merged_layout["justify"] = body_is_justified(essay_id)
        requirements["page_layout"] = merged_layout
        save_draft_word_pair(essay_id, draft_record, render_sources, requirements)
    except ValueError as exc:
        reason = str(exc).strip() or "The draft record could not be rendered."
        return refuse(
            "render-word",
            reason,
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
    state = load_state(essay_id)
    state["word"][identity] = {
        "path": relative(target),
        "pack_digest": identity,
        "confirmed_at": now(),
        "files": report["files"],
    }
    state["saved_pack"] = pack
    save_state(essay_id, state)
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
    return attach_conclusion_chat(body, pack)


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
    written, raw_draft, pack, report = (
        preflight.written,
        preflight.raw_draft,
        preflight.pack,
        preflight.report,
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
        resolve_saved_sources(essay_id, None) if written else list(report.get("sources") or ())
    )
    validated_pack: dict[str, Any] = {
        **pack,
        "title": report.get("title") or pack.get("title") or "",
        "sections": list(report["sections"]),
        "sources": gate_sources,
    }
    gate_report, gate_refusal = _evaluate_word_gates(essay_id, stage, validated_pack, body)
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
    write_refusal = _write_word_pair(
        essay_id, draft_record, report, planned, written=written, pack=pack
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


_BULLET_LINE = re.compile(r"^[ \t]*[-*•][ \t]+(\S.*)$")
_RULE_ONLY = re.compile(r"^[-*•\s]+$")


def _bullet_item_text(text: str) -> str | None:
    """Return stripped bullet text for a `- `, `* `, or `• ` paragraph, or None for ordinary prose."""
    match = _BULLET_LINE.match(text)
    if match is None:
        return None
    item = match.group(1)
    if _RULE_ONLY.fullmatch(item):
        return None
    return item


def _validate_table_grid(
    raw_headers: object,
    raw_rows: object,
    *,
    strict: bool = True,
) -> tuple[list[str] | None, list[list[str]] | None]:
    """Validate optional structured table headers and rows."""
    if raw_headers is None and raw_rows is None:
        return None, None
    clean_headers: list[str] | None = None
    if raw_headers is not None:
        if (
            not _is_seq(raw_headers)
            or not raw_headers
            or any(not isinstance(cell, str) for cell in raw_headers)
            or not any(cell.strip() for cell in raw_headers)
        ):
            if strict:
                raise ValueError("Draft table headers must be a non-empty list of text cells.")
            return None, None
        clean_headers = [cell.strip() for cell in raw_headers]
    clean_rows: list[list[str]] | None = None
    if raw_rows is not None:
        if not _is_seq(raw_rows) or not raw_rows:
            if strict:
                raise ValueError("Draft table rows must be a non-empty list of rows.")
            return None, None
        expected_cols = len(clean_headers) if clean_headers is not None else None
        clean_rows = []
        for row in raw_rows:
            if not _is_seq(row) or not row or any(not isinstance(cell, str) for cell in row):
                if strict:
                    raise ValueError("Each draft table row must be a non-empty list of text cells.")
                return None, None
            if expected_cols is None:
                expected_cols = len(row)
            elif len(row) != expected_cols:
                if strict:
                    raise ValueError("Draft table rows must match the table column count.")
                return None, None
            clean_rows.append([cell.strip() for cell in row])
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
    by_lookup: Mapping[str, Any] | None = None,
    prepared: Any = None,
    cited_ids: Sequence[str] = (),
    catalog: HarvardCatalog | None = None,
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
            if by_lookup is not None and prepared is not None:
                _render_span_text(
                    para,
                    cleaned,
                    by_lookup,
                    prepared,
                    cited_ids,
                    body_pt,
                    bold=bold,
                    catalog=catalog,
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


def _prepare_render_sources(
    sources: object,
    sections: Sequence[Mapping[str, Any]],
    visuals: Sequence[Mapping[str, Any]] = (),
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]], list[str]]:
    if not _is_seq(sources):
        raise ValueError("Sources must be a sequence.")
    prepared: list[dict[str, Any]] = []
    by_lookup: dict[str, dict[str, Any]] = {}
    dups: set[str] = set()
    canons: set[str] = set()
    for src in sources:
        if not isinstance(src, Mapping):
            raise ValueError("Each source must be an object.")
        row = dict(src)
        short_id = _clean_text(row.get("short_id"))
        canon = _clean_text(row.get("source_id")) or _clean_text(row.get("id")) or short_id
        if canon:
            if canon in canons:
                raise ValueError(f"{canon}: two sources share one source id.")
            canons.add(canon)
            row["source_id"] = canon
        prepared.append(row)
        key = short_id or canon
        if key in by_lookup:
            dups.add(key)
        elif key:
            by_lookup[key] = row
    cited: list[str] = []
    seen: set[str] = set()
    chunks: list[str] = []
    for sec in sections:
        head = str(sec.get("heading") or "")
        if head.strip():
            chunks.append(head)
        chunks.extend(sec.get("paragraphs") or ())
    for visual in visuals:
        raw_headers = visual.get("headers")
        if _is_seq(raw_headers):
            chunks.extend(cell for cell in raw_headers if isinstance(cell, str))
        raw_rows = visual.get("rows")
        if _is_seq(raw_rows):
            for row in raw_rows:
                if _is_seq(row):
                    chunks.extend(cell for cell in row if isinstance(cell, str))
    for text in chunks:
        spans, broken = read_markers(text)
        if broken:
            raise ValueError(f"Unreadable citation marker: {broken[0]}")
        for span in spans:
            for item in span.items:
                if item.source_id in dups:
                    raise ValueError(f"{item.source_id}: duplicate source id.")
                src = by_lookup.get(item.source_id)
                if src is None:
                    raise ValueError(f"{item.source_id}: that source is not on the list.")
                from essay_writer.research.sources import is_retracted_source

                if is_retracted_source(src):
                    raise ValueError(
                        f"{item.source_id}: that source has been retracted and cannot be cited."
                    )
                canon = _clean_text(src.get("source_id"))
                if not canon:
                    raise ValueError(f"{item.source_id}: missing source id.")
                if canon not in seen:
                    seen.add(canon)
                    cited.append(canon)
    return prepared, by_lookup, cited


def _span_in_text(
    span: Any,
    by_id: Mapping[str, Any],
    sources: Any,
    cited: Sequence[str],
    *,
    catalog: HarvardCatalog | None = None,
) -> str:
    del by_id
    active = (
        catalog if catalog is not None else HarvardCatalog.from_sources(sources, cited_ids=cited)
    )
    return active.cite(span)


def _render_span_text(
    para: Any,
    text: str,
    by_id: Mapping[str, Any],
    sources: Any,
    cited: Sequence[str],
    size: int,
    bold: bool = False,
    catalog: HarvardCatalog | None = None,
) -> None:
    spans, broken = read_markers(text)
    if broken:
        raise ValueError(f"Unreadable citation marker: {broken[0]}")
    q = lambda s: s.replace("\\", "\\\\").replace('"', '\\"')  # noqa: E731
    cursor = 0
    for span in spans:
        if span.start > cursor:
            font(para.add_run(text[cursor : span.start]), size, bold=bold)
        shown = _span_in_text(span, by_id, sources, cited, catalog=catalog)
        items = [(str(by_id[i.source_id]["source_id"]), i.page) for i in span.items]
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
        font(para.add_run(shown), size, bold=bold)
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
        _cover_stored_title(req.get(k)) or _clean_text(req.get(k))
        for k in ("title", "assignment_title", "question")
    )
    resolved = _cover_stored_title(title) or next((v for v in alts if v), "") or _clean_text(title)
    programme_raw = _clean_text(req.get("programme"))
    programme = (
        programme_raw
        if not programme_raw or programme_raw.casefold().startswith("programme:")
        else f"Programme: {programme_raw}"
    )
    mod = _clean_text(req.get("module")) or " ".join(
        p for p in (_clean_text(req.get("module_code")), _clean_text(req.get("module_title"))) if p
    )
    candidates = [item for item in dict.fromkeys((resolved, programme, mod)) if item]
    tp = req.get("title_page")
    if isinstance(tp, Mapping) and tp.get("registration"):
        reg = _clean_text(req.get("registration_number")) or _clean_text(req.get("student_number"))
        if reg:
            candidates.append(f"Registration number: {reg}")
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


def _sync_rendered_word_count(
    essay_id: str,
    pack: dict[str, Any],
    report: dict[str, Any],
) -> None:
    """Align manifest word_count and word-count blockers with render_word's rendered body count."""
    from essay_writer.brief.brief_checks import word_rules_for
    from essay_writer.word.gates import count_rendered_body_words
    from essay_writer.word.rewrite_baseline import rewrite_vs_opened_word, stricter_invented_max

    raw_wc = report.get("word_count")
    if not isinstance(raw_wc, dict):
        return
    rules = word_rules_for(essay_id, pack)
    exclude_cites = bool(rules.get("exclude_in_text_citations"))
    draft_record = record_from_pack(
        {
            "title": report.get("title") or pack.get("title") or "",
            "sections": list(report.get("sections") or ()),
        }
    )
    if list_written(essay_id):
        render_sources = resolve_saved_sources(essay_id, None)
    else:
        raw_sources = [
            dict(item) for item in (report.get("sources") or ()) if isinstance(item, Mapping)
        ]
        render_sources = resolve_saved_sources(essay_id, raw_sources)
    try:
        rendered_counted = count_rendered_body_words(
            draft_record,
            render_sources,
            exclude_citations=exclude_cites,
            span_renderer=_span_in_text,
        )
    except ValueError:
        return
    if rendered_counted == raw_wc.get("counted"):
        return

    wc = dict(raw_wc)
    wc["counted"] = rendered_counted
    low = wc.get("low")
    high = wc.get("high")
    blockers = [
        item
        for item in (report.get("blockers") or ())
        if not (isinstance(item, Mapping) and item.get("code") == "word-count")
    ]
    notes = [
        item
        for item in (report.get("notes") or ())
        if not (isinstance(item, Mapping) and item.get("code") == "word-count")
    ]
    if isinstance(low, int) and isinstance(high, int):
        inside = low <= rendered_counted <= high
        wc["inside"] = inside
        if not inside:
            waived = False
            if (
                essay_id
                and rendered_counted > high
                and pack.get("word_count_acknowledged") is not True
                and stricter_invented_max(essay_id, rules, high=high) is not None
            ):
                decision = rewrite_vs_opened_word(
                    essay_id,
                    "",
                    rules,
                    counted=rendered_counted,
                    high=high,
                    counter="words",
                    exclude_citations=exclude_cites,
                )
                waived = bool(decision["waive_word"] and not decision["document_still_fails"])
            if pack.get("word_count_acknowledged") is True:
                notes.append(
                    {
                        "code": "word-count",
                        "reason": "Word count sits outside the declared band. A person acknowledged that.",
                    }
                )
            elif waived:
                notes.append(
                    {
                        "code": "word-count",
                        "reason": "The opened Word file already exceeds this invented band.",
                    }
                )
            else:
                blockers.append(
                    {
                        "code": "word-count",
                        "reason": (
                            f"This draft is {rendered_counted} words. The brief allows {low}–{high}. "
                            "Shorten it, or tell me you accept this length."
                        ),
                    }
                )
    report["word_count"] = wc
    report["blockers"] = blockers
    report["notes"] = notes
    report["passed"] = not blockers


def render_word(
    draft: Mapping[str, Any], sources: Sequence[Mapping[str, Any]], requirements: Mapping[str, Any]
) -> bytes:
    """Render an essay .docx from a marker draft record, sources, and requirements."""
    if not isinstance(requirements, Mapping):
        raise ValueError("Requirements must be an object.")
    title, sections, visuals = _validate_draft(draft)
    prepared, by_lookup, cited_ids = _prepare_render_sources(sources, sections, visuals=visuals)
    catalog = HarvardCatalog.from_sources(prepared, cited_ids=cited_ids)

    excl = requirements.get("exclude_in_text_citations")
    if not isinstance(excl, bool):
        band = requirements.get("word_band")
        excl = band.get("exclude_in_text_citations") if isinstance(band, Mapping) else False
    from essay_writer.word.gates import count_rendered_sections

    counted = count_rendered_sections(
        sections,
        by_lookup,
        prepared,
        cited_ids,
        exclude_citations=excl is True,
        span_renderer=lambda span, *_rest: catalog.cite(span),
    )

    raw_layout = requirements.get("page_layout")
    layout = dict(raw_layout) if isinstance(raw_layout, Mapping) else {}
    body_pt, head_pt = int(layout.get("body_pt") or 12), int(layout.get("heading_pt") or 14)
    justify = layout.get("justify") is True

    cover = _render_cover_lines(title, sections, requirements, counted)
    document = Document()
    style_document(document, page_layout=layout, different_first_page=bool(cover))
    if not _footer_has_page(document):
        raise EmptyFooter()

    first = next((p for s in sections for p in s["paragraphs"] if p.strip()), "")
    q_txt = _clean_text(requirements.get("question"))
    mod_fb = _clean_text(requirements.get("module_code")) or _clean_text(requirements.get("module"))
    doc_t = document_title(title, q_txt, mod_fb, opening=first, fallback=WORD_TITLE_SPARE)
    document.core_properties.title = doc_t
    for idx, line in enumerate(cover):
        paragraph(document, line, center=True, size=16 if idx == 0 else 14, bold=True)
    if cover:
        document.add_page_break()

    for sec in sections:
        if sec["heading"].strip():
            level, htext = heading_parts(sec["heading"])
            cleaned_head = prose_for_surface(htext, "word")
            if cleaned_head.strip():
                hpara = document.add_heading("", level=level)
                hpara.alignment, hpara.paragraph_format.line_spacing = WD_ALIGN_PARAGRAPH.LEFT, 1.5
                _render_span_text(
                    hpara,
                    cleaned_head,
                    by_lookup,
                    prepared,
                    cited_ids,
                    head_pt,
                    bold=True,
                    catalog=catalog,
                )
        for ptext in sec["paragraphs"]:
            if not ptext.strip():
                continue
            cleaned_para = prose_for_surface(ptext, "word")
            if not cleaned_para.strip():
                continue
            if HASH_HEADING.match(cleaned_para.strip()):
                level, htext = heading_parts(cleaned_para)
                hpara = document.add_heading("", level=level)
                hpara.alignment, hpara.paragraph_format.line_spacing = WD_ALIGN_PARAGRAPH.LEFT, 1.5
                _render_span_text(
                    hpara,
                    htext,
                    by_lookup,
                    prepared,
                    cited_ids,
                    head_pt,
                    bold=True,
                    catalog=catalog,
                )
                continue
            bullet_text = _bullet_item_text(cleaned_para)
            if bullet_text is not None:
                bpara = document.add_paragraph(style="List Bullet")
                bpara.alignment = WD_ALIGN_PARAGRAPH.LEFT
                bpara.paragraph_format.line_spacing = 1.5
                _render_span_text(
                    bpara,
                    bullet_text,
                    by_lookup,
                    prepared,
                    cited_ids,
                    body_pt,
                    catalog=catalog,
                )
                continue
            para = document.add_paragraph()
            para.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY if justify else WD_ALIGN_PARAGRAPH.LEFT
            para.paragraph_format.line_spacing = 1.5
            _render_span_text(
                para,
                cleaned_para,
                by_lookup,
                prepared,
                cited_ids,
                body_pt,
                catalog=catalog,
            )

    for visual in visuals:
        paragraph(document, visual["label"], size=body_pt, bold=True)
        if visual.get("headers") is not None or visual.get("rows") is not None:
            _render_visual_table(
                document,
                visual.get("headers"),
                visual.get("rows"),
                body_pt,
                by_lookup=by_lookup,
                prepared=prepared,
                cited_ids=cited_ids,
                catalog=catalog,
            )
        if visual.get("source_line"):
            paragraph(document, visual["source_line"], size=body_pt)

    omitted_ids = {
        str(row.get("source_id") or "") for row in prepared if row.get("omit_reference") is True
    }
    listed_ids = [cid for cid in cited_ids if cid not in omitted_ids]
    if listed_ids:
        ref_h = document.add_heading("References", level=1)
        ref_h.alignment, ref_h.paragraph_format.line_spacing = WD_ALIGN_PARAGRAPH.LEFT, 1.5
        for run in ref_h.runs:
            font(run, head_pt, bold=True)
        for entry in catalog.reference_entries(listed_ids):
            cleaned = strip_word_labels(entry.text)
            if not cleaned.strip():
                continue
            para = hanging_paragraph(document)
            for piece_text, italic in entry.runs:
                piece = strip_word_labels(piece_text)
                if piece:
                    font(para.add_run(piece), body_pt, italic=italic)

    drop_stale_styles_with_effects(document)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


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
    draft_path = folder / "draft.json"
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


def _paragraph_segments(para: Any) -> list[tuple[str, Any]]:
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
    return _author_year_hits(mask_markers(chunk), ())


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
        if style_name.startswith("Heading") and para.text.strip().casefold() == "references":
            break

        rebuilt: list[str] = []
        for kind, payload in _paragraph_segments(para):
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
