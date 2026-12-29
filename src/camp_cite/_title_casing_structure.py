"""Structural title-casing rules for abbreviations, legal/scientific designators, and honorifics."""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Final

MINOR_WORDS: Final[frozenset[str]] = frozenset(
    {
        "a",
        "an",
        "and",
        "as",
        "at",
        "but",
        "by",
        "for",
        "if",
        "in",
        "nor",
        "of",
        "off",
        "on",
        "or",
        "per",
        "so",
        "the",
        "to",
        "up",
        "via",
        "yet",
    }
)

TITLE_CASE_MINOR: Final[frozenset[str]] = MINOR_WORDS | frozenset(
    {
        "about",
        "across",
        "after",
        "against",
        "around",
        "before",
        "behind",
        "between",
        "beyond",
        "during",
        "from",
        "into",
        "onto",
        "over",
        "than",
        "that",
        "this",
        "through",
        "under",
        "until",
        "where",
        "while",
        "with",
        "within",
        "without",
    }
)

ROMAN_UPPER: Final[re.Pattern[str]] = re.compile(
    r"^(?:M{1,3}(?:CM|CD|D?C{0,3})(?:XC|XL|L?X{0,3})(?:IX|IV|V?I{0,3})"
    r"|(?:CM|CD|DC{0,3}|C{1,3})(?:XC|XL|L?X{0,3})(?:IX|IV|V?I{0,3})"
    r"|(?:XC|XL|LX{0,3}|X{1,3})(?:IX|IV|V?I{0,3})"
    r"|(?:IX|IV|VI{0,3}|I{1,3}))$"
)

NON_SENTENCE_ABBREV_CORES: Final[frozenset[str]] = frozenset(
    {
        "al",
        "approx",
        "ca",
        "cf",
        "ch",
        "cit",
        "co",
        "corp",
        "dept",
        "dr",
        "ed",
        "edn",
        "eds",
        "eg",
        "etc",
        "ff",
        "fig",
        "figs",
        "gen",
        "gov",
        "ibid",
        "ie",
        "inc",
        "jr",
        "loc",
        "ltd",
        "mr",
        "mrs",
        "ms",
        "no",
        "nos",
        "p",
        "para",
        "paras",
        "pp",
        "prof",
        "pt",
        "rep",
        "rev",
        "sec",
        "sen",
        "seq",
        "sr",
        "st",
        "univ",
        "v",
        "viz",
        "vol",
        "vols",
        "vs",
    }
)

_ET_FOLLOW_ABBREVS: Final[frozenset[str]] = frozenset({"al", "seq", "ux"})

_NUMBERED_LEGAL_DOC_LABELS: Final[frozenset[str]] = frozenset(
    {
        "annex",
        "article",
        "chapter",
        "clause",
        "part",
        "rule",
        "schedule",
        "section",
        "subsection",
        "title",
    }
)

_ARABIC_DESIGNATOR_RE: Final[re.Pattern[str]] = re.compile(r"^\d+(?:[.-]\d+)*[A-Za-z]?$")
_SINGLE_CHAR_ROMAN: Final[frozenset[str]] = frozenset({"I", "V", "X"})

_DOTTED_HONORIFIC_CORES: Final[frozenset[str]] = frozenset(
    {"dr", "gen", "gov", "mr", "mrs", "ms", "prof", "rep", "rev", "sen", "st"}
)

_EXTRA_UNHYPHENATED_PAIRS: Final[frozenset[tuple[str, str]]] = frozenset(
    {
        ("X", "chromosome"),
        ("X", "chromosomes"),
        ("Y", "chromosome"),
        ("Y", "chromosomes"),
    }
)

_MAX_HONORIFIC_FOLLOW_TOKENS: Final[int] = 3


def _is_single_upper_ascii(core: str) -> bool:
    return len(core) == 1 and "A" <= core <= "Z"


def _is_dotted_lower_abbrev(core: str) -> bool:
    if "." not in core or not core[0].islower():
        return False
    parts = core.split(".")
    return all(part.isalpha() for part in parts if part) and any(parts)


def _is_initial_period(core: str, trail: str) -> bool:
    return _is_single_upper_ascii(core) and trail == "."


def is_lowercase_non_content_token(
    core: str,
    trail: str,
    *,
    prev_core: str = "",
    prev_trail: str = "",
    next_core: str = "",
) -> bool:
    """Return True when a lowercase token is an abbreviation or binomial epithet, not prose."""
    if not core or not core[0].islower():
        return False
    if _is_dotted_lower_abbrev(core):
        return True
    if "." in trail and ".." not in trail and core.casefold() in NON_SENTENCE_ABBREV_CORES:
        return True
    if core.casefold() == "et" and not trail and next_core.casefold() in _ET_FOLLOW_ABBREVS:
        return True
    return _is_initial_period(prev_core, prev_trail) and core.isalpha()


def _abbreviated_binomial_indices(
    chunks: list[str],
    word_pos: list[int],
    split_affixes: Callable[[str], tuple[str, str, str]],
) -> set[int]:
    protected: set[int] = set()
    for pos_i in range(len(word_pos) - 1):
        cur_idx = word_pos[pos_i]
        _lc, cur_core, cur_trail = split_affixes(chunks[cur_idx])
        if not _is_initial_period(cur_core, cur_trail):
            continue
        _ln, next_core, _tn = split_affixes(chunks[word_pos[pos_i + 1]])
        if next_core.isalpha() and len(next_core) >= 2:
            protected.add(cur_idx)
    return protected


def _unhyphenated_letter_designator_indices(
    chunks: list[str],
    word_pos: list[int],
    split_affixes: Callable[[str], tuple[str, str, str]],
    pairs: frozenset[tuple[str, str]],
) -> set[int]:
    protected: set[int] = set()
    allowed_pairs = pairs | _EXTRA_UNHYPHENATED_PAIRS
    for pos_i in range(len(word_pos) - 1):
        cur_idx = word_pos[pos_i]
        _lc, cur_core, cur_trail = split_affixes(chunks[cur_idx])
        if cur_trail or not _is_single_upper_ascii(cur_core) or cur_core in {"A", "I"}:
            continue
        _ln, next_core, _tn = split_affixes(chunks[word_pos[pos_i + 1]])
        if (cur_core, next_core.casefold()) in allowed_pairs:
            protected.add(cur_idx)
    return protected


def _is_arabic_or_roman_number(core: str, roman_re: re.Pattern[str]) -> bool:
    if not core:
        return False
    if _ARABIC_DESIGNATOR_RE.fullmatch(core) is not None:
        return True
    if roman_re.fullmatch(core) is None:
        return False
    return len(core) >= 2 or core in _SINGLE_CHAR_ROMAN


def _numbered_legal_doc_indices(
    chunks: list[str],
    word_pos: list[int],
    split_affixes: Callable[[str], tuple[str, str, str]],
    roman_re: re.Pattern[str],
) -> set[int]:
    protected: set[int] = set()
    for pos_i in range(len(word_pos) - 1):
        cur_idx = word_pos[pos_i]
        _lc, cur_core, cur_trail = split_affixes(chunks[cur_idx])
        if (
            cur_trail
            or not cur_core
            or not cur_core[0].isupper()
            or cur_core.casefold() not in _NUMBERED_LEGAL_DOC_LABELS
        ):
            continue
        _ln, next_core, _tn = split_affixes(chunks[word_pos[pos_i + 1]])
        if _is_arabic_or_roman_number(next_core, roman_re):
            protected.add(cur_idx)
    return protected


def _is_valid_honorific_trigger(
    cur_core: str,
    cur_trail: str,
    next_core: str,
    *,
    is_common_word: Callable[[str], bool],
    title_case_minor: frozenset[str],
) -> bool:
    if not cur_core or not cur_core[0].isupper():
        return False
    if not next_core or not next_core[0].isupper() or next_core.casefold() in title_case_minor:
        return False
    low = cur_core.casefold()
    if low in _DOTTED_HONORIFIC_CORES:
        return (
            cur_trail.startswith(".")
            and ".." not in cur_trail
            and not any(ch in ",;:?!" for ch in cur_trail)
        )
    return cur_core == "Justice" and not cur_trail and not is_common_word(next_core)


def _honorific_and_saint_indices(
    chunks: list[str],
    word_pos: list[int],
    split_affixes: Callable[[str], tuple[str, str, str]],
    *,
    is_common_word: Callable[[str], bool],
    title_case_minor: frozenset[str],
) -> set[int]:
    protected: set[int] = set()
    for pos_i in range(len(word_pos) - 1):
        cur_idx = word_pos[pos_i]
        _lc, cur_core, cur_trail = split_affixes(chunks[cur_idx])
        _ln, next_core, _tn = split_affixes(chunks[word_pos[pos_i + 1]])
        if not _is_valid_honorific_trigger(
            cur_core,
            cur_trail,
            next_core,
            is_common_word=is_common_word,
            title_case_minor=title_case_minor,
        ):
            continue
        protected.add(cur_idx)
        taken_words = 0
        for scan in range(pos_i + 1, len(word_pos)):
            s_idx = word_pos[scan]
            _ls, s_core, s_trail = split_affixes(chunks[s_idx])
            if not s_core or not s_core[0].isupper() or s_core.casefold() in title_case_minor:
                break
            is_initial = _is_initial_period(s_core, s_trail)
            if taken_words >= 1 and not is_initial and is_common_word(s_core):
                break
            protected.add(s_idx)
            if not is_initial:
                taken_words += 1
                if s_trail or taken_words >= _MAX_HONORIFIC_FOLLOW_TOKENS:
                    break
    return protected


def _et_al_and_case_v_indices(
    chunks: list[str],
    word_pos: list[int],
    split_affixes: Callable[[str], tuple[str, str, str]],
    minor_words: frozenset[str],
) -> set[int]:
    protected: set[int] = set()
    for pos_i in range(1, len(word_pos) - 1):
        prev_idx = word_pos[pos_i - 1]
        cur_idx = word_pos[pos_i]
        next_idx = word_pos[pos_i + 1]
        _lp, prev_core, prev_trail = split_affixes(chunks[prev_idx])
        _lc, cur_core, cur_trail = split_affixes(chunks[cur_idx])
        _ln, next_core, next_trail = split_affixes(chunks[next_idx])
        if (
            prev_trail
            or not prev_core
            or not prev_core[0].isupper()
            or prev_core.casefold() in minor_words
        ):
            continue
        if (
            cur_core.casefold() == "et"
            and not cur_trail
            and next_core.casefold() == "al"
            and "." in next_trail
        ):
            protected.add(prev_idx)
        elif (
            cur_core == "v"
            and cur_trail == "."
            and next_core
            and next_core[0].isupper()
            and next_core.casefold() not in minor_words
        ):
            protected.add(prev_idx)
            protected.add(next_idx)
    return protected


def structural_phrase_indices(
    chunks: list[str],
    word_pos: list[int],
    split_affixes: Callable[[str], tuple[str, str, str]],
    *,
    is_common_word: Callable[[str], bool],
    hyphen_pairs: frozenset[tuple[str, str]],
    all_caps: bool = False,
) -> set[int]:
    """Return chunk indices protected by general scientific, legal, honorific, or citation patterns."""
    protected = _unhyphenated_letter_designator_indices(
        chunks, word_pos, split_affixes, hyphen_pairs
    )
    if all_caps:
        return protected
    protected |= _abbreviated_binomial_indices(chunks, word_pos, split_affixes)
    protected |= _numbered_legal_doc_indices(chunks, word_pos, split_affixes, ROMAN_UPPER)
    protected |= _honorific_and_saint_indices(
        chunks,
        word_pos,
        split_affixes,
        is_common_word=is_common_word,
        title_case_minor=TITLE_CASE_MINOR,
    )
    protected |= _et_al_and_case_v_indices(chunks, word_pos, split_affixes, MINOR_WORDS)
    return protected
