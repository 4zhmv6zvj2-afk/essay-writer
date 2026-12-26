"""Author, editor, group-author, and sorting helpers for APA 7th Edition."""

from __future__ import annotations

from collections.abc import Sequence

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
    group_display_name as _group_display_name,
)
from camp_cite.styles._author_common import (
    normalize_role as _normalize_role,
)
from camp_cite.styles._author_common import (
    strip_leading_article as strip_leading_article,
)
from camp_cite.styles._author_common import (
    verified_group_abbreviation as _verified_group_abbreviation,
)
from camp_cite.styles._shared_helpers import (
    group_in_text_name as group_in_text_name,
)
from camp_cite.styles._shared_helpers import (
    surname_block as surname_block,
)


def clean_str(value: object) -> str:
    """Return a trimmed string for scalar text, or empty string otherwise."""
    if isinstance(value, str):
        return value.strip()
    return ""


def apa_sort_text(text: str) -> str:
    """Fold text for APA alphabetical sorting, disregarding apostrophes (``'`` / ``’``)."""
    return fold_sort_text(text).replace("'", "").replace("\u2019", "")


def group_display_name(contributor: Contributor) -> str:
    """Specific agency/organisation display name for the APA 7th author slot (APA 9.11 & 9.44)."""
    return _group_display_name(contributor, clean_fn=clean_str)


def verified_group_abbreviation(contributor: Contributor) -> str:
    """Return the verified organisation abbreviation, or empty string if absent."""
    return _verified_group_abbreviation(contributor, clean_fn=clean_str)


def format_initials(given: str) -> str:
    """Format personal given names into APA 7th initials with spaces (e.g. ``A. B.``, ``J.-P.``)."""
    return " ".join(
        extract_initial_tokens(given, dotted=True, expand_stacked=False, clean_fn=clean_str)
    )


def format_reference_contributor(contributor: Contributor) -> str:
    """Format one contributor in APA 7th inverted reference-list style."""
    return format_reference_contributor_common(
        contributor, initials_fn=format_initials, clean_fn=clean_str
    )


def format_natural_contributor(contributor: Contributor) -> str:
    """Format one contributor in natural order for ``In E. Editor (Ed.),`` (initials first)."""
    return format_natural_contributor_common(
        contributor, initials_fn=format_initials, suffix_sep=", ", clean_fn=clean_str
    )


def format_reference_authors(
    contributors: Sequence[Contributor],
    *,
    max_authors: int = 20,
    use_first: int = 19,
    ellipsis: str = ", ... ",
    has_et_al: bool = False,
) -> str:
    """Join reference-list contributors per APA 7th (comma + ``&`` up to 20; 19 + ellipsis + last for 21+)."""
    return join_contributors(
        [format_reference_contributor(c) for c in contributors],
        two_author_comma=True,
        oxford_comma=True,
        et_al_comma=True,
        has_et_al=has_et_al,
        max_authors=max_authors,
        use_first=use_first,
        ellipsis=ellipsis,
    )


def format_natural_contributors_list(
    contributors: Sequence[Contributor],
    *,
    max_authors: int = 20,
    use_first: int = 19,
    ellipsis: str = ", ... ",
) -> str:
    """Join natural-order contributors (e.g. chapter editors) per APA 7th."""
    return join_contributors(
        [format_natural_contributor(c) for c in contributors],
        two_author_comma=False,
        oxford_comma=True,
        et_al_comma=True,
        has_et_al=False,
        max_authors=max_authors,
        use_first=use_first,
        ellipsis=ellipsis,
    )


def normalize_role(role: str) -> str:
    """Normalize contributor role tokens across hyphens, underscores, and spaces."""
    return _normalize_role(role, clean_fn=clean_str)


def audiovisual_primary_contributors(card: SourceCard) -> tuple[Contributor, ...]:
    """Return primary audiovisual creators (preferring ``authors``, then non-EP ``other_contributors``)."""
    if card.authors:
        return card.authors
    if not card.other_contributors:
        return ()
    if clean_str(card.container_title):
        non_ep = tuple(
            c for c in card.other_contributors if normalize_role(c.role) != "executive_producer"
        )
        if non_ep:
            return non_ep
    return card.other_contributors


def _dedupe_contributors(contributors: Sequence[Contributor]) -> tuple[Contributor, ...]:
    seen: set[tuple[str, str]] = set()
    out: list[Contributor] = []
    for contrib in contributors:
        key = single_author_sort_key(contrib)
        if key in seen:
            continue
        seen.add(key)
        out.append(contrib)
    return tuple(out)


def primary_creators(card: SourceCard) -> tuple[tuple[Contributor, ...], str]:
    """Return ``(contributors, role_label)`` for the primary author slot of ``card``."""
    stype = normalize_source_type(card.source_type)
    if stype in {SourceType.LEGISLATION, SourceType.CASE_LAW}:
        return ((), "")
    if stype == SourceType.AUDIOVISUAL:
        av_creators = audiovisual_primary_contributors(card)
        if av_creators:
            return (_dedupe_contributors(av_creators), "")
    if card.authors:
        return (card.authors, "")
    if stype in {SourceType.SOCIAL_MEDIA, SourceType.AUDIOVISUAL}:
        handle = normalize_handle(card.handle)
        if handle:
            return ((Contributor(literal=handle, is_mononym=True),), "")
    if card.editors and stype not in {SourceType.BOOK_CHAPTER, SourceType.CONFERENCE_PAPER}:
        label = "Ed." if len(card.editors) == 1 else "Eds."
        return (card.editors, label)
    if stype == SourceType.WEBPAGE and clean_str(card.publisher):
        return ((Contributor(literal=clean_str(card.publisher), is_organisation=True),), "")
    return ((), "")


def single_author_sort_key(contributor: Contributor) -> tuple[str, str]:
    """Sort key ``(surname_folded, initials_folded)`` for one contributor in APA 7th."""
    return single_author_sort_key_common(
        contributor,
        sort_text_fn=apa_sort_text,
        initials_fn=format_initials,
        clean_fn=clean_str,
    )


def author_list_sort_key(
    card: SourceCard,
    fallback_title_sort: str = "",
) -> tuple[tuple[str, str], ...]:
    """APA 7th author sort key ensuring single-author works precede multi-author works."""
    return author_list_sort_key_common(
        card,
        primary_creators_fn=primary_creators,
        single_key_fn=single_author_sort_key,
        sort_text_fn=apa_sort_text,
        fallback_title_sort=fallback_title_sort,
        clean_fn=clean_str,
    )


def author_identity_key(card: SourceCard) -> str:
    """Canonical identity key for full author list comparison (year-suffix & collision grouping)."""
    return author_identity_key_common(
        card,
        primary_creators_fn=primary_creators,
        single_key_fn=single_author_sort_key,
        sort_text_fn=apa_sort_text,
        clean_fn=clean_str,
    )


def lead_author_surname_and_initials(card: SourceCard) -> tuple[str, str] | None:
    """Return ``(folded_surname, formatted_initials)`` for a personal lead author, or ``None``."""
    return lead_author_surname_and_initials_common(
        card,
        primary_creators_fn=primary_creators,
        initials_fn=format_initials,
    )


def in_text_author_name(
    contributor: Contributor,
    *,
    include_initials: bool = False,
) -> str:
    """Render one contributor's name for an APA 7th in-text citation."""
    return in_text_author_name_common(
        contributor,
        initials_fn=format_initials,
        include_initials=include_initials,
        invert_initials=False,
        clean_fn=clean_str,
    )


def format_in_text_authors(
    contributors: Sequence[Contributor],
    *,
    shown_count: int,
    parenthetical: bool,
    include_lead_initials: bool = False,
    has_et_al: bool = False,
    et_al_label: str = "et al.",
    parenthetical_and: str = "&",
    narrative_and: str = "and",
) -> str:
    """Format an APA 7th in-text author list with ``&`` vs ``and`` and collision expansion."""
    return format_in_text_authors_common(
        contributors,
        name_at_fn=lambda idx: in_text_author_name(
            contributors[idx],
            include_initials=(idx == 0 and include_lead_initials),
        ),
        shown_count=shown_count,
        parenthetical=parenthetical,
        oxford_comma=True,
        has_et_al=has_et_al,
        et_al_label=et_al_label,
        parenthetical_and=parenthetical_and,
        narrative_and=narrative_and,
    )
