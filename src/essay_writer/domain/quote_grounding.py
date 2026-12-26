"""Public quote anti-fabrication helpers for negation, ellipsis, and punctuation guards.

Extracted from ``manuscript_codec.py`` so anti-fabrication checks stay concise,
linear-time, and easy to audit without growing ``manuscript_codec.py``.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Final

SPACED_PERCENT_RE: Final[re.Pattern[str]] = re.compile(r"(?<=\d)\s++%")
_INLINE_ABBREV_WORDS: Final[frozenset[str]] = frozenset(
    {"e.g", "i.e", "cf", "al", "dr", "mr", "ms", "mrs", "prof", "vs", "etc"}
)
_CLAUSE_BOUNDARY_RE: Final[re.Pattern[str]] = re.compile(r"[!?;]|\.(?=\s|$)|:(?=\s|$)")
_PREFIX_NEGATION_RE: Final[re.Pattern[str]] = re.compile(r"(?:^|[\s(\[\"'])(non|un)\s*-\s*$")
_BIBLIO_NO_AFTER_RE: Final[re.Pattern[str]] = re.compile(r"\.\s*\d+\b")
_CLAUSE_NEGATION_CUES: Final[tuple[str, ...]] = (
    "insufficient evidence",
    "scant evidence",
    "little evidence",
    "no evidence",
    "no longer",
    "contrary to",
    "contradicted",
    "contradicts",
    "contradict",
    "disproved",
    "disproves",
    "disprove",
    "refuted",
    "refutes",
    "refute",
    "failing to",
    "failed to",
    "fails to",
    "fail to",
    "unable to",
    "unlikely to",
    "lack of",
    "lacking",
    "lacked",
    "lacks",
    "none of",
    "cannot",
    "neither",
    "without",
    "scarcely",
    "hardly",
    "barely",
    "rarely",
    "seldom",
    "never",
    "nor",
    "not",
    "no",
)


def _cue_pattern(cue: str) -> str:
    return r"\s+".join(re.escape(part) for part in cue.split())


_CLAUSE_NEGATION_BODY: Final[str] = (
    "|".join(_cue_pattern(cue) for cue in _CLAUSE_NEGATION_CUES) + r"|[a-z]+n['\u2019]t"
)
_CLAUSE_NEGATION_RE: Final[re.Pattern[str]] = re.compile(
    rf"\b(?:{_CLAUSE_NEGATION_BODY})\b",
    re.IGNORECASE,
)
_HANGING_NEGATION_BEFORE_COLON_RE: Final[re.Pattern[str]] = re.compile(
    rf"\b(?:{_CLAUSE_NEGATION_BODY})(?:\s+(?:of|for|that))?\s*$",
    re.IGNORECASE,
)
_NEGATED_COLON_FRAMING_WORDS: Final[frozenset[str]] = frozenset(
    {
        "claim",
        "claims",
        "hypothesis",
        "hypotheses",
        "finding",
        "findings",
        "conclusion",
        "conclusions",
        "view",
        "views",
        "argument",
        "arguments",
        "assumption",
        "assumptions",
        "model",
        "models",
        "theory",
        "theories",
        "prediction",
        "predictions",
        "proposal",
        "proposals",
        "statement",
        "statements",
        "result",
        "results",
        "effect",
        "effects",
        "notion",
        "notions",
        "idea",
        "ideas",
        "assertion",
        "assertions",
        "premise",
        "premises",
        "proposition",
        "propositions",
        "thesis",
        "theses",
        "belief",
        "beliefs",
        "expectation",
        "expectations",
        "explanation",
        "explanations",
        "interpretation",
        "interpretations",
        "contention",
        "contentions",
        "conjecture",
        "conjectures",
        "following",
        "evidence",
        "proof",
        "support",
        "basis",
        "show",
        "find",
        "confirm",
        "demonstrate",
        "prove",
        "establish",
        "indicate",
        "suggest",
        "conclude",
        "verify",
        "validate",
        "replicate",
        "reproduce",
    }
)
_NEGATED_COLON_TAIL_MODIFIERS: Final[frozenset[str]] = frozenset(
    {"below", "above", "here", "that", "of", "for"}
)
_ELLIPSIS_NEGATION_CUES: Final[tuple[str, ...]] = (
    *_CLAUSE_NEGATION_CUES,
    "nothing",
    "none",
)
_ELLIPSIS_NEGATION_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:"
    + "|".join(_cue_pattern(cue) for cue in _ELLIPSIS_NEGATION_CUES)
    + r"|[a-z]+n['\u2019]t)\b",
    re.IGNORECASE,
)
_POLARITY_FLIP_ENDINGS: Final[tuple[str, ...]] = (".", "!", ",", ";", ":")
_INTERROGATIVE_OPENERS: Final[frozenset[str]] = frozenset(
    {
        "does",
        "did",
        "do",
        "is",
        "are",
        "was",
        "were",
        "can",
        "could",
        "will",
        "would",
        "should",
        "has",
        "have",
        "had",
        "may",
        "might",
        "shall",
        "must",
        "what",
        "why",
        "how",
        "when",
        "where",
        "who",
        "whom",
        "whose",
        "which",
        "whether",
    }
)
_QUOTE_TRAILING_CLOSERS: Final[str] = " \"'\u201d\u2019)]}"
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


def is_word_boundary_match(haystack: str, pos: int, length: int) -> bool:
    """Return True when ``haystack[pos:pos + length]`` sits on alphanumeric word boundaries."""
    if pos < 0 or pos + length > len(haystack) or length <= 0:
        return False
    if haystack[pos].isalnum() and pos > 0 and haystack[pos - 1].isalnum():
        return False
    end = pos + length
    if haystack[end - 1].isalnum() and end < len(haystack) and haystack[end].isalnum():
        return False
    return True


def _kmp_prefix_table(needle: str) -> list[int]:
    n = len(needle)
    pi = [0] * n
    matched = 0
    for idx in range(1, n):
        ch = needle[idx]
        while matched > 0 and needle[matched] != ch:
            matched = pi[matched - 1]
        if needle[matched] == ch:
            matched += 1
        pi[idx] = matched
    return pi


def iter_kmp_boundary_matches(
    haystack: str,
    needle: str,
    start: int,
    limit: int,
) -> Iterator[int]:
    """Yield word-boundary-aligned positions of ``needle`` in ``haystack[start:limit]`` via KMP."""
    n = len(needle)
    pi = _kmp_prefix_table(needle)
    matched = 0
    for idx in range(start, limit):
        ch = haystack[idx]
        while matched > 0 and needle[matched] != ch:
            matched = pi[matched - 1]
        if needle[matched] == ch:
            matched += 1
            if matched == n:
                pos = idx - n + 1
                if is_word_boundary_match(haystack, pos, n):
                    yield pos
                matched = pi[matched - 1]


def is_non_footnote_dot_word(word_lower: str, *, roman_value: int | None) -> bool:
    """Return True when ``word.digits`` is likely a label or Roman numeral, not a footnote."""
    return word_lower in _NON_ABBREV_LABEL_WORDS or roman_value is not None


def _is_inline_abbrev_dot(text: str, dot_pos: int) -> bool:
    start = dot_pos
    while start > 0 and (text[start - 1].isalpha() or text[start - 1] == "."):
        start -= 1
    token = text[start:dot_pos].casefold().lstrip(".")
    return token in _INLINE_ABBREV_WORDS


def _has_real_negation(pattern: re.Pattern[str], text: str) -> bool:
    for match in pattern.finditer(text):
        if match.group(0).casefold() == "no" and _BIBLIO_NO_AFTER_RE.match(text, match.end()):
            continue
        return True
    return False


def contains_negation_cue(text: str) -> bool:
    """Return True when ``text`` contains a real negation cue (ignoring bibliographic ``no. 4``)."""
    if not text:
        return False
    return _has_real_negation(_ELLIPSIS_NEGATION_RE, text)


def _preserves_negation_across_colon(pre_colon: str) -> bool:
    if not _has_real_negation(_CLAUSE_NEGATION_RE, pre_colon):
        return False
    if _HANGING_NEGATION_BEFORE_COLON_RE.search(pre_colon) is not None:
        return True
    parts = pre_colon.rstrip(_QUOTE_TRAILING_CLOSERS).rsplit(None, 2)
    if not parts:
        return False
    tail = parts[-1].casefold().strip(",;\"'\u201c\u2018([{")
    if tail in _NEGATED_COLON_TAIL_MODIFIERS and len(parts) >= 2:
        tail = parts[-2].casefold().strip(",;\"'\u201c\u2018([{")
    return tail in _NEGATED_COLON_FRAMING_WORDS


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
        sep_char = sep_match.group(0)
        if sep_char == "." and _is_inline_abbrev_dot(prefix_window, sep_match.start()):
            continue
        if sep_char == ":" and _preserves_negation_across_colon(
            prefix_window[last_break : sep_match.start()]
        ):
            continue
        last_break = sep_match.end()
    clause_before = prefix_window[last_break:]
    if not clause_before.strip():
        return False

    return _has_real_negation(_CLAUSE_NEGATION_RE, clause_before)


def gap_excises_negation(gap_text: str, norm_quote: str) -> bool:
    """Return True when an omitted ellipsis gap contains an explicit negation cue."""
    del norm_quote
    if not gap_text:
        return False
    return _has_real_negation(_ELLIPSIS_NEGATION_RE, gap_text)


def _sentence_ends_with_question(norm_source: str, end_pos: int) -> bool:
    window = norm_source[end_pos : end_pos + 240]
    for match in _CLAUSE_BOUNDARY_RE.finditer(window):
        ch = match.group(0)
        if ch == "?":
            return True
        if ch == "." and _is_inline_abbrev_dot(norm_source, end_pos + match.start()):
            continue
        return False
    return False


def _preserves_interrogative_framing(stripped_quote: str) -> bool:
    n = len(stripped_quote)
    last_break = 0
    for idx in range(n - 1, -1, -1):
        ch = stripped_quote[idx]
        if ch in "!?;":
            last_break = idx + 1
            break
        if ch == ":" and (idx + 1 == n or stripped_quote[idx + 1].isspace()):
            last_break = idx + 1
            break
        if (
            ch == "."
            and (idx + 1 == n or stripped_quote[idx + 1].isspace())
            and not _is_inline_abbrev_dot(stripped_quote, idx)
        ):
            last_break = idx + 1
            break
    tail = stripped_quote[last_break:].lstrip(" \"'\u201c\u2018([{")
    if not tail:
        return False
    first_word = tail.split(None, 1)[0].casefold().strip(",;:\"'")
    return first_word in _INTERROGATIVE_OPENERS


def preserves_interrogative_framing(norm_quote: str) -> bool:
    """Return True when ``norm_quote`` ends with ``?`` or preserves interrogative framing."""
    stripped = norm_quote.rstrip(_QUOTE_TRAILING_CLOSERS)
    if not stripped or stripped.endswith("?"):
        return True
    if stripped.endswith(_POLARITY_FLIP_ENDINGS):
        return False
    return _preserves_interrogative_framing(stripped)


def ends_with_question_polarity_flip(
    norm_source: str,
    end_pos: int,
    norm_quote: str,
    *,
    preserves_interrogative: bool | None = None,
) -> bool:
    """Return True when a quote sits inside a source question without preserving ``?`` or framing."""
    if preserves_interrogative is True:
        return False
    if preserves_interrogative is False:
        return _sentence_ends_with_question(norm_source, end_pos)
    stripped = norm_quote.rstrip(_QUOTE_TRAILING_CLOSERS)
    if not stripped or stripped.endswith("?"):
        return False
    if not _sentence_ends_with_question(norm_source, end_pos):
        return False
    if stripped.endswith(_POLARITY_FLIP_ENDINGS):
        return True
    return not _preserves_interrogative_framing(stripped)
