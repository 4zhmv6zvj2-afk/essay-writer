"""Brief word-count checks, genre metadata, and decorative-citation detection."""

from __future__ import annotations

import re
from typing import Any

from essay_writer.brief.brief_contract import genre_from_brief_text
from essay_writer.brief.brief_io import module_brief_text
from essay_writer.citations.textutil import (
    WORD,
    is_component_word_sentence,
    sentences,
    word_band_from_brief_text,
)
from essay_writer.citations.writer_markers import has_markers, mask_markers

# Word-count bands and citation counting from synthetic module briefs.
# Document and record rules win when stated; pack `word_rules` fill in only what the documents leave silent.
# Genre and default section shape from module briefs (`docs/academic-writing-helpers.md`).
BRIEF_GENRE: dict[str, dict[str, Any]] = {
    "MOD1004AA": {
        "genre": "report",
        "default_section_headings": [
            "Introduction",
            "Supply chain context",
            "Analysis and findings",
            "Conclusion",
        ],
    },
    "MOD1011AA": {"genre": "essay"},
    "MOD1008AA": {
        "genre": "report",
        "default_section_headings": [
            "Executive summary",
            "Introduction",
            "Market analysis",
            "Application of theory",
            "Strategic decisions",
            "Reflection",
        ],
    },
    "RPT1008AA": {"genre": "report"},
}


def brief_file_genre(essay_id: str) -> str | None:

    return genre_from_brief_text(module_brief_text(essay_id))


_GENERAL = re.compile(
    r"(?i)\b(?:"
    r"it is (?:widely |generally |often )?(?:known|accepted|argued|important|clear)"
    r"|(?:many|several) (?:scholars|authors|studies|writers|researchers)"
    r"|this (?:topic|issue|subject) (?:is|has been)"
    r"|in the modern world"
    r"|in today'?s world"
    r")\b"
)
_RESEARCH_SHOWS = re.compile(r"(?i)\bresearch (?:shows|suggests|indicates)\b")
_ECHO_GENERAL = re.compile(r"(?i)\bas (?:noted|discussed|mentioned) above\b")
_VAGUE_ECHO_FILLER = re.compile(
    r"(?i)\b(?:"
    r"this (?:is|remains|matters)"
    r"|is (?:important|clear|evident|crucial|essential|vital|significant)"
    r"|matters? (?:greatly|significantly|today|in)"
    r"|in the modern world"
    r"|in today'?s world"
    r")\b"
)
_DIRECT_QUOTE_SPAN = re.compile(r'"[^"\n]{1,600}"|\u201c[^\u201d\n]{1,600}\u201d')
_QUANTITATIVE_DATA = re.compile(
    r"(?i)(?:\b\d+(?:\.\d+)?\s*(?:%|°[cf]?)"
    r"|\b\d+(?:\.\d+)?\s*(?:percent|per\s+cent|degrees?|km|kg|mg|"
    r"hours?|minutes?|days?|months?|years?|million|billion|thousand|fold)\b"
    r"|[£$€¥]\s*\d+|\bn\s*=\s*\d+\b)"
)


_WORD_COUNT = re.compile(r"(?i)(?<![\d,])(\d{1,3}(?:,\d{3}){1,2}|\d{2,5})[ \t]++words?\b")
_TOTAL_HINT = re.compile(
    r"(?i)\b(?:total|overall|whole|words?|word\s*count|essay|report|assignment|piece|submission|coursework|diary)\b"
)
_NOT_TOTAL = re.compile(
    r"(?i)\b(?:each|per|every|entry|entries|section|sections|part|parts|penalt(?:y|ies)|penalis\w*|penaliz\w*|deduct\w*)\b"
)
_MIN_BOUND_CUE = re.compile(r"(?i)\b(?:minimum|at\s+least|no\s+(?:less|fewer)\s+than)\b")
_MAX_BOUND_CUE = re.compile(
    r"(?i)\b(?:maximum|at\s+most|capped\s+at|no\s+more\s+than|not\s+exceed(?:ing)?)\b"
)
_THRESHOLD_PREFIX = re.compile(
    r"(?i)(?:\b(?:under|below|per|every)|(?<!\bno\s)(?<!\bnot\s)\b(?:fewer\s+than|less\s+than))\s*$"
)
_RANGE_TOKEN = re.compile(r"(?<![\d,])\d[\d,]*+\s*+(?:[-–—]|to)\s*+\d[\d,]*+")
_SENTENCE_LINE = re.compile(r"(?<=[.!?])\s+")
# Parts that have their own length. A count next to one is not the whole-piece
# total. Longer reference-list phrasings come first so they win over "references".
_PART_NOUNS = (
    r"abstract|executive summary|introduction|conclusion|part\s+[a-z0-9]+|section\s+[a-z0-9]+|"
    r"lists? of references?|reference lists?|references list|"
    r"reference list|references?|bibliography|appendix|appendices|contents|"
    r"title page|cover page"
)
_PART_LABEL = re.compile(rf"(?i)\b(?:{_PART_NOUNS})\b[\s:()\-–—]{{0,8}}$")
# The same part as the subject of a sentence: "The abstract is limited to 150 words."
_PART_SUBJECT = re.compile(rf"(?i)^\s*(?:(?:the|a|an|your|its|this|that)\s+)?(?:{_PART_NOUNS})\b")
_REF_SUBJECT_ONLY = re.compile(r"(?i)^\s*(?:the\s+)?references?\b")
# Words a sentence may put between that subject and the count. Anything else
# means the count belongs to something other than the part.
_PART_LIMIT_GAP = frozenset(
    {
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "should",
        "must",
        "will",
        "can",
        "needs",
        "to",
        "at",
        "about",
        "around",
        "roughly",
        "approximately",
        "approx",
        "of",
        "up",
        "no",
        "more",
        "than",
        "maximum",
        "minimum",
        "least",
        "most",
        "a",
        "an",
        "the",
        "only",
        "just",
        "limited",
        "capped",
        "and",
        "or",
        "not",
    }
)


def _is_prose_part_limit(sentence: str, start: int) -> bool:
    """True when the sentence starts with a part and the count is that part's own length.

    "The abstract is limited to 150 words" and "References should be about 500
    words" are part lengths. "The essay, including references, is 2,000 words"
    is not, because the part is not the subject of the sentence.
    """
    head = sentence[:start]
    subject = _PART_SUBJECT.match(head)
    if subject is None:
        return False
    gap = head[subject.end() :]
    if len(gap) > 40:
        return False
    words = re.findall(r"[a-z']+", gap.casefold())
    return bool(words) and all(word in _PART_LIMIT_GAP for word in words)


def _iter_total_sentences(text: str) -> list[str]:
    found: list[str] = []
    if not isinstance(text, str) or not text.strip():
        return found
    for line in text.splitlines():
        for sentence in _SENTENCE_LINE.split(line):
            if not _NOT_TOTAL.search(sentence) and _TOTAL_HINT.search(sentence):
                found.append(sentence)
    return found


def _is_whole_piece_match(sentence: str, start: int) -> bool:
    before = sentence[max(0, start - 50) : start]
    if _PART_LABEL.search(before) or _THRESHOLD_PREFIX.search(before):
        return False
    if _is_prose_part_limit(sentence, start):
        return False
    return bool(
        _REF_SUBJECT_ONLY.match(sentence) or not is_component_word_sentence(sentence, start)
    )


def stated_word_totals(text: str) -> list[int]:
    """Whole-piece word counts the brief states, in the order it states them.

    A per-entry or per-section length, a part's own length (a labeled line or a
    sentence such as "The abstract is limited to 150 words"), a penalty threshold,
    a compatible min/max band endpoint, and a printed range are not this list.
    """
    candidates = _iter_total_sentences(text)
    if not candidates:
        return []
    band = word_band_from_brief_text(text)
    band_edges = {v for k in ("min", "max") if isinstance((v := band.get(k)), int)}
    band_limit = band.get("limit") if isinstance(band.get("limit"), int) else None
    totals: list[int] = []
    for sentence in candidates:
        has_min = _MIN_BOUND_CUE.search(sentence) is not None
        has_max = _MAX_BOUND_CUE.search(sentence) is not None
        if has_min and has_max:
            continue
        ranges = [match.span() for match in _RANGE_TOKEN.finditer(sentence)]
        for match in _WORD_COUNT.finditer(sentence):
            if any(start <= match.start() < end for start, end in ranges):
                continue
            if not _is_whole_piece_match(sentence, match.start()):
                continue
            value = int(match.group(1).replace(",", ""))
            if not (100 <= value <= 20000):
                continue
            if (has_min or has_max) and totals and band_limit in totals and value in band_edges:
                continue
            if value not in totals:
                totals.append(value)
    return totals


_WORD_RANGE = re.compile(
    r"(?i)(?<![\d,])(\d{1,3}(?:,\d{3}){1,2}|\d{3,5})\s*+(?:[-–—]|to)\s*+"
    r"(\d{1,3}(?:,\d{3}){1,2}|\d{3,5})(?:\s++words?\b)?"
)


def _stated_word_ranges(text: str) -> list[tuple[int, int]]:
    """Whole-piece word-count ranges (low, high) stated in the brief."""
    found: list[tuple[int, int]] = []
    for sentence in _iter_total_sentences(text):
        for match in _WORD_RANGE.finditer(sentence):
            if re.match(r"^\s*%", sentence[match.end() :]):
                continue
            if not _is_whole_piece_match(sentence, match.start()):
                continue
            low = int(match.group(1).replace(",", ""))
            high = int(match.group(2).replace(",", ""))
            if low > high:
                low, high = high, low
            if not (100 <= low < high <= 20000):
                continue
            directly_words = bool(re.search(r"(?i)words?\s*$", match.group(0)))
            if (
                1900 <= low <= 2100
                and 1900 <= high <= 2100
                and (high - low) <= 20
                and not directly_words
            ):
                continue
            if (low, high) not in found:
                found.append((low, high))
    return found


def word_total_clash(text: str) -> str | None:
    """A notice when the brief states conflicting whole-piece word totals or ranges.

    The band keeps following the first one. This names the clash and does not
    choose between them, and it does not block the save.
    """
    totals = stated_word_totals(text)
    if len(totals) >= 2:
        shown = " and ".join(f"{value:,}" for value in totals)
        return (
            f"The brief states more than one total word count ({shown}). "
            "Check which one the brief means before planning the length."
        )
    ranges = _stated_word_ranges(text)
    if ranges and totals:
        total = totals[0]
        for low, high in ranges:
            if not (low <= total <= high):
                return (
                    f"The brief states conflicting word counts ({low:,}–{high:,} and {total:,}). "
                    "Check which one the brief means before planning the length."
                )
    if len(ranges) >= 2:
        first_low, first_high = ranges[0]
        for low, high in ranges[1:]:
            if high < first_low or low > first_high:
                return (
                    f"The brief states conflicting word-count ranges "
                    f"({first_low:,}–{first_high:,} and {low:,}–{high:,}). "
                    "Check which one the brief means before planning the length."
                )
    return None


def decorative_citations(text: str, *, in_conclusion: bool = False) -> list[str]:
    """Marker-style parked citations: a citation on a general sentence, or a citation alone."""
    if not isinstance(text, str) or not text.strip():
        return []

    parked: list[str] = []
    for sentence in sentences(text):
        if not has_markers(sentence):
            continue
        stripped = mask_markers(sentence)
        words = WORD.findall(stripped)
        if len(words) < 3:
            parked.append(sentence)
            continue
        non_quoted = _DIRECT_QUOTE_SPAN.sub(" ", stripped)
        if len(words) >= 6 and _QUANTITATIVE_DATA.search(non_quoted) is not None:
            continue
        has_core_general = _GENERAL.search(non_quoted) is not None
        is_grounded_conclusion = (
            in_conclusion
            and len(words) >= 6
            and not has_core_general
            and _VAGUE_ECHO_FILLER.search(non_quoted) is None
        )
        has_echo_or_research = (
            _ECHO_GENERAL.search(non_quoted) is not None
            or _RESEARCH_SHOWS.search(non_quoted) is not None
        )
        if has_core_general or (has_echo_or_research and not is_grounded_conclusion):
            parked.append(sentence)
    return parked
