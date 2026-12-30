"""Structural title-casing rules for abbreviations, legal/scientific designators, and honorifics."""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Final

from camp_cite._title_casing_honorifics import (
    generational_suffix_indices,
    honorific_and_saint_indices,
)
from camp_cite._title_lexicon import BINOMIAL_SPECIES_PAIRS, MIXED_CASE_ACRONYMS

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

ROMAN_LEAD_UPPER: Final[re.Pattern[str]] = re.compile(
    r"^(?:X{1,3}(?:IX|IV|V?I{0,3})|IX|IV|V?I{1,3}|V)$"
)

KNOWN_ACRONYMS: Final[frozenset[str]] = frozenset(
    "ACM ACS AI AIDS APA API APS BBC BMJ CDC COVID CRISPR CT DNA ECG EEG EKG EMBO EU FASEB FDA "
    "FEBS GDP HIV HTTP HTTPS ICT IEEE IMF IPCC IT JAMA JMLR LLM MLA MRI NASA NATO NEJM NHS NICE "
    "NIH NLP OECD ONS PLOS PNAS RNA SIAM SPIE SQL SSRN UK UN UNESCO UNICEF URL US USA WHO WTO".split()
)

ROMAN_PROPER_NAMES: Final[frozenset[str]] = frozenset(
    "charles edward elizabeth george henry james king louis paul pope queen richard william".split()
)

ROMAN_LEAD_WORDS: Final[frozenset[str]] = ROMAN_PROPER_NAMES | frozenset(
    "war part type stage phase grade class chapter section volume vol world".split()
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

_EXTRA_UNHYPHENATED_PAIRS: Final[frozenset[tuple[str, str]]] = frozenset(
    {
        ("X", "chromosome"),
        ("X", "chromosomes"),
        ("Y", "chromosome"),
        ("Y", "chromosomes"),
    }
)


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


def single_letter_range_word_indices(
    chunks: list[str],
    split_affixes: Callable[[str], tuple[str, str, str]],
) -> set[int]:
    """Identify word chunk indices of single-letter ranges like ``A to Z``."""
    word_pos = [idx for idx, ch in enumerate(chunks) if ch and not ch.isspace()]
    protected: set[int] = set()
    for pos_i in range(len(word_pos) - 2):
        idx1, idx2, idx3 = word_pos[pos_i], word_pos[pos_i + 1], word_pos[pos_i + 2]
        _l1, c1, t1 = split_affixes(chunks[idx1])
        _l2, c2, t2 = split_affixes(chunks[idx2])
        _l3, c3, _t3 = split_affixes(chunks[idx3])
        if (
            not t1
            and not t2
            and len(c1) == 1
            and c1.isalpha()
            and c1.isupper()
            and c2.casefold() == "to"
            and len(c3) == 1
            and c3.isalpha()
            and c3.isupper()
        ):
            protected.add(idx1)
            protected.add(idx3)
    return protected


def protected_roman_phrase_word_indices(
    chunks: list[str],
    split_affixes: Callable[[str], tuple[str, str, str]],
) -> set[int]:
    """Identify word chunk indices belonging to proper Roman phrases (e.g. 'World War II', 'Henry VIII')."""
    word_pos = [idx for idx, ch in enumerate(chunks) if ch and not ch.isspace()]
    protected: set[int] = set()
    for pos_i, chunk_idx in enumerate(word_pos):
        _lc, cur_core, _tc = split_affixes(chunks[chunk_idx])
        if not cur_core or ROMAN_LEAD_UPPER.fullmatch(cur_core) is None or pos_i < 1:
            continue
        prev_idx = word_pos[pos_i - 1]
        _l, prev_core, _t = split_affixes(chunks[prev_idx])
        if not prev_core or not prev_core[0].isupper():
            continue
        prev_low = prev_core.casefold()
        if prev_low in ROMAN_PROPER_NAMES:
            protected.add(prev_idx)
            if pos_i >= 2 and prev_low == "paul":
                prev2_idx = word_pos[pos_i - 2]
                if split_affixes(chunks[prev2_idx])[1].casefold() == "john":
                    protected.add(prev2_idx)
        elif prev_low == "war" and pos_i >= 2:
            prev2_idx = word_pos[pos_i - 2]
            prev2_core = split_affixes(chunks[prev2_idx])[1]
            if prev2_core.casefold() == "world" and prev2_core[0].isupper():
                protected.add(prev2_idx)
                protected.add(prev_idx)
    return protected


def binomial_species_indices(
    chunks: list[str],
    split_affixes: Callable[[str], tuple[str, str, str]],
) -> tuple[set[int], set[int]]:
    """Return ``(genus_indices, epithet_indices)`` for known binomial species pairs."""
    word_pos = [idx for idx, ch in enumerate(chunks) if ch and not ch.isspace()]
    genus_indices: set[int] = set()
    epithet_indices: set[int] = set()
    for pos_i in range(len(word_pos) - 1):
        g_idx, e_idx = word_pos[pos_i], word_pos[pos_i + 1]
        _lg, g_core, g_trail = split_affixes(chunks[g_idx])
        if g_trail or not g_core or not g_core[0].isupper():
            continue
        _le, e_core, _te = split_affixes(chunks[e_idx])
        if not e_core:
            continue
        e_stem = e_core[:-2] if len(e_core) > 2 and e_core[-2:] in ("'s", "\u2019s") else e_core
        if (g_core.casefold(), e_stem.casefold()) in BINOMIAL_SPECIES_PAIRS:
            genus_indices.add(g_idx)
            epithet_indices.add(e_idx)
    return genus_indices, epithet_indices


def resolve_sentence_word_overrides(
    chunks: list[str],
    split_affixes: Callable[[str], tuple[str, str, str]],
    *,
    all_caps: bool,
    rule_phrase_protected: set[int],
) -> tuple[set[int], set[int], dict[int, tuple[str, str]]]:
    """Compute protected sets and per-chunk ``(token_kind, text)`` overrides for sentence casing."""
    range_protected = single_letter_range_word_indices(chunks, split_affixes)
    genus_indices, epithet_indices = binomial_species_indices(chunks, split_affixes)
    roman_phrase_indices = protected_roman_phrase_word_indices(chunks, split_affixes)
    phrase_protected = (
        range_protected | rule_phrase_protected
        if all_caps
        else roman_phrase_indices | rule_phrase_protected | range_protected
    )
    guard_protected = phrase_protected | genus_indices | epithet_indices
    overrides: dict[int, tuple[str, str]] = {}
    for idx in genus_indices | (roman_phrase_indices if all_caps else set()):
        _lead, core, _trail = split_affixes(chunks[idx])
        if core:
            overrides[idx] = ("properNoun", core[0].upper() + core[1:].lower())
    for idx in epithet_indices:
        _lead, core, _trail = split_affixes(chunks[idx])
        if core:
            overrides[idx] = ("plainWord", core.lower())
    if all_caps:
        for idx, chunk in enumerate(chunks):
            if not chunk or chunk.isspace() or idx in overrides:
                continue
            _lead, core, _trail = split_affixes(chunk)
            if core in MIXED_CASE_ACRONYMS:
                overrides[idx] = ("acronym", MIXED_CASE_ACRONYMS[core])
    return phrase_protected, guard_protected, overrides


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
    protected |= _abbreviated_binomial_indices(chunks, word_pos, split_affixes)
    if all_caps:
        return protected
    protected |= _numbered_legal_doc_indices(chunks, word_pos, split_affixes, ROMAN_UPPER)
    protected |= honorific_and_saint_indices(
        chunks,
        word_pos,
        split_affixes,
        is_common_word=is_common_word,
        title_case_minor=TITLE_CASE_MINOR,
    )
    protected |= generational_suffix_indices(
        chunks,
        word_pos,
        split_affixes,
        is_common_word=is_common_word,
        title_case_minor=TITLE_CASE_MINOR,
    )
    protected |= _et_al_and_case_v_indices(chunks, word_pos, split_affixes, MINOR_WORDS)
    return protected
