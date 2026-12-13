"""Single-document 1-page Microsoft Word writing-sheet generator and extractor.

Students can type or use Microsoft Word's Dictate button directly beneath each
section's shaded guide block, save the ``writing-sheet.docx`` file, and hand it
back so their prose is extracted intact under the original section headings.
"""

from __future__ import annotations

import io
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

from essay_writer.student_voice import prose_for_surface
from essay_writer.word.docx_primitives import (
    DOCX_OPEN_ERRORS,
    MAX_DOCX_TEXT_CHARS,
    add_heading,
    document_title,
    docx_style_names,
    drop_stale_styles_with_effects,
    font,
    open_docx_safe,
    paragraph,
    paragraph_style_name,
    save_docx,
    style_document,
    validate_docx_archive,
)
from essay_writer.workspace.known_paths import refuse_repo_write
from essay_writer.workspace.paths import work_dir

if TYPE_CHECKING:
    from docx.document import Document as DocumentType

WRITING_SHEET_NAME = "writing-sheet.docx"

INSTRUCTIONS_START_MARKER = "[Instructions]"
INSTRUCTIONS_END_MARKER = "[End instructions]"
GUIDE_START_MARKER = "[Section guide]"
GUIDE_END_MARKER = "[End section guide]"
DRAFT_LABEL = "Your draft:"
DRAFT_PLACEHOLDER = "[Type or click Dictate here to write this section.]"

_INSTRUCTIONS_FILL = "EEF3F8"
_INSTRUCTIONS_BORDER = "4A6FA5"
_GUIDE_FILL = "F2F4F7"
_GUIDE_BORDER = "9AA5B1"
_MUTED_RGB = RGBColor(0x4A, 0x55, 0x68)
_PLACEHOLDER_RGB = RGBColor(0x6B, 0x72, 0x80)

_BANNED_TERMS = re.compile(
    r"\b(?:gptzero|zerogpt|turnitin|grammarly|humanizer|quillbot|copyleaks|originality\.ai|ai-score)\b"
    r"|detector\s*%",
    re.IGNORECASE,
)
_MULTI_SPACE = re.compile(r"[ \t]{2,}")
_SPACE_BEFORE_PUNCT = re.compile(r" +([.,;:])")
_LEADING_HASHES = re.compile(r"^#{1,6}\s+")


def _clean_text(value: object) -> str:
    """Clean caller-supplied text for the student-facing Word writing sheet."""
    if not isinstance(value, str):
        return ""
    cleaned = prose_for_surface(value, "word")
    cleaned = _BANNED_TERMS.sub("", cleaned)
    cleaned = _MULTI_SPACE.sub(" ", cleaned)
    cleaned = _SPACE_BEFORE_PUNCT.sub(r"\1", cleaned)
    return cleaned.strip()


def _format_word_target(raw: object) -> str:
    if isinstance(raw, bool):
        return ""
    if isinstance(raw, int):
        return f"~{raw} words" if raw > 0 else ""
    if isinstance(raw, str):
        return _clean_text(raw)
    return ""


def _coerce_lines(raw: object) -> list[str]:
    if isinstance(raw, str):
        cleaned = _clean_text(raw)
        return [cleaned] if cleaned else []
    if isinstance(raw, Sequence) and not isinstance(raw, (bytes, bytearray)):
        lines: list[str] = []
        for item in raw:
            cleaned = _clean_text(item)
            if cleaned:
                lines.append(cleaned)
        return lines
    return []


def _format_source_tags(raw: object) -> list[str]:
    items = _coerce_lines(raw)
    tags: list[str] = []
    seen: set[str] = set()
    for item in items:
        token = item.strip().strip("[]").strip()
        if not token:
            continue
        if not token.startswith("@"):
            token = f"@{token}"
        key = token.casefold()
        if key not in seen:
            seen.add(key)
            tags.append(token)
    return tags


def _apply_box_shading(para: Any, *, fill: str, border_color: str) -> None:
    """Add OOXML left border and background shading in strict CT_PPrBase order."""
    p_pr = para._p.get_or_add_pPr()
    p_bdr = OxmlElement("w:pBdr")
    left = OxmlElement("w:left")
    left.set(qn("w:val"), "single")
    left.set(qn("w:sz"), "12")
    left.set(qn("w:space"), "6")
    left.set(qn("w:color"), border_color)
    p_bdr.append(left)
    p_pr.append(p_bdr)

    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    p_pr.append(shd)


def _add_box_paragraph(
    document: DocumentType,
    text: str,
    *,
    fill: str,
    border_color: str,
    size: int = 9,
    italic: bool = True,
    bold: bool = False,
    color: RGBColor = _MUTED_RGB,
    space_before: float = 0,
    space_after: float = 1,
) -> Any:
    para = document.add_paragraph()
    _apply_box_shading(para, fill=fill, border_color=border_color)
    para.alignment = WD_ALIGN_PARAGRAPH.LEFT
    para.paragraph_format.line_spacing = 1.1
    para.paragraph_format.space_before = Pt(space_before)
    para.paragraph_format.space_after = Pt(space_after)
    para.paragraph_format.left_indent = Inches(0.12)
    run = para.add_run(text)
    font(run, size, bold=bold, italic=italic)
    run.font.color.rgb = color
    return para


def _add_top_instructions(
    document: DocumentType,
    *,
    word_target: str | None,
    voice_hint: str | None,
) -> None:
    _add_box_paragraph(
        document,
        INSTRUCTIONS_START_MARKER,
        fill=_INSTRUCTIONS_FILL,
        border_color=_INSTRUCTIONS_BORDER,
        size=9,
        bold=True,
        italic=False,
        space_before=0,
        space_after=1,
    )

    para = document.add_paragraph()
    _apply_box_shading(para, fill=_INSTRUCTIONS_FILL, border_color=_INSTRUCTIONS_BORDER)
    para.alignment = WD_ALIGN_PARAGRAPH.LEFT
    para.paragraph_format.line_spacing = 1.15
    para.paragraph_format.space_before = Pt(0)
    para.paragraph_format.space_after = Pt(1)
    para.paragraph_format.left_indent = Inches(0.12)

    parts = (
        ("Type or click Microsoft Word's ", False),
        ("Dictate", True),
        (
            " button beneath each section guide, save this file, and return it. "
            "Keep the section headings in place; shaded guide blocks are removed automatically.",
            False,
        ),
    )
    for chunk, is_bold in parts:
        run = para.add_run(chunk)
        font(run, 9, bold=is_bold, italic=False)
        run.font.color.rgb = _MUTED_RGB

    clean_target = _format_word_target(word_target)
    if clean_target:
        _add_box_paragraph(
            document,
            f"Overall target: {clean_target}",
            fill=_INSTRUCTIONS_FILL,
            border_color=_INSTRUCTIONS_BORDER,
            size=9,
            italic=False,
        )

    clean_voice = _clean_text(voice_hint)
    if clean_voice:
        _add_box_paragraph(
            document,
            f"Voice note: {clean_voice}",
            fill=_INSTRUCTIONS_FILL,
            border_color=_INSTRUCTIONS_BORDER,
            size=9,
            italic=True,
        )

    _add_box_paragraph(
        document,
        INSTRUCTIONS_END_MARKER,
        fill=_INSTRUCTIONS_FILL,
        border_color=_INSTRUCTIONS_BORDER,
        size=8,
        italic=True,
        space_before=0,
        space_after=4,
    )


def _normalize_sections(sections: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    if not sections:
        raise ValueError("At least one section is required to build a writing sheet.")
    normalized: list[dict[str, Any]] = []
    for section in sections:
        if not isinstance(section, Mapping):
            raise ValueError("Each section must be a mapping.")
        raw_heading = section.get("heading") or section.get("title") or section.get("name") or ""
        heading = _LEADING_HASHES.sub("", _clean_text(raw_heading)).strip()
        if not heading:
            raise ValueError("Each section must include a non-empty heading.")
        target = _format_word_target(
            section.get("word_target") or section.get("target_words") or section.get("words")
        )
        goal = _clean_text(section.get("goal") or section.get("summary") or section.get("guide"))
        bullets = _coerce_lines(
            section.get("bullets")
            or section.get("points")
            or section.get("key_points")
            or section.get("arguments")
        )
        facts = _coerce_lines(
            section.get("facts") or section.get("evidence") or section.get("quotes")
        )
        sources = _format_source_tags(
            section.get("sources") or section.get("source_tags") or section.get("source_ids")
        )
        normalized.append(
            {
                "heading": heading,
                "target": target,
                "goal": goal,
                "bullets": bullets,
                "facts": facts,
                "sources": sources,
            }
        )
    return normalized


def _build_writing_sheet_document(
    *,
    title: str,
    sections: Sequence[Mapping[str, Any]],
    word_target: str | None = None,
    voice_hint: str | None = None,
) -> DocumentType:
    normalized = _normalize_sections(sections)
    clean_title = document_title(_clean_text(title), fallback="Writing sheet")

    document = Document()
    style_document(document, page_layout={"margin_cm": 1.6, "body_pt": 11})
    document.core_properties.title = clean_title

    title_para = paragraph(document, clean_title, size=14, bold=True, clean=False)
    if title_para is not None:
        title_para.paragraph_format.line_spacing = 1.15
        title_para.paragraph_format.space_before = Pt(0)
        title_para.paragraph_format.space_after = Pt(4)

    _add_top_instructions(document, word_target=word_target, voice_hint=voice_hint)

    for section in normalized:
        heading_para = add_heading(document, section["heading"], level=1, size=12, clean=False)
        heading_para.paragraph_format.line_spacing = 1.15
        heading_para.paragraph_format.space_before = Pt(6)
        heading_para.paragraph_format.space_after = Pt(2)

        _add_box_paragraph(
            document,
            GUIDE_START_MARKER,
            fill=_GUIDE_FILL,
            border_color=_GUIDE_BORDER,
            size=8,
            bold=True,
            italic=True,
        )
        if section["target"]:
            _add_box_paragraph(
                document,
                f"Target: {section['target']}",
                fill=_GUIDE_FILL,
                border_color=_GUIDE_BORDER,
                size=9,
                italic=True,
            )
        if section["goal"]:
            _add_box_paragraph(
                document,
                section["goal"],
                fill=_GUIDE_FILL,
                border_color=_GUIDE_BORDER,
                size=9,
                italic=True,
            )
        for bullet in section["bullets"]:
            _add_box_paragraph(
                document,
                f"- {bullet}",
                fill=_GUIDE_FILL,
                border_color=_GUIDE_BORDER,
                size=9,
                italic=True,
            )
        if section["facts"]:
            _add_box_paragraph(
                document,
                "Verified facts & quotes:",
                fill=_GUIDE_FILL,
                border_color=_GUIDE_BORDER,
                size=9,
                bold=True,
                italic=True,
            )
            for fact in section["facts"]:
                _add_box_paragraph(
                    document,
                    f"- {fact}",
                    fill=_GUIDE_FILL,
                    border_color=_GUIDE_BORDER,
                    size=9,
                    italic=True,
                )
        if section["sources"]:
            _add_box_paragraph(
                document,
                f"Sources: {', '.join(section['sources'])}",
                fill=_GUIDE_FILL,
                border_color=_GUIDE_BORDER,
                size=9,
                italic=True,
            )
        _add_box_paragraph(
            document,
            GUIDE_END_MARKER,
            fill=_GUIDE_FILL,
            border_color=_GUIDE_BORDER,
            size=8,
            italic=True,
            space_after=2,
        )

        label_para = paragraph(document, DRAFT_LABEL, size=10, bold=True, clean=False)
        if label_para is not None:
            label_para.paragraph_format.line_spacing = 1.15
            label_para.paragraph_format.space_before = Pt(3)
            label_para.paragraph_format.space_after = Pt(1)

        slot_para = document.add_paragraph()
        slot_para.alignment = WD_ALIGN_PARAGRAPH.LEFT
        slot_para.paragraph_format.line_spacing = 1.15
        slot_para.paragraph_format.space_before = Pt(0)
        slot_para.paragraph_format.space_after = Pt(6)
        slot_run = slot_para.add_run(DRAFT_PLACEHOLDER)
        font(slot_run, 11, italic=True)
        slot_run.font.color.rgb = _PLACEHOLDER_RGB

    return document


def build_writing_sheet(
    *,
    title: str,
    sections: Sequence[Mapping[str, Any]],
    word_target: str | None = None,
    voice_hint: str | None = None,
) -> bytes:
    """Build a single-document Microsoft Word writing sheet and return its ``.docx`` bytes."""
    document = _build_writing_sheet_document(
        title=title,
        sections=sections,
        word_target=word_target,
        voice_hint=voice_hint,
    )
    drop_stale_styles_with_effects(document)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def write_writing_sheet(
    essay_id: str,
    *,
    title: str,
    sections: Sequence[Mapping[str, Any]],
    word_target: str | None = None,
    voice_hint: str | None = None,
) -> Path:
    """Write ``writing-sheet.docx`` atomically under ``work_dir(essay_id)``."""
    destination = work_dir(essay_id) / WRITING_SHEET_NAME
    refuse_repo_write(destination)
    if destination.is_symlink():
        raise ValueError("Word document destination must not be a symlink.")
    document = _build_writing_sheet_document(
        title=title,
        sections=sections,
        word_target=word_target,
        voice_hint=voice_hint,
    )
    save_docx(destination, document)
    return destination


def writing_sheet_to_outline_markdown(extracted: Mapping[str, Any]) -> str:
    """Render extracted writing-sheet sections as ``outline_primary``-compatible markdown."""
    raw_sections = extracted.get("sections")
    if not isinstance(raw_sections, Sequence) or isinstance(raw_sections, (str, bytes, bytearray)):
        return ""
    blocks: list[str] = []
    for section in raw_sections:
        if not isinstance(section, Mapping):
            continue
        heading = str(section.get("heading") or "").strip()
        if not heading:
            continue
        raw_paragraphs = section.get("paragraphs")
        paragraphs = (
            [p.strip() for p in raw_paragraphs if isinstance(p, str) and p.strip()]
            if isinstance(raw_paragraphs, Sequence)
            and not isinstance(raw_paragraphs, (str, bytes, bytearray))
            else []
        )
        if paragraphs:
            blocks.append(f"## {heading}\n\n" + "\n\n".join(paragraphs))
        else:
            blocks.append(f"## {heading}")
    if not blocks:
        return ""
    return "\n\n".join(blocks) + "\n"


def _is_heading_one(style_name: str) -> bool:
    return style_name.casefold().replace(" ", "") == "heading1"


def extract_writing_sheet(source: Path | bytes | bytearray) -> dict[str, Any]:
    """Safely extract student-written prose from a returned ``writing-sheet.docx``."""
    try:
        if isinstance(source, Path) and source.is_symlink():
            raise ValueError("Word document must not be a symlink.")
        validate_docx_archive(source)
        document = open_docx_safe(source)
    except OSError:
        raise
    except DOCX_OPEN_ERRORS as exc:
        raise ValueError(f"Word document could not be opened: {exc}") from exc

    style_names = docx_style_names(document)
    visible_title = ""
    in_instructions = False
    in_guide = False
    awaiting_draft_start = False
    total_chars = 0
    sections: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None

    for para in document.paragraphs:
        raw_text = para.text or ""
        total_chars += len(raw_text)
        if total_chars > MAX_DOCX_TEXT_CHARS:
            raise ValueError("Word document text exceeds size limit.")
        text = raw_text.strip()
        style_name = paragraph_style_name(para, style_names)

        if _is_heading_one(style_name):
            in_instructions = False
            in_guide = False
            if text:
                current = {"heading": text, "paragraphs": []}
                sections.append(current)
                awaiting_draft_start = True
            continue

        if not text:
            continue

        if current is None:
            if text == INSTRUCTIONS_START_MARKER:
                in_instructions = True
                continue
            if text == INSTRUCTIONS_END_MARKER:
                in_instructions = False
                continue
            if in_instructions:
                continue
            if not visible_title:
                visible_title = text
            continue

        if text == GUIDE_START_MARKER:
            in_guide = True
            continue
        if text == GUIDE_END_MARKER:
            in_guide = False
            awaiting_draft_start = True
            continue

        if in_guide:
            if text == DRAFT_LABEL:
                in_guide = False
                awaiting_draft_start = False
                continue
            if text.startswith(DRAFT_LABEL):
                remainder = text[len(DRAFT_LABEL) :].strip()
                in_guide = False
                awaiting_draft_start = False
                if remainder and remainder != DRAFT_PLACEHOLDER:
                    current["paragraphs"].append(remainder)
                continue
            continue

        if text == DRAFT_PLACEHOLDER:
            continue

        if awaiting_draft_start:
            if text == DRAFT_LABEL:
                awaiting_draft_start = False
                continue
            if text.startswith(DRAFT_LABEL):
                remainder = text[len(DRAFT_LABEL) :].strip()
                awaiting_draft_start = False
                if remainder and remainder != DRAFT_PLACEHOLDER:
                    current["paragraphs"].append(remainder)
                continue
            awaiting_draft_start = False

        current["paragraphs"].append(text)

    title = visible_title or (document.core_properties.title or "").strip()
    output_sections: list[dict[str, Any]] = []
    empty_sections: list[str] = []
    total_words = 0

    for sec in sections:
        paras: list[str] = sec["paragraphs"]
        words = sum(len(item.split()) for item in paras)
        total_words += words
        if not paras:
            empty_sections.append(sec["heading"])
        output_sections.append(
            {
                "heading": sec["heading"],
                "paragraphs": paras,
                "words": words,
            }
        )

    result: dict[str, Any] = {
        "title": title,
        "sections": output_sections,
        "total_words": total_words,
        "empty_sections": empty_sections,
        "markdown": "",
    }
    result["markdown"] = writing_sheet_to_outline_markdown(result)
    return result
