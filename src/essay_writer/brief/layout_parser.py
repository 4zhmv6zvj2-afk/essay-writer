"""Brief page-layout parser with negative-context prose guards."""

from __future__ import annotations

import re
from typing import Any, Final

_MARGIN: Final[re.Pattern[str]] = re.compile(r"(?i)(\d+(?:\.\d+)?)\s*cm\s+margins")
_PAGE_RIGHT: Final[re.Pattern[str]] = re.compile(
    r"(?i)(?:"
    r"page\s+numbers?.{0,80}?(?:lower|bottom)[\s-]*right"
    r"|(?:lower|bottom)[\s-]*right.{0,80}?page\s+numbers?"
    r")"
)
_SIZE: Final[re.Pattern[str]] = re.compile(r"(?i)\bsize\s+12\b")
_HEADING_LARGER: Final[re.Pattern[str]] = re.compile(
    r"(?i)heading[^\n]{0,40}\b(?:14|16|18|larger)\b"
)
_JUSTIFY: Final[re.Pattern[str]] = re.compile(
    r"(?i)(?:"
    r"(?:body\s+text|text|paragraphs?|margins?|layout|formatting|pages?|alignment)\b"
    r"[^\n.!?]{0,40}\b(?:fully\s+|left\s+and\s+right\s+)?justified\b"
    r"|\b(?:fully\s+)?justif(?:ied|y)\s+(?:(?:the|your|all)\s+)?(?:body\s+)?(?:text|paragraphs?|margins?)\b"
    r")"
)

_CLAUSE_SPLIT_RE: Final[re.Pattern[str]] = re.compile(r"(?<!\d)\.(?!\d)|[!?;:\n]")
_POSITIVE_RESET_RE: Final[re.Pattern[str]] = re.compile(
    r"(?i),\s*(?:use|format|select|choose|set|apply|submit\s+(?:in|on))\b"
)
_NEG_BEFORE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?i)\b(?:do\s+not|don['\u2019]t|must\s+not|should\s+not|never|avoid|"
    r"without|instead\s+of|rather\s+than|no\s+|not\s+)\b"
)
_NEG_AFTER_RE: Final[re.Pattern[str]] = re.compile(
    r"(?i)^\s*(?:(?:paper|page|pages|size|font|typeface|spacing)\s+)?"
    r"(?:(?:is|are|must|should)\s+not|not\s+(?:required|permitted|allowed|used|acceptable))\b"
)

_A4_RE: Final[re.Pattern[str]] = re.compile(
    r"(?i)(?:"
    r"\bA4\s++(?:paper|pages?|size|format|sheet|layout|document)\b"
    r"|\b(?:paper|page)\s++size\s*+[:=]?\s*+A4\b"
    r"|\b(?:on|in|use|using|formatted\s++in)\s++A4\b"
    r")"
)
_LETTER_RE: Final[re.Pattern[str]] = re.compile(
    r"(?i)(?:"
    r"\bUS\s++Letter\b"
    r"|\bLetter\s++(?:paper|size|format|pages?|sheet|layout)\b"
    r"|\b(?:paper|page)\s++size\s*+[:=]?\s*+(?:US\s++)?Letter\b"
    r"|\b8\.5\s*+[x×]\s*+11\s*+(?:in\.?|inch(?:es)?)\b"
    r")"
)

_FONT_PATTERNS: Final[tuple[tuple[str, re.Pattern[str]], ...]] = (
    ("Times New Roman", re.compile(r"(?i)\bTimes\s++New\s++Roman\b")),
    ("Arial", re.compile(r"(?i)\bArial\b")),
    ("Calibri", re.compile(r"(?i)\bCalibri\b")),
    (
        "Georgia",
        re.compile(
            r"(?i)(?:"
            r"\bGeorgia\s++(?:\d{1,2}\s*+(?:pt|point)\b|font\b|typeface\b)"
            r"|\b(?:font|typeface)\s*+[:=]?\s*+Georgia\b"
            r")"
        ),
    ),
)

_SPACING_DOUBLE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?i)(?:"
    r"\bdouble[- ]?spac(?:ed|ing|e)\b"
    r"|\bline\s++spacing\s*+(?:of|:|=|at)?\s*+(?:2(?:\.0)?|double)\b"
    r"|\b2(?:\.0)?\s*+(?:x\s++)?(?:line[- ]?)?spac(?:ed|ing)\b"
    r")"
)
_SPACING_ONE_HALF_RE: Final[re.Pattern[str]] = re.compile(
    r"(?i)(?:"
    r"\b1\.5(?:-|\s*+(?:x\s++)?)(?:line[- ]?)?spac(?:ed|ing)\b"
    r"|\bline\s++spacing\s*+(?:of|:|=|at)?\s*+1\.5\b"
    r"|\bone[- ]and[- ]a[- ]half[- ]?(?:line[- ]?)?spac(?:ed|ing)\b"
    r")"
)


def _is_negated(text: str, start: int, end: int) -> bool:
    before_window = text[max(0, start - 80) : start]
    clause = _CLAUSE_SPLIT_RE.split(before_window)[-1]
    resets = list(_POSITIVE_RESET_RE.finditer(clause))
    if resets:
        clause = clause[resets[-1].end() :]
    if _NEG_BEFORE_RE.search(clause):
        return True
    after_window = _CLAUSE_SPLIT_RE.split(text[end : end + 48])[0]
    return bool(_NEG_AFTER_RE.search(after_window))


def _first_unnegated(text: str, pattern: re.Pattern[str]) -> re.Match[str] | None:
    for match in pattern.finditer(text):
        if not _is_negated(text, match.start(), match.end()):
            return match
    return None


def _detect_paper_size(text: str) -> str | None:
    candidates: list[tuple[int, str]] = []
    a4_match = _first_unnegated(text, _A4_RE)
    if a4_match is not None:
        candidates.append((a4_match.start(), "a4"))
    letter_match = _first_unnegated(text, _LETTER_RE)
    if letter_match is not None:
        candidates.append((letter_match.start(), "letter"))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0])
    return candidates[0][1]


def _detect_font_name(text: str) -> str | None:
    candidates: list[tuple[int, str]] = []
    for canonical, pattern in _FONT_PATTERNS:
        match = _first_unnegated(text, pattern)
        if match is not None:
            candidates.append((match.start(), canonical))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0])
    return candidates[0][1]


def _detect_line_spacing(text: str) -> float | None:
    candidates: list[tuple[int, float]] = []
    double_match = _first_unnegated(text, _SPACING_DOUBLE_RE)
    if double_match is not None:
        candidates.append((double_match.start(), 2.0))
    one_half_match = _first_unnegated(text, _SPACING_ONE_HALF_RE)
    if one_half_match is not None:
        candidates.append((one_half_match.start(), 1.5))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0])
    return candidates[0][1]


def parse_layout_spec(text: str) -> dict[str, Any]:
    """Parse explicit page-layout directives from an assignment brief with prose guards."""
    spec: dict[str, Any] = {}
    if not isinstance(text, str) or not text.strip():
        return spec
    margin = _MARGIN.search(text)
    if margin is not None:
        spec["margin_cm"] = float(margin.group(1))
    if _PAGE_RIGHT.search(text):
        spec["page_number"] = "right"
    if _SIZE.search(text) and not _HEADING_LARGER.search(text):
        spec["body_pt"] = 12
        spec["heading_pt"] = 12
    if _JUSTIFY.search(text):
        spec["justify"] = True
    paper_size = _detect_paper_size(text)
    if paper_size is not None:
        spec["paper_size"] = paper_size
    font_name = _detect_font_name(text)
    if font_name is not None:
        spec["font_name"] = font_name
    line_spacing = _detect_line_spacing(text)
    if line_spacing is not None:
        spec["line_spacing"] = line_spacing
    return spec
