"""Confirm-gated Word export. Draft writes nothing. Confirm writes .docx only."""

from __future__ import annotations

import io
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypeGuard

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Inches, Pt, RGBColor

from essay_writer.assignment_gate import assignment_requirements
from essay_writer.confirm import (
    CONFIRM,
    DRAFT,
    confirm_ready,
    now,
    phase_refusal,
    refuse,
    save_draft,
)
from essay_writer.diary import (
    _cover_stored_title,
    conclusion_chat_line,
    cover_field_rows,
    cover_lines_from_field_rows,
    layout_for,
)
from essay_writer.draft_from_review import CRITICAL_REVIEW
from essay_writer.durable import replace_bytes
from essay_writer.known_paths import guard_write_door, refuse_repo_write
from essay_writer.paths import (
    module_code,
    relative,
    sequence_number,
    sequence_write_error,
    work_dir,
)
from essay_writer.programme import STYLE_ID
from essay_writer.review_block import PERSON_BLOCK, writer_clears_left
from essay_writer.state import guard_damaged_records, load_state, save_state
from essay_writer.student_voice import (
    for_word,
    prose_for_surface,
    say,
    strip_word_labels,
)
from essay_writer.textutil import cite_sightings, prepare_word_citations, reference_parts
from essay_writer.validate import inspect_pack, pack_identity

if TYPE_CHECKING:
    from docx.document import Document as DocumentType

TOOL = "essay.pack.render_word"


def _font(run, size: int, *, bold: bool = False, italic: bool = False) -> None:
    run.font.name = "Arial"
    run.bold = bold
    run.italic = italic
    run.font.size = Pt(size)
    run.font.color.rgb = RGBColor(0, 0, 0)
    rpr = run._element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.append(rfonts)
    for attribute in ("w:ascii", "w:hAnsi", "w:cs"):
        rfonts.set(qn(attribute), "Arial")


def _page_number(paragraph) -> None:
    run = paragraph.add_run()
    _font(run, 12)
    begin = OxmlElement("w:fldChar")
    begin.set(qn("w:fldCharType"), "begin")
    instruction = OxmlElement("w:instrText")
    instruction.set(qn("xml:space"), "preserve")
    instruction.text = " PAGE "
    end = OxmlElement("w:fldChar")
    end.set(qn("w:fldCharType"), "end")
    run._r.append(begin)
    run._r.append(instruction)
    run._r.append(end)


class EmptyFooter(Exception):
    """write_docx refuses to save a file whose footer has no page field."""


def empty_footer_refusal(path) -> dict[str, object] | None:
    """Refuse a Word file whose footer has no PAGE field."""
    import zipfile

    reason = "The page number is missing. An empty footer is refused."
    try:
        xml = zipfile.ZipFile(path).read("word/footer1.xml").decode("utf-8")
    except (KeyError, OSError, zipfile.BadZipFile):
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
    A short body is stretched from those gathered files into the document word
    band before inspect. The house cover is unchanged.

    When the student supplied an outline or base prose, that structure is the
    plan: its headings and order stay, no section is lifted from the brief, and
    the body is not stretched. Only the short cites are woven in.
    """
    from essay_writer.brief_contract import pack_with_registration
    from essay_writer.late_chain import _word_pack, log_word_manifest
    from essay_writer.outline_primary import apply_outline_primary
    from essay_writer.specialists.writer import lift_missing_sections, recover_short_word_band

    prepared = pack_with_registration(essay_id, _word_pack(essay_id, pack))
    pinned = apply_outline_primary(essay_id, prepared)
    prepared = pinned["pack"]
    if pinned.get("applied") is not True:
        prepared = lift_missing_sections(essay_id, prepared)["pack"]
        prepared = recover_short_word_band(essay_id, prepared)
    report = inspect_pack(essay_id, prepared)
    from essay_writer.cite_fit import withhold_body_cites

    kept_sources, kept_sections = withhold_body_cites(
        essay_id,
        list(report.get("sources") or []),
        list(report.get("sections") or []),
    )
    report = dict(report)
    report["sources"] = kept_sources
    report["sections"] = kept_sections
    stamped = dict(report)
    from essay_writer.word_references import (
        references_markdown_lines,
        usable_word_reference_lines,
        without_withheld_reference_lines,
    )

    reference_lines = without_withheld_reference_lines(
        essay_id,
        usable_word_reference_lines(list(report.get("sources") or []), prepared, essay_id),
        list(report.get("sources") or []),
    )
    stamped["references"] = reference_lines
    if references_markdown_lines(prepared):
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
    return f"Essay-writer/{module}/sequences/{number}/output/{essay_id}.docx"


def _validation_stamp(record: object) -> dict[str, object] | None:
    if not isinstance(record, dict):
        return None
    return {
        "ok": bool(record.get("ok")),
        "files": record.get("files") or {},
        "confirmed_at": record.get("confirmed_at"),
    }


def _style_document(
    document: DocumentType,
    essay_id: str | None = None,
    *,
    page_layout: Mapping[str, Any] | None = None,
) -> None:
    layout = (
        dict(page_layout) if page_layout is not None else (layout_for(essay_id) if essay_id else {})
    )
    normal = document.styles["Normal"]
    normal.font.name = "Arial"
    normal.font.size = Pt(int(layout.get("body_pt") or 12))
    normal.font.color.rgb = RGBColor(0, 0, 0)
    section = document.sections[0]
    section.page_width = Inches(8.5)
    section.page_height = Inches(11)
    if layout.get("margin_cm"):
        margin: Cm | Inches = Cm(float(layout["margin_cm"]))
    else:
        margin = Inches(1)
    section.left_margin = margin
    section.right_margin = margin
    section.top_margin = margin
    section.bottom_margin = margin
    footer = section.footer.paragraphs[0]
    if layout.get("page_number") == "right":
        footer.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    else:
        footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _page_number(footer)
    document.core_properties.author = ""
    document.core_properties.last_modified_by = ""
    document.core_properties.comments = ""
    document.core_properties.category = ""


_HASH_HEADING = re.compile(r"^(#{1,6})\s+(.*\S)\s*$")


def _heading_parts(text: str) -> tuple[int, str]:
    match = _HASH_HEADING.match(text.strip())
    if match is None:
        return 1, text.strip()
    return min(len(match.group(1)), 3), match.group(2).strip()


def docx_temp(path: Path) -> Path:
    """The one temporary name for a Word file that is still being written."""
    return Path(path).with_suffix(".docx.tmp")


def save_docx(path: Path, document) -> None:
    """Write a Word file to a temp file, fsync it, then replace the destination."""
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = docx_temp(destination)
    document.save(str(temporary))
    data = temporary.read_bytes()
    temporary.unlink()
    replace_bytes(destination, data)


def _paragraph(
    document: DocumentType,
    text: str,
    *,
    center: bool = False,
    justify: bool = False,
    size: int = 12,
    bold: bool = False,
    clean: bool = True,
):
    cleaned = prose_for_surface(text, "word") if clean else text
    if not isinstance(cleaned, str) or not cleaned.strip():
        return None
    if center:
        alignment = WD_ALIGN_PARAGRAPH.CENTER
    elif justify:
        alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    else:
        alignment = WD_ALIGN_PARAGRAPH.LEFT
    paragraph = document.add_paragraph()
    paragraph.alignment = alignment
    paragraph.paragraph_format.line_spacing = 1.5
    run = paragraph.add_run(cleaned)
    _font(run, size, bold=bold)
    return paragraph


def _hanging_paragraph(document: DocumentType):
    paragraph = document.add_paragraph()
    paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT
    paragraph.paragraph_format.line_spacing = 1.5
    paragraph.paragraph_format.left_indent = Inches(0.5)
    paragraph.paragraph_format.first_line_indent = Inches(-0.5)
    return paragraph


def _add_heading(
    document: DocumentType,
    text: str,
    *,
    level: int = 1,
    size: int = 14,
    clean: bool = True,
):
    level, title = _heading_parts(text) if level == 1 else (level, text.strip())
    heading = document.add_heading(for_word(title) if clean else title, level=level)
    heading.alignment = WD_ALIGN_PARAGRAPH.LEFT
    heading.paragraph_format.line_spacing = 1.5
    for run in heading.runs:
        _font(run, size, bold=True)
    return heading


def _write_body(
    document: DocumentType, text: str, *, justify: bool, heading_size: int = 14
) -> None:
    if not text.strip():
        return
    for line in text.splitlines():
        if not line.strip():
            continue
        match = _HASH_HEADING.match(line.strip())
        if match:
            _add_heading(document, line, level=1, size=heading_size)
            continue
        _paragraph(document, line, justify=justify)


WORD_TITLE_LIMIT = 255
WORD_TITLE_SPARE = "Essay"


def _flat_title(value: object) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(strip_word_labels(value).split())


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
        heading = _flat_title(section.get("heading"))
        if heading.casefold() == "references":
            continue
        if len(heading) > WORD_TITLE_LIMIT:
            return heading
        body = section.get("body")
        if not isinstance(body, str):
            continue
        for line in body.splitlines():
            flat = _flat_title(line)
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
        if not dropped and _flat_title(line) == opening:
            dropped = True
            continue
        kept.append(line)
    return kept


def document_title(
    stored: object = "",
    *candidates: object,
    opening: str = "",
    fallback: str = "",
) -> str:
    """A Word document title of at most 255 characters.

    The short title already stored on the Word file is kept when it is not
    the opening paragraph and it is at most 255 characters. A later candidate
    is skipped on the same terms. The caller passes a real stored pack or
    report title before the assessment id. The opening is never the title.
    """
    banned = _flat_title(opening)

    def usable(value: object, *, reject_opening: bool) -> str:
        from essay_writer.model_contract import ContractRefusal, parse_word_title

        text = _flat_title(value)
        parsed = parse_word_title(
            text,
            opening=banned if reject_opening else "",
            limit=WORD_TITLE_LIMIT,
        )
        if isinstance(parsed, ContractRefusal):
            return ""
        return parsed.text

    chosen = usable(stored, reject_opening=True)
    if chosen:
        return chosen
    for candidate in candidates:
        chosen = usable(candidate, reject_opening=True)
        if chosen:
            return chosen
    spare = _flat_title(fallback)
    if not spare or len(spare) > WORD_TITLE_LIMIT or (banned and spare == banned):
        from essay_writer.incident import note

        note(
            "word-title-spare",
            severity="info",
            disposition="fallback",
            tool="word",
            step="title",
        )
        spare = WORD_TITLE_SPARE
    return spare[:WORD_TITLE_LIMIT]


def _title_and_opening(path: Path) -> tuple[str, str]:
    """Document title and first paragraph already stored on a Word file."""
    import zipfile

    from docx.opc.exceptions import PackageNotFoundError

    if not path.is_file():
        return "", ""
    try:
        document = Document(str(path))
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, PackageNotFoundError):
        return "", ""
    raw = document.core_properties.title
    stored = raw if isinstance(raw, str) else ""
    opening = ""
    for paragraph in document.paragraphs:
        flat = _flat_title(paragraph.text)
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
    if len(_flat_title(file_opening)) > WORD_TITLE_LIMIT:
        opening = file_opening
    else:
        opening = section_opening
    if stored and _flat_title(stored) == _flat_title(opening):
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
    from essay_writer.context_fit import student_review_text

    prose = student_review_text(prose)
    document = Document()
    _style_document(document)
    document.core_properties.title = document_title("Critical review", fallback="Critical review")
    document.core_properties.author = ""
    document.core_properties.last_modified_by = ""
    if prose:
        for line in prose.splitlines():
            if not line.strip():
                continue
            _paragraph(document, line.rstrip(), justify=True, clean=False)
    save_docx(path, document)


def write_docx(
    essay_id: str,
    pack: dict[str, Any],
    report: dict[str, Any],
    path,
    *,
    product_log: bool = True,
    saved_draft_lines: list[str] | None = None,
) -> None:
    from essay_writer.brief_contract import pack_with_registration

    pack = pack_with_registration(essay_id, pack)
    printed_sources, printed_sections = prepare_word_citations(
        essay_id, list(report["sources"]), list(report["sections"])
    )
    refuse_repo_write(Path(path))
    from essay_writer.specialists.writer import body_is_justified

    justify = body_is_justified(essay_id)

    layout = layout_for(essay_id)
    heading_size = int(layout.get("heading_pt") or 14)
    document = Document()
    _style_document(document, essay_id)
    if not _footer_has_page(document):
        raise EmptyFooter()
    document.core_properties.title = _word_document_title(essay_id, pack, report, Path(path))
    stored_cover = report.get("cover")
    lines = stored_cover if isinstance(stored_cover, list) else cover_lines(essay_id, pack, report)
    lines = _cover_without_opening(lines, printed_sections)
    for index, line in enumerate(lines):
        _paragraph(document, line, center=True, size=16 if index == 0 else 14, bold=True)
    document.add_page_break()
    for section in printed_sections:
        _add_heading(document, str(section["heading"]), size=heading_size)
        _write_body(document, section["body"], justify=justify, heading_size=heading_size)
    for visual in list(report["figures"]) + list(report["tables"]):
        _paragraph(document, visual["label"], bold=True)
        if visual.get("source_line"):
            _paragraph(document, visual["source_line"])
    reference_heading = document.add_heading("References", level=1)
    reference_heading.alignment = WD_ALIGN_PARAGRAPH.LEFT
    for run in reference_heading.runs:
        _font(run, heading_size, bold=True)
    from essay_writer.word_references import (
        references_markdown_lines,
        styled_reference_runs,
        without_withheld_reference_lines,
    )

    if saved_draft_lines:
        markdown_lines = [
            line.strip() for line in saved_draft_lines if isinstance(line, str) and line.strip()
        ]
    else:
        markdown_lines = without_withheld_reference_lines(
            essay_id,
            references_markdown_lines(pack),
            printed_sources,
        )

    if markdown_lines:
        for line in markdown_lines:
            cleaned = strip_word_labels(line)
            if not cleaned.strip():
                continue
            paragraph = _hanging_paragraph(document)
            for text, italic in styled_reference_runs(cleaned, printed_sources):
                piece = strip_word_labels(text)
                if not piece:
                    continue
                run = paragraph.add_run(piece)
                _font(run, 12, italic=italic)
    else:
        for source in printed_sources:
            if not isinstance(source, dict):
                continue
            parts = reference_parts(source)
            if not "".join(text for text, _italic in parts).strip():
                continue
            paragraph = _hanging_paragraph(document)
            for text, italic in parts:
                run = paragraph.add_run(strip_word_labels(text))
                _font(run, 12, italic=italic)
    save_docx(path, document)
    from essay_writer.late_chain import log_word_docx_written

    log_word_docx_written(essay_id, pack, report, lines, path, product_log=product_log)


def saved_first_draft_text(essay_id: str) -> str | None:
    """Final stage 5 look, when that stage was saved. A working note is not saved."""
    from essay_writer.stage_note import _note_look
    from essay_writer.stage_state import _note_path, load_pointer

    pointer = load_pointer(essay_id)
    if "5" not in (pointer.get("saved") or []):
        return None
    try:
        path = _note_path(essay_id, "5")
    except KeyError:
        return None
    if not path.is_file():
        return None
    raw = path.read_text(encoding="utf-8")
    status_head = raw.split("## ", 1)[0]
    if "Status: final" not in status_head or "## Final look\n\n" not in raw:
        return None
    look = _note_look(essay_id, "5")
    if not isinstance(look, str) or not look.strip():
        return None
    return look


def intact_saved_first_draft(essay_id: str) -> str | None:
    """Saved stage 5 look that is still readable and inside a stated word band."""
    from essay_writer.specialists.writer import (
        first_draft_below_minimum,
        first_draft_unreadable,
    )

    look = saved_first_draft_text(essay_id)
    if look is None:
        return None
    if first_draft_unreadable(look) is not None:
        return None
    if first_draft_below_minimum(essay_id, look) is not None:
        return None
    return look


def _cover_counted_words(docx_bytes: bytes) -> int:
    """Read the Counted words cover line written by render_word."""
    for paragraph in Document(io.BytesIO(docx_bytes)).paragraphs:
        text = paragraph.text.strip()
        if text.startswith("Counted words:"):
            tail = text.split(":", 1)[1].strip()
            if tail.isdigit():
                return int(tail)
    return 0


def write_first_draft_word(essay_id: str) -> dict[str, object]:
    """Write the first-draft Word file and draft record from the intact saved draft.

    A later rewrite is not read. A missing, broken, or short draft writes nothing.
    An existing file is left as it is.
    """
    from essay_writer.draft_record import record_from_pack, resolve_saved_sources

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


def _reviewer_holds_word(
    essay_id: str, stage: str | None, planned: str, identity: str
) -> dict[str, object] | None:
    """The reviewer refusal for stage 6 or 9, or nothing when the write may continue."""
    if stage == "9":
        from essay_writer.specialists.eqr import submit_pass_unlocked

        submit = submit_pass_unlocked(essay_id)
        if submit.get("unlocked") is not True:
            from essay_writer.specialists.grok_bot import attach_eqr_first_run_speech

            return attach_eqr_first_run_speech(
                refuse(
                    "eqr",
                    f"The references confirm is waiting on the reviewer. {PERSON_BLOCK}",
                    writer_clears_left=writer_clears_left(),
                    submit_pass=submit.get("reason") or "",
                    path=planned,
                    pack_digest=identity,
                    stage=stage,
                    eqr=submit.get("eqr") or "missing",
                )
            )
    elif stage == "6":
        from essay_writer.specialists.eqr import eqr_verdict

        verdict = eqr_verdict(essay_id, stage)
        if verdict != "PASS":
            from essay_writer.specialists.grok_bot import attach_eqr_first_run_speech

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
    return None


def _visual_entries(items: object) -> list[dict[str, str]]:
    """Copy validated figure or table entries as label/source_line dicts."""
    if not _is_seq(items):
        return []
    entries: list[dict[str, str]] = []
    for item in items:
        if not isinstance(item, Mapping):
            continue
        label = item.get("label")
        if not isinstance(label, str) or not label.strip():
            continue
        entry: dict[str, str] = {"label": label.strip()}
        source_line = item.get("source_line")
        if isinstance(source_line, str) and source_line.strip():
            entry["source_line"] = source_line.strip()
        entries.append(entry)
    return entries


def _draft_has_markers(draft: Mapping[str, Any]) -> bool:
    """True when any section heading or paragraph carries a source marker."""
    from essay_writer.draft_record import read_markers

    for section in draft.get("sections") or ():
        if not isinstance(section, Mapping):
            continue
        head = section.get("heading")
        if isinstance(head, str) and "@S" in head and read_markers(head)[0]:
            return True
        for para in section.get("paragraphs") or ():
            if isinstance(para, str) and "@S" in para and read_markers(para)[0]:
                return True
    return False


@guard_damaged_records
def essay_pack_render_word(
    essay_id: str,
    pack: dict[str, Any],
    confirmPhase: str | None = None,
    stage: str | None = None,
) -> dict[str, object]:
    id_error = sequence_write_error(essay_id)
    if id_error:
        return refuse("essay-id", id_error)
    phase = phase_refusal(confirmPhase)
    if phase:
        return phase

    blocked = guard_write_door(work_dir(essay_id))
    if blocked:
        return blocked
    if not isinstance(pack, dict):
        return refuse(
            "pack",
            "The draft was not sent in a form I can read.",
            next="Send the draft again.",
        )
    if pack.get("format", "docx") != "docx":
        return refuse(
            "word-only",
            "Word .docx is the only output. PDF is refused.",
            wrote=False,
            next="Send a Word .docx file.",
        )
    from essay_writer.citation_list import (
        list_written,
        load_citation_list,
        writer_sources_lines,
    )
    from essay_writer.writer_markers import check_writer_pack

    written = list_written(essay_id)
    listed_entries = load_citation_list(essay_id)["entries"] if written else []
    saved_sources = writer_sources_lines(essay_id) if written else []
    marker_issue = check_writer_pack(
        pack,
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
    from essay_writer.brief_contract import student_fields_label, word_contract_refusal
    from essay_writer.validate import _pack_assignment_text

    pack, report = word_manifest(essay_id, pack)
    blocked_contract = word_contract_refusal(essay_id, pack, report)
    if blocked_contract:
        blocked_contract["path"] = _planned(essay_id)
        return blocked_contract
    from essay_writer.specialists.writer import accept_draft

    blocked_gate = accept_draft(essay_id, _pack_assignment_text(pack))
    if blocked_gate:
        return blocked_gate
    if stage is not None and stage not in {"6", "7", "9"}:
        return refuse(
            "stage",
            "Word stage is 6 for the first Word file, 7 after the questions and edits, "
            "or 9 for the references confirm.",
        )
    if stage == "7":
        from essay_writer.stage7 import stage7_edited

        if not stage7_edited(essay_id):
            return refuse("stage", "Ask, then edit from the answers, before this Word save.")
    hard = [
        item
        for item in report["blockers"]
        if item["code"]
        in {
            "invent-forbid",
            "cross-essay",
            "word-only",
            "measurement",
            "title-page",
            "named-parts",
            "brief-mapping",
            CRITICAL_REVIEW,
        }
    ]
    identity = pack_identity(essay_id, pack)
    state = load_state(essay_id)
    validation = (state.get("validations") or {}).get(identity)
    payload = {"essay_id": essay_id, "pack": pack, "format": "docx"}
    if stage is not None:
        payload["stage"] = stage
    fingerprint = {
        "files": report["files"],
        "research": report["research"],
        "validation": _validation_stamp(validation),
    }
    planned = _planned(essay_id)
    body: dict[str, Any] = {
        "ok": not hard,
        "essay_id": essay_id,
        "confirmPhase": confirmPhase,
        "wrote": False,
        "stored": False,
        "format": "docx",
        "path": planned,
        "pack_digest": identity,
        "passed": report["passed"],
        "blockers": report["blockers"],
        "notes": report["notes"],
        "cover": (
            report["cover"]
            if isinstance(report.get("cover"), list)
            else cover_lines(essay_id, pack, report)
        ),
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
    if hard:
        body["refused"] = hard[0]["code"]
        reason = hard[0]["reason"]
        body["reason"] = say(reason) if isinstance(reason, str) else reason
        return body
    if stage in {"6", "9"}:
        from essay_writer.gates import evaluate_gates
        from essay_writer.specialists.eqr import eqr_verdict

        gate_report = evaluate_gates(essay_id, pack)
        body["gates"] = {"passed": gate_report["passed"], "gates": gate_report["gates"]}
        body["plagiarism"] = gate_report["plagiarism"]
        flagged = gate_report.get("questionable_citations")
        if isinstance(flagged, list) and flagged:
            body["questionable_citations"] = flagged
        if stage == "9":
            from essay_writer.specialists.eqr import submit_pass_unlocked

            submit = submit_pass_unlocked(essay_id)
            body["eqr"] = submit.get("eqr") or "missing"
            body["submit_pass"] = submit.get("reason") or ""
        else:
            body["eqr"] = eqr_verdict(essay_id, stage) or "missing"
        if not gate_report["plagiarism"]["passed"]:
            body["ok"] = False
            code = gate_report["plagiarism"].get("code")
            body["refused"] = code if isinstance(code, str) and code.strip() else "unquoted-exact"
            reason = gate_report["plagiarism"]["reason"]
            body["reason"] = say(reason) if isinstance(reason, str) else reason
            return body
        if not gate_report["passed"]:
            body["ok"] = False
            body["refused"] = "gates"
            body["reason"] = say("Mechanical gates 1–11 did not pass. Word was not written.")
            return body
    if confirmPhase == DRAFT:
        body["ok"] = True
        body["digest"] = save_draft(essay_id, TOOL, payload, fingerprint)
        if stage in {"6", "9"} and body.get("eqr") != "PASS":
            pending = "first Word file" if stage == "6" else "references confirm"
            body["writer_clears_left"] = writer_clears_left()
            body["next"] = say(f"The {pending} is not written yet. {PERSON_BLOCK}")
            from essay_writer.specialists.grok_bot import attach_eqr_first_run_speech

            attach_eqr_first_run_speech(body)
        else:
            body["next"] = say("No file has been written yet. Say yes to keep this step.")
        if stage is None:
            from essay_writer.late_chain import quiet_word_step

            return quiet_word_step(body, pack)
        return body
    ready = confirm_ready(essay_id, TOOL, payload, fingerprint)
    if ready.get("ok") is False:
        ready["confirmPhase"] = CONFIRM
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
            "Validate this draft, show it, then confirm, before Word confirm. "
            "A changed draft needs both steps again.",
            path=planned,
            pack_digest=identity,
        )
    if (validation.get("files") or {}) != report["files"]:
        return refuse(
            "confirm",
            "Gathered files changed after validation. Fresh validate draft required.",
            path=planned,
            pack_digest=identity,
            next="Ask me to validate again, then save.",
        )
    held = _reviewer_holds_word(essay_id, stage, planned, identity)
    if held is not None:
        return held
    if stage == "9":
        # References confirm only: one look-up for a specialist source class the
        # brief names and the gathered files do not. A hit is reported, never
        # added. Finish does not run this look-up again.
        from essay_writer.mark_fit import final_specialist_lookup

        lookup_state = load_state(essay_id)
        attempt = final_specialist_lookup(essay_id, pack, identity=identity, state=lookup_state)
        if attempt.get("attempted"):
            if not attempt.get("reused"):
                save_state(essay_id, lookup_state)
            body["specialist_lookup"] = attempt
            body["notes"] = list(body.get("notes") or []) + [
                {"code": "mark-fit-source", "reason": str(attempt.get("note") or "")}
            ]
    target = work_dir(essay_id) / "output" / f"{essay_id}.docx"
    from essay_writer.draft_record import record_from_pack, resolve_saved_sources

    draft_record = record_from_pack(pack)
    use_render_word = _draft_has_markers(draft_record)
    try:
        if use_render_word:
            from essay_writer.cite_fit import withhold_body_cites

            figures = _visual_entries(report.get("figures"))
            if figures:
                draft_record["figures"] = figures
            tables = _visual_entries(report.get("tables"))
            if tables:
                draft_record["tables"] = tables
            if written:
                base_sources = resolve_saved_sources(essay_id, None)
            else:
                kept_map = {
                    str(item.get("locator") or item.get("id") or ""): dict(item)
                    for item in (report.get("sources") or ())
                    if isinstance(item, Mapping)
                }
                raw_sources: list[dict[str, Any]] = []
                for item in pack.get("sources") or ():
                    if not isinstance(item, Mapping):
                        continue
                    key = str(item.get("locator") or item.get("id") or "")
                    raw_sources.append(kept_map.get(key, dict(item)))
                base_sources = resolve_saved_sources(essay_id, raw_sources)
            sources_arg: list[object] = list(base_sources)
            kept_for_refs, _ = withhold_body_cites(essay_id, sources_arg, [])
            kept_ids = {id(item) for item in kept_for_refs}
            render_sources = [
                {**source, "omit_reference": True} if id(source) not in kept_ids else dict(source)
                for source in base_sources
            ]
            save_draft_word_pair(
                essay_id,
                draft_record,
                render_sources,
                assignment_requirements(essay_id),
            )
        else:
            write_docx(essay_id, pack, report, target)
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
        if not use_render_word and target.is_file():
            target.unlink()
        return refuse(
            "footer",
            "The page number is missing. An empty footer is refused.",
            path=planned,
            wrote=False,
            stored=False,
            next="Add the page number, then save the Word file again.",
        )
    if stage in {"7", "9"}:
        from essay_writer.stage7 import rewrite_first_draft_md

        rewrite_first_draft_md(essay_id, target)
        body["draft_note_rewritten"] = True
    if stage == "7":
        body["file_work"] = "cursor"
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
    body["digest"] = ready["digest"]
    from essay_writer.assignment_handoff import attach_word_chat

    attach_word_chat(body, target)
    body["next"] = say(
        "Word is written. A later change goes through revise, then validation and Word again."
    )
    if stage is None:
        from essay_writer.late_chain import quiet_word_step

        body = quiet_word_step(body, pack)
    return attach_conclusion_chat(body, pack)


def _clean_text(v: object) -> str:
    return str(v).strip() if isinstance(v, (int, str)) and not isinstance(v, bool) else ""


def _is_seq(v: object) -> TypeGuard[Sequence[Any]]:
    return isinstance(v, Sequence) and not isinstance(v, (str, bytes))


def _validate_draft(draft: object) -> tuple[str, list[dict[str, Any]], list[dict[str, str]]]:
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
    visuals: list[dict[str, str]] = []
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
            entry = {"label": label}
            src_line = item.get("source_line")
            if isinstance(src_line, str) and src_line.strip():
                entry["source_line"] = src_line.strip()
            visuals.append(entry)
    return title.strip(), sections, visuals


def _prepare_render_sources(
    sources: object, sections: Sequence[Mapping[str, Any]]
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]], list[str]]:
    from essay_writer.draft_record import read_markers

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
    for sec in sections:
        head = str(sec.get("heading") or "")
        for text in ([head] if head.strip() else []) + list(sec.get("paragraphs") or ()):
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
                    canon = _clean_text(src.get("source_id"))
                    if not canon:
                        raise ValueError(f"{item.source_id}: missing source id.")
                    if canon not in seen:
                        seen.add(canon)
                        cited.append(canon)
    return prepared, by_lookup, cited


def _span_in_text(span: Any, by_id: Mapping[str, Any], sources: Any, cited: Sequence[str]) -> str:
    from essay_writer.harvard import in_text

    mk = [
        {"source_id": str(by_id[i.source_id]["source_id"]), "form": span.form, "page": i.page}
        for i in span.items
    ]
    return in_text(mk, sources, cited)


def _render_span_text(
    para: Any,
    text: str,
    by_id: Mapping[str, Any],
    sources: Any,
    cited: Sequence[str],
    size: int,
    bold: bool = False,
) -> None:
    from essay_writer.draft_record import read_markers

    spans, broken = read_markers(text)
    if broken:
        raise ValueError(f"Unreadable citation marker: {broken[0]}")
    q = lambda s: s.replace('"', '\\"')  # noqa: E731
    cursor = 0
    for span in spans:
        if span.start > cursor:
            _font(para.add_run(text[cursor : span.start]), size, bold=bold)
        shown = _span_in_text(span, by_id, sources, cited)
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
        _font(para.add_run(shown), size, bold=bold)
        end_el = OxmlElement("w:fldChar")
        end_el.set(qn("w:fldCharType"), "end")
        para.add_run()._r.append(end_el)
        cursor = span.end
    if cursor < len(text):
        _font(para.add_run(text[cursor:]), size, bold=bold)


def _render_cover_lines(
    title: str, sections: Sequence[Mapping[str, Any]], req: Mapping[str, Any], counted: int
) -> list[str]:
    """Cover lines from requirements: title, module, and counted words (never a student name)."""
    alts = (_clean_text(req.get(k)) for k in ("title", "assignment_title", "question"))
    resolved = title or next((v for v in alts if v), "")
    mod = _clean_text(req.get("module")) or " ".join(
        p for p in (_clean_text(req.get("module_code")), _clean_text(req.get("module_title"))) if p
    )
    candidates = [item for item in dict.fromkeys((resolved, mod)) if item]
    tp = req.get("title_page")
    if isinstance(tp, Mapping) and tp.get("registration"):
        reg = _clean_text(req.get("registration_number")) or _clean_text(req.get("student_number"))
        if reg:
            candidates.append(f"Registration number: {reg}")
    candidates.append(f"Counted words: {counted}")
    sec_dicts = [
        {"heading": str(s.get("heading") or ""), "body": "\n".join(s.get("paragraphs") or ())}
        for s in sections
    ]
    return _cover_without_opening(candidates, sec_dicts)


def render_word(
    draft: Mapping[str, Any], sources: Sequence[Mapping[str, Any]], requirements: Mapping[str, Any]
) -> bytes:
    """Render an essay .docx from a marker draft record, sources, and requirements."""
    from essay_writer.draft_record import _WORD, read_markers

    if not isinstance(requirements, Mapping):
        raise ValueError("Requirements must be an object.")
    title, sections, visuals = _validate_draft(draft)
    prepared, by_lookup, cited_ids = _prepare_render_sources(sources, sections)

    excl = requirements.get("exclude_in_text_citations")
    if not isinstance(excl, bool):
        band = requirements.get("word_band")
        excl = band.get("exclude_in_text_citations") if isinstance(band, Mapping) else False
    counted = 0
    for sec in sections:
        for para in sec["paragraphs"]:
            spans, _ = read_markers(para)
            rendered = para
            for span in reversed(spans):
                rep = " " if excl is True else _span_in_text(span, by_lookup, prepared, cited_ids)
                rendered = rendered[: span.start] + rep + rendered[span.end :]
            counted += len(_WORD.findall(rendered))

    raw_layout = requirements.get("page_layout")
    layout = dict(raw_layout) if isinstance(raw_layout, Mapping) else {}
    body_pt, head_pt = int(layout.get("body_pt") or 12), int(layout.get("heading_pt") or 14)
    justify = layout.get("justify") is True

    document = Document()
    _style_document(document, page_layout=layout)
    if not _footer_has_page(document):
        raise EmptyFooter()

    cover = _render_cover_lines(title, sections, requirements, counted)
    first = next((p for s in sections for p in s["paragraphs"] if p.strip()), "")
    q_txt = _clean_text(requirements.get("question"))
    mod_fb = _clean_text(requirements.get("module_code")) or _clean_text(requirements.get("module"))
    doc_t = document_title(title, q_txt, mod_fb, opening=first, fallback=WORD_TITLE_SPARE)
    document.core_properties.title = doc_t
    for idx, line in enumerate(cover):
        _paragraph(document, line, center=True, size=16 if idx == 0 else 14, bold=True)
    if cover:
        document.add_page_break()

    for sec in sections:
        if sec["heading"].strip():
            level, htext = _heading_parts(sec["heading"])
            hpara = document.add_heading("", level=level)
            hpara.alignment, hpara.paragraph_format.line_spacing = WD_ALIGN_PARAGRAPH.LEFT, 1.5
            _render_span_text(hpara, htext, by_lookup, prepared, cited_ids, head_pt, bold=True)
        for ptext in sec["paragraphs"]:
            if not ptext.strip():
                continue
            para = document.add_paragraph()
            para.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY if justify else WD_ALIGN_PARAGRAPH.LEFT
            para.paragraph_format.line_spacing = 1.5
            _render_span_text(para, ptext, by_lookup, prepared, cited_ids, body_pt)

    for visual in visuals:
        _paragraph(document, visual["label"], size=body_pt, bold=True)
        if visual.get("source_line"):
            _paragraph(document, visual["source_line"], size=body_pt)

    omitted_ids = {
        str(row.get("source_id") or "") for row in prepared if row.get("omit_reference") is True
    }
    listed_ids = [cid for cid in cited_ids if cid not in omitted_ids]
    if listed_ids:
        from essay_writer.harvard import reference_list
        from essay_writer.word_references import styled_reference_runs

        ref_h = document.add_heading("References", level=1)
        ref_h.alignment, ref_h.paragraph_format.line_spacing = WD_ALIGN_PARAGRAPH.LEFT, 1.5
        for run in ref_h.runs:
            _font(run, head_pt, bold=True)
        for line in reference_list(listed_ids, prepared):
            cleaned = strip_word_labels(line)
            if not cleaned.strip():
                continue
            para = _hanging_paragraph(document)
            for piece_text, italic in styled_reference_runs(cleaned, list(prepared)):
                piece = strip_word_labels(piece_text)
                if piece:
                    _font(para.add_run(piece), body_pt, italic=italic)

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
_PAREN_CITE_FALLBACK = re.compile(r"^\(.+,\s*\d{4}[a-z]?(?:,\s*pp?\.\s*[^)]+)?\)$")
_NARRATIVE_PAGE_RE = re.compile(
    r"\b[A-Z][A-Za-z'’\-]+(?:\s+(?:and|&)\s+[A-Z][A-Za-z'’\-]+)?"
    r"(?:\s+et\s+al\.?)?\s+\(\s*\d{4}[a-z]?,\s*pp?\.\s*[0-9]+(?:\s*[-–—]\s*[0-9]+)?\s*\)"
)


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
    if isinstance(docx, (bytes, bytearray)):
        return Document(io.BytesIO(bytes(docx)))
    if isinstance(docx, (Path, str)):
        return Document(str(docx))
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
    found: list[str] = []
    for row in cite_sightings(chunk):
        if row.status == "reads":
            found.append(row.surface)
        elif (
            row.status == "misses"
            and row.kind == "bracket"
            and _PAREN_CITE_FALLBACK.fullmatch(row.surface)
        ):
            found.append(row.surface)
    for match in _NARRATIVE_PAGE_RE.finditer(chunk):
        hit = match.group(0)
        if hit not in found:
            found.append(hit)
    return found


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

    for para_idx, para in enumerate(document.paragraphs):
        style_name = ""
        if para.style is not None and getattr(para.style, "name", None):
            style_name = str(para.style.name)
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
