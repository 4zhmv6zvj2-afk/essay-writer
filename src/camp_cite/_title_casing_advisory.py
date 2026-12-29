"""Common-word classification and student-visible title-casing advisories."""

from __future__ import annotations

import re
from typing import Final

from camp_cite._title_common_words import COMMON_ENGLISH_ACADEMIC_WORDS
from camp_cite._title_lexicon import SINGLE_LETTER_DESIGNATOR_STEMS
from camp_cite.model import FieldProvenance, SourceCard, SourceType, TitleCasing

_WORD_CHUNK: Final[re.Pattern[str]] = re.compile(r"(\s+)")
_HYPHEN_SPLIT: Final[re.Pattern[str]] = re.compile(r"([-\u2010\u2011\u2013\u2014/])")
_LEAD_PUNCT: Final[str] = "([{\"'‘“"
_TRAIL_PUNCT: Final[str] = ")]}\"'’”,.;:!?"
_VERBATIM_ADVISORY_TYPES: Final[frozenset[SourceType]] = frozenset(
    {SourceType.LEGISLATION, SourceType.CASE_LAW, SourceType.SOFTWARE, SourceType.SOCIAL_MEDIA}
)
_POSSESSIVE_COMMON_EXCLUSIONS: Final[frozenset[str]] = (
    COMMON_ENGLISH_ACADEMIC_WORDS
    | SINGLE_LETTER_DESIGNATOR_STEMS
    | frozenset(
        {
            "he",
            "here",
            "how",
            "it",
            "let",
            "she",
            "that",
            "there",
            "what",
            "when",
            "where",
            "who",
            "why",
        }
    )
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


def _split_affixes_local(token: str) -> tuple[str, str, str]:
    start = 0
    end = len(token)
    while start < end and token[start] in _LEAD_PUNCT:
        start += 1
    while end > start and token[end - 1] in _TRAIL_PUNCT:
        end -= 1
    return token[:start], token[start:end], token[end:]


def _is_all_caps_local(title: str) -> bool:
    words = [w for w in re.findall(r"[A-Za-z]+", title) if len(w) >= 2]
    return len(words) >= 3 and all(w.isupper() for w in words)


def _is_uncertain_lowered_subtoken(sub_core: str, rendered_title: str) -> bool:
    if (
        len(sub_core) < 3
        or not sub_core[0].isupper()
        or not sub_core[1:].islower()
        or not sub_core.isalpha()
        or is_common_english_academic_word(sub_core)
    ):
        return False
    low = sub_core.lower()
    has_lower = re.search(rf"(?<!\w){re.escape(low)}(?!\w)", rendered_title) is not None
    has_upper = re.search(rf"(?<!\w){re.escape(sub_core)}(?!\w)", rendered_title) is not None
    return has_lower and not has_upper


def _collect_uncertain_from_core(
    core: str,
    rendered_title: str,
    seen: set[str],
    out: list[str],
) -> None:
    for sub in _HYPHEN_SPLIT.split(core):
        if not sub or _HYPHEN_SPLIT.fullmatch(sub) is not None:
            continue
        _sl, sub_core, _st = _split_affixes_local(sub)
        if sub_core not in seen and _is_uncertain_lowered_subtoken(sub_core, rendered_title):
            seen.add(sub_core)
            out.append(sub_core)


def uncertain_lowercased_title_words(
    title: str,
    *,
    rendered_title: str,
    provenance: FieldProvenance | str | None = None,
    title_casing: TitleCasing = "raw",
) -> tuple[str, ...]:
    """Return mid-title capitalized tokens lowered from Title Case that may be unlisted proper nouns."""
    if not title or not rendered_title or _is_all_caps_local(title):
        return ()
    if (
        provenance == FieldProvenance.PARSED_REFERENCE
        or provenance == "parsed_reference"
        or title_casing == "sentence"
    ):
        return ()
    seen: set[str] = set()
    uncertain: list[str] = []
    is_first = True
    after_boundary = False
    for chunk in _WORD_CHUNK.split(title):
        if not chunk or chunk.isspace():
            continue
        _lead, core, trail = _split_affixes_local(chunk)
        if not is_first and not after_boundary and core:
            _collect_uncertain_from_core(core, rendered_title, seen, uncertain)
        is_first = False
        after_boundary = bool(trail) and any(ch in ":?!." for ch in trail)
    return tuple(uncertain)


def title_casing_advisories(card: SourceCard, rendered_reference_text: str) -> tuple[str, ...]:
    """Return concise student-visible checklist notes when uncertain Title-Case words were lowered."""
    if not rendered_reference_text or card.source_type in _VERBATIM_ADVISORY_TYPES:
        return ()
    clean_title = card.title.strip()
    clean_sub = card.subtitle.strip()
    if clean_title and clean_sub:
        sep = " " if clean_title[-1] in ":?!" else ": "
        full_title = f"{clean_title}{sep}{clean_sub}"
    else:
        full_title = clean_title or clean_sub
    if not full_title:
        return ()
    uncertain = uncertain_lowercased_title_words(
        full_title,
        rendered_title=rendered_reference_text,
        provenance=card.field_provenance.get("title"),
        title_casing=card.title_casing,
    )
    if not uncertain:
        return ()
    quoted = ", ".join(f"'{word}'" for word in uncertain)
    if len(uncertain) == 1:
        return (
            f"{card.source_id}: Lowercased {quoted} in the title — "
            "confirm whether it is a proper noun that should stay capitalized.",
        )
    return (
        f"{card.source_id}: Lowercased {quoted} in the title — "
        "confirm whether any are proper nouns that should stay capitalized.",
    )
