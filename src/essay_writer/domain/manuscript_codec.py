"""Pure deterministic bridge between Markdown / legacy pack dicts and ManuscriptIR."""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping, Sequence
from typing import Any, Final

from essay_writer.domain.ir import (
    CitationAnchor,
    ManuscriptIR,
    SectionIR,
    SentenceOrigin,
    SentenceUnit,
    StudentSeedNote,
    VisualBlock,
    VisualKind,
    normalize_referencing_style,
)
from essay_writer.domain.page_seam import (
    LINEBREAK_HYPHEN_RE as LINEBREAK_HYPHEN_RE,
)
from essay_writer.domain.page_seam import (
    SOFT_HYPHEN_MULTI_WORD_NEGATIONS,
    TRAILING_HYPHEN_WRAP_RE,
    alpha_word_after,
    alpha_word_before,
    is_negation_word,
    normalized_page_quote_variants,
)
from essay_writer.domain.page_seam import (
    ZERO_WIDTH_TRANS as ZERO_WIDTH_TRANS,
)
from essay_writer.domain.page_seam import (
    format_roman_page as format_roman_page,
)
from essay_writer.domain.page_seam import (
    is_page_of_footer_layout as is_page_of_footer_layout,
)
from essay_writer.domain.page_seam import (
    join_soft_hyphen_wraps as join_soft_hyphen_wraps,
)
from essay_writer.domain.page_seam import (
    normalize_quote_text as normalize_quote_text,
)
from essay_writer.domain.page_seam import (
    normalize_quote_text_with_hyphen_wraps as normalize_quote_text_with_hyphen_wraps,
)
from essay_writer.domain.page_seam import (
    parse_page_of_line as parse_page_of_line,
)
from essay_writer.domain.page_seam import (
    parse_roman_page as parse_roman_page,
)
from essay_writer.domain.page_seam import (
    strip_page_seam_boilerplate as strip_page_seam_boilerplate,
)
from essay_writer.domain.page_seam import (
    strip_page_seam_pair as strip_page_seam_pair,
)
from essay_writer.domain.page_seam import (
    strip_punctuation_footnote_superscripts as strip_punctuation_footnote_superscripts,
)
from essay_writer.domain.quote_grounding import (
    ends_with_question_polarity_flip,
    gap_excises_negation,
    has_preceding_negation_cue,
    is_word_boundary_match,
    iter_kmp_boundary_matches,
    preserves_interrogative_framing,
)

_MAX_PRINTED_PAGE_RANGE_SPAN: Final[int] = 512

_FULLWIDTH_DIGIT_DASH_TRANS: Final[dict[int, int]] = str.maketrans(
    "０１２３４５６７８９－～~〜至到",
    "0123456789------",
)
_DIGIT_CHAR_PAT: Final[str] = r"[0-9０-９]"
_DASH_CHAR_PAT: Final[str] = r"[-–—－～~〜]"
_CJK_RANGE_SEP_PAT: Final[str] = r"[-–—－～~〜至到]"
_FULLWIDTH_DASH_WS_RE: Final[re.Pattern[str]] = re.compile(r" ?[－～~〜至到] ?")
_PAGE_RANGE_SEP_RE: Final[re.Pattern[str]] = re.compile(_DASH_CHAR_PAT)


def missing_printed_pages(page_spec: str, printed_pages: frozenset[str]) -> list[str]:
    """Return any cited page numbers not found in ``printed_pages``."""
    raw = page_spec.strip()
    if not raw:
        return []
    if raw in printed_pages:
        return []
    parts = [p.strip() for p in _PAGE_RANGE_SEP_RE.split(raw) if p.strip()]
    if (
        len(parts) == 2
        and parts[0].isascii()
        and parts[0].isdigit()
        and parts[1].isascii()
        and parts[1].isdigit()
    ):
        if len(parts[0]) <= 9 and len(parts[1]) <= 9:
            start_num, end_num = int(parts[0]), int(parts[1])
            if start_num <= end_num and (end_num - start_num) <= _MAX_PRINTED_PAGE_RANGE_SPAN:
                return [
                    str(n) for n in range(start_num, end_num + 1) if str(n) not in printed_pages
                ]
        return [p for p in parts if p not in printed_pages]
    if len(parts) == 2:
        start_roman = parse_roman_page(parts[0])
        end_roman = parse_roman_page(parts[1])
        if start_roman is not None and end_roman is not None and start_roman <= end_roman:
            return [
                tok
                for n in range(start_roman, end_roman + 1)
                if (tok := format_roman_page(n)) is not None and tok not in printed_pages
            ]
    return [p for p in parts if p not in printed_pages]


def is_valid_page_locator(label: str, page: str) -> bool:
    """Validate ``p. <single>`` or ``pp. <lo>-<hi>`` for Arabic or canonical lowercase Roman."""
    cleaned = " ".join(page.split())
    if not cleaned:
        return False
    if label == "p":
        return (cleaned.isascii() and cleaned.isdigit()) or (parse_roman_page(cleaned) is not None)
    if label == "pp":
        parts = [part.strip() for part in _PAGE_RANGE_SEP_RE.split(cleaned)]
        if len(parts) != 2 or not parts[0] or not parts[1]:
            return False
        lo_s, hi_s = parts
        if lo_s.isascii() and lo_s.isdigit() and hi_s.isascii() and hi_s.isdigit():
            return len(lo_s) <= 9 and len(hi_s) <= 9 and int(lo_s) <= int(hi_s)
        lo_r = parse_roman_page(lo_s)
        hi_r = parse_roman_page(hi_s)
        return lo_r is not None and hi_r is not None and lo_r <= hi_r
    return False


_CJK_PAGE_SPAN_PAT: Final[str] = (
    rf"{_DIGIT_CHAR_PAT}+(?:\s*{_CJK_RANGE_SEP_PAT}\s*{_DIGIT_CHAR_PAT}+)?"
)
_CJK_PAGE_PAT: Final[str] = (
    rf"(?:第\s*({_CJK_PAGE_SPAN_PAT})\s*[頁页]|[頁页]\s*({_CJK_PAGE_SPAN_PAT}))(?![A-Za-z0-9０-９])"
)
_PAGE_SPAN_PAT: Final[str] = (
    rf"(?:{_DIGIT_CHAR_PAT}+(?:\s*{_DASH_CHAR_PAT}\s*{_DIGIT_CHAR_PAT}+)?"
    rf"|[ivxlc]{{1,9}}(?:\s*{_DASH_CHAR_PAT}\s*[ivxlc]{{1,9}})?)"
)
STRICT_ROMAN_PAT: Final[str] = (
    r"(?:m{1,3}(?:cm|cd|d?c{0,3})(?:xc|xl|l?x{0,3})(?:ix|iv|v?i{0,3})"
    r"|(?:cm|cd|dc{0,3}|c{1,3})(?:xc|xl|l?x{0,3})(?:ix|iv|v?i{0,3})"
    r"|(?:xc|xl|lx{0,3}|x{1,3})(?:ix|iv|v?i{0,3})"
    r"|(?:ix|iv|vi{0,3}|i{1,3}))"
)
_NON_PAGE_LOCATOR_LABEL_PAT: Final[str] = (
    r"(?:chapters?|chs?\.?|sections?|secs?\.?|paragraphs?|paras?\.?|"
    r"tables?|tabs?\.?|figures?|figs?\.?|parts?|pts?\.?|slides?|lines?|ll?\.?|"
    r"ss?\.|arts?\.|articles?|cls?\.|clauses?|schs?\.|schedules?|§{1,2}|¶{1,2})"
)
_NON_PAGE_LOCATOR_VAL_PAT: Final[str] = (
    rf"(?:\d{{1,6}}(?:\.\d{{1,4}}){{0,3}}[a-z]?|[A-Za-z]\d{{1,4}}|{STRICT_ROMAN_PAT}|(?-i:[A-Z]))"
)
_TIMESTAMP_LOCATOR_PAT: Final[str] = (
    r"\d{1,2}:\d{2}(?::\d{2})?(?:\s*+[-–—]\s*+\d{1,2}:\d{2}(?::\d{2})?)?"
)
NON_PAGE_LOCATOR_PAT: Final[str] = (
    rf"(?:{_NON_PAGE_LOCATOR_LABEL_PAT}\s++{_NON_PAGE_LOCATOR_VAL_PAT}"
    rf"(?:\s*+[-–—]\s*+{_NON_PAGE_LOCATOR_VAL_PAT})?"
    rf"|{_TIMESTAMP_LOCATOR_PAT})"
)
_NON_PAGE_LOCATOR_RE: Final[re.Pattern[str]] = re.compile(
    rf"\A{NON_PAGE_LOCATOR_PAT}\Z", re.IGNORECASE
)


def is_non_page_locator(text: str) -> bool:
    """True when ``text`` is a structured non-page citation locator (e.g. ``Chapter 4``, ``1:23:45``)."""
    cleaned = " ".join(text.strip().split())
    return bool(cleaned) and _NON_PAGE_LOCATOR_RE.fullmatch(cleaned) is not None


_CITE_SEMI_RE: Final[re.Pattern[str]] = re.compile(r"[;；、]")
_BRACKET_CITE_RE: Final[re.Pattern[str]] = re.compile(
    r"\[([^\[\]@]*+@S[1-9][0-9]*+(?![0-9０-９])[^\[\]]*+)\]"
    r"|［([^［］\[\]【】（）@]*+@S[1-9][0-9]*+(?![0-9０-９])[^［］\[\]【】（）]*+)］"
    r"|【([^［］\[\]【】（）@]*+@S[1-9][0-9]*+(?![0-9０-９])[^［］\[\]【】（）]*+)】"
    r"|（([^［］\[\]【】（）@]*+@S[1-9][0-9]*+(?![0-9０-９])[^［］\[\]【】（）]*+)）"
)
_CITE_ITEM_RE: Final[re.Pattern[str]] = re.compile(
    rf"@S([1-9][0-9]*+)(?![0-9０-９])(?:[,，]\s*(?:(pp?)[.．]\s*({_PAGE_SPAN_PAT})(?![A-Za-z0-9０-９])"
    rf"|{_CJK_PAGE_PAT}"
    rf"|(?i:({NON_PAGE_LOCATOR_PAT}))(?![A-Za-z0-9０-９])))?"
)
_CITE_ITEM_EXACT_RE: Final[re.Pattern[str]] = re.compile(
    rf"\A@S([1-9][0-9]*+)(?![0-9０-９])(?:[,，]\s*(?:(p|pp)[.．]\s*({_PAGE_SPAN_PAT})"
    rf"|{_CJK_PAGE_PAT}"
    rf"|(?i:({NON_PAGE_LOCATOR_PAT}))))?\Z"
)
_CITED_IN_SEP_RE: Final[re.Pattern[str]] = re.compile(
    r"[,，]\s*(?:as\s+)?cited\s+in\s+", re.IGNORECASE
)
_SECONDARY_ET_AL_TAIL_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:,\s*|\s+)et\s+al\.?\Z", re.IGNORECASE
)
_SECONDARY_YEAR_RE: Final[re.Pattern[str]] = re.compile(
    r"\A(?:(?:1[6-9]|20)\d{2}[a-z]?|no\s+date|n\.d\.)\Z", re.IGNORECASE
)
_SECONDARY_NAME_TOKEN_RE: Final[re.Pattern[str]] = re.compile(
    r"\A(?:(?:al|el)-|[dl]['\u2019])?[A-Z\u00C0-\u00D6\u00D8-\u00DE\u0100-\u024F\u1E00-\u1EFF][^\W\d_]*"
    r"(?:[-'\u2010\u2011\u2019][^\W\d_]+)*\.?\Z",
    re.UNICODE,
)
_SECONDARY_LEADING_PARTICLES: Final[frozenset[str]] = frozenset(
    "van von de del della da di du dos das la le wa bin".split()
)
_SECONDARY_INTERIOR_CONNECTORS: Final[frozenset[str]] = frozenset(
    "and & of for the in on to at by with de del della da di du dos das la le les des los las van von der den 't wa bin".split()
)
NARRATIVE_CITE_PREFIX_CHARS: Final[str] = "._%+-"
_NARRATIVE_CITE_RE: Final[re.Pattern[str]] = re.compile(
    rf"(?<![A-Za-z0-9{NARRATIVE_CITE_PREFIX_CHARS}])@S([1-9][0-9]*+)(?![0-9０-９])"
)
_WORD_RE: Final[re.Pattern[str]] = re.compile(r"[^\W\d_]+(?:[-'][^\W\d_]+)*", re.UNICODE)
_STEM_WORD_RE: Final[re.Pattern[str]] = re.compile(r"[a-z]+(?:[-'][a-z]+)+|[a-z]{4,}")
_BLANK_LINE_RE: Final[re.Pattern[str]] = re.compile(r"\n[ \t]*\n+")
_QUOTE_SPAN_RE: Final[re.Pattern[str]] = re.compile(r'"[^"\n]{2,600}"|“[^”\n]{2,600}”')
_ELLIPSIS_SPLIT_RE: Final[re.Pattern[str]] = re.compile(
    r"\s*(?:\[\s*(?:\.\.\.|…|\.\s+\.\s+\.)\s*\]|\.\.\.|…|(?<!\w)\.\s+\.\s+\.(?!\w))\s*"
)
MARGIN_LINE_NUM_RE: Final[re.Pattern[str]] = re.compile(r"(?m)^[ \t]*\d{1,4}\t+")
_LETTER_HYPHEN_RE: Final[re.Pattern[str]] = re.compile(r"(?<=[^\W\d_])-(?=[^\W\d_])")
_SENTENCE_SCAN_RE: Final[re.Pattern[str]] = re.compile(r"[\[\]［【（.?!]")
_TRAILING_PUNCT_SPACE_RE: Final[re.Pattern[str]] = re.compile(r"\s+([.?!,;:])")
_PAREN_OR_BRACKET_RE: Final[re.Pattern[str]] = re.compile(r"\([^()]*\)|\[[^\[\]]*\]")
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
            or len(_WORD_RE.findall(seg)) < _MIN_ELLIPSIS_SEG_WORDS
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
            or len(_WORD_RE.findall(seg)) < _MIN_ELLIPSIS_SEG_WORDS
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


_ABBREVIATIONS: Final[frozenset[str]] = frozenset(
    {
        "e.g",
        "i.e",
        "etc",
        "vs",
        "cf",
        "al",
        "p",
        "pp",
        "no",
        "nos",
        "vol",
        "vols",
        "ed",
        "eds",
        "fig",
        "figs",
        "ch",
        "sec",
        "dr",
        "mr",
        "mrs",
        "ms",
        "prof",
        "st",
        "u.s",
        "u.k",
        "n.d",
        "jan",
        "feb",
        "mar",
        "apr",
        "jun",
        "jul",
        "aug",
        "sep",
        "sept",
        "oct",
        "nov",
        "dec",
    }
)

_STOPWORDS: Final[frozenset[str]] = frozenset(
    {
        "about",
        "after",
        "again",
        "against",
        "also",
        "been",
        "before",
        "being",
        "between",
        "both",
        "could",
        "does",
        "from",
        "have",
        "into",
        "more",
        "most",
        "much",
        "only",
        "other",
        "over",
        "same",
        "should",
        "some",
        "such",
        "than",
        "that",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "those",
        "through",
        "under",
        "very",
        "were",
        "what",
        "when",
        "where",
        "which",
        "while",
        "with",
        "would",
    }
)


def _has_cite_bracket(text: str) -> bool:
    return "[" in text or "［" in text or "【" in text or "（" in text


def _bracket_match_inner(match: re.Match[str]) -> str:
    return match.group(1) or match.group(2) or match.group(3) or match.group(4) or ""


def parse_cjk_bracket_citation(
    inner: str, *, raw_marker: str = ""
) -> tuple[CitationAnchor, ...] | None:
    """Parse the inner text of a full-width citation bracket, returning ``None`` if invalid."""
    parts = [part.strip() for part in _CITE_SEMI_RE.split(inner) if part.strip()]
    if not parts:
        return None
    anchors: list[CitationAnchor] = []
    for part in parts:
        item_match = _CITE_ITEM_RE.fullmatch(part)
        if item_match is not None:
            valid, page = _resolve_cite_item_page(item_match)
            if valid:
                anchors.append(
                    CitationAnchor(
                        source_id=f"S{item_match.group(1)}",
                        page=page,
                        raw_marker=raw_marker,
                    )
                )
                continue
            return None
        secondary = _parse_secondary_part(part)
        if secondary is not None:
            sid, page, primary_author, primary_year = secondary
            anchors.append(
                CitationAnchor(
                    source_id=sid,
                    page=page,
                    raw_marker=raw_marker,
                    primary_author=primary_author,
                    primary_year=primary_year,
                )
            )
            continue
        return None
    return tuple(anchors)


def _is_cite_bracket_match(match: re.Match[str]) -> bool:
    cjk_inner = match.group(2) or match.group(3) or match.group(4)
    if cjk_inner is not None:
        return parse_cjk_bracket_citation(cjk_inner) is not None
    return True


def _sub_bracket_cite(match: re.Match[str]) -> str:
    return " " if _is_cite_bracket_match(match) else match.group(0)


def _normalize_cjk_page_digits_and_dashes(raw: str) -> str:
    collapsed = " ".join(raw.split())
    if collapsed.isascii() and "~" not in collapsed:
        return collapsed
    return _FULLWIDTH_DASH_WS_RE.sub("-", collapsed).translate(_FULLWIDTH_DIGIT_DASH_TRANS)


def _resolve_cite_item_page(item_match: re.Match[str]) -> tuple[bool, str | None]:
    label = item_match.group(2)
    page = item_match.group(3)
    cjk_page = item_match.group(4) or item_match.group(5)
    non_page = item_match.group(6)
    if page is not None:
        norm_page = _normalize_cjk_page_digits_and_dashes(page)
        if label is not None and not is_valid_page_locator(label, norm_page):
            return False, None
        return True, norm_page
    if cjk_page is not None:
        norm_page = _normalize_cjk_page_digits_and_dashes(cjk_page)
        cjk_label = "pp" if _PAGE_RANGE_SEP_RE.search(norm_page) else "p"
        if not is_valid_page_locator(cjk_label, norm_page):
            return False, None
        return True, norm_page
    if non_page is not None:
        return True, " ".join(non_page.split())
    return True, None


def mask_bracket_citations(text: str) -> tuple[str, int]:
    """Replace bracketed and full-width parenthetical citations with spaces, returning ``(masked, count)``."""
    if "@S" not in text or not _has_cite_bracket(text):
        return text, 0
    count = 0

    def _replace(match: re.Match[str]) -> str:
        nonlocal count
        if not _is_cite_bracket_match(match):
            return match.group(0)
        count += 1
        return " "

    return _BRACKET_CITE_RE.sub(_replace, text), count


def strip_citation_markers(text: str) -> str:
    """Remove bracketed and narrative @S# citation markers from prose."""
    if "@S" not in text:
        return " ".join(text.split())
    cleaned = _BRACKET_CITE_RE.sub(_sub_bracket_cite, text) if _has_cite_bracket(text) else text
    cleaned = _NARRATIVE_CITE_RE.sub(" ", cleaned)
    return " ".join(cleaned.split())


def replace_citation_markers_with_slots(
    text: str,
    sid_to_slot: Mapping[str, str],
    *,
    mark_secondary: bool = False,
) -> str:
    """Replace bracketed and narrative ``@S#`` markers with opaque ``[srcXX]`` source slots.

    Strips secondary author surnames and page numbers inside citation brackets while preserving
    clause-level attribution so swapped multi-source citations stay distinguishable without
    leaking author names or colliding with ``cXX`` question IDs.

    When ``mark_secondary=True``, bracketed clauses parsed as secondary citations emit
    ``secondary via {slot}`` while direct clauses emit ``{slot}`` (e.g.
    ``[secondary via src01; src02]``), and narrative ``@S#`` markers stay ``[srcXX]``.
    """
    if "@S" not in text:
        return " ".join(text.split())

    def _replace_bracket(match: re.Match[str]) -> str:
        if not _is_cite_bracket_match(match):
            return match.group(0)
        inner = _bracket_match_inner(match)
        slots: list[str] = []
        seen: set[str] = set()
        if not mark_secondary:
            for item in _NARRATIVE_CITE_RE.finditer(inner):
                sid = f"S{item.group(1)}"
                slot = sid_to_slot.get(sid)
                if isinstance(slot, str) and slot and slot not in seen:
                    seen.add(slot)
                    slots.append(slot)
        else:
            for raw_part in _CITE_SEMI_RE.split(inner):
                stripped_part = raw_part.strip()
                if not stripped_part:
                    continue
                secondary = _parse_secondary_part(stripped_part)
                if secondary is not None:
                    sid = secondary[0]
                    slot = sid_to_slot.get(sid)
                    if isinstance(slot, str) and slot:
                        token = f"secondary via {slot}"
                        if token not in seen:
                            seen.add(token)
                            slots.append(token)
                    continue
                for item in _NARRATIVE_CITE_RE.finditer(raw_part):
                    sid = f"S{item.group(1)}"
                    slot = sid_to_slot.get(sid)
                    if isinstance(slot, str) and slot and slot not in seen:
                        seen.add(slot)
                        slots.append(slot)
        if not slots:
            return " "
        return "[" + "; ".join(slots) + "]"

    def _replace_narrative(match: re.Match[str]) -> str:
        sid = f"S{match.group(1)}"
        slot = sid_to_slot.get(sid)
        if isinstance(slot, str) and slot:
            return f"[{slot}]"
        return " "

    replaced = _BRACKET_CITE_RE.sub(_replace_bracket, text) if _has_cite_bracket(text) else text
    replaced = _NARRATIVE_CITE_RE.sub(_replace_narrative, replaced)
    return " ".join(replaced.split())


def _is_valid_secondary_author(author: str) -> bool:
    cleaned = " ".join(author.strip().split())
    if not cleaned or len(cleaned) > 160:
        return False
    if any(ch in cleaned for ch in "@[]();:?!0123456789"):
        return False
    base = _SECONDARY_ET_AL_TAIL_RE.sub("", cleaned).strip()
    if not base:
        return False
    tokens = base.split()
    has_name_word = False
    last_idx = len(tokens) - 1
    for idx, raw_tok in enumerate(tokens):
        if raw_tok.endswith(",") and idx == last_idx:
            return False
        tok = raw_tok.rstrip(",")
        if not tok:
            return False
        low = tok.casefold()
        if idx == 0:
            if (
                low in _SECONDARY_LEADING_PARTICLES
                and len(tokens) >= 2
                and not raw_tok.endswith(",")
            ):
                continue
            if _SECONDARY_NAME_TOKEN_RE.fullmatch(tok) is None:
                return False
            has_name_word = True
            continue
        if low in _SECONDARY_INTERIOR_CONNECTORS:
            if idx == last_idx or raw_tok.endswith(","):
                return False
            continue
        if _SECONDARY_NAME_TOKEN_RE.fullmatch(tok) is None:
            return False
        has_name_word = True
    return has_name_word


def _parse_secondary_part(part: str) -> tuple[str, str | None, str, str] | None:
    if "cited" not in part.casefold():
        return None
    halves = _CITED_IN_SEP_RE.split(part.strip())
    if len(halves) != 2:
        return None
    left, right = halves[0].strip(), halves[1].strip()
    if not left or not right:
        return None
    sep_idx = max(left.rfind(","), left.rfind("，"))
    if sep_idx < 0:
        return None
    author_raw, year_raw = left[:sep_idx], left[sep_idx + 1 :]
    primary_author = " ".join(author_raw.strip().split())
    primary_year = " ".join(year_raw.strip().split())
    if not _is_valid_secondary_author(primary_author):
        return None
    if _SECONDARY_YEAR_RE.fullmatch(primary_year) is None:
        return None
    item_match = _CITE_ITEM_EXACT_RE.fullmatch(right)
    if item_match is None:
        return None
    valid, norm_page = _resolve_cite_item_page(item_match)
    if not valid:
        return None
    return f"S{item_match.group(1)}", norm_page, primary_author, primary_year


def extract_citation_anchors(text: str) -> tuple[CitationAnchor, ...]:
    """Extract ordered CitationAnchors from bracketed and narrative @S# markers."""
    if "@S" not in text:
        return ()

    events: list[tuple[int, CitationAnchor]] = []
    chars: list[str] | None = None

    if _has_cite_bracket(text):
        for match in _BRACKET_CITE_RE.finditer(text):
            if not _is_cite_bracket_match(match):
                continue
            start, end = match.span()
            raw_bracket = match.group(0)
            inner = _bracket_match_inner(match)
            offset = 0
            for raw_part in _CITE_SEMI_RE.split(inner):
                part_start = start + 1 + offset
                offset += len(raw_part) + 1
                stripped_part = raw_part.strip()
                if not stripped_part:
                    continue
                secondary = _parse_secondary_part(stripped_part)
                if secondary is not None:
                    sid, page, primary_author, primary_year = secondary
                    events.append(
                        (
                            part_start,
                            CitationAnchor(
                                source_id=sid,
                                page=page,
                                raw_marker=raw_bracket,
                                primary_author=primary_author,
                                primary_year=primary_year,
                            ),
                        )
                    )
                    continue
                for item_match in _CITE_ITEM_RE.finditer(raw_part):
                    sid = f"S{item_match.group(1)}"
                    _valid, page = _resolve_cite_item_page(item_match)
                    events.append(
                        (
                            part_start + item_match.start(),
                            CitationAnchor(source_id=sid, page=page, raw_marker=raw_bracket),
                        )
                    )
            if chars is None:
                chars = list(text)
            for idx in range(start, end):
                chars[idx] = " "

    masked = "".join(chars) if chars is not None else text
    if "@S" in masked:
        for match in _NARRATIVE_CITE_RE.finditer(masked):
            sid = f"S{match.group(1)}"
            events.append(
                (
                    match.start(),
                    CitationAnchor(source_id=sid, page=None, raw_marker=match.group(0)),
                )
            )

    if len(events) > 1:
        events.sort(key=lambda pair: pair[0])
    return tuple(anchor for _, anchor in events)


def collect_visual_anchors(
    visual: VisualBlock,
    *,
    include_axes: bool = True,
) -> tuple[CitationAnchor, ...]:
    """Collect deduplicated ``@S#`` anchors across a visual block's text surfaces."""
    candidates: list[CitationAnchor] = [
        *visual.label_citations,
        *extract_citation_anchors(visual.label),
    ]
    extra_texts = (
        (visual.caption, visual.source_note, visual.x_label, visual.y_label)
        if include_axes
        else (visual.caption, visual.source_note)
    )
    for extra_text in extra_texts:
        if extra_text:
            candidates.extend(extract_citation_anchors(extra_text))
    for cell in visual.headers:
        if cell:
            candidates.extend(extract_citation_anchors(cell))
    for row in visual.rows:
        for cell in row:
            if cell:
                candidates.extend(extract_citation_anchors(cell))
    merged: list[CitationAnchor] = []
    seen: set[tuple[str, str | None, str | None, str | None]] = set()
    for anchor in candidates:
        key = (anchor.source_id, anchor.page, anchor.primary_author, anchor.primary_year)
        if key not in seen:
            seen.add(key)
            merged.append(anchor)
    return tuple(merged)


def collect_manuscript_cited_source_ids(manuscript: ManuscriptIR) -> tuple[str, ...]:
    """Collect distinct cited ``source_id`` values across headings, prose, and visuals in manuscript order."""
    cited: list[str] = []
    seen: set[str] = set()

    def _add(source_id: str) -> None:
        if source_id not in seen:
            seen.add(source_id)
            cited.append(source_id)

    for section in manuscript.sections:
        if section.heading:
            for anchor in extract_citation_anchors(section.heading):
                _add(anchor.source_id)
        for para in section.paragraphs:
            for unit in para:
                for anchor in unit.locked_citations:
                    _add(anchor.source_id)
                for anchor in extract_citation_anchors(unit.text):
                    _add(anchor.source_id)
        for visual in section.visuals:
            for anchor in collect_visual_anchors(visual, include_axes=True):
                _add(anchor.source_id)
    return tuple(cited)


def _is_abbreviation_period(text: str, dot_idx: int) -> bool:
    """Return True if the period at dot_idx belongs to an abbreviation, initial, or decimal."""
    if dot_idx > 0 and dot_idx + 1 < len(text):
        if text[dot_idx - 1].isdigit() and text[dot_idx + 1].isdigit():
            return True

    # Scan backwards with a tight bound to find the token immediately before dot_idx.
    min_start = max(0, dot_idx - 32)
    start = dot_idx - 1
    while start >= min_start and (text[start].isalpha() or text[start] == "."):
        start -= 1
    if (
        start < min_start
        and min_start > 0
        and (text[min_start - 1].isalpha() or text[min_start - 1] == ".")
    ):
        return False
    token = text[start + 1 : dot_idx]
    if not token:
        return False
    lowered = token.lower()
    if lowered in _ABBREVIATIONS:
        return True
    # Dotted initials/abbreviations like "e.g." or "U.S." or single capital initial "A."
    if len(token) == 1 and token.isupper():
        return True
    if "." in token and all(len(part) <= 2 for part in token.split(".") if part):
        return True
    # Two-word "et al."
    if lowered == "al":
        prev_end = start
        while prev_end >= 0 and text[prev_end].isspace():
            prev_end -= 1
        prev_start = prev_end
        while prev_start >= 0 and text[prev_start].isalpha():
            prev_start -= 1
        if text[prev_start + 1 : prev_end + 1].lower() == "et":
            return True
    return False


def split_sentences(paragraph: str) -> list[str]:
    """Deterministically split a paragraph into sentences without breaking abbreviations or citations."""
    text = " ".join(paragraph.strip().split())
    if not text:
        return []

    sentences: list[str] = []
    bracket_depth = 0
    seg_start = 0
    n = len(text)
    i = 0
    scan_search = _SENTENCE_SCAN_RE.search

    while i < n:
        hit = scan_search(text, i)
        if hit is None:
            break
        i = hit.start()
        ch = text[i]
        if ch == "[":
            bracket_depth += 1
            i += 1
            continue
        if ch == "]":
            bracket_depth = max(0, bracket_depth - 1)
            i += 1
            continue
        if ch in "［【（":
            cite_span = _BRACKET_CITE_RE.match(text, i)
            if cite_span is not None and _is_cite_bracket_match(cite_span):
                i = cite_span.end()
                continue
            i += 1
            continue

        if bracket_depth == 0:
            if ch == "." and _is_abbreviation_period(text, i):
                i += 1
                continue

            end = i + 1
            while end < n and text[end] in "\"'”’)]":
                end += 1

            # Must be followed by whitespace (or end of string) to split.
            if end < n and not text[end].isspace():
                i += 1
                continue

            next_idx = end
            while next_idx < n and text[next_idx].isspace():
                next_idx += 1

            if next_idx >= n:
                chunk = text[seg_start:end].strip()
                if chunk:
                    sentences.append(chunk)
                seg_start = n
                break

            # Keep a trailing bracketed citation [@S#...] attached to the sentence it cites.
            cite_match = _BRACKET_CITE_RE.match(text, next_idx)
            if cite_match is not None and _is_cite_bracket_match(cite_match):
                cite_end = cite_match.end()
                if cite_end < n and text[cite_end] in ".?!":
                    i = cite_end
                    continue
                after_cite = cite_end
                while after_cite < n and text[after_cite].isspace():
                    after_cite += 1
                if after_cite >= n:
                    chunk = text[seg_start:cite_end].strip()
                    if chunk:
                        sentences.append(chunk)
                    seg_start = n
                    break
                after_ch = text[after_cite]
                if after_ch.isupper() or after_ch.isdigit() or after_ch in "\"'“‘(@":
                    chunk = text[seg_start:cite_end].strip()
                    if chunk:
                        sentences.append(chunk)
                    seg_start = after_cite
                    i = after_cite
                    continue
                i = cite_end
                continue

            next_ch = text[next_idx]
            # Split if the next token looks like a sentence start (uppercase, quote, digit, @S, bracket).
            if next_ch.isupper() or next_ch.isdigit() or next_ch in "\"'“‘([@":
                chunk = text[seg_start:end].strip()
                if chunk:
                    sentences.append(chunk)
                seg_start = next_idx
                i = next_idx
                continue

            i = end
            continue

        i += 1

    if seg_start < n:
        tail = text[seg_start:].strip()
        if tail:
            sentences.append(tail)

    return sentences


def _strip_markers_raw(text: str) -> str:
    if "@S" not in text:
        return text
    cleaned = _BRACKET_CITE_RE.sub(_sub_bracket_cite, text) if _has_cite_bracket(text) else text
    return _NARRATIVE_CITE_RE.sub(" ", cleaned)


def _content_stems(text: str) -> set[str]:
    stripped = _strip_markers_raw(text)
    return {
        token[:5]
        for token in _STEM_WORD_RE.findall(stripped.lower())
        if len(token) >= 4 and token not in _STOPWORDS
    }


def _is_single_enclosing_quote(stripped: str, open_q: str, close_q: str) -> bool:
    if not stripped.startswith(open_q):
        return False
    end_idx: int | None = None
    if stripped.endswith(close_q):
        end_idx = len(stripped) - 1
    elif len(stripped) >= 3 and stripped[-1] in ".?!" and stripped[-2] == close_q:
        end_idx = len(stripped) - 2
    if end_idx is None or end_idx <= 1:
        return False
    return close_q not in stripped[1:end_idx]


def find_quote_spans(
    text: str,
    *,
    include_delimiters: bool = False,
    min_non_ws_chars: int = 0,
    max_spans: int | None = None,
) -> list[tuple[int, int]]:
    """Linear-time scan pairing straight and curly double quotes without cross-pairing.

    Returns inner ``(start, end)`` slice offsets by default; set
    ``include_delimiters=True`` for outer offsets including the quote characters.
    """
    if (
        not text
        or (max_spans is not None and max_spans <= 0)
        or ('"' not in text and "\u201c" not in text)
    ):
        return []
    spans: list[tuple[int, int]] = []
    pos = 0
    n = len(text)
    find = text.find
    q1 = find('"', 0)
    q2 = find("\u201c", 0)
    while pos < n and (max_spans is None or len(spans) < max_spans):
        if q1 != -1 and q1 < pos:
            q1 = find('"', pos)
        if q2 != -1 and q2 < pos:
            q2 = find("\u201c", pos)
        if q1 < 0:
            if q2 < 0:
                break
            open_pos = q2
            close_ch = "\u201d"
        elif q2 < 0 or q1 < q2:
            open_pos = q1
            close_ch = '"'
        else:
            open_pos = q2
            close_ch = "\u201d"
        close_pos = find(close_ch, open_pos + 1)
        if close_pos < 0:
            break
        if (
            min_non_ws_chars <= 0
            or sum(1 for ch in text[open_pos + 1 : close_pos] if not ch.isspace())
            >= min_non_ws_chars
        ):
            if include_delimiters:
                spans.append((open_pos, close_pos + 1))
            else:
                spans.append((open_pos + 1, close_pos))
        pos = close_pos + 1
    return spans


def _is_direct_quote_sentence(text: str) -> bool:
    if '"' not in text and "“" not in text:
        return False
    stripped = _TRAILING_PUNCT_SPACE_RE.sub(r"\1", strip_citation_markers(text).strip())
    if not stripped:
        return False
    # Entire sentence wrapped in a single uninterrupted quotation span.
    if _is_single_enclosing_quote(stripped, '"', '"') or _is_single_enclosing_quote(
        stripped, "“", "”"
    ):
        return True
    spans = find_quote_spans(stripped, include_delimiters=True)
    if len(spans) != 1:
        return False
    start, end = spans[0]
    quoted_chars = end - start
    if quoted_chars <= 0:
        return False
    # Trailing prose after the closing quote (outside parenthetical citations/punctuation)
    # makes this a mixed sentence rather than a pure direct-quote sentence.
    trailing = _PAREN_OR_BRACKET_RE.sub(" ", stripped[end:])
    if _WORD_RE.findall(trailing):
        return False
    leading = _PAREN_OR_BRACKET_RE.sub(" ", stripped[:start]).strip()
    effective_len = quoted_chars + len(leading)
    if effective_len <= 0 or (quoted_chars / effective_len) < 0.65:
        return False
    return len(_WORD_RE.findall(leading)) < 5


def _prepare_seed_candidates(
    seed_notes: Sequence[StudentSeedNote],
) -> list[tuple[StudentSeedNote, str, set[str]]]:
    prepared: list[tuple[StudentSeedNote, str, set[str]]] = []
    for seed in seed_notes:
        whole_stems = _content_stems(seed.raw_text)
        if whole_stems:
            prepared.append((seed, seed.raw_text, whole_stems))
        sub_sents = split_sentences(seed.raw_text)
        if len(sub_sents) >= 2:
            for sub in sub_sents:
                sub_stems = _content_stems(sub)
                if sub_stems:
                    prepared.append((seed, sub, sub_stems))
    return prepared


def _match_seed_note_prepared(
    sentence_text: str,
    prepared_seeds: Sequence[tuple[StudentSeedNote, str, set[str]]],
) -> tuple[SentenceOrigin, StudentSeedNote | None, str | None]:
    if _is_direct_quote_sentence(sentence_text):
        return "quote", None, None
    if not prepared_seeds:
        return "assistant", None, None

    stripped_lower = _strip_markers_raw(sentence_text).lower()
    sent_stems = {
        token[:5]
        for token in _STEM_WORD_RE.findall(stripped_lower)
        if len(token) >= 4 and token not in _STOPWORDS
    }
    if not sent_stems:
        return "assistant", None, None

    best_seed: StudentSeedNote | None = None
    best_text: str | None = None
    best_score = 0.0

    for seed, cand_text, seed_stems in prepared_seeds:
        if len(sent_stems) < 2 and len(seed_stems) >= 2:
            continue
        overlap = len(sent_stems.intersection(seed_stems))
        if overlap < 2 and len(seed_stems) >= 2:
            continue
        coverage = overlap / len(seed_stems)
        if coverage >= 0.45 and coverage > best_score:
            best_score = coverage
            best_seed = seed
            best_text = cand_text

    if best_seed is None or best_text is None:
        return "assistant", None, None

    if best_seed.kind == "complete_sentence":
        sent_words = _WORD_RE.findall(stripped_lower)
        seed_words = _WORD_RE.findall(_strip_markers_raw(best_text).lower())
        union = set(sent_words) | set(seed_words)
        jaccard = (len(set(sent_words) & set(seed_words)) / len(union)) if union else 0.0
        if jaccard >= 0.75:
            return "student_complete", best_seed, best_text
        return "student_repaired", best_seed, best_text
    if best_seed.kind == "rough_sentence":
        return "student_repaired", best_seed, best_text
    return "student_expanded", best_seed, best_text


def parse_paragraphs_to_section(
    section_id: str,
    heading: str,
    raw_paragraphs: Sequence[str],
    *,
    heading_locked: bool = False,
    seed_notes: Sequence[StudentSeedNote] = (),
    visuals: Sequence[VisualBlock] = (),
) -> SectionIR:
    """Deterministically parse pre-split paragraphs into a typed SectionIR."""
    section_seeds = [n for n in seed_notes if n.section_id == section_id] or list(seed_notes)
    prepared_seeds = _prepare_seed_candidates(section_seeds)
    paragraphs: list[tuple[SentenceUnit, ...]] = []

    for p_idx, raw_para in enumerate(raw_paragraphs, start=1):
        sentences = split_sentences(raw_para)
        if not sentences:
            continue
        units: list[SentenceUnit] = []
        for s_idx, sent_text in enumerate(sentences, start=1):
            anchors = extract_citation_anchors(sent_text)
            if prepared_seeds:
                origin, matched_seed, matched_text = _match_seed_note_prepared(
                    sent_text, prepared_seeds
                )
            elif '"' in sent_text or "“" in sent_text:
                origin = "quote" if _is_direct_quote_sentence(sent_text) else "assistant"
                matched_seed, matched_text = None, None
            else:
                origin, matched_seed, matched_text = "assistant", None, None
            units.append(
                SentenceUnit(
                    sentence_id=f"{section_id}.p{p_idx}.s{s_idx}",
                    text=sent_text,
                    origin=origin,
                    locked_citations=anchors,
                    source_note_id=matched_seed.note_id if matched_seed else None,
                    source_note_text=matched_text,
                )
            )
        if units:
            paragraphs.append(tuple(units))

    return SectionIR(
        section_id=section_id,
        heading=heading,
        heading_locked_by_outline=heading_locked,
        paragraphs=tuple(paragraphs),
        visuals=tuple(visuals),
    )


def parse_section_markdown(
    section_id: str,
    heading: str,
    body_markdown: str,
    *,
    heading_locked: bool = False,
    seed_notes: Sequence[StudentSeedNote] = (),
    visuals: Sequence[VisualBlock] = (),
) -> SectionIR:
    """Deterministically parse section Markdown into a typed SectionIR."""
    normalized = body_markdown.replace("\r\n", "\n").replace("\r", "\n").strip()
    raw_paragraphs = _BLANK_LINE_RE.split(normalized) if normalized else []
    return parse_paragraphs_to_section(
        section_id,
        heading,
        raw_paragraphs,
        heading_locked=heading_locked,
        seed_notes=seed_notes,
        visuals=visuals,
    )


def _render_visual_markdown(visual: VisualBlock) -> str:
    lines = [f"**{visual.label}**"]
    if visual.headers:
        lines.append("| " + " | ".join(visual.headers) + " |")
        lines.append("| " + " | ".join("---" for _ in visual.headers) + " |")
    for row in visual.rows:
        lines.append("| " + " | ".join(row) + " |")
    if visual.caption.strip():
        lines.append(f"*{visual.caption.strip()}*")
    if visual.source_note.strip():
        lines.append(visual.source_note.strip())
    return "\n".join(lines)


def manuscript_to_markdown(manuscript: ManuscriptIR) -> str:
    """Render a ManuscriptIR cleanly to canonical Markdown."""
    blocks: list[str] = []
    if manuscript.title.strip():
        blocks.append(f"# {manuscript.title.strip()}")

    for section in manuscript.sections:
        if section.heading.strip():
            blocks.append(f"## {section.heading.strip()}")
        for para in section.paragraphs:
            rendered = " ".join(unit.text.strip() for unit in para if unit.text.strip())
            if rendered:
                blocks.append(rendered)
        for visual in section.visuals:
            blocks.append(_render_visual_markdown(visual))

    return "\n\n".join(blocks)


def _coerce_visual_block(
    item: Mapping[str, Any],
    *,
    default_kind: VisualKind,
    index: int,
) -> VisualBlock:
    raw_kind = item.get("kind")
    kind: VisualKind = raw_kind if raw_kind in ("table", "figure") else default_kind
    raw_label = item.get("label")
    raw_title = item.get("title")
    if isinstance(raw_label, str) and raw_label.strip():
        label = raw_label.strip()
    elif isinstance(raw_title, str) and raw_title.strip():
        prefix = "Table" if kind == "table" else "Figure"
        number = item.get("number", index)
        label = f"{prefix} {number}. {raw_title.strip()}"
    else:
        prefix = "Table" if kind == "table" else "Figure"
        label = f"{prefix} {index}"

    visual_id = str(item.get("visual_id") or f"{kind}-{index}")

    raw_label_cites = item.get("label_citations")
    if isinstance(raw_label_cites, Sequence) and not isinstance(raw_label_cites, (str, bytes)):
        label_citations = tuple(
            c if isinstance(c, CitationAnchor) else CitationAnchor.from_dict(c)
            for c in raw_label_cites
        )
    else:
        label_citations = extract_citation_anchors(label)

    raw_headers = item.get("headers") or ()
    headers = (
        tuple(str(h) for h in raw_headers)
        if isinstance(raw_headers, Sequence) and not isinstance(raw_headers, (str, bytes))
        else ()
    )
    raw_rows = item.get("rows") or ()
    rows = (
        tuple(tuple(str(cell) for cell in row) for row in raw_rows)
        if isinstance(raw_rows, Sequence) and not isinstance(raw_rows, (str, bytes))
        else ()
    )
    raw_chart_type = item.get("chart_type")
    chart_type: Any = raw_chart_type.strip() if isinstance(raw_chart_type, str) else ""
    x_label = str(item.get("x_label") or "")
    y_label = str(item.get("y_label") or "")
    caption = str(item.get("caption") or "")
    source_note = str(item.get("source_note") or "")
    return VisualBlock(
        visual_id=visual_id,
        kind=kind,
        label=label,
        label_citations=label_citations,
        headers=headers,
        rows=rows,
        chart_type=chart_type,
        x_label=x_label,
        y_label=y_label,
        caption=caption,
        source_note=source_note,
    )


def pack_to_manuscript(
    sequence_id: str,
    pack: Mapping[str, Any],
    *,
    contract_sha256: str = "",
    evidence_sha256: str = "",
    revision: int = 1,
    seed_notes: Sequence[StudentSeedNote] = (),
) -> ManuscriptIR:
    """Convert an existing essay-writer pack dict into a typed ManuscriptIR."""
    if not isinstance(pack, Mapping):
        raise TypeError(f"pack must be a mapping, got {type(pack).__name__}")

    raw_title = pack.get("title")
    if not isinstance(raw_title, str) or not raw_title.strip():
        raw_assessment = pack.get("assessment")
        title = raw_assessment.strip() if isinstance(raw_assessment, str) else ""
    else:
        title = raw_title.strip()

    parsed_seeds: list[StudentSeedNote] = list(seed_notes)
    if not parsed_seeds:
        raw_pack_seeds = pack.get("seed_notes")
        if isinstance(raw_pack_seeds, Sequence) and not isinstance(raw_pack_seeds, (str, bytes)):
            for item in raw_pack_seeds:
                if isinstance(item, StudentSeedNote):
                    parsed_seeds.append(item)
                elif isinstance(item, Mapping):
                    parsed_seeds.append(StudentSeedNote.from_dict(item))

    raw_sections = pack.get("sections") or ()
    if not isinstance(raw_sections, Sequence) or isinstance(raw_sections, (str, bytes)):
        raise TypeError("pack['sections'] must be a sequence")

    section_specs: list[tuple[str, str, str, bool, list[VisualBlock]]] = []
    section_index_by_id: dict[str, int] = {}
    section_index_by_heading: dict[str, int] = {}

    for idx, raw_sec in enumerate(raw_sections, start=1):
        if not isinstance(raw_sec, Mapping):
            raise TypeError(f"pack['sections'][{idx - 1}] must be a mapping")
        sec_id = str(raw_sec.get("section_id") or f"sec-{idx}")
        heading = str(raw_sec.get("heading") or "")
        body = str(raw_sec.get("body") or "")
        locked = bool(raw_sec.get("heading_locked_by_outline", False))
        sec_visuals: list[VisualBlock] = []
        raw_sec_visuals = raw_sec.get("visuals")
        if isinstance(raw_sec_visuals, Sequence) and not isinstance(raw_sec_visuals, (str, bytes)):
            for v_idx, v_item in enumerate(raw_sec_visuals, start=1):
                if isinstance(v_item, VisualBlock):
                    sec_visuals.append(v_item)
                elif isinstance(v_item, Mapping):
                    sec_visuals.append(
                        _coerce_visual_block(v_item, default_kind="table", index=v_idx)
                    )
        section_index_by_id[sec_id] = len(section_specs)
        if heading.strip():
            section_index_by_heading[heading.strip().casefold()] = len(section_specs)
        section_specs.append((sec_id, heading, body, locked, sec_visuals))

    # Attach top-level legacy tables/figures if not already embedded inside sections.
    seen_visual_ids = {v.visual_id for _, _, _, _, sec_vis in section_specs for v in sec_vis}
    visual_groups: tuple[tuple[str, VisualKind], ...] = (("tables", "table"), ("figures", "figure"))
    for key, default_kind in visual_groups:
        raw_items = pack.get(key)
        if not isinstance(raw_items, Sequence) or isinstance(raw_items, (str, bytes)):
            continue
        for idx, item in enumerate(raw_items, start=1):
            if not isinstance(item, Mapping):
                continue
            visual = _coerce_visual_block(item, default_kind=default_kind, index=idx)
            if visual.visual_id in seen_visual_ids:
                continue
            seen_visual_ids.add(visual.visual_id)
            target_idx: int | None = None
            raw_target_id = item.get("section_id")
            if isinstance(raw_target_id, str) and raw_target_id in section_index_by_id:
                target_idx = section_index_by_id[raw_target_id]
            else:
                raw_after = item.get("after_section") or item.get("section")
                if isinstance(raw_after, str):
                    target_idx = section_index_by_heading.get(raw_after.strip().casefold())
            if target_idx is None:
                if not section_specs:
                    section_specs.append(("sec-1", "", "", False, []))
                target_idx = len(section_specs) - 1
            section_specs[target_idx][4].append(visual)

    sections = tuple(
        parse_section_markdown(
            sec_id,
            heading,
            body,
            heading_locked=locked,
            seed_notes=[s for s in parsed_seeds if s.section_id == sec_id],
            visuals=sec_visuals,
        )
        for sec_id, heading, body, locked, sec_visuals in section_specs
    )

    raw_rejected = pack.get("rejected_source_ids") or ()
    rejected_ids = tuple(str(sid) for sid in raw_rejected)

    return ManuscriptIR(
        sequence_id=sequence_id,
        revision=revision,
        contract_sha256=contract_sha256,
        evidence_sha256=evidence_sha256,
        title=title,
        sections=sections,
        rejected_source_ids=rejected_ids,
        seed_notes=tuple(parsed_seeds),
    )


def manuscript_to_pack(
    manuscript: ManuscriptIR,
    *,
    referencing_style: str | None = None,
) -> dict[str, Any]:
    """Convert a ManuscriptIR back into a legacy-compatible essay-writer pack dict."""
    sections_out: list[dict[str, Any]] = []
    tables_out: list[dict[str, Any]] = []
    figures_out: list[dict[str, Any]] = []

    for sec in manuscript.sections:
        body = "\n\n".join(
            " ".join(unit.text.strip() for unit in para if unit.text.strip())
            for para in sec.paragraphs
            if para
        )
        visuals_out = [v.to_dict() for v in sec.visuals]
        sections_out.append(
            {
                "section_id": sec.section_id,
                "heading": sec.heading,
                "heading_locked_by_outline": sec.heading_locked_by_outline,
                "body": body,
                "visuals": visuals_out,
            }
        )
        for visual in sec.visuals:
            entry: dict[str, Any] = {
                "visual_id": visual.visual_id,
                "section_id": sec.section_id,
                "kind": visual.kind,
                "label": visual.label,
                "title": visual.label,
                "label_citations": [c.to_dict() for c in visual.label_citations],
            }
            if visual.headers:
                entry["headers"] = list(visual.headers)
            if visual.rows:
                entry["rows"] = [list(r) for r in visual.rows]
            if visual.chart_type:
                entry["chart_type"] = visual.chart_type
            if visual.x_label:
                entry["x_label"] = visual.x_label
            if visual.y_label:
                entry["y_label"] = visual.y_label
            if visual.caption:
                entry["caption"] = visual.caption
            if visual.source_note:
                entry["source_note"] = visual.source_note
            if visual.kind == "table":
                tables_out.append(entry)
            else:
                figures_out.append(entry)

    pack: dict[str, Any] = {
        "sequence_id": manuscript.sequence_id,
        "revision": manuscript.revision,
        "ir_sha256": manuscript.ir_sha256,
        "title": manuscript.title,
        "sections": sections_out,
        "tables": tables_out,
        "figures": figures_out,
        "rejected_source_ids": list(manuscript.rejected_source_ids),
        "seed_notes": [seed.to_dict() for seed in manuscript.seed_notes],
    }
    if referencing_style is not None:
        pack["referencing_style"] = normalize_referencing_style(referencing_style)
    return pack
