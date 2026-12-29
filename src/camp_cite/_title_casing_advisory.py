"""Student-visible title-casing advisories for uncertain lowered mid-title words."""

from __future__ import annotations

import re

from camp_cite._title_casing_rules import is_common_english_academic_word
from camp_cite.casing import (
    _HYPHEN_SPLIT,
    _WORD_CHUNK,
    _is_all_caps_title,
    _split_affixes,
)
from camp_cite.model import FieldProvenance, SourceCard, TitleCasing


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
        _sl, sub_core, _st = _split_affixes(sub)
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
    if not title or not rendered_title or _is_all_caps_title(title):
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
        _lead, core, trail = _split_affixes(chunk)
        if not is_first and not after_boundary and core:
            _collect_uncertain_from_core(core, rendered_title, seen, uncertain)
        is_first = False
        after_boundary = bool(trail) and any(ch in ":?!." for ch in trail)
    return tuple(uncertain)


def title_casing_advisories(card: SourceCard, rendered_reference_text: str) -> tuple[str, ...]:
    """Return concise student-visible checklist notes when uncertain Title-Case words were lowered."""
    if not rendered_reference_text:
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
