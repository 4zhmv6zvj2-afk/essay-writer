"""General structural token, chemical-prefix, Roman-name, and quote-span helpers for title casing."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Sequence
from typing import Final

from camp_cite._title_casing_structure import MINOR_WORDS, ROMAN_UPPER

_UNICODE_VOWEL_BASES: Final[frozenset[str]] = frozenset("AEIOUYÆŒØ")
_DOTTED_INITIALISM_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Z](?:\.[A-Z])+$")
_DOTTED_LATIN_ABBREVS: Final[frozenset[str]] = frozenset({"e.g", "i.e", "a.m", "p.m"})
_HYPHEN_DASHES: Final[frozenset[str]] = frozenset({"-", "\u2010", "\u2011"})
_SINGLE_CHAR_RULER_ROMAN: Final[frozenset[str]] = frozenset({"V", "X"})
_BIOCHEMICAL_ROMAN_SUFFIXES: Final[tuple[str, ...]] = tuple(
    "ase gen globin chrome leukin feron toxin statin tropin osin myosin tensin peptide protein "
    "virus bacter".split()
)
_CHEMICAL_PREFIX_LETTERS: Final[frozenset[str]] = frozenset("DLNOS")
_STRICT_CHEMICAL_PREFIX_LETTERS: Final[frozenset[str]] = frozenset("ERZ")
_CHEMICAL_UNAMBIGUOUS_SUFFIXES: Final[tuple[str, ...]] = tuple(
    "dopa ylation saccharide peptide glycan amide amine oxide mycin cillin statin azepam pril "
    "sartan olol cysteine arginine carnitine glutamine lysine tyrosine tryptophan proline alanine "
    "leucine valine histidine serine theanine methionine aspartate glutamate lactate pyruvate "
    "citrate succinate fumarate malate acetate phosphate sulfate chloride bromide iodide fluoride "
    "hydroxide".split()
)
_NON_SUGAR_OSE_WORDS: Final[frozenset[str]] = frozenset(
    "chose close compose decompose diagnose dispose expose impose oppose overdose propose prose "
    "purpose suppose those transpose whose".split()
)
_CHEMICAL_BROAD_SUFFIXES: Final[tuple[str, ...]] = tuple(
    "ine ate ide yl ol one ane ene yne oic lation".split()
)
_CHEMICAL_ROOT_PREFIXES: Final[tuple[str, ...]] = tuple(
    "acetyl methyl ethyl propyl butyl phenyl benzyl hydroxy nitroso amino chloro fluoro bromo "
    "iodo deoxy phospho sulfo glyco gluco galacto manno fructo ribo xylo adenosyl carboxy formyl "
    "malonyl succinyl palmitoyl myristoyl farnesyl geranyl".split()
)
_QUOTE_PAIRS: Final[dict[str, str]] = {
    '"': '"',
    "\u201c": "\u201d",
    "'": "'",
    "\u2018": "\u2019",
}


def has_vowel(letters: Sequence[str]) -> bool:
    """Return True when ``letters`` contains an ASCII or Latin-diacritic vowel."""
    for ch in letters:
        if unicodedata.normalize("NFD", ch)[0].upper() in _UNICODE_VOWEL_BASES:
            return True
    return False


def is_dotted_initialism(core: str, *, all_caps_input: bool = False) -> bool:
    """Return True for multi-period single-letter uppercase initialisms like ``U.S.`` or ``U.K.``."""
    if not core or "." not in core or _DOTTED_INITIALISM_RE.fullmatch(core) is None:
        return False
    return not (all_caps_input and core.casefold() in _DOTTED_LATIN_ABBREVS)


def all_caps_hyphen_code_sub_indices(
    subparts: list[str],
    split_affixes: Callable[[str], tuple[str, str, str]],
    *,
    is_common_word: Callable[[str], bool],
) -> set[int]:
    """Protect short uppercase code segments preceding a numeric segment in all-caps tokens."""
    digit_positions = [
        si
        for si in range(0, len(subparts), 2)
        if any(ch.isdigit() for ch in split_affixes(subparts[si])[1])
    ]
    if not digit_positions:
        return set()
    last_digit_pos = digit_positions[-1]
    protected: set[int] = set()
    for si in range(0, last_digit_pos, 2):
        _l, core, _t = split_affixes(subparts[si])
        if not core or not core.isalpha() or not core.isupper():
            continue
        if len(core) == 1:
            protected.add(si)
        elif len(core) == 2 and core.casefold() not in MINOR_WORDS:
            protected.add(si)
        elif 3 <= len(core) <= 6 and not is_common_word(core):
            protected.add(si)
    return protected


def _is_unambiguous_chemical_root(low: str) -> bool:
    return (
        low.startswith(_CHEMICAL_ROOT_PREFIXES)
        or low.endswith(_CHEMICAL_UNAMBIGUOUS_SUFFIXES)
        or (len(low) >= 5 and low.endswith("ose") and low not in _NON_SUGAR_OSE_WORDS)
    )


def _looks_like_chemical_root(
    word: str, *, is_common_word: Callable[[str], bool], strict: bool = False
) -> bool:
    low = word.casefold()
    if len(low) < 4 or not low.isalpha():
        return False
    unambiguous = _is_unambiguous_chemical_root(low)
    if not strict and unambiguous:
        return True
    if is_common_word(word):
        return False
    return unambiguous or low.endswith(_CHEMICAL_BROAD_SUFFIXES)


def chemical_prefix_sub_indices(
    subparts: list[str],
    split_affixes: Callable[[str], tuple[str, str, str]],
    *,
    is_common_word: Callable[[str], bool],
) -> set[int]:
    """Protect IUPAC single-letter stereochemical/atom prefixes like ``N-`` and ``D-``."""
    protected: set[int] = set()
    for si in range(len(subparts) - 2):
        if subparts[si + 1] not in _HYPHEN_DASHES:
            continue
        _l1, c1, _t1 = split_affixes(subparts[si])
        _l2, c2, _t2 = split_affixes(subparts[si + 2])
        if len(c1) != 1 or not c1.isupper() or not c2:
            continue
        if c1 in _CHEMICAL_PREFIX_LETTERS and (
            c2.casefold() == "linked"
            or _looks_like_chemical_root(c2, is_common_word=is_common_word, strict=False)
        ):
            protected.add(si)
        elif c1 in _STRICT_CHEMICAL_PREFIX_LETTERS and _looks_like_chemical_root(
            c2, is_common_word=is_common_word, strict=True
        ):
            protected.add(si)
    return protected


def unlisted_roman_name_indices(
    chunks: list[str],
    word_pos: list[int],
    split_affixes: Callable[[str], tuple[str, str, str]],
    *,
    is_common_word: Callable[[str], bool],
) -> set[int]:
    """Protect capitalized non-common personal/ruler names preceding Roman numerals."""
    protected: set[int] = set()
    for pos_i in range(1, len(word_pos)):
        _lc, cur_core, _tc = split_affixes(chunks[word_pos[pos_i]])
        if not cur_core or ROMAN_UPPER.fullmatch(cur_core) is None:
            continue
        if len(cur_core) == 1 and cur_core not in _SINGLE_CHAR_RULER_ROMAN:
            continue
        prev_idx = word_pos[pos_i - 1]
        _lp, prev_core, prev_trail = split_affixes(chunks[prev_idx])
        if (
            prev_trail
            or len(prev_core) < 3
            or not prev_core.isalpha()
            or not prev_core[0].isupper()
            or is_common_word(prev_core)
            or prev_core.casefold().endswith(_BIOCHEMICAL_ROMAN_SUFFIXES)
        ):
            continue
        protected.add(prev_idx)
    return protected


def quoted_word_indices(
    chunks: list[str],
    word_pos: list[int],
    split_affixes: Callable[[str], tuple[str, str, str]],
) -> set[int]:
    """Return word chunk indices falling inside paired quotation marks."""
    quoted: set[int] = set()
    active_close: str | None = None
    span_indices: list[int] = []
    for idx in word_pos:
        lead, _core, trail = split_affixes(chunks[idx])
        if active_close is None:
            for ch in lead:
                if ch in _QUOTE_PAIRS:
                    active_close = _QUOTE_PAIRS[ch]
                    span_indices = [idx]
                    if active_close in trail:
                        quoted.update(span_indices)
                        active_close = None
                        span_indices = []
                    break
        else:
            span_indices.append(idx)
            if active_close in trail:
                quoted.update(span_indices)
                active_close = None
                span_indices = []
    return quoted
