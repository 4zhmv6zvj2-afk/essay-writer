"""Native Microsoft Word Track Changes (w:ins / w:del) comparison document builder.

Builds a clean, valid OOXML ``.docx`` comparing two essay versions' sections and
paragraphs word-by-word using native Word revision markup (``w:ins``, ``w:del``,
``w:delText``, ``w:id``, ``w:author``, ``w:date``, ``xml:space="preserve"``).
"""

from __future__ import annotations

import difflib
import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from essay_writer.word.docx_primitives import (
    font,
    new_docx,
    save_docx,
    strip_control_and_bidi,
    style_document,
)

MAX_SECTIONS: Final[int] = 200
MAX_PARAGRAPHS_PER_SECTION: Final[int] = 500
MAX_TOTAL_PARAGRAPHS: Final[int] = 2_000
MAX_PARAGRAPH_CHARS: Final[int] = 50_000
MAX_WORD_DIFF_TOKENS: Final[int] = 2_000
MAX_WORD_DIFF_PRODUCT: Final[int] = 2_000_000
MAX_AUTHOR_CHARS: Final[int] = 120
DEFAULT_TRACK_AUTHOR: Final[str] = "Essay Writer"

_XML_SPACE: Final[str] = "{http://www.w3.org/XML/1998/namespace}space"
_TOKEN_RE: Final[re.Pattern[str]] = re.compile(r"\w+(?:[-'\u2019]\w+)*|[^\w\s]|\s+")
_WORD_CHAR_RE: Final[re.Pattern[str]] = re.compile(r"\w")
_DEL_BREAK_RE: Final[re.Pattern[str]] = re.compile(r"(\n|\t)")
_OS_ROOT_SYMLINKS: Final[frozenset[str]] = frozenset({"var", "tmp", "etc"})


@dataclass(frozen=True)
class TrackChangesSection:
    """One logical essay section (heading + ordered body paragraphs) for diffing."""

    heading: str
    paragraphs: tuple[str, ...]


@dataclass(frozen=True)
class TrackChangesStats:
    """Summary metrics and output location for a generated Track Changes Word file."""

    output_path: Path
    sha256: str
    insertions: int
    deletions: int
    unchanged_words: int
    changed_paragraphs: int
    sections_compared: int


def _utc_now_ooxml() -> str:
    return datetime.now(UTC).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def _clean_text(raw: str, *, max_chars: int = MAX_PARAGRAPH_CHARS) -> str:
    cleaned = strip_control_and_bidi(raw).replace("\r\n", "\n").replace("\r", "\n")
    if len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars]
    return cleaned


def _clean_author(author: str) -> str:
    cleaned = " ".join(strip_control_and_bidi(author).split()).strip()
    if not cleaned:
        return DEFAULT_TRACK_AUTHOR
    return cleaned[:MAX_AUTHOR_CHARS]


def _clean_date(date_utc: str | None) -> str:
    if not isinstance(date_utc, str) or not date_utc.strip():
        return _utc_now_ooxml()
    cleaned = strip_control_and_bidi(date_utc).strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:Z|[+-]\d{2}:\d{2})", cleaned):
        return cleaned
    return _utc_now_ooxml()


def _refuse_symlink_destination(path: Path) -> None:
    target = Path(path)
    if target.is_symlink():
        raise OSError(f"Track Changes target cannot be a symlink: {target.name}")
    cur = target.parent
    while True:
        is_os_root_link = cur.parent == cur.parent.parent and cur.name in _OS_ROOT_SYMLINKS
        if cur.is_symlink() and not is_os_root_link:
            raise OSError(f"Track Changes destination cannot live under a symlink: {cur.name}")
        if cur.parent == cur:
            break
        cur = cur.parent


def _norm_key(text: str) -> str:
    return " ".join(_clean_text(text).split()).casefold()


def _count_words(tokens: Sequence[str]) -> int:
    return sum(1 for tok in tokens if _WORD_CHAR_RE.search(tok))


def _diff_word_ops(old_text: str, new_text: str) -> tuple[list[tuple[str, str]], int, int, int]:
    """Return ``(ops, inserted_words, deleted_words, unchanged_words)`` safely bounded."""
    old_clean = _clean_text(old_text)
    new_clean = _clean_text(new_text)
    if old_clean == new_clean:
        if not new_clean:
            return [], 0, 0, 0
        unchanged = _count_words(_TOKEN_RE.findall(new_clean))
        return [("equal", new_clean)], 0, 0, unchanged

    old_tokens = _TOKEN_RE.findall(old_clean)
    new_tokens = _TOKEN_RE.findall(new_clean)
    if not old_tokens:
        return [("insert", new_clean)], _count_words(new_tokens), 0, 0
    if not new_tokens:
        return [("delete", old_clean)], 0, _count_words(old_tokens), 0

    # Guard against quadratic blow-up on pathological paragraphs via O(N) prefix/suffix diff.
    if (
        len(old_tokens) > MAX_WORD_DIFF_TOKENS
        or len(new_tokens) > MAX_WORD_DIFF_TOKENS
        or len(old_tokens) * len(new_tokens) > MAX_WORD_DIFF_PRODUCT
    ):
        min_len = min(len(old_tokens), len(new_tokens))
        prefix_len = 0
        while prefix_len < min_len and old_tokens[prefix_len] == new_tokens[prefix_len]:
            prefix_len += 1
        old_rem = len(old_tokens) - prefix_len
        new_rem = len(new_tokens) - prefix_len
        max_suffix = min(old_rem, new_rem)
        suffix_len = 0
        while (
            suffix_len < max_suffix
            and old_tokens[len(old_tokens) - 1 - suffix_len]
            == new_tokens[len(new_tokens) - 1 - suffix_len]
        ):
            suffix_len += 1

        ops: list[tuple[str, str]] = []
        unchanged = 0
        deleted = 0
        inserted = 0
        if prefix_len:
            pref = old_tokens[:prefix_len]
            ops.append(("equal", "".join(pref)))
            unchanged += _count_words(pref)
        old_mid = old_tokens[prefix_len : len(old_tokens) - suffix_len]
        new_mid = new_tokens[prefix_len : len(new_tokens) - suffix_len]
        if old_mid:
            ops.append(("delete", "".join(old_mid)))
            deleted += _count_words(old_mid)
        if new_mid:
            ops.append(("insert", "".join(new_mid)))
            inserted += _count_words(new_mid)
        if suffix_len:
            suff = old_tokens[len(old_tokens) - suffix_len :]
            ops.append(("equal", "".join(suff)))
            unchanged += _count_words(suff)
        return ops, inserted, deleted, unchanged

    matcher = difflib.SequenceMatcher(None, old_tokens, new_tokens, autojunk=False)
    raw_ops: list[tuple[str, str]] = []
    inserted = 0
    deleted = 0
    unchanged = 0
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            slice_old = old_tokens[i1:i2]
            if slice_old:
                raw_ops.append(("equal", "".join(slice_old)))
                unchanged += _count_words(slice_old)
        elif tag == "delete":
            slice_old = old_tokens[i1:i2]
            if slice_old:
                raw_ops.append(("delete", "".join(slice_old)))
                deleted += _count_words(slice_old)
        elif tag == "insert":
            slice_new = new_tokens[j1:j2]
            if slice_new:
                raw_ops.append(("insert", "".join(slice_new)))
                inserted += _count_words(slice_new)
        elif tag == "replace":
            slice_old = old_tokens[i1:i2]
            slice_new = new_tokens[j1:j2]
            if slice_old:
                raw_ops.append(("delete", "".join(slice_old)))
                deleted += _count_words(slice_old)
            if slice_new:
                raw_ops.append(("insert", "".join(slice_new)))
                inserted += _count_words(slice_new)
    return _coalesce_whitespace_bridges(raw_ops), inserted, deleted, unchanged


def _coalesce_whitespace_bridges(ops: Sequence[tuple[str, str]]) -> list[tuple[str, str]]:
    """Merge adjacent edits separated only by whitespace so Word shows clean phrase redlines."""
    merged: list[tuple[str, str]] = []
    pending_del: list[str] = []
    pending_ins: list[str] = []

    def _flush() -> None:
        if pending_del:
            merged.append(("delete", "".join(pending_del)))
            pending_del.clear()
        if pending_ins:
            merged.append(("insert", "".join(pending_ins)))
            pending_ins.clear()

    n = len(ops)
    for idx, (tag, text) in enumerate(ops):
        if tag == "delete":
            pending_del.append(text)
        elif tag == "insert":
            pending_ins.append(text)
        elif tag == "equal":
            has_pending = bool(pending_del or pending_ins)
            has_next_edit = idx + 1 < n and ops[idx + 1][0] != "equal"
            if has_pending and has_next_edit and not text.strip():
                pending_del.append(text)
                pending_ins.append(text)
            else:
                _flush()
                merged.append(("equal", text))
    _flush()
    return merged


class _RevisionEmitter:
    """Append native OOXML equal, ``w:ins``, and ``w:del`` runs into python-docx paragraphs."""

    def __init__(self, *, author: str, date_utc: str) -> None:
        self._author = _clean_author(author)
        self._date = _clean_date(date_utc)
        self._next_id = 1

    def _allocate_id(self) -> str:
        rev_id = str(self._next_id)
        self._next_id += 1
        return rev_id

    def append_ops(
        self,
        para: Any,
        ops: Sequence[tuple[str, str]],
        *,
        size: int = 12,
        bold: bool = False,
    ) -> None:
        for op, text in ops:
            if not text:
                continue
            if op == "equal":
                run = para.add_run(text)
                font(run, size, bold=bold)
                for t_el in run._r.findall(qn("w:t")):
                    t_el.set(_XML_SPACE, "preserve")
            elif op == "insert":
                ins_el = OxmlElement("w:ins")
                ins_el.set(qn("w:id"), self._allocate_id())
                ins_el.set(qn("w:author"), self._author)
                ins_el.set(qn("w:date"), self._date)
                para._p.append(ins_el)
                run = para.add_run(text)
                font(run, size, bold=bold)
                for t_el in run._r.findall(qn("w:t")):
                    t_el.set(_XML_SPACE, "preserve")
                ins_el.append(run._r)
            elif op == "delete":
                del_el = OxmlElement("w:del")
                del_el.set(qn("w:id"), self._allocate_id())
                del_el.set(qn("w:author"), self._author)
                del_el.set(qn("w:date"), self._date)
                para._p.append(del_el)
                run = para.add_run()
                font(run, size, bold=bold)
                for piece in _DEL_BREAK_RE.split(text):
                    if not piece:
                        continue
                    if piece == "\n":
                        run._r.append(OxmlElement("w:br"))
                    elif piece == "\t":
                        run._r.append(OxmlElement("w:tab"))
                    else:
                        del_text = OxmlElement("w:delText")
                        del_text.set(_XML_SPACE, "preserve")
                        del_text.text = piece
                        run._r.append(del_text)
                del_el.append(run._r)


def _add_body_paragraph(document: Any) -> Any:
    para = document.add_paragraph()
    para.alignment = WD_ALIGN_PARAGRAPH.LEFT
    para.paragraph_format.line_spacing = 1.5
    return para


def _add_heading_paragraph(document: Any, *, level: int = 2) -> Any:
    heading = document.add_heading("", level=level)
    heading.alignment = WD_ALIGN_PARAGRAPH.LEFT
    heading.paragraph_format.line_spacing = 1.5
    return heading


def _sanitize_sections(sections: Sequence[TrackChangesSection]) -> list[TrackChangesSection]:
    sanitized: list[TrackChangesSection] = []
    total_paras = 0
    for sec in sections[:MAX_SECTIONS]:
        clean_heading = _clean_text(sec.heading, max_chars=500).strip()
        clean_paras: list[str] = []
        for raw_p in sec.paragraphs[:MAX_PARAGRAPHS_PER_SECTION]:
            if total_paras >= MAX_TOTAL_PARAGRAPHS:
                break
            cleaned_p = _clean_text(raw_p).strip()
            if cleaned_p:
                clean_paras.append(cleaned_p)
                total_paras += 1
        if clean_heading or clean_paras:
            sanitized.append(
                TrackChangesSection(heading=clean_heading, paragraphs=tuple(clean_paras))
            )
    return sanitized


def write_track_changes_docx(
    output_path: Path,
    *,
    module: str,
    from_version: int,
    to_version: int,
    from_sections: Sequence[TrackChangesSection],
    to_sections: Sequence[TrackChangesSection],
    title: str | None = None,
    author: str = DEFAULT_TRACK_AUTHOR,
    date_utc: str | None = None,
) -> TrackChangesStats:
    """Build and atomically save a Word ``.docx`` with native Track Changes between two versions."""
    destination = Path(output_path)
    _refuse_symlink_destination(destination)

    clean_module = " ".join(strip_control_and_bidi(module).split()).strip() or "Essay"
    clean_title = " ".join(strip_control_and_bidi(title or "").split()).strip()
    old_secs = _sanitize_sections(from_sections)
    new_secs = _sanitize_sections(to_sections)

    document = new_docx()
    style_document(document)
    banner_heading = f"Track Changes: Version {from_version} -> Version {to_version}"
    document.core_properties.title = strip_control_and_bidi(f"{clean_module} {banner_heading}")[
        :255
    ]

    emitter = _RevisionEmitter(author=author, date_utc=date_utc or _utc_now_ooxml())

    # Title/header banner
    h1 = _add_heading_paragraph(document, level=1)
    h1_run = h1.add_run(f"{clean_module} — {banner_heading}")
    font(h1_run, 16, bold=True)

    if clean_title:
        sub_p = _add_body_paragraph(document)
        sub_run = sub_p.add_run(f"Document: {clean_title}")
        font(sub_run, 12, bold=True)

    # Reserve summary paragraph right below banner; fill counts after diffing.
    summary_para = _add_body_paragraph(document)
    note_para = _add_body_paragraph(document)
    note_run = note_para.add_run(
        "Review note: Open in Microsoft Word with All Markup enabled to inspect insertions and "
        f"deletions. Submit your clean {clean_module}-final.docx file, not this comparison file."
    )
    font(note_run, 11, italic=True)

    total_ins = 0
    total_del = 0
    total_unchanged = 0
    changed_paragraphs = 0
    sections_compared = 0

    def _emit_heading_diff(old_h: str, new_h: str) -> None:
        nonlocal total_ins, total_del, total_unchanged, changed_paragraphs
        if not old_h and not new_h:
            return
        ops, ins_w, del_w, eq_w = _diff_word_ops(old_h, new_h)
        if not ops:
            return
        total_ins += ins_w
        total_del += del_w
        total_unchanged += eq_w
        if ins_w or del_w:
            changed_paragraphs += 1
        h_para = _add_heading_paragraph(document, level=2)
        emitter.append_ops(h_para, ops, size=14, bold=True)

    def _emit_paragraph_diff(old_p: str, new_p: str) -> None:
        nonlocal total_ins, total_del, total_unchanged, changed_paragraphs
        ops, ins_w, del_w, eq_w = _diff_word_ops(old_p, new_p)
        if not ops:
            return
        total_ins += ins_w
        total_del += del_w
        total_unchanged += eq_w
        if ins_w or del_w:
            changed_paragraphs += 1
        p_el = _add_body_paragraph(document)
        emitter.append_ops(p_el, ops, size=12, bold=False)

    def _emit_matched_section(old_sec: TrackChangesSection, new_sec: TrackChangesSection) -> None:
        nonlocal sections_compared
        sections_compared += 1
        _emit_heading_diff(old_sec.heading, new_sec.heading)
        old_keys = [_norm_key(p) for p in old_sec.paragraphs]
        new_keys = [_norm_key(p) for p in new_sec.paragraphs]
        p_matcher = difflib.SequenceMatcher(None, old_keys, new_keys, autojunk=False)
        for p_tag, pi1, pi2, pj1, pj2 in p_matcher.get_opcodes():
            if p_tag == "equal":
                for old_p, new_p in zip(
                    old_sec.paragraphs[pi1:pi2], new_sec.paragraphs[pj1:pj2], strict=True
                ):
                    _emit_paragraph_diff(old_p, new_p)
            elif p_tag == "delete":
                for old_p in old_sec.paragraphs[pi1:pi2]:
                    _emit_paragraph_diff(old_p, "")
            elif p_tag == "insert":
                for new_p in new_sec.paragraphs[pj1:pj2]:
                    _emit_paragraph_diff("", new_p)
            elif p_tag == "replace":
                old_slice = old_sec.paragraphs[pi1:pi2]
                new_slice = new_sec.paragraphs[pj1:pj2]
                paired = min(len(old_slice), len(new_slice))
                for idx in range(paired):
                    _emit_paragraph_diff(old_slice[idx], new_slice[idx])
                for old_p in old_slice[paired:]:
                    _emit_paragraph_diff(old_p, "")
                for new_p in new_slice[paired:]:
                    _emit_paragraph_diff("", new_p)

    old_sec_keys = [_norm_key(sec.heading) for sec in old_secs]
    new_sec_keys = [_norm_key(sec.heading) for sec in new_secs]
    sec_matcher = difflib.SequenceMatcher(None, old_sec_keys, new_sec_keys, autojunk=False)
    for tag, i1, i2, j1, j2 in sec_matcher.get_opcodes():
        if tag == "equal":
            for old_sec, new_sec in zip(old_secs[i1:i2], new_secs[j1:j2], strict=True):
                _emit_matched_section(old_sec, new_sec)
        elif tag == "delete":
            for old_sec in old_secs[i1:i2]:
                sections_compared += 1
                _emit_heading_diff(old_sec.heading, "")
                for old_p in old_sec.paragraphs:
                    _emit_paragraph_diff(old_p, "")
        elif tag == "insert":
            for new_sec in new_secs[j1:j2]:
                sections_compared += 1
                _emit_heading_diff("", new_sec.heading)
                for new_p in new_sec.paragraphs:
                    _emit_paragraph_diff("", new_p)
        elif tag == "replace":
            old_slice = old_secs[i1:i2]
            new_slice = new_secs[j1:j2]
            if len(old_slice) == 1 and len(new_slice) == 1:
                old_h_tokens = _TOKEN_RE.findall(_norm_key(old_slice[0].heading))
                new_h_tokens = _TOKEN_RE.findall(_norm_key(new_slice[0].heading))
                heading_sim = (
                    difflib.SequenceMatcher(
                        None, old_h_tokens, new_h_tokens, autojunk=False
                    ).ratio()
                    if old_h_tokens and new_h_tokens
                    else 0.0
                )
                if heading_sim >= 0.55:
                    _emit_matched_section(old_slice[0], new_slice[0])
                    continue
            for old_sec in old_slice:
                sections_compared += 1
                _emit_heading_diff(old_sec.heading, "")
                for old_p in old_sec.paragraphs:
                    _emit_paragraph_diff(old_p, "")
            for new_sec in new_slice:
                sections_compared += 1
                _emit_heading_diff("", new_sec.heading)
                for new_p in new_sec.paragraphs:
                    _emit_paragraph_diff("", new_p)

    if total_ins == 0 and total_del == 0:
        summary_text = (
            f"Summary: No text changes detected between Version {from_version} and "
            f"Version {to_version} ({total_unchanged} unchanged words across "
            f"{sections_compared} section(s))."
        )
    else:
        summary_text = (
            f"Summary: Version {from_version} -> Version {to_version} | "
            f"Word insertions: {total_ins} | Word deletions: {total_del} | "
            f"Changed paragraphs: {changed_paragraphs} | Sections compared: {sections_compared}."
        )
    summary_run = summary_para.add_run(summary_text)
    font(summary_run, 11)

    save_docx(destination, document)
    sha256 = hashlib.sha256(destination.read_bytes()).hexdigest()
    return TrackChangesStats(
        output_path=destination,
        sha256=sha256,
        insertions=total_ins,
        deletions=total_del,
        unchanged_words=total_unchanged,
        changed_paragraphs=changed_paragraphs,
        sections_compared=sections_compared,
    )
