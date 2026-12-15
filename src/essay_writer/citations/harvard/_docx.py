"""Lazy .docx reader and projector for Harvard reference compliance verification.

Imported only when ``HarvardCatalog.verify`` receives a filesystem ``Path`` or
when ``word/reference_gates.py`` projects an already-opened ``open_docx_safe``
document into a ``ReferenceDocument``. Never imported at
``essay_writer.citations.harvard`` load time.
"""

from __future__ import annotations

import io
import re
import zipfile
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from docx import Document
from docx.exceptions import PythonDocxError
from docx.opc.exceptions import PackageNotFoundError
from docx.oxml.exceptions import XmlchemyError
from docx.oxml.ns import qn
from docx.styles import BabelFish
from docx.table import _Cell
from lxml import etree

from essay_writer.citations.harvard._format import (
    ReferenceDocument,
    ReferenceParagraph,
    TextRun,
)
from essay_writer.citations.writer_markers import marker_ids
from essay_writer.research.sources import canonical_doi

_MAX_DOCX_FILE_BYTES = 50 * 1024 * 1024
_MAX_DOCX_ENTRIES = 2_000
_MAX_DOCX_MEMBER_BYTES = 20 * 1024 * 1024
_MAX_DOCX_TOTAL_UNCOMPRESSED = 64 * 1024 * 1024
_MAX_DOCX_MEMBER_NAME_BYTES = 512
_MAX_DOCX_RELS_BYTES = 1 * 1024 * 1024
_MAX_DOCX_RELS_ENTRIES = 5_000
_MAX_DOCX_REL_TARGET_LEN = 2_048
_MAX_DOCX_TABLE_CELLS = 20_000

_DOCX_OPEN_ERRORS = (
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

_REF_HEADINGS = frozenset({"references", "reference list", "list of references", "bibliography"})
_INSTR_TOKEN = re.compile(r'"([^"\\]*(?:\\.[^"\\]*)*)"|(\S+)')


def _read_bounded_bytes(path: Path) -> bytes:
    if path.is_symlink():
        raise ValueError("Word document must not be a symlink.")
    if path.stat().st_size > _MAX_DOCX_FILE_BYTES:
        raise ValueError("Word document exceeds size limit.")
    chunks: list[bytes] = []
    total = 0
    limit = _MAX_DOCX_FILE_BYTES + 1
    with path.open("rb") as handle:
        while total < limit:
            chunk = handle.read(min(65536, limit - total))
            if not chunk:
                break
            total += len(chunk)
            chunks.append(chunk)
    if total > _MAX_DOCX_FILE_BYTES:
        raise ValueError("Word document exceeds size limit.")
    return b"".join(chunks)


def _validate_rels_payload(rels_bytes: bytes, remaining_entries: int) -> int:
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    try:
        root = etree.fromstring(rels_bytes, parser=parser)
    except etree.LxmlError as exc:
        raise ValueError(f"Word document contains invalid relationship XML: {exc}") from exc
    count = 0
    for elem in root.iter():
        tag = elem.tag
        if isinstance(tag, str) and (tag == "Relationship" or tag.endswith("}Relationship")):
            count += 1
            if count > remaining_entries:
                raise ValueError("Word document has too many relationships.")
            target_val = elem.get("Target")
            if target_val is not None and len(target_val) > _MAX_DOCX_REL_TARGET_LEN:
                raise ValueError("Word document contains an oversized relationship target.")
    return count


def _validate_archive(raw: bytes) -> None:
    with zipfile.ZipFile(io.BytesIO(raw), "r") as archive:
        infos = archive.infolist()
        if len(infos) > _MAX_DOCX_ENTRIES:
            raise ValueError("Word document has too many ZIP members.")
        total = 0
        rels_total_bytes = 0
        rels_total_entries = 0
        for info in infos:
            if (
                len(info.filename.encode("utf-8", errors="surrogatepass"))
                > _MAX_DOCX_MEMBER_NAME_BYTES
            ):
                raise ValueError("Word document contains an oversized ZIP member name.")
            if info.file_size > _MAX_DOCX_MEMBER_BYTES:
                raise ValueError("Word document contains an oversized ZIP member.")
            is_rels = info.filename.casefold().endswith(".rels")
            if is_rels and info.file_size > _MAX_DOCX_RELS_BYTES:
                raise ValueError("Word document relationships exceed size limit.")
            member_total = 0
            rels_chunks: list[bytes] = []
            with archive.open(info, "r") as handle:
                while True:
                    chunk = handle.read(65536)
                    if not chunk:
                        break
                    member_total += len(chunk)
                    total += len(chunk)
                    if (
                        member_total > _MAX_DOCX_MEMBER_BYTES
                        or total > _MAX_DOCX_TOTAL_UNCOMPRESSED
                    ):
                        raise ValueError("Word document uncompressed size exceeds limit.")
                    if is_rels:
                        rels_total_bytes += len(chunk)
                        if rels_total_bytes > _MAX_DOCX_RELS_BYTES:
                            raise ValueError("Word document relationships exceed size limit.")
                        rels_chunks.append(chunk)
            if is_rels:
                rels_total_entries += _validate_rels_payload(
                    b"".join(rels_chunks),
                    _MAX_DOCX_RELS_ENTRIES - rels_total_entries,
                )


def _open_docx_bounded(path: Path) -> Any:
    if not path.is_file():
        return None
    try:
        raw = _read_bounded_bytes(path)
        _validate_archive(raw)
        document = Document(io.BytesIO(raw))
        if document.element is None or document.element.body is None:
            return None
        return document
    except _DOCX_OPEN_ERRORS:
        return None


def _style_names(document: Any) -> dict[str, str]:
    mapping: dict[str, str] = {}
    try:
        styles_part = getattr(document, "styles", None)
        element = getattr(styles_part, "element", None)
        if element is None:
            return mapping
        style_tag = qn("w:style")
        name_tag = qn("w:name")
        style_id_attr = qn("w:styleId")
        val_attr = qn("w:val")
        for child in element:
            if child.tag != style_tag:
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


def _paragraph_style_name(paragraph: Any, style_names: Mapping[str, str]) -> str:
    try:
        ppr = paragraph._p.pPr
        pstyle = ppr.pStyle if ppr is not None else None
        sid = pstyle.val if pstyle is not None else None
    except AttributeError:
        sid = None
    if not sid:
        return "Normal"
    if sid in style_names:
        return style_names[sid]
    return BabelFish.internal2ui(sid) or sid


def _parse_citation_ids(instr: str) -> list[str]:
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
    ids: list[str] = [tokens[1][1].strip()]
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
        if flag == "\\m" and has_arg:
            ids.append(tokens[idx + 1][1].strip())
            idx += 2
        elif flag in {"\\p", "\\l", "\\f", "\\s"} and has_arg:
            idx += 2
        else:
            idx += 1
    return [sid for sid in ids if sid]


def _iter_citation_nodes(element: Any, tags: dict[str, str]) -> list[Any]:
    nodes: list[Any] = []
    for child in element:
        tag = child.tag
        if tag in {tags["r"], tags["fldSimple"]}:
            nodes.append(child)
        elif tag in {tags["hyperlink"], tags["ins"], tags["sdt"], tags["sdtContent"]}:
            nodes.extend(_iter_citation_nodes(child, tags))
    return nodes


def _body_citation_keys(body: list[Any]) -> tuple[frozenset[str], frozenset[str]]:
    tags = {
        "r": qn("w:r"),
        "fldSimple": qn("w:fldSimple"),
        "fldChar": qn("w:fldChar"),
        "fldCharType": qn("w:fldCharType"),
        "instr": qn("w:instr"),
        "instrText": qn("w:instrText"),
        "hyperlink": qn("w:hyperlink"),
        "ins": qn("w:ins"),
        "sdt": qn("w:sdt"),
        "sdtContent": qn("w:sdtContent"),
    }
    field_keys: set[str] = set()
    marker_keys: set[str] = set()

    def record_field_id(raw: str) -> None:
        cleaned = raw.strip()
        if not cleaned:
            return
        field_keys.add(cleaned.casefold())
        doi = canonical_doi(cleaned).rstrip(".,;)")
        if doi:
            field_keys.add(doi)
            field_keys.add(f"doi:{doi}")

    for paragraph in body:
        for short_id in marker_ids(paragraph.text or ""):
            marker_keys.add(short_id.casefold())
        depth = 0
        in_result = False
        instr_parts: list[str] = []
        for node in _iter_citation_nodes(paragraph._p, tags):
            if node.tag == tags["fldSimple"]:
                if depth == 0:
                    for sid in _parse_citation_ids(node.get(tags["instr"]) or ""):
                        record_field_id(sid)
                continue
            for child in node:
                if child.tag == tags["fldChar"]:
                    kind = child.get(tags["fldCharType"])
                    if kind == "begin":
                        if depth == 0:
                            instr_parts.clear()
                            in_result = False
                        depth += 1
                    elif kind == "separate" and depth == 1:
                        in_result = True
                    elif kind == "end" and depth > 0:
                        depth -= 1
                        if depth == 0:
                            for sid in _parse_citation_ids("".join(instr_parts)):
                                record_field_id(sid)
                            instr_parts.clear()
                            in_result = False
                elif child.tag == tags["instrText"]:
                    if depth == 1 and not in_result and child.text:
                        instr_parts.append(child.text)
    return frozenset(field_keys), frozenset(marker_keys)


def _table_paragraphs(
    tables: Any,
    *,
    seen_cells: set[int] | None = None,
    cell_budget: list[int] | None = None,
) -> list[Any]:
    found: list[Any] = []
    visited = seen_cells if seen_cells is not None else set()
    budget = cell_budget if cell_budget is not None else [_MAX_DOCX_TABLE_CELLS]
    for table in tables or ():
        if budget[0] <= 0:
            break
        tbl = getattr(table, "_tbl", None)
        if tbl is None:
            continue
        for tr in tbl.tr_lst:
            for tc in tr.tc_lst:
                if budget[0] <= 0:
                    return found
                cell_key = id(tc)
                if cell_key in visited:
                    continue
                visited.add(cell_key)
                budget[0] -= 1
                cell = _Cell(tc, table)
                found.extend(cell.paragraphs)
                nested = getattr(cell, "tables", None)
                if nested and budget[0] > 0:
                    found.extend(_table_paragraphs(nested, seen_cells=visited, cell_budget=budget))
    return found


def project_docx(
    document: Any,
    *,
    style_names: Mapping[str, str] | None = None,
    paragraph_style_fn: Callable[[Any, Mapping[str, str]], str] | None = None,
) -> ReferenceDocument:
    """Project an already-opened python-docx Document into a ReferenceDocument."""
    resolved_styles = style_names if style_names is not None else _style_names(document)
    style_lookup = paragraph_style_fn if paragraph_style_fn is not None else _paragraph_style_name
    body: list[Any] = []
    references: list[Any] = []
    seen = False
    for paragraph in document.paragraphs:
        text = (paragraph.text or "").strip()
        style = style_lookup(paragraph, resolved_styles)
        heading = style.startswith("Heading")
        normalized = text.casefold().rstrip(": ")
        if not seen and normalized in _REF_HEADINGS:
            seen = True
            continue
        if seen:
            if heading and text and normalized not in _REF_HEADINGS:
                break
            if text:
                references.append(paragraph)
            continue
        if text:
            body.append(paragraph)
    table_paras = _table_paragraphs(getattr(document, "tables", ()))
    field_keys, marker_keys = _body_citation_keys([*body, *table_paras])
    body_texts = tuple(
        text for para in (*body, *table_paras) if (text := (para.text or "").strip())
    )
    ref_paragraphs = tuple(
        ReferenceParagraph(
            text=(para.text or "").strip(),
            runs=tuple(TextRun(run.text or "", bool(run.italic)) for run in para.runs if run.text),
        )
        for para in references
    )
    return ReferenceDocument(
        body_paragraphs=body_texts,
        reference_paragraphs=ref_paragraphs,
        field_keys=field_keys,
        marker_keys=marker_keys,
    )


def read_reference_document(path: Path) -> ReferenceDocument | None:
    """Safely open a .docx file once (with OOXML ZIP bounds) and project it."""
    document = _open_docx_bounded(Path(path))
    if document is None:
        return None
    return project_docx(document)
