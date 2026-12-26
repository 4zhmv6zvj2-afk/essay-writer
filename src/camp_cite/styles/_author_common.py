"""Shared contributor formatting, initials, sorting, and in-text author helpers."""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from typing import Final

from camp_cite.coerce import normalize_source_type
from camp_cite.model import Contributor, SourceCard, SourceType
from camp_cite.names import fold_sort_text
from camp_cite.styles._shared_helpers import clean_str as _clean_str
from camp_cite.styles._shared_helpers import group_in_text_name, surname_block

_LEADING_ARTICLE_RE: Final[re.Pattern[str]] = re.compile(r"^(?:a|an|the)\s++", re.IGNORECASE)
_HYPHEN_CHARS_RE: Final[re.Pattern[str]] = re.compile(r"[-\u2010\u2011\u2012\u2013]")
_DOT_SPACE_SPLIT_RE: Final[re.Pattern[str]] = re.compile(r"[.\s]++")
_STACKED_ALL_CAPS_INITIALS_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Z]{2,5}$")
_ASCII_VOWELS: Final[frozenset[str]] = frozenset("AEIOU")


def strip_leading_article(text: str) -> str:
    """Drop a leading English article ('a', 'an', 'the') for alphabetical sorting."""
    return _LEADING_ARTICLE_RE.sub("", text.strip(), count=1)


def group_display_name(
    contributor: Contributor,
    *,
    clean_fn: Callable[[object], str] = _clean_str,
) -> str:
    """Organisation display name for the primary author slot."""
    return clean_fn(contributor.literal) or clean_fn(contributor.family)


def verified_group_abbreviation(
    contributor: Contributor,
    *,
    clean_fn: Callable[[object], str] = _clean_str,
) -> str:
    """Return the verified organisation abbreviation, or empty string if absent."""
    if not contributor.is_organisation:
        return ""
    return clean_fn(contributor.organisation_abbreviation)


def normalize_role(
    role: object,
    *,
    clean_fn: Callable[[object], str] = _clean_str,
) -> str:
    """Normalize contributor role tokens across hyphens, underscores, and spaces."""
    return "_".join(clean_fn(role).casefold().replace("-", " ").replace("_", " ").split())


def _is_stacked_initials_token(token: str) -> bool:
    if _STACKED_ALL_CAPS_INITIALS_RE.fullmatch(token) is None:
        return False
    if len(token) == 2:
        return True
    return not any(ch in _ASCII_VOWELS or ch == "Y" for ch in token)


def extract_initial_tokens(
    given: str,
    *,
    dotted: bool,
    expand_stacked: bool,
    clean_fn: Callable[[object], str] = _clean_str,
) -> list[str]:
    """Extract personal initials from ``given``, preserving hyphenated initials (``J.-P.`` / ``J-P``)."""
    raw = clean_fn(given)
    if not raw:
        return []
    suffix = "." if dotted else ""
    out: list[str] = []
    for word in raw.split():
        if _HYPHEN_CHARS_RE.search(word):
            sub_initials: list[str] = []
            for part in _HYPHEN_CHARS_RE.split(word):
                cleaned = part.strip("., ")
                if not cleaned:
                    continue
                letters = [ch for ch in cleaned if ch.isalpha()]
                if letters:
                    sub_initials.append(f"{letters[0].upper()}{suffix}")
            if sub_initials:
                out.append("-".join(sub_initials))
            continue

        if "." in word:
            for piece in (p for p in _DOT_SPACE_SPLIT_RE.split(word) if p):
                if expand_stacked and _is_stacked_initials_token(piece):
                    out.extend(f"{ch}{suffix}" for ch in piece)
                else:
                    letters = [ch for ch in piece if ch.isalpha()]
                    if letters:
                        out.append(f"{letters[0].upper()}{suffix}")
            continue

        if expand_stacked and _is_stacked_initials_token(word):
            out.extend(f"{ch}{suffix}" for ch in word)
            continue

        letters = [ch for ch in word if ch.isalpha()]
        if letters:
            out.append(f"{letters[0].upper()}{suffix}")
    return out


def _non_personal_name(
    contributor: Contributor,
    clean_fn: Callable[[object], str],
) -> str | None:
    if contributor.is_organisation:
        return group_display_name(contributor, clean_fn=clean_fn)
    if contributor.is_mononym:
        return clean_fn(contributor.literal) or clean_fn(contributor.family)
    if contributor.static_ordering:
        return (
            clean_fn(contributor.literal)
            or f"{clean_fn(contributor.family)} {clean_fn(contributor.given)}".strip()
        )
    return None


def format_reference_contributor_common(
    contributor: Contributor,
    *,
    initials_fn: Callable[[str], str],
    clean_fn: Callable[[object], str] = _clean_str,
) -> str:
    """Format one contributor in inverted reference-list style (``Surname, Initials``)."""
    special = _non_personal_name(contributor, clean_fn)
    if special is not None:
        return special

    family = surname_block(contributor)
    initials = initials_fn(contributor.given)
    dp = clean_fn(contributor.dropping_particle)
    suffix = clean_fn(contributor.suffix)

    if not family:
        return initials or clean_fn(contributor.literal)

    parts = f"{family}, {initials}" if initials else family
    if dp:
        parts = f"{parts} {dp}" if initials else f"{parts}, {dp}"
    if suffix:
        parts = f"{parts}, {suffix}"
    return parts


def format_natural_contributor_common(
    contributor: Contributor,
    *,
    initials_fn: Callable[[str], str],
    suffix_sep: str = ", ",
    clean_fn: Callable[[object], str] = _clean_str,
) -> str:
    """Format one contributor in natural order (``Initials Surname``) for editor/translator lists."""
    special = _non_personal_name(contributor, clean_fn)
    if special is not None:
        return special

    family = surname_block(contributor)
    initials = initials_fn(contributor.given)
    dp = clean_fn(contributor.dropping_particle)
    suffix = clean_fn(contributor.suffix)

    chunks = [chunk for chunk in (initials, dp, family) if chunk]
    rendered = " ".join(chunks) if chunks else clean_fn(contributor.literal)
    return f"{rendered}{suffix_sep}{suffix}" if (suffix and rendered) else rendered


def join_contributors(
    formatted: Sequence[str],
    *,
    conj: str = "&",
    two_author_comma: bool = False,
    oxford_comma: bool = False,
    et_al_comma: bool = False,
    has_et_al: bool = False,
    max_authors: int | None = None,
    use_first: int = 19,
    ellipsis: str = ", ... ",
) -> str:
    """Join formatted contributor names with explicit conjunction, comma, and ellipsis options."""
    items = [name for name in formatted if name]
    if not items:
        return ""
    et_al_join = ", et al." if et_al_comma else " et al."
    if len(items) == 1:
        return f"{items[0]}{et_al_join}" if has_et_al else items[0]
    if max_authors is not None and len(items) > max_authors:
        head = ", ".join(items[:use_first])
        return f"{head}{ellipsis}{items[-1]}"
    if has_et_al:
        return ", ".join(items) + et_al_join
    if len(items) == 2:
        sep = f", {conj} " if two_author_comma else f" {conj} "
        return f"{items[0]}{sep}{items[1]}"
    final_sep = f", {conj} " if oxford_comma else f" {conj} "
    return ", ".join(items[:-1]) + final_sep + items[-1]


def single_author_sort_key_common(
    contributor: Contributor,
    *,
    sort_text_fn: Callable[[str], str],
    initials_fn: Callable[[str], str],
    clean_fn: Callable[[object], str] = _clean_str,
) -> tuple[str, str]:
    """Sort key ``(surname_folded, initials_folded)`` for one contributor."""
    if contributor.is_organisation:
        folded = strip_leading_article(
            sort_text_fn(group_display_name(contributor, clean_fn=clean_fn))
        )
        return (folded, "")
    if contributor.is_mononym or contributor.static_ordering:
        folded = sort_text_fn(surname_block(contributor))
        if folded.startswith("@"):
            folded = folded[1:]
        elif folded.startswith(("u/", "r/")):
            folded = folded[2:]
        return (folded, "")
    return (
        sort_text_fn(surname_block(contributor)),
        fold_sort_text(initials_fn(contributor.given)),
    )


def author_list_sort_key_common(
    card: SourceCard,
    *,
    primary_creators_fn: Callable[[SourceCard], tuple[tuple[Contributor, ...], str]],
    single_key_fn: Callable[[Contributor], tuple[str, str]],
    sort_text_fn: Callable[[str], str],
    fallback_title_sort: str = "",
    clean_fn: Callable[[object], str] = _clean_str,
) -> tuple[tuple[str, str], ...]:
    """Author-list sort key ensuring single-author works precede multi-author works."""
    creators, _role = primary_creators_fn(card)
    if creators:
        return tuple(single_key_fn(c) for c in creators)
    stype = normalize_source_type(card.source_type)
    if stype in {SourceType.LEGISLATION, SourceType.CASE_LAW}:
        legal_lead = clean_fn(card.title) or clean_fn(card.legal_citation)
        return ((strip_leading_article(sort_text_fn(legal_lead)), ""),)
    if fallback_title_sort:
        return ((sort_text_fn(fallback_title_sort), ""),)
    return ((strip_leading_article(sort_text_fn(card.title)), ""),)


def author_identity_key_common(
    card: SourceCard,
    *,
    primary_creators_fn: Callable[[SourceCard], tuple[tuple[Contributor, ...], str]],
    single_key_fn: Callable[[Contributor], tuple[str, str]],
    sort_text_fn: Callable[[str], str],
    clean_fn: Callable[[object], str] = _clean_str,
) -> str:
    """Canonical identity key for full author list comparison (year-suffix & collision grouping)."""
    creators, _role = primary_creators_fn(card)
    if not creators:
        stype = normalize_source_type(card.source_type)
        if stype in {SourceType.LEGISLATION, SourceType.CASE_LAW}:
            legal_lead = clean_fn(card.title) or clean_fn(card.legal_citation)
            return f"__legal__:{strip_leading_article(sort_text_fn(legal_lead))}"
        return f"__title__:{strip_leading_article(sort_text_fn(card.title))}"
    parts = [f"{k[0]}|{k[1]}" for k in (single_key_fn(c) for c in creators)]
    suffix = "|et_al" if card.has_et_al else ""
    return ";".join(parts) + suffix


def lead_author_surname_and_initials_common(
    card: SourceCard,
    *,
    primary_creators_fn: Callable[[SourceCard], tuple[tuple[Contributor, ...], str]],
    initials_fn: Callable[[str], str],
) -> tuple[str, str] | None:
    """Return ``(folded_surname, formatted_initials)`` for a personal lead author, or ``None``."""
    creators, _role = primary_creators_fn(card)
    if not creators:
        return None
    lead = creators[0]
    if lead.is_organisation or lead.is_mononym or lead.static_ordering:
        return None
    sur = fold_sort_text(surname_block(lead))
    inits = initials_fn(lead.given)
    if not sur or not inits:
        return None
    return (sur, inits)


def in_text_author_name_common(
    contributor: Contributor,
    *,
    initials_fn: Callable[[str], str],
    include_initials: bool = False,
    invert_initials: bool = False,
    clean_fn: Callable[[object], str] = _clean_str,
) -> str:
    """Render one contributor's name for an in-text citation."""
    if contributor.is_organisation:
        return group_in_text_name(contributor)
    if contributor.is_mononym or contributor.static_ordering:
        return surname_block(contributor)
    sur = surname_block(contributor)
    if include_initials:
        inits = initials_fn(contributor.given)
        if inits:
            if invert_initials:
                return f"{sur}, {inits}"
            dp = clean_fn(contributor.dropping_particle)
            return f"{inits} {dp} {sur}" if dp else f"{inits} {sur}"
    return sur


def format_in_text_authors_common(
    contributors: Sequence[Contributor],
    *,
    name_at_fn: Callable[[int], str],
    shown_count: int,
    parenthetical: bool,
    oxford_comma: bool,
    has_et_al: bool = False,
    et_al_label: str = "et al.",
    parenthetical_and: str = "&",
    narrative_and: str = "and",
) -> str:
    """Format an in-text author list with ``&``/``and``, optional Oxford comma, and ``et al.``."""
    n = len(contributors)
    if n == 0:
        return ""
    conj = parenthetical_and if parenthetical else narrative_and

    if n == 1:
        lead = name_at_fn(0)
        return f"{lead} {et_al_label}" if has_et_al else lead

    if shown_count < n or has_et_al:
        k = min(max(shown_count, 1), n)
        names = [name_at_fn(i) for i in range(k)]
        if len(names) == 1:
            return f"{names[0]} {et_al_label}"
        return ", ".join(names) + f", {et_al_label}"

    names = [name_at_fn(i) for i in range(n)]
    if n == 2:
        return f"{names[0]} {conj} {names[1]}"
    final_sep = f", {conj} " if oxford_comma else f" {conj} "
    return ", ".join(names[:-1]) + final_sep + names[-1]
