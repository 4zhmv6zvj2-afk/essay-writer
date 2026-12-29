"""Legacy Python two-pass planning and cluster rendering helpers for ``HarvardAuPlugin``."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from camp_cite.model import (
    CitationCluster,
    CitationItem,
    DocumentCitationPlan,
    RenderedCitation,
    SourceCard,
    TextRun,
)
from camp_cite.names import fold_sort_text
from camp_cite.styles._cluster_render import (
    InTextAuthorSlot,
    cluster_item_sort_key_common,
    make_group_mention_recorder,
    render_author_date_cluster,
    resolve_group_in_text_slot,
)
from camp_cite.styles._style_common import (
    collect_cited_cards,
    compute_card_year_suffixes,
    compute_lead_initial_disambiguation,
)
from camp_cite.styles.harvard_au._authors import (
    author_identity_key,
    author_list_sort_key,
    clean_str,
    format_in_text_authors,
    group_in_text_name,
    lead_author_surname_and_initials,
    primary_creators,
    verified_group_abbreviation,
)
from camp_cite.styles.harvard_au._extended import format_legal_in_text_runs, is_legal_source
from camp_cite.styles.harvard_au._format import (
    date_sort_key,
    format_anonymous_in_text_title,
    format_in_text_date,
    format_locator_unsw,
    title_sort_key,
)

__all__ = ["plan_document_python", "render_cluster_python"]


def _bibliography_sort_key(card: SourceCard, *, style: Mapping[str, Any]) -> tuple[Any, ...]:
    missing_year = str(style.get("missing_year", "n.d."))
    t_key = title_sort_key(card)
    return (
        author_list_sort_key(card, fallback_title_sort=t_key),
        date_sort_key(card, missing_year=missing_year),
        t_key,
        card.source_id,
    )


def plan_document_python(
    cards: Sequence[SourceCard],
    clusters: Sequence[CitationCluster],
    *,
    style_id: str,
    style: Mapping[str, Any],
) -> DocumentCitationPlan:
    group_first_mention: dict[str, str] = {}
    card_map, cited_ids = collect_cited_cards(
        cards,
        clusters,
        on_item=make_group_mention_recorder(
            group_first_mention,
            primary_creators_fn=primary_creators,
            verified_group_abbreviation_fn=verified_group_abbreviation,
            group_in_text_name_fn=group_in_text_name,
        ),
    )
    ordered_cards = sorted(
        (card_map[sid] for sid in cited_ids),
        key=lambda card: _bibliography_sort_key(card, style=style),
    )
    missing_year = str(style.get("missing_year", "n.d."))
    et_al_from = int(style.get("et_al_from", 4))
    lead_initial_ids = compute_lead_initial_disambiguation(
        ordered_cards,
        lead_author_fn=lead_author_surname_and_initials,
    )
    et_al_label = str(style.get("et_al_label", "et al."))
    paren_and = str(style.get("parenthetical_and", "&"))
    narr_and = str(style.get("narrative_and", "and"))
    year_suffixes = compute_card_year_suffixes(
        ordered_cards,
        missing_year=missing_year,
        primary_creators_fn=primary_creators,
        verified_group_abbreviation_fn=verified_group_abbreviation,
        group_in_text_name_fn=group_in_text_name,
        render_creators_fn=lambda card, creators: format_in_text_authors(
            creators,
            parenthetical=True,
            include_lead_initials=(card.source_id in lead_initial_ids),
            has_et_al=card.has_et_al,
            et_al_from=et_al_from,
            et_al_label=et_al_label,
            parenthetical_and=paren_and,
            narrative_and=narr_and,
        ),
        is_legal_source_fn=is_legal_source,
        format_legal_runs_fn=format_legal_in_text_runs,
        format_anonymous_title_fn=lambda card: format_anonymous_in_text_title(card)[:2],
        format_in_text_date_fn=format_in_text_date,
        separate_sole_org_key=True,
    )
    return DocumentCitationPlan(
        style_id=style_id,
        cards=card_map,
        bibliography_order=tuple(card.source_id for card in ordered_cards),
        year_suffixes=year_suffixes,
        author_initial_disambiguation=lead_initial_ids,
        group_first_mention=group_first_mention,
    )


def _in_text_author_slot(
    card: SourceCard,
    *,
    occurrence_id: str,
    parenthetical: bool,
    plan: DocumentCitationPlan,
    style: Mapping[str, Any],
    introduced_orgs: set[str] | None = None,
    record_org_intro: bool = True,
) -> InTextAuthorSlot:
    if is_legal_source(card):
        runs, key = format_legal_in_text_runs(card)
        return InTextAuthorSlot(runs=runs, collapse_key=key, use_comma=False)

    group_slot = resolve_group_in_text_slot(
        card,
        occurrence_id=occurrence_id,
        parenthetical=parenthetical,
        plan=plan,
        primary_creators_fn=primary_creators,
        verified_group_abbreviation_fn=verified_group_abbreviation,
        group_in_text_name_fn=group_in_text_name,
        introduced_orgs=introduced_orgs,
        record_org_intro=record_org_intro,
        introduce_abbr_inline=False,
        use_comma=False,
    )
    if group_slot is not None:
        return group_slot

    creators, _role = primary_creators(card)
    if not creators:
        runs, is_quoted, use_comma = format_anonymous_in_text_title(card)
        key = ("q:" if is_quoted else "i:") + "".join(r.text for r in runs)
        return InTextAuthorSlot(
            runs=runs,
            collapse_key=key,
            is_quoted=is_quoted,
            use_comma=use_comma,
        )
    if len(creators) == 1 and not card.has_et_al and creators[0].is_organisation:
        full_name = group_in_text_name(creators[0])
        if full_name:
            return InTextAuthorSlot(
                runs=(TextRun(full_name),),
                collapse_key=f"org:{fold_sort_text(full_name)}",
                use_comma=False,
            )

    include_lead = card.source_id in plan.author_initial_disambiguation
    text = format_in_text_authors(
        creators,
        parenthetical=parenthetical,
        include_lead_initials=include_lead,
        has_et_al=card.has_et_al,
        et_al_from=int(style.get("et_al_from", 4)),
        et_al_label=str(style.get("et_al_label", "et al.")),
        parenthetical_and=str(style.get("parenthetical_and", "&")),
        narrative_and=str(style.get("narrative_and", "and")),
    )
    return InTextAuthorSlot(
        runs=(TextRun(text),),
        collapse_key=f"{author_identity_key(card)}\x1f{text}",
        use_comma=False,
    )


def _cluster_item_sort_key(
    item: CitationItem,
    card: SourceCard,
    index: int,
    plan: DocumentCitationPlan,
    *,
    style: Mapping[str, Any],
) -> tuple[Any, ...]:
    return cluster_item_sort_key_common(
        item,
        card,
        index,
        plan,
        missing_year=str(style.get("missing_year", "n.d.")),
        title_sort_key_fn=title_sort_key,
        author_list_sort_key_fn=author_list_sort_key,
        date_sort_key_fn=date_sort_key,
        secondary_year_key_fn=lambda yr, is_num: (
            (0, int(yr), "") if is_num else (1, 0, yr.casefold())
        ),
        clean_fn=clean_str,
    )


def render_cluster_python(
    cluster: CitationCluster,
    plan: DocumentCitationPlan,
    *,
    style: Mapping[str, Any],
) -> RenderedCitation:
    return render_author_date_cluster(
        cluster,
        plan,
        style=style,
        default_secondary_connector="cited in",
        quote_char="'",
        comma_inside_quote=False,
        secondary_primary_comma=False,
        include_primary_locator=True,
        format_date_fn=format_in_text_date,
        format_locator_fn=format_locator_unsw,
        sort_key_fn=lambda item, card, index, p: _cluster_item_sort_key(
            item, card, index, p, style=style
        ),
        author_slot_fn=lambda card, **kwargs: _in_text_author_slot(card, style=style, **kwargs),
        clean_fn=clean_str,
    )
