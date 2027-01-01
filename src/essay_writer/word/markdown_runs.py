"""Linear-time body Markdown emphasis parser and block-paragraph helpers for Word output."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Inches

from essay_writer.word.document_layout import CoverBreakLatch, add_styled_run
from essay_writer.word.docx_primitives import HASH_HEADING, heading_parts

if TYPE_CHECKING:
    from docx.document import Document as DocumentType

ParagraphKind = Literal["body", "bullet", "blockquote", "numbered", "heading", "empty"]

_BULLET_LINE = re.compile(r"^[ \t]*+[-*•][ \t]++(\S.*)$", re.DOTALL)
_RULE_ONLY = re.compile(r"^[-*•\s]+$")
_BLOCKQUOTE_LINE = re.compile(r"^[ \t]*+>(?:[ \t]*+>)*+[ \t]*+([^\s>].*)$", re.DOTALL)
_BLOCKQUOTE_CONT = re.compile(r"\n[ \t]*+(?:>[ \t]*+)++")
_NUMBERED_LINE = re.compile(r"^[ \t]*+\d++[.)][ \t]++(\S.*)$", re.DOTALL)
_URL_RE = re.compile(r"(?i)https?://[^\s\"'<>()\[\]]+")
_STAR_RUN = re.compile(r"\*+")
_LIST_STYLES: dict[ParagraphKind, str] = {"bullet": "List Bullet", "numbered": "List Number"}


@dataclass(frozen=True)
class InlineSegment:
    """One styled prose run or citation-span placeholder produced from inline Markdown."""

    text: str
    bold: bool = False
    italic: bool = False
    span_index: int | None = None


@dataclass
class _StarDelim:
    idx: int
    active_start: int
    active_end: int
    orig_len: int
    can_open: bool
    can_close: bool
    prev: _StarDelim | None = None
    next: _StarDelim | None = None

    @property
    def remaining(self) -> int:
        return self.active_end - self.active_start


def classify_paragraph_block(cleaned_para: str) -> tuple[ParagraphKind, str, int]:
    """Classify a non-empty paragraph into heading, bullet, blockquote, numbered, or body."""
    if HASH_HEADING.match(cleaned_para.strip()):
        level, htext = heading_parts(cleaned_para)
        return "heading", htext, level
    bullet_match = _BULLET_LINE.match(cleaned_para)
    if bullet_match is not None and not _RULE_ONLY.fullmatch(bullet_match.group(1)):
        return "bullet", bullet_match.group(1), 0
    quote_match = _BLOCKQUOTE_LINE.match(cleaned_para)
    if quote_match is not None:
        quoted = _BLOCKQUOTE_CONT.sub("\n", quote_match.group(1)).strip()
        if quoted:
            return "blockquote", quoted, 0
    num_match = _NUMBERED_LINE.match(cleaned_para)
    if num_match is not None:
        return "numbered", num_match.group(1), 0
    return "body", cleaned_para, 0


def create_block_paragraph(
    document: DocumentType,
    kind: ParagraphKind,
    *,
    heading_level: int,
    line_spacing: float,
    justify: bool,
    cover_break: CoverBreakLatch,
) -> Any:
    """Create and configure a styled Word paragraph for the classified block kind."""
    if kind == "heading":
        para = document.add_heading("", level=heading_level)
    elif kind in _LIST_STYLES:
        para = document.add_paragraph(style=_LIST_STYLES[kind])
        para.alignment = WD_ALIGN_PARAGRAPH.LEFT
    else:
        para = document.add_paragraph()
        para.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY if justify else WD_ALIGN_PARAGRAPH.LEFT
        if kind == "blockquote":
            para.paragraph_format.left_indent = Inches(0.5)
    cover_break.apply(para)
    para.paragraph_format.line_spacing = line_spacing
    return para


_CJK_RANGES = (
    (0x3040, 0x30FF),
    (0x3400, 0x4DBF),
    (0x4E00, 0x9FFF),
    (0xAC00, 0xD7AF),
    (0xF900, 0xFAFF),
)


def _is_cjk(ch: str) -> bool:
    code = ord(ch)
    return any(lo <= code <= hi for lo, hi in _CJK_RANGES)


def _protected_ranges(
    text: str,
    citation_spans: Sequence[tuple[int, int]],
) -> list[tuple[int, int]]:
    ranges = [(s, e) for s, e in citation_spans if 0 <= s < e <= len(text)]
    if "http" in text.casefold():
        for match in _URL_RE.finditer(text):
            start, end = match.start(), match.end()
            while end > start and text[end - 1] == "*":
                end -= 1
            if end > start and not any(start < ce and end > cs for cs, ce in ranges):
                ranges.append((start, end))
    ranges.sort()
    return ranges


def _flanking_flags(before: str | None, after: str | None) -> tuple[bool, bool]:
    before_ws = before is None or before.isspace()
    after_ws = after is None or after.isspace()
    before_punct = before is not None and unicodedata.category(before)[0] in ("P", "S")
    after_punct = after is not None and unicodedata.category(after)[0] in ("P", "S")
    before_boundary = before_ws or before_punct or (before is not None and _is_cjk(before))
    after_boundary = after_ws or after_punct or (after is not None and _is_cjk(after))
    return (
        not after_ws and (not after_punct or before_boundary),
        not before_ws and (not before_punct or after_boundary),
    )


def _adjacent_char(text: str, pos: int, *, sentinel_positions: set[int], delta: int) -> str | None:
    if pos in sentinel_positions:
        return "A"
    idx = pos + delta
    return text[idx] if 0 <= idx < len(text) else None


def _scan_star_delimiters(
    text: str,
    protected: Sequence[tuple[int, int]],
) -> list[_StarDelim]:
    delims: list[_StarDelim] = []
    protected_ends = {end for _, end in protected}
    protected_starts = {start for start, _ in protected}
    cursor = 0
    gaps: list[tuple[int, int]] = []
    for start, end in protected:
        if start > cursor:
            gaps.append((cursor, start))
        cursor = max(cursor, end)
    if cursor < len(text):
        gaps.append((cursor, len(text)))

    for gap_start, gap_end in gaps:
        for match in _STAR_RUN.finditer(text, gap_start, gap_end):
            pos, run_end = match.start(), match.end()
            before = _adjacent_char(text, pos, sentinel_positions=protected_ends, delta=-1)
            after = _adjacent_char(text, run_end, sentinel_positions=protected_starts, delta=0)
            can_open, can_close = _flanking_flags(before, after)
            if not (can_open or can_close):
                continue
            node = _StarDelim(
                idx=len(delims),
                active_start=pos,
                active_end=run_end,
                orig_len=run_end - pos,
                can_open=can_open,
                can_close=can_close,
                prev=delims[-1] if delims else None,
            )
            if delims:
                delims[-1].next = node
            delims.append(node)
    return delims


def _delims_can_match(opener: _StarDelim, closer: _StarDelim) -> bool:
    if not opener.can_open:
        return False
    if (opener.can_close or closer.can_open) and (opener.orig_len + closer.orig_len) % 3 == 0:
        return opener.orig_len % 3 == 0 and closer.orig_len % 3 == 0
    return True


def _unlink_delim(node: _StarDelim) -> None:
    if node.prev is not None:
        node.prev.next = node.next
    if node.next is not None:
        node.next.prev = node.prev


def _match_star_delimiters(
    delims: list[_StarDelim],
) -> tuple[list[tuple[int, int]], list[tuple[int, int]], list[tuple[int, int]]]:
    hidden: list[tuple[int, int]] = []
    bold_ranges: list[tuple[int, int]] = []
    italic_ranges: list[tuple[int, int]] = []
    if len(delims) < 2:
        return hidden, bold_ranges, italic_ranges

    # CommonMark openers_bottom keyed by (closer_len % 3, closer.can_open) guarantees O(N) runtime.
    openers_bottom: dict[tuple[int, bool], int] = {}
    closer: _StarDelim | None = delims[0]
    while closer is not None:
        if not closer.can_close:
            closer = closer.next
            continue
        key = (closer.orig_len % 3, closer.can_open)
        bottom = openers_bottom.get(key, -1)
        opener = closer.prev
        while opener is not None and opener.idx > bottom:
            if _delims_can_match(opener, closer):
                break
            opener = opener.prev
        if opener is None or opener.idx <= bottom:
            openers_bottom[key] = closer.idx - 1
            nxt = closer.next
            if not closer.can_open:
                _unlink_delim(closer)
            closer = nxt
            continue

        use = 2 if opener.remaining >= 2 and closer.remaining >= 2 else 1
        open_end, close_start = opener.active_end, closer.active_start
        hidden.append((open_end - use, open_end))
        hidden.append((close_start, close_start + use))
        (bold_ranges if use == 2 else italic_ranges).append((open_end, close_start))
        opener.active_end -= use
        closer.active_start += use
        opener.next, closer.prev = closer, opener
        if opener.remaining == 0:
            _unlink_delim(opener)
        if closer.remaining == 0:
            nxt = closer.next
            _unlink_delim(closer)
            closer = nxt
    return hidden, bold_ranges, italic_ranges


def _plain_segments(
    text: str,
    citation_spans: Sequence[tuple[int, int]],
) -> tuple[InlineSegment, ...]:
    if not text:
        return ()
    if not citation_spans:
        return (InlineSegment(text=text),)
    out: list[InlineSegment] = []
    cursor = 0
    for idx, (start, end) in enumerate(citation_spans):
        if start > cursor:
            out.append(InlineSegment(text=text[cursor:start]))
        out.append(InlineSegment(text=text[start:end], span_index=idx))
        cursor = end
    if cursor < len(text):
        out.append(InlineSegment(text=text[cursor:]))
    return tuple(out)


def _sweep_segments(
    text: str,
    citation_spans: Sequence[tuple[int, int]],
    hidden_ranges: Sequence[tuple[int, int]],
    bold_ranges: Sequence[tuple[int, int]],
    italic_ranges: Sequence[tuple[int, int]],
) -> tuple[InlineSegment, ...]:
    deltas: dict[int, list[int]] = {}
    points: set[int] = {0, len(text)}
    for slot, ranges in enumerate((bold_ranges, italic_ranges, hidden_ranges)):
        for start, end in ranges:
            if start < end:
                points.update((start, end))
                deltas.setdefault(start, [0, 0, 0])[slot] += 1
                deltas.setdefault(end, [0, 0, 0])[slot] -= 1

    cite_by_start: dict[int, tuple[int, int]] = {}
    for idx, (start, end) in enumerate(citation_spans):
        points.update((start, end))
        cite_by_start[start] = (end, idx)

    ordered = sorted(points)
    depths = [0, 0, 0]
    out: list[InlineSegment] = []
    for i, pos in enumerate(ordered[:-1]):
        if pos in deltas:
            db, di, dh = deltas[pos]
            depths[0] += db
            depths[1] += di
            depths[2] += dh
        nxt = ordered[i + 1]
        is_bold, is_italic = depths[0] > 0, depths[1] > 0
        if pos in cite_by_start:
            cite_end, span_idx = cite_by_start[pos]
            out.append(InlineSegment(text[pos:cite_end], is_bold, is_italic, span_idx))
            continue
        if depths[2] > 0 or nxt <= pos:
            continue
        piece = text[pos:nxt]
        if (
            out
            and out[-1].span_index is None
            and out[-1].bold == is_bold
            and out[-1].italic == is_italic
        ):
            out[-1] = InlineSegment(text=out[-1].text + piece, bold=is_bold, italic=is_italic)
        else:
            out.append(InlineSegment(text=piece, bold=is_bold, italic=is_italic))
    return tuple(out)


def parse_markdown_segments(
    text: str,
    *,
    citation_spans: Sequence[tuple[int, int]] = (),
) -> tuple[InlineSegment, ...]:
    """Parse ``***bold italic***``, ``**bold**``, and ``*italic*`` outside citations and URLs."""
    if not text or "*" not in text:
        return _plain_segments(text, citation_spans)
    protected = _protected_ranges(text, citation_spans)
    delims = _scan_star_delimiters(text, protected)
    hidden, bold_ranges, italic_ranges = _match_star_delimiters(delims)
    if not hidden:
        return _plain_segments(text, citation_spans)
    return _sweep_segments(text, citation_spans, hidden, bold_ranges, italic_ranges)


def emit_markdown_runs(para: Any, text: str, *, bold: bool = False) -> None:
    """Append styled runs for non-citation prose with inline Markdown emphasis."""
    for seg in parse_markdown_segments(text):
        add_styled_run(para, seg.text, bold=bold or seg.bold, italic=seg.italic)
