"""Author, editor, group-author, and sorting helpers for Australian Harvard (UNSW)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Final

from camp_cite.coerce import normalize_handle, normalize_source_type
from camp_cite.model import Contributor, SourceCard, SourceType
from camp_cite.names import fold_sort_text
from camp_cite.styles._author_common import (
    author_identity_key_common,
    author_list_sort_key_common,
    extract_initial_tokens,
    format_in_text_authors_common,
    format_natural_contributor_common,
    format_reference_contributor_common,
    in_text_author_name_common,
    join_contributors,
    lead_author_surname_and_initials_common,
    single_author_sort_key_common,
)
from camp_cite.styles._author_common import (
    group_display_name as group_display_name,
)
from camp_cite.styles._author_common import (
    normalize_role as normalize_role,
)
from camp_cite.styles._author_common import (
    strip_leading_article as strip_leading_article,
)
from camp_cite.styles._author_common import (
    verified_group_abbreviation as verified_group_abbreviation,
)
from camp_cite.styles._shared_helpers import (
    clean_str as clean_str,
)
from camp_cite.styles._shared_helpers import (
    group_in_text_name as group_in_text_name,
)
from camp_cite.styles._shared_helpers import (
    surname_block as surname_block,
)

_FILM_WORD_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:motion\s++picture|film|movie|documentary)\b", re.IGNORECASE
)


def format_initials_stacked(given: str) -> str:
    """Format personal given names into UNSW undotted stacked initials (e.g. ``G``, ``SR``, ``J-P``)."""
    return "".join(
        extract_initial_tokens(given, dotted=False, expand_stacked=True, clean_fn=clean_str)
    )


def format_initials_spaced(given: str) -> str:
    """Format personal given names into UNSW spaced undotted initials (e.g. ``A K``, ``J A``)."""
    return " ".join(
        extract_initial_tokens(given, dotted=False, expand_stacked=True, clean_fn=clean_str)
    )


def format_reference_contributor(contributor: Contributor) -> str:
    """Format one contributor in UNSW inverted reference-list style (undotted stacked initials)."""
    return format_reference_contributor_common(
        contributor, initials_fn=format_initials_stacked, clean_fn=clean_str
    )


def format_natural_contributor(contributor: Contributor) -> str:
    """Format one contributor in natural order for ``in W Hudson & G Bolton (eds),``."""
    return format_natural_contributor_common(
        contributor, initials_fn=format_initials_stacked, suffix_sep=" ", clean_fn=clean_str
    )


def format_reference_authors(
    contributors: Sequence[Contributor],
    *,
    has_et_al: bool = False,
) -> str:
    """Join ALL reference-list contributors per UNSW Harvard (``&`` before final author, NO Oxford comma)."""
    return join_contributors(
        [format_reference_contributor(c) for c in contributors],
        two_author_comma=False,
        oxford_comma=False,
        et_al_comma=False,
        has_et_al=has_et_al,
        max_authors=None,
    )


def format_natural_contributors_list(contributors: Sequence[Contributor]) -> str:
    """Join natural-order contributors (e.g. chapter/proceedings editors) with ``&`` and NO Oxford comma."""
    return join_contributors(
        [format_natural_contributor(c) for c in contributors],
        two_author_comma=False,
        oxford_comma=False,
        et_al_comma=False,
        has_et_al=False,
        max_authors=None,
    )


def is_unsw_title_led_av(card: SourceCard) -> bool:
    """True when an ``audiovisual`` card uses UNSW's title-led form (film, TV, or authorless AV)."""
    if normalize_source_type(card.source_type) != SourceType.AUDIOVISUAL:
        return False
    raw_type = clean_str(card.raw_source_type).casefold().replace("-", "_").replace(" ", "_")
    genre_low = clean_str(card.genre).strip("[]").strip().casefold()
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
    """Return ``(contributors, role_label)`` for the primary author slot of ``card``."""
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
    return single_author_sort_key_common(
        contributor,
        sort_text_fn=fold_sort_text,
        initials_fn=format_initials_stacked,
        clean_fn=clean_str,
    )


def author_list_sort_key(
    card: SourceCard,
    fallback_title_sort: str = "",
) -> tuple[tuple[str, str], ...]:
    """UNSW Harvard author sort key (single-author works precede multi-author works)."""
    return author_list_sort_key_common(
        card,
        primary_creators_fn=primary_creators,
        single_key_fn=single_author_sort_key,
        sort_text_fn=fold_sort_text,
        fallback_title_sort=fallback_title_sort,
        clean_fn=clean_str,
    )


def author_identity_key(card: SourceCard) -> str:
    """Canonical identity key for full author list comparison (year-suffix & collapsing)."""
    return author_identity_key_common(
        card,
        primary_creators_fn=primary_creators,
        single_key_fn=single_author_sort_key,
        sort_text_fn=fold_sort_text,
        clean_fn=clean_str,
    )


def lead_author_surname_and_initials(card: SourceCard) -> tuple[str, str] | None:
    """Return ``(folded_surname, spaced_initials)`` for a personal lead author, or ``None``."""
    return lead_author_surname_and_initials_common(
        card,
        primary_creators_fn=primary_creators,
        initials_fn=format_initials_spaced,
    )


def in_text_author_name(
    contributor: Contributor,
    *,
    include_initials: bool = False,
    parenthetical: bool = True,
) -> str:
    """Render one contributor's name for a UNSW Harvard in-text citation."""
    return in_text_author_name_common(
        contributor,
        initials_fn=format_initials_spaced,
        include_initials=include_initials,
        invert_initials=parenthetical,
        clean_fn=clean_str,
    )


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
    """Format a UNSW Harvard in-text author list."""
    n = len(contributors)
    shown_count = 1 if (n >= et_al_from or has_et_al) else n
    return format_in_text_authors_common(
        contributors,
        name_at_fn=lambda idx: in_text_author_name(
            contributors[idx],
            include_initials=(idx == 0 and include_lead_initials),
            parenthetical=parenthetical,
        ),
        shown_count=shown_count,
        parenthetical=parenthetical,
        oxford_comma=False,
        has_et_al=has_et_al,
        et_al_label=et_al_label,
        parenthetical_and=parenthetical_and,
        narrative_and=narrative_and,
    )
