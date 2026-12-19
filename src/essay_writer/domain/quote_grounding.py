"""Public quote anti-fabrication helpers for negation, ellipsis, and punctuation guards.

Extracted from ``manuscript_codec.py`` so anti-fabrication checks stay concise,
linear-time, and easy to audit without growing ``manuscript_codec.py``.
"""

from __future__ import annotations

import re
from typing import Final

SPACED_PERCENT_RE: Final[re.Pattern[str]] = re.compile(r"(?<=\d)\s++%")
_INLINE_ABBREV_WORDS: Final[frozenset[str]] = frozenset(
    {"e.g", "i.e", "cf", "al", "dr", "mr", "ms", "mrs", "prof", "vs", "etc"}
)
_CLAUSE_BOUNDARY_RE: Final[re.Pattern[str]] = re.compile(r"[!?;]|\.(?=\s|$)")
_PREFIX_NEGATION_RE: Final[re.Pattern[str]] = re.compile(r"(?:^|[\s(\[\"'])(non|un)\s*-\s*$")
_CLAUSE_NEGATION_CUES: Final[tuple[str, ...]] = (
    "failed to",
    "unable to",
    "lack of",
    "cannot",
    "neither",
    "without",
    "hardly",
    "barely",
    "scarcely",
    "shouldn't",
    "couldn't",
    "wouldn't",
    "doesn't",
    "didn't",
    "weren't",
    "wasn't",
    "aren't",
    "isn't",
    "can't",
    "don't",
    "won't",
    "never",
    "nor",
    "not",
    "no",
)
_CLAUSE_NEGATION_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:" + "|".join(re.escape(cue) for cue in _CLAUSE_NEGATION_CUES) + r")\b"
)
_ELLIPSIS_NEGATION_CUES: Final[tuple[str, ...]] = (
    *_CLAUSE_NEGATION_CUES,
    "nothing",
    "rarely",
    "seldom",
    "none",
)
_ELLIPSIS_NEGATION_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:" + "|".join(re.escape(cue) for cue in _ELLIPSIS_NEGATION_CUES) + r"|[a-z]+n't)\b"
)
_POLARITY_FLIP_ENDINGS: Final[tuple[str, ...]] = (".", "!", ",", ";", ":")
_NON_ABBREV_LABEL_WORDS: Final[frozenset[str]] = frozenset(
    {
        "code",
        "chapter",
        "figure",
        "table",
        "section",
        "clause",
        "rule",
        "part",
        "exhibit",
        "appendix",
        "article",
        "listing",
        "theorem",
        "lemma",
    }
)


def is_non_footnote_dot_word(word_lower: str, *, roman_value: int | None) -> bool:
    """Return True when ``word.digits`` is likely a label or Roman numeral, not a footnote."""
    return word_lower in _NON_ABBREV_LABEL_WORDS or roman_value is not None


def _is_inline_abbrev_dot(text: str, dot_pos: int) -> bool:
    start = dot_pos
    while start > 0 and (text[start - 1].isalpha() or text[start - 1] == "."):
        start -= 1
    token = text[start:dot_pos].casefold().lstrip(".")
    return token in _INLINE_ABBREV_WORDS


def has_preceding_negation_cue(norm_source: str, match_pos: int, norm_quote: str) -> bool:
    """Return True when ``match_pos`` is preceded in-clause by more negations than ``norm_quote``."""
    if match_pos <= 0:
        return False
    lookback_start = max(0, match_pos - 240)
    prefix_window = norm_source[lookback_start:match_pos]
    pref_match = _PREFIX_NEGATION_RE.search(prefix_window)
    if pref_match is not None:
        neg_prefix = f"{pref_match.group(1)}-"
        if not norm_quote.startswith(neg_prefix):
            return True

    last_break = 0
    for sep_match in _CLAUSE_BOUNDARY_RE.finditer(prefix_window):
        if sep_match.group(0) == "." and _is_inline_abbrev_dot(prefix_window, sep_match.start()):
            continue
        last_break = sep_match.end()
    clause_before = prefix_window[last_break:]
    if not clause_before.strip():
        return False

    return _CLAUSE_NEGATION_RE.search(clause_before) is not None


def gap_excises_negation(gap_text: str, norm_quote: str) -> bool:
    """Return True when an omitted ellipsis gap contains an explicit negation cue."""
    del norm_quote
    if not gap_text:
        return False
    return _ELLIPSIS_NEGATION_RE.search(gap_text) is not None


def ends_with_question_polarity_flip(norm_source: str, end_pos: int, norm_quote: str) -> bool:
    """Return True when a non-interrogative quote ending would drop a source question mark."""
    stripped = norm_quote.rstrip()
    if not stripped.endswith(_POLARITY_FLIP_ENDINGS):
        return False
    return end_pos < len(norm_source) and norm_source[end_pos] == "?"
