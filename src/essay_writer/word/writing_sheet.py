"""Single-document 1-page Microsoft Word writing-sheet generator and extractor.

Students can type or use Microsoft Word's Dictate button directly beneath each
section's shaded guide block, save the ``writing-sheet.docx`` file, and hand it
back so their prose is extracted intact under the original section headings.
"""

from __future__ import annotations

import hashlib
import io
import re
import stat
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

from essay_writer.domain.ir import StudentSeedNote
from essay_writer.domain.manuscript_codec import extract_citation_anchors
from essay_writer.domain.stylometry import (
    classify_student_seed,
    recommended_writing_sheet_points,
)
from essay_writer.install.mac_handoff import (
    copy_deliverable_to_mac,
    sequence_mac_deliverables_dir,
)
from essay_writer.prompt_loader import UNTRUSTED_FENCE
from essay_writer.student_voice import prose_for_surface, speak
from essay_writer.word.docx_primitives import (
    DOCX_OPEN_ERRORS,
    MAX_DOCX_TEXT_CHARS,
    WORD_TITLE_LIMIT,
    add_heading,
    document_title,
    docx_style_names,
    drop_stale_styles_with_effects,
    font,
    open_docx_safe,
    paragraph,
    paragraph_style_name,
    paragraph_text,
    read_docx_bytes_bounded,
    save_docx,
    strip_control_and_bidi,
    style_document,
)
from essay_writer.word.essay_draft import attach_word_chat
from essay_writer.workspace.confirm import (
    PREVIEW,
    SAVE,
    card_digest,
    confirm_ready,
    consume_draft,
    guard_write_door,
    phase_refusal,
    refuse,
    save_draft,
)
from essay_writer.workspace.durable import (
    RepoSaveRefused,
    refuse_repo_write,
    replace_bytes,
    replace_text,
)
from essay_writer.workspace.paths import (
    relative,
    sequence_write_error,
    uploads_dir,
    work_dir,
    workspace_root,
)
from essay_writer.workspace.voice_profile import (
    PRESETS,
    load_voice_profile,
)

if TYPE_CHECKING:
    from docx.document import Document as DocumentType

WRITING_SHEET_TOOL = "essay_writing_sheet"
WRITING_SHEET_NAME = "writing-sheet.docx"
WRITING_SHEET_OUTLINE_NAME = "writing-sheet-draft.md"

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
_BOX_FILLS = frozenset({_GUIDE_FILL.casefold(), _INSTRUCTIONS_FILL.casefold()})
_MUTED_RGB = RGBColor(0x4A, 0x55, 0x68)
_PLACEHOLDER_RGB = RGBColor(0x6B, 0x72, 0x80)
MAX_WRITING_SHEET_HEADING_CHARS = 160

_BANNED_TERMS = re.compile(
    r"\b(?:gptzero|zerogpt|turnitin|grammarly|humanizer|quillbot|copyleaks|originality\.ai|pangram|ai-score)\b"
    r"|detector\s*%",
    re.IGNORECASE,
)
_MULTI_SPACE = re.compile(r"[ \t]{2,}")
_SPACE_BEFORE_PUNCT = re.compile(r" +([.,;:])")
_LEADING_HASHES = re.compile(r"^#{1,6}\s+")
_WORD_TARGET_INT_RE = re.compile(r"\b(\d{1,2}(?:,\d{3})+|\d{3,6})\b")


def recommended_point_count(target_words: int | str | None) -> int | None:
    """Return the scaled Micro Writing Sheet point count for an essay word target."""
    if isinstance(target_words, bool) or target_words is None:
        return None
    if isinstance(target_words, int):
        if target_words <= 0:
            return None
        return recommended_writing_sheet_points(target_words)
    if isinstance(target_words, str):
        match = _WORD_TARGET_INT_RE.search(target_words)
        if match is None:
            return None
        parsed = int(match.group(1).replace(",", ""))
        if parsed <= 0:
            return None
        return recommended_writing_sheet_points(parsed)
    return None


def extract_student_seed_notes(
    source: Mapping[str, Any] | Sequence[Mapping[str, Any]] | str,
) -> tuple[StudentSeedNote, ...]:
    """Convert extracted writing-sheet sections or outline markdown into typed StudentSeedNotes."""
    section_items: list[tuple[str, list[str]]] = []

    if isinstance(source, str):
        current_id = "sec-1"
        current_blocks: list[str] = []
        sec_idx = 0
        raw_blocks = re.split(r"\r?\n[ \t]*\r?\n+", source.strip()) if source.strip() else []
        for block in raw_blocks:
            stripped = block.strip()
            if not stripped:
                continue
            if _LEADING_HASHES.match(stripped):
                if current_blocks:
                    section_items.append((current_id, current_blocks))
                    current_blocks = []
                sec_idx += 1
                current_id = f"sec-{sec_idx}"
                lines = [ln.strip() for ln in stripped.splitlines() if ln.strip()]
                if len(lines) > 1:
                    body = "\n".join(lines[1:]).strip()
                    if body:
                        current_blocks.append(body)
            else:
                if sec_idx == 0:
                    sec_idx = 1
                    current_id = "sec-1"
                current_blocks.append(stripped)
        if current_blocks:
            section_items.append((current_id, current_blocks))
    else:
        raw_sections: Sequence[Any]
        if isinstance(source, Mapping):
            candidate = source.get("sections")
            raw_sections = (
                candidate
                if isinstance(candidate, Sequence) and not isinstance(candidate, (str, bytes))
                else ()
            )
        else:
            raw_sections = source

        for idx, sec in enumerate(raw_sections, start=1):
            if not isinstance(sec, Mapping):
                continue
            sec_id = str(sec.get("section_id") or f"sec-{idx}")
            paras: list[str] = []
            raw_paras = sec.get("paragraphs")
            if isinstance(raw_paras, Sequence) and not isinstance(raw_paras, (str, bytes)):
                for item in raw_paras:
                    if isinstance(item, str) and item.strip():
                        paras.append(item.strip())
            elif isinstance(sec.get("body"), str) and sec["body"].strip():
                for block in re.split(r"\r?\n[ \t]*\r?\n+", sec["body"].strip()):
                    if block.strip():
                        paras.append(block.strip())
            if paras:
                section_items.append((sec_id, paras))

    notes: list[StudentSeedNote] = []
    for sec_id, paras in section_items:
        for note_idx, raw_text in enumerate(paras, start=1):
            cleaned = raw_text.strip()
            if not cleaned:
                continue
            kind = classify_student_seed(cleaned)
            anchors = extract_citation_anchors(cleaned)
            cids = tuple(dict.fromkeys(anchor.source_id for anchor in anchors))
            notes.append(
                StudentSeedNote(
                    note_id=f"{sec_id}.note-{note_idx}",
                    section_id=sec_id,
                    kind=kind,
                    raw_text=cleaned,
                    citation_ids=cids,
                )
            )
    return tuple(notes)


def _clean_text(value: object) -> str:
    """Clean caller-supplied text for the student-facing Word writing sheet."""
    if not isinstance(value, str):
        return ""
    cleaned = strip_control_and_bidi(prose_for_surface(value, "word"))
    cleaned = _BANNED_TERMS.sub("", cleaned)
    cleaned = " ".join(cleaned.split())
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
        heading = " ".join(heading.split())[:MAX_WRITING_SHEET_HEADING_CHARS].strip()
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


def _existing_sheet_with_prose(path: Path | None) -> tuple[bytes, int] | None:
    """Return ``(raw_bytes, total_words)`` when ``path`` is a regular writing sheet with student prose."""
    if path is None or path.is_symlink() or not path.is_file():
        return None
    try:
        raw = read_docx_bytes_bounded(path)
        extracted = extract_writing_sheet(raw)
    except (ValueError, OSError):
        return None
    words = int(extracted.get("total_words") or 0)
    if words <= 0:
        return None
    return raw, words


def _unique_backup_path(folder: Path, stem: str) -> Path:
    candidate = folder / f"{stem}.docx"
    counter = 1
    while candidate.exists() or candidate.is_symlink():
        candidate = folder / f"{stem}-{counter}.docx"
        counter += 1
    return candidate


def _backup_existing_writing_sheets(essay_id: str, *, include_mac: bool = True) -> list[Path]:
    """Back up any existing writing sheet (work or Documents copy) that holds student prose."""
    folder = work_dir(essay_id)
    work_copy = folder / WRITING_SHEET_NAME
    mac_dir = sequence_mac_deliverables_dir(essay_id) if include_mac else None
    mac_copy = (mac_dir / WRITING_SHEET_NAME) if mac_dir is not None else None

    targets: list[tuple[str, Path]] = [("work", work_copy)]
    if mac_copy is not None:
        targets.append(("documents", mac_copy))

    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    saved: list[Path] = []
    seen_hashes: set[str] = set()
    for label, path in targets:
        found = _existing_sheet_with_prose(path)
        if found is None:
            continue
        raw, _words = found
        digest = hashlib.sha256(raw).hexdigest()
        if digest in seen_hashes:
            continue
        seen_hashes.add(digest)
        stem = (
            f"writing-sheet-backup-{timestamp}"
            if not saved
            else f"writing-sheet-backup-{timestamp}-{label}"
        )
        backup_path = _unique_backup_path(folder, stem)
        refuse_repo_write(backup_path)
        replace_bytes(backup_path, raw)
        saved.append(backup_path)
    return saved


def write_writing_sheet(
    essay_id: str,
    *,
    title: str,
    sections: Sequence[Mapping[str, Any]],
    word_target: str | None = None,
    voice_hint: str | None = None,
    backup_existing: bool = True,
) -> Path:
    """Write ``writing-sheet.docx`` atomically under ``work_dir(essay_id)``."""
    destination = work_dir(essay_id) / WRITING_SHEET_NAME
    refuse_repo_write(destination)
    if destination.is_symlink():
        raise ValueError("Word document destination must not be a symlink.")
    if backup_existing:
        _backup_existing_writing_sheets(essay_id, include_mac=False)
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


_WRITING_SHEET_MARKERS = frozenset(
    {
        INSTRUCTIONS_START_MARKER,
        INSTRUCTIONS_END_MARKER,
        GUIDE_START_MARKER,
        GUIDE_END_MARKER,
        DRAFT_LABEL,
        DRAFT_PLACEHOLDER,
    }
)


def _is_heading_one(style_name: str) -> bool:
    return style_name.casefold().replace(" ", "") == "heading1"


def _has_box_shading(para: Any) -> bool:
    """True when a paragraph carries generated guide (F2F4F7) or instructions (EEF3F8) fill."""
    p_pr = para._p.find(qn("w:pPr"))
    if p_pr is None:
        return False
    shd = p_pr.find(qn("w:shd"))
    if shd is None:
        return False
    fill = shd.get(qn("w:fill"))
    return isinstance(fill, str) and fill.strip().casefold() in _BOX_FILLS


def _has_guide_box_shading(para: Any) -> bool:
    """True when a paragraph carries the generated section-guide or instructions box fill."""
    return _has_box_shading(para)


def _is_sheet_marker(text: str) -> bool:
    return text in _WRITING_SHEET_MARKERS or text.startswith(DRAFT_LABEL)


def _collapse_soft_breaks(text: str) -> str:
    """Collapse soft breaks, tabs, and repeated whitespace inside a single paragraph."""
    return " ".join(strip_control_and_bidi(text).split())


def _fallback_heading_indices(
    entries: Sequence[tuple[str, str]],
    paragraphs: Sequence[Any],
) -> set[int]:
    """Identify non-empty, non-marker, unshaded paragraphs immediately preceding ``[Section guide]``."""
    indices: set[int] = set()
    prev_non_empty: int | None = None
    for idx, (text, _style_name) in enumerate(entries):
        if not text:
            continue
        if text == GUIDE_START_MARKER and prev_non_empty is not None:
            prev_text, prev_style = entries[prev_non_empty]
            if (
                not _is_heading_one(prev_style)
                and not _is_sheet_marker(prev_text)
                and not _has_box_shading(paragraphs[prev_non_empty])
            ):
                indices.add(prev_non_empty)
        prev_non_empty = idx
    return indices


def extract_writing_sheet(source: Path | bytes | bytearray) -> dict[str, Any]:
    """Safely extract student-written prose from a returned ``writing-sheet.docx``."""
    try:
        document = open_docx_safe(source)
    except OSError:
        raise
    except DOCX_OPEN_ERRORS as exc:
        raise ValueError(f"Word document could not be opened: {exc}") from exc

    style_names = docx_style_names(document)
    entries: list[tuple[str, str]] = []
    doc_paragraphs: list[Any] = []
    total_chars = 0
    for doc_para in document.paragraphs:
        raw_text = paragraph_text(doc_para)
        total_chars += len(raw_text)
        if total_chars > MAX_DOCX_TEXT_CHARS:
            raise ValueError("Word document text exceeds size limit.")
        collapsed = _collapse_soft_breaks(raw_text)
        entries.append((collapsed, paragraph_style_name(doc_para, style_names)))
        doc_paragraphs.append(doc_para)

    fallback_headings = _fallback_heading_indices(entries, doc_paragraphs)
    visible_title = ""
    in_instructions = False
    instructions_is_shaded = False
    in_guide = False
    guide_is_shaded = False
    after_guide_end = False
    awaiting_draft_start = False
    sections: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None

    for idx, ((text, style_name), para) in enumerate(zip(entries, doc_paragraphs, strict=True)):
        shaded = _has_box_shading(para)
        if _is_heading_one(style_name) or idx in fallback_headings:
            in_instructions = False
            instructions_is_shaded = False
            in_guide = False
            guide_is_shaded = False
            after_guide_end = False
            heading_text = text[:MAX_WRITING_SHEET_HEADING_CHARS].strip()
            if heading_text:
                current = {"heading": heading_text, "paragraphs": []}
                sections.append(current)
                awaiting_draft_start = True
            continue

        if not text:
            continue

        if text == INSTRUCTIONS_START_MARKER:
            in_instructions = True
            instructions_is_shaded = shaded
            continue
        if text == INSTRUCTIONS_END_MARKER:
            in_instructions = False
            instructions_is_shaded = False
            continue
        if in_instructions:
            if instructions_is_shaded and not shaded:
                in_instructions = False
                instructions_is_shaded = False
            else:
                continue

        if text == GUIDE_START_MARKER:
            if current is not None:
                in_guide = True
                guide_is_shaded = shaded
                after_guide_end = False
            continue
        if text == GUIDE_END_MARKER:
            if current is not None:
                in_guide = False
                guide_is_shaded = False
                awaiting_draft_start = True
                after_guide_end = True
            continue

        if shaded and not after_guide_end:
            continue

        if current is None:
            if not visible_title:
                visible_title = text[:WORD_TITLE_LIMIT].strip()
            continue

        if in_guide:
            if text == DRAFT_LABEL:
                in_guide = False
                guide_is_shaded = False
                awaiting_draft_start = False
                continue
            if text.startswith(DRAFT_LABEL):
                remainder = text[len(DRAFT_LABEL) :].strip()
                in_guide = False
                guide_is_shaded = False
                awaiting_draft_start = False
                if remainder and remainder != DRAFT_PLACEHOLDER:
                    current["paragraphs"].append(remainder)
                continue
            if guide_is_shaded and not shaded:
                in_guide = False
                guide_is_shaded = False
                awaiting_draft_start = True
            else:
                continue

        if text == DRAFT_PLACEHOLDER:
            continue
        if DRAFT_PLACEHOLDER in text:
            text = " ".join(text.replace(DRAFT_PLACEHOLDER, " ").split()).strip()
            if not text:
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

    core_title = _collapse_soft_breaks(document.core_properties.title or "")
    title = (visible_title or core_title)[:WORD_TITLE_LIMIT].strip()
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


def _default_voice_hint() -> str | None:
    """Derive a brief plain-English voice hint from the saved voice profile when present."""
    try:
        profile = load_voice_profile()
    except (ValueError, RepoSaveRefused):
        return None
    if not profile:
        return None
    preset = profile.get("preset")
    if isinstance(preset, str) and preset in PRESETS:
        hint = _clean_text(PRESETS[preset]["summary"])
        return hint or None
    ceiling = profile.get("ceiling")
    if isinstance(ceiling, list):
        for item in ceiling:
            hint = _clean_text(item)
            if hint:
                return hint
    return None


def _is_under_dir(candidate: Path, base: Path) -> bool:
    try:
        candidate.resolve().relative_to(base.resolve())
    except (OSError, ValueError):
        return False
    return True


def _resolve_import_source(
    essay_id: str, source_path: str | None
) -> tuple[Path | None, dict[str, Any] | None]:
    """Confine writing-sheet import to sequence work folder, module uploads, or Mac deliverable copy."""
    seq_dir = work_dir(essay_id)
    up_dir = uploads_dir(essay_id)
    mac_dir = sequence_mac_deliverables_dir(essay_id)

    if source_path is None or (isinstance(source_path, str) and not source_path.strip()):
        work_copy = seq_dir / WRITING_SHEET_NAME
        mac_copy = (mac_dir / WRITING_SHEET_NAME) if mac_dir is not None else None
        if work_copy.is_symlink():
            return None, refuse(
                "writing-sheet",
                "The saved writing sheet is a symbolic link and cannot be imported.",
                next="Save a regular writing-sheet.docx file, then try importing again.",
            )
        if mac_copy is not None and mac_copy.is_symlink():
            return None, refuse(
                "writing-sheet",
                "The Documents writing sheet copy is a symbolic link and cannot be imported.",
                next="Save a regular writing-sheet.docx file, then try importing again.",
            )
        work_ok = work_copy.is_file()
        mac_ok = mac_copy is not None and mac_copy.is_file()
        if work_ok and mac_ok and mac_copy is not None:
            try:
                if mac_copy.stat().st_mtime_ns > work_copy.stat().st_mtime_ns:
                    return mac_copy, None
            except OSError:
                return work_copy, None
            return work_copy, None
        if mac_ok and mac_copy is not None:
            return mac_copy, None
        if work_ok:
            return work_copy, None
        return None, refuse(
            "writing-sheet",
            "No writing-sheet.docx file was found for this essay.",
            next="Create the writing sheet first or attach your saved writing-sheet.docx, then try importing again.",
        )

    if not isinstance(source_path, str):
        return None, refuse(
            "writing-sheet",
            "Send source_path as a file path.",
            next="Provide the path to your saved writing-sheet.docx file, then try again.",
        )
    text = source_path.strip()
    if "\x00" in text or "\n" in text or "\r" in text:
        return None, refuse(
            "writing-sheet",
            "That writing sheet path is not valid.",
            next="Choose the saved writing-sheet.docx file for this essay, then try again.",
        )
    if any(part == ".." for part in text.replace("\\", "/").split("/")):
        return None, refuse(
            "writing-sheet",
            "Writing sheet paths cannot climb out of their folder.",
            next="Choose the saved writing-sheet.docx file for this essay, then try again.",
        )

    raw = Path(text).expanduser()
    candidates: list[Path] = []
    if raw.is_absolute():
        candidates.append(raw)
    else:
        rel = text.replace("\\", "/")
        candidates.extend([seq_dir / rel, up_dir / rel, workspace_root() / rel])

    chosen: Path | None = None
    for item in candidates:
        if item.is_symlink() or item.exists():
            chosen = item
            break
    if chosen is None:
        return None, refuse(
            "writing-sheet",
            "That writing sheet file could not be found.",
            next="Check that your writing-sheet.docx is saved, then try importing again.",
        )
    if chosen.is_symlink():
        return None, refuse(
            "writing-sheet",
            "Writing sheet files cannot be symbolic links.",
            next="Choose the regular writing-sheet.docx file itself, then try again.",
        )
    if chosen.suffix.casefold() != ".docx":
        return None, refuse(
            "writing-sheet",
            "Only a Word .docx writing sheet can be imported.",
            next="Choose your saved writing-sheet.docx file, then try again.",
        )
    try:
        st = chosen.lstat()
    except OSError:
        return None, refuse(
            "writing-sheet",
            "That writing sheet file could not be read.",
            next="Check the writing sheet file and try importing again.",
        )
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        return None, refuse(
            "writing-sheet",
            "That writing sheet path is not a regular Word file.",
            next="Choose a regular writing-sheet.docx file, then try again.",
        )

    allowed_roots = [seq_dir, up_dir]
    if mac_dir is not None:
        allowed_roots.append(mac_dir)
    if not any(_is_under_dir(chosen, root) for root in allowed_roots):
        return None, refuse(
            "writing-sheet",
            "That file is outside this essay's allowed writing-sheet folders.",
            next="Use the writing-sheet.docx saved for this essay or uploaded to this module.",
        )
    return chosen, None


def _writing_sheet_create(
    *,
    essay_id: str,
    step: str | None,
    title: str | None,
    sections: list[dict[str, Any]] | None,
    word_target: str | int | None,
    voice_hint: str | None,
    preview_fingerprint: str | None,
) -> dict[str, Any]:
    if not isinstance(title, str) or not _clean_text(title):
        return refuse(
            "writing-sheet",
            "Provide a title for the writing sheet.",
            next="Send the essay or report title and section list, then show the preview again.",
        )
    if not isinstance(sections, Sequence) or isinstance(sections, (str, bytes, bytearray)):
        return refuse(
            "writing-sheet",
            "Provide at least one section for the writing sheet.",
            next="Send a list of sections with headings, then show the preview again.",
        )
    if isinstance(word_target, bool) or (
        word_target is not None and not isinstance(word_target, (str, int))
    ):
        return refuse(
            "writing-sheet",
            "Send word_target as text or a positive word count.",
            next="Provide a word target such as 1,500 words, or omit it, then try again.",
        )
    if voice_hint is not None and not isinstance(voice_hint, str):
        return refuse(
            "writing-sheet",
            "Send voice_hint as plain text.",
            next="Provide a brief plain-English voice note or omit it, then try again.",
        )
    try:
        normalized_sections = _normalize_sections(sections)
    except ValueError as exc:
        return refuse(
            "writing-sheet",
            str(exc),
            next="Include a non-empty heading for every section, then show the preview again.",
        )

    dest = work_dir(essay_id) / WRITING_SHEET_NAME
    if dest.is_symlink():
        return refuse(
            "writing-sheet",
            "The writing sheet destination is a symbolic link.",
            next="Remove the symbolic link in the essay folder, then try creating the writing sheet again.",
        )

    clean_title = document_title(_clean_text(title), fallback="Writing sheet")
    clean_target = _format_word_target(word_target) or None
    rec_points = recommended_point_count(word_target)
    effective_hint = (
        _clean_text(voice_hint)
        if isinstance(voice_hint, str) and _clean_text(voice_hint)
        else _default_voice_hint()
    )
    headings = [sec["heading"] for sec in normalized_sections]

    payload: dict[str, Any] = {
        "action": "create",
        "essay_id": essay_id,
        "title": clean_title,
        "sections": normalized_sections,
        "word_target": clean_target,
        "voice_hint": effective_hint,
    }
    fingerprint: dict[str, Any] = dict(payload)
    shown: dict[str, Any] = {
        "action": "create",
        "essay_id": essay_id,
        "title": clean_title,
        "section_count": len(normalized_sections),
        "headings": headings,
        "word_target": clean_target,
        "voice_hint": effective_hint,
    }

    if step == PREVIEW:
        draft_digest = save_draft(
            essay_id,
            WRITING_SHEET_TOOL,
            payload,
            fingerprint,
            shown=shown,
        )
        preview_fp = card_digest(payload, shown)
        mac_dir = sequence_mac_deliverables_dir(essay_id)
        work_prose = _existing_sheet_with_prose(dest)
        mac_prose = _existing_sheet_with_prose((mac_dir / WRITING_SHEET_NAME) if mac_dir else None)
        existing_words = max(
            work_prose[1] if work_prose is not None else 0,
            mac_prose[1] if mac_prose is not None else 0,
        )
        preview_next = (
            f"Ready to create {WRITING_SHEET_NAME} with {len(normalized_sections)} sections. "
            "Confirm to write the Word writing sheet."
        )
        if existing_words > 0:
            preview_next = (
                f"Your existing {WRITING_SHEET_NAME} already has {existing_words} words of student prose; "
                "confirming will back it up before writing the new sheet. " + preview_next
            )
        preview_body: dict[str, Any] = {
            "ok": True,
            "action": "create",
            "step": PREVIEW,
            "wrote": False,
            "stored": False,
            "essay_id": essay_id,
            "title": clean_title,
            "section_count": len(normalized_sections),
            "headings": headings,
            "word_target": clean_target,
            "voice_hint": effective_hint,
            "filename": WRITING_SHEET_NAME,
            "digest": draft_digest,
            "previewFingerprint": preview_fp,
            "next": preview_next,
        }
        if existing_words > 0:
            preview_body["existing_prose_words"] = existing_words
        if rec_points is not None:
            preview_body["recommended_points"] = rec_points
        return speak(preview_body)

    ready = confirm_ready(
        essay_id,
        WRITING_SHEET_TOOL,
        payload,
        fingerprint,
        card_digest=preview_fingerprint,
        require_card=True,
        card_shown=False,
    )
    if ready.get("ok") is False:
        return ready

    try:
        backups = _backup_existing_writing_sheets(essay_id, include_mac=True)
        written = write_writing_sheet(
            essay_id,
            title=clean_title,
            sections=normalized_sections,
            word_target=clean_target,
            voice_hint=effective_hint,
            backup_existing=False,
        )
    except (ValueError, RepoSaveRefused, OSError) as exc:
        return refuse(
            "writing-sheet",
            str(exc) or "Could not create the Word writing sheet.",
            next="Check the essay folder permissions, then try creating the writing sheet again.",
        )

    mac_copy = copy_deliverable_to_mac(written)
    consume_draft(essay_id, WRITING_SHEET_TOOL, payload)
    next_line = (
        f"Created {WRITING_SHEET_NAME}. Open it in Microsoft Word, type or use Dictate under each section guide, "
        "save the file, and let me know when you are ready to import it."
    )
    if mac_copy.get("copied") is True:
        next_line = (
            f"Created {WRITING_SHEET_NAME} and copied it to your Documents folder. "
            "Open it in Microsoft Word, type or use Dictate under each section guide, save it, "
            "and let me know when you are ready to import it."
        )
    if backups:
        next_line = f"Backed up your earlier writing sheet with student prose before overwriting it. {next_line}"
    body: dict[str, Any] = {
        "ok": True,
        "action": "create",
        "step": SAVE,
        "wrote": True,
        "stored": True,
        "essay_id": essay_id,
        "title": clean_title,
        "section_count": len(normalized_sections),
        "headings": headings,
        "word_target": clean_target,
        "voice_hint": effective_hint,
        "filename": WRITING_SHEET_NAME,
        "path": relative(written),
        "mac_copy": mac_copy,
        "digest": str(ready["digest"]),
        "previewFingerprint": str(ready["previewFingerprint"]),
        "next": next_line,
    }
    if backups:
        body["backed_up"] = True
        body["backup_paths"] = [relative(item) for item in backups]
    if rec_points is not None:
        body["recommended_points"] = rec_points
    attach_word_chat(body, written)
    return speak(body)


def create_writing_sheet_docx(
    essay_id: str,
    *,
    title: str,
    sections: Sequence[Mapping[str, Any]],
    word_target: str | int | None = None,
    voice_hint: str | None = None,
    dest_dir: Path | None = None,
    copy_to_documents: bool = True,
) -> dict[str, Any]:
    """Build and write ``writing-sheet.docx`` directly into the essay folder without legacy tracking files."""
    if not isinstance(title, str) or not _clean_text(title):
        raise ValueError("Please provide a title for the writing sheet.")
    if isinstance(word_target, bool) or (
        word_target is not None and not isinstance(word_target, (str, int))
    ):
        raise ValueError("Send word_target as text or a positive word count.")
    if voice_hint is not None and not isinstance(voice_hint, str):
        raise ValueError("Send voice_hint as plain text.")
    normalized_sections = _normalize_sections(sections)
    folder = Path(dest_dir) if dest_dir is not None else work_dir(essay_id)
    if folder.is_symlink():
        raise OSError("The essay folder cannot be a symlink.")
    destination = folder / WRITING_SHEET_NAME
    if destination.is_symlink():
        raise OSError("The writing sheet destination cannot be a symlink.")
    refuse_repo_write(destination)
    clean_title = document_title(_clean_text(title), fallback="Writing sheet")
    clean_target = _format_word_target(word_target) or None
    rec_points = recommended_point_count(word_target)
    effective_hint = (
        _clean_text(voice_hint)
        if isinstance(voice_hint, str) and _clean_text(voice_hint)
        else _default_voice_hint()
    )
    backups: list[Path] = []
    if dest_dir is None:
        backups = _backup_existing_writing_sheets(essay_id, include_mac=copy_to_documents)
        written = write_writing_sheet(
            essay_id,
            title=clean_title,
            sections=normalized_sections,
            word_target=clean_target,
            voice_hint=effective_hint,
            backup_existing=False,
        )
        mac_copy = copy_deliverable_to_mac(written) if copy_to_documents else {"copied": False}
    else:
        document = _build_writing_sheet_document(
            title=clean_title,
            sections=normalized_sections,
            word_target=clean_target,
            voice_hint=effective_hint,
        )
        save_docx(destination, document)
        written = destination
        mac_copy = {"copied": False}
    return {
        "ok": True,
        "essay_id": essay_id,
        "title": clean_title,
        "section_count": len(normalized_sections),
        "headings": [sec["heading"] for sec in normalized_sections],
        "word_target": clean_target,
        "voice_hint": effective_hint,
        "filename": WRITING_SHEET_NAME,
        "path": relative(written),
        "file_path": str(written),
        "mac_copy": mac_copy,
        "backed_up": bool(backups),
        "backup_paths": [relative(item) for item in backups],
        "recommended_points": rec_points,
    }


def read_writing_sheet_docx(
    essay_id: str,
    *,
    source_path: str | None = None,
    base_dir: Path | None = None,
) -> tuple[Path, dict[str, Any], tuple[StudentSeedNote, ...]]:
    """Read student notes from ``writing-sheet.docx`` directly without writing legacy files."""
    chosen: Path | None = None
    if base_dir is not None and source_path is None:
        candidate = Path(base_dir) / WRITING_SHEET_NAME
        if candidate.is_symlink():
            raise OSError("The writing sheet file cannot be a symlink.")
        if not candidate.is_file():
            raise FileNotFoundError(candidate)
        chosen = candidate
    else:
        resolved, failure = _resolve_import_source(essay_id, source_path)
        if failure is not None or resolved is None:
            reason = str((failure or {}).get("reason") or "Could not find writing-sheet.docx.")
            if "symlink" in reason.casefold() or "symbolic link" in reason.casefold():
                raise OSError(reason)
            if "not" in reason.casefold() and "found" in reason.casefold():
                raise FileNotFoundError(reason)
            raise ValueError(reason)
        chosen = resolved

    raw_bytes = read_docx_bytes_bounded(chosen)
    extracted = extract_writing_sheet(raw_bytes)
    seed_notes = extract_student_seed_notes(extracted)
    return chosen, extracted, seed_notes


def _writing_sheet_import(
    *,
    essay_id: str,
    step: str | None,
    source_path: str | None,
    preview_fingerprint: str | None,
) -> dict[str, Any]:
    chosen, failure = _resolve_import_source(essay_id, source_path)
    if failure is not None or chosen is None:
        return failure or refuse(
            "writing-sheet",
            "Could not find the writing sheet to import.",
            next="Create or save writing-sheet.docx first, then try importing again.",
        )

    try:
        raw_bytes = read_docx_bytes_bounded(chosen)
        source_sha = hashlib.sha256(raw_bytes).hexdigest()
        extracted = extract_writing_sheet(raw_bytes)
    except (ValueError, OSError) as exc:
        return refuse(
            "writing-sheet",
            f"Could not read the writing sheet: {exc}",
            next="Save the file again in Microsoft Word as a standard .docx, then try importing again.",
        )

    markdown = writing_sheet_to_outline_markdown(extracted)
    if not markdown.strip():
        return refuse(
            "writing-sheet",
            "The writing sheet has no recognisable section headings to import.",
            next="Keep the Heading 1 section headings in writing-sheet.docx, save it, and try importing again.",
        )

    section_summaries = [
        {
            "heading": sec["heading"],
            "words": sec["words"],
            "paragraphs": len(sec["paragraphs"]),
        }
        for sec in extracted["sections"]
    ]
    headings = [sec["heading"] for sec in extracted["sections"]]
    empty_sections = list(extracted["empty_sections"])
    total_words = int(extracted["total_words"])
    if total_words <= 0:
        return refuse(
            "writing-sheet",
            "No student prose was found in the writing sheet yet.",
            next=(
                "Write or dictate your draft under at least one section heading in "
                "writing-sheet.docx, save it, and try importing again."
            ),
        )

    normalized_source_arg = (
        source_path.strip() if isinstance(source_path, str) and source_path.strip() else None
    )
    payload: dict[str, Any] = {
        "action": "import",
        "essay_id": essay_id,
        "source_path": normalized_source_arg,
    }
    fingerprint: dict[str, Any] = {
        "action": "import",
        "essay_id": essay_id,
        "source": str(chosen.resolve()),
        "source_sha256": source_sha,
        "total_words": total_words,
    }
    shown: dict[str, Any] = {
        "action": "import",
        "essay_id": essay_id,
        "title": extracted["title"],
        "headings": headings,
        "sections": section_summaries,
        "total_words": total_words,
        "empty_sections": empty_sections,
    }

    if step == PREVIEW:
        draft_digest = save_draft(
            essay_id,
            WRITING_SHEET_TOOL,
            payload,
            fingerprint,
            shown=shown,
        )
        preview_fp = card_digest(payload, shown)
        return speak(
            {
                "ok": True,
                "action": "import",
                "step": PREVIEW,
                "wrote": False,
                "stored": False,
                "essay_id": essay_id,
                "title": extracted["title"],
                "headings": headings,
                "sections": section_summaries,
                "total_words": total_words,
                "empty_sections": empty_sections,
                "untrusted": True,
                "untrusted_notice": UNTRUSTED_FENCE,
                "digest": draft_digest,
                "previewFingerprint": preview_fp,
                "next": (
                    f"Extracted {total_words} words across {len(headings)} sections. "
                    "Confirm to lock your headings and prose as the base for drafting and editing."
                ),
            }
        )

    ready = confirm_ready(
        essay_id,
        WRITING_SHEET_TOOL,
        payload,
        fingerprint,
        card_digest=preview_fingerprint,
        require_card=True,
        card_shown=False,
    )
    if ready.get("ok") is False:
        return ready

    outline_folder = work_dir(essay_id) / "student-outline"
    target = outline_folder / WRITING_SHEET_OUTLINE_NAME
    if outline_folder.is_symlink() or target.is_symlink():
        return refuse(
            "writing-sheet",
            "The student outline destination is a symbolic link.",
            next="Remove the symbolic link in the essay folder, then try importing again.",
        )
    try:
        refuse_repo_write(target)
        replace_text(target, markdown, mkdir=True)
    except (RepoSaveRefused, OSError) as exc:
        return refuse(
            "writing-sheet",
            str(exc) or "Could not save the imported writing sheet draft.",
            next="Check the essay folder permissions, then try importing again.",
        )

    seed_notes = extract_student_seed_notes(extracted)
    consume_draft(essay_id, WRITING_SHEET_TOOL, payload)
    return speak(
        {
            "ok": True,
            "action": "import",
            "step": SAVE,
            "wrote": True,
            "stored": True,
            "essay_id": essay_id,
            "title": extracted["title"],
            "headings": headings,
            "sections": section_summaries,
            "total_words": total_words,
            "empty_sections": empty_sections,
            "seed_note_count": len(seed_notes),
            "untrusted": True,
            "untrusted_notice": UNTRUSTED_FENCE,
            "outline_path": relative(target),
            "digest": str(ready["digest"]),
            "previewFingerprint": str(ready["previewFingerprint"]),
            "next": (
                f"Imported {total_words} words across {len(headings)} sections. "
                "Your headings and prose are now locked as the base for drafting and revision."
            ),
        }
    )


def essay_writing_sheet(
    essay_id: str,
    action: str = "create",
    step: str | None = None,
    title: str | None = None,
    sections: list[dict[str, Any]] | None = None,
    word_target: str | int | None = None,
    voice_hint: str | None = None,
    source_path: str | None = None,
    previewFingerprint: str | None = None,
) -> dict[str, Any]:
    """Create or import a 1-page Microsoft Word writing sheet (Confirm two-step)."""
    id_error = sequence_write_error(essay_id)
    if id_error:
        return refuse(
            "essay-id",
            id_error,
            next="Choose an existing essay sequence id, then try again.",
        )
    if not isinstance(action, str) or action.strip() not in {"create", "import"}:
        return refuse(
            "writing-sheet",
            "Choose create or import for the writing sheet.",
            next="Send action as create or import, then try again.",
        )
    phase = phase_refusal(step)
    if phase is not None:
        return phase
    blocked = guard_write_door(work_dir(essay_id))
    if blocked is not None:
        return blocked

    clean_action = action.strip()
    if clean_action == "create":
        return _writing_sheet_create(
            essay_id=essay_id,
            step=step,
            title=title,
            sections=sections,
            word_target=word_target,
            voice_hint=voice_hint,
            preview_fingerprint=previewFingerprint,
        )
    return _writing_sheet_import(
        essay_id=essay_id,
        step=step,
        source_path=source_path,
        preview_fingerprint=previewFingerprint,
    )
