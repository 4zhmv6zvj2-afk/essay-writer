"""Bounded OOXML archive validation, safe XML parsing, and structural part iteration."""

from __future__ import annotations

import io
import re
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Final

from lxml import etree

from essay_writer.workspace.zip_guard import (
    ZipGuardError,
    ZipPolicy,
    ZipReadBudget,
    check_compression_ratio,
    find_safe_zip_member,
    iter_zip_member_chunks,
    read_file_bytes_bounded,
    safe_member_name,
    validate_member_name,
    validate_zip_members,
)
from essay_writer.workspace.zip_guard import (
    read_zip_member_bounded as _read_zip_member_bounded,
)

MAX_DOCX_FILE_BYTES: Final[int] = 50 * 1024 * 1024
MAX_DOCX_ENTRIES: Final[int] = 2_000
MAX_DOCX_MEMBER_BYTES: Final[int] = 20 * 1024 * 1024
MAX_DOCX_TOTAL_UNCOMPRESSED: Final[int] = 64 * 1024 * 1024
MAX_DOCX_COMPRESSION_RATIO: Final[int] = 100
MIN_COMPRESSION_RATIO_CHECK_BYTES: Final[int] = 1 * 1024 * 1024
MAX_DOCX_MEMBER_NAME_BYTES: Final[int] = 512
MAX_DOCX_RELS_BYTES: Final[int] = 1 * 1024 * 1024
MAX_DOCX_RELS_ENTRIES: Final[int] = 5_000
MAX_DOCX_REL_TARGET_LEN: Final[int] = 2_048
MAX_DOCX_TABLE_CELLS: Final[int] = 20_000

_W_NS: Final[str] = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_W_P: Final[str] = f"{{{_W_NS}}}p"
_W_TBL: Final[str] = f"{{{_W_NS}}}tbl"
_W_TR: Final[str] = f"{{{_W_NS}}}tr"
_W_TC: Final[str] = f"{{{_W_NS}}}tc"
_W_SDT: Final[str] = f"{{{_W_NS}}}sdt"
_W_SDT_CONTENT: Final[str] = f"{{{_W_NS}}}sdtContent"
_W_FOOTNOTE: Final[str] = f"{{{_W_NS}}}footnote"
_W_ENDNOTE: Final[str] = f"{{{_W_NS}}}endnote"
_W_TYPE: Final[str] = f"{{{_W_NS}}}type"
_W_PPR: Final[str] = f"{{{_W_NS}}}pPr"
_W_PB_BEFORE: Final[str] = f"{{{_W_NS}}}pageBreakBefore"
_W_VAL: Final[str] = f"{{{_W_NS}}}val"
_W_BR: Final[str] = f"{{{_W_NS}}}br"
_W_T: Final[str] = f"{{{_W_NS}}}t"
_W_NBH: Final[str] = f"{{{_W_NS}}}noBreakHyphen"
_PB_SKIP: Final[frozenset[str]] = frozenset(
    {
        *(
            f"{{{_W_NS}}}{n}"
            for n in ("del", "moveFrom", "rPr", "delText", "instrText", "fldData", "rt")
        ),
        _W_PPR,
        "{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback",
    }
)
MAX_SDT_DEPTH: Final[int] = 16
_NOTE_SEPARATOR_TYPES: Final[frozenset[str]] = frozenset({"separator", "continuationSeparator"})
NOTE_PART_SPECS: Final[tuple[tuple[str, str], ...]] = (
    ("word/footnotes.xml", _W_FOOTNOTE),
    ("word/endnotes.xml", _W_ENDNOTE),
)

_CONTROL_AND_BIDI_RE: Final[re.Pattern[str]] = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069"
    r"\ud800-\udfff\ufffe\uffff\U000e0000-\U000e007f]"
)
_UNSAFE_XML_DECL_RE: Final[re.Pattern[bytes]] = re.compile(
    rb"<!(?:DOCTYPE|ENTITY)\b", re.IGNORECASE
)
_UNSAFE_XML_WIDE_PATTERNS: Final[tuple[re.Pattern[bytes], ...]] = tuple(
    re.compile(
        b"|".join(re.escape(token.encode(enc)) for token in ("<!DOCTYPE", "<!ENTITY")),
        re.IGNORECASE,
    )
    for enc in ("utf-16le", "utf-16be", "utf-32le", "utf-32be")
)
_UNSAFE_XML_TAIL_BYTES: Final[int] = 64
_XML_EXTS: Final[tuple[str, ...]] = (".xml", ".rels", ".vml")
_XML_BOMS: Final[tuple[bytes, ...]] = (
    b"\xef\xbb\xbf",
    b"\xff\xfe\x00\x00",
    b"\x00\x00\xfe\xff",
    b"\xff\xfe",
    b"\xfe\xff",
)


def _docx_zip_policy(file_limit: int = MAX_DOCX_FILE_BYTES) -> ZipPolicy:
    return ZipPolicy(
        max_archive_bytes=file_limit,
        max_entries=MAX_DOCX_ENTRIES,
        max_total_uncompressed=MAX_DOCX_TOTAL_UNCOMPRESSED,
        max_member_bytes=MAX_DOCX_MEMBER_BYTES,
        max_member_name_bytes=MAX_DOCX_MEMBER_NAME_BYTES,
        max_compression_ratio=MAX_DOCX_COMPRESSION_RATIO,
        min_ratio_check_bytes=MIN_COMPRESSION_RATIO_CHECK_BYTES,
        allow_directories=True,
        check_symlink_ancestors=True,
        enforce_windows_safe_names=False,
        forbid_hidden_segments=False,
        forbid_trailing_slash_exts=_XML_EXTS,
        verify_declared_size=False,
    )


def _is_xml_content_type(content_type: str) -> bool:
    folded = content_type.strip().casefold()
    if not folded or folded.startswith("image/"):
        return False
    return folded.endswith("+xml") or folded in {"application/xml", "text/xml"}


def _xml_parts_from_content_types(
    archive: zipfile.ZipFile,
    infos: list[zipfile.ZipInfo],
    archive_len: int,
) -> tuple[set[str], tuple[str, ...]]:
    """Collect normalized XML part paths and extensions declared in ``[Content_Types].xml``."""
    ct_info = next(
        (
            info
            for info in infos
            if (safe := safe_member_name(info, forbid_trailing_slash_exts=_XML_EXTS)) is not None
            and safe.casefold() == "[content_types].xml"
        ),
        None,
    )
    if ct_info is None:
        return set(), ()
    if ct_info.file_size > MAX_DOCX_RELS_BYTES:
        raise ValueError("Word document content types exceed size limit.")
    check_compression_ratio(
        ct_info.file_size, ct_info.compress_size, archive_len, _docx_zip_policy()
    )
    raw = read_zip_member_bounded(archive, ct_info, MAX_DOCX_RELS_BYTES)
    if has_unsafe_xml_decl(raw):
        raise ValueError("Word document contains disallowed XML declarations.")
    root = parse_xml_safe(raw)
    if root is None:
        return set(), ()
    part_names: set[str] = set()
    exts: set[str] = set()
    for elem in root.iter():
        tag = elem.tag
        if not isinstance(tag, str):
            continue
        ct = elem.get("ContentType") or ""
        if not _is_xml_content_type(ct):
            continue
        if tag == "Override" or tag.endswith("}Override"):
            part = (elem.get("PartName") or "").lstrip("/")
            if part:
                try:
                    norm_key, _parts = validate_member_name(
                        part, forbid_trailing_slash_exts=_XML_EXTS
                    )
                except ZipGuardError:
                    continue
                part_names.add(norm_key)
        elif tag == "Default" or tag.endswith("}Default"):
            ext = (elem.get("Extension") or "").strip().lstrip(".").casefold()
            if ext:
                exts.add(f".{ext}")
    return part_names, tuple(sorted(exts))


def _sniff_xml_lead(chunk: bytes, *, strip_bom: bool) -> bool | None:
    """Return True if first non-whitespace byte is ``<``, False if other, None if all whitespace."""
    sample = chunk
    if strip_bom:
        for bom in _XML_BOMS:
            if sample.startswith(bom):
                sample = sample[len(bom) :]
                break
    stripped = sample.lstrip(b" \t\r\n\x00")
    if not stripped:
        return None
    return stripped.startswith(b"<")


def strip_control_and_bidi(text: str) -> str:
    """Strip ASCII control characters (keeping tab/newline/CR) and Unicode BiDi controls."""
    if not isinstance(text, str) or not text:
        return ""
    return _CONTROL_AND_BIDI_RE.sub("", text)


def read_zip_member_bounded(
    archive: zipfile.ZipFile,
    name: str | zipfile.ZipInfo,
    max_bytes: int,
) -> bytes:
    """Read one ZIP member in bounded chunks, raising ValueError if it exceeds max_bytes."""
    return _read_zip_member_bounded(archive, name, max_bytes=max_bytes)


def has_unsafe_xml_decl(raw: bytes) -> bool:
    """True when bytes contain DOCTYPE or ENTITY declarations in UTF-8, UTF-16, or UTF-32."""
    if _UNSAFE_XML_DECL_RE.search(raw) is not None:
        return True
    return any(pattern.search(raw) is not None for pattern in _UNSAFE_XML_WIDE_PATTERNS)


def parse_xml_safe(raw: bytes) -> Any | None:
    """Parse bounded OOXML bytes with DTD/entity resolution strictly disabled."""
    if not raw or not raw.strip():
        return None
    if has_unsafe_xml_decl(raw):
        return None
    parser = etree.XMLParser(
        resolve_entities=False,
        no_network=True,
        load_dtd=False,
        huge_tree=False,
        collect_ids=False,
    )
    try:
        root = etree.fromstring(raw, parser=parser)
    except etree.LxmlError:
        return None
    docinfo = root.getroottree().docinfo
    if docinfo.doctype or docinfo.internalDTD is not None or docinfo.externalDTD is not None:
        return None
    return root


def find_zip_member(archive: zipfile.ZipFile, target_path: str) -> str | None:
    """Locate a safe ZIP member by exact path first, then case-insensitive normalized path."""
    return find_safe_zip_member(archive, target_path, forbid_trailing_slash_exts=_XML_EXTS)


def _validate_rels_payload(rels_bytes: bytes, remaining_entries: int) -> int:
    """Validate one OOXML .rels XML part and return the number of Relationship elements."""
    if has_unsafe_xml_decl(rels_bytes):
        raise ValueError("Word document contains disallowed XML declarations in relationships.")
    parser = etree.XMLParser(
        resolve_entities=False,
        no_network=True,
        load_dtd=False,
        huge_tree=False,
    )
    try:
        root = etree.fromstring(rels_bytes, parser=parser)
    except etree.LxmlError as exc:
        raise ValueError(f"Word document contains invalid relationship XML: {exc}") from exc
    docinfo = root.getroottree().docinfo
    if docinfo.doctype or docinfo.internalDTD is not None or docinfo.externalDTD is not None:
        raise ValueError("Word document contains disallowed XML declarations in relationships.")
    count = 0
    for elem in root.iter():
        tag = elem.tag
        if isinstance(tag, str) and (tag == "Relationship" or tag.endswith("}Relationship")):
            count += 1
            if count > remaining_entries:
                raise ValueError("Word document has too many relationships.")
            target_val = elem.get("Target")
            if target_val is not None and len(target_val) > MAX_DOCX_REL_TARGET_LEN:
                raise ValueError("Word document contains an oversized relationship target.")
    return count


def read_docx_bytes_bounded(path: Path, *, max_bytes: int | None = None) -> bytes:
    """Read a Word document file once without following symlinks into bounded bytes."""
    file_limit = MAX_DOCX_FILE_BYTES if max_bytes is None else max_bytes
    return read_file_bytes_bounded(Path(path), max_bytes=file_limit, check_symlink_ancestors=True)


def validate_docx_archive(
    source: Path | bytes | bytearray,
    *,
    max_bytes: int | None = None,
) -> None:
    """Enforce compressed size, member count, path/symlink, relationship, and uncompressed bounds."""
    file_limit = MAX_DOCX_FILE_BYTES if max_bytes is None else max_bytes
    if isinstance(source, (bytes, bytearray)):
        if len(source) > file_limit:
            raise ValueError("Word document exceeds size limit.")
        raw_bytes = bytes(source)
    else:
        raw_bytes = read_docx_bytes_bounded(Path(source), max_bytes=file_limit)
    archive_len = len(raw_bytes)
    policy = _docx_zip_policy(file_limit)
    with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as archive:
        validated = validate_zip_members(archive, policy=policy, archive_len=archive_len)
        ct_xml_parts, ct_xml_exts = _xml_parts_from_content_types(
            archive, [item.info for item in validated], archive_len
        )
        budget = ZipReadBudget(archive_len=archive_len, policy=policy)
        rels_total_bytes = 0
        rels_total_entries = 0
        for item in validated:
            folded_trimmed = item.name.rstrip().rstrip("/").casefold()
            is_rels = folded_trimmed.endswith(".rels")
            is_xml = (
                is_rels
                or folded_trimmed.endswith(_XML_EXTS)
                or item.norm_key in ct_xml_parts
                or (bool(ct_xml_exts) and folded_trimmed.endswith(ct_xml_exts))
            )
            if is_rels and item.info.file_size > MAX_DOCX_RELS_BYTES:
                raise ValueError("Word document relationships exceed size limit.")
            rels_chunks: list[bytes] = []
            xml_tail = b""
            sniff_decided = is_xml
            first_chunk = True
            for chunk in iter_zip_member_chunks(archive, item.info, budget=budget):
                if not sniff_decided:
                    sniff = _sniff_xml_lead(chunk, strip_bom=first_chunk)
                    if sniff is not None:
                        sniff_decided = True
                        is_xml = sniff
                first_chunk = False
                if is_xml:
                    window = xml_tail + chunk
                    if has_unsafe_xml_decl(window):
                        raise ValueError("Word document contains disallowed XML declarations.")
                    xml_tail = window[-_UNSAFE_XML_TAIL_BYTES:]
                if is_rels:
                    rels_total_bytes += len(chunk)
                    if rels_total_bytes > MAX_DOCX_RELS_BYTES:
                        raise ValueError("Word document relationships exceed size limit.")
                    rels_chunks.append(chunk)
            if is_rels:
                rels_total_entries += _validate_rels_payload(
                    b"".join(rels_chunks),
                    MAX_DOCX_RELS_ENTRIES - rels_total_entries,
                )


def _walk_block_container(container: Any, depth: int = 0) -> Iterator[tuple[str, Any]]:
    if depth > MAX_SDT_DEPTH:
        return
    for child in container:
        tag = getattr(child, "tag", None)
        if tag == _W_P:
            yield ("p", child)
        elif tag == _W_TBL:
            yield ("tbl", child)
        elif tag == _W_SDT and (sc := child.find(_W_SDT_CONTENT)) is not None:
            yield from _walk_block_container(sc, depth + 1)


def iter_container_blocks(container: Any) -> Iterator[tuple[str, Any]]:
    """Yield ``("p", <w:p>)`` and ``("tbl", <w:tbl>)`` inside a body, cell, or sdt container."""
    yield from _walk_block_container(container, 0)


def _iter_sdt_children(container: Any, target_tag: str, depth: int = 0) -> Iterator[Any]:
    if depth > MAX_SDT_DEPTH:
        return
    for child in container:
        tag = getattr(child, "tag", None)
        if tag == target_tag:
            yield child
        elif tag == _W_SDT and (sc := child.find(_W_SDT_CONTENT)) is not None:
            yield from _iter_sdt_children(sc, target_tag, depth + 1)


def paragraph_page_break_flags(p_el: Any) -> tuple[bool, bool]:
    """Return ``(break_before, break_after)`` for inline ``w:br w:type='page'`` or ``pageBreakBefore``."""
    p_pr = p_el.find(_W_PPR)
    pb_el = p_pr.find(_W_PB_BEFORE) if p_pr is not None else None
    pb_val = str(pb_el.get(_W_VAL) or "").strip().casefold() if pb_el is not None else "0"
    break_before, break_after, seen_text = pb_val not in {"0", "false", "off"}, False, False

    def _walk(node: Any, depth: int = 0) -> None:
        nonlocal break_before, break_after, seen_text
        if depth > 64:
            return
        for child in node:
            tag = getattr(child, "tag", None)
            if tag in _PB_SKIP or (tag == _W_P and child is not p_el):
                continue
            if tag == _W_BR and child.get(_W_TYPE) == "page":
                break_before, break_after = (
                    (True, break_after) if not seen_text else (break_before, True)
                )
            elif (tag == _W_T and child.text and child.text.strip()) or tag == _W_NBH:
                seen_text, break_after = True, False
            else:
                _walk(child, depth + 1)

    _walk(p_el)
    return break_before, break_after


def iter_table_rows_cells(
    tbl_el: Any, *, max_cells: int = MAX_DOCX_TABLE_CELLS
) -> Iterator[tuple[Any, ...]]:
    """Yield unique ``<w:tc>`` tuples per row, recursing through ``<w:sdt>`` wrappers."""
    seen: set[Any] = set()
    for tr in _iter_sdt_children(tbl_el, _W_TR):
        row: list[Any] = []
        for tc in _iter_sdt_children(tr, _W_TC):
            if tc in seen:
                continue
            seen.add(tc)
            if len(seen) > max_cells:
                if row:
                    yield tuple(row)
                return
            row.append(tc)
        if row:
            yield tuple(row)


def iter_body_blocks(document: Any) -> Iterator[tuple[str, Any]]:
    """Yield ``("p", <w:p>)`` and ``("tbl", <w:tbl>)`` children of a document body in order."""
    doc_el = getattr(document, "element", None)
    body_el = getattr(doc_el, "body", None) if doc_el is not None else None
    if body_el is not None:
        yield from _walk_block_container(body_el, 0)


def _collect_tc_blocks(tc: Any) -> tuple[tuple[Any, ...], tuple[Any, ...]]:
    direct_ps: list[Any] = []
    nested_tbls: list[Any] = []
    for kind, node in _walk_block_container(tc, 0):
        (direct_ps if kind == "p" else nested_tbls).append(node)
    return tuple(direct_ps), tuple(nested_tbls)


def iter_table_row_paragraphs(
    tbl_el: Any,
    *,
    max_cells: int = MAX_DOCX_TABLE_CELLS,
) -> Iterator[tuple[tuple[Any, ...], ...]]:
    """Yield rows of unique cells as tuples of ``<w:p>`` elements, bounded by ``max_cells``."""
    # Strong <w:tc> refs prevent CPython from recycling lxml proxy addresses across rows.
    seen: set[Any] = set()
    emitted = 0

    def _walk_tbl(node: Any, depth: int = 0) -> Iterator[tuple[tuple[Any, ...], ...]]:
        nonlocal emitted
        if depth > MAX_SDT_DEPTH:
            return
        for tr in _iter_sdt_children(node, _W_TR, depth):
            row_cells: list[tuple[Any, ...]] = []
            for tc in _iter_sdt_children(tr, _W_TC, depth):
                if tc in seen:
                    continue
                seen.add(tc)
                emitted += 1
                if emitted > max_cells:
                    return
                direct_ps, nested_tbls = _collect_tc_blocks(tc)
                if direct_ps:
                    row_cells.append(direct_ps)
                for nested in nested_tbls:
                    if row_cells:
                        yield tuple(row_cells)
                        row_cells = []
                    yield from _walk_tbl(nested, depth + 1)
                    if emitted > max_cells:
                        return
            if row_cells:
                yield tuple(row_cells)

    yield from _walk_tbl(tbl_el, 0)


def iter_note_part_roots(archive: zipfile.ZipFile) -> Iterator[tuple[str, Any]]:
    """Yield ``(note_tag, root_element)`` for present, valid footnote and endnote XML parts."""
    for part_name, note_tag in NOTE_PART_SPECS:
        member = find_zip_member(archive, part_name)
        if member is None:
            continue
        try:
            part_bytes = read_zip_member_bounded(archive, member, MAX_DOCX_MEMBER_BYTES)
        except ValueError:
            continue
        root = parse_xml_safe(part_bytes)
        if root is not None:
            yield note_tag, root


def extract_docx_note_paragraphs_from_bytes(raw_bytes: bytes) -> tuple[Any, ...]:
    """Extract non-separator paragraph elements from ``word/footnotes.xml`` and ``word/endnotes.xml``."""
    paragraphs: list[Any] = []
    try:
        with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as archive:
            for note_tag, root in iter_note_part_roots(archive):
                for note_el in root.findall(note_tag):
                    if str(note_el.get(_W_TYPE) or "").strip() not in _NOTE_SEPARATOR_TYPES:
                        paragraphs.extend(note_el.findall(_W_P))
    except (zipfile.BadZipFile, KeyError, OSError):
        return ()
    return tuple(paragraphs)
