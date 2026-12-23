"""Per-page printed folio extraction and repeated edge header/footer stripping."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from essay_writer.citations.pdf_grounding_helpers import (
    is_bare_roman_front_matter,
    repeated_edge_skeletons_for_pages,
    select_edge_line_indices,
)
from essay_writer.domain.manuscript_codec import parse_roman_page

YEAR_TOKEN_RE = re.compile(r"^(?:1[6-9]\d{2}|20\d{2})$")

_EDGE_DIGITS_RE = re.compile(r"\d+")
_EDGE_DASHES_TRANS = str.maketrans("\u2010\u2011\u2012\u2013\u2014\u2212", "------")
_MAX_EDGE_HEADER_CHARS = 200


def _edge_line_skeleton(line: str) -> str:
    cleaned = " ".join(line.translate(_EDGE_DASHES_TRANS).split()).casefold()
    if not cleaned:
        return ""
    return _EDGE_DIGITS_RE.sub("#", cleaned)


def _is_standalone_edge_folio(line: str, printed_set: frozenset[str]) -> bool:
    token = " ".join(line.split()).strip(" -\u2013\u2014[]()|")
    if not token or len(token) > 12:
        return False
    if printed_set:
        return token in printed_set or token.casefold() in printed_set
    return (token.isascii() and token.isdigit()) or parse_roman_page(token) is not None


def strip_repeated_edge_headers_per_page(
    page_texts: Sequence[str],
    *,
    printed_pages: Sequence[str] = (),
) -> list[str]:
    """Return 1:1 per-page texts with repeated page-edge headers/footers and edge folios stripped."""
    if len(page_texts) < 2:
        return list(page_texts)

    printed_set = frozenset(p.strip() for p in printed_pages if isinstance(p, str) and p.strip())
    page_lines: list[list[str]] = [page.splitlines() for page in page_texts]
    edge_sets: list[set[int]] = []
    folio_pages: set[int] = set()

    for page_idx, lines in enumerate(page_lines):
        edges = select_edge_line_indices(lines)
        edge_sets.append(edges)
        for idx in edges:
            raw = lines[idx].strip()
            if not raw or len(raw) > _MAX_EDGE_HEADER_CHARS:
                continue
            if _is_standalone_edge_folio(raw, printed_set):
                folio_pages.add(page_idx)

    repeated_skeletons, strip_folios = repeated_edge_skeletons_for_pages(
        page_lines,
        edge_sets,
        skeleton_fn=_edge_line_skeleton,
        folio_pages=folio_pages,
        printed_set=printed_set,
        max_edge_chars=_MAX_EDGE_HEADER_CHARS,
    )
    if not repeated_skeletons and not strip_folios:
        return list(page_texts)

    cleaned_pages: list[str] = []
    for lines, edges in zip(page_lines, edge_sets, strict=True):
        kept: list[str] = []
        for idx, ln in enumerate(lines):
            if idx in edges:
                raw = ln.strip()
                if raw and len(raw) <= _MAX_EDGE_HEADER_CHARS:
                    if strip_folios and _is_standalone_edge_folio(raw, printed_set):
                        continue
                    skel = _edge_line_skeleton(raw)
                    if skel in repeated_skeletons:
                        continue
            kept.append(ln)
        cleaned_pages.append("\n".join(kept))
    return cleaned_pages


def strip_repeated_edge_headers(
    page_texts: Sequence[str],
    *,
    printed_pages: Sequence[str] = (),
) -> str:
    """Strip repeated page-edge running headers/footers and edge folios across >= 3 pages.

    Inspects ONLY the top 2 and bottom 2 non-empty lines of each page (never interior body lines).
    An edge line is stripped ONLY when its digit-skeleton repeats on >= 3 distinct pages, or when
    it is a standalone verified printed folio on an edge line and at least 3 pages carry edge folios.
    """
    cleaned_pages = strip_repeated_edge_headers_per_page(
        page_texts,
        printed_pages=printed_pages,
    )
    return "\n".join(page for page in cleaned_pages if page.strip())


_MAX_EDGE_LINE_CHARS = 512
_PAGE_OF = re.compile(r"^\s*+page\s++([1-9]\d{0,3})\s++of\s++([1-9]\d{0,3})\s*+$", re.IGNORECASE)
_BARE_PAGE_OF = re.compile(r"^\s*+([1-9]\d{0,3})\s++of\s++([1-9]\d{0,3})\s*+$", re.IGNORECASE)
_EDGE_PAGE_OF = re.compile(
    r"(?:^|\s{2,}+|\t|\s*+[|·•—–-]\s*+)(?:page\s++)?([1-9]\d{0,3})\s++of\s++([1-9]\d{0,3})\s*+$",
    re.IGNORECASE,
)
_EDGE_LEADING_PAGE_OF = re.compile(
    r"^\s*+(?:page\s++)?([1-9]\d{0,3})\s++of\s++([1-9]\d{0,3})(?:\s{2,}+|\t|\s*+[|·•—–-]\s*+)\S",
    re.IGNORECASE,
)
_EDGE_EXPLICIT_PAGE_OF = re.compile(
    r"\bpage\s++([1-9]\d{0,3})\s++of\s++([1-9]\d{0,3})\s*+$",
    re.IGNORECASE,
)
_EDGE_INLINE_EXPLICIT_PAGE_OF = re.compile(
    r"\bpage[ \t]*+([1-9]\d{0,3})[ \t]*+of[ \t]*+([1-9]\d{0,3})(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_ALL_N_OF_M = re.compile(
    r"(?<!\d)(?P<page>[1-9]\d{0,3})[ \t]++of[ \t]++(?P<total>[1-9]\d{0,3})(?!\d)",
    re.IGNORECASE,
)
_EDGE_INSTITUTIONAL_PAGE = re.compile(
    r"^page[ \t]++(?P<folio>[1-9]\d{0,3}|[ivxlc]{1,9})(?=$|[ \t]|[|·•—–])(?P<rest>.*)$",
    re.IGNORECASE,
)
_PAGE_HEADER_STRONG_DELIM = re.compile(r"^(?:[ \t]{2,}+|\t|[ \t]*+[|·•—–][ \t]*+)")
_PAGE_HEADER_REPORT_ID = re.compile(r"^[A-Z]{2,12}(?:-[A-Z0-9]{1,16}){1,4}$")
_PAGE_HEADER_ABBREV_DOT = re.compile(
    r"(?:\b(?:[A-Z]|al|Inc|Ltd|Co|Dept|Corp|Gov|No|Vol|Ed|Rev)\.$)"
)
_PAGE_HEADER_MINOR_WORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "as",
        "at",
        "by",
        "for",
        "from",
        "in",
        "of",
        "on",
        "or",
        "per",
        "the",
        "to",
        "with",
    }
)
_PAGE_RANGE_CUE = re.compile(r"(?<!\d)([1-9]\d{0,4})[ \t]*+[–—-][ \t]*+([1-9]\d{0,4})(?!\d)")
_EDGE_RUNNING_PAGE_OF = re.compile(
    r"^(?P<prefix>[^\n]{1,480}?)\s++([1-9]\d{0,3})\s++of\s++([1-9]\d{0,3})\s*+$",
    re.IGNORECASE,
)
_STANDALONE_SLASH_PAGE_OF = re.compile(
    r"^[ \t]*+(?:page[ \t]++)?([1-9]\d{0,3})[ \t]*+/[ \t]*+([1-9]\d{0,3})[ \t]*+$",
    re.IGNORECASE,
)
_EDGE_SLASH_PAGE_OF = re.compile(r"(?<![\w/])([1-9]\d{0,3})[ \t]*+/[ \t]*+([1-9]\d{0,3})[ \t]*+$")
_EDGE_LEADING_SLASH_PAGE_OF = re.compile(
    r"^[ \t]*+(?:page[ \t]++)?([1-9]\d{0,3})[ \t]*+/[ \t]*+([1-9]\d{0,3})"
    r"(?:[ \t]{2,}+|\t|[ \t]*+[|·•—–-][ \t]*+)\S",
    re.IGNORECASE,
)
_PUBLISHER_BANNER_CUE = re.compile(
    r"(?:doi\.org|\bdoi\b|\b10\.\d{4,9}/|https?://|\||\bpage\b)",
    re.IGNORECASE,
)
_EDGE_ACM_LEADING = re.compile(r"^([1-9]\d{0,3}):([1-9]\d{0,3})[ \t]++[A-Z]")
_ACM_DOWNLOAD_BANNER_RE = re.compile(
    r"(?i)(?:"
    r"^(?:view\s+the\s+article\s+online|this\s+content\s+was\s+downloaded|"
    r"content\s+from\s+this\s+work|downloaded\b|accessed\b|terms\b|https?://|doi\s*:)"
    r"|\bdownloaded\s+(?:from|on|via|by|\d)"
    r"|\bdownloaded\s*:"
    r"|\blast\s+accessed\b"
    r"|\baccessed\s+(?:on|via|at|from|:|\d)"
    r"|\bretrieved\s+(?:from|\d)"
    r"|\bretrieved\s*:"
    r"|https?://"
    r")"
)
_ACM_FOLIO_TOKEN = re.compile(r"([1-9]\d{0,3}):([1-9]\d{0,3})")
_MARGIN_LINE_NUM = re.compile(r"^\d{1,4}\t+\S")
_EDGE_PAGE_LABEL = re.compile(
    r"^(?:page\s+|p\.\s*|[-–—]\s*)([1-9]\d{0,3}|[ivxlc]{1,9})(?:\s*[-–—])?$",
    re.IGNORECASE,
)
_EDGE_BRACKET_FOLIO = re.compile(r"^\[\s*+([1-9]\d{0,3})\s*+\]$")
_EDGE_LEADING_DELIM = re.compile(r"^([1-9]\d{0,3})(?:\s{2,}+|\t|\s*+[|·•—–]\s*+)\S")
_EDGE_TRAILING_DELIM = re.compile(
    r"(?P<before>\S[^\n]{0,200}?)(?P<delim>\s{2,}+|\t|\s*+[|·•—–]\s*+)(?P<num>[1-9]\d{0,3})$"
)
_EDGE_LEADING_SPACE = re.compile(r"^([1-9]\d{0,3}) ([A-Z](?:\.|[A-Za-z'’\-]+))")
_EDGE_TRAILING_SPACE = re.compile(
    r"(?<![A-Za-z'’.\-])(?P<prev>[A-Za-z][A-Za-z'’.\-]{0,80})\s++(?P<num>[1-9]\d{0,3})$"
)
_TRAILING_DIGIT_PREV = re.compile(r"^(?:\d{1,4}|\(\d{4}\)|\d{1,4}\(\d{1,3}\))$")
_TABLE_ROW_HEAD_STOP = frozenset({"table", "figure", "fig", "chart", "box", "exhibit"})
_MONTH_WORDS = frozenset(
    {
        "january",
        "february",
        "march",
        "april",
        "may",
        "june",
        "july",
        "august",
        "september",
        "october",
        "november",
        "december",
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
_NON_FOLIO_BEFORE = _MONTH_WORDS | frozenset(
    {
        "vol",
        "volume",
        "no",
        "nr",
        "issue",
        "table",
        "fig",
        "figure",
        "section",
        "chapter",
        "part",
        "paper",
        "article",
        "study",
        "case",
        "model",
        "group",
        "stage",
        "step",
        "phase",
        "level",
        "type",
        "tier",
        "grade",
        "item",
        "test",
        "run",
        "version",
        "v",
        "eq",
        "equation",
        "appendix",
        "note",
        "box",
        "panel",
        "exhibit",
        "chart",
        "map",
        "graph",
        "copyright",
        "©",
        "issn",
        "isbn",
        "doi",
        "pp",
        "p",
    }
)
_NON_FOLIO_AFTER = _MONTH_WORDS | frozenset(
    {
        "introduction",
        "abstract",
        "background",
        "methods",
        "methodology",
        "results",
        "discussion",
        "conclusion",
        "conclusions",
        "references",
        "acknowledgements",
        "acknowledgments",
        "appendix",
        "summary",
        "overview",
        "table",
        "figure",
        "fig",
        "section",
        "chapter",
        "part",
    }
)
_ACM_NON_FOLIO_BEFORE = _MONTH_WORDS | frozenset(
    {
        "at",
        "time",
        "utc",
        "gmt",
        "am",
        "pm",
        "ratio",
        "scale",
        "odds",
        "clock",
        "chapter",
        "section",
        "doi",
        "issn",
        "isbn",
        "copyright",
        "©",
    }
)
_SLASH_CONTEXT_BLOCK = frozenset(
    {
        "ratio",
        "scale",
        "odds",
        "published",
        "accepted",
        "received",
        "revised",
        "updated",
        "dated",
        "submitted",
    }
)
_SLASH_NON_FOLIO_BEFORE = _NON_FOLIO_BEFORE | _SLASH_CONTEXT_BLOCK
_SLASH_SEGMENT_SEP = re.compile(r"[|—–•·;\t]")
_SENTENCE_CASE_NON_FOLIO_BEFORE = frozenset(
    {
        "of",
        "in",
        "to",
        "for",
        "by",
        "on",
        "at",
        "from",
        "with",
        "and",
        "or",
        "as",
        "per",
        "the",
        "a",
        "an",
        "is",
        "are",
        "was",
        "were",
        "be",
        "has",
        "have",
        "had",
        "not",
        "no",
        "than",
        "about",
        "over",
        "under",
        "between",
    }
)
_N_OF_M_TAIL = re.compile(r"(?i)\b\d+\s+of\s+\d+\s*$")
_BARE_FOLIO_TOKEN = re.compile(r"[1-9]\d{0,3}")
_MIN_MARGIN_LINE_NUMBERS = 3


@dataclass(frozen=True)
class PageLineLayout:
    lines: list[str]
    margin_indices: set[int]
    has_margin_line_numbers: bool
    edge_indices: set[int]
    page_of_edge_indices: set[int]


@dataclass(frozen=True)
class RawPageFolios:
    structured: list[str] | None
    edge_hits: list[str]
    body_hits: list[str]
    soft_tokens: set[str]


def _valid_page_of(page_str: str, total_str: str) -> str | None:
    page_num = int(page_str)
    total_num = int(total_str)
    if 1 <= page_num <= total_num and total_num >= 2:
        return str(page_num)
    return None


def _valid_slash_page_of(
    page_str: str,
    total_str: str,
    *,
    total_pages: int | None,
    expected_page: int | None = None,
) -> str | None:
    """Validate 'N / M' or 'N/M' strictly against the PDF's exact page count."""
    if total_pages is None or total_pages < 2:
        return None
    page_num = int(page_str)
    total_num = int(total_str)
    if total_num != total_pages or not (1 <= page_num <= total_num):
        return None
    if expected_page is not None and page_num != expected_page:
        return None
    return str(page_num)


def _valid_acm_folio(
    article_str: str,
    page_str: str,
    *,
    total_pages: int | None,
) -> str | None:
    """Validate an ACM '<article>:<page>' folio, rejecting year:page cites and out-of-range pages."""
    if YEAR_TOKEN_RE.fullmatch(article_str):
        return None
    page_num = int(page_str)
    if page_num < 1:
        return None
    if total_pages is not None and page_num > total_pages:
        return None
    return str(page_num)


def _slash_prefix_allowed(prefix: str) -> bool:
    stripped = prefix.strip()
    if not stripped:
        return True
    trailing_segment = _SLASH_SEGMENT_SEP.split(stripped)[-1].strip()
    if not trailing_segment:
        return True
    tokens = trailing_segment.split()
    prev = tokens[-1].rstrip(".,:;)").casefold()
    if not prev or prev in {"page", "p"}:
        return True
    if prev in _SLASH_NON_FOLIO_BEFORE or prev.endswith(("©", "(c)")):
        return False
    recent = [tok.rstrip(".,:;)").casefold() for tok in tokens[-3:]]
    return not any(tok in _SLASH_CONTEXT_BLOCK for tok in recent)


def _extract_inline_page_of(
    prefix: str,
    *,
    total_pages: int | None,
    page_idx: int | None = None,
) -> str | None:
    """Return N from an explicit 'Page N of M' cue inside a merged or squeezed edge header."""
    if total_pages is None or total_pages < 2:
        return None
    hits: list[int] = []
    for match in _EDGE_INLINE_EXPLICIT_PAGE_OF.finditer(prefix):
        page_num = int(match.group(1))
        total_num = int(match.group(2))
        if total_num != total_pages or not (1 <= page_num <= total_num):
            continue
        before = prefix[: match.start()].rstrip()
        if match.group(0)[0] == "p" and before:
            prev_tok = before.split()[-1].rstrip(",.;:")
            if prev_tok and prev_tok[0].islower() and prev_tok.casefold() != "al":
                continue
        hits.append(page_num)
    if not hits:
        return None
    if page_idx is not None and (page_idx + 1) in hits:
        return str(page_idx + 1)
    return str(hits[0])


def _extract_multi_page_of(
    line: str,
    *,
    total_pages: int | None,
    page_idx: int | None = None,
) -> str | None:
    """When an edge line has multiple 'N of M' spans, prefer the one with M == total_pages."""
    if total_pages is None or total_pages < 2:
        return None
    matches = list(_ALL_N_OF_M.finditer(line))
    if len(matches) < 2:
        return None
    exact_hits: list[int] = []
    for match in matches:
        page_num = int(match.group("page"))
        total_num = int(match.group("total"))
        if total_num != total_pages or not (1 <= page_num <= total_num):
            continue
        before = line[: match.start()]
        before_stripped = before.rstrip()
        is_explicit_page = False
        if before_stripped:
            prev_tok_raw = before_stripped.split()[-1]
            prev = prev_tok_raw.rstrip(",.;:)")
            prev_clean = prev.casefold()
            if prev_clean == "page":
                is_explicit_page = True
                before_page = before_stripped[: len(before_stripped) - len(prev_tok_raw)].rstrip()
                if prev_tok_raw[0] == "p" and before_page:
                    prior = before_page.split()[-1].rstrip(",.;:")
                    if prior and prior[0].islower() and prior.casefold() != "al":
                        continue
            elif not (
                before.endswith(("  ", "\t"))
                or before_stripped[-1] in "|·•—–-"
                or (
                    prev
                    and prev_clean not in _NON_FOLIO_BEFORE
                    and not prev_clean.endswith(("©", "(c)"))
                    and (prev[-1].isdigit() or prev[0].isupper() or prev_clean == "al")
                )
            ):
                continue
        after = line[match.end() :].lstrip()
        if after and after[0].islower() and not is_explicit_page:
            continue
        exact_hits.append(page_num)
    if not exact_hits:
        return None
    if page_idx is not None and (page_idx + 1) in exact_hits:
        return str(page_idx + 1)
    return str(exact_hits[0])


def _extract_institutional_page_header(line: str) -> tuple[str, bool] | None:
    """Extract folio from leading edge 'Page <N> ...' or 'Page <roman> ...' headers.

    Returns ``(folio, is_strong)`` where ``is_strong`` is True for standalone labels,
    delimiter-separated headers, report-code headers (e.g. ``GAO-24-106185``), or
    title-case running heads, and False for weaker candidates requiring sequential
    confirmation across pages. Ordinary prose sentences are rejected.
    """
    if len(line) > _MAX_EDGE_LINE_CHARS:
        return None
    match = _EDGE_INSTITUTIONAL_PAGE.match(line)
    if match is None:
        return None
    folio = match.group("folio")
    if not folio.isdigit():
        if not folio.islower() or parse_roman_page(folio) is None:
            return None
    rest = match.group("rest")
    rest_stripped = rest.strip()
    if not rest_stripped:
        return folio, True
    if re.match(r"^of\b", rest_stripped, re.IGNORECASE):
        return None
    has_strong_delim = _PAGE_HEADER_STRONG_DELIM.match(rest) is not None
    tail = rest_stripped.lstrip("|·•—–").strip()
    if not tail:
        return folio, True
    if tail[0] in ",:;":
        return None
    words = tail.split()
    first_word = words[0]
    if not first_word or first_word[0].islower():
        return None
    if tail.endswith((".", "!", "?")) and _PAGE_HEADER_ABBREV_DOT.search(tail) is None:
        return None
    first_clean = first_word.strip("()[].,")
    is_report_id = bool(
        _PAGE_HEADER_REPORT_ID.fullmatch(first_clean)
        or (
            first_clean.isupper()
            and len(first_clean) >= 2
            and any(ch.isalpha() for ch in first_clean)
        )
    )
    if has_strong_delim or is_report_id:
        return folio, True
    content_words = [
        cleaned
        for word in words
        if (cleaned := word.strip("()[].,;:"))
        and cleaned.casefold() not in _PAGE_HEADER_MINOR_WORDS
    ]
    if content_words and all(w[0].isupper() or w[0].isdigit() for w in content_words):
        return folio, True
    return folio, False


def page_range_starts_with(text: str, start_num: int) -> bool:
    """True when ``text`` contains a bibliographic page-range cue starting at ``start_num``."""
    if start_num < 1 or not text:
        return False
    for match in _PAGE_RANGE_CUE.finditer(text[:4096]):
        lo = int(match.group(1))
        hi = int(match.group(2))
        if lo == start_num and lo < hi and (hi - lo) <= 2000:
            return True
    return False


def _extract_non_edge_page_of(
    line: str,
    *,
    total_pages: int | None,
    page_idx: int | None,
) -> str | None:
    if total_pages is None or total_pages < 2 or page_idx is None:
        return None
    expected_page = page_idx + 1
    standalone_slash = _STANDALONE_SLASH_PAGE_OF.match(line)
    if standalone_slash is not None:
        return _valid_slash_page_of(
            standalone_slash.group(1),
            standalone_slash.group(2),
            total_pages=total_pages,
            expected_page=expected_page,
        )
    if _PUBLISHER_BANNER_CUE.search(line):
        banner_slash = _EDGE_SLASH_PAGE_OF.search(line)
        if banner_slash is not None and _slash_prefix_allowed(line[: banner_slash.start()]):
            return _valid_slash_page_of(
                banner_slash.group(1),
                banner_slash.group(2),
                total_pages=total_pages,
                expected_page=expected_page,
            )
    return None


def _extract_edge_n_of_m(
    line: str,
    *,
    total_pages: int | None,
    page_idx: int | None,
) -> str | None:
    bare = _BARE_PAGE_OF.match(line)
    if bare is not None:
        return _valid_page_of(bare.group(1), bare.group(2))
    multi_exact = _extract_multi_page_of(line, total_pages=total_pages, page_idx=page_idx)
    if multi_exact is not None:
        return multi_exact
    edge_tail = _EDGE_PAGE_OF.search(line)
    if edge_tail is not None:
        return _valid_page_of(edge_tail.group(1), edge_tail.group(2))
    edge_lead = _EDGE_LEADING_PAGE_OF.match(line)
    if edge_lead is not None:
        return _valid_page_of(edge_lead.group(1), edge_lead.group(2))
    explicit_tail = _EDGE_EXPLICIT_PAGE_OF.search(line)
    if explicit_tail is not None:
        return _valid_page_of(explicit_tail.group(1), explicit_tail.group(2))
    running = _EDGE_RUNNING_PAGE_OF.match(line)
    if running is not None:
        candidate = _valid_page_of(running.group(2), running.group(3))
        if candidate is not None:
            prefix_tokens = running.group("prefix").split()
            prev = prefix_tokens[-1].rstrip(",.;:)") if prefix_tokens else ""
            prev_clean = prev.casefold()
            if (
                prev
                and prev_clean not in _NON_FOLIO_BEFORE
                and not prev_clean.endswith(("©", "(c)"))
            ):
                if prev[-1].isdigit() or prev[0].isupper() or prev_clean == "al":
                    return candidate
    return _extract_inline_page_of(line, total_pages=total_pages, page_idx=page_idx)


def _extract_edge_slash_page_of(line: str, *, total_pages: int | None) -> str | None:
    if total_pages is None or total_pages < 2:
        return None
    standalone_slash = _STANDALONE_SLASH_PAGE_OF.match(line)
    if standalone_slash is not None:
        return _valid_slash_page_of(
            standalone_slash.group(1),
            standalone_slash.group(2),
            total_pages=total_pages,
        )
    lead_slash = _EDGE_LEADING_SLASH_PAGE_OF.match(line)
    if lead_slash is not None:
        return _valid_slash_page_of(
            lead_slash.group(1),
            lead_slash.group(2),
            total_pages=total_pages,
        )
    tail_slash = _EDGE_SLASH_PAGE_OF.search(line)
    if tail_slash is not None and _slash_prefix_allowed(line[: tail_slash.start()]):
        return _valid_slash_page_of(
            tail_slash.group(1),
            tail_slash.group(2),
            total_pages=total_pages,
        )
    return None


def extract_page_of(
    line: str,
    *,
    is_edge: bool,
    total_pages: int | None = None,
    page_idx: int | None = None,
) -> str | None:
    """Return N from a valid 'N of M', 'Page N of M', or exact-total 'N / M' folio indicator."""
    explicit_standalone = _PAGE_OF.match(line)
    if explicit_standalone is not None:
        return _valid_page_of(explicit_standalone.group(1), explicit_standalone.group(2))
    if len(line) > _MAX_EDGE_LINE_CHARS:
        if is_edge:
            prefix = line[:_MAX_EDGE_LINE_CHARS]
            inline_hit = _extract_inline_page_of(
                prefix,
                total_pages=total_pages,
                page_idx=page_idx,
            )
            if inline_hit is not None:
                return inline_hit
            return _extract_multi_page_of(
                prefix,
                total_pages=total_pages,
                page_idx=page_idx,
            )
        return None
    if not is_edge:
        return _extract_non_edge_page_of(line, total_pages=total_pages, page_idx=page_idx)
    edge_n_of_m = _extract_edge_n_of_m(line, total_pages=total_pages, page_idx=page_idx)
    if edge_n_of_m is not None:
        return edge_n_of_m
    return _extract_edge_slash_page_of(line, total_pages=total_pages)


def extract_acm_edge_folio(line: str, *, total_pages: int | None = None) -> str | None:
    """Return page N from an ACM edge running head ('1:2 Author' or 'Running Title 111:3')."""
    if len(line) > _MAX_EDGE_LINE_CHARS:
        return None
    lead_acm = _EDGE_ACM_LEADING.match(line)
    if lead_acm is not None:
        return _valid_acm_folio(lead_acm.group(1), lead_acm.group(2), total_pages=total_pages)
    stripped = line.rstrip(" \t")
    parts = stripped.rsplit(None, 1)
    if len(parts) == 2:
        before, tail = parts[0].strip(), parts[1]
        trail_acm = _ACM_FOLIO_TOKEN.fullmatch(tail)
        if trail_acm is not None and before and _ACM_DOWNLOAD_BANNER_RE.search(before) is None:
            prev_tokens = before.split()
            prev = prev_tokens[-1].rstrip(".,:;)") if prev_tokens else ""
            prev_clean = prev.casefold()
            if (
                prev
                and prev_clean not in _ACM_NON_FOLIO_BEFORE
                and not prev_clean.endswith(("©", "(c)"))
            ):
                return _valid_acm_folio(
                    trail_acm.group(1),
                    trail_acm.group(2),
                    total_pages=total_pages,
                )
    return None


def _extract_trailing_after_digit_folio(line: str) -> str | None:
    """Extract a soft trailing folio after a digit token on a running header (e.g. 'Issue 3 116')."""
    words = line.split()
    if len(words) < 3:
        return None
    last = words[-1]
    if not re.fullmatch(r"[1-9]\d{0,3}", last):
        return None
    if not _TRAILING_DIGIT_PREV.fullmatch(words[-2]):
        return None
    first = words[0]
    if not first or not first[0].isupper():
        return None
    if first.rstrip(".:").casefold() in _TABLE_ROW_HEAD_STOP:
        return None
    prefix_words = words[:-1]
    alpha_words = sum(1 for w in prefix_words if any(ch.isalpha() for ch in w))
    num_tokens = sum(1 for w in prefix_words if any(ch.isdigit() for ch in w))
    if alpha_words < 2 or alpha_words < num_tokens:
        return None
    return last


def edge_folio_tokens(
    line: str,
    *,
    total_pages: int | None = None,
    soft_out: set[str] | None = None,
) -> list[str]:
    """Extract folio candidates from a page's top/bottom header or footer edge line."""
    if len(line) > _MAX_EDGE_LINE_CHARS:
        return []
    tokens: list[str] = []
    page_of = extract_page_of(line, is_edge=True, total_pages=total_pages)
    if page_of is not None:
        tokens.append(page_of)
        return tokens
    acm_page = extract_acm_edge_folio(line, total_pages=total_pages)
    if acm_page is not None:
        tokens.append(acm_page)
        return tokens
    labeled = _EDGE_PAGE_LABEL.fullmatch(line)
    if labeled is not None:
        label_tok = labeled.group(1)
        if label_tok.isdigit() or (label_tok.islower() and parse_roman_page(label_tok) is not None):
            tokens.append(label_tok)
            return tokens
    bracketed = _EDGE_BRACKET_FOLIO.fullmatch(line)
    if bracketed is not None:
        bracket_tok = bracketed.group(1)
        tokens.append(bracket_tok)
        if soft_out is not None:
            soft_out.add(bracket_tok)
        return tokens
    inst = _extract_institutional_page_header(line)
    if inst is not None:
        folio_tok, is_strong = inst
        tokens.append(folio_tok)
        if not is_strong and soft_out is not None:
            soft_out.add(folio_tok)
        return tokens
    lead_delim = _EDGE_LEADING_DELIM.match(line)
    if lead_delim is not None:
        tokens.append(lead_delim.group(1))
    else:
        lead_space = _EDGE_LEADING_SPACE.match(line)
        if lead_space is not None and lead_space.group(2).casefold() not in _NON_FOLIO_AFTER:
            tokens.append(lead_space.group(1))
    trail_delim = _EDGE_TRAILING_DELIM.fullmatch(line)
    if trail_delim is not None:
        before_tokens = trail_delim.group("before").split()
        prev_word = before_tokens[-1].rstrip(".,:;").casefold() if before_tokens else ""
        if prev_word not in _NON_FOLIO_BEFORE and not prev_word.endswith(("©", "(c)")):
            num_tok = trail_delim.group("num")
            tokens.append(num_tok)
            if (
                len(before_tokens) == 1
                and not trail_delim.group("delim").strip()
                and soft_out is not None
            ):
                soft_out.add(num_tok)
    else:
        trail_space = _EDGE_TRAILING_SPACE.search(line)
        if trail_space is not None:
            prev = trail_space.group("prev")
            prev_clean = prev.rstrip(".").casefold()
            is_upper_or_al = prev[0].isupper() or prev.casefold() == "al."
            is_single_word_prefix = len(line.split()) == 2
            is_sentence_case_head = (
                not is_upper_or_al
                and bool(line)
                and line[0].isupper()
                and len(line.split()) >= 3
                and not prev.endswith((":", "=", ";", ","))
                and prev_clean not in _SENTENCE_CASE_NON_FOLIO_BEFORE
                and _N_OF_M_TAIL.search(line) is None
            )
            if (is_upper_or_al or is_sentence_case_head) and prev_clean not in _NON_FOLIO_BEFORE:
                num_tok = trail_space.group("num")
                tokens.append(num_tok)
                if (is_sentence_case_head or is_single_word_prefix) and soft_out is not None:
                    soft_out.add(num_tok)
        else:
            after_digit = _extract_trailing_after_digit_folio(line)
            if after_digit is not None:
                tokens.append(after_digit)
                if soft_out is not None:
                    soft_out.add(after_digit)
    return tokens


def _page_line_layout(text: str) -> PageLineLayout:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    margin_indices = {idx for idx, line in enumerate(lines) if _MARGIN_LINE_NUM.match(line)}
    has_margin_line_numbers = len(margin_indices) >= _MIN_MARGIN_LINE_NUMBERS
    edge_indices = {0, 1, len(lines) - 2, len(lines) - 1} if lines else set()
    page_of_edge_indices = (
        {0, 1, 2, len(lines) - 3, len(lines) - 2, len(lines) - 1} if lines else set()
    )
    if has_margin_line_numbers:
        non_margin = [idx for idx in range(len(lines)) if idx not in margin_indices]
        if non_margin:
            edge_indices.update(non_margin[:2])
            edge_indices.update(non_margin[-2:])
            page_of_edge_indices.update(non_margin[:3])
            page_of_edge_indices.update(non_margin[-3:])
    return PageLineLayout(
        lines=lines,
        margin_indices=margin_indices,
        has_margin_line_numbers=has_margin_line_numbers,
        edge_indices=edge_indices,
        page_of_edge_indices=page_of_edge_indices,
    )


def _matches_exact_total_page_of(token: str, hit: str, total_pages: int) -> bool:
    window = token[:_MAX_EDGE_LINE_CHARS]
    hit_int = int(hit)
    return any(
        int(m.group("page")) == hit_int and int(m.group("total")) == total_pages
        for m in _ALL_N_OF_M.finditer(window)
    ) or any(
        int(m.group(1)) == hit_int and int(m.group(2)) == total_pages
        for m in _EDGE_INLINE_EXPLICIT_PAGE_OF.finditer(window)
    )


def _extract_page_of_folio_hits(
    layout: PageLineLayout,
    *,
    total_pages: int,
    page_idx: int,
) -> list[str]:
    page_of_hits: list[str] = []
    exact_total_hits: list[str] = []
    seen: set[str] = set()
    for line_idx, token in enumerate(layout.lines):
        if layout.has_margin_line_numbers and line_idx in layout.margin_indices:
            continue
        hit = extract_page_of(
            token,
            is_edge=line_idx in layout.page_of_edge_indices,
            total_pages=total_pages,
            page_idx=page_idx,
        )
        if hit is not None and hit not in seen:
            seen.add(hit)
            page_of_hits.append(hit)
            if total_pages >= 2 and _matches_exact_total_page_of(token, hit, total_pages):
                exact_total_hits.append(hit)
    if len(page_of_hits) > 1 and exact_total_hits:
        return exact_total_hits
    return page_of_hits


def _extract_acm_edge_folio_hits(layout: PageLineLayout, *, total_pages: int) -> list[str]:
    hits: list[str] = []
    seen: set[str] = set()
    for line_idx, token in enumerate(layout.lines):
        if layout.has_margin_line_numbers and line_idx in layout.margin_indices:
            continue
        if line_idx not in layout.edge_indices:
            continue
        acm_hit = extract_acm_edge_folio(token, total_pages=total_pages)
        if acm_hit is not None and acm_hit not in seen:
            seen.add(acm_hit)
            hits.append(acm_hit)
    return hits


def _extract_institutional_edge_folio_hits(
    layout: PageLineLayout,
) -> tuple[list[str], set[str]] | None:
    hits: list[str] = []
    soft: set[str] = set()
    for line_idx, token in enumerate(layout.lines):
        if layout.has_margin_line_numbers and line_idx in layout.margin_indices:
            continue
        if line_idx not in layout.edge_indices:
            continue
        inst_hit = _extract_institutional_page_header(token)
        if inst_hit is None:
            continue
        folio_tok, is_strong = inst_hit
        if folio_tok not in hits:
            hits.append(folio_tok)
            if not is_strong:
                soft.add(folio_tok)
    if hits and any(tok not in soft for tok in hits):
        return hits, soft
    return None


def _extract_fallback_folio_hits(
    layout: PageLineLayout,
    *,
    total_pages: int,
) -> tuple[list[str], list[str], set[str]]:
    edge_hits: list[str] = []
    body_hits: list[str] = []
    soft_hits: set[str] = set()
    seen: set[str] = set()
    for line_idx, token in enumerate(layout.lines):
        if layout.has_margin_line_numbers and line_idx in layout.margin_indices:
            continue
        is_edge = line_idx in layout.edge_indices
        extracted: list[str] = []
        if _BARE_FOLIO_TOKEN.fullmatch(token):
            extracted.append(token)
        elif is_edge and is_bare_roman_front_matter(token):
            extracted.append(token)
            soft_hits.add(token)
        elif is_edge:
            extracted.extend(edge_folio_tokens(token, total_pages=total_pages, soft_out=soft_hits))
        for item in extracted:
            if item not in seen:
                seen.add(item)
                if is_edge:
                    edge_hits.append(item)
                else:
                    body_hits.append(item)
    return edge_hits, body_hits, soft_hits


def extract_raw_page_folios(
    text: str,
    *,
    page_idx: int,
    total_pages: int,
) -> RawPageFolios:
    layout = _page_line_layout(text)
    page_of_hits = _extract_page_of_folio_hits(
        layout,
        total_pages=total_pages,
        page_idx=page_idx,
    )
    if page_of_hits:
        return RawPageFolios(structured=page_of_hits, edge_hits=[], body_hits=[], soft_tokens=set())
    acm_hits = _extract_acm_edge_folio_hits(layout, total_pages=total_pages)
    if acm_hits:
        return RawPageFolios(structured=acm_hits, edge_hits=[], body_hits=[], soft_tokens=set())
    inst_result = _extract_institutional_edge_folio_hits(layout)
    if inst_result is not None:
        inst_hits, inst_soft = inst_result
        return RawPageFolios(
            structured=inst_hits,
            edge_hits=[],
            body_hits=[],
            soft_tokens=inst_soft,
        )
    edge_hits, body_hits, soft_hits = _extract_fallback_folio_hits(
        layout,
        total_pages=total_pages,
    )
    return RawPageFolios(
        structured=None,
        edge_hits=edge_hits,
        body_hits=body_hits,
        soft_tokens=soft_hits,
    )
