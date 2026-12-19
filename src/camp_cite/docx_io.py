"""Bounded, lazy-docx Word (.docx) reader and standalone reference-list writer for Camp Cite.

All ``docx`` and ``lxml`` imports stay strictly inside function bodies so the
core ``camp_cite`` package remains pure Python stdlib at import time.
"""

from __future__ import annotations

import errno
import io
import os
import re
import stat
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final

from camp_cite._docx_security import (
    MAX_DOCX_RELS_BYTES as _MAX_DOCX_RELS_BYTES,
)
from camp_cite._docx_security import (
    MAX_DOCX_RELS_ENTRIES as _MAX_DOCX_RELS_ENTRIES,
)
from camp_cite._docx_security import (
    UNSAFE_XML_TOKENS as _UNSAFE_XML_TOKENS,
)
from camp_cite._docx_security import (
    check_compression_ratio as _check_compression_ratio,
)
from camp_cite._docx_security import (
    is_rels_part_name as _is_rels_part_name,
)
from camp_cite._docx_security import (
    is_xml_part_name as _is_xml_part_name,
)
from camp_cite._docx_security import (
    is_zip_symlink as _is_zip_symlink,
)
from camp_cite._docx_security import (
    reject_symlink_chain as _reject_symlink_chain_impl,
)
from camp_cite._docx_security import (
    validate_and_normalize_zip_member_name as _validate_zip_member_name,
)
from camp_cite._docx_security import (
    validate_rels_root as _validate_rels_root,
)
from camp_cite._docx_security import (
    write_bytes_atomic as _write_bytes_atomic_impl,
)
from camp_cite.model import BibliographyLayout, CheckCoverage, ReferenceEntry, TextRun

MAX_DOCX_FILE_BYTES: Final[int] = 50 * 1024 * 1024
MAX_DOCX_ENTRIES: Final[int] = 2_000
MAX_DOCX_MEMBER_BYTES: Final[int] = 20 * 1024 * 1024
MAX_DOCX_TOTAL_UNCOMPRESSED: Final[int] = 64 * 1024 * 1024
MAX_DOCX_MEMBER_NAME_BYTES: Final[int] = 512
MAX_COMPRESSION_RATIO: Final[float] = 100.0
COMPRESSION_RATIO_MIN_BYTES: Final[int] = 512 * 1024
MAX_TABLE_CELLS: Final[int] = 20_000

_OLE_MAGIC: Final[bytes] = b"\xd0\xcf\x11\xe0"
_ENCRYPTED_MARKERS: Final[tuple[bytes, ...]] = (
    b"EncryptionInfo",
    b"EncryptedPackage",
    "EncryptionInfo".encode("utf-16le"),
    "EncryptedPackage".encode("utf-16le"),
)

_W_NS: Final[str] = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_MC_NS: Final[str] = "http://schemas.openxmlformats.org/markup-compatibility/2006"
_W_BODY: Final[str] = f"{{{_W_NS}}}body"
_W_P: Final[str] = f"{{{_W_NS}}}p"
_W_PPR: Final[str] = f"{{{_W_NS}}}pPr"
_W_PSTYLE: Final[str] = f"{{{_W_NS}}}pStyle"
_W_TBL: Final[str] = f"{{{_W_NS}}}tbl"
_W_TR: Final[str] = f"{{{_W_NS}}}tr"
_W_TC: Final[str] = f"{{{_W_NS}}}tc"
_W_R: Final[str] = f"{{{_W_NS}}}r"
_W_RPR: Final[str] = f"{{{_W_NS}}}rPr"
_W_T: Final[str] = f"{{{_W_NS}}}t"
_W_TAB: Final[str] = f"{{{_W_NS}}}tab"
_W_BR: Final[str] = f"{{{_W_NS}}}br"
_W_CR: Final[str] = f"{{{_W_NS}}}cr"
_W_NO_BREAK_HYPHEN: Final[str] = f"{{{_W_NS}}}noBreakHyphen"
_W_LAST_RENDERED_PAGE_BREAK: Final[str] = f"{{{_W_NS}}}lastRenderedPageBreak"
_W_PROOF_ERR: Final[str] = f"{{{_W_NS}}}proofErr"
_W_SECT_PR: Final[str] = f"{{{_W_NS}}}sectPr"
_W_DRAWING: Final[str] = f"{{{_W_NS}}}drawing"
_W_PICT: Final[str] = f"{{{_W_NS}}}pict"
_W_I: Final[str] = f"{{{_W_NS}}}i"
_W_B: Final[str] = f"{{{_W_NS}}}b"
_W_VERT_ALIGN: Final[str] = f"{{{_W_NS}}}vertAlign"
_W_SMALL_CAPS: Final[str] = f"{{{_W_NS}}}smallCaps"
_W_VAL: Final[str] = f"{{{_W_NS}}}val"
_W_TYPE: Final[str] = f"{{{_W_NS}}}type"
_W_STYLE: Final[str] = f"{{{_W_NS}}}style"
_W_STYLE_ID: Final[str] = f"{{{_W_NS}}}styleId"
_W_NAME: Final[str] = f"{{{_W_NS}}}name"
_W_INS: Final[str] = f"{{{_W_NS}}}ins"
_W_DEL: Final[str] = f"{{{_W_NS}}}del"
_W_MOVE_FROM: Final[str] = f"{{{_W_NS}}}moveFrom"
_W_MOVE_TO: Final[str] = f"{{{_W_NS}}}moveTo"
_W_R_PR_CHANGE: Final[str] = f"{{{_W_NS}}}rPrChange"
_W_P_PR_CHANGE: Final[str] = f"{{{_W_NS}}}pPrChange"
_W_SECT_PR_CHANGE: Final[str] = f"{{{_W_NS}}}sectPrChange"
_W_TBL_PR_CHANGE: Final[str] = f"{{{_W_NS}}}tblPrChange"
_W_TBL_GRID_CHANGE: Final[str] = f"{{{_W_NS}}}tblGridChange"
_W_TR_PR_CHANGE: Final[str] = f"{{{_W_NS}}}trPrChange"
_W_TC_PR_CHANGE: Final[str] = f"{{{_W_NS}}}tcPrChange"
_W_NUMBERING_CHANGE: Final[str] = f"{{{_W_NS}}}numberingChange"
_W_DEL_TEXT: Final[str] = f"{{{_W_NS}}}delText"
_TRACKED_CHANGE_TAGS: Final[frozenset[str]] = frozenset(
    {
        _W_INS,
        _W_DEL,
        _W_MOVE_FROM,
        _W_MOVE_TO,
        _W_R_PR_CHANGE,
        _W_P_PR_CHANGE,
        _W_SECT_PR_CHANGE,
        _W_TBL_PR_CHANGE,
        _W_TBL_GRID_CHANGE,
        _W_TR_PR_CHANGE,
        _W_TC_PR_CHANGE,
        _W_NUMBERING_CHANGE,
    }
)
_W_FLD_CHAR: Final[str] = f"{{{_W_NS}}}fldChar"
_W_FLD_CHAR_TYPE: Final[str] = f"{{{_W_NS}}}fldCharType"
_W_FLD_SIMPLE: Final[str] = f"{{{_W_NS}}}fldSimple"
_W_INSTR_ATTR: Final[str] = f"{{{_W_NS}}}instr"
_W_INSTR_TEXT: Final[str] = f"{{{_W_NS}}}instrText"
_W_FLD_DATA: Final[str] = f"{{{_W_NS}}}fldData"
_W_TXBX_CONTENT: Final[str] = f"{{{_W_NS}}}txbxContent"
_W_FOOTNOTE: Final[str] = f"{{{_W_NS}}}footnote"
_W_ENDNOTE: Final[str] = f"{{{_W_NS}}}endnote"
_W_COMMENT: Final[str] = f"{{{_W_NS}}}comment"
_MC_FALLBACK: Final[str] = f"{{{_MC_NS}}}Fallback"

_SKIP_VISIBLE_TAGS: Final[frozenset[str]] = frozenset(
    {
        _W_DEL,
        _W_MOVE_FROM,
        _W_DEL_TEXT,
        _W_PPR,
        _W_RPR,
        _W_FLD_DATA,
        _W_TXBX_CONTENT,
        _MC_FALLBACK,
    }
)

_CONTROL_AND_BIDI_RE: Final[re.Pattern[str]] = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069"
    r"\ud800-\udfff\ufffe\uffff\U000e0000-\U000e007f]"
)
_REF_HEADING_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:(?:\d{1,2}(?:\.\d{1,2}){0,2}|[ivxlcdm]{1,5})[.)]?\s++)?"
    r"(?:references|reference\s++list|works\s++cited|bibliography|list\s++of\s++references)\s*+:?$",
    re.IGNORECASE,
)
_APPENDIX_STOP_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:(?:\d{1,2}(?:\.\d{1,2}){0,2})[.)]?\s++)?"
    r"(?:appendi(?:x|ces)(?:\s++[A-Z0-9]{1,4})?|annex(?:\s++[A-Z0-9]{1,4})?"
    r"|supplementary\s++(?:material|materials|information|data|files|tables|figures)"
    r"|(?:list\s++of\s++)?(?:figures|tables)|glossary|footnotes|endnotes)"
    r"(?:\s*+[:\u2013\u2014-]\s*+[^\n]{1,70})?$",
    re.IGNORECASE,
)
_YEAR_IN_TEXT_RE: Final[re.Pattern[str]] = re.compile(r"(?<!\d)(?:1[6-9]|20)\d{2}(?!\d)")
_REF_ENTRY_DATE_RE: Final[re.Pattern[str]] = re.compile(
    r"\(\s*+(?:(?:1[5-9]\d{2}|20\d{2})[a-z]?|n\.d\.(?:-[a-z]|\s*+[a-z])?|no\s++date(?:\s++[a-z])?|in\s++press(?:-[a-z]|\s++[a-z])?|forthcoming(?:-[a-z]|\s++[a-z])?)(?:,\s*+[^()]{1,40})?\s*+\)",
    re.IGNORECASE,
)
_UNSW_REF_ENTRY_DATE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<=\s)(?:(?:1[5-9]\d{2}|20\d{2})[a-z]?|n\.d\.(?:[-\s]?[a-z])?|in\s++press(?:[-\s][a-z])?|forthcoming(?:[-\s][a-z])?)(?=,\s++)",
    re.IGNORECASE,
)
_AU_STATUTE_ENTRY_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:Act|Ordinance|Regulations?|Bill|Code|Law)\b[^\n]{0,40}\((?:Cth|NSW|Vic|Qld|WA|SA|Tas|ACT|NT)\)",
    re.IGNORECASE,
)
_NEUTRAL_CASE_ENTRY_RE: Final[re.Pattern[str]] = re.compile(
    r"\[(?:1[5-9]\d{2}|20\d{2})\]\s++(?:\d{1,4}\s++)?[A-Za-z][A-Za-z0-9]{1,14}\b",
)


def _has_reference_entry_date(line_text: str) -> bool:
    """True when ``line_text`` carries a parenthesized (APA/CTR), unparenthesized (UNSW), or legal entry date."""
    if _REF_ENTRY_DATE_RE.search(line_text) is not None:
        return True
    if (
        _AU_STATUTE_ENTRY_RE.search(line_text) is not None
        or _NEUTRAL_CASE_ENTRY_RE.search(line_text) is not None
    ):
        return True
    prefix = line_text[:2000]
    low = prefix.casefold()
    cap = len(prefix)
    for barrier in (
        ", '",
        ", \u2018",
        ", accessed ",
        ", viewed ",
        ", retrieved ",
        "<http",
        "http://",
        "https://",
        "doi:",
    ):
        idx = low.find(barrier)
        if idx != -1 and idx < cap:
            cap = idx
    search_buf = prefix[: min(len(prefix), cap + 2)]
    m = _UNSW_REF_ENTRY_DATE_RE.search(search_buf)
    return m is not None and 2 <= m.start() < cap


_WORD_FIELD_ERROR_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:error!\s++reference\s++source\s++not\s++found|invalid\s++source\s++specified)",
    re.IGNORECASE,
)
_CITATION_TAG_YEAR_RE: Final[re.Pattern[str]] = re.compile(
    r"\bCITATION\s++([A-Za-z][A-Za-z0-9_-]{0,40})\b",
    re.IGNORECASE,
)


class DocxRefusalError(Exception):
    """Structured refusal raised when a Word file fails safety, format, or write checks."""

    def __init__(self, code: str, reason: str, next_step: str) -> None:
        super().__init__(reason)
        self.code = code
        self.reason = reason
        self.next_step = next_step


@dataclass(frozen=True)
class DocxParagraph:
    """One extracted paragraph with run-level formatting metadata."""

    index: int
    text: str
    runs: tuple[TextRun, ...] = ()
    style_name: str = "Normal"
    in_table: bool = False
    is_heading: bool = False
    in_post_references: bool = False


@dataclass(frozen=True)
class DocxFieldMismatch:
    """Detected mismatch or broken visible result on a Word or citation-manager field."""

    location: str
    instruction: str
    visible_text: str


@dataclass(frozen=True)
class DocxSpanReplacement:
    """One verified character-span citation replacement inside a Word paragraph."""

    start: int
    end: int
    expected_text: str
    replacement_runs: tuple[TextRun, ...]


@dataclass(frozen=True)
class DocxConvertedReference:
    """One converted or verbatim-preserved reference paragraph for a Word References section."""

    text: str
    runs: tuple[TextRun, ...] = ()


@dataclass(frozen=True)
class DocxDocumentSnapshot:
    """Structured snapshot extracted safely from a ``.docx`` package."""

    path: str
    body_paragraphs: tuple[DocxParagraph, ...] = ()
    table_paragraphs: tuple[DocxParagraph, ...] = ()
    reference_paragraphs: tuple[DocxParagraph, ...] = ()
    references_heading: str = ""
    appendix_paragraphs_skipped: int = 0
    has_footnotes: bool = False
    footnote_count: int = 0
    has_endnotes: bool = False
    endnote_count: int = 0
    has_comments: bool = False
    comment_count: int = 0
    has_tracked_changes: bool = False
    has_text_boxes: bool = False
    text_box_count: int = 0
    third_party_citation_fields: tuple[str, ...] = ()
    native_word_citation_fields: int = 0
    field_visible_mismatches: tuple[DocxFieldMismatch, ...] = ()
    coverage: CheckCoverage = field(default_factory=CheckCoverage)


def is_reference_heading_line(text: str) -> bool:
    """True when ``text`` is a standalone References / Bibliography section heading."""
    cleaned = " ".join(text.strip().split())
    if not cleaned or len(cleaned) > 60:
        return False
    return _REF_HEADING_RE.fullmatch(cleaned) is not None


def is_appendix_stop_line(text: str, *, is_heading: bool = False) -> bool:
    """True when a paragraph marks the end of References (Appendix, Annex, Figures, Tables)."""
    cleaned = " ".join(text.strip().split())
    if not cleaned:
        return False
    if is_heading and not is_reference_heading_line(cleaned):
        return True
    if len(cleaned) > 100:
        return False
    # Never stop on a line that looks like a bibliography entry containing "(2020)" or UNSW "2020,"
    if _has_reference_entry_date(cleaned):
        return False
    return _APPENDIX_STOP_RE.fullmatch(cleaned) is not None


def _strip_control_and_bidi(text: str) -> str:
    if not text:
        return ""
    return _CONTROL_AND_BIDI_RE.sub("", text)


def reject_symlink_chain(path: Path) -> None:
    """Reject symlinks on ``path`` or any ancestor directory (exempting macOS root links)."""
    _reject_symlink_chain_impl(path, DocxRefusalError)


def _read_file_bytes_bounded(path: Path) -> bytes:
    reject_symlink_chain(path)
    flags = os.O_RDONLY
    if hasattr(os, "O_CLOEXEC"):
        flags |= os.O_CLOEXEC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(path, flags)
    except FileNotFoundError as exc:
        raise DocxRefusalError(
            "file-not-found",
            f"Word file could not be found: {path.name}.",
            "Check the file path and try again.",
        ) from exc
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise DocxRefusalError(
                "symlink-refused",
                "Linked files or shortcuts cannot be opened for safety.",
                "Move or copy the Word file into a regular folder and try again.",
            ) from exc
        raise DocxRefusalError(
            "io-error",
            f"Word file could not be opened: {path.name}.",
            "Check that the file is not locked in another app and permissions allow reading.",
        ) from exc

    chunks: list[bytes] = []
    total = 0
    limit = MAX_DOCX_FILE_BYTES + 1
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise DocxRefusalError(
                "invalid-file",
                "Only regular Word (.docx) files can be checked.",
                "Choose a regular .docx file and try again.",
            )
        if st.st_size > MAX_DOCX_FILE_BYTES:
            raise DocxRefusalError(
                "file-too-large",
                f"This Word file exceeds the {MAX_DOCX_FILE_BYTES // (1024 * 1024)} MB safety limit.",
                "Reduce embedded media size or save a text-focused copy as .docx and try again.",
            )
        while total < limit:
            chunk = os.read(fd, min(65536, limit - total))
            if not chunk:
                break
            total += len(chunk)
            chunks.append(chunk)
    finally:
        os.close(fd)

    if total > MAX_DOCX_FILE_BYTES:
        raise DocxRefusalError(
            "file-too-large",
            f"This Word file exceeds the {MAX_DOCX_FILE_BYTES // (1024 * 1024)} MB safety limit.",
            "Reduce embedded media size or save a text-focused copy as .docx and try again.",
        )
    return b"".join(chunks)


def _validate_and_read_zip_members(raw: bytes) -> dict[str, bytes]:
    if raw.startswith(_OLE_MAGIC):
        if any(marker in raw for marker in _ENCRYPTED_MARKERS):
            raise DocxRefusalError(
                "encrypted-docx",
                "This Word file is password-protected or encrypted and cannot be read.",
                "Remove password protection before checking.",
            )
        raise DocxRefusalError(
            "legacy-doc",
            "Legacy .doc files are not supported.",
            "Save this file as .docx in Word.",
        )

    try:
        zf = zipfile.ZipFile(io.BytesIO(raw), "r")
    except zipfile.BadZipFile as exc:
        raise DocxRefusalError(
            "corrupt-docx",
            "This file is not a valid Word (.docx) document or its archive is damaged.",
            "Open the file in Word and re-save it as .docx, then try checking again.",
        ) from exc

    members: dict[str, bytes] = {}
    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_DOCX_ENTRIES:
            raise DocxRefusalError(
                "zip-bounds-exceeded",
                "This Word archive contains too many entries to scan safely.",
                "Re-save a clean copy of the document in Word and try again.",
            )

        names_folded: set[str] = set()
        for info in infos:
            if _is_zip_symlink(info.external_attr):
                raise DocxRefusalError(
                    "corrupt-docx",
                    "This Word archive contains a symbolic link entry.",
                    "Re-save a clean copy of the document in Word and try again.",
                )
            _validate_zip_member_name(
                info.filename,
                seen_folded=names_folded,
                refusal_cls=DocxRefusalError,
            )
        if "encryptioninfo" in names_folded or "encryptedpackage" in names_folded:
            raise DocxRefusalError(
                "encrypted-docx",
                "This Word file is password-protected or encrypted and cannot be read.",
                "Remove password protection before checking.",
            )

        archive_len = len(raw)
        total_uncompressed = 0
        total_compressed = 0
        rels_total_bytes = 0
        for info in infos:
            if (
                len(info.filename.encode("utf-8", errors="surrogatepass"))
                > MAX_DOCX_MEMBER_NAME_BYTES
            ):
                raise DocxRefusalError(
                    "zip-bounds-exceeded",
                    "This Word archive contains an oversized internal entry name.",
                    "Re-save a clean copy of the document in Word and try again.",
                )
            if info.file_size > MAX_DOCX_MEMBER_BYTES:
                raise DocxRefusalError(
                    "zip-bounds-exceeded",
                    "This Word archive contains an oversized internal file.",
                    "Re-save a clean copy of the document in Word and try again.",
                )
            is_rels = not info.is_dir() and _is_rels_part_name(info.filename)
            if is_rels and info.file_size > _MAX_DOCX_RELS_BYTES:
                raise DocxRefusalError(
                    "zip-bounds-exceeded",
                    "This Word document relationships exceed size limit.",
                    "Re-save a clean copy of the document in Word and try again.",
                )
            _check_compression_ratio(
                info.file_size,
                info.compress_size,
                archive_len,
                min_bytes=COMPRESSION_RATIO_MIN_BYTES,
                max_ratio=MAX_COMPRESSION_RATIO,
                refusal_cls=DocxRefusalError,
            )
            total_compressed += info.compress_size
            keep_xml = not info.is_dir() and (
                info.filename
                in {
                    "word/document.xml",
                    "word/styles.xml",
                    "word/footnotes.xml",
                    "word/endnotes.xml",
                    "word/comments.xml",
                }
                or _is_xml_part_name(info.filename)
            )

            member_chunks: list[bytes] = []
            member_total = 0
            try:
                with zf.open(info, "r") as handle:
                    while True:
                        chunk = handle.read(65536)
                        if not chunk:
                            break
                        member_total += len(chunk)
                        total_uncompressed += len(chunk)
                        if (
                            member_total > MAX_DOCX_MEMBER_BYTES
                            or total_uncompressed > MAX_DOCX_TOTAL_UNCOMPRESSED
                        ):
                            raise DocxRefusalError(
                                "zip-bounds-exceeded",
                                "This Word archive expands beyond safe memory limits.",
                                "Re-save a clean copy of the document in Word and try again.",
                            )
                        if is_rels:
                            rels_total_bytes += len(chunk)
                            if rels_total_bytes > _MAX_DOCX_RELS_BYTES:
                                raise DocxRefusalError(
                                    "zip-bounds-exceeded",
                                    "This Word document relationships exceed size limit.",
                                    "Re-save a clean copy of the document in Word and try again.",
                                )
                        _check_compression_ratio(
                            member_total,
                            info.compress_size,
                            archive_len,
                            min_bytes=COMPRESSION_RATIO_MIN_BYTES,
                            max_ratio=MAX_COMPRESSION_RATIO,
                            refusal_cls=DocxRefusalError,
                        )
                        _check_compression_ratio(
                            total_uncompressed,
                            total_compressed,
                            archive_len,
                            min_bytes=COMPRESSION_RATIO_MIN_BYTES,
                            max_ratio=MAX_COMPRESSION_RATIO,
                            refusal_cls=DocxRefusalError,
                        )
                        if keep_xml:
                            member_chunks.append(chunk)
            except (zipfile.BadZipFile, RuntimeError) as exc:
                msg = str(exc).casefold()
                if "encrypted" in msg or "password" in msg:
                    raise DocxRefusalError(
                        "encrypted-docx",
                        "This Word file is password-protected or encrypted and cannot be read.",
                        "Remove password protection before checking.",
                    ) from exc
                raise DocxRefusalError(
                    "corrupt-docx",
                    "This Word archive is damaged and cannot be read cleanly.",
                    "Open the file in Word and re-save it as .docx, then try checking again.",
                ) from exc

            if keep_xml:
                members[info.filename] = b"".join(member_chunks)

    if "word/document.xml" not in members:
        raise DocxRefusalError(
            "corrupt-docx",
            "This file is missing Word document content (word/document.xml).",
            "Save this file as .docx in Word.",
        )
    return members


def _parse_xml_safe(xml_bytes: bytes) -> Any:
    from lxml import etree

    upper_bytes = xml_bytes.upper()
    for token in _UNSAFE_XML_TOKENS:
        if token in upper_bytes or token in xml_bytes:
            raise DocxRefusalError(
                "unsafe-xml",
                "This Word document contains disallowed XML entity or DOCTYPE declarations.",
                "Re-save a clean copy of the document in Word and try again.",
            )
    parser = etree.XMLParser(
        resolve_entities=False,
        no_network=True,
        huge_tree=False,
        load_dtd=False,
        collect_ids=False,
    )
    try:
        root = etree.fromstring(xml_bytes, parser=parser)
    except etree.LxmlError as exc:
        raise DocxRefusalError(
            "corrupt-docx",
            "This Word document contains unreadable XML.",
            "Open the file in Word and re-save it as .docx, then try checking again.",
        ) from exc
    docinfo = root.getroottree().docinfo
    if docinfo.doctype or docinfo.internalDTD is not None or docinfo.externalDTD is not None:
        raise DocxRefusalError(
            "unsafe-xml",
            "This Word document contains disallowed XML entity or DOCTYPE declarations.",
            "Re-save a clean copy of the document in Word and try again.",
        )
    return root


def _style_name_map_from_root(root: Any) -> dict[str, str]:
    if root is None:
        return {}
    mapping: dict[str, str] = {}
    for child in root:
        if child.tag != _W_STYLE:
            continue
        sid = child.get(_W_STYLE_ID)
        if not sid:
            continue
        name_el = child.find(_W_NAME)
        val = name_el.get(_W_VAL) if name_el is not None else None
        mapping[sid] = str(val or sid)
    return mapping


def _style_name_map(styles_xml: bytes | None) -> dict[str, str]:
    if not styles_xml:
        return {}
    return _style_name_map_from_root(_parse_xml_safe(styles_xml))


def _bool_prop(rpr: Any, tag: str) -> bool:
    if rpr is None:
        return False
    el = rpr.find(tag)
    if el is None:
        return False
    val = el.get(_W_VAL)
    if val is None:
        return True
    return str(val).strip().casefold() not in {"0", "false", "off", "none"}


def _is_superscript(rpr: Any) -> bool:
    if rpr is None:
        return False
    el = rpr.find(_W_VERT_ALIGN)
    if el is None:
        return False
    return str(el.get(_W_VAL) or "").strip().casefold() == "superscript"


def _merge_runs(runs: list[TextRun]) -> tuple[TextRun, ...]:
    merged: list[TextRun] = []
    cur_style: tuple[bool, bool, bool, bool] | None = None
    buf: list[str] = []

    def _flush() -> None:
        if cur_style is not None and buf:
            merged.append(
                TextRun(
                    text="".join(buf),
                    italic=cur_style[0],
                    bold=cur_style[1],
                    superscript=cur_style[2],
                    small_caps=cur_style[3],
                )
            )
            buf.clear()

    for run in runs:
        if not run.text:
            continue
        style = (run.italic, run.bold, run.superscript, run.small_caps)
        if style == cur_style:
            buf.append(run.text)
        else:
            _flush()
            cur_style = style
            buf.append(run.text)
    _flush()
    return tuple(merged)


def _classify_field_instruction(
    instr: str,
    visible: str,
    location: str,
    third_party_out: set[str],
    mismatches_out: list[DocxFieldMismatch],
) -> int:
    """Inspect one Word field instruction; returns 1 if native Word citation field else 0."""
    upper = instr.upper()
    native_inc = 0
    matched_manager = False
    if "ZOTERO" in upper or "CSL_CITATION" in upper:
        third_party_out.add("Zotero")
        matched_manager = True
    if "EN.CITE" in upper or "ENDNOTE" in upper:
        third_party_out.add("EndNote")
        matched_manager = True
    if "MENDELEY" in upper:
        third_party_out.add("Mendeley")
        matched_manager = True
    if "REFWORKS" in upper:
        third_party_out.add("RefWorks")
        matched_manager = True

    if not matched_manager and ("CITATION" in upper or "BIBLIOGRAPHY" in upper):
        native_inc = 1

    if matched_manager or native_inc:
        clean_vis = visible.strip()
        if not clean_vis or _WORD_FIELD_ERROR_RE.search(clean_vis):
            mismatches_out.append(
                DocxFieldMismatch(
                    location=location,
                    instruction=" ".join(instr.split())[:160],
                    visible_text=clean_vis[:160],
                )
            )
        elif native_inc and "CITATION" in upper:
            tag_m = _CITATION_TAG_YEAR_RE.search(instr)
            if tag_m is not None:
                tag_token = tag_m.group(1)
                tag_years = _YEAR_IN_TEXT_RE.findall(tag_token)
                if tag_years and not any(yr in clean_vis for yr in tag_years):
                    mismatches_out.append(
                        DocxFieldMismatch(
                            location=location,
                            instruction=" ".join(instr.split())[:160],
                            visible_text=clean_vis[:160],
                        )
                    )
    return native_inc


def _extract_paragraph(
    p_el: Any,
    *,
    index: int,
    style_names: dict[str, str],
    in_table: bool,
    location_prefix: str,
    third_party_out: set[str],
    mismatches_out: list[DocxFieldMismatch],
) -> tuple[DocxParagraph, bool, int, int]:
    """Return ``(DocxParagraph, has_tracked_changes, text_box_count, native_fields)``."""
    ppr = p_el.find(_W_PPR)
    pstyle = ppr.find(_W_PSTYLE) if ppr is not None else None
    sid = pstyle.get(_W_VAL) if pstyle is not None else None
    style_name = style_names.get(sid, sid) if sid else "Normal"
    is_heading = style_name.casefold().startswith("heading") or style_name.casefold() in {
        "title",
        "subtitle",
    }

    runs: list[TextRun] = []
    has_tracked = False
    txbx_count = 0
    native_fields = 0

    field_depth = 0
    in_result = False
    instr_parts: list[str] = []
    result_parts: list[str] = []
    location = f"{location_prefix} {index + 1}"

    def _walk(node: Any) -> None:
        nonlocal has_tracked, txbx_count, native_fields, field_depth, in_result
        tag = getattr(node, "tag", None)
        if tag in _TRACKED_CHANGE_TAGS:
            has_tracked = True
        if tag == _W_TXBX_CONTENT:
            txbx_count += 1
            return
        if tag in _SKIP_VISIBLE_TAGS:
            return
        if tag == _W_P and node is not p_el:
            return

        if tag == _W_FLD_SIMPLE:
            instr = str(node.get(_W_INSTR_ATTR) or "")
            before_len = len(runs)
            for child in node:
                _walk(child)
            vis = "".join(r.text for r in runs[before_len:])
            native_fields += _classify_field_instruction(
                instr, vis, location, third_party_out, mismatches_out
            )
            return

        if tag == _W_R:
            rpr = node.find(_W_RPR)
            italic = _bool_prop(rpr, _W_I)
            bold = _bool_prop(rpr, _W_B)
            superscript = _is_superscript(rpr)
            small_caps = _bool_prop(rpr, _W_SMALL_CAPS)
            for child in node:
                ctag = getattr(child, "tag", None)
                if ctag == _W_FLD_CHAR:
                    kind = str(child.get(_W_FLD_CHAR_TYPE) or "")
                    if kind == "begin":
                        if field_depth == 0:
                            instr_parts.clear()
                            result_parts.clear()
                            in_result = False
                        field_depth += 1
                    elif kind == "separate" and field_depth == 1:
                        in_result = True
                    elif kind == "end" and field_depth > 0:
                        field_depth -= 1
                        if field_depth == 0:
                            native_fields += _classify_field_instruction(
                                "".join(instr_parts),
                                "".join(result_parts),
                                location,
                                third_party_out,
                                mismatches_out,
                            )
                            instr_parts.clear()
                            result_parts.clear()
                            in_result = False
                elif ctag == _W_INSTR_TEXT:
                    if field_depth >= 1 and not in_result and child.text:
                        instr_parts.append(child.text)
                elif ctag == _W_T and child.text:
                    cleaned = _strip_control_and_bidi(child.text)
                    if cleaned:
                        if field_depth > 0 and not in_result:
                            continue
                        if field_depth > 0 and in_result:
                            result_parts.append(cleaned)
                        runs.append(
                            TextRun(
                                text=cleaned,
                                italic=italic,
                                bold=bold,
                                superscript=superscript,
                                small_caps=small_caps,
                            )
                        )
                elif ctag == _W_NO_BREAK_HYPHEN:
                    if field_depth > 0 and not in_result:
                        continue
                    if field_depth > 0 and in_result:
                        result_parts.append("-")
                    runs.append(
                        TextRun(
                            text="-",
                            italic=italic,
                            bold=bold,
                            superscript=superscript,
                            small_caps=small_caps,
                        )
                    )
                elif ctag in {_W_TAB, _W_BR, _W_CR}:
                    piece = "\t" if ctag == _W_TAB else "\n"
                    if field_depth > 0 and not in_result:
                        continue
                    if field_depth > 0 and in_result:
                        result_parts.append(piece)
                    runs.append(TextRun(text=piece))
                elif ctag == _W_TXBX_CONTENT:
                    txbx_count += 1
                else:
                    # Check nested drawing/txbxContent inside runs without emitting drawing text
                    for sub in child.iter(_W_TXBX_CONTENT):
                        del sub
                        txbx_count += 1
            return

        for child in node:
            _walk(child)

    _walk(p_el)
    merged = _merge_runs(runs)
    text = "".join(r.text for r in merged)
    return (
        DocxParagraph(
            index=index,
            text=text,
            runs=merged,
            style_name=style_name,
            in_table=in_table,
            is_heading=is_heading,
        ),
        has_tracked,
        txbx_count,
        native_fields,
    )


def _count_nonempty_notes(xml_bytes: bytes | None, item_tag: str) -> int:
    if not xml_bytes:
        return 0
    root = _parse_xml_safe(xml_bytes)
    count = 0
    for item in root.iter(item_tag):
        kind = str(item.get(_W_TYPE) or "").strip().casefold()
        if kind in {"separator", "continuationseparator", "continuationnotice"}:
            continue
        text = "".join(t.text or "" for t in item.iter(_W_T)).strip()
        if text:
            count += 1
    return count


def _has_tracked_changes_in_xml(root: Any) -> bool:
    """Return True when an OOXML part contains any Word Track Changes revision element."""
    w_prefix = f"{{{_W_NS}}}"
    for el in root.iter():
        tag = getattr(el, "tag", None)
        if tag in _TRACKED_CHANGE_TAGS:
            return True
        if isinstance(tag, str) and tag.startswith(w_prefix) and tag.endswith("Change"):
            return True
    return False


def _is_header_or_footer_member(filename: str) -> bool:
    folded = filename.casefold()
    return folded.startswith(("word/header", "word/footer")) and folded.endswith(".xml")


def _split_runs_by_newline(runs: tuple[TextRun, ...]) -> list[tuple[TextRun, ...]]:
    """Split a paragraph's styled runs on newline characters while preserving run styles."""
    lines: list[list[TextRun]] = [[]]
    for run in runs:
        if "\n" not in run.text:
            if run.text:
                lines[-1].append(run)
            continue
        pieces = run.text.split("\n")
        for idx, piece in enumerate(pieces):
            if idx > 0:
                lines.append([])
            if piece:
                lines[-1].append(
                    TextRun(
                        text=piece,
                        italic=run.italic,
                        bold=run.bold,
                        superscript=run.superscript,
                        small_caps=run.small_caps,
                    )
                )
    return [_merge_runs(line_runs) for line_runs in lines]


def _expand_multiline_reference_paragraph(
    para: DocxParagraph,
    *,
    appendix_tail_out: list[tuple[TextRun, ...]] | None = None,
) -> tuple[list[DocxParagraph], str, int]:
    """Split a References paragraph containing Shift+Enter ``<w:br/>`` separated entries.

    Returns ``(expanded_ref_paragraphs, appendix_stop_label, appendix_lines_skipped)``.
    Continuation lines without a reference date stay attached to the preceding entry.
    When ``appendix_tail_out`` is supplied, every line at or after the appendix boundary
    is appended to it so callers can preserve the appendix tail verbatim.
    """
    if "\n" not in para.text:
        return ([para], "", 0)

    raw_line_runs = _split_runs_by_newline(para.runs)
    non_empty: list[tuple[str, tuple[TextRun, ...]]] = []
    for lr in raw_line_runs:
        line_text = "".join(r.text for r in lr).strip()
        if line_text:
            non_empty.append((line_text, lr))

    if len(non_empty) <= 1:
        return ([para], "", 0)

    dated_lines = sum(1 for line_text, _lr in non_empty if _has_reference_entry_date(line_text))
    has_appendix_line = any(is_appendix_stop_line(line_text) for line_text, _lr in non_empty)
    if dated_lines < 2 and not has_appendix_line:
        return ([para], "", 0)

    grouped: list[list[TextRun]] = []
    appendix_label = ""
    appendix_skipped = 0
    for line_text, lr in non_empty:
        if is_appendix_stop_line(line_text):
            if not appendix_label:
                appendix_label = line_text
            appendix_skipped += 1
            if appendix_tail_out is not None:
                appendix_tail_out.append(lr)
            continue
        if appendix_label:
            appendix_skipped += 1
            if appendix_tail_out is not None:
                appendix_tail_out.append(lr)
            continue
        if not grouped or _has_reference_entry_date(line_text):
            grouped.append(list(lr))
        else:
            grouped[-1].append(TextRun(text=" "))
            grouped[-1].extend(lr)

    expanded: list[DocxParagraph] = []
    for sub_runs in grouped:
        merged = _merge_runs(sub_runs)
        sub_text = "".join(r.text for r in merged).strip()
        if sub_text:
            expanded.append(
                DocxParagraph(
                    index=para.index,
                    text=sub_text,
                    runs=merged,
                    style_name=para.style_name,
                    in_table=para.in_table,
                    is_heading=para.is_heading,
                )
            )
    return (expanded, appendix_label, appendix_skipped)


def _parse_and_validate_xml_members(members: dict[str, bytes]) -> dict[str, Any]:
    parsed_roots: dict[str, Any] = {}
    rels_entries = 0
    for name, data in members.items():
        root = _parse_xml_safe(data)
        if _is_rels_part_name(name):
            rels_entries += _validate_rels_root(
                root,
                remaining_entries=_MAX_DOCX_RELS_ENTRIES - rels_entries,
                refusal_cls=DocxRefusalError,
            )
        parsed_roots[name] = root
    return parsed_roots


def read_docx(path: Path | str) -> DocxDocumentSnapshot:
    """Safely inspect and extract paragraphs, tables, references, and features from a ``.docx`` file."""
    source = Path(path)
    raw = _read_file_bytes_bounded(source)
    members = _validate_and_read_zip_members(raw)

    parsed_roots = _parse_and_validate_xml_members(members)

    style_names = _style_name_map_from_root(parsed_roots.get("word/styles.xml"))
    doc_root = parsed_roots["word/document.xml"]
    body_el = doc_root.find(_W_BODY)
    if body_el is None:
        raise DocxRefusalError(
            "corrupt-docx",
            "This Word document has no readable body section.",
            "Open the file in Word and re-save it as .docx, then try checking again.",
        )

    body_out: list[DocxParagraph] = []
    table_paras: list[DocxParagraph] = []
    ref_out: list[DocxParagraph] = []
    ref_heading = ""
    appendix_stop_label = ""
    appendix_skipped = 0
    table_count = 0
    has_tracked_changes = _has_tracked_changes_in_xml(doc_root)
    text_box_count = 0
    third_party_set: set[str] = set()
    native_fields_total = 0
    mismatches: list[DocxFieldMismatch] = []

    # Also scan word/header*.xml and word/footer*.xml for Track Changes
    for member_name, hf_root in parsed_roots.items():
        if _is_header_or_footer_member(member_name) and _has_tracked_changes_in_xml(hf_root):
            has_tracked_changes = True

    p_idx = 0
    body_table_para_idx = 0
    tbl_cells_seen = 0
    state = "body"  # "body" -> "references" -> "post_references"

    for child in body_el:
        if child.tag == _W_P:
            para, tracked, txbx, native = _extract_paragraph(
                child,
                index=p_idx,
                style_names=style_names,
                in_table=False,
                location_prefix="Paragraph",
                third_party_out=third_party_set,
                mismatches_out=mismatches,
            )
            p_idx += 1
            has_tracked_changes = has_tracked_changes or tracked
            text_box_count += txbx
            native_fields_total += native
            visible = para.text.strip()
            if not visible:
                continue
            if state == "body":
                if is_reference_heading_line(visible):
                    ref_heading = visible
                    state = "references"
                else:
                    body_out.append(para)
            elif state == "references":
                if is_appendix_stop_line(visible, is_heading=para.is_heading):
                    appendix_stop_label = visible
                    state = "post_references"
                    appendix_skipped += 1
                else:
                    expanded_refs, br_app_label, br_app_skipped = (
                        _expand_multiline_reference_paragraph(para)
                    )
                    ref_out.extend(expanded_refs)
                    if br_app_label:
                        appendix_stop_label = br_app_label
                        appendix_skipped += br_app_skipped
                        state = "post_references"
            else:
                appendix_skipped += 1
        elif child.tag == _W_TBL:
            is_post_ref_tbl = state != "body"
            if state == "references":
                state = "post_references"
            table_count += 1
            for tr in child.findall(_W_TR):
                for tc in tr.findall(_W_TC):
                    if tbl_cells_seen >= MAX_TABLE_CELLS:
                        break
                    tbl_cells_seen += 1
                    for p_el in tc.findall(_W_P):
                        para_idx = len(table_paras) if is_post_ref_tbl else body_table_para_idx
                        para, tracked, txbx, native = _extract_paragraph(
                            p_el,
                            index=para_idx,
                            style_names=style_names,
                            in_table=True,
                            location_prefix=f"Table {table_count} cell",
                            third_party_out=third_party_set,
                            mismatches_out=mismatches,
                        )
                        has_tracked_changes = has_tracked_changes or tracked
                        text_box_count += txbx
                        native_fields_total += native
                        if para.text.strip():
                            if is_post_ref_tbl:
                                table_paras.append(
                                    DocxParagraph(
                                        index=para.index,
                                        text=para.text,
                                        runs=para.runs,
                                        style_name=para.style_name,
                                        in_table=True,
                                        is_heading=para.is_heading,
                                        in_post_references=True,
                                    )
                                )
                            else:
                                body_table_para_idx += 1
                                table_paras.append(para)

    footnote_count = _count_nonempty_notes(members.get("word/footnotes.xml"), _W_FOOTNOTE)
    endnote_count = _count_nonempty_notes(members.get("word/endnotes.xml"), _W_ENDNOTE)
    comment_count = _count_nonempty_notes(members.get("word/comments.xml"), _W_COMMENT)

    third_party_sorted = tuple(sorted(third_party_set))
    notes: list[str] = []
    if footnote_count:
        notes.append(f"Footnotes detected ({footnote_count}) — not scanned.")
    if endnote_count:
        notes.append(f"Endnotes detected ({endnote_count}) — not scanned.")
    if comment_count:
        notes.append(f"Word comments detected ({comment_count}) — not scanned.")
    if has_tracked_changes:
        notes.append("Track Changes detected — checked accepted text only.")
    if text_box_count:
        notes.append(f"Text boxes detected ({text_box_count}) — skipped.")
    if third_party_sorted:
        notes.append(f"Citation manager fields detected ({', '.join(third_party_sorted)}).")
    if native_fields_total:
        notes.append(f"Native Word citation fields detected ({native_fields_total}).")
    if appendix_stop_label:
        notes.append(
            f"Stopped References scan at '{appendix_stop_label}' "
            f"({appendix_skipped} post-reference paragraph(s) skipped)."
        )
    notes.append("PDF page/quote checks not verified (no PDFs attached).")

    coverage = CheckCoverage(
        body_paragraphs_scanned=len(body_out),
        tables_scanned=table_count,
        references_scanned=len(ref_out),
        footnotes_scanned=0,
        text_boxes_skipped=text_box_count,
        citation_manager_fields_detected=len(third_party_sorted) + native_fields_total,
        pdf_page_checks_run=False,
        notes=tuple(notes),
    )

    return DocxDocumentSnapshot(
        path=str(source),
        body_paragraphs=tuple(body_out),
        table_paragraphs=tuple(table_paras),
        reference_paragraphs=tuple(ref_out),
        references_heading=ref_heading,
        appendix_paragraphs_skipped=appendix_skipped,
        has_footnotes=footnote_count > 0,
        footnote_count=footnote_count,
        has_endnotes=endnote_count > 0,
        endnote_count=endnote_count,
        has_comments=comment_count > 0,
        comment_count=comment_count,
        has_tracked_changes=has_tracked_changes,
        has_text_boxes=text_box_count > 0,
        text_box_count=text_box_count,
        third_party_citation_fields=third_party_sorted,
        native_word_citation_fields=native_fields_total,
        field_visible_mismatches=tuple(mismatches),
        coverage=coverage,
    )


def write_references_docx(
    entries: Sequence[ReferenceEntry],
    output_path: Path | str,
    *,
    layout: BibliographyLayout,
    style_display_name: str,
    heading: str = "References",
    overwrite: bool = False,
) -> Path:
    """Write a clean standalone ``.docx`` reference list preserving exact styled runs."""
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Inches, Pt, RGBColor

    dest = Path(output_path)
    reject_symlink_chain(dest)
    if dest.exists() and not overwrite:
        raise DocxRefusalError(
            "file-exists",
            f"Refused to overwrite existing file '{dest.name}'.",
            "Choose a new output filename or pass overwrite=True to replace it.",
        )

    doc = Document()
    normal = doc.styles["Normal"]
    normal.font.name = "Arial"
    normal.font.size = Pt(12)
    normal.font.color.rgb = RGBColor(0, 0, 0)

    section = doc.sections[0]
    section.left_margin = Inches(1.0)
    section.right_margin = Inches(1.0)
    section.top_margin = Inches(1.0)
    section.bottom_margin = Inches(1.0)

    align_map = {
        "left": WD_ALIGN_PARAGRAPH.LEFT,
        "center": WD_ALIGN_PARAGRAPH.CENTER,
        "right": WD_ALIGN_PARAGRAPH.RIGHT,
    }
    heading_para = doc.add_paragraph()
    heading_para.alignment = align_map.get(layout.heading_alignment, WD_ALIGN_PARAGRAPH.LEFT)
    heading_para.paragraph_format.line_spacing = layout.line_spacing
    h_run = heading_para.add_run(_strip_control_and_bidi(heading).strip() or "References")
    h_run.bold = layout.heading_bold
    h_run.font.name = "Arial"
    h_run.font.size = Pt(12)
    h_run.font.color.rgb = RGBColor(0, 0, 0)

    for entry in entries:
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.LEFT
        p.paragraph_format.line_spacing = layout.line_spacing
        if layout.hanging_indent_inches > 0:
            p.paragraph_format.left_indent = Inches(layout.hanging_indent_inches)
            p.paragraph_format.first_line_indent = Inches(-layout.hanging_indent_inches)
        p.paragraph_format.space_after = Pt(max(0.0, layout.space_after_pt))
        runs = entry.runs if entry.runs else (TextRun(entry.text),)
        _append_styled_runs_to_paragraph(
            p,
            runs,
            default_font_name="Arial",
            default_font_size_pt=12.0,
            default_rgb=(0, 0, 0),
        )

    doc.core_properties.author = ""
    doc.core_properties.last_modified_by = ""
    doc.core_properties.comments = (
        f"Generated with Camp Cite ({_strip_control_and_bidi(style_display_name)})"
    )

    _drop_stale_styles_with_effects(doc)
    buf = io.BytesIO()
    doc.save(buf)
    _write_bytes_atomic(dest, buf.getvalue(), overwrite=overwrite)
    return dest


_XML_SPACE_ATTR: Final[str] = "{http://www.w3.org/XML/1998/namespace}space"
_STALE_STYLES_WITH_EFFECTS_REL: Final[str] = (
    "http://schemas.microsoft.com/office/2007/relationships/stylesWithEffects"
)
_THIRD_PARTY_FIELD_MARKERS: Final[tuple[str, ...]] = (
    "ZOTERO",
    "CSL_CITATION",
    "EN.CITE",
    "ENDNOTE",
    "MENDELEY",
    "REFWORKS",
)


def _is_third_party_field_instr(instr: str) -> bool:
    upper = instr.upper()
    return any(marker in upper for marker in _THIRD_PARTY_FIELD_MARKERS)


def _flatten_third_party_fields_in_paragraph(p_el: Any) -> None:
    """Replace live third-party citation-manager fields in ``p_el`` with their visible result runs."""
    # 1. Unwrap <w:fldSimple w:instr="..."> when it is a third-party citation field
    for child in list(p_el):
        if getattr(child, "tag", None) == _W_FLD_SIMPLE:
            instr = str(child.get(_W_INSTR_ATTR) or "")
            if _is_third_party_field_instr(instr):
                idx = list(p_el).index(child)
                for sub in list(child):
                    p_el.insert(idx, sub)
                    idx += 1
                p_el.remove(child)

    # 2. Single-pass O(N) stack flatten of complex fields (<w:fldChar begin> ... <w:fldChar end>)
    children = list(p_el)
    stack: list[dict[str, Any]] = []
    remove_indices: set[int] = set()

    for idx, el in enumerate(children):
        if getattr(el, "tag", None) != _W_R:
            continue
        for sub in el:
            stag = getattr(sub, "tag", None)
            if stag == _W_FLD_CHAR:
                kind = str(sub.get(_W_FLD_CHAR_TYPE) or "")
                if kind == "begin":
                    stack.append({"begin_idx": idx, "sep_idx": None, "instr_parts": []})
                elif kind == "separate" and stack and stack[-1]["sep_idx"] is None:
                    stack[-1]["sep_idx"] = idx
                elif kind == "end" and stack:
                    frame = stack.pop()
                    if not stack and _is_third_party_field_instr("".join(frame["instr_parts"])):
                        b_idx = int(frame["begin_idx"])
                        s_idx = frame["sep_idx"]
                        if s_idx is not None:
                            remove_indices.update(range(b_idx, int(s_idx) + 1))
                            remove_indices.add(idx)
                        else:
                            remove_indices.update(range(b_idx, idx + 1))
            elif stag == _W_INSTR_TEXT and stack and stack[-1]["sep_idx"] is None and sub.text:
                stack[-1]["instr_parts"].append(sub.text)

    for r_idx in sorted(remove_indices, reverse=True):
        p_el.remove(children[r_idx])


def _collect_visible_run_segments(p_el: Any) -> list[tuple[int, int, str, Any, Any]]:
    """Return ``(start, end, text, r_el, t_or_ctrl_el)`` matching ``_extract_paragraph`` visible text."""
    segments: list[tuple[int, int, str, Any, Any]] = []
    pos = 0
    field_depth = 0
    in_result = False

    def _walk(node: Any) -> None:
        nonlocal pos, field_depth, in_result
        tag = getattr(node, "tag", None)
        if tag in _SKIP_VISIBLE_TAGS:
            return
        if tag == _W_P and node is not p_el:
            return
        if tag == _W_R:
            for child in node:
                ctag = getattr(child, "tag", None)
                if ctag == _W_FLD_CHAR:
                    kind = str(child.get(_W_FLD_CHAR_TYPE) or "")
                    if kind == "begin":
                        if field_depth == 0:
                            in_result = False
                        field_depth += 1
                    elif kind == "separate" and field_depth == 1:
                        in_result = True
                    elif kind == "end" and field_depth > 0:
                        field_depth -= 1
                        if field_depth == 0:
                            in_result = False
                elif ctag == _W_T and child.text:
                    cleaned = _strip_control_and_bidi(child.text)
                    if cleaned and not (field_depth > 0 and not in_result):
                        end = pos + len(cleaned)
                        segments.append((pos, end, cleaned, node, child))
                        pos = end
                elif ctag == _W_NO_BREAK_HYPHEN:
                    if not (field_depth > 0 and not in_result):
                        end = pos + 1
                        segments.append((pos, end, "-", node, child))
                        pos = end
                elif ctag in {_W_TAB, _W_BR, _W_CR}:
                    piece = "\t" if ctag == _W_TAB else "\n"
                    if not (field_depth > 0 and not in_result):
                        end = pos + len(piece)
                        segments.append((pos, end, piece, node, child))
                        pos = end
            return
        for child in node:
            _walk(child)

    _walk(p_el)
    return segments


def _make_styled_run_element(
    text: str,
    *,
    base_rpr: Any | None,
    italic: bool,
    bold: bool,
    superscript: bool,
    small_caps: bool,
    parent_para: Any,
) -> Any:
    """Create a schema-valid ``<w:r>`` element inheriting font properties from ``base_rpr``."""
    from copy import deepcopy

    from docx.oxml import OxmlElement
    from docx.text.run import Run

    clean_text = _strip_control_and_bidi(text)
    r_el = OxmlElement("w:r")
    if base_rpr is not None:
        r_el.append(deepcopy(base_rpr))
    t_el = OxmlElement("w:t")
    t_el.text = clean_text
    if clean_text and (clean_text[0].isspace() or clean_text[-1].isspace()):
        t_el.set(_XML_SPACE_ATTR, "preserve")
    r_el.append(t_el)

    run_obj = Run(r_el, parent_para)
    run_obj.italic = italic
    if bold:
        run_obj.bold = True
    elif base_rpr is not None and _bool_prop(base_rpr, _W_B):
        run_obj.bold = False
    if superscript:
        run_obj.font.superscript = True
    elif base_rpr is not None and _is_superscript(base_rpr):
        run_obj.font.superscript = False
    if small_caps:
        run_obj.font.small_caps = True
    elif base_rpr is not None and _bool_prop(base_rpr, _W_SMALL_CAPS):
        run_obj.font.small_caps = False
    return r_el


def _clone_run_with_text(orig_r: Any, text: str) -> Any:
    from copy import deepcopy

    from docx.oxml import OxmlElement

    clean_text = _strip_control_and_bidi(text)
    new_r = OxmlElement("w:r")
    orig_rpr = orig_r.find(_W_RPR)
    if orig_rpr is not None:
        new_r.append(deepcopy(orig_rpr))
    t_el = OxmlElement("w:t")
    t_el.text = clean_text
    if clean_text and (clean_text[0].isspace() or clean_text[-1].isspace()):
        t_el.set(_XML_SPACE_ATTR, "preserve")
    new_r.append(t_el)
    return new_r


def _append_styled_runs_to_paragraph(
    para_obj: Any,
    runs: Sequence[TextRun],
    *,
    base_rpr: Any | None = None,
    default_font_name: str | None = None,
    default_font_size_pt: float | None = None,
    default_rgb: tuple[int, int, int] | None = None,
) -> None:
    """Append styled ``TextRun`` elements to ``para_obj`` (shared by write & convert writers)."""
    from docx.shared import Pt, RGBColor

    for tr in runs:
        clean_text = _strip_control_and_bidi(tr.text)
        if not clean_text:
            continue
        if base_rpr is not None:
            r_el = _make_styled_run_element(
                clean_text,
                base_rpr=base_rpr,
                italic=tr.italic,
                bold=tr.bold,
                superscript=tr.superscript,
                small_caps=tr.small_caps,
                parent_para=para_obj,
            )
            para_obj._p.append(r_el)
        else:
            r = para_obj.add_run(clean_text)
            r.italic = tr.italic
            r.bold = tr.bold
            r.font.superscript = tr.superscript
            r.font.small_caps = tr.small_caps
            if default_font_name:
                r.font.name = default_font_name
            if default_font_size_pt is not None:
                r.font.size = Pt(default_font_size_pt)
            if default_rgb is not None:
                r.font.color.rgb = RGBColor(*default_rgb)


def _apply_span_replacements_to_paragraph(
    p_el: Any,
    para_obj: Any,
    replacements: Sequence[DocxSpanReplacement],
    *,
    skipped_out: list[DocxSpanReplacement] | None = None,
) -> int:
    """Apply verified non-overlapping span replacements surgically to ``p_el`` in O(N) time."""
    if not replacements:
        return 0
    segments = _collect_visible_run_segments(p_el)
    if not segments:
        if skipped_out is not None:
            skipped_out.extend(replacements)
        return 0
    full_text = "".join(seg[2] for seg in segments)
    n_text = len(full_text)
    n_segs = len(segments)

    def _record_skip(rep: DocxSpanReplacement) -> None:
        if skipped_out is not None:
            skipped_out.append(rep)

    # Filter to valid, strictly non-overlapping replacements sorted ascending by start
    valid_reps: list[DocxSpanReplacement] = []
    last_end = 0
    for rep in sorted(replacements, key=lambda r: r.start):
        if rep.start < last_end or rep.start < 0 or rep.end > n_text or rep.start >= rep.end:
            _record_skip(rep)
            continue
        if full_text[rep.start : rep.end] != rep.expected_text:
            _record_skip(rep)
            continue
        valid_reps.append(rep)
        last_end = rep.end
    if not valid_reps:
        return 0

    # Pre-index each <w:r> element's full text span in O(S)
    run_spans: dict[int, tuple[int, int, Any]] = {}
    for seg_start, seg_end, _seg_text, r_el, _t_el in segments:
        rid = id(r_el)
        prev = run_spans.get(rid)
        if prev is None:
            run_spans[rid] = (seg_start, seg_end, r_el)
        else:
            run_spans[rid] = (prev[0], seg_end, r_el)

    _simple_run_tags = frozenset({_W_RPR, _W_T, _W_LAST_RENDERED_PAGE_BREAK, _W_NO_BREAK_HYPHEN})

    def _run_is_simple(r_el: Any) -> bool:
        return all(getattr(child, "tag", None) in _simple_run_tags for child in r_el)

    # Single advancing cursor over segments to resolve each replacement's touched runs in O(S + M)
    resolved: list[tuple[DocxSpanReplacement, list[Any], Any]] = []
    seg_cursor = 0
    for rep in valid_reps:
        while seg_cursor < n_segs and segments[seg_cursor][1] <= rep.start:
            seg_cursor += 1
        scan = seg_cursor
        overlapping: list[tuple[int, int, str, Any, Any]] = []
        while scan < n_segs and segments[scan][0] < rep.end:
            overlapping.append(segments[scan])
            scan += 1
        if not overlapping:
            _record_skip(rep)
            continue
        first_seg = overlapping[0]
        parent = first_seg[3].getparent()
        if parent is None or any(seg[3].getparent() is not parent for seg in overlapping):
            _record_skip(rep)
            continue
        if any(
            getattr(seg[4], "tag", None) not in {_W_T, _W_NO_BREAK_HYPHEN} for seg in overlapping
        ):
            _record_skip(rep)
            continue
        touched_runs: list[Any] = []
        for seg in overlapping:
            if not touched_runs or touched_runs[-1] is not seg[3]:
                touched_runs.append(seg[3])
        if not all(_run_is_simple(r_el) for r_el in touched_runs):
            _record_skip(rep)
            continue
        resolved.append((rep, touched_runs, parent))
        # Keep seg_cursor at the last overlapping segment so a next replacement in the same run sees it
        seg_cursor = max(seg_cursor, scan - 1)

    if not resolved:
        return 0

    # Merge adjacent replacements that share a boundary <w:r> into contiguous run-groups
    groups: list[tuple[list[Any], list[tuple[DocxSpanReplacement, Any]], Any]] = []
    for rep, touched_runs, parent in resolved:
        base_rpr = touched_runs[0].find(_W_RPR)
        if groups and groups[-1][2] is parent and groups[-1][0][-1] is touched_runs[0]:
            grp_runs, grp_reps, _grp_parent = groups[-1]
            for r_el in touched_runs[1:]:
                grp_runs.append(r_el)
            grp_reps.append((rep, base_rpr))
        else:
            groups.append((list(touched_runs), [(rep, base_rpr)], parent))

    from docx.oxml import OxmlElement

    applied = 0
    for grp_runs, grp_reps, parent in groups:
        first_r = grp_runs[0]
        last_r = grp_runs[-1]
        grp_start = run_spans[id(first_r)][0]
        grp_end = run_spans[id(last_r)][1]
        grp_text = full_text[grp_start:grp_end]
        had_page_break_hint = any(
            r_el.find(_W_LAST_RENDERED_PAGE_BREAK) is not None for r_el in grp_runs
        )

        new_nodes: list[Any] = []
        rel_cursor = 0
        # Walk replacement slices left-to-right across grp_text; O(group_len)
        run_cursor_idx = 0
        for rep, base_rpr in grp_reps:
            rep_rel_start = rep.start - grp_start
            rep_rel_end = rep.end - grp_start
            if rep_rel_start > rel_cursor:
                # Preserve untouched text between previous replacement and this one using its owning run
                slice_abs_start = grp_start + rel_cursor
                while (
                    run_cursor_idx + 1 < len(grp_runs)
                    and run_spans[id(grp_runs[run_cursor_idx])][1] <= slice_abs_start
                ):
                    run_cursor_idx += 1
                new_nodes.append(
                    _clone_run_with_text(
                        grp_runs[run_cursor_idx], grp_text[rel_cursor:rep_rel_start]
                    )
                )
            for tr in rep.replacement_runs:
                if not tr.text:
                    continue
                new_nodes.append(
                    _make_styled_run_element(
                        tr.text,
                        base_rpr=base_rpr,
                        italic=tr.italic,
                        bold=tr.bold,
                        superscript=tr.superscript,
                        small_caps=tr.small_caps,
                        parent_para=para_obj,
                    )
                )
            rel_cursor = rep_rel_end
            applied += 1

        if rel_cursor < len(grp_text):
            new_nodes.append(_clone_run_with_text(last_r, grp_text[rel_cursor:]))

        if had_page_break_hint and new_nodes:
            first_new = new_nodes[0]
            insert_pos = 1 if first_new.find(_W_RPR) is not None else 0
            first_new.insert(insert_pos, OxmlElement("w:lastRenderedPageBreak"))

        # O(1) linked-list sibling insertions via addprevious + O(1) removals
        for node in new_nodes:
            first_r.addprevious(node)
        for old_r in grp_runs:
            parent.remove(old_r)

    return applied


def _drop_stale_styles_with_effects(document: Any) -> None:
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


def _extract_template_rpr(para_els: Sequence[Any]) -> Any | None:
    """Find a representative non-italic ``<w:rPr>`` element from existing paragraphs."""
    fallback: Any | None = None
    for p_el in para_els:
        for r_el in p_el.findall(_W_R):
            rpr = r_el.find(_W_RPR)
            if rpr is None:
                continue
            if fallback is None:
                fallback = rpr
            if not _bool_prop(rpr, _W_I):
                return rpr
    return fallback


def _write_bytes_atomic(dest: Path, payload: bytes, *, overwrite: bool) -> None:
    _write_bytes_atomic_impl(dest, payload, overwrite=overwrite, refusal_cls=DocxRefusalError)


def _is_removable_blank_spacer(p_el: Any) -> bool:
    """True only when a blank paragraph contains strictly allowlisted inert elements.

    Rejects any paragraph containing breaks (``<w:br/>``), bookmarks, comments,
    fields, drawings, section breaks, math, or any non-inert OOXML element.
    """
    if getattr(p_el, "tag", None) != _W_P:
        return False
    w_prefix = f"{{{_W_NS}}}"
    for child in p_el:
        ctag = getattr(child, "tag", None)
        if ctag == _W_PPR:
            for sub in child.iter():
                stag = getattr(sub, "tag", None)
                if (
                    stag == _W_SECT_PR
                    or stag in _TRACKED_CHANGE_TAGS
                    or (
                        isinstance(stag, str)
                        and stag.startswith(w_prefix)
                        and stag.endswith("Change")
                    )
                ):
                    return False
            continue
        if ctag == _W_PROOF_ERR:
            if len(child) != 0:
                return False
            continue
        if ctag == _W_R:
            for r_child in child:
                rtag = getattr(r_child, "tag", None)
                if rtag == _W_RPR:
                    for sub in r_child.iter():
                        stag = getattr(sub, "tag", None)
                        if stag in _TRACKED_CHANGE_TAGS or (
                            isinstance(stag, str)
                            and stag.startswith(w_prefix)
                            and stag.endswith("Change")
                        ):
                            return False
                    continue
                if rtag == _W_T:
                    if len(r_child) != 0 or (r_child.text or "").strip():
                        return False
                    continue
                if rtag == _W_LAST_RENDERED_PAGE_BREAK:
                    if len(r_child) != 0:
                        return False
                    continue
                return False
            continue
        return False
    return True


def convert_docx_copy(
    input_path: Path | str,
    output_path: Path | str,
    *,
    body_replacements: Mapping[int, Sequence[DocxSpanReplacement]] = MappingProxyType({}),
    table_replacements: Mapping[int, Sequence[DocxSpanReplacement]] = MappingProxyType({}),
    converted_references: Sequence[DocxConvertedReference] = (),
    target_layout: BibliographyLayout,
    target_heading: str = "References",
    flatten_fields: bool = False,
    overwrite: bool = False,
    skipped_out: list[tuple[str, DocxSpanReplacement]] | None = None,
) -> Path:
    """Surgically convert citations and References on a clean copy of ``input_path``.

    Leaves the original file 100% byte-for-byte untouched, preserves document styles,
    margins, fonts, headers/footers, tables, images, and any unstyled Appendix section
    after References, and writes atomically via temp file + ``os.replace`` / ``os.link``.
    """
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.opc.exceptions import PackageNotFoundError
    from docx.shared import Inches, Pt
    from docx.text.paragraph import Paragraph
    from lxml import etree

    src = Path(input_path)
    dest = Path(output_path)
    reject_symlink_chain(src)
    reject_symlink_chain(dest)
    if src.resolve() == dest.resolve():
        raise DocxRefusalError(
            "same-file-overwrite",
            "Refused to overwrite the original Word file in place.",
            "Choose a different output filename for the converted copy.",
        )
    if dest.exists() and not overwrite:
        raise DocxRefusalError(
            "file-exists",
            f"Refused to overwrite existing file '{dest.name}'.",
            "Choose a new output filename or pass overwrite=True to replace it.",
        )

    raw_bytes = _read_file_bytes_bounded(src)
    members = _validate_and_read_zip_members(raw_bytes)
    _parse_and_validate_xml_members(members)

    style_names = _style_name_map(members.get("word/styles.xml"))
    try:
        doc = Document(io.BytesIO(raw_bytes))
    except (
        KeyError,
        ValueError,
        zipfile.BadZipFile,
        PackageNotFoundError,
        etree.LxmlError,
        OSError,
    ) as exc:
        raise DocxRefusalError(
            "corrupt-docx",
            "This Word archive is damaged or contains unsupported package relationships and cannot be converted safely.",
            "Open the file in Word and re-save a clean .docx copy, then try converting again.",
        ) from exc
    body_el = doc.element.body

    align_map = {
        "left": WD_ALIGN_PARAGRAPH.LEFT,
        "center": WD_ALIGN_PARAGRAPH.CENTER,
        "right": WD_ALIGN_PARAGRAPH.RIGHT,
    }

    p_idx = 0
    table_para_idx = 0
    tbl_cells_seen = 0
    state = "body"  # "body" -> "references" -> "post_references"
    ref_heading_el: Any | None = None
    ref_para_els: list[Any] = []
    ref_blank_spacer_els: list[Any] = []
    preserved_br_appendix_runs: list[tuple[TextRun, ...]] = []
    preserved_br_appendix_rpr: Any | None = None
    first_post_ref_el: Any | None = None
    body_p_els: list[Any] = []
    visited_body_indices: set[int] = set()
    visited_table_indices: set[int] = set()
    dummy_tp: set[str] = set()
    dummy_mm: list[DocxFieldMismatch] = []

    for child in list(body_el):
        if child.tag == _W_P:
            current_p_idx = p_idx
            p_idx += 1
            para_snap, _tr, _tb, _nf = _extract_paragraph(
                child,
                index=current_p_idx,
                style_names=style_names,
                in_table=False,
                location_prefix="Paragraph",
                third_party_out=dummy_tp,
                mismatches_out=dummy_mm,
            )
            visible = para_snap.text.strip()
            if not visible:
                if state == "references" and _is_removable_blank_spacer(child):
                    ref_blank_spacer_els.append(child)
                continue

            if state == "body":
                if is_reference_heading_line(visible):
                    ref_heading_el = child
                    state = "references"
                else:
                    body_p_els.append(child)
                    visited_body_indices.add(current_p_idx)
                    if flatten_fields:
                        _flatten_third_party_fields_in_paragraph(child)
                    reps = body_replacements.get(current_p_idx)
                    if reps:
                        para_skipped: list[DocxSpanReplacement] = []
                        _apply_span_replacements_to_paragraph(
                            child,
                            Paragraph(child, doc),
                            reps,
                            skipped_out=para_skipped,
                        )
                        if skipped_out is not None and para_skipped:
                            loc = f"Body paragraph {current_p_idx + 1}"
                            skipped_out.extend((loc, r) for r in para_skipped)
            elif state == "references":
                if is_appendix_stop_line(visible, is_heading=para_snap.is_heading):
                    first_post_ref_el = child
                    state = "post_references"
                else:
                    br_appendix_tail: list[tuple[TextRun, ...]] = []
                    expanded_refs, br_app_label, _br_app_skipped = (
                        _expand_multiline_reference_paragraph(
                            para_snap,
                            appendix_tail_out=br_appendix_tail,
                        )
                    )
                    if br_app_label:
                        state = "post_references"
                        if not expanded_refs:
                            first_post_ref_el = child
                        else:
                            ref_para_els.append(child)
                            preserved_br_appendix_runs.extend(br_appendix_tail)
                            preserved_br_appendix_rpr = _extract_template_rpr([child])
                    else:
                        ref_para_els.append(child)
            else:
                # Post-references (Appendix, etc.) — NEVER touch!
                continue

        elif child.tag == _W_TBL:
            if state == "references" and first_post_ref_el is None:
                first_post_ref_el = child
                state = "post_references"
            if state != "body":
                # Post-references / Appendix tables — NEVER touch or flatten!
                continue
            for tr in child.findall(_W_TR):
                for tc in tr.findall(_W_TC):
                    if tbl_cells_seen >= MAX_TABLE_CELLS:
                        break
                    tbl_cells_seen += 1
                    for p_el in tc.findall(_W_P):
                        para_snap, _tr, _tb, _nf = _extract_paragraph(
                            p_el,
                            index=table_para_idx,
                            style_names=style_names,
                            in_table=True,
                            location_prefix="Table cell",
                            third_party_out=dummy_tp,
                            mismatches_out=dummy_mm,
                        )
                        if not para_snap.text.strip():
                            continue
                        cur_t_idx = table_para_idx
                        table_para_idx += 1
                        visited_table_indices.add(cur_t_idx)
                        if flatten_fields:
                            _flatten_third_party_fields_in_paragraph(p_el)
                        reps = table_replacements.get(cur_t_idx)
                        if reps:
                            tbl_skipped: list[DocxSpanReplacement] = []
                            _apply_span_replacements_to_paragraph(
                                p_el,
                                Paragraph(p_el, doc),
                                reps,
                                skipped_out=tbl_skipped,
                            )
                            if skipped_out is not None and tbl_skipped:
                                loc = f"Table cell {cur_t_idx + 1}"
                                skipped_out.extend((loc, r) for r in tbl_skipped)

    if skipped_out is not None:
        for b_idx, reps in body_replacements.items():
            if b_idx not in visited_body_indices:
                loc = f"Body paragraph {b_idx + 1}"
                skipped_out.extend((loc, r) for r in reps)
        for t_idx, reps in table_replacements.items():
            if t_idx not in visited_table_indices:
                loc = f"Table cell {t_idx + 1}"
                skipped_out.extend((loc, r) for r in reps)

    # Update References section entries in target order while keeping Appendix untouched
    if converted_references and (ref_heading_el is not None or ref_para_els):
        template_rpr = _extract_template_rpr(ref_para_els)
        if template_rpr is None:
            template_rpr = _extract_template_rpr(body_p_els)

        if ref_heading_el is not None:
            heading_p = Paragraph(ref_heading_el, doc)
            heading_p.alignment = align_map.get(
                target_layout.heading_alignment, WD_ALIGN_PARAGRAPH.LEFT
            )
            heading_p.paragraph_format.line_spacing = target_layout.line_spacing
            heading_p.paragraph_format.page_break_before = bool(target_layout.page_break_before)
            for run in heading_p.runs:
                run.bold = target_layout.heading_bold
        else:
            # Create heading if references existed without a heading element
            h_p = doc.add_paragraph()
            h_p.alignment = align_map.get(target_layout.heading_alignment, WD_ALIGN_PARAGRAPH.LEFT)
            h_p.paragraph_format.line_spacing = target_layout.line_spacing
            h_p.paragraph_format.page_break_before = bool(target_layout.page_break_before)
            h_r = h_p.add_run(_strip_control_and_bidi(target_heading).strip() or "References")
            h_r.bold = target_layout.heading_bold
            ref_para_els[0].addprevious(h_p._p)
            ref_heading_el = h_p._p

        anchor_el: Any | None = ref_para_els[0] if ref_para_els else first_post_ref_el

        for entry in converted_references:
            new_p = doc.add_paragraph()
            new_p.alignment = WD_ALIGN_PARAGRAPH.LEFT
            new_p.paragraph_format.line_spacing = target_layout.line_spacing
            if target_layout.hanging_indent_inches > 0:
                new_p.paragraph_format.left_indent = Inches(target_layout.hanging_indent_inches)
                new_p.paragraph_format.first_line_indent = Inches(
                    -target_layout.hanging_indent_inches
                )
            new_p.paragraph_format.space_after = Pt(max(0.0, target_layout.space_after_pt))
            runs = entry.runs if entry.runs else (TextRun(entry.text),)
            _append_styled_runs_to_paragraph(new_p, runs, base_rpr=template_rpr)

            if anchor_el is not None:
                anchor_el.addprevious(new_p._p)
            else:
                ref_heading_el.addnext(new_p._p)
                ref_heading_el = new_p._p

        for app_runs in preserved_br_appendix_runs:
            app_p = doc.add_paragraph()
            _append_styled_runs_to_paragraph(
                app_p,
                app_runs,
                base_rpr=(
                    preserved_br_appendix_rpr
                    if preserved_br_appendix_rpr is not None
                    else template_rpr
                ),
            )
            if anchor_el is not None:
                anchor_el.addprevious(app_p._p)
            else:
                ref_heading_el.addnext(app_p._p)
                ref_heading_el = app_p._p

        for old_ref_el in (*ref_para_els, *ref_blank_spacer_els):
            parent = old_ref_el.getparent()
            if parent is not None:
                parent.remove(old_ref_el)

    _drop_stale_styles_with_effects(doc)
    buf = io.BytesIO()
    try:
        doc.save(buf)
    except (
        KeyError,
        ValueError,
        zipfile.BadZipFile,
        PackageNotFoundError,
        etree.LxmlError,
        OSError,
    ) as exc:
        raise DocxRefusalError(
            "corrupt-docx",
            "This Word archive could not be re-saved cleanly after conversion.",
            "Open the file in Word and re-save a clean .docx copy, then try converting again.",
        ) from exc
    _write_bytes_atomic(dest, buf.getvalue(), overwrite=overwrite)
    return dest
