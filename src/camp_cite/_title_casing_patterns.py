"""General structural token, eponym, chemical-prefix, and quote-span helpers for title casing."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Sequence
from typing import Final

from camp_cite._title_casing_structure import MINOR_WORDS, ROMAN_UPPER, TITLE_CASE_MINOR

_UNICODE_VOWEL_BASES: Final[frozenset[str]] = frozenset("AEIOUYÆŒØ")
_DOTTED_INITIALISM_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Z](?:\.[A-Z])+$")
_DOTTED_LATIN_ABBREVS: Final[frozenset[str]] = frozenset({"e.g", "i.e", "a.m", "p.m"})
_HYPHEN_DASHES: Final[frozenset[str]] = frozenset({"-", "\u2010", "\u2011"})
_SINGLE_CHAR_RULER_ROMAN: Final[frozenset[str]] = frozenset({"V", "X"})
_BIOCHEMICAL_ROMAN_SUFFIXES: Final[tuple[str, ...]] = (
    "ase",
    "gen",
    "globin",
    "chrome",
    "leukin",
    "feron",
    "toxin",
    "statin",
    "tropin",
    "osin",
    "myosin",
    "tensin",
    "peptide",
    "protein",
    "virus",
    "bacter",
)
_CHEMICAL_PREFIX_LETTERS: Final[frozenset[str]] = frozenset({"D", "L", "N", "O", "S"})
_STRICT_CHEMICAL_PREFIX_LETTERS: Final[frozenset[str]] = frozenset({"E", "R", "Z"})
_CHEMICAL_UNAMBIGUOUS_SUFFIXES: Final[tuple[str, ...]] = (
    "dopa",
    "sylation",
    "ylation",
    "saccharide",
    "peptide",
    "glycan",
    "amide",
    "amine",
    "oxide",
    "mycin",
    "cillin",
    "statin",
    "azepam",
    "pril",
    "sartan",
    "olol",
    "cysteine",
    "arginine",
    "carnitine",
    "glutamine",
    "lysine",
    "tyrosine",
    "tryptophan",
    "proline",
    "alanine",
    "leucine",
    "valine",
    "histidine",
    "serine",
    "theanine",
    "methionine",
    "aspartate",
    "glutamate",
    "lactate",
    "pyruvate",
    "citrate",
    "succinate",
    "fumarate",
    "malate",
    "acetate",
    "phosphate",
    "sulfate",
    "chloride",
    "bromide",
    "iodide",
    "fluoride",
    "hydroxide",
)
_NON_SUGAR_OSE_WORDS: Final[frozenset[str]] = frozenset(
    {
        "chose",
        "close",
        "compose",
        "decompose",
        "diagnose",
        "dispose",
        "expose",
        "impose",
        "oppose",
        "overdose",
        "propose",
        "prose",
        "purpose",
        "suppose",
        "those",
        "transpose",
        "whose",
    }
)
_CHEMICAL_BROAD_SUFFIXES: Final[tuple[str, ...]] = (
    "ine",
    "ate",
    "ide",
    "yl",
    "ol",
    "one",
    "ane",
    "ene",
    "yne",
    "oic",
    "lation",
)
_CHEMICAL_ROOT_PREFIXES: Final[tuple[str, ...]] = (
    "acetyl",
    "methyl",
    "ethyl",
    "propyl",
    "butyl",
    "phenyl",
    "benzyl",
    "hydroxy",
    "nitroso",
    "amino",
    "chloro",
    "fluoro",
    "bromo",
    "iodo",
    "deoxy",
    "phospho",
    "sulfo",
    "glyco",
    "gluco",
    "galacto",
    "manno",
    "fructo",
    "ribo",
    "xylo",
    "adenosyl",
    "carboxy",
    "formyl",
    "malonyl",
    "succinyl",
    "palmitoyl",
    "myristoyl",
    "farnesyl",
    "geranyl",
)
_POSSESSIVE_EPONYM_HEADWORDS: Final[frozenset[str]] = frozenset(
    "algorithm anemia anaemia arteritis ataxia axiom bodies buffer burner cardiomyopathy "
    "cells chorea conjecture constant corollary correlation criterion curve cycle dermatitis "
    "diagram dilemma disease distance distribution dystrophy effect engine equation estimator "
    "fallacy field flask formula function functions group identity index inequality integral "
    "law laws lemma limit lymphoma machine manifold matrix method metric model modulus "
    "nephropathy neuropathy nodules number numbers operator palsy paradox pendulum "
    "phenomenon plot polynomial postulate principle ratio razor reagent reflex regression "
    "retinopathy ring rule sarcoma scale score sequence series sign solution space statistic "
    "syndrome test tetrad theorem thyroiditis transform transformation trap triad tube "
    "vasculitis wager wheel".split()
)
_NON_EPONYM_POSSESSIVE_STEMS: Final[frozenset[str]] = frozenset(
    "animal author bank body book brain cell century child children church city client "
    "clinic community company computer consumer country court customer data day decade "
    "doctor earth economy employee era family farmer father firm government group heart "
    "history hospital human industry judge kidney lawyer leader life liver lung machine "
    "man manager market men mind model month mother nation nature network nurse paper "
    "parent party patient people person physician plant policy program public reader region "
    "report researcher resident school science sector skin society software state student "
    "study system teacher team text time today tomorrow town tree union university user "
    "voter week woman women worker world writer year yesterday".split()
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
        base = unicodedata.normalize("NFD", ch)[0].upper()
        if base in _UNICODE_VOWEL_BASES:
            return True
    return False


def is_dotted_initialism(core: str, *, all_caps_input: bool = False) -> bool:
    """Return True for multi-period single-letter uppercase initialisms like ``U.S.`` or ``U.K.``."""
    if not core or "." not in core:
        return False
    if _DOTTED_INITIALISM_RE.fullmatch(core) is None:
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


def _looks_like_chemical_root(
    word: str, *, is_common_word: Callable[[str], bool], strict: bool = False
) -> bool:
    low = word.casefold()
    if len(low) < 4 or not low.isalpha():
        return False
    if not strict:
        if low.startswith(_CHEMICAL_ROOT_PREFIXES) or low.endswith(_CHEMICAL_UNAMBIGUOUS_SUFFIXES):
            return True
        if len(low) >= 5 and low.endswith("ose") and low not in _NON_SUGAR_OSE_WORDS:
            return True
    if is_common_word(word):
        return False
    return (
        low.startswith(_CHEMICAL_ROOT_PREFIXES)
        or low.endswith(_CHEMICAL_UNAMBIGUOUS_SUFFIXES)
        or low.endswith(_CHEMICAL_BROAD_SUFFIXES)
        or (len(low) >= 5 and low.endswith("ose"))
    )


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


def _has_eponym_headword_after(
    chunks: list[str],
    word_pos: list[int],
    pos_i: int,
    split_affixes: Callable[[str], tuple[str, str, str]],
) -> bool:
    if pos_i + 1 >= len(word_pos):
        return False
    _l1, w1, t1 = split_affixes(chunks[word_pos[pos_i + 1]])
    if w1.casefold() in _POSSESSIVE_EPONYM_HEADWORDS:
        return True
    if pos_i + 2 >= len(word_pos) or t1 or not w1:
        return False
    if not w1[0].isupper() or w1.casefold() in TITLE_CASE_MINOR:
        return False
    _l2, w2, _t2 = split_affixes(chunks[word_pos[pos_i + 2]])
    return w2.casefold() in _POSSESSIVE_EPONYM_HEADWORDS


def possessive_common_eponym_indices(
    chunks: list[str],
    word_pos: list[int],
    split_affixes: Callable[[str], tuple[str, str, str]],
) -> set[int]:
    """Protect possessive common-word eponyms before scientific/mathematical headwords."""
    protected: set[int] = set()
    for pos_i, cur_idx in enumerate(word_pos):
        _lc, core, trail = split_affixes(chunks[cur_idx])
        if trail or len(core) < 5 or not core[0].isupper():
            continue
        if core[-2:] not in ("'s", "\u2019s"):
            continue
        stem = core[:-2]
        stem_low = stem.casefold()
        if (
            not stem.isalpha()
            or not stem[1:].islower()
            or stem_low in TITLE_CASE_MINOR
            or stem_low in _NON_EPONYM_POSSESSIVE_STEMS
        ):
            continue
        if _has_eponym_headword_after(chunks, word_pos, pos_i, split_affixes):
            protected.add(cur_idx)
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
