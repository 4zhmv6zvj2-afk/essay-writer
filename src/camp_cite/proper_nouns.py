"""Common geographic proper nouns and multi-word phrases preserved in sentence case."""

from __future__ import annotations

from collections.abc import Callable
from typing import Final

GEOGRAPHIC_PROPER_NOUNS: Final[frozenset[str]] = frozenset(
    " ".join(
        (
            "Afghanistan Africa African Albania Algeria America American Americas Andes Angola",
            "Antarctic Antarctica Arabia Arabian Arctic Argentina Argentine Asia Asian Atlantic",
            "Australasia Australia Australian Austria Austrian Balkans Baltic Bangladesh Bangladeshi",
            "Belgian Belgium Bolivia Botswana Brazil Brazilian Britain British Bulgaria Cambodia",
            "Cameroon Canada Canadian Caribbean Chile Chilean China Chinese Colombia Colombian",
            "Congo Croatia Cuba Cyprus Danish Denmark Dutch Ecuador Egypt Egyptian England English",
            "Ethiopia Ethiopian Eurasia Europe European Fiji Finland Finnish France French German",
            "Germany Ghana Ghanaian Greece Greek Greenland Guatemala Himalayas Hungarian Hungary",
            "Iceland India Indian Indonesia Indonesian Iran Iranian Iraq Iraqi Ireland Irish Israel",
            "Israeli Italy Italian Jamaica Japan Japanese Jordan Kazakhstan Kenya Kenyan Korea",
            "Korean Kuwait Laos Lebanon London Madagascar Malawi Malaysia Malaysian Mediterranean",
            "Melbourne Mexican Mexico Mongolia Moroccan Morocco Mozambique Myanmar Namibia Nepal",
            "Netherlands Nigeria Nigerian Nordic Norway Norwegian Oceania Oman Pacific Pakistan",
            "Pakistani Palestine Panama Paris Peru Peruvian Philippine Philippines Poland Polish",
            "Portugal Portuguese Qatar Romania Russia Russian Rwanda Sahara Saharan Scandinavia",
            "Scandinavian Scotland Scottish Senegal Serbia Singapore Singaporean Slovakia Slovenia",
            "Somalia Spain Spanish Sudan Sweden Swedish Swiss Switzerland Sydney Syria Taiwan",
            "Taiwanese Tanzania Tanzanian Thai Thailand Tokyo Toronto Tunisia Turkey Turkish",
            "Türkiye Uganda Ukraine Ukrainian Uruguay Venezuela Vietnam Vietnamese Wales Welsh",
            "Zambia Zimbabwe",
        )
    ).split()
)

GEOGRAPHIC_PROPER_NOUN_PHRASES: Final[frozenset[str]] = frozenset(
    (
        "Atlantic Ocean",
        "Buenos Aires",
        "Cape Town",
        "Central America",
        "Central Asia",
        "Central Europe",
        "Costa Rica",
        "Czech Republic",
        "Dominican Republic",
        "East Africa",
        "East Asia",
        "East Timor",
        "Eastern Europe",
        "El Salvador",
        "European Union",
        "Great Britain",
        "Hong Kong",
        "Indian Ocean",
        "Ivory Coast",
        "Kuala Lumpur",
        "Latin America",
        "Los Angeles",
        "Mediterranean Sea",
        "Middle East",
        "New Delhi",
        "New South Wales",
        "New York",
        "New Zealand",
        "North Africa",
        "North America",
        "North Korea",
        "Northern Europe",
        "Northern Ireland",
        "Pacific Ocean",
        "Papua New Guinea",
        "Puerto Rico",
        "Republic of Ireland",
        "Saudi Arabia",
        "Sierra Leone",
        "South Africa",
        "South African",
        "South America",
        "South Asia",
        "South East Asia",
        "South Korea",
        "Southeast Asia",
        "Southern Africa",
        "Southern Europe",
        "Sri Lanka",
        "United Arab Emirates",
        "United Kingdom",
        "United States",
        "West Africa",
        "Western Australia",
        "Western Europe",
    )
)

_SINGLE_CASEFOLD: Final[frozenset[str]] = frozenset(
    name.casefold() for name in GEOGRAPHIC_PROPER_NOUNS
)
_PHRASES_CASEFOLD: Final[frozenset[tuple[str, ...]]] = frozenset(
    tuple(part.casefold() for part in phrase.split()) for phrase in GEOGRAPHIC_PROPER_NOUN_PHRASES
)
_PHRASE_LENGTHS: Final[tuple[int, ...]] = tuple(
    sorted({len(phrase) for phrase in _PHRASES_CASEFOLD}, reverse=True)
)


def _strip_possessive(core: str) -> str:
    if len(core) > 2 and core[-2:] in ("'s", "\u2019s"):
        return core[:-2]
    return core


def is_geographic_proper_noun(core: str) -> bool:
    """Return True when a capitalized token matches a known single-word geographic proper noun."""
    if not core or not core[0].isupper():
        return False
    return _strip_possessive(core).casefold() in _SINGLE_CASEFOLD


def geographic_phrase_word_indices(
    chunks: list[str],
    split_affixes: Callable[[str], tuple[str, str, str]],
) -> set[int]:
    """Return chunk indices covered by capitalized multi-word geographic proper-noun phrases."""
    word_pos = [idx for idx, chunk in enumerate(chunks) if chunk and not chunk.isspace()]
    protected: set[int] = set()
    for pos_i in range(len(word_pos)):
        for length in _PHRASE_LENGTHS:
            if pos_i + length > len(word_pos):
                continue
            idxs = word_pos[pos_i : pos_i + length]
            if any(split_affixes(chunks[idx])[2] for idx in idxs[:-1]):
                continue
            cores = [split_affixes(chunks[idx])[1] for idx in idxs]
            if not all(core and core[0].isupper() for core in cores):
                continue
            key = tuple(
                (_strip_possessive(core) if k == length - 1 else core).casefold()
                for k, core in enumerate(cores)
            )
            if key in _PHRASES_CASEFOLD:
                protected.update(idxs)
    return protected
