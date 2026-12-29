"""Proper-noun, eponym, and scientific letter-designator title-casing protection rules."""

from __future__ import annotations

from collections.abc import Callable
from typing import Final, Literal

from camp_cite._title_casing_advisory import is_common_english_academic_word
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
from camp_cite.proper_nouns import geographic_phrase_word_indices, is_geographic_proper_noun

_PartCaseRule = Literal["first", "internal", "connector"]
_HYPHEN_DASHES: Final[frozenset[str]] = frozenset({"-", "\u2010", "\u2011"})
_APOSTROPHES: Final[tuple[str, str]] = ("'", "\u2019")
_POSSESSIVE_S: Final[tuple[str, str]] = ("'s", "\u2019s")
_OPENING_SINGLE_QUOTES: Final[frozenset[str]] = frozenset({"'", "\u2018"})
_COORD_CONNECTORS: Final[frozenset[str]] = frozenset({"and", "or", "&", "/"})
_BARE_PROPER_CASEFOLD: Final[frozenset[str]] = frozenset(
    word.casefold()
    for word in (
        WORLD_CITY_AND_REGION_PROPER_NOUNS
        | GEOPOLITICAL_AND_HISTORICAL_PROPER_NOUNS
        | EPONYM_PROPER_NOUNS
    )
)
_NON_VERB_A_STEMS: Final[frozenset[str]] = SINGLE_LETTER_DESIGNATOR_STEMS - VERB_CAPABLE_A_STEMS


def _normalize_phrase_token(token: str) -> str:
    return token.replace("\u2019", "'").casefold()


def _part_case_rule(part: str) -> _PartCaseRule:
    if part and part[0].isupper():
        return "first"
    if any(ch.isupper() for ch in part):
        return "internal"
    return "connector"


def _matches_part_case(core: str, rule: _PartCaseRule) -> bool:
    if rule == "connector":
        return True
    if not core:
        return False
    if rule == "first":
        return core[0].isupper()
    return any(ch.isupper() for ch in core)


_EXTRA_PHRASES_BY_KEY: Final[dict[tuple[str, ...], tuple[_PartCaseRule, ...]]] = {
    tuple(_normalize_phrase_token(part) for part in phrase.split()): tuple(
        _part_case_rule(part) for part in phrase.split()
    )
    for phrase in EXTRA_PROPER_NOUN_PHRASES
}
_EXTRA_PHRASE_LENGTHS: Final[tuple[int, ...]] = tuple(
    sorted({len(phrase) for phrase in _EXTRA_PHRASES_BY_KEY}, reverse=True)
)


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
    return protected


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
        if cur_core == "A" and prev_low in VERB_CAPABLE_A_STEMS and pos_i >= 2:
            _l2, prev2_core, _t2 = split_affixes(chunks[word_pos[pos_i - 2]])
            if prev2_core.casefold() == "to":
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


def _extra_phrase_indices(
    chunks: list[str],
    word_pos: list[int],
    split_affixes: Callable[[str], tuple[str, str, str]],
) -> set[int]:
    protected: set[int] = set()
    for pos_i in range(len(word_pos)):
        for length in _EXTRA_PHRASE_LENGTHS:
            if pos_i + length > len(word_pos):
                continue
            idxs = word_pos[pos_i : pos_i + length]
            if any(split_affixes(chunks[idx])[2] for idx in idxs[:-1]):
                continue
            cores = [split_affixes(chunks[idx])[1] for idx in idxs]
            key = tuple(
                _normalize_phrase_token(
                    _strip_possessive_suffix(core)[0] if k == length - 1 else core
                )
                for k, core in enumerate(cores)
            )
            rules = _EXTRA_PHRASES_BY_KEY.get(key)
            if rules is None:
                continue
            if all(_matches_part_case(core, rule) for core, rule in zip(cores, rules, strict=True)):
                protected.update(
                    idx for idx, rule in zip(idxs, rules, strict=True) if rule != "connector"
                )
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
    if all_caps:
        return protected
    protected |= geographic_phrase_word_indices(chunks, split_affixes)
    protected |= _extra_phrase_indices(chunks, word_pos, split_affixes)
    protected |= _trailing_apostrophe_eponym_indices(chunks, word_pos, split_affixes)
    return protected
