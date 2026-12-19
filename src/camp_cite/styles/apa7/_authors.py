"""Author, editor, group-author, and sorting helpers for APA 7th Edition."""

from __future__ import annotations

import re
from collections.abc import Sequence

from camp_cite.coerce import normalize_handle, normalize_source_type
from camp_cite.model import Contributor, SourceCard, SourceType
from camp_cite.names import fold_sort_text, normalize_surname_case

_LEADING_ARTICLE = re.compile(r"^(?:a|an|the)\s+", re.IGNORECASE)
_HYPHEN_CHARS = re.compile(r"[-\u2010\u2011\u2012\u2013]")
_DOT_SPACE_SPLIT = re.compile(r"[.\s]+")


def clean_str(value: object) -> str:
    """Return a trimmed string for scalar text, or empty string otherwise."""
    if isinstance(value, str):
        return value.strip()
    return ""


def strip_leading_article(text: str) -> str:
    """Drop a leading English article ('a', 'an', 'the') for alphabetical sorting."""
    return _LEADING_ARTICLE.sub("", text.strip(), count=1)


def is_group_author(contributor: Contributor) -> bool:
    """True when ``contributor`` represents an organisation or corporate author."""
    return bool(contributor.is_organisation)


def apa_sort_text(text: str) -> str:
    """Fold text for APA alphabetical sorting, disregarding apostrophes (``'`` / ``’``)."""
    return fold_sort_text(text).replace("'", "").replace("\u2019", "")


def group_display_name(contributor: Contributor) -> str:
    """Specific agency/organisation display name for the APA 7th author slot (APA 9.11 & 9.44).

    Any ``parent_organisation`` is emitted in the publisher slot rather than prepended
    to the author name so reference-list ordering matches in-text citations.
    """
    return clean_str(contributor.literal) or clean_str(contributor.family)


def group_in_text_name(contributor: Contributor) -> str:
    """In-text full name of a group/organisation contributor."""
    return clean_str(contributor.literal) or clean_str(contributor.family)


def verified_group_abbreviation(contributor: Contributor) -> str:
    """Return the verified organisation abbreviation, or empty string if absent.

    APA 7th never invents abbreviations when ``organisation_abbreviation`` is unset.
    """
    if not contributor.is_organisation:
        return ""
    return clean_str(contributor.organisation_abbreviation)


def format_initials(given: str) -> str:
    """Format personal given names into APA 7th initials with spaces (e.g. ``A. B.``, ``J.-P.``)."""
    raw = clean_str(given)
    if not raw:
        return ""
    out: list[str] = []
    for word in raw.split():
        # Preserve hyphenated given names without spaces around the hyphen: Jean-Pierre -> J.-P.
        if _HYPHEN_CHARS.search(word):
            sub_initials: list[str] = []
            for part in _HYPHEN_CHARS.split(word):
                cleaned = part.strip("., ")
                if not cleaned:
                    continue
                letters = [ch for ch in cleaned if ch.isalpha()]
                if letters:
                    sub_initials.append(f"{letters[0].upper()}.")
            if sub_initials:
                out.append("-".join(sub_initials))
            continue

        # Handle dotted compact initials such as "A.B." -> "A. B."
        if "." in word:
            pieces = [p for p in _DOT_SPACE_SPLIT.split(word) if p]
            for piece in pieces:
                letters = [ch for ch in piece if ch.isalpha()]
                if letters:
                    out.append(f"{letters[0].upper()}.")
            continue

        letters = [ch for ch in word if ch.isalpha()]
        if letters:
            out.append(f"{letters[0].upper()}.")
    return " ".join(out)


def surname_block(contributor: Contributor) -> str:
    """Return the surname block preserving non-dropping particles (APA 7th never demotes them)."""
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
    """Format one contributor in APA 7th inverted reference-list style.

    Examples:
    - Personal: ``Smith, A. B.``
    - Generational suffix: ``Smith, J., Jr.``
    - Non-dropping particle: ``van der Berg, A.``
    - Dropping particle: ``Gaulle, C. de``
    - Mononym: ``Plato``
    - Static ordering: ``Zhang Wei``
    - Organisation: ``World Health Organization``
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
    initials = format_initials(contributor.given)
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
    """Format one contributor in natural order for ``In E. Editor (Ed.),`` (initials first)."""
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
    initials = format_initials(contributor.given)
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
        rendered = f"{rendered}, {suffix}"
    return rendered


def format_reference_authors(
    contributors: Sequence[Contributor],
    *,
    max_authors: int = 20,
    use_first: int = 19,
    ellipsis: str = ", ... ",
    has_et_al: bool = False,
) -> str:
    """Join reference-list contributors per APA 7th (comma + ``&`` up to 20; 19 + ellipsis + last for 21+)."""
    formatted = [format_reference_contributor(c) for c in contributors]
    formatted = [name for name in formatted if name]
    if not formatted:
        return ""
    if len(formatted) == 1:
        if has_et_al:
            return f"{formatted[0]}, et al."
        return formatted[0]
    if len(formatted) <= max_authors:
        if has_et_al:
            return ", ".join(formatted) + ", et al."
        return ", ".join(formatted[:-1]) + ", & " + formatted[-1]
    # 21+ authors (APA 7th 9.8 / apa.csl et-al-min="21" et-al-use-first="19" et-al-use-last="true"):
    # First 19 authors, ellipsis, then final author (NO "&" after ellipsis).
    head = ", ".join(formatted[:use_first])
    return f"{head}{ellipsis}{formatted[-1]}"


def format_natural_contributors_list(
    contributors: Sequence[Contributor],
    *,
    max_authors: int = 20,
    use_first: int = 19,
    ellipsis: str = ", ... ",
) -> str:
    """Join natural-order contributors (e.g. chapter editors).

    APA 7th uses ``E. Editor & F. Editor`` (no comma for 2),
    ``E. Editor, F. Editor, & G. Editor`` (serial comma for 3–20), and
    first 19 ``, ... `` final contributor for 21+ (matching ``apa.csl``).
    """
    formatted = [format_natural_contributor(c) for c in contributors]
    formatted = [name for name in formatted if name]
    if not formatted:
        return ""
    if len(formatted) == 1:
        return formatted[0]
    if len(formatted) == 2:
        return f"{formatted[0]} & {formatted[1]}"
    if len(formatted) <= max_authors:
        return ", ".join(formatted[:-1]) + ", & " + formatted[-1]
    head = ", ".join(formatted[:use_first])
    return f"{head}{ellipsis}{formatted[-1]}"


def normalize_role(role: str) -> str:
    """Normalize contributor role tokens across hyphens, underscores, and spaces."""
    return "_".join(clean_str(role).casefold().replace("-", " ").replace("_", " ").split())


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
    """Deduplicate identical contributors (e.g., same person as writer + director) preserving order."""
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
    """Return ``(contributors, role_label)`` for the primary author slot of ``card``.

    ``role_label`` is ``""`` for normal authors or ``"Ed."`` / ``"Eds."`` when
    editors stand in for missing authors on an edited standalone work (never for
    ``book_chapter``, where editors belong to the container book).
    """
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
    """Sort key ``(surname_folded, initials_folded)`` for one contributor in APA 7th.

    Per ``apa.csl`` ``demote-non-dropping-particle="never"``, non-dropping particles
    stay at the front of the surname (so ``van der Berg`` sorts under ``V``).
    Apostrophes are disregarded per APA 7th alphabetical sorting (``Oakley`` before ``O'Connor``).
    """
    if contributor.is_organisation:
        folded = strip_leading_article(apa_sort_text(group_display_name(contributor)))
        return (folded, "")
    if contributor.is_mononym or contributor.static_ordering:
        folded = apa_sort_text(surname_block(contributor))
        if folded.startswith("@"):
            folded = folded[1:]
        elif folded.startswith(("u/", "r/")):
            folded = folded[2:]
        return (folded, "")
    return (
        apa_sort_text(surname_block(contributor)),
        fold_sort_text(format_initials(contributor.given)),
    )


def author_list_sort_key(
    card: SourceCard,
    fallback_title_sort: str = "",
) -> tuple[tuple[str, str], ...]:
    """APA 7th author sort key ensuring single-author works precede multi-author works.

    ``fallback_title_sort`` is expected to already be article-stripped (from ``title_sort_key``)
    so leading articles are never stripped twice.
    """
    creators, _role = primary_creators(card)
    if creators:
        return tuple(single_author_sort_key(c) for c in creators)
    stype = normalize_source_type(card.source_type)
    if stype in {SourceType.LEGISLATION, SourceType.CASE_LAW}:
        legal_lead = clean_str(card.title) or clean_str(card.legal_citation)
        return ((strip_leading_article(apa_sort_text(legal_lead)), ""),)
    if fallback_title_sort:
        return ((apa_sort_text(fallback_title_sort), ""),)
    return ((strip_leading_article(apa_sort_text(card.title)), ""),)


def author_identity_key(card: SourceCard) -> str:
    """Canonical identity key for full author list comparison (year-suffix & collision grouping).

    Ignores contributor role (author vs. editor) so the same person as author of one
    work and editor of another shares one identity and collapse group per APA 7th.
    """
    creators, _role = primary_creators(card)
    if not creators:
        stype = normalize_source_type(card.source_type)
        if stype in {SourceType.LEGISLATION, SourceType.CASE_LAW}:
            legal_lead = clean_str(card.title) or clean_str(card.legal_citation)
            return f"__legal__:{strip_leading_article(apa_sort_text(legal_lead))}"
        return f"__title__:{strip_leading_article(apa_sort_text(card.title))}"
    parts = [f"{k[0]}|{k[1]}" for k in (single_author_sort_key(c) for c in creators)]
    suffix = "|et_al" if card.has_et_al else ""
    return ";".join(parts) + suffix


def lead_author_surname_and_initials(card: SourceCard) -> tuple[str, str] | None:
    """Return ``(folded_surname, formatted_initials)`` for a personal lead author, or ``None``.

    Returns ``None`` for organisations, mononyms, static-ordering names, and works
    without personal initials.
    """
    creators, _role = primary_creators(card)
    if not creators:
        return None
    lead = creators[0]
    if lead.is_organisation or lead.is_mononym or lead.static_ordering:
        return None
    sur = fold_sort_text(surname_block(lead))
    inits = format_initials(lead.given)
    if not sur or not inits:
        return None
    return (sur, inits)


def in_text_author_name(
    contributor: Contributor,
    *,
    include_initials: bool = False,
) -> str:
    """Render one contributor's name for an APA 7th in-text citation."""
    if contributor.is_organisation:
        return group_in_text_name(contributor)
    if contributor.is_mononym or contributor.static_ordering:
        return surname_block(contributor)
    sur = surname_block(contributor)
    if include_initials:
        inits = format_initials(contributor.given)
        dp = clean_str(contributor.dropping_particle)
        if inits:
            return f"{inits} {dp} {sur}" if dp else f"{inits} {sur}"
    return sur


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
    """Format an APA 7th in-text author list with ``&`` vs ``and`` and collision expansion.

    Rules (APA 7th 8.17–8.20):
    - 1 author: ``Smith``
    - 2 authors: ``Smith & Jones`` (parenthetical) / ``Smith and Jones`` (narrative)
    - 3+ authors (``shown_count == 1``): ``Smith et al.`` (no comma before ``et al.``)
    - Expanded collision (``2 <= shown_count < len(contributors)``):
      ``Smith, Jones, et al.`` (comma before ``et al.``)
    - Full list of 3+ authors (``shown_count >= len(contributors)``):
      ``Smith, Jones, & Brown`` / ``Smith, Jones, and Brown``
    """
    n = len(contributors)
    if n == 0:
        return ""
    conj = parenthetical_and if parenthetical else narrative_and

    def _name_at(idx: int) -> str:
        return in_text_author_name(
            contributors[idx],
            include_initials=(idx == 0 and include_lead_initials),
        )

    if n == 1:
        lead = _name_at(0)
        return f"{lead} {et_al_label}" if has_et_al else lead

    if shown_count < n or has_et_al:
        k = min(max(shown_count, 1), n)
        names = [_name_at(i) for i in range(k)]
        if len(names) == 1:
            return f"{names[0]} {et_al_label}"
        return ", ".join(names) + f", {et_al_label}"

    names = [_name_at(i) for i in range(n)]
    if n == 2:
        return f"{names[0]} {conj} {names[1]}"
    return ", ".join(names[:-1]) + f", {conj} {names[-1]}"
