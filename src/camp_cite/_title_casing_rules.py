"""Proper-noun, eponym, common-word, and scientific letter-designator title-casing rules."""

from __future__ import annotations

from collections.abc import Callable
from typing import Final

from camp_cite._title_casing_patterns import (
    all_caps_hyphen_code_sub_indices,
    chemical_prefix_sub_indices,
    possessive_common_eponym_indices,
    unlisted_roman_name_indices,
)
from camp_cite._title_casing_structure import structural_phrase_indices
from camp_cite._title_common_words import COMMON_ENGLISH_ACADEMIC_WORDS
from camp_cite._title_lexicon import (
    EPONYM_PROPER_NOUNS,
    EXTRA_PROPER_NOUN_PHRASES,
    GEOPOLITICAL_AND_HISTORICAL_PROPER_NOUNS,
    HYPHENATED_LETTER_DESIGNATOR_PAIRS,
    POSSESSIVE_ONLY_EPONYM_STEMS,
    SINGLE_LETTER_DESIGNATOR_STEMS,
    VERB_CAPABLE_A_STEMS,
    WORLD_CITY_AND_REGION_PROPER_NOUNS,
)
from camp_cite.proper_nouns import (
    geographic_phrase_word_indices,
    index_phrases,
    is_geographic_proper_noun,
    phrase_word_indices,
)

_HYPHEN_DASHES: Final[frozenset[str]] = frozenset({"-", "\u2010", "\u2011"})
_APOSTROPHES: Final[tuple[str, str]] = ("'", "\u2019")
_POSSESSIVE_S: Final[tuple[str, str]] = ("'s", "\u2019s")
_OPENING_SINGLE_QUOTES: Final[frozenset[str]] = frozenset({"'", "\u2018"})
_COORD_CONNECTORS: Final[frozenset[str]] = frozenset({"and", "or", "&", "/"})
_DESIGNATOR_FOLLOW_WORDS: Final[frozenset[str]] = frozenset(
    "about after and are as at before between by concerning during for from in into is of on or "
    "regarding than through to under versus via vs was were with within without &".split()
)
_NOUN_PRECEDERS: Final[frozenset[str]] = frozenset(
    "across among as at between both by each every for from in into of on per that the this "
    "through under with within".split()
)
_BARE_PROPER_CASEFOLD: Final[frozenset[str]] = frozenset(
    word.casefold()
    for word in (
        WORLD_CITY_AND_REGION_PROPER_NOUNS
        | GEOPOLITICAL_AND_HISTORICAL_PROPER_NOUNS
        | EPONYM_PROPER_NOUNS
    )
)
_NON_VERB_A_STEMS: Final[frozenset[str]] = SINGLE_LETTER_DESIGNATOR_STEMS - VERB_CAPABLE_A_STEMS
_EXTRA_PHRASES_BY_KEY, _EXTRA_PHRASE_LENGTHS = index_phrases(EXTRA_PROPER_NOUN_PHRASES)

_POSSESSIVE_COMMON_EXCLUSIONS: Final[frozenset[str]] = (
    COMMON_ENGLISH_ACADEMIC_WORDS
    | SINGLE_LETTER_DESIGNATOR_STEMS
    | frozenset("he here how it let she that there what when where who why".split())
)
_COMMON_DERIVATIONAL_SUFFIXES: Final[tuple[str, ...]] = (
    "isation",
    "ization",
    "ising",
    "izing",
    "ised",
    "ized",
    "tional",
    "sional",
    "ology",
    "ological",
    "graphy",
    "graphic",
    "metry",
    "metric",
    "pathy",
    "scopy",
    "ectomy",
    "tomy",
    "itis",
    "osis",
    "aemia",
    "emia",
    "genesis",
    "stasis",
    "lysis",
    "protein",
    "tron",
    "oma",
    "cracy",
    "cratic",
    "ency",
    "ancy",
    "ture",
    "tion",
    "sion",
    "ment",
    "ness",
    "able",
    "ible",
    "ical",
    "ically",
    "iveness",
    "ativity",
    "ality",
    "ility",
    "osity",
    "arity",
    "ship",
    "hood",
    "less",
    "ward",
    "wards",
    "ful",
    "fully",
    "ingly",
    "edly",
    "ative",
    "itive",
    "atory",
    "tory",
    "ance",
    "ence",
    "ious",
    "eous",
    "uous",
    "ous",
)
_COMMON_PREFIXES: Final[tuple[str, ...]] = (
    "archaeo",
    "archeo",
    "counter",
    "electro",
    "pseudo",
    "psycho",
    "techno",
    "thermo",
    "cardio",
    "inter",
    "intra",
    "macro",
    "micro",
    "multi",
    "neuro",
    "paleo",
    "proto",
    "quasi",
    "socio",
    "super",
    "trans",
    "ultra",
    "under",
    "cyber",
    "extra",
    "hydro",
    "hyper",
    "infra",
    "anti",
    "auto",
    "cross",
    "down",
    "hemi",
    "hypo",
    "mega",
    "meta",
    "mini",
    "mono",
    "nano",
    "over",
    "para",
    "poly",
    "post",
    "self",
    "semi",
    "tele",
    "bio",
    "dis",
    "eco",
    "geo",
    "mis",
    "neo",
    "non",
    "out",
    "pre",
    "pro",
    "sub",
    "tri",
    "uni",
    "bi",
    "co",
    "de",
    "ex",
    "il",
    "im",
    "in",
    "ir",
    "re",
    "un",
    "up",
)
_INFLECTION_RULES: Final[tuple[tuple[str, str], ...]] = (
    ("ies", "y"),
    ("ied", "y"),
    ("ves", "f"),
    ("ves", "fe"),
    ("ing", ""),
    ("ing", "e"),
    ("ed", ""),
    ("ed", "e"),
    ("es", ""),
    ("s", ""),
    ("er", ""),
    ("er", "e"),
    ("or", ""),
    ("or", "e"),
    ("est", ""),
    ("est", "e"),
    ("ly", ""),
    ("ty", ""),
    ("ic", ""),
    ("al", ""),
    ("ity", ""),
    ("ity", "e"),
    ("ist", ""),
    ("ism", ""),
    ("ize", ""),
    ("ise", ""),
)


def _matches_stem_or_inflection(word_low: str) -> bool:
    if word_low in _POSSESSIVE_COMMON_EXCLUSIONS:
        return True
    if len(word_low) >= 6 and word_low.endswith(_COMMON_DERIVATIONAL_SUFFIXES):
        return True
    for suffix, repl in _INFLECTION_RULES:
        if len(word_low) > len(suffix) + 2 and word_low.endswith(suffix):
            base = word_low[: -len(suffix)] + repl
            if base in _POSSESSIVE_COMMON_EXCLUSIONS:
                return True
            if (
                len(base) >= 3
                and base[-1] == base[-2]
                and base[:-1] in _POSSESSIVE_COMMON_EXCLUSIONS
            ):
                return True
    return False


def _is_common_word_stem(word_low: str) -> bool:
    if _matches_stem_or_inflection(word_low):
        return True
    if len(word_low) >= 5 and word_low.endswith("s"):
        if _matches_stem_or_inflection(word_low[:-1]):
            return True
        if word_low.endswith("es") and _matches_stem_or_inflection(word_low[:-2]):
            return True
    return False


def is_common_english_academic_word(word: str) -> bool:
    """Return True when ``word`` is a common English or academic word (not an uncertain proper noun)."""
    low = word.replace("\u2019", "'").casefold()
    if low.endswith("'s"):
        low = low[:-2]
    elif low.endswith("'"):
        low = low[:-1]
    if len(low) <= 2 or not low.isalpha():
        return True
    if _is_common_word_stem(low):
        return True
    for prefix in _COMMON_PREFIXES:
        if len(low) > len(prefix) + 3 and low.startswith(prefix):
            if _is_common_word_stem(low[len(prefix) :]):
                return True
    return False


def _strip_possessive_suffix(core: str) -> tuple[str, bool]:
    if len(core) > 2 and core[-2:] in _POSSESSIVE_S:
        return core[:-2], True
    if len(core) > 1 and core[-1] in _APOSTROPHES:
        return core[:-1], True
    return core, False


def _is_single_upper_ascii_letter(core: str) -> bool:
    return len(core) == 1 and "A" <= core <= "Z"


def _is_possessive_eponym(stem: str) -> bool:
    stem_low = stem.casefold()
    if stem_low in POSSESSIVE_ONLY_EPONYM_STEMS or stem_low in _BARE_PROPER_CASEFOLD:
        return True
    if is_geographic_proper_noun(stem):
        return True
    if len(stem) >= 3 and stem.isalpha() and stem[0].isupper() and stem[1:].islower():
        return not is_common_english_academic_word(stem)
    return False


def is_protected_token(
    core: str,
    *,
    prev_core: str = "",
    all_caps_input: bool = False,
) -> bool:
    """Return True when ``core`` is a proper noun, eponym, or single-letter scientific designator."""
    if not core:
        return False
    if _is_single_upper_ascii_letter(core):
        prev_low = prev_core.casefold()
        if core == "A":
            return prev_low in _NON_VERB_A_STEMS
        return prev_low in SINGLE_LETTER_DESIGNATOR_STEMS
    if all_caps_input or not core[0].isupper():
        return False
    if is_geographic_proper_noun(core):
        return True
    stem, had_possessive = _strip_possessive_suffix(core)
    if stem.casefold() in _BARE_PROPER_CASEFOLD:
        return True
    if had_possessive and _is_possessive_eponym(stem):
        return True
    return False


def letter_hyphen_sub_indices(
    subparts: list[str],
    split_affixes: Callable[[str], tuple[str, str, str]],
    *,
    all_caps: bool = False,
) -> set[int]:
    """Identify subpart indices for hyphenated single-letter scientific/technical compounds like ``T-cell``."""
    protected: set[int] = set()
    for si in range(len(subparts) - 2):
        if subparts[si + 1] not in _HYPHEN_DASHES:
            continue
        _l1, c1, _t1 = split_affixes(subparts[si])
        _l2, c2, _t2 = split_affixes(subparts[si + 2])
        if (
            _is_single_upper_ascii_letter(c1)
            and (c1, c2.casefold()) in HYPHENATED_LETTER_DESIGNATOR_PAIRS
        ):
            protected.add(si)
    protected |= chemical_prefix_sub_indices(
        subparts, split_affixes, is_common_word=is_common_english_academic_word
    )
    if all_caps:
        protected |= all_caps_hyphen_code_sub_indices(
            subparts, split_affixes, is_common_word=is_common_english_academic_word
        )
    return protected


def _is_verb_capable_a_designator(
    chunks: list[str],
    word_pos: list[int],
    pos_i: int,
    cur_trail: str,
    split_affixes: Callable[[str], tuple[str, str, str]],
) -> bool:
    prev2_low = ""
    if pos_i >= 2:
        _l2, prev2_core, _t2 = split_affixes(chunks[word_pos[pos_i - 2]])
        prev2_low = prev2_core.casefold()
        if prev2_low == "to":
            return False
    if cur_trail or pos_i == len(word_pos) - 1:
        return True
    _ln, next_core, _tn = split_affixes(chunks[word_pos[pos_i + 1]])
    if next_core.casefold() in _DESIGNATOR_FOLLOW_WORDS or any(ch.isdigit() for ch in next_core):
        return True
    return prev2_low in _NOUN_PRECEDERS


def _designator_word_indices(
    chunks: list[str],
    word_pos: list[int],
    split_affixes: Callable[[str], tuple[str, str, str]],
) -> set[int]:
    protected: set[int] = set()
    for pos_i in range(1, len(word_pos)):
        cur_idx = word_pos[pos_i]
        prev_idx = word_pos[pos_i - 1]
        _l_prev, prev_core, prev_trail = split_affixes(chunks[prev_idx])
        _l_cur, cur_core, cur_trail = split_affixes(chunks[cur_idx])
        if prev_trail or not _is_single_upper_ascii_letter(cur_core):
            continue
        prev_low = prev_core.casefold()
        if prev_low not in SINGLE_LETTER_DESIGNATOR_STEMS:
            continue
        if cur_core == "A" and prev_low in VERB_CAPABLE_A_STEMS:
            if not _is_verb_capable_a_designator(chunks, word_pos, pos_i, cur_trail, split_affixes):
                continue
        protected.add(cur_idx)
        scan = pos_i + 1
        allow_next = "," in cur_trail
        while scan < len(word_pos):
            nxt_idx = word_pos[scan]
            _ln, nxt_core, nxt_trail = split_affixes(chunks[nxt_idx])
            if nxt_core.casefold() in _COORD_CONNECTORS and not nxt_trail:
                allow_next = True
                scan += 1
                continue
            if allow_next and _is_single_upper_ascii_letter(nxt_core):
                protected.add(nxt_idx)
                allow_next = "," in nxt_trail
                scan += 1
                continue
            break
    return protected


def _trailing_apostrophe_eponym_indices(
    chunks: list[str],
    word_pos: list[int],
    split_affixes: Callable[[str], tuple[str, str, str]],
) -> set[int]:
    protected: set[int] = set()
    for idx in word_pos:
        lead, core, trail = split_affixes(chunks[idx])
        if (
            core
            and core[0].isupper()
            and trail
            and trail[0] in _APOSTROPHES
            and not any(ch in _OPENING_SINGLE_QUOTES for ch in lead)
            and _is_possessive_eponym(core)
        ):
            protected.add(idx)
    return protected


def phrase_indices(
    chunks: list[str],
    split_affixes: Callable[[str], tuple[str, str, str]],
    *,
    all_caps: bool = False,
) -> set[int]:
    """Return chunk indices protected by geographic, historical, eponym, or designator rules."""
    word_pos = [idx for idx, ch in enumerate(chunks) if ch and not ch.isspace()]
    protected = _designator_word_indices(chunks, word_pos, split_affixes)
    protected |= structural_phrase_indices(
        chunks,
        word_pos,
        split_affixes,
        is_common_word=is_common_english_academic_word,
        hyphen_pairs=HYPHENATED_LETTER_DESIGNATOR_PAIRS,
        all_caps=all_caps,
    )
    if all_caps:
        return protected
    protected |= geographic_phrase_word_indices(chunks, split_affixes)
    protected |= phrase_word_indices(
        chunks,
        split_affixes,
        phrases_by_key=_EXTRA_PHRASES_BY_KEY,
        phrase_lengths=_EXTRA_PHRASE_LENGTHS,
    )
    protected |= _trailing_apostrophe_eponym_indices(chunks, word_pos, split_affixes)
    protected |= unlisted_roman_name_indices(
        chunks, word_pos, split_affixes, is_common_word=is_common_english_academic_word
    )
    protected |= possessive_common_eponym_indices(chunks, word_pos, split_affixes)
    return protected
