"""Pure zero-I/O quote matching and cross-page seam verification helpers."""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from typing import Final

from essay_writer.domain.page_seam import (
    SOFT_HYPHEN_MULTI_WORD_NEGATIONS,
    TRAILING_HYPHEN_WRAP_RE,
    alpha_word_after,
    alpha_word_before,
    is_negation_word,
    normalize_quote_text,
    normalize_quote_text_with_hyphen_wraps,
    normalized_page_quote_variants,
    strip_page_seam_boilerplate,
    strip_page_seam_pair,
    strip_punctuation_footnote_superscripts,
)
from essay_writer.domain.quote_grounding import (
    ends_with_question_polarity_flip,
    gap_excises_negation,
    has_preceding_negation_cue,
    is_word_boundary_match,
    iter_kmp_boundary_matches,
    preserves_interrogative_framing,
)

WORD_RE: Final[re.Pattern[str]] = re.compile(r"[^\W\d_]+(?:[-'][^\W\d_]+)*", re.UNICODE)
_ELLIPSIS_SPLIT_RE: Final[re.Pattern[str]] = re.compile(
    r"\s*(?:\[\s*(?:\.\.\.|…|\.\s+\.\s+\.)\s*\]|\.\.\.|…|(?<!\w)\.\s+\.\s+\.(?!\w))\s*"
)
MARGIN_LINE_NUM_RE: Final[re.Pattern[str]] = re.compile(r"(?m)^[ \t]*\d{1,4}\t+")
_LETTER_HYPHEN_RE: Final[re.Pattern[str]] = re.compile(r"(?<=[^\W\d_])-(?=[^\W\d_])")
_MAX_ELLIPSIS_GAP_CHARS: Final[int] = 400
_MAX_ELLIPSIS_SPAN_CHARS: Final[int] = 1200
_MAX_ELLIPSIS_STARTS: Final[int] = 64
_MIN_ELLIPSIS_SEG_WORDS: Final[int] = 2
_MIN_ELLIPSIS_SEG_CHARS: Final[int] = 6
_NON_ALNUM_RE: Final[re.Pattern[str]] = re.compile(r"[\W_]")
_FAST_BOUNDARY_STEPS: Final[int] = 4


def _iter_boundary_matches(
    haystack: str, needle: str, start: int = 0, end: int | None = None
) -> Iterator[int]:
    n = len(needle)
    if n <= 0:
        return
    limit = len(haystack) if end is None else min(len(haystack), end)
    cursor = max(0, start)
    if limit - cursor < n:
        return
    starts_alnum = needle[0].isalnum()
    steps = 0
    while cursor < limit:
        pos = haystack.find(needle, cursor, limit)
        if pos < 0:
            return
        steps += 1
        if is_word_boundary_match(haystack, pos, n):
            yield pos
            cursor = pos + 1
        elif starts_alnum:
            non_alnum = _NON_ALNUM_RE.search(haystack, pos + 1, limit)
            if non_alnum is None:
                return
            cursor = non_alnum.end()
        else:
            cursor = pos + 1
        if steps >= _FAST_BOUNDARY_STEPS and limit - cursor >= n:
            yield from iter_kmp_boundary_matches(haystack, needle, cursor, limit)
            return


def _find_boundary(haystack: str, needle: str, start: int, end: int | None = None) -> int:
    return next(_iter_boundary_matches(haystack, needle, start, end), -1)


def _find_unnegated_boundary(
    haystack: str, needle: str, norm_quote: str, *, reject_question_flip: bool = False
) -> int:
    span = _find_unnegated_boundary_span(
        haystack, needle, norm_quote, reject_question_flip=reject_question_flip
    )
    return span[0] if span is not None else -1


def _match_normalized_segments(
    norm_quote: str,
    norm_source: str,
    *,
    orig_quote: str | None = None,
    reject_question_flip: bool = False,
) -> bool:
    if not norm_source or not norm_quote:
        return False
    check_quote = orig_quote if orig_quote is not None else norm_quote
    direct_pos = _find_unnegated_boundary(
        norm_source, norm_quote, check_quote, reject_question_flip=reject_question_flip
    )
    if direct_pos >= 0:
        return True
    if _ELLIPSIS_SPLIT_RE.search(norm_quote) is None:
        return False
    segments = [seg.strip() for seg in _ELLIPSIS_SPLIT_RE.split(norm_quote) if seg.strip()]
    if not segments:
        return False
    for seg in segments:
        if (
            len(seg) < _MIN_ELLIPSIS_SEG_CHARS
            or len(WORD_RE.findall(seg)) < _MIN_ELLIPSIS_SEG_WORDS
        ):
            return False
    if len(segments) == 1:
        return (
            _find_unnegated_boundary(
                norm_source,
                segments[0],
                check_quote,
                reject_question_flip=reject_question_flip,
            )
            >= 0
        )
    preserves_q = not reject_question_flip or preserves_interrogative_framing(check_quote)
    first = segments[0]
    search_start = 0
    for _ in range(_MAX_ELLIPSIS_STARTS):
        first_pos = _find_boundary(norm_source, first, search_start)
        if first_pos < 0:
            return False
        if has_preceding_negation_cue(norm_source, first_pos, check_quote):
            search_start = first_pos + 1
            continue
        cursor = first_pos + len(first)
        span_limit = min(len(norm_source), first_pos + _MAX_ELLIPSIS_SPAN_CHARS)
        matched_all = True
        for seg_idx, seg in enumerate(segments[1:], start=1):
            is_last = seg_idx == len(segments) - 1
            seg_end_limit = min(span_limit, cursor + _MAX_ELLIPSIS_GAP_CHARS + len(seg))
            pos = _find_boundary(norm_source, seg, cursor, seg_end_limit)
            while pos >= 0 and (
                gap_excises_negation(norm_source[cursor:pos], check_quote)
                or (
                    is_last
                    and not preserves_q
                    and ends_with_question_polarity_flip(
                        norm_source, pos + len(seg), check_quote, preserves_interrogative=False
                    )
                )
            ):
                pos = _find_boundary(norm_source, seg, pos + 1, seg_end_limit)
            if pos < 0:
                matched_all = False
                break
            cursor = pos + len(seg)
        if matched_all:
            return True
        search_start = first_pos + 1
    return False


def _match_quote_or_trimmed(norm_quote: str, norm_source: str) -> bool:
    if _match_normalized_segments(norm_quote, norm_source, reject_question_flip=True):
        return True
    trimmed_quote = norm_quote.rstrip(" .,:;!").strip()
    if trimmed_quote and trimmed_quote != norm_quote and len(trimmed_quote) >= 4:
        if _ELLIPSIS_SPLIT_RE.search(trimmed_quote) is not None:
            return _match_normalized_segments(
                trimmed_quote,
                norm_source,
                orig_quote=norm_quote,
                reject_question_flip=True,
            )
        return (
            _find_unnegated_boundary(
                norm_source, trimmed_quote, norm_quote, reject_question_flip=True
            )
            >= 0
        )
    return False


def _quote_matches_normalized(norm_quote: str, norm_source: str) -> bool:
    if _match_quote_or_trimmed(norm_quote, norm_source):
        return True
    if ("-" in norm_quote or "-" in norm_source) and (
        _LETTER_HYPHEN_RE.search(norm_quote) is not None
        or _LETTER_HYPHEN_RE.search(norm_source) is not None
    ):
        collapsed_src = _LETTER_HYPHEN_RE.sub("", norm_source)
        collapsed_quote = _LETTER_HYPHEN_RE.sub("", norm_quote)
        if _match_quote_or_trimmed(collapsed_quote, collapsed_src):
            return True
        spaced_src = " ".join(_LETTER_HYPHEN_RE.sub(" - ", norm_source).split())
        spaced_quote = " ".join(_LETTER_HYPHEN_RE.sub(" - ", norm_quote).split())
        return _match_quote_or_trimmed(spaced_quote, spaced_src)
    return False


def quote_appears_in_normalized(
    norm_quote: str,
    norm_source: str,
    norm_stripped_margin: str | None = None,
    *,
    extra_norm_sources: Sequence[str] = (),
) -> bool:
    """Return True if ``norm_quote`` appears inside pre-normalized ``norm_source``."""
    if not norm_quote:
        return False
    if _quote_matches_normalized(norm_quote, norm_source):
        return True
    if norm_stripped_margin is not None and _quote_matches_normalized(
        norm_quote, norm_stripped_margin
    ):
        return True
    return any(alt and _quote_matches_normalized(norm_quote, alt) for alt in extra_norm_sources)


def _find_unnegated_boundary_span(
    haystack: str,
    needle: str,
    norm_quote: str,
    *,
    reject_question_flip: bool = False,
    min_end: int | None = None,
    max_start: int | None = None,
) -> tuple[int, int] | None:
    limit_start = len(haystack) if max_start is None else min(len(haystack), max_start)
    preserves_q = not reject_question_flip or preserves_interrogative_framing(norm_quote)
    for pos in _iter_boundary_matches(haystack, needle, 0, len(haystack)):
        if pos >= limit_start:
            return None
        end = pos + len(needle)
        if min_end is not None and end <= min_end:
            continue
        if not preserves_q and ends_with_question_polarity_flip(
            haystack, end, norm_quote, preserves_interrogative=False
        ):
            continue
        if has_preceding_negation_cue(haystack, pos, norm_quote):
            continue
        return (pos, end)
    return None


def _match_seam_crossing(
    norm_quote: str,
    norm_combined: str,
    left_end: int,
    right_start: int,
    *,
    orig_quote: str | None = None,
    reject_question_flip: bool = False,
) -> bool:
    check_quote = orig_quote if orig_quote is not None else norm_quote
    direct = _find_unnegated_boundary_span(
        norm_combined,
        norm_quote,
        check_quote,
        reject_question_flip=reject_question_flip,
        min_end=right_start,
        max_start=left_end,
    )
    if direct is not None:
        return True
    if _ELLIPSIS_SPLIT_RE.search(norm_quote) is None:
        return False
    segments = [seg.strip() for seg in _ELLIPSIS_SPLIT_RE.split(norm_quote) if seg.strip()]
    if len(segments) < 2:
        return False
    for seg in segments:
        if (
            len(seg) < _MIN_ELLIPSIS_SEG_CHARS
            or len(WORD_RE.findall(seg)) < _MIN_ELLIPSIS_SEG_WORDS
        ):
            return False
    preserves_q = not reject_question_flip or preserves_interrogative_framing(check_quote)
    first = segments[0]
    search_start = 0
    for _ in range(_MAX_ELLIPSIS_STARTS):
        first_pos = _find_boundary(norm_combined, first, search_start, left_end + len(first))
        if first_pos < 0 or first_pos >= left_end:
            return False
        if has_preceding_negation_cue(norm_combined, first_pos, check_quote):
            search_start = first_pos + 1
            continue
        cursor = first_pos + len(first)
        span_limit = min(len(norm_combined), first_pos + _MAX_ELLIPSIS_SPAN_CHARS)
        matched_all = True
        last_end = cursor
        for seg_idx, seg in enumerate(segments[1:], start=1):
            is_last = seg_idx == len(segments) - 1
            seg_end_limit = min(span_limit, cursor + _MAX_ELLIPSIS_GAP_CHARS + len(seg))
            pos = _find_boundary(norm_combined, seg, cursor, seg_end_limit)
            while pos >= 0 and (
                gap_excises_negation(norm_combined[cursor:pos], check_quote)
                or (
                    is_last
                    and not preserves_q
                    and ends_with_question_polarity_flip(
                        norm_combined, pos + len(seg), check_quote, preserves_interrogative=False
                    )
                )
                or (is_last and pos + len(seg) <= right_start)
            ):
                pos = _find_boundary(norm_combined, seg, pos + 1, seg_end_limit)
            if pos < 0:
                matched_all = False
                break
            cursor = pos + len(seg)
            last_end = cursor
        if matched_all and last_end > right_start:
            return True
        search_start = first_pos + 1
    return False


def quote_crosses_page_seam(
    quote: str,
    left_page: str,
    right_page: str,
    *,
    normalized: bool = False,
) -> bool:
    """Return True only when ``quote`` starts in ``left_page`` and finishes in ``right_page``."""
    norm_quote = quote if normalized else normalize_quote_text(quote)
    if not norm_quote or not left_page.strip() or not right_page.strip():
        return False
    clean_left, clean_right = strip_page_seam_pair(left_page, right_page)
    if not clean_left.strip() or not clean_right.strip():
        return False
    left_trimmed = clean_left.rstrip()
    right_trimmed = clean_right.lstrip()
    trail_match = TRAILING_HYPHEN_WRAP_RE.search(left_trimmed)
    left_word = alpha_word_before(left_trimmed, trail_match.start()) if trail_match else ""
    right_word = alpha_word_after(right_trimmed, 0)
    trail_touches_negation = bool(
        trail_match is not None
        and (
            is_negation_word(left_word)
            or is_negation_word(right_word)
            or (left_word, right_word) in SOFT_HYPHEN_MULTI_WORD_NEGATIONS
        )
    )
    hyphen_join = bool(
        right_trimmed
        and right_trimmed[0].islower()
        and trail_match is not None
        and not trail_touches_negation
    )
    if hyphen_join or trail_touches_negation:
        left_trimmed = TRAILING_HYPHEN_WRAP_RE.sub("", left_trimmed)
    left_candidates = normalized_page_quote_variants(left_trimmed)
    right_candidates = normalized_page_quote_variants(right_trimmed)

    trimmed_quote = norm_quote.rstrip(" .,:;!").strip()
    use_trimmed = bool(trimmed_quote and trimmed_quote != norm_quote and len(trimmed_quote) >= 4)

    for norm_left in left_candidates:
        if not norm_left:
            continue
        for norm_right in right_candidates:
            if not norm_right:
                continue
            combined = (norm_left + norm_right) if hyphen_join else (norm_left + " " + norm_right)
            left_end = len(norm_left)
            right_start = len(norm_left) if hyphen_join else len(norm_left) + 1
            if _match_seam_crossing(
                norm_quote, combined, left_end, right_start, reject_question_flip=True
            ):
                return True
            if use_trimmed and _match_seam_crossing(
                trimmed_quote,
                combined,
                left_end,
                right_start,
                orig_quote=norm_quote,
                reject_question_flip=True,
            ):
                return True
            if ("-" in norm_quote or "-" in combined) and (
                _LETTER_HYPHEN_RE.search(norm_quote) is not None
                or _LETTER_HYPHEN_RE.search(norm_left) is not None
                or _LETTER_HYPHEN_RE.search(norm_right) is not None
            ):
                c_left = _LETTER_HYPHEN_RE.sub("", norm_left)
                c_right = _LETTER_HYPHEN_RE.sub("", norm_right)
                c_combined = (c_left + c_right) if hyphen_join else (c_left + " " + c_right)
                c_left_end = len(c_left)
                c_right_start = len(c_left) if hyphen_join else len(c_left) + 1
                c_quote = _LETTER_HYPHEN_RE.sub("", norm_quote)
                if _match_seam_crossing(
                    c_quote, c_combined, c_left_end, c_right_start, reject_question_flip=True
                ):
                    return True
                if use_trimmed:
                    c_trimmed = _LETTER_HYPHEN_RE.sub("", trimmed_quote)
                    if _match_seam_crossing(
                        c_trimmed,
                        c_combined,
                        c_left_end,
                        c_right_start,
                        orig_quote=norm_quote,
                        reject_question_flip=True,
                    ):
                        return True
    return False


def _matches_raw_quote_source(norm_quote: str, raw: str) -> bool:
    norm_raw = normalize_quote_text(raw)
    if _quote_matches_normalized(norm_quote, norm_raw):
        return True
    norm_wrapped = normalize_quote_text_with_hyphen_wraps(raw)
    return norm_wrapped != norm_raw and _quote_matches_normalized(norm_quote, norm_wrapped)


def quote_appears_in_text(quote: str, source_text: str) -> bool:
    """Return True if ``quote`` appears inside ``source_text`` after quote/whitespace normalization."""
    norm_quote = normalize_quote_text(quote)
    if not norm_quote:
        return False
    if _matches_raw_quote_source(norm_quote, source_text):
        return True
    seam_stripped = strip_page_seam_boilerplate(source_text)
    if seam_stripped != source_text:
        if _matches_raw_quote_source(norm_quote, seam_stripped):
            return True
        stripped_seam_fn = strip_punctuation_footnote_superscripts(seam_stripped)
        if stripped_seam_fn != seam_stripped and _matches_raw_quote_source(
            norm_quote, stripped_seam_fn
        ):
            return True
    stripped_margin = MARGIN_LINE_NUM_RE.sub("", source_text)
    if stripped_margin != source_text:
        if _matches_raw_quote_source(norm_quote, stripped_margin):
            return True
        margin_seam = strip_page_seam_boilerplate(stripped_margin)
        if margin_seam != stripped_margin:
            if _matches_raw_quote_source(norm_quote, margin_seam):
                return True
            margin_seam_fn = strip_punctuation_footnote_superscripts(margin_seam)
            if margin_seam_fn != margin_seam and _matches_raw_quote_source(
                norm_quote, margin_seam_fn
            ):
                return True
    stripped_fn = strip_punctuation_footnote_superscripts(source_text)
    if stripped_fn != source_text and _matches_raw_quote_source(norm_quote, stripped_fn):
        return True
    if stripped_margin != source_text:
        stripped_margin_fn = strip_punctuation_footnote_superscripts(stripped_margin)
        if stripped_margin_fn != stripped_margin and _matches_raw_quote_source(
            norm_quote, stripped_margin_fn
        ):
            return True
    return False
