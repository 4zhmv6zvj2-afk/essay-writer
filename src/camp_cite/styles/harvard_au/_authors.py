"""Author, editor, group-author, and sorting helpers for Australian Harvard (UNSW)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Final

from camp_cite.coerce import (
    normalize_handle,
    normalize_source_type,
    sanitize_text_field,
)
from camp_cite.model import Contributor, SourceCard, SourceType
from camp_cite.names import fold_sort_text, normalize_surname_case

_LEADING_ARTICLE = re.compile(r"^(?:a|an|the)\s++", re.IGNORECASE)
_HYPHEN_CHARS = re.compile(r"[-\u2010\u2011\u2012\u2013]")
_DOT_SPACE_SPLIT = re.compile(r"[.\s]++")
_STACKED_ALL_CAPS_INITIALS = re.compile(r"^[A-Z]{2,5}$")
_ASCII_VOWELS: Final[frozenset[str]] = frozenset("AEIOU")


def _is_stacked_initials_token(token: str) -> bool:
    if _STACKED_ALL_CAPS_INITIALS.fullmatch(token) is None:
        return False
    if len(token) == 2:
        return True
    if not any(ch in _ASCII_VOWELS or ch == "Y" for ch in token):
        return True
    return (
        len(token) == 3
        and token[1] not in (_ASCII_VOWELS | {"Y"})
        and token[2] not in (_ASCII_VOWELS | {"Y"})
        and token[1] != token[2]
    )


def clean_str(value: object) -> str:
    """Return a trimmed, control/bidi-scrubbed string for scalar text, or empty string otherwise."""
    if isinstance(value, str):
        return sanitize_text_field(value, max_len=1000)
    return ""


def strip_leading_article(text: str) -> str:
    """Drop a leading English article ('a', 'an', 'the') for alphabetical sorting."""
    return _LEADING_ARTICLE.sub("", text.strip(), count=1)


def is_group_author(contributor: Contributor) -> bool:
    """True when ``contributor`` represents an organisation or corporate author."""
    return bool(contributor.is_organisation)


def group_display_name(contributor: Contributor) -> str:
    """Organisation display name for the UNSW author slot."""
    return clean_str(contributor.literal) or clean_str(contributor.family)


def group_in_text_name(contributor: Contributor) -> str:
    """In-text full name of a group/organisation contributor."""
    return clean_str(contributor.literal) or clean_str(contributor.family)


def verified_group_abbreviation(contributor: Contributor) -> str:
    """Return the verified organisation abbreviation, or empty string if absent."""
    if not contributor.is_organisation:
        return ""
    return clean_str(contributor.organisation_abbreviation)


def _extract_initial_tokens(given: str) -> list[str]:
    """Extract undotted initial tokens from ``given`` (preserving hyphenated initials like ``J-P``).

    Expands stacked all-caps initials (e.g. ``JA`` -> ``['J', 'A']``, ``SR`` -> ``['S', 'R']``)
    so both stacked (``SR``) and spaced (``S R``) UNSW forms preserve every middle initial.
    """
    raw = clean_str(given)
    if not raw:
        return []
    out: list[str] = []
    for word in raw.split():
        if _HYPHEN_CHARS.search(word):
            sub_initials: list[str] = []
            for part in _HYPHEN_CHARS.split(word):
                cleaned = part.strip("., ")
                if not cleaned:
                    continue
                letters = [ch for ch in cleaned if ch.isalpha()]
                if letters:
                    sub_initials.append(letters[0].upper())
            if sub_initials:
                out.append("-".join(sub_initials))
            continue

        if "." in word:
            pieces = [p for p in _DOT_SPACE_SPLIT.split(word) if p]
            for piece in pieces:
                if _is_stacked_initials_token(piece):
                    out.extend(list(piece))
                else:
                    letters = [ch for ch in piece if ch.isalpha()]
                    if letters:
                        out.append(letters[0].upper())
            continue

        if _is_stacked_initials_token(word):
            out.extend(list(word))
            continue

        letters = [ch for ch in word if ch.isalpha()]
        if letters:
            out.append(letters[0].upper())
    return out


def format_initials_stacked(given: str) -> str:
    """Format personal given names into UNSW undotted stacked initials (e.g. ``G``, ``SR``, ``J-P``)."""
    tokens = _extract_initial_tokens(given)
    return "".join(tokens)


def format_initials_spaced(given: str) -> str:
    """Format personal given names into UNSW spaced undotted initials (e.g. ``A K``, ``J A``)."""
    tokens = _extract_initial_tokens(given)
    return " ".join(tokens)


def surname_block(contributor: Contributor) -> str:
    """Return the surname block preserving non-dropping particles."""
    if contributor.is_organisation:
        return group_in_text_name(contributor)
    if contributor.is_mononym:
        return clean_str(contributor.literal) or clean_str(contributor.family)
    if contributor.static_ordering:
        return (
            clean_str(contributor.literal)
            or f"{clean_str(contributor.family)} {clean_str(contributor.given)}".strip()
        )
    family = normalize_surname_case(clean_str(contributor.family))
    ndp = clean_str(contributor.non_dropping_particle)
    if ndp:
        if family and not fold_sort_text(family).startswith(fold_sort_text(ndp) + " "):
            return f"{ndp} {family}"
        return family or ndp
    if family:
        return family
    return clean_str(contributor.literal)


def format_reference_contributor(contributor: Contributor) -> str:
    """Format one contributor in UNSW inverted reference-list style (undotted stacked initials).

    Examples:
    - Personal: ``Karskens, G``, ``Leeder, SR``
    - Generational suffix: ``Smith, J, Jr``
    - Non-dropping particle: ``van der Berg, A``
    - Dropping particle: ``Gaulle, C de``
    - Mononym: ``Plato``
    - Static ordering: ``Zhang Wei``
    - Organisation: ``Australian Bureau of Statistics``
    """
    if contributor.is_organisation:
        return group_display_name(contributor)
    if contributor.is_mononym:
        return clean_str(contributor.literal) or clean_str(contributor.family)
    if contributor.static_ordering:
        return (
            clean_str(contributor.literal)
            or f"{clean_str(contributor.family)} {clean_str(contributor.given)}".strip()
        )

    family = surname_block(contributor)
    initials = format_initials_stacked(contributor.given)
    dp = clean_str(contributor.dropping_particle)
    suffix = clean_str(contributor.suffix)

    if not family:
        return initials or clean_str(contributor.literal)

    parts = family
    if initials:
        parts = f"{parts}, {initials}"
    if dp:
        parts = f"{parts} {dp}" if initials else f"{parts}, {dp}"
    if suffix:
        parts = f"{parts}, {suffix}"
    return parts


def format_natural_contributor(contributor: Contributor) -> str:
    """Format one contributor in natural order for ``in W Hudson & G Bolton (eds),``."""
    if contributor.is_organisation:
        return group_display_name(contributor)
    if contributor.is_mononym:
        return clean_str(contributor.literal) or clean_str(contributor.family)
    if contributor.static_ordering:
        return (
            clean_str(contributor.literal)
            or f"{clean_str(contributor.family)} {clean_str(contributor.given)}".strip()
        )
    family = surname_block(contributor)
    initials = format_initials_stacked(contributor.given)
    dp = clean_str(contributor.dropping_particle)
    suffix = clean_str(contributor.suffix)

    chunks: list[str] = []
    if initials:
        chunks.append(initials)
    if dp:
        chunks.append(dp)
    if family:
        chunks.append(family)
    rendered = " ".join(chunks) if chunks else clean_str(contributor.literal)
    if suffix and rendered:
        rendered = f"{rendered} {suffix}"
    return rendered


def format_reference_authors(
    contributors: Sequence[Contributor],
    *,
    has_et_al: bool = False,
) -> str:
    """Join ALL reference-list contributors per UNSW Harvard (``&`` before final author, NO Oxford comma).

    UNSW reference lists ALWAYS list every supplied author in full (never truncating to ``et al.``).
    Only appends ``et al.`` when ``has_et_al=True`` signals a pre-truncated input source.
    """
    formatted = [format_reference_contributor(c) for c in contributors]
    formatted = [name for name in formatted if name]
    if not formatted:
        return ""
    if len(formatted) == 1:
        if has_et_al:
            return f"{formatted[0]} et al."
        return formatted[0]
    if has_et_al:
        return ", ".join(formatted) + " et al."
    if len(formatted) == 2:
        return f"{formatted[0]} & {formatted[1]}"
    return ", ".join(formatted[:-1]) + " & " + formatted[-1]


def format_natural_contributors_list(contributors: Sequence[Contributor]) -> str:
    """Join natural-order contributors (e.g. chapter/proceedings editors) with ``&`` and NO Oxford comma."""
    formatted = [format_natural_contributor(c) for c in contributors]
    formatted = [name for name in formatted if name]
    if not formatted:
        return ""
    if len(formatted) == 1:
        return formatted[0]
    if len(formatted) == 2:
        return f"{formatted[0]} & {formatted[1]}"
    return ", ".join(formatted[:-1]) + " & " + formatted[-1]


def normalize_role(role: str) -> str:
    """Normalize contributor role tokens across hyphens, underscores, and spaces."""
    return "_".join(clean_str(role).casefold().replace("-", " ").replace("_", " ").split())


_FILM_WORD_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:motion\s++picture|film|movie|documentary)\b", re.IGNORECASE
)


def is_unsw_title_led_av(card: SourceCard) -> bool:
    """True when an ``audiovisual`` card uses UNSW's title-led form (film, TV, or authorless AV)."""
    if normalize_source_type(card.source_type) != SourceType.AUDIOVISUAL:
        return False
    raw_type = clean_str(card.raw_source_type).casefold().replace("-", "_").replace(" ", "_")
    genre_low = clean_str(card.genre).strip("[]").strip().casefold()
    # Films, documentaries, and television programs are title-led in UNSW Harvard
    if raw_type in {
        "film",
        "movie",
        "motion_picture",
        "documentary",
        "tv_programme",
        "tv_episode",
        "broadcast",
    }:
        return True
    if _FILM_WORD_RE.search(genre_low) is not None or any(
        tok in genre_low for tok in ("television", "tv program", "tv programme", "tv series")
    ):
        return True
    if (
        not card.authors
        and not genre_low
        and any(normalize_role(c.role) == "director" for c in card.other_contributors)
    ):
        return True
    if not card.authors and not normalize_handle(card.handle):
        return True
    return False


def primary_creators(card: SourceCard) -> tuple[tuple[Contributor, ...], str]:
    """Return ``(contributors, role_label)`` for the primary author slot of ``card``.

    ``role_label`` is ``""`` for normal authors or ``"ed."`` / ``"eds"`` when
    editors stand in for missing authors on an edited standalone work (singular
    ``(ed.)`` with period, plural ``(eds)`` without period per UNSW guide).
    """
    stype = normalize_source_type(card.source_type)
    if stype in {SourceType.LEGISLATION, SourceType.CASE_LAW}:
        return ((), "")
    if stype == SourceType.AUDIOVISUAL and is_unsw_title_led_av(card):
        return ((), "")
    if card.authors:
        return (card.authors, "")
    if stype in {SourceType.SOCIAL_MEDIA, SourceType.AUDIOVISUAL}:
        handle = normalize_handle(card.handle)
        if handle:
            return ((Contributor(literal=handle, is_mononym=True),), "")
    if card.editors and stype not in {SourceType.BOOK_CHAPTER, SourceType.CONFERENCE_PAPER}:
        label = "ed." if len(card.editors) == 1 else "eds"
        return (card.editors, label)
    return ((), "")


def single_author_sort_key(contributor: Contributor) -> tuple[str, str]:
    """Sort key ``(surname_folded, initials_folded)`` for one contributor in UNSW Harvard."""
    if contributor.is_organisation:
        folded = strip_leading_article(fold_sort_text(group_display_name(contributor)))
        return (folded, "")
    if contributor.is_mononym or contributor.static_ordering:
        folded = fold_sort_text(surname_block(contributor))
        if folded.startswith("@"):
            folded = folded[1:]
        elif folded.startswith(("u/", "r/")):
            folded = folded[2:]
        return (folded, "")
    return (
        fold_sort_text(surname_block(contributor)),
        fold_sort_text(format_initials_stacked(contributor.given)),
    )


def author_list_sort_key(
    card: SourceCard,
    fallback_title_sort: str = "",
) -> tuple[tuple[str, str], ...]:
    """UNSW Harvard author sort key (single-author works precede multi-author works)."""
    creators, _role = primary_creators(card)
    if creators:
        return tuple(single_author_sort_key(c) for c in creators)
    stype = normalize_source_type(card.source_type)
    if stype in {SourceType.LEGISLATION, SourceType.CASE_LAW}:
        legal_lead = clean_str(card.title) or clean_str(card.legal_citation)
        return ((strip_leading_article(fold_sort_text(legal_lead)), ""),)
    if fallback_title_sort:
        return ((fold_sort_text(fallback_title_sort), ""),)
    return ((strip_leading_article(fold_sort_text(card.title)), ""),)


def author_identity_key(card: SourceCard) -> str:
    """Canonical identity key for full author list comparison (year-suffix & collapsing)."""
    creators, _role = primary_creators(card)
    if not creators:
        stype = normalize_source_type(card.source_type)
        if stype in {SourceType.LEGISLATION, SourceType.CASE_LAW}:
            legal_lead = clean_str(card.title) or clean_str(card.legal_citation)
            return f"__legal__:{strip_leading_article(fold_sort_text(legal_lead))}"
        return f"__title__:{strip_leading_article(fold_sort_text(card.title))}"
    parts = [f"{k[0]}|{k[1]}" for k in (single_author_sort_key(c) for c in creators)]
    suffix = "|et_al" if card.has_et_al else ""
    return ";".join(parts) + suffix


def lead_author_surname_and_initials(card: SourceCard) -> tuple[str, str] | None:
    """Return ``(folded_surname, spaced_initials)`` for a personal lead author, or ``None``."""
    creators, _role = primary_creators(card)
    if not creators:
        return None
    lead = creators[0]
    if lead.is_organisation or lead.is_mononym or lead.static_ordering:
        return None
    sur = fold_sort_text(surname_block(lead))
    inits = format_initials_spaced(lead.given)
    if not sur or not inits:
        return None
    return (sur, inits)


def in_text_author_name(
    contributor: Contributor,
    *,
    include_initials: bool = False,
    parenthetical: bool = True,
) -> str:
    """Render one contributor's name for a UNSW Harvard in-text citation.

    Official UNSW same-surname disambiguation uses inverted spaced undotted initials
    in parentheticals: ``Smith, A K`` / ``Smith, J A`` (and natural spaced ``A K Smith``
    in narrative prose).
    """
    if contributor.is_organisation:
        return group_in_text_name(contributor)
    if contributor.is_mononym or contributor.static_ordering:
        return surname_block(contributor)
    sur = surname_block(contributor)
    if include_initials:
        inits = format_initials_spaced(contributor.given)
        if inits:
            if parenthetical:
                return f"{sur}, {inits}"
            dp = clean_str(contributor.dropping_particle)
            return f"{inits} {dp} {sur}" if dp else f"{inits} {sur}"
    return sur


def format_in_text_authors(
    contributors: Sequence[Contributor],
    *,
    parenthetical: bool,
    include_lead_initials: bool = False,
    has_et_al: bool = False,
    et_al_from: int = 4,
    et_al_label: str = "et al.",
    parenthetical_and: str = "&",
    narrative_and: str = "and",
) -> str:
    """Format a UNSW Harvard in-text author list.

    Rules (Official UNSW Sydney Guide):
    - 1 author: ``Karskens``
    - 2 authors: ``Gerster & Basset`` (parenthetical) / ``Gerster and Basset`` (narrative)
    - 3 authors: ``Larsen, Green & Withers`` (parenthetical) / ``Larsen, Green and Withers`` (narrative)
      (NO Oxford comma before ``&`` / ``and``)
    - 4+ authors: roman ``Leeder et al.``
    """
    n = len(contributors)
    if n == 0:
        return ""
    conj = parenthetical_and if parenthetical else narrative_and

    def _name_at(idx: int) -> str:
        return in_text_author_name(
            contributors[idx],
            include_initials=(idx == 0 and include_lead_initials),
            parenthetical=parenthetical,
        )

    if n == 1:
        lead = _name_at(0)
        return f"{lead} {et_al_label}" if has_et_al else lead

    if n >= et_al_from or has_et_al:
        return f"{_name_at(0)} {et_al_label}"

    names = [_name_at(i) for i in range(n)]
    if n == 2:
        return f"{names[0]} {conj} {names[1]}"
    return ", ".join(names[:-1]) + f" {conj} " + names[-1]
