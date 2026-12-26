"""Read and sanitize Word (.docx) CITATION fields without importing ``word.render``."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypeGuard

from docx.oxml.ns import qn

from essay_writer.citations.textutil import is_reference_heading
from essay_writer.citations.writer_markers import parse_markers, parse_secondary_citation_clause
from essay_writer.domain.manuscript_codec import NON_PAGE_LOCATOR_PAT, is_non_page_locator
from essay_writer.word.docx_ooxml import MAX_SDT_DEPTH, iter_body_paragraphs, xml_leaf_text
from essay_writer.word.docx_primitives import (
    docx_style_names,
    open_docx_safe,
    paragraph_style_name,
    paragraph_text,
    strip_control_and_bidi,
)

if TYPE_CHECKING:
    from docx.document import Document as DocumentType

__all__ = [
    "CitationFieldRead",
    "MatchedField",
    "PlainCitation",
    "SECONDARY_PHRASE_RE",
    "UnmatchedField",
    "clean_text",
    "find_plain_citations",
    "format_citation_marker",
    "format_secondary_citation_item",
    "index_saved_sources",
    "is_seq",
    "iter_para_children",
    "normalize_secondary_clause",
    "open_docx",
    "paragraph_segments",
    "parse_citation_instruction",
    "read_citation_fields",
    "run_visible_text",
    "sanitize_citation_page",
]

SECONDARY_PHRASE_RE = re.compile(r"\b(?:as\s+)?(?:cited|quoted)\s+in\b", re.IGNORECASE)
_SECONDARY_CLAUSE_NORM_RE = re.compile(
    r"(?:[,;]\s*+|\s++)(?:as\s++cited|as\s++quoted|quoted)\s++in\s++", re.IGNORECASE
)


def normalize_secondary_clause(text: str) -> str:
    """Normalize secondary citation connectors (quoted in, as cited in, etc.) to ``, cited in ``."""
    return _SECONDARY_CLAUSE_NORM_RE.sub(", cited in ", text)


def format_secondary_citation_item(
    primary_author: str,
    primary_year: str,
    primary_locator: str,
    secondary_marker: str,
) -> str:
    """Format one ``PrimaryAuthor, Year[, locator], cited in @S#`` marker body."""
    prim_tail = f", {primary_locator}" if primary_locator else ""
    return f"{primary_author}, {primary_year}{prim_tail}, cited in {secondary_marker}"


INSTR_TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)"|(\S+)')
PAGE_PREFIX = re.compile(r"^(?:pp?\.?\s*)", re.IGNORECASE)
PAGE_RANGE_SEP = re.compile(r"[-–—]")
_MAX_CITATION_PAGE_LEN = 64
_LOCATOR_ATOM = r"(?:\d{1,6}(?:\.\d{1,4}){0,3}|[ivxlcdmIVXLCDM]{1,10})"
_LOCATOR_UNIT = (
    rf"(?:(?:pp?\.?\s+)?{_LOCATOR_ATOM}(?:\s*+[-–—]\s*+{_LOCATOR_ATOM})?|{NON_PAGE_LOCATOR_PAT})"
)
_SAFE_CITATION_PAGE_RE = re.compile(
    rf"^{_LOCATOR_UNIT}(?:\s*,\s*{_LOCATOR_UNIT}){{0,8}}$",
    re.IGNORECASE,
)


def clean_text(val: object) -> str:
    return str(val).strip() if isinstance(val, (int, str)) and not isinstance(val, bool) else ""


def is_seq(value: object) -> TypeGuard[Sequence[Any]]:
    return isinstance(value, Sequence) and not isinstance(value, (str, bytes))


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


def open_docx(docx: bytes | bytearray | Path | str | DocumentType) -> DocumentType:
    if isinstance(docx, (bytes, bytearray, Path, str)):
        return open_docx_safe(docx)
    if hasattr(docx, "paragraphs"):
        return docx
    raise ValueError("Word document must be bytes, a path, or a Document.")


def index_saved_sources(sources: object) -> dict[str, str]:
    if not is_seq(sources):
        raise ValueError("Sources must be a sequence.")
    rows: list[tuple[str, str]] = []
    sid_counts: dict[str, int] = {}
    short_counts: dict[str, int] = {}
    for src in sources:
        if not isinstance(src, Mapping):
            raise ValueError("Each source must be an object.")
        short_id = clean_text(src.get("short_id"))
        canon = clean_text(src.get("source_id")) or clean_text(src.get("id")) or short_id
        if canon:
            sid_counts[canon] = sid_counts.get(canon, 0) + 1
        if short_id:
            short_counts[short_id] = short_counts.get(short_id, 0) + 1
        rows.append((canon, short_id))
    labels: dict[str, str] = {}
    for canon, short_id in rows:
        if not canon or sid_counts.get(canon, 0) != 1:
            continue
        labels[canon] = short_id if short_id and short_counts.get(short_id, 0) == 1 else canon
    return labels


def sanitize_citation_page(raw_page: str) -> str | None:
    """Validate and normalize a Word CITATION ``\\p`` locator, returning None if unsafe."""
    raw_page_val: object = raw_page
    if not isinstance(raw_page_val, str) or len(raw_page) > _MAX_CITATION_PAGE_LEN:
        return None
    if strip_control_and_bidi(raw_page) != raw_page:
        return None
    if any(ch in "\r\n\t\"'@[]" or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw_page):
        return None
    cleaned = " ".join(raw_page.strip().split())
    if not cleaned:
        return ""
    return cleaned if _SAFE_CITATION_PAGE_RE.fullmatch(cleaned) is not None else None


def parse_citation_instruction(instr: str) -> list[tuple[str, str]]:
    tokens: list[tuple[bool, str]] = []
    for match in INSTR_TOKEN.finditer(instr):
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
            return []
        flag = tok.casefold()
        has_arg = idx + 1 < len(tokens) and (
            tokens[idx + 1][0] or not tokens[idx + 1][1].startswith("\\")
        )
        if flag == "\\p" and has_arg:
            safe_page = sanitize_citation_page(tokens[idx + 1][1])
            if safe_page is None:
                return []
            items[-1][1] = safe_page
            idx += 2
        elif flag == "\\m" and has_arg:
            items.append([tokens[idx + 1][1], ""])
            idx += 2
        elif flag in {"\\l", "\\f", "\\s"} and has_arg:
            idx += 2
        else:
            idx += 1
    return [(sid.strip(), pg.strip()) for sid, pg in items if sid.strip()]


def format_citation_marker(items: Sequence[tuple[str, str]], *, visible: str = "") -> str:
    parts: list[str] = []
    for label, raw_page in items:
        safe_page = sanitize_citation_page(raw_page)
        if safe_page is None:
            raise ValueError(f"Invalid citation page locator: {raw_page!r}")
        if not safe_page:
            parts.append(f"@{label}")
            continue
        if is_non_page_locator(safe_page):
            parts.append(f"@{label}, {safe_page}")
            continue
        page = PAGE_PREFIX.sub("", safe_page).strip()
        if not page:
            parts.append(f"@{label}")
        elif PAGE_RANGE_SEP.search(page):
            parts.append(f"@{label}, pp. {page}")
        else:
            parts.append(f"@{label}, p. {page}")
    if len(parts) == 1:
        vis_clean = visible.strip()
        if vis_clean.startswith("(") and vis_clean.endswith(")"):
            secondary = parse_secondary_citation_clause(
                normalize_secondary_clause(vis_clean[1:-1]), include_locator=True
            )
            if secondary is not None:
                primary_author, primary_year, primary_locator, _ = secondary
                return (
                    "["
                    + format_secondary_citation_item(
                        primary_author, primary_year, primary_locator, parts[0]
                    )
                    + "]"
                )
    return "[" + "; ".join(parts) + "]"


def run_visible_text(run: Any) -> str:
    return "".join(leaf for child in run if (leaf := xml_leaf_text(child)))


_PARA_WRAPPER_TAGS = frozenset(
    {
        qn("w:hyperlink"),
        qn("w:ins"),
        qn("w:moveTo"),
        qn("w:sdt"),
        qn("w:sdtContent"),
        qn("w:smartTag"),
        qn("w:dir"),
        qn("w:bdo"),
        qn("w:rubyBase"),
    }
)
_DELETED_WRAPPER_TAGS = frozenset({qn("w:del"), qn("w:moveFrom")})
_W_RUBY = qn("w:ruby")
_W_RUBY_BASE = qn("w:rubyBase")


def _iter_para_children_tagged(
    element: Any,
    depth: int = 0,
    *,
    deleted: bool = False,
    include_deleted: bool = False,
) -> list[tuple[Any, bool]]:
    if depth > MAX_SDT_DEPTH:
        return []
    nodes: list[tuple[Any, bool]] = []
    for child in element:
        tag = child.tag
        if tag == qn("w:r"):
            nodes.append((child, deleted))
        elif tag == qn("w:fldSimple"):
            if not deleted:
                nodes.append((child, False))
        elif tag in _PARA_WRAPPER_TAGS:
            nodes.extend(
                _iter_para_children_tagged(
                    child, depth + 1, deleted=deleted, include_deleted=include_deleted
                )
            )
        elif tag == _W_RUBY:
            for ruby_child in child:
                if ruby_child.tag == _W_RUBY_BASE:
                    nodes.extend(
                        _iter_para_children_tagged(
                            ruby_child,
                            depth + 1,
                            deleted=deleted,
                            include_deleted=include_deleted,
                        )
                    )
        elif include_deleted and tag in _DELETED_WRAPPER_TAGS:
            nodes.extend(
                _iter_para_children_tagged(child, depth + 1, deleted=True, include_deleted=True)
            )
    return nodes


def iter_para_children(element: Any, depth: int = 0) -> list[Any]:
    return [node for node, _ in _iter_para_children_tagged(element, depth, include_deleted=False)]


def paragraph_segments(para: Any) -> list[tuple[str, Any]]:
    """Split a python-docx paragraph into plain text and Word CITATION field segments."""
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

    p_el = getattr(para, "_p", para)
    for node, is_deleted in _iter_para_children_tagged(p_el, include_deleted=True):
        if node.tag == qn("w:fldSimple"):
            visible = "".join(run_visible_text(r) for r in node.findall(".//" + qn("w:r")))
            items = parse_citation_instruction(node.get(qn("w:instr")) or "")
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
                        items = parse_citation_instruction("".join(instr_parts))
                        visible = "".join(vis_parts)
                        if items:
                            segments.append(("field", (items, visible)))
                        elif visible:
                            plain_parts.append(visible)
                        instr_parts.clear()
                        vis_parts.clear()
                        in_result = False
            elif is_deleted:
                continue
            elif child.tag == qn("w:instrText"):
                if depth == 1 and not in_result and child.text:
                    instr_parts.append(child.text)
            elif text := xml_leaf_text(child):
                if depth > 0:
                    if in_result:
                        vis_parts.append(text)
                else:
                    plain_parts.append(text)

    if depth > 0 and vis_parts:
        plain_parts.extend(vis_parts)
    flush_plain()
    return segments


def find_plain_citations(chunk: str) -> list[str]:
    if not chunk or not chunk.strip():
        return []
    return list(parse_markers(chunk).author_year_hits())


def read_citation_fields(
    docx: bytes | bytearray | Path | str | DocumentType,
    sources: Sequence[Mapping[str, Any]],
) -> CitationFieldRead:
    """Read Word CITATION fields back into markers when ids match saved sources."""
    document = open_docx(docx)
    labels = index_saved_sources(sources)

    paragraphs: list[str] = []
    markers: list[str] = []
    matched: list[MatchedField] = []
    unmatched: list[UnmatchedField] = []
    plain_citations: list[PlainCitation] = []

    style_names = docx_style_names(document)
    for para_idx, para in enumerate(iter_body_paragraphs(document)):
        style_name = paragraph_style_name(para, style_names)
        if style_name.startswith("Heading") and is_reference_heading(paragraph_text(para)):
            break

        rebuilt: list[str] = []
        for kind, payload in paragraph_segments(para):
            if kind == "text":
                clean_payload = strip_control_and_bidi(str(payload))
                rebuilt.append(clean_payload)
                for cite_text in find_plain_citations(clean_payload):
                    plain_citations.append(PlainCitation(cite_text, para_idx))
                continue

            items, visible = payload
            clean_visible = strip_control_and_bidi(str(visible))
            if all(sid in labels and sanitize_citation_page(pg) is not None for sid, pg in items):
                marker = format_citation_marker(
                    [(labels[sid], pg) for sid, pg in items],
                    visible=clean_visible,
                )
                rebuilt.append(marker)
                markers.append(marker)
                matched.append(
                    MatchedField(
                        marker,
                        tuple(s for s, _ in items),
                        tuple(p for _, p in items),
                        clean_visible,
                        para_idx,
                    )
                )
            else:
                rebuilt.append(clean_visible)
                for sid, pg in items:
                    if sid not in labels:
                        unmatched.append(
                            UnmatchedField(
                                sid, sanitize_citation_page(pg) or "", clean_visible, para_idx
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
