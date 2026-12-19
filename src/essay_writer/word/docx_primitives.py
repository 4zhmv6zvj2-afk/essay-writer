"""Leaf Word document styling, paragraph, heading, and save primitives."""

from __future__ import annotations

import io
import re
import zipfile
from collections.abc import Iterator, Mapping
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.exceptions import PythonDocxError
from docx.opc.exceptions import PackageNotFoundError
from docx.oxml import OxmlElement
from docx.oxml.exceptions import XmlchemyError
from docx.oxml.ns import qn
from docx.shared import Cm, Inches, Pt, RGBColor
from lxml import etree

from essay_writer.brief.cover_spec import cover_residue_line
from essay_writer.citations.textutil import is_reference_heading
from essay_writer.diagnostics.incident import note
from essay_writer.model_contract import ContractRefusal, parse_word_title
from essay_writer.student_voice import for_word, prose_for_surface, strip_word_labels
from essay_writer.word.docx_ooxml import (
    MAX_DOCX_COMPRESSION_RATIO,
    MAX_DOCX_ENTRIES,
    MAX_DOCX_FILE_BYTES,
    MAX_DOCX_MEMBER_BYTES,
    MAX_DOCX_MEMBER_NAME_BYTES,
    MAX_DOCX_REL_TARGET_LEN,
    MAX_DOCX_RELS_BYTES,
    MAX_DOCX_RELS_ENTRIES,
    MAX_DOCX_TABLE_CELLS,
    MAX_DOCX_TOTAL_UNCOMPRESSED,
    MIN_COMPRESSION_RATIO_CHECK_BYTES,
    extract_docx_note_paragraphs_from_bytes,
    find_zip_member,
    has_unsafe_xml_decl,
    is_unsafe_zip_member_name,
    iter_body_blocks,
    iter_note_part_roots,
    iter_table_row_paragraphs,
    parse_xml_safe,
    read_zip_member_bounded,
    strip_control_and_bidi,
)
from essay_writer.word.docx_ooxml import (
    read_docx_bytes_bounded as _read_docx_bytes_bounded,
)
from essay_writer.word.docx_ooxml import (
    validate_docx_archive as _validate_docx_archive,
)
from essay_writer.workspace.durable import refuse_repo_write, replace_bytes

if TYPE_CHECKING:
    from docx.document import Document as DocumentType

WORD_TITLE_LIMIT = 255
WORD_TITLE_SPARE = "Essay"
HASH_HEADING = re.compile(r"^(#{1,6})[ \t]+(\S(?:[^\r\n]*\S)?)[ \t]*$")
MAX_DOCX_TEXT_CHARS = 2_000_000
MAX_FOOTER_XML_BYTES = 2 * 1024 * 1024

MAX_TUTOR_COMMENTS: Final[int] = 200
MAX_TUTOR_COMMENT_CHARS: Final[int] = 2_000
MAX_TUTOR_EXCERPT_CHARS: Final[int] = 400
MAX_TUTOR_AUTHOR_CHARS: Final[int] = 120
MAX_TUTOR_DATE_CHARS: Final[int] = 64
MAX_TUTOR_HEADING_CHARS: Final[int] = 200
MAX_COMMENTS_XML_BYTES: Final[int] = 2 * 1024 * 1024
MAX_STYLES_XML_BYTES: Final[int] = 2 * 1024 * 1024

_SAFE_ISO_DATE_RE: Final[re.Pattern[str]] = re.compile(
    r"^\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?(?:Z|[+-]\d{2}:?\d{2})?)?$"
)
_LEADING_HEADING_PREFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:#{1,6}\s+)?(?:\d+(?:\.\d+){0,3}[.)]?\s+)?"
)
_REF_HEADING_EXTRA: Final[frozenset[str]] = frozenset(
    {
        "references",
        "reference list",
        "list of references",
        "bibliography",
        "works cited",
    }
)

_REEXPORTED_OOXML = (
    MAX_DOCX_COMPRESSION_RATIO,
    MAX_DOCX_ENTRIES,
    MAX_DOCX_FILE_BYTES,
    MAX_DOCX_MEMBER_BYTES,
    MAX_DOCX_MEMBER_NAME_BYTES,
    MAX_DOCX_REL_TARGET_LEN,
    MAX_DOCX_RELS_BYTES,
    MAX_DOCX_RELS_ENTRIES,
    MAX_DOCX_TABLE_CELLS,
    MAX_DOCX_TOTAL_UNCOMPRESSED,
    MIN_COMPRESSION_RATIO_CHECK_BYTES,
    extract_docx_note_paragraphs_from_bytes,
    iter_body_blocks,
    iter_table_row_paragraphs,
)
_has_unsafe_xml_decl = has_unsafe_xml_decl
_is_unsafe_zip_member_name = is_unsafe_zip_member_name
_find_zip_member = find_zip_member


def read_docx_bytes_bounded(path: Path) -> bytes:
    """Read a Word document file once without following symlinks into bounded bytes."""
    return _read_docx_bytes_bounded(path, max_bytes=MAX_DOCX_FILE_BYTES)


def validate_docx_archive(source: Path | bytes | bytearray) -> None:
    """Enforce compressed size, member count, path/symlink, relationship, and uncompressed bounds."""
    _validate_docx_archive(source, max_bytes=MAX_DOCX_FILE_BYTES)


DOCX_OPEN_ERRORS = (
    OSError,
    ValueError,
    TypeError,
    KeyError,
    AttributeError,
    RecursionError,
    zipfile.BadZipFile,
    PackageNotFoundError,
    PythonDocxError,
    XmlchemyError,
    etree.LxmlError,
)


def new_docx() -> DocumentType:
    """Create and return a fresh blank Word document."""
    return Document()


def open_docx_safe(source: Path | str | bytes | bytearray) -> DocumentType:
    """Validate OOXML ZIP/XML limits and open a Word document safely."""
    try:
        raw = (
            bytes(source)
            if isinstance(source, (bytes, bytearray))
            else read_docx_bytes_bounded(Path(source))
        )
        validate_docx_archive(raw)
        document = Document(io.BytesIO(raw))
    except OSError:
        raise
    except DOCX_OPEN_ERRORS as exc:
        raise ValueError(f"Word document could not be opened: {exc}") from exc
    if document.element is None or document.element.body is None:
        raise ValueError("Word document has no body.")
    return document


def _style_names_from_element(element: Any) -> dict[str, str]:
    """Map OOXML w:styleId to UI style name from a ``<w:styles>`` XML element."""
    mapping: dict[str, str] = {}
    if element is None:
        return mapping
    try:
        from docx.styles import BabelFish

        style_tag = qn("w:style")
        name_tag = qn("w:name")
        style_id_attr = qn("w:styleId")
        val_attr = qn("w:val")
        for child in element:
            if getattr(child, "tag", None) != style_tag:
                continue
            sid = child.get(style_id_attr)
            if not sid:
                continue
            name_el = child.find(name_tag)
            raw = name_el.get(val_attr) if name_el is not None else None
            ui = BabelFish.internal2ui(raw) if raw else sid
            mapping[sid] = ui or raw or sid
    except (AttributeError, KeyError, TypeError, ValueError, XmlchemyError, etree.LxmlError):
        return mapping
    return mapping


def docx_style_names(document: Any) -> dict[str, str]:
    """Map OOXML w:styleId to UI style name without running XPath queries."""
    try:
        styles_part = getattr(document, "styles", None)
        element = getattr(styles_part, "element", None)
    except (AttributeError, KeyError, TypeError, ValueError, XmlchemyError, etree.LxmlError):
        return {}
    return _style_names_from_element(element)


def paragraph_style_name(
    paragraph: Any,
    style_names: Mapping[str, str] | None = None,
) -> str:
    """Resolve one paragraph's style name without python-docx CT_Styles XPath lookups."""
    p_el = getattr(paragraph, "_p", None)
    if p_el is None:
        if getattr(paragraph, "tag", None) == _W_P:
            p_el = paragraph
        else:
            return ""
    p_pr = p_el.find(qn("w:pPr"))
    p_style = p_pr.find(qn("w:pStyle")) if p_pr is not None else None
    if p_style is None:
        return "Normal"
    sid = p_style.get(qn("w:val"))
    if not sid:
        return "Normal"
    if style_names is not None and sid in style_names:
        return style_names[sid]
    return sid


def iter_table_tc_elements(
    table: Any,
    *,
    max_cells: int = MAX_DOCX_TABLE_CELLS,
) -> Iterator[Any]:
    """Yield unique <w:tc> elements directly without triggering python-docx row.cells expansion."""
    tbl = getattr(table, "_tbl", None)
    if tbl is None:
        return
    # Keep strong references to <w:tc> elements so CPython cannot recycle lxml proxy ids.
    seen: set[Any] = set()
    emitted = 0
    for tr in tbl.tr_lst:
        for tc in tr.tc_lst:
            if tc in seen:
                continue
            seen.add(tc)
            yield tc
            emitted += 1
            if emitted >= max_cells:
                return


def tc_text(tc: Any) -> str:
    """Extract revision-aware paragraph text from one <w:tc> element without calling row.cells."""
    paragraphs = [paragraph_text(p_el) for p_el in tc.findall(qn("w:p"))]
    return "\n".join(paragraphs)


def extract_docx_text(path: Path) -> str:
    """Read a Word document in body order, emitting each table row as a pipe-delimited line."""
    document = open_docx_safe(path)
    chunks: list[str] = []
    total_chars = 0
    for kind, block in iter_body_blocks(document):
        if kind == "p":
            text = paragraph_text(block)
            chunks.append(text)
            total_chars += len(text) + 1
            if total_chars >= MAX_DOCX_TEXT_CHARS:
                return "\n".join(chunks)[:MAX_DOCX_TEXT_CHARS]
        elif kind == "tbl":
            # Strong references to <w:tc> elements prevent CPython lxml proxy id reuse.
            seen_cells: set[Any] = set()
            emitted_cells = 0
            for tr in getattr(block, "tr_lst", ()):
                row_cells: list[str] = []
                for tc in getattr(tr, "tc_lst", ()):
                    if tc in seen_cells:
                        continue
                    seen_cells.add(tc)
                    emitted_cells += 1
                    if emitted_cells > MAX_DOCX_TABLE_CELLS:
                        break
                    raw_cell = tc_text(tc)
                    cell_clean = " ".join(
                        part.strip() for part in raw_cell.splitlines() if part.strip()
                    )
                    row_cells.append(cell_clean)
                if row_cells and any(row_cells):
                    line = " | ".join(row_cells)
                    chunks.append(line)
                    total_chars += len(line) + 1
                    if total_chars >= MAX_DOCX_TEXT_CHARS:
                        return "\n".join(chunks)[:MAX_DOCX_TEXT_CHARS]
                if emitted_cells >= MAX_DOCX_TABLE_CELLS:
                    break
    return "\n".join(chunks)


class EmptyFooter(Exception):
    """write_docx refuses to save a file whose footer has no page field."""


def font(run, size: int, *, bold: bool = False, italic: bool = False) -> None:
    """Apply standard Arial font styling and explicit XML font family attributes to a run."""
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


def page_number(paragraph) -> None:
    """Insert an updatable Word PAGE field into a footer paragraph."""
    run = paragraph.add_run()
    font(run, 12)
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


def style_document(
    document: DocumentType,
    essay_id: str | None = None,
    *,
    page_layout: Mapping[str, Any] | None = None,
    different_first_page: bool = False,
) -> None:
    """Apply page size, margins, Normal typography, footer page field, and blank author properties."""
    if page_layout is not None:
        layout = dict(page_layout)
    elif essay_id:
        from essay_writer.brief.assignment_gate import layout_for

        layout = layout_for(essay_id)
    else:
        layout = {}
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
    page_number(footer)
    if different_first_page:
        section.different_first_page_header_footer = True
    document.core_properties.author = ""
    document.core_properties.last_modified_by = ""
    document.core_properties.comments = ""
    document.core_properties.category = ""


def heading_parts(text: str) -> tuple[int, str]:
    """Parse optional markdown hash heading markers into a capped Word heading level and title."""
    match = HASH_HEADING.match(text.strip())
    if match is None:
        return 1, text.strip()
    return min(len(match.group(1)), 3), match.group(2).strip()


def docx_temp(path: Path) -> Path:
    """The one temporary name for a Word file that is still being written."""
    return Path(path).with_suffix(".docx.tmp")


_STALE_STYLES_WITH_EFFECTS_REL = (
    "http://schemas.microsoft.com/office/2007/relationships/stylesWithEffects"
)


def drop_stale_styles_with_effects(document) -> None:
    """Drop python-docx's out-of-sync default stylesWithEffects.xml part before saving."""
    part = getattr(document, "part", None)
    rels = getattr(part, "rels", None)
    if rels is None:
        return
    stale_rids = [
        rid
        for rid, rel in list(rels.items())
        if getattr(rel, "reltype", None) == _STALE_STYLES_WITH_EFFECTS_REL
    ]
    for rid in stale_rids:
        del rels[rid]


def save_docx(path: Path, document) -> None:
    """Serialize a Word file in memory, then atomically replace the destination."""

    destination = Path(path)
    refuse_repo_write(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    drop_stale_styles_with_effects(document)
    buffer = io.BytesIO()
    document.save(buffer)
    replace_bytes(destination, buffer.getvalue())


def paragraph(
    document: DocumentType,
    text: str,
    *,
    center: bool = False,
    justify: bool = False,
    size: int = 12,
    bold: bool = False,
    clean: bool = True,
):
    """Append a styled body paragraph to a Word document, returning None for empty prose."""
    cleaned = prose_for_surface(text, "word") if clean else text
    if not isinstance(cleaned, str) or not cleaned.strip():
        return None
    if center:
        alignment = WD_ALIGN_PARAGRAPH.CENTER
    elif justify:
        alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    else:
        alignment = WD_ALIGN_PARAGRAPH.LEFT
    para = document.add_paragraph()
    para.alignment = alignment
    para.paragraph_format.line_spacing = 1.5
    run = para.add_run(cleaned)
    font(run, size, bold=bold)
    return para


def hanging_paragraph(document: DocumentType):
    """Append a 1.5-spaced left-aligned paragraph with a 0.5-inch hanging indent."""
    para = document.add_paragraph()
    para.alignment = WD_ALIGN_PARAGRAPH.LEFT
    para.paragraph_format.line_spacing = 1.5
    para.paragraph_format.left_indent = Inches(0.5)
    para.paragraph_format.first_line_indent = Inches(-0.5)
    return para


def add_heading(
    document: DocumentType,
    text: str,
    *,
    level: int = 1,
    size: int = 14,
    clean: bool = True,
):
    """Append a styled heading to a Word document."""
    level, title = heading_parts(text) if level == 1 else (level, text.strip())
    heading = document.add_heading(for_word(title) if clean else title, level=level)
    heading.alignment = WD_ALIGN_PARAGRAPH.LEFT
    heading.paragraph_format.line_spacing = 1.5
    for run in heading.runs:
        font(run, size, bold=True)
    return heading


def write_body(document: DocumentType, text: str, *, justify: bool, heading_size: int = 14) -> None:
    """Write markdown-headed body lines to a Word document."""
    if not text.strip():
        return
    for line in text.splitlines():
        if not line.strip():
            continue
        match = HASH_HEADING.match(line.strip())
        if match:
            add_heading(document, line, level=1, size=heading_size)
            continue
        paragraph(document, line, justify=justify)


def flat_title(value: object) -> str:
    """Flatten whitespace and strip house Word labels from a candidate title value."""
    if not isinstance(value, str):
        return ""
    return " ".join(strip_word_labels(value).split())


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
    banned = flat_title(opening)

    def usable(value: object, *, reject_opening: bool) -> str:

        text = flat_title(value)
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
    spare = flat_title(fallback)
    if not spare or len(spare) > WORD_TITLE_LIMIT or (banned and spare == banned):
        note(
            "word-title-spare",
            severity="info",
            disposition="fallback",
            tool="word",
            step="title",
        )
        spare = WORD_TITLE_SPARE
    return spare[:WORD_TITLE_LIMIT]


_W_P = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}p"
_W_T = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}t"
_W_TAB = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}tab"
_W_BR = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}br"
_W_CR = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}cr"
_W_NO_BREAK_HYPHEN = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}noBreakHyphen"
_W_FLD_CHAR = qn("w:fldChar")
_W_FLD_CHAR_TYPE = qn("w:fldCharType")
_W_FLD_SIMPLE = qn("w:fldSimple")
_W_INSTR_ATTR = qn("w:instr")
_W_INSTR_TEXT = qn("w:instrText")
_XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
SKIP_REVISION_TAGS = frozenset(
    {
        qn("w:del"),
        qn("w:moveFrom"),
        qn("w:pPr"),
        qn("w:rPr"),
        qn("w:delText"),
        _W_INSTR_TEXT,
        qn("w:fldData"),
        "{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback",
    }
)
_SKIP_REVISION_TAGS = SKIP_REVISION_TAGS
_SKIP_REVISION_TAGS_KEEP_INSTR = SKIP_REVISION_TAGS - {_W_INSTR_TEXT}
COVER_WORD_COUNT_RE = re.compile(r"(?i)^(?:word count|counted words)\s*:\s*\d+\s*$")


def _collect_revision_text(node: Any, out: list[str], *, root: Any) -> None:
    for child in node:
        tag = child.tag
        if tag in SKIP_REVISION_TAGS:
            continue
        if tag == _W_P and child is not root:
            continue
        if tag == _W_T:
            if child.text:
                out.append(child.text)
            continue
        if tag == _W_NO_BREAK_HYPHEN:
            out.append("-")
            continue
        if tag == _W_TAB:
            out.append("\t")
            continue
        if tag in (_W_BR, _W_CR):
            out.append("\n")
            continue
        _collect_revision_text(child, out, root=root)


def _collect_revision_text_without_citations(p_el: Any) -> str:
    chunks: list[str] = []
    depth = 0
    in_result = False
    instr_parts: list[str] = []
    result_parts: list[str] = []

    def _walk(node: Any) -> None:
        nonlocal depth, in_result
        tag = getattr(node, "tag", None)
        if tag in _SKIP_REVISION_TAGS_KEEP_INSTR or (tag == _W_P and node is not p_el):
            return
        if tag == _W_FLD_SIMPLE:
            instr = str(node.get(_W_INSTR_ATTR) or "")
            if "CITATION" in instr.upper():
                if depth == 0:
                    chunks.append(" ")
                return
            for child in node:
                _walk(child)
            return
        if tag == _W_FLD_CHAR:
            kind = node.get(_W_FLD_CHAR_TYPE)
            if kind == "begin":
                if depth == 0:
                    instr_parts.clear()
                    result_parts.clear()
                    in_result = False
                depth += 1
            elif kind == "separate" and depth == 1:
                in_result = True
            elif kind == "end" and depth > 0:
                depth -= 1
                if depth == 0:
                    if "CITATION" in "".join(instr_parts).upper():
                        chunks.append(" ")
                    else:
                        chunks.extend(result_parts)
                    instr_parts.clear()
                    result_parts.clear()
                    in_result = False
            return
        if tag == _W_INSTR_TEXT:
            if depth == 1 and not in_result and node.text:
                instr_parts.append(node.text)
            return
        if tag == _W_T:
            if node.text:
                if depth > 0:
                    if in_result:
                        result_parts.append(node.text)
                else:
                    chunks.append(node.text)
            return
        if tag in (_W_TAB, _W_BR, _W_CR, _W_NO_BREAK_HYPHEN):
            piece = "-" if tag == _W_NO_BREAK_HYPHEN else ("\t" if tag == _W_TAB else "\n")
            if depth > 0:
                if in_result:
                    result_parts.append(piece)
            else:
                chunks.append(piece)
            return
        for child in node:
            _walk(child)

    _walk(p_el)
    if depth > 0 and result_parts and "CITATION" not in "".join(instr_parts).upper():
        chunks.extend(result_parts)
    return "".join(chunks)


def paragraph_text(paragraph: Any, *, exclude_citation_fields: bool = False) -> str:
    """Extract revision-aware paragraph text (includes w:ins/w:moveTo, excludes w:del/w:moveFrom)."""
    p_el = getattr(paragraph, "_p", None)
    if p_el is None:
        if getattr(paragraph, "tag", None) == _W_P:
            p_el = paragraph
        else:
            raw = getattr(paragraph, "text", "") or ""
            return strip_control_and_bidi(raw) if isinstance(raw, str) else ""
    if exclude_citation_fields:
        return strip_control_and_bidi(_collect_revision_text_without_citations(p_el))
    parts: list[str] = []
    _collect_revision_text(p_el, parts, root=p_el)
    return strip_control_and_bidi("".join(parts))


def is_page_break_paragraph(p_el: Any) -> bool:
    """True when a paragraph is an empty cover page break (w:br w:type='page')."""
    if paragraph_text(p_el).strip():
        return False
    w_type = qn("w:type")
    stack = [p_el]
    while stack:
        node = stack.pop()
        for child in node:
            tag = getattr(child, "tag", None)
            if tag in SKIP_REVISION_TAGS:
                continue
            if tag == _W_BR and child.get(w_type) == "page":
                return True
            stack.append(child)
    return False


@dataclass(frozen=True)
class DocxBodyExtract:
    """Revision-aware body prose and sections extracted from a Word document."""

    text: str
    text_no_citations: str
    sections: tuple[dict[str, str], ...]


def extract_docx_body(
    document: Any,
    *,
    known_headings: AbstractSet[str] = frozenset(),
) -> DocxBodyExtract:
    """Extract body prose and sections omitting cover, headings, deletions, and References."""
    style_names = docx_style_names(document)
    paras = list(document.paragraphs)

    def _norm_key(value: str) -> str:
        return " ".join(value.split()).casefold()

    start = 0
    non_empty_seen = 0
    for idx, para in enumerate(paras):
        if is_page_break_paragraph(para._p):
            start = idx + 1
            break
        visible = paragraph_text(para._p).strip()
        if not visible:
            continue
        style_name = paragraph_style_name(para, style_names)
        if (
            style_name.casefold().startswith("heading")
            or is_reference_heading(visible)
            or (known_headings and _norm_key(visible) in known_headings)
        ):
            break
        non_empty_seen += 1
        if non_empty_seen >= 25:
            break
    if start == 0:
        non_empty_idx = 0
        for idx, para in enumerate(paras):
            visible = paragraph_text(para._p).strip()
            if not visible:
                continue
            if COVER_WORD_COUNT_RE.match(visible):
                start = idx + 1
                break
            non_empty_idx += 1
            if non_empty_idx >= 10:
                break

    with_cites: list[str] = []
    without_cites: list[str] = []
    parsed_sections: list[dict[str, str]] = []
    heading = ""
    sec_chunks: list[str] = []
    sec_chunks_no_cite: list[str] = []

    def _flush() -> None:
        if heading or sec_chunks or sec_chunks_no_cite:
            parsed_sections.append(
                {
                    "heading": heading,
                    "body": "\n".join(sec_chunks),
                    "body_no_citations": "\n".join(sec_chunks_no_cite),
                }
            )

    for para in paras[start:]:
        visible = paragraph_text(para._p).strip()
        if not visible:
            continue
        if is_reference_heading(visible):
            break
        style_name = paragraph_style_name(para, style_names)
        is_heading = style_name.casefold().startswith("heading") or (
            bool(known_headings) and _norm_key(visible) in known_headings
        )
        if is_heading:
            _flush()
            heading = visible
            sec_chunks = []
            sec_chunks_no_cite = []
            continue
        if cover_residue_line(visible):
            continue
        with_cites.append(visible)
        sec_chunks.append(visible)
        no_cite = paragraph_text(para._p, exclude_citation_fields=True).strip()
        if no_cite:
            without_cites.append(no_cite)
            sec_chunks_no_cite.append(no_cite)
    _flush()
    return DocxBodyExtract(
        text="\n".join(with_cites),
        text_no_citations="\n".join(without_cites),
        sections=tuple(parsed_sections),
    )


_CORE_FIELDS = (
    "title",
    "subject",
    "keywords",
    "category",
    "comments",
    "identifier",
    "content_status",
)


def replace_sequence_token(text: str, old: str, new: str) -> str:
    """Replace old only when it is not the prefix of a longer number."""
    return re.sub(re.escape(old) + r"(?!\d)", new, text)


def _set_xml_text(node: Any, text: str) -> None:
    node.text = text
    if text[:1].isspace() or text[-1:].isspace():
        node.set(_XML_SPACE, "preserve")


def _paragraph_text_nodes(paragraph: Any) -> list[Any]:
    """Text nodes of this paragraph, not text inside a nested paragraph (a text box)."""
    nodes: list[Any] = []
    for node in paragraph.iter(_W_T):
        ancestor = node.getparent()
        nested = False
        while ancestor is not None and ancestor is not paragraph:
            if ancestor.tag == _W_P:
                nested = True
                break
            ancestor = ancestor.getparent()
        if not nested:
            nodes.append(node)
    return nodes


def _rewrite_paragraph(paragraph: Any, old: str, new: str) -> bool:
    nodes = _paragraph_text_nodes(paragraph)
    if not nodes:
        return False
    joined = "".join(node.text or "" for node in nodes)
    updated = replace_sequence_token(joined, old, new)
    if updated == joined:
        return False
    per_node = [replace_sequence_token(node.text or "", old, new) for node in nodes]
    if "".join(per_node) == updated:
        changed = False
        for node, text in zip(nodes, per_node, strict=False):
            if (node.text or "") != text:
                _set_xml_text(node, text)
                changed = True
        return changed
    # The id was split across runs. Keep the rewritten paragraph text.
    _set_xml_text(nodes[0], updated)
    for node in nodes[1:]:
        _set_xml_text(node, "")
    return True


def _rewrite_story(element: Any, old: str, new: str) -> bool:
    changed = False
    for paragraph in element.iter(_W_P):
        if _rewrite_paragraph(paragraph, old, new):
            changed = True
    return changed


def rewrite_docx_token(path: Path, old: str, new: str) -> None:
    """Update a copied Word file so a sequence token matches the child, including the cover.

    Covers body paragraphs (including an id split across runs), tables, headers,
    footers, text boxes, and core properties. ``-1`` does not replace ``-10``.
    """
    try:
        document = open_docx_safe(path)
    except DOCX_OPEN_ERRORS:
        return
    changed = _rewrite_story(document.element, old, new)
    for rel in document.part.rels.values():
        if getattr(rel, "is_external", False):
            continue
        if rel.reltype.endswith("/header") or rel.reltype.endswith("/footer"):
            try:
                target_part = getattr(rel, "target_part", None)
                element = getattr(target_part, "element", None)
            except DOCX_OPEN_ERRORS:
                continue
            if element is not None and _rewrite_story(element, old, new):
                changed = True
    try:
        props = document.core_properties
        for name in _CORE_FIELDS:
            if not hasattr(props, name):
                continue
            current = getattr(props, name) or ""
            if not isinstance(current, str):
                continue
            updated = replace_sequence_token(current, old, new)
            if len(updated) > WORD_TITLE_LIMIT:
                stem = path.stem.strip()
                spare = (
                    stem if stem and len(stem) <= WORD_TITLE_LIMIT else (stem or WORD_TITLE_SPARE)
                )
                updated = spare[:WORD_TITLE_LIMIT]
            if updated != current:
                setattr(props, name, updated)
                changed = True
        if changed:
            save_docx(path, document)
    except DOCX_OPEN_ERRORS:
        return


_W_NS: Final[str] = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_W14_NS: Final[str] = "http://schemas.microsoft.com/office/word/2010/wordml"
_W15_NS: Final[str] = "http://schemas.microsoft.com/office/word/2012/wordml"
_W_BODY: Final[str] = f"{{{_W_NS}}}body"
_W_TC: Final[str] = f"{{{_W_NS}}}tc"
_W_COMMENT: Final[str] = f"{{{_W_NS}}}comment"
_W_COMMENT_RANGE_START: Final[str] = f"{{{_W_NS}}}commentRangeStart"
_W_COMMENT_RANGE_END: Final[str] = f"{{{_W_NS}}}commentRangeEnd"
_W_COMMENT_REFERENCE: Final[str] = f"{{{_W_NS}}}commentReference"
_W_ID: Final[str] = f"{{{_W_NS}}}id"
_W_AUTHOR: Final[str] = f"{{{_W_NS}}}author"
_W_DATE: Final[str] = f"{{{_W_NS}}}date"
_W14_PARA_ID: Final[str] = f"{{{_W14_NS}}}paraId"
_W15_COMMENT_EX: Final[str] = f"{{{_W15_NS}}}commentEx"
_W15_PARA_ID: Final[str] = f"{{{_W15_NS}}}paraId"
_W15_PARA_ID_PARENT: Final[str] = f"{{{_W15_NS}}}paraIdParent"
_W15_DONE: Final[str] = f"{{{_W15_NS}}}done"


@dataclass(frozen=True)
class TutorComment:
    """One sanitized Microsoft Word margin comment extracted from ``word/comments.xml``."""

    comment_id: str
    author: str
    date: str | None
    comment_text: str
    quoted_excerpt: str
    section_heading: str
    resolved: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "comment_id": self.comment_id,
            "author": self.author,
            "date": self.date,
            "comment_text": self.comment_text,
            "quoted_excerpt": self.quoted_excerpt,
            "section_heading": self.section_heading,
            "resolved": self.resolved,
        }


def normalize_heading_key(text: str) -> str:
    """Normalize a heading line by stripping markdown hashes, numeric prefixes, and colons."""
    cleaned = _LEADING_HEADING_PREFIX_RE.sub("", text.strip())
    cleaned = cleaned.rstrip(":").strip()
    return " ".join(cleaned.split()).casefold()


def is_references_heading(text: str) -> bool:
    """True when ``text`` is a References / Bibliography / Works Cited heading."""
    cleaned = text.strip().strip("#").strip("*").strip().rstrip(":").strip().casefold()
    if not cleaned:
        return False
    return is_reference_heading(cleaned) or cleaned in _REF_HEADING_EXTRA


def _sanitize_single_line(text: str, max_len: int) -> str:
    cleaned = " ".join(strip_control_and_bidi(text).split())
    if len(cleaned) > max_len:
        return cleaned[:max_len].rstrip()
    return cleaned


def _sanitize_comment_body(text: str) -> str:
    cleaned = strip_control_and_bidi(text).replace("\r\n", "\n").replace("\r", "\n")
    lines = [" ".join(line.split()) for line in cleaned.split("\n")]
    joined = "\n".join(line for line in lines if line).strip()
    if len(joined) > MAX_TUTOR_COMMENT_CHARS:
        return joined[:MAX_TUTOR_COMMENT_CHARS].rstrip()
    return joined


def _sanitize_comment_date(raw: str | None) -> str | None:
    if not isinstance(raw, str):
        return None
    cleaned = _sanitize_single_line(raw, MAX_TUTOR_DATE_CHARS)
    if not cleaned:
        return None
    if _SAFE_ISO_DATE_RE.fullmatch(cleaned) is None:
        return None
    return cleaned


def _collect_comment_node_text(comment_el: Any) -> str:
    """Extract revision-aware text from one ``<w:comment>`` element."""
    p_nodes = comment_el.findall(_W_P)
    if p_nodes:
        parts = [paragraph_text(p_el).strip() for p_el in p_nodes]
        return _sanitize_comment_body("\n".join(part for part in parts if part))

    chunks: list[str] = []

    def _walk(node: Any) -> None:
        tag = getattr(node, "tag", None)
        if tag in SKIP_REVISION_TAGS:
            return
        if tag == _W_T:
            if node.text:
                chunks.append(node.text)
            return
        if tag == _W_NO_BREAK_HYPHEN:
            chunks.append("-")
            return
        if tag == _W_TAB:
            chunks.append(" ")
            return
        if tag in (_W_BR, _W_CR):
            chunks.append("\n")
            return
        for child in node:
            _walk(child)

    _walk(comment_el)
    return _sanitize_comment_body("".join(chunks))


def _comment_para_ids(comment_el: Any) -> tuple[str, ...]:
    """Return all normalized ``w14:paraId`` values inside a ``<w:comment>`` element."""
    ids: list[str] = []
    seen: set[str] = set()
    for p_el in comment_el.findall(_W_P):
        para_id = str(p_el.get(_W14_PARA_ID) or "").strip().lower()
        if para_id and para_id not in seen:
            seen.add(para_id)
            ids.append(para_id)
    return tuple(ids)


def _parse_comments_extended(
    archive: zipfile.ZipFile,
) -> tuple[dict[str, str], dict[str, bool]]:
    """Read optional ``word/commentsExtended.xml`` for reply parent IDs and resolved state."""
    member = _find_zip_member(archive, "word/commentsExtended.xml")
    if member is None:
        return {}, {}
    try:
        raw = read_zip_member_bounded(archive, member, MAX_COMMENTS_XML_BYTES)
    except ValueError:
        return {}, {}
    root = parse_xml_safe(raw)
    if root is None:
        return {}, {}

    parent_by_para: dict[str, str] = {}
    done_by_para: dict[str, bool] = {}
    for elem in root.iter(_W15_COMMENT_EX):
        para_id = str(elem.get(_W15_PARA_ID) or "").strip().lower()
        if not para_id:
            continue
        parent_id = str(elem.get(_W15_PARA_ID_PARENT) or "").strip().lower()
        if parent_id:
            parent_by_para[para_id] = parent_id
        done_raw = elem.get(_W15_DONE)
        if done_raw is not None:
            done_by_para[para_id] = str(done_raw).strip() in {"1", "true", "True"}
    return parent_by_para, done_by_para


def _collect_document_comment_anchors(
    body_el: Any,
    *,
    known_ids: frozenset[str],
    style_names: Mapping[str, str],
    known_headings: AbstractSet[str] = frozenset(),
) -> tuple[dict[str, str], dict[str, str]]:
    """Map Word comment ``w:id`` values to revision-aware anchored excerpts and section headings."""
    if body_el is None or not known_ids:
        return {}, {}

    closed_ids: frozenset[str] = frozenset(
        cid for end_el in body_el.iter(_W_COMMENT_RANGE_END) if (cid := end_el.get(_W_ID))
    )
    excerpt_cap = MAX_TUTOR_EXCERPT_CHARS * 2
    active_ids: list[str] = []
    unclosed_para_stack: list[list[str]] = []
    excerpt_chunks: dict[str, list[str]] = {}
    excerpt_lens: dict[str, int] = {}
    fallback_para: dict[str, str] = {}
    anchor_headings: dict[str, str] = {}

    current_heading = ""
    current_para_el: Any = None
    current_para_text_cache: str | None = None

    def _current_para_visible() -> str:
        nonlocal current_para_text_cache
        if current_para_el is None:
            return ""
        if current_para_text_cache is None:
            current_para_text_cache = paragraph_text(current_para_el).strip()
        return current_para_text_cache

    def _close_ranges_inside_skipped(node: Any) -> None:
        if not active_ids:
            return
        for descendant in node.iter(_W_COMMENT_RANGE_END):
            cid = descendant.get(_W_ID)
            if cid in active_ids:
                active_ids.remove(cid)

    def _append_active(piece: str) -> None:
        if not piece or not active_ids:
            return
        for cid in active_ids:
            cur_len = excerpt_lens.get(cid, 0)
            if cur_len >= excerpt_cap:
                continue
            take = piece[: excerpt_cap - cur_len]
            excerpt_chunks.setdefault(cid, []).append(take)
            excerpt_lens[cid] = cur_len + len(take)

    def _walk(node: Any, *, in_para: bool) -> None:
        nonlocal current_heading, current_para_el, current_para_text_cache
        tag = getattr(node, "tag", None)
        if tag in SKIP_REVISION_TAGS:
            _close_ranges_inside_skipped(node)
            return

        if tag == _W_COMMENT_RANGE_START:
            cid = node.get(_W_ID)
            if cid is not None and cid in known_ids:
                if cid not in active_ids:
                    active_ids.append(cid)
                    if cid not in closed_ids and unclosed_para_stack:
                        unclosed_para_stack[-1].append(cid)
                anchor_headings.setdefault(cid, current_heading)
                if current_para_el is not None:
                    fallback_para.setdefault(cid, _current_para_visible())
            return

        if tag == _W_COMMENT_RANGE_END:
            cid = node.get(_W_ID)
            if cid is not None and cid in active_ids:
                active_ids.remove(cid)
            return

        if tag == _W_COMMENT_REFERENCE:
            cid = node.get(_W_ID)
            if cid is not None and cid in known_ids:
                anchor_headings.setdefault(cid, current_heading)
                if current_para_el is not None:
                    fallback_para.setdefault(cid, _current_para_visible())
            return

        if tag == _W_TC:
            saved_heading = current_heading
            for child in node:
                _walk(child, in_para=in_para)
            current_heading = saved_heading
            return

        if tag == _W_P and not in_para:
            if active_ids:
                for cid in active_ids:
                    if excerpt_chunks.get(cid) and excerpt_lens.get(cid, 0) < excerpt_cap:
                        excerpt_chunks[cid].append(" ")
                        excerpt_lens[cid] = excerpt_lens.get(cid, 0) + 1
            prev_para = current_para_el
            prev_cache = current_para_text_cache
            current_para_el = node
            current_para_text_cache = None
            unclosed_para_stack.append([])

            style_name = paragraph_style_name(node, style_names)
            is_heading_style = style_name.casefold().startswith("heading")
            if is_heading_style or known_headings:
                p_txt = _current_para_visible()
                if p_txt and not is_references_heading(p_txt):
                    norm_h = normalize_heading_key(p_txt)
                    if is_heading_style or (norm_h in known_headings and len(p_txt.split()) <= 20):
                        current_heading = _sanitize_single_line(p_txt, MAX_TUTOR_HEADING_CHARS)

            for child in node:
                _walk(child, in_para=True)

            for unclosed_cid in unclosed_para_stack.pop():
                if unclosed_cid in active_ids:
                    active_ids.remove(unclosed_cid)
            current_para_el = prev_para
            current_para_text_cache = prev_cache
            return

        if tag == _W_T:
            if node.text:
                _append_active(node.text)
            return

        if tag == _W_NO_BREAK_HYPHEN:
            _append_active("-")
            return

        if tag in (_W_TAB, _W_BR, _W_CR):
            _append_active(" ")
            return

        for child in node:
            _walk(child, in_para=in_para)

    for child in body_el:
        _walk(child, in_para=False)

    excerpts: dict[str, str] = {}
    headings: dict[str, str] = {}
    for cid in known_ids:
        raw_range = "".join(excerpt_chunks.get(cid, ()))
        cleaned = _sanitize_single_line(raw_range, MAX_TUTOR_EXCERPT_CHARS)
        if not cleaned:
            cleaned = _sanitize_single_line(fallback_para.get(cid, ""), MAX_TUTOR_EXCERPT_CHARS)
        excerpts[cid] = cleaned
        headings[cid] = anchor_headings.get(cid, "")
    return excerpts, headings


def _load_comment_anchor_context(
    archive: zipfile.ZipFile,
    document: Any | None,
) -> tuple[Any, dict[str, str]]:
    if document is not None:
        doc_el = getattr(document, "element", None)
        body_el = getattr(doc_el, "body", None) if doc_el is not None else None
        return body_el, docx_style_names(document)

    style_names: dict[str, str] = {}
    styles_member = find_zip_member(archive, "word/styles.xml")
    if styles_member is not None:
        try:
            styles_bytes = read_zip_member_bounded(archive, styles_member, MAX_STYLES_XML_BYTES)
            style_names = _style_names_from_element(parse_xml_safe(styles_bytes))
        except ValueError:
            style_names = {}

    body_el = None
    doc_member = find_zip_member(archive, "word/document.xml")
    if doc_member is not None:
        try:
            doc_bytes = read_zip_member_bounded(archive, doc_member, MAX_DOCX_MEMBER_BYTES)
            doc_root = parse_xml_safe(doc_bytes)
            if doc_root is not None:
                body_el = doc_root.find(_W_BODY)
        except ValueError:
            body_el = None
    return body_el, style_names


def _resolve_comment_thread_fields(
    raw_id: str,
    para_ids: tuple[str, ...],
    *,
    excerpts: Mapping[str, str],
    headings: Mapping[str, str],
    parent_by_para: Mapping[str, str],
    done_by_para: Mapping[str, bool],
    raw_id_by_para: Mapping[str, str],
    para_ids_by_raw_id: Mapping[str, tuple[str, ...]],
) -> tuple[str, str, bool]:
    excerpt = excerpts.get(raw_id, "")
    heading = headings.get(raw_id, "")
    resolved = False
    resolved_explicit = False
    for pid in reversed(para_ids):
        if pid in done_by_para:
            resolved = done_by_para[pid]
            resolved_explicit = True
            break

    cur_para = next((pid for pid in reversed(para_ids) if pid in parent_by_para), "")
    seen_paras: set[str] = set()
    steps = 0
    while cur_para and cur_para in parent_by_para and steps < 16:
        if cur_para in seen_paras:
            break
        seen_paras.add(cur_para)
        parent_para = parent_by_para[cur_para]
        parent_raw_id = raw_id_by_para.get(parent_para, "")
        if not excerpt and parent_raw_id:
            excerpt = excerpts.get(parent_raw_id, "")
        if not heading and parent_raw_id:
            heading = headings.get(parent_raw_id, "")
        if not resolved_explicit:
            if parent_para in done_by_para:
                resolved = done_by_para[parent_para]
                resolved_explicit = True
            elif parent_raw_id:
                for sib_pid in reversed(para_ids_by_raw_id.get(parent_raw_id, ())):
                    if sib_pid in done_by_para:
                        resolved = done_by_para[sib_pid]
                        resolved_explicit = True
                        break
        if parent_para in parent_by_para:
            cur_para = parent_para
        elif parent_raw_id:
            cur_para = next(
                (
                    sib_pid
                    for sib_pid in reversed(para_ids_by_raw_id.get(parent_raw_id, ()))
                    if sib_pid in parent_by_para
                ),
                "",
            )
        else:
            cur_para = ""
        steps += 1
    return excerpt, heading, resolved


def extract_docx_comments_from_bytes(
    raw_bytes: bytes,
    *,
    document: Any | None = None,
    known_headings: AbstractSet[str] = frozenset(),
) -> tuple[TutorComment, ...]:
    """Extract bounded, sanitized tutor comments from pre-validated ``.docx`` archive bytes."""
    try:
        with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as archive:
            comments_member = find_zip_member(archive, "word/comments.xml")
            if comments_member is None:
                return ()
            try:
                comments_bytes = read_zip_member_bounded(
                    archive, comments_member, MAX_COMMENTS_XML_BYTES
                )
            except ValueError:
                return ()

            comments_root = parse_xml_safe(comments_bytes)
            if comments_root is None:
                return ()

            raw_entries: list[tuple[str, str, str | None, str, tuple[str, ...]]] = []
            for comment_el in comments_root.iter(_W_COMMENT):
                if len(raw_entries) >= MAX_TUTOR_COMMENTS:
                    break
                comment_text = _collect_comment_node_text(comment_el)
                if not comment_text:
                    continue
                raw_id = str(comment_el.get(_W_ID) or "")
                author = (
                    _sanitize_single_line(
                        str(comment_el.get(_W_AUTHOR) or ""), MAX_TUTOR_AUTHOR_CHARS
                    )
                    or "Tutor"
                )
                date_val = _sanitize_comment_date(comment_el.get(_W_DATE))
                raw_entries.append(
                    (raw_id, author, date_val, comment_text, _comment_para_ids(comment_el))
                )

            if not raw_entries:
                return ()

            parent_by_para, done_by_para = _parse_comments_extended(archive)
            raw_id_by_para: dict[str, str] = {}
            para_ids_by_raw_id: dict[str, tuple[str, ...]] = {}
            for raw_id, _, _, _, para_ids in raw_entries:
                if raw_id:
                    para_ids_by_raw_id[raw_id] = para_ids
                    for pid in para_ids:
                        raw_id_by_para.setdefault(pid, raw_id)

            known_ids = frozenset(raw_id for raw_id, _, _, _, _ in raw_entries if raw_id)
            body_el, style_names = _load_comment_anchor_context(archive, document)
            excerpts, headings = _collect_document_comment_anchors(
                body_el,
                known_ids=known_ids,
                style_names=style_names,
                known_headings=known_headings,
            )

            missing_ids = frozenset(cid for cid in known_ids if not excerpts.get(cid))
            if missing_ids:
                for _note_tag, note_root in iter_note_part_roots(archive):
                    if not missing_ids:
                        break
                    note_excerpts, note_headings = _collect_document_comment_anchors(
                        note_root,
                        known_ids=missing_ids,
                        style_names=style_names,
                        known_headings=known_headings,
                    )
                    for cid, exc_text in note_excerpts.items():
                        if exc_text:
                            excerpts[cid] = exc_text
                            if not headings.get(cid) and note_headings.get(cid):
                                headings[cid] = note_headings[cid]
                    missing_ids = frozenset(cid for cid in missing_ids if not excerpts.get(cid))

            extracted: list[TutorComment] = []
            for idx, (raw_id, author, date_val, comment_text, para_ids) in enumerate(
                raw_entries, start=1
            ):
                quoted_excerpt, section_heading, is_resolved = _resolve_comment_thread_fields(
                    raw_id,
                    para_ids,
                    excerpts=excerpts,
                    headings=headings,
                    parent_by_para=parent_by_para,
                    done_by_para=done_by_para,
                    raw_id_by_para=raw_id_by_para,
                    para_ids_by_raw_id=para_ids_by_raw_id,
                )
                extracted.append(
                    TutorComment(
                        comment_id=f"tutor-comment-{idx}",
                        author=author,
                        date=date_val,
                        comment_text=comment_text,
                        quoted_excerpt=quoted_excerpt,
                        section_heading=section_heading,
                        resolved=is_resolved,
                    )
                )
            return tuple(extracted)
    except (zipfile.BadZipFile, KeyError, OSError):
        return ()


def extract_docx_comments(docx_path: Path) -> tuple[TutorComment, ...]:
    """Safely extract bounded Microsoft Word margin comments from ``word/comments.xml``."""
    raw_bytes = read_docx_bytes_bounded(Path(docx_path))
    validate_docx_archive(raw_bytes)
    return extract_docx_comments_from_bytes(raw_bytes)
