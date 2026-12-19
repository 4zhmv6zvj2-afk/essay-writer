"""Extraction, markdown serialization, and seed-note parsing for ``writing-sheet.docx``."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from docx.oxml.ns import qn

from essay_writer.domain.ir import StudentSeedNote
from essay_writer.domain.manuscript_codec import extract_citation_anchors
from essay_writer.domain.stylometry import classify_student_seed
from essay_writer.word.docx_ooxml import iter_body_blocks, iter_table_row_paragraphs
from essay_writer.word.docx_primitives import (
    DOCX_OPEN_ERRORS,
    MAX_DOCX_TEXT_CHARS,
    WORD_TITLE_LIMIT,
    docx_style_names,
    open_docx_safe,
    paragraph_style_name,
    paragraph_text,
    strip_control_and_bidi,
)

INSTRUCTIONS_START_MARKER: Final[str] = "[Instructions]"
INSTRUCTIONS_END_MARKER: Final[str] = "[End instructions]"
GUIDE_START_MARKER: Final[str] = "[Section guide]"
GUIDE_END_MARKER: Final[str] = "[End section guide]"
DRAFT_LABEL: Final[str] = "Your draft:"
DRAFT_PLACEHOLDER: Final[str] = "[Type or click Dictate here to write this section.]"

INSTRUCTIONS_FILL: Final[str] = "EEF3F8"
INSTRUCTIONS_BORDER: Final[str] = "4A6FA5"
GUIDE_FILL: Final[str] = "F2F4F7"
GUIDE_BORDER: Final[str] = "9AA5B1"
MAX_WRITING_SHEET_HEADING_CHARS: Final[int] = 160

_GUIDE_FILL_RGB: Final[tuple[int, int, int]] = (0xF2, 0xF4, 0xF7)
_INSTRUCTIONS_FILL_RGB: Final[tuple[int, int, int]] = (0xEE, 0xF3, 0xF8)
_GUIDE_BORDER_RGB: Final[tuple[int, int, int]] = (0x9A, 0xA5, 0xB1)
_INSTRUCTIONS_BORDER_RGB: Final[tuple[int, int, int]] = (0x4A, 0x6F, 0xA5)
_MUTED_RUN_RGB: Final[tuple[int, int, int]] = (0x4A, 0x55, 0x68)
_COLORSYNC_TOLERANCE: Final[int] = 4

_ZERO_WIDTH_RE: Final[re.Pattern[str]] = re.compile(r"[\u200b\u200c\u200d\ufeff]")
LEADING_HASHES_RE: Final[re.Pattern[str]] = re.compile(r"^#{1,6}\s+")
_ESCAPED_LEADING_HASHES: Final[re.Pattern[str]] = re.compile(r"^\\(#{1,6}\s+)")
_RAW_LEADING_HASHES: Final[re.Pattern[str]] = re.compile(r"^(#{1,6})(\s+)")
_BULLET_PREFIX_RE: Final[re.Pattern[str]] = re.compile(r"^(?:[-*•–—]\s+|\d{1,2}[.)]\s+)")

_INSTRUCTIONS_START_RE: Final[re.Pattern[str]] = re.compile(r"^\[instructions\]$", re.IGNORECASE)
_INSTRUCTIONS_END_RE: Final[re.Pattern[str]] = re.compile(
    r"^\[end\s*instructions\](?:\s*(.*))?$", re.IGNORECASE
)
_GUIDE_START_RE: Final[re.Pattern[str]] = re.compile(r"^\[section\s*guide\]$", re.IGNORECASE)
_GUIDE_END_RE: Final[re.Pattern[str]] = re.compile(
    r"^\[end\s*section\s*guide\](?:\s*(.*))?$", re.IGNORECASE
)
_DRAFT_LABEL_RE: Final[re.Pattern[str]] = re.compile(
    r"^your\s*draft\s*:(?:\s*(.*))?$", re.IGNORECASE
)
_DRAFT_PLACEHOLDER_RE: Final[re.Pattern[str]] = re.compile(
    r"\[type\s+or\s+click\s+dictate\s+here\s+to\s+write\s+this\s+section\.?\]",
    re.IGNORECASE,
)

_WRITING_SHEET_MARKERS: Final[frozenset[str]] = frozenset(
    {
        INSTRUCTIONS_START_MARKER,
        INSTRUCTIONS_END_MARKER,
        GUIDE_START_MARKER,
        GUIDE_END_MARKER,
        DRAFT_LABEL,
        DRAFT_PLACEHOLDER,
    }
)

_W_PPR: Final[str] = qn("w:pPr")
_W_SHD: Final[str] = qn("w:shd")
_W_FILL: Final[str] = qn("w:fill")
_W_PBDR: Final[str] = qn("w:pBdr")
_W_LEFT: Final[str] = qn("w:left")
_W_COLOR: Final[str] = qn("w:color")
_W_TC: Final[str] = qn("w:tc")
_W_TCPR: Final[str] = qn("w:tcPr")
_W_NUMPR: Final[str] = qn("w:numPr")
_W_NUMID: Final[str] = qn("w:numId")
_W_VAL: Final[str] = qn("w:val")
_W_OUTLINELVL: Final[str] = qn("w:outlineLvl")
_W_R: Final[str] = qn("w:r")
_W_RPR: Final[str] = qn("w:rPr")
_W_T: Final[str] = qn("w:t")
_W_SZ: Final[str] = qn("w:sz")
_W_I: Final[str] = qn("w:i")


@dataclass(frozen=True)
class _ExtractedEntry:
    text: str
    style_name: str
    p_el: Any
    box_styled: bool
    is_bullet: bool


def _unwrap_p_el(para: Any) -> Any:
    return getattr(para, "_p", para)


def _parse_hex_rgb(raw: str | None) -> tuple[int, int, int] | None:
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip().lstrip("#")
    if len(cleaned) != 6:
        return None
    try:
        return (int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16))
    except ValueError:
        return None


def _near_rgb(
    rgb: tuple[int, int, int] | None,
    targets: tuple[tuple[int, int, int], ...],
    tolerance: int = _COLORSYNC_TOLERANCE,
) -> bool:
    if rgb is None:
        return False
    return any(
        abs(rgb[0] - tr) <= tolerance
        and abs(rgb[1] - tg) <= tolerance
        and abs(rgb[2] - tb) <= tolerance
        for tr, tg, tb in targets
    )


def _has_box_shading(para: Any) -> bool:
    """True when a paragraph (or enclosing cell) carries generated guide or instructions fill."""
    p_el = _unwrap_p_el(para)
    if p_el is None:
        return False
    p_pr = p_el.find(_W_PPR)
    if p_pr is not None:
        shd = p_pr.find(_W_SHD)
        if shd is not None and _near_rgb(
            _parse_hex_rgb(shd.get(_W_FILL)), (_GUIDE_FILL_RGB, _INSTRUCTIONS_FILL_RGB)
        ):
            return True
    parent = p_el.getparent() if hasattr(p_el, "getparent") else None
    if parent is not None and getattr(parent, "tag", None) == _W_TC:
        tc_pr = parent.find(_W_TCPR)
        if tc_pr is not None:
            shd = tc_pr.find(_W_SHD)
            if shd is not None and _near_rgb(
                _parse_hex_rgb(shd.get(_W_FILL)), (_GUIDE_FILL_RGB, _INSTRUCTIONS_FILL_RGB)
            ):
                return True
    return False


def _has_guide_box_shading(para: Any) -> bool:
    """True when a paragraph carries the generated section-guide or instructions box fill."""
    return _has_box_shading(para)


def _has_box_border(p_el: Any) -> bool:
    p_pr = p_el.find(_W_PPR)
    if p_pr is None:
        return False
    p_bdr = p_pr.find(_W_PBDR)
    if p_bdr is None:
        return False
    left = p_bdr.find(_W_LEFT)
    if left is None:
        return False
    return _near_rgb(
        _parse_hex_rgb(left.get(_W_COLOR)), (_GUIDE_BORDER_RGB, _INSTRUCTIONS_BORDER_RGB)
    )


def _has_muted_guide_runs(p_el: Any) -> bool:
    text_runs = [
        r for r in p_el.findall(_W_R) if any((t.text or "").strip() for t in r.findall(_W_T))
    ]
    if not text_runs:
        return False
    for run in text_runs:
        r_pr = run.find(_W_RPR)
        if r_pr is None:
            return False
        color_el = r_pr.find(_W_COLOR)
        is_muted = color_el is not None and _near_rgb(
            _parse_hex_rgb(color_el.get(_W_VAL)), (_MUTED_RUN_RGB,)
        )
        sz_el = r_pr.find(_W_SZ)
        i_el = r_pr.find(_W_I)
        is_small_italic = False
        if sz_el is not None and i_el is not None:
            i_val = (i_el.get(_W_VAL) or "").strip().casefold()
            if i_val not in {"0", "false"}:
                try:
                    is_small_italic = int(sz_el.get(_W_VAL) or "99") <= 18
                except ValueError:
                    is_small_italic = False
        if not (is_muted or is_small_italic):
            return False
    return True


def _is_box_styled(p_el: Any) -> bool:
    return _has_box_shading(p_el) or _has_box_border(p_el) or _has_muted_guide_runs(p_el)


def _is_native_bullet(p_el: Any, style_name: str) -> bool:
    p_pr = p_el.find(_W_PPR)
    if p_pr is not None:
        num_pr = p_pr.find(_W_NUMPR)
        if num_pr is not None:
            num_id = num_pr.find(_W_NUMID)
            if num_id is None or (num_id.get(_W_VAL) or "").strip() != "0":
                return True
    folded = style_name.casefold()
    return folded.startswith(("list bullet", "list number", "list paragraph"))


def _outline_level(p_el: Any) -> int | None:
    p_pr = p_el.find(_W_PPR)
    if p_pr is None:
        return None
    lvl_el = p_pr.find(_W_OUTLINELVL)
    if lvl_el is None:
        return None
    try:
        return int(lvl_el.get(_W_VAL) or "")
    except ValueError:
        return None


def _is_heading_one(style_name: str, p_el: Any = None) -> bool:
    compact = style_name.casefold().replace(" ", "")
    if compact == "heading1":
        return True
    if p_el is not None and compact not in {"title", "subtitle"}:
        return _outline_level(p_el) == 0
    return False


def _is_heading_two(style_name: str, p_el: Any = None) -> bool:
    compact = style_name.casefold().replace(" ", "")
    if compact == "heading2":
        return True
    if p_el is not None and compact not in {"title", "subtitle"}:
        return _outline_level(p_el) == 1
    return False


def _collapse_soft_breaks(text: str) -> str:
    """Strip zero-width/control/BiDi characters and collapse soft breaks and NBSP spacing."""
    cleaned = _ZERO_WIDTH_RE.sub("", strip_control_and_bidi(text))
    return " ".join(cleaned.split())


def _is_sheet_marker(text: str) -> bool:
    return bool(
        text in _WRITING_SHEET_MARKERS
        or _INSTRUCTIONS_START_RE.match(text)
        or _INSTRUCTIONS_END_RE.match(text)
        or _GUIDE_START_RE.match(text)
        or _GUIDE_END_RE.match(text)
        or _DRAFT_LABEL_RE.match(text)
        or _DRAFT_PLACEHOLDER_RE.fullmatch(text)
    )


def _strip_draft_placeholder(text: str) -> str:
    if not text:
        return ""
    return " ".join(_DRAFT_PLACEHOLDER_RE.sub(" ", text).split()).strip()


def _split_paragraph_entries(
    raw_text: str,
    style_name: str,
    p_el: Any,
) -> list[_ExtractedEntry]:
    box_styled = _is_box_styled(p_el)
    is_bullet = _is_native_bullet(p_el, style_name)
    if "\n" in raw_text:
        raw_lines = [_collapse_soft_breaks(ln) for ln in raw_text.splitlines()]
        lines = [ln for ln in raw_lines if ln]
        has_marker_line = any(_is_sheet_marker(ln) for ln in lines)
        bullet_line_count = sum(1 for ln in lines if _BULLET_PREFIX_RE.match(ln))
        if len(lines) >= 2 and (has_marker_line or bullet_line_count >= 2):
            return [
                _ExtractedEntry(
                    text=ln,
                    style_name=style_name,
                    p_el=p_el,
                    box_styled=box_styled,
                    is_bullet=is_bullet,
                )
                for ln in lines
            ]
    return [
        _ExtractedEntry(
            text=_collapse_soft_breaks(raw_text),
            style_name=style_name,
            p_el=p_el,
            box_styled=box_styled,
            is_bullet=is_bullet,
        )
    ]


def _collect_document_entries(document: Any) -> list[_ExtractedEntry]:
    style_names = docx_style_names(document)
    entries: list[_ExtractedEntry] = []
    total_chars = 0

    def _account_chars(raw: str) -> None:
        nonlocal total_chars
        total_chars += len(raw)
        if total_chars > MAX_DOCX_TEXT_CHARS:
            raise ValueError("Word document text exceeds size limit.")

    for kind, block in iter_body_blocks(document):
        if kind == "p":
            raw_text = paragraph_text(block)
            _account_chars(raw_text)
            entries.extend(
                _split_paragraph_entries(raw_text, paragraph_style_name(block, style_names), block)
            )
        elif kind == "tbl":
            for row in iter_table_row_paragraphs(block):
                row_items: list[list[_ExtractedEntry]] = []
                row_has_special = len(row) == 1
                for cell_ps in row:
                    cell_entries: list[_ExtractedEntry] = []
                    for p_el in cell_ps:
                        raw_text = paragraph_text(p_el)
                        _account_chars(raw_text)
                        style = paragraph_style_name(p_el, style_names)
                        split = _split_paragraph_entries(raw_text, style, p_el)
                        for item in split:
                            if (
                                item.box_styled
                                or _is_sheet_marker(item.text)
                                or _is_heading_one(item.style_name, item.p_el)
                                or _is_heading_two(item.style_name, item.p_el)
                            ):
                                row_has_special = True
                        cell_entries.extend(split)
                    row_items.append(cell_entries)

                if row_has_special:
                    for cell_entries in row_items:
                        entries.extend(cell_entries)
                else:
                    cell_texts = [
                        " ".join(e.text for e in cell_entries if e.text).strip()
                        for cell_entries in row_items
                    ]
                    non_empty_cells = [c for c in cell_texts if c]
                    if non_empty_cells:
                        first_entry = next(
                            e for cell_entries in row_items for e in cell_entries if e.text
                        )
                        entries.append(
                            _ExtractedEntry(
                                text=" | ".join(non_empty_cells),
                                style_name=first_entry.style_name,
                                p_el=first_entry.p_el,
                                box_styled=False,
                                is_bullet=False,
                            )
                        )
    return entries


def _fallback_heading_indices(entries: Sequence[_ExtractedEntry]) -> set[int]:
    """Identify non-empty, non-marker, unshaded paragraphs immediately preceding ``[Section guide]``."""
    indices: set[int] = set()
    prev_non_empty: int | None = None
    for idx, entry in enumerate(entries):
        if not entry.text:
            continue
        if _GUIDE_START_RE.match(entry.text) and prev_non_empty is not None:
            prev = entries[prev_non_empty]
            if (
                not _is_heading_one(prev.style_name, prev.p_el)
                and not _is_sheet_marker(prev.text)
                and not prev.box_styled
            ):
                indices.add(prev_non_empty)
        prev_non_empty = idx
    return indices


def _append_student_text(
    current: dict[str, Any],
    text: str,
    *,
    is_bullet: bool,
) -> None:
    cleaned = _strip_draft_placeholder(text)
    if not cleaned:
        return
    if is_bullet and not _BULLET_PREFIX_RE.match(cleaned):
        cleaned = f"- {cleaned}"
    current["paragraphs"].append(cleaned)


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
        paragraphs: list[str] = []
        if isinstance(raw_paragraphs, Sequence) and not isinstance(
            raw_paragraphs, (str, bytes, bytearray)
        ):
            for p in raw_paragraphs:
                if isinstance(p, str) and p.strip():
                    escaped = "\n".join(
                        _RAW_LEADING_HASHES.sub(r"\\\1\2", ln) for ln in p.strip().splitlines()
                    )
                    paragraphs.append(escaped)
        if paragraphs:
            blocks.append(f"## {heading}\n\n" + "\n\n".join(paragraphs))
        else:
            blocks.append(f"## {heading}")
    if not blocks:
        return ""
    return "\n\n".join(blocks) + "\n"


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
            if LEADING_HASHES_RE.match(stripped):
                if current_blocks:
                    section_items.append((current_id, current_blocks))
                    current_blocks = []
                sec_idx += 1
                current_id = f"sec-{sec_idx}"
                lines = [ln.strip() for ln in stripped.splitlines() if ln.strip()]
                if len(lines) > 1:
                    body = "\n".join(
                        _ESCAPED_LEADING_HASHES.sub(r"\1", ln) for ln in lines[1:]
                    ).strip()
                    if body:
                        current_blocks.append(body)
            else:
                if sec_idx == 0:
                    sec_idx = 1
                    current_id = "sec-1"
                unescaped = "\n".join(
                    _ESCAPED_LEADING_HASHES.sub(r"\1", ln) for ln in stripped.splitlines()
                ).strip()
                if unescaped:
                    current_blocks.append(unescaped)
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


def extract_writing_sheet(source: Path | bytes | bytearray) -> dict[str, Any]:
    """Safely extract student-written prose from a returned ``writing-sheet.docx``."""
    try:
        document = open_docx_safe(source)
    except OSError:
        raise
    except DOCX_OPEN_ERRORS as exc:
        raise ValueError(f"Word document could not be opened: {exc}") from exc

    entries = _collect_document_entries(document)
    has_h1 = any(_is_heading_one(e.style_name, e.p_el) for e in entries)
    fallback_headings = _fallback_heading_indices(entries)

    visible_title = ""
    in_instructions = False
    instructions_is_box = False
    in_guide = False
    guide_is_box = False
    after_guide_end = False
    awaiting_draft_start = False
    sections: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None

    for idx, entry in enumerate(entries):
        text = entry.text
        box_styled = entry.box_styled
        is_section_heading = (
            _is_heading_one(entry.style_name, entry.p_el)
            or (not has_h1 and _is_heading_two(entry.style_name, entry.p_el))
            or idx in fallback_headings
        )
        if is_section_heading:
            in_instructions = False
            instructions_is_box = False
            in_guide = False
            guide_is_box = False
            after_guide_end = False
            heading_text = text[:MAX_WRITING_SHEET_HEADING_CHARS].strip()
            if heading_text:
                current = {"heading": heading_text, "paragraphs": []}
                sections.append(current)
                awaiting_draft_start = True
            continue

        if not text:
            continue

        if _INSTRUCTIONS_START_RE.match(text):
            in_instructions = True
            instructions_is_box = box_styled
            continue
        instr_end = _INSTRUCTIONS_END_RE.match(text)
        if instr_end is not None:
            in_instructions = False
            instructions_is_box = False
            remainder = (instr_end.group(1) or "").strip()
            if not remainder:
                continue
            text = remainder
            box_styled = False
        if in_instructions:
            if instructions_is_box and not box_styled:
                in_instructions = False
                instructions_is_box = False
            else:
                continue

        if _GUIDE_START_RE.match(text):
            if current is not None:
                in_guide = True
                guide_is_box = box_styled
                after_guide_end = False
            continue
        guide_end = _GUIDE_END_RE.match(text)
        if guide_end is not None:
            if current is not None:
                in_guide = False
                guide_is_box = False
                awaiting_draft_start = True
                after_guide_end = True
            remainder = (guide_end.group(1) or "").strip()
            if not remainder or current is None:
                continue
            text = remainder
            box_styled = False

        if current is not None:
            draft_match = _DRAFT_LABEL_RE.match(text)
            if draft_match is not None and (
                in_guide or awaiting_draft_start or not after_guide_end
            ):
                in_guide = False
                guide_is_box = False
                after_guide_end = True
                awaiting_draft_start = False
                remainder = (draft_match.group(1) or "").strip()
                if remainder:
                    _append_student_text(current, remainder, is_bullet=entry.is_bullet)
                continue

        if box_styled and not after_guide_end:
            continue

        if current is None:
            if not visible_title:
                visible_title = text[:WORD_TITLE_LIMIT].strip()
            continue

        if in_guide:
            if guide_is_box and not box_styled:
                in_guide = False
                guide_is_box = False
                after_guide_end = True
                awaiting_draft_start = True
            else:
                continue

        cleaned = _strip_draft_placeholder(text)
        if not cleaned:
            continue

        if awaiting_draft_start:
            draft_match = _DRAFT_LABEL_RE.match(cleaned)
            if draft_match is not None:
                after_guide_end = True
                awaiting_draft_start = False
                remainder = (draft_match.group(1) or "").strip()
                if remainder:
                    _append_student_text(current, remainder, is_bullet=entry.is_bullet)
                continue
            awaiting_draft_start = False

        _append_student_text(current, cleaned, is_bullet=entry.is_bullet)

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
