"""Pure zero-I/O citation marker parsing, page-locator validation, and anchor extraction."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Final

from essay_writer.domain.ir import CitationAnchor
from essay_writer.domain.page_seam import format_roman_page, parse_roman_page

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
BRACKET_CITE_RE: Final[re.Pattern[str]] = re.compile(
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


def is_cite_bracket_match(match: re.Match[str]) -> bool:
    cjk_inner = match.group(2) or match.group(3) or match.group(4)
    if cjk_inner is not None:
        return parse_cjk_bracket_citation(cjk_inner) is not None
    return True


def _sub_bracket_cite(match: re.Match[str]) -> str:
    return " " if is_cite_bracket_match(match) else match.group(0)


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
        if not is_cite_bracket_match(match):
            return match.group(0)
        count += 1
        return " "

    return BRACKET_CITE_RE.sub(_replace, text), count


def strip_citation_markers_raw(text: str) -> str:
    """Remove bracketed and narrative @S# citation markers without collapsing whitespace."""
    if "@S" not in text:
        return text
    cleaned = BRACKET_CITE_RE.sub(_sub_bracket_cite, text) if _has_cite_bracket(text) else text
    return _NARRATIVE_CITE_RE.sub(" ", cleaned)


def strip_citation_markers(text: str) -> str:
    """Remove bracketed and narrative @S# citation markers from prose."""
    return " ".join(strip_citation_markers_raw(text).split())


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
        if not is_cite_bracket_match(match):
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

    replaced = BRACKET_CITE_RE.sub(_replace_bracket, text) if _has_cite_bracket(text) else text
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
        for match in BRACKET_CITE_RE.finditer(text):
            if not is_cite_bracket_match(match):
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
