"""Public PDF extraction, running-header, Roman-folio, and two-column helpers.

Extracted from ``cite_open.py`` so PDF layout and anti-fabrication heuristics stay
small, typed, and independently testable without growing ``cite_open.py``.
"""

from __future__ import annotations

import itertools
import math
import re
import statistics
from collections.abc import Callable, Sequence
from typing import Any, Final

from essay_writer.domain.manuscript_codec import parse_page_of_line, parse_roman_page
from essay_writer.domain.quote_grounding import contains_negation_cue

MAX_BARE_ROMAN_FRONT_MATTER: Final[int] = 30
PDF_TYPOGRAPHIC_NORMALIZE_MAP: Final[dict[str, str | None]] = {
    "\u017f": "s",
    "\u202f": " ",
    "\u2009": " ",
}
HEADER_METADATA_LINE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:\bdoi\s*:|\b10\.\d{4,9}/|\bissn\b|\bisbn\b|\bcopyright\b|\u00a9|"
    r"\ball\s++rights\s++reserved\b|\bdownloaded\s++from\b|\bavailable\s++online\b|"
    r"\bpublished\s++by\b|\barxiv\s*:|\bpreprint\b|https?://)",
    re.IGNORECASE,
)
_HEADER_STRUCTURAL_SEP_RE: Final[re.Pattern[str]] = re.compile(r"[|\u00b7\u2022\t]|\s{2,}")
_SENTENCE_END_RE: Final[re.Pattern[str]] = re.compile(r"[.!?][\"'\u201d\u2019)\]]*\Z")
_HEADER_ABBREV_END_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:et\s+al|ed|eds|vol|no|pp?|fig|sec|ch)\.\Z",
    re.IGNORECASE,
)


def _ends_like_sentence_for_header(line: str) -> bool:
    if _SENTENCE_END_RE.search(line) is None:
        return False
    return not (
        _HEADER_ABBREV_END_RE.search(line) is not None
        and _HEADER_STRUCTURAL_SEP_RE.search(line) is not None
    )


_PDF_ENCRYPT_NAME_RE: Final[re.Pattern[bytes]] = re.compile(
    rb"/(?:E|#45)(?:n|#6[eE])(?:c|#63)(?:r|#72)(?:y|#79)(?:p|#70)(?:t|#74)(?![A-Za-z0-9_])"
)
_VISUAL_LINE_BASELINE_TOLERANCE_PT: Final[float] = 3.5
_CLOSING_PUNCT: Final[str] = ".,;:!?)]}"
_OPENING_PUNCT: Final[str] = "([{"
_SOFT_HYPHEN_CHARS: Final[str] = "\x02\u00ad\ufffe"
_PAGE_LABEL_RE: Final[re.Pattern[str]] = re.compile(
    r"^p(?:age)?\.?\s*\d{1,5}(?:\s*[-\u2013\u2014]\s*\d{1,5})?$",
    re.IGNORECASE,
)


def _is_edge_band_signal(text: str) -> bool:
    stripped = text.strip()
    if not stripped:
        return False
    if HEADER_METADATA_LINE_RE.search(stripped) is not None:
        return True
    if parse_page_of_line(stripped) is not None:
        return True
    if _PAGE_LABEL_RE.fullmatch(stripped) is not None:
        return True
    token = stripped.strip(" -\u2013\u2014[]()|")
    if not token or len(token) > 12:
        return False
    return (token.isascii() and token.isdigit()) or parse_roman_page(token) is not None


def _is_edge_band_row(
    members: Sequence[tuple[int, float, float, float, float, str]],
) -> bool:
    if not members:
        return False
    texts = [it[5].strip() for it in members if it[5].strip()]
    if not texts or len(" ".join(texts)) > 200:
        return False
    for text in texts:
        if (
            _ends_like_sentence_for_header(text)
            and HEADER_METADATA_LINE_RE.search(text) is None
            and parse_page_of_line(text) is None
        ):
            return False
    return any(_is_edge_band_signal(text) for text in texts)


def has_pdf_encrypt_name(data: bytes) -> bool:
    """Return True when raw PDF bytes contain ``/Encrypt`` including ``#XX`` hex escapes."""
    if b"/Encrypt" not in data and b"#" not in data:
        return False
    return _PDF_ENCRYPT_NAME_RE.search(data) is not None


def is_bare_roman_front_matter(token: str) -> bool:
    """Return True for canonical lowercase Roman front-matter folios ``i`` through ``xxx``."""
    if not token or token != token.lower():
        return False
    value = parse_roman_page(token)
    return value is not None and 1 <= value <= MAX_BARE_ROMAN_FRONT_MATTER


def _looks_like_sentence_case_prose(line: str) -> bool:
    words = line.split()
    if len(words) < 3 or not (words[0][0].isalpha() and words[0][0].isupper()):
        return False
    if ":" in line and not line.endswith(":"):
        return False
    tail_alpha = [w for w in words[1:] if w and w[0].isalpha()]
    return len(tail_alpha) >= 2 and all(w[0].islower() for w in tail_alpha)


def has_header_footer_structure(line: str, skeleton: str) -> bool:
    """Return True when an edge line structurally resembles a running header or footer."""
    if HEADER_METADATA_LINE_RE.search(line) is not None or parse_page_of_line(line) is not None:
        return True
    if _ends_like_sentence_for_header(line) or contains_negation_cue(line):
        return False
    if _HEADER_STRUCTURAL_SEP_RE.search(line) is not None:
        return True
    if _looks_like_sentence_case_prose(line):
        return False
    if "#" in skeleton:
        return True
    return len(line) <= 64


def select_edge_line_indices(
    lines: Sequence[str],
    *,
    min_lines_for_third: int = 5,
    max_edge_chars: int = 200,
) -> set[int]:
    """Return top/bottom 2 edge indices plus 3rd edge lines carrying header/DOI/page-of metadata."""
    non_empty = [idx for idx, ln in enumerate(lines) if ln.strip()]
    edges = set(non_empty[:2]) | set(non_empty[-2:])
    if len(non_empty) >= min_lines_for_third:
        top_outer_meta = any(
            HEADER_METADATA_LINE_RE.search(lines[i].strip()) is not None
            or parse_page_of_line(lines[i]) is not None
            for i in non_empty[:2]
        )
        bot_outer_meta = any(
            HEADER_METADATA_LINE_RE.search(lines[i].strip()) is not None
            or parse_page_of_line(lines[i]) is not None
            for i in non_empty[-2:]
        )
        for candidate_idx, outer_has_meta in (
            (non_empty[2], top_outer_meta),
            (non_empty[-3], bot_outer_meta),
        ):
            cand = lines[candidate_idx].strip()
            if (
                HEADER_METADATA_LINE_RE.search(cand) is not None
                or parse_page_of_line(cand) is not None
                or (
                    outer_has_meta
                    and len(cand) <= max_edge_chars
                    and _SENTENCE_END_RE.search(cand) is None
                    and has_header_footer_structure(cand, re.sub(r"\d+", "#", cand))
                )
            ):
                edges.add(candidate_idx)
    return edges


def repeated_edge_skeletons_for_pages(
    page_lines: Sequence[Sequence[str]],
    edge_sets: Sequence[set[int]],
    *,
    skeleton_fn: Callable[[str], str],
    folio_pages: set[int],
    printed_set: frozenset[str],
    max_edge_chars: int,
) -> tuple[set[str], bool]:
    """Compute repeated edge skeletons and whether standalone edge folios should strip."""
    total_pages = len(page_lines)
    if total_pages < 2:
        return set(), False

    skeleton_pages: dict[str, set[int]] = {}
    skeleton_raws: dict[str, list[str]] = {}
    for page_idx, (lines, edges) in enumerate(zip(page_lines, edge_sets, strict=True)):
        for idx in edges:
            raw = lines[idx].strip()
            if not raw or len(raw) > max_edge_chars:
                continue
            skel = skeleton_fn(raw)
            if skel and (skel != "#" or not printed_set):
                skeleton_pages.setdefault(skel, set()).add(page_idx)
                skeleton_raws.setdefault(skel, []).append(raw)

    if total_pages == 2:
        if len(folio_pages) < 2:
            return set(), False
        if any(sum(1 for ln in lines if ln.strip()) < 5 for lines in page_lines):
            return set(), False
        repeated_two: set[str] = set()
        for skel, pages in skeleton_pages.items():
            if len(pages) < 2:
                continue
            raws = skeleton_raws[skel]
            all_meta = all(HEADER_METADATA_LINE_RE.search(r) is not None for r in raws)
            exact_same = len({r.casefold() for r in raws}) == 1
            safe_header = all(
                not _ends_like_sentence_for_header(r)
                and not contains_negation_cue(r)
                and not _looks_like_sentence_case_prose(r)
                for r in raws
            )
            if all_meta or (exact_same and safe_header):
                repeated_two.add(skel)
        return repeated_two, bool(repeated_two)

    repeated: set[str] = set()
    has_alternating = False
    for skel, pages in skeleton_pages.items():
        raws = skeleton_raws[skel]
        if len(pages) >= 3:
            if all(has_header_footer_structure(r, skel) for r in raws):
                repeated.add(skel)
            continue
        even_hits = sum(1 for p in pages if p % 2 == 0)
        odd_hits = sum(1 for p in pages if p % 2 == 1)
        if even_hits >= 2 or odd_hits >= 2:
            if any(has_header_footer_structure(r, skel) for r in raws) and all(
                HEADER_METADATA_LINE_RE.search(r) is not None
                or (not _ends_like_sentence_for_header(r) and not contains_negation_cue(r))
                for r in raws
            ):
                repeated.add(skel)
                has_alternating = True
    if has_alternating and printed_set:
        other_token_sets = {
            other_skel: set(re.findall(r"[a-z]{3,}", other_skel)) for other_skel in skeleton_pages
        }
        for skel, pages in skeleton_pages.items():
            if skel in repeated or "#" not in skel:
                continue
            raws = skeleton_raws[skel]
            if any(
                _ends_like_sentence_for_header(r)
                or contains_negation_cue(r)
                or _looks_like_sentence_case_prose(r)
                for r in raws
            ):
                continue
            tokens = other_token_sets[skel]
            if not (1 <= len(tokens) <= 6):
                continue
            if any(
                not other_pages.issubset(pages) and tokens.issubset(other_token_sets[other_skel])
                for other_skel, other_pages in skeleton_pages.items()
                if other_skel != skel
            ):
                repeated.add(skel)
    return repeated, len(folio_pages) >= 3


def _cluster_visual_rows[T](
    items: Sequence[T],
    bounds: Callable[[T], tuple[float, float, float, float]],
) -> list[tuple[float, float, float, list[T]]]:
    if not items:
        return []
    rows: list[tuple[float, float, float, list[T]]] = []
    for item in sorted(items, key=lambda it: (-bounds(it)[3], bounds(it)[0])):
        _, bottom, _, top = bounds(item)
        matched_idx: int | None = None
        for idx, (line_bottom, band_bottom, band_top, _members) in enumerate(rows):
            overlaps = bottom < band_top and top > band_bottom
            if overlaps or abs(bottom - line_bottom) <= _VISUAL_LINE_BASELINE_TOLERANCE_PT:
                matched_idx = idx
                break
        if matched_idx is None:
            rows.append((bottom, bottom, top, [item]))
        else:
            line_bottom, band_bottom, band_top, members = rows[matched_idx]
            members.append(item)
            rows[matched_idx] = (
                line_bottom,
                min(band_bottom, bottom),
                max(band_top, top),
                members,
            )
    rows.sort(key=lambda entry: -entry[2])
    return rows


def _join_visual_lines(col_items: Sequence[tuple[float, float, float, float, str]]) -> list[str]:
    if not col_items:
        return []
    lines = _cluster_visual_rows(col_items, lambda it: (it[0], it[1], it[2], it[3]))
    rendered: list[str] = []
    for _, _, _, members in lines:
        members.sort(key=lambda it: it[0])
        parts: list[str] = []
        for it in members:
            text = it[4]
            if not text:
                continue
            if (
                parts
                and text[0] not in _CLOSING_PUNCT
                and not (len(text) == 1 and text in _SOFT_HYPHEN_CHARS)
                and parts[-1][-1] not in _OPENING_PUNCT
            ):
                parts.append(" ")
            parts.append(text)
        if parts:
            rendered.append("".join(parts))
    return rendered


def _filter_vertical_margin_watermarks(
    items: Sequence[tuple[int, float, float, float, float, str]],
) -> list[tuple[int, float, float, float, float, str]]:
    horiz = [it for it in items if (it[3] - it[1]) >= (it[4] - it[2])]
    if len(horiz) < 4:
        return list(items)
    median_h = statistics.median(max(1.0, it[4] - it[2]) for it in horiz)
    body_left = min(it[1] for it in horiz)
    body_right = max(it[3] for it in horiz)
    min_vert_h = max(36.0, 2.5 * median_h)
    max_vert_w = max(28.0, 2.5 * median_h)
    kept: list[tuple[int, float, float, float, float, str]] = []
    for it in items:
        _, left, bottom, right, top, text = it
        width = right - left
        height = top - bottom
        if (
            len(text) >= 4
            and width >= 0.0
            and height >= min_vert_h
            and height > width * 2.5
            and width <= max_vert_w
        ):
            on_margin = right <= body_left + 12.0 or left >= body_right - 12.0
            has_meta = HEADER_METADATA_LINE_RE.search(text) is not None
            overlapped = sum(1 for h in horiz if h[2] < top and h[4] > bottom)
            if on_margin or has_meta or overlapped >= 2:
                continue
        kept.append(it)
    return kept


def extract_two_column_page_text(page: Any, textpage: Any, pdfium_mod: Any) -> str | None:
    """Reorder clean interleaved two-column prose pages into left-then-right reading order.

    Returns ``None`` for already-ordered streams, single-column prose, tabular grids,
    or pages where a wide block overlaps the vertical band of the two columns.
    """
    objs = list(
        itertools.islice(
            page.get_objects(filter=[pdfium_mod.raw.FPDF_PAGEOBJ_TEXT], textpage=textpage),
            257,
        )
    )
    if len(objs) < 4 or len(objs) > 256:
        return None
    indexed_items: list[tuple[int, float, float, float, float, str]] = []
    for stream_idx, obj in enumerate(objs):
        try:
            text = obj.extract().strip()
            left, bottom, right, top = obj.get_bounds()
        except (pdfium_mod.PdfiumError, ValueError):
            continue
        if not text:
            continue
        f_left, f_bottom, f_right, f_top = float(left), float(bottom), float(right), float(top)
        if not (
            math.isfinite(f_left)
            and math.isfinite(f_bottom)
            and math.isfinite(f_right)
            and math.isfinite(f_top)
        ):
            continue
        if f_right < f_left or f_top < f_bottom:
            continue
        indexed_items.append((stream_idx, f_left, f_bottom, f_right, f_top, text))
    indexed_items = _filter_vertical_margin_watermarks(indexed_items)
    if len(indexed_items) < 4:
        return None

    rows = _cluster_visual_rows(indexed_items, lambda it: (it[1], it[2], it[3], it[4]))
    median_row_height = statistics.median(
        max(0.0, band_top - band_bottom) for _, band_bottom, band_top, _ in rows
    )
    edge_gap_threshold = max(18.0, 2.0 * median_row_height)

    top_split = 0
    for k in range(min(2, len(rows) - 2)):
        if not _is_edge_band_row(rows[k][3]):
            break
        if rows[k][1] - rows[k + 1][2] >= edge_gap_threshold:
            top_split = k + 1
    peeled_header_rows = rows[:top_split]
    remaining_rows = rows[top_split:]

    bot_peel = 0
    for offset in range(1, min(2, len(remaining_rows) - 2) + 1):
        upper_idx = len(remaining_rows) - offset - 1
        lower_idx = len(remaining_rows) - offset
        if not _is_edge_band_row(remaining_rows[lower_idx][3]):
            break
        if remaining_rows[upper_idx][1] - remaining_rows[lower_idx][2] >= edge_gap_threshold:
            bot_peel = offset
    if bot_peel:
        peeled_footer_rows = remaining_rows[-bot_peel:]
        body_rows = remaining_rows[:-bot_peel]
    else:
        peeled_footer_rows = []
        body_rows = remaining_rows

    peeled_headers = [it[1:] for _, _, _, members in peeled_header_rows for it in members]
    peeled_footers = [it[1:] for _, _, _, members in peeled_footer_rows for it in members]
    body_indexed = sorted(
        (it for _, _, _, members in body_rows for it in members),
        key=lambda it: it[0],
    )
    body_items = [it[1:] for it in body_indexed]
    if len(body_items) < 4:
        return None

    mid_candidates = sorted(
        (body_items[i][2] + body_items[j][0]) / 2.0
        for i in range(len(body_items))
        for j in range(len(body_items))
        if body_items[j][0] - body_items[i][2] >= 12.0
    )
    if not mid_candidates:
        return None
    gutter_x = mid_candidates[len(mid_candidates) // 2]

    left_col = [it for it in body_items if it[2] <= gutter_x]
    right_col = [it for it in body_items if it[0] >= gutter_x]
    body_spanning = [it for it in body_items if it[0] < gutter_x < it[2]]
    if len(left_col) < 2 or len(right_col) < 2:
        return None

    column_switches = 0
    prev_col: str | None = None
    for it in body_items:
        if it[2] <= gutter_x:
            col = "L"
        elif it[0] >= gutter_x:
            col = "R"
        else:
            continue
        if prev_col is not None and prev_col != col:
            column_switches += 1
        prev_col = col
    if column_switches < 2:
        return None

    col_y_min = max(min(it[1] for it in left_col), min(it[1] for it in right_col))
    col_y_max = min(max(it[3] for it in left_col), max(it[3] for it in right_col))
    if col_y_min >= col_y_max:
        return None
    if any(not (it[3] <= col_y_min + 2.0 or it[1] >= col_y_max - 2.0) for it in body_spanning):
        return None
    if min(it[0] for it in right_col) - max(it[2] for it in left_col) < 12.0:
        return None
    y_overlap_rows = sum(1 for lt in left_col if any(abs(lt[1] - rt[1]) < 6.0 for rt in right_col))
    if y_overlap_rows < 2:
        return None
    if (
        sum(len(it[4].split()) for it in left_col) / len(left_col) < 3.0
        or sum(len(it[4].split()) for it in right_col) / len(right_col) < 3.0
    ):
        return None

    headers = [*peeled_headers, *(it for it in body_spanning if it[1] >= col_y_max - 2.0)]
    footers = [*(it for it in body_spanning if it[3] <= col_y_min + 2.0), *peeled_footers]
    ordered_lines = [
        *_join_visual_lines(headers),
        *_join_visual_lines(left_col),
        *_join_visual_lines(right_col),
        *_join_visual_lines(footers),
    ]
    return "\n".join(ordered_lines)
