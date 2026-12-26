"""APA 7th Edition referencing style plugin for Camp Cite."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from types import MappingProxyType
from typing import Any

from camp_cite.model import (
    CheckIssue,
    CitationCluster,
    CitationItem,
    DocumentCitationPlan,
    ParseCandidate,
    ReferenceEntry,
    RenderedCitation,
    SourceCard,
    StyleCapabilities,
    StyleMetadata,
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
    build_bibliography_layout,
    collect_cited_cards,
    compute_card_year_suffixes,
    compute_lead_initial_disambiguation,
    render_bibliography_entries,
)
from camp_cite.styles._style_common import (
    validate_citation_form as validate_citation_form,
)
from camp_cite.styles.apa7._audit import (
    apa_reference_sort_author_key,
    apa_reference_sort_key,
    check_apa_in_text_citation,
    check_apa_missing_fields,
    check_apa_reference_entry,
    is_apa_reference_italic_exempt,
    score_apa_style_detection,
)
from camp_cite.styles.apa7._authors import (
    author_identity_key,
    author_list_sort_key,
    clean_str,
    format_in_text_authors,
    group_in_text_name,
    in_text_author_name,
    lead_author_surname_and_initials,
    primary_creators,
    verified_group_abbreviation,
)
from camp_cite.styles.apa7._extended import (
    format_legal_in_text_runs,
    is_legal_source,
)
from camp_cite.styles.apa7._format import (
    CORE_SUPPORTED_SOURCE_TYPES,
    RESERVED_SOURCE_TYPES,
    date_sort_key,
    format_anonymous_in_text_title,
    format_in_text_date,
    format_locator_apa,
    format_reference_styled,
    is_supported_source_type,
    normalize_source_type,
    title_sort_key,
    volume_sort_key,
)
from camp_cite.styles.apa7._parse import (
    parse_citations as _parse_apa7_citations,
)
from camp_cite.styles.apa7._parse import (
    parse_references as _parse_apa7_references,
)
from camp_cite.styles.apa7._style import load_style
from camp_cite.styles.base import (
    BaseStylePlugin,
    ExtractedCitationInfo,
    InTextCheckContext,
    ParsedReferenceInfo,
    StyleDetectionScore,
    StyleDetectionSignals,
)

__all__ = [
    "CORE_SUPPORTED_SOURCE_TYPES",
    "RESERVED_SOURCE_TYPES",
    "Apa7Plugin",
    "is_supported_source_type",
    "load_style",
    "validate_citation_form",
]


def _compute_et_al_shown_counts(
    cards: Sequence[SourceCard],
    *,
    lead_initials_ids: frozenset[str],
    et_al_from: int,
    missing_year: str,
) -> dict[str, int]:
    """Compute per-source in-text author display counts for APA 7th 8.18 ``et al.`` collision expansion."""
    creators_by_id: dict[str, tuple[Any, ...]] = {}
    folded_names_by_id: dict[str, tuple[str, ...]] = {}
    shown: dict[str, int] = {}
    identities: dict[str, str] = {}
    base_years: dict[str, str] = {}

    initial_buckets: dict[tuple[str, bool, str], list[SourceCard]] = {}
    for card in cards:
        sid = card.source_id
        creators, _role = primary_creators(card)
        creators_by_id[sid] = creators
        identities[sid] = author_identity_key(card)
        base_years[sid] = format_in_text_date(card, year_suffix="", missing_year=missing_year)
        n = len(creators)
        if n >= 1 and (n >= et_al_from or card.has_et_al):
            shown[sid] = 1
            include_init = sid in lead_initials_ids
            folded = tuple(
                fold_sort_text(
                    in_text_author_name(creators[i], include_initials=(i == 0 and include_init))
                )
                for i in range(n)
            )
            folded_names_by_id[sid] = folded
            initial_buckets.setdefault((folded[0], True, base_years[sid]), []).append(card)
        else:
            shown[sid] = n

    def _needs_expansion(group: list[SourceCard]) -> bool:
        if len(group) < 2:
            return False
        first_ident = identities[group[0].source_id]
        if all(identities[c.source_id] == first_ident for c in group[1:]):
            return False
        return any(shown[c.source_id] < len(creators_by_id[c.source_id]) for c in group)

    active_buckets = [group for group in initial_buckets.values() if _needs_expansion(group)]
    while active_buckets:
        next_buckets: list[list[SourceCard]] = []
        for group in active_buckets:
            sub_buckets: dict[tuple[tuple[str, ...], bool], list[SourceCard]] = {}
            for card in group:
                sid = card.source_id
                n = len(creators_by_id[sid])
                prev_k = shown[sid]
                if prev_k < n:
                    nxt = prev_k + 1
                    # APA 7th 8.18: never use "et al." to stand for a single remaining author
                    if not card.has_et_al and nxt == n - 1:
                        nxt = n
                    shown[sid] = nxt
                    revealed = folded_names_by_id[sid][prev_k:nxt]
                else:
                    nxt = prev_k
                    revealed = ()
                truncated = nxt < n or card.has_et_al
                sub_buckets.setdefault((revealed, truncated), []).append(card)
            for sub in sub_buckets.values():
                if _needs_expansion(sub):
                    next_buckets.append(sub)
        active_buckets = next_buckets

    return shown


class Apa7Plugin(BaseStylePlugin):
    """Two-pass APA 7th Edition referencing plugin audited against official ``apa.csl``."""

    def __init__(self, style: Mapping[str, Any] | None = None) -> None:
        self._style: dict[str, Any] = dict(style) if style is not None else load_style()
        default_heading, layout = build_bibliography_layout(
            self._style,
            default_heading_centered=True,
            default_line_spacing=2.0,
            default_page_break_before=True,
            default_space_after_pt=0.0,
        )
        self._metadata = StyleMetadata(
            style_id="apa7",
            display_name=str(self._style.get("display_name", "APA 7th Edition")),
            family="author_date",
            aliases=(
                "apa",
                "apa7",
                "apa_7",
                "apa 7",
                "apa 7th",
                "apa 7th edition",
            ),
            default_heading=default_heading,
            bibliography_layout=layout,
            capabilities=StyleCapabilities(
                supports_parse=True,
                supports_check=False,
                supports_convert=True,
                supports_secondary_citations=True,
                supports_disambiguation_letters=True,
                supports_group_abbreviations=True,
                supports_original_date=True,
                supports_elided_authors=True,
                in_text_et_al_from=int(self._style.get("et_al_from", 3)),
            ),
            edition=str(self._style.get("edition", "APA 7th Edition")),
            source=str(self._style.get("source", "")),
        )

    @property
    def metadata(self) -> StyleMetadata:
        return self._metadata

    def supports_source_type(self, source_type: str) -> bool:
        """True when APA 7th ships a verified template (or ``other`` fallback) for ``source_type``."""
        return is_supported_source_type(source_type)

    def _bibliography_sort_key(self, card: SourceCard) -> tuple[Any, ...]:
        missing_year = str(self._style.get("missing_year", "n.d."))
        t_key = title_sort_key(card)
        return (
            author_list_sort_key(card, fallback_title_sort=t_key),
            date_sort_key(card, missing_year=missing_year),
            t_key,
            volume_sort_key(card.volume),
            card.source_id,
        )

    def plan_document(
        self,
        cards: Sequence[SourceCard],
        clusters: Sequence[CitationCluster] = (),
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
            (card_map[sid] for sid in cited_ids), key=self._bibliography_sort_key
        )

        missing_year = str(self._style.get("missing_year", "n.d."))
        et_al_from = int(self._style.get("et_al_from", 3))

        lead_initial_ids = compute_lead_initial_disambiguation(
            ordered_cards,
            lead_author_fn=lead_author_surname_and_initials,
        )
        et_al_shown = _compute_et_al_shown_counts(
            ordered_cards,
            lead_initials_ids=lead_initial_ids,
            et_al_from=et_al_from,
            missing_year=missing_year,
        )
        et_al_label = str(self._style.get("et_al_label", "et al."))
        paren_and = str(self._style.get("parenthetical_and", "&"))
        narr_and = str(self._style.get("narrative_and", "and"))
        year_suffixes = compute_card_year_suffixes(
            ordered_cards,
            missing_year=missing_year,
            primary_creators_fn=primary_creators,
            verified_group_abbreviation_fn=verified_group_abbreviation,
            group_in_text_name_fn=group_in_text_name,
            render_creators_fn=lambda card, creators: format_in_text_authors(
                creators,
                shown_count=int(
                    et_al_shown.get(
                        card.source_id,
                        1 if (len(creators) >= et_al_from or card.has_et_al) else len(creators),
                    )
                ),
                parenthetical=True,
                include_lead_initials=(card.source_id in lead_initial_ids),
                has_et_al=card.has_et_al,
                et_al_label=et_al_label,
                parenthetical_and=paren_and,
                narrative_and=narr_and,
            ),
            is_legal_source_fn=is_legal_source,
            format_legal_runs_fn=format_legal_in_text_runs,
            format_anonymous_title_fn=format_anonymous_in_text_title,
            format_in_text_date_fn=format_in_text_date,
        )

        unsupported = {
            card.source_id: normalize_source_type(card.source_type).value
            for card in ordered_cards
            if not is_supported_source_type(card.source_type)
        }

        return DocumentCitationPlan(
            style_id=self._metadata.style_id,
            cards=card_map,
            bibliography_order=tuple(card.source_id for card in ordered_cards),
            year_suffixes=year_suffixes,
            author_initial_disambiguation=lead_initial_ids,
            group_first_mention=group_first_mention,
            extra={
                "et_al_shown": MappingProxyType(et_al_shown),
                "unsupported_source_types": MappingProxyType(unsupported),
            },
        )

    def _in_text_author_slot(
        self,
        card: SourceCard,
        *,
        occurrence_id: str,
        parenthetical: bool,
        plan: DocumentCitationPlan,
        introduced_orgs: set[str] | None = None,
        record_org_intro: bool = True,
    ) -> InTextAuthorSlot:
        if is_legal_source(card):
            runs, key = format_legal_in_text_runs(card)
            return InTextAuthorSlot(runs=runs, collapse_key=key)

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
            introduce_abbr_inline=True,
            use_comma=True,
        )
        if group_slot is not None:
            return group_slot

        creators, _role = primary_creators(card)
        if not creators:
            runs, is_quoted = format_anonymous_in_text_title(card)
            key = ("q:" if is_quoted else "i:") + "".join(r.text for r in runs)
            return InTextAuthorSlot(runs=runs, collapse_key=key, is_quoted=is_quoted)

        et_al_map = plan.extra.get("et_al_shown")
        et_al_from = int(self._style.get("et_al_from", 3))
        if isinstance(et_al_map, Mapping) and card.source_id in et_al_map:
            shown_count = int(et_al_map[card.source_id])
        else:
            shown_count = 1 if (len(creators) >= et_al_from or card.has_et_al) else len(creators)

        include_lead = card.source_id in plan.author_initial_disambiguation
        text = format_in_text_authors(
            creators,
            shown_count=shown_count,
            parenthetical=parenthetical,
            include_lead_initials=include_lead,
            has_et_al=card.has_et_al,
            et_al_label=str(self._style.get("et_al_label", "et al.")),
            parenthetical_and=str(self._style.get("parenthetical_and", "&")),
            narrative_and=str(self._style.get("narrative_and", "and")),
        )
        return InTextAuthorSlot(
            runs=(TextRun(text),),
            collapse_key=f"{author_identity_key(card)}\x1f{text}",
        )

    def _cluster_item_sort_key(
        self,
        item: CitationItem,
        card: SourceCard,
        index: int,
        plan: DocumentCitationPlan,
    ) -> tuple[Any, ...]:
        return cluster_item_sort_key_common(
            item,
            card,
            index,
            plan,
            missing_year=str(self._style.get("missing_year", "n.d.")),
            title_sort_key_fn=title_sort_key,
            author_list_sort_key_fn=author_list_sort_key,
            date_sort_key_fn=date_sort_key,
            secondary_year_key_fn=lambda yr, is_num: (
                (1, int(yr), 0, 0, "") if is_num else (0, 0, 0, 0, yr)
            ),
            clean_fn=clean_str,
        )

    def render_cluster(
        self,
        cluster: CitationCluster,
        plan: DocumentCitationPlan,
    ) -> RenderedCitation:
        return render_author_date_cluster(
            cluster,
            plan,
            style=self._style,
            default_secondary_connector="as cited in",
            quote_char='"',
            comma_inside_quote=True,
            secondary_primary_comma=True,
            include_primary_locator=False,
            format_date_fn=format_in_text_date,
            format_locator_fn=format_locator_apa,
            sort_key_fn=self._cluster_item_sort_key,
            author_slot_fn=self._in_text_author_slot,
            clean_fn=clean_str,
        )

    def render_bibliography(
        self,
        plan: DocumentCitationPlan,
    ) -> tuple[ReferenceEntry, ...]:
        return render_bibliography_entries(
            plan,
            style=self._style,
            format_reference_styled_fn=format_reference_styled,
            format_in_text_date_fn=format_in_text_date,
        )

    def check_missing_fields(
        self,
        card: SourceCard,
        *,
        was_bare_offline: bool = False,
        ignore_explicit_no_date: bool = False,
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        missing, notes = super().check_missing_fields(
            card,
            was_bare_offline=was_bare_offline,
            ignore_explicit_no_date=ignore_explicit_no_date,
        )
        return check_apa_missing_fields(card, missing, notes)

    def reference_sort_author_key(self, author_slot: str) -> tuple[Any, ...]:
        return apa_reference_sort_author_key(author_slot)

    def reference_sort_key(self, ref: ParsedReferenceInfo) -> tuple[Any, ...]:
        return apa_reference_sort_key(ref)

    def check_in_text_citation(
        self,
        citation: ExtractedCitationInfo,
        *,
        context: InTextCheckContext,
    ) -> tuple[CheckIssue, ...]:
        return check_apa_in_text_citation(citation, context=context)

    def is_reference_italic_exempt(self, ref: ParsedReferenceInfo) -> bool:
        return is_apa_reference_italic_exempt(ref)

    def check_reference_entry(
        self,
        ref: ParsedReferenceInfo,
        *,
        from_docx: bool = False,
    ) -> tuple[CheckIssue, ...]:
        del from_docx
        return check_apa_reference_entry(ref)

    def score_style_detection(self, signals: StyleDetectionSignals) -> StyleDetectionScore:
        return score_apa_style_detection(signals)

    def _conversion_et_al_label(self) -> str:
        return "APA"

    def elided_author_source_label(self) -> str:
        return "APA 7th"

    def parse_citations(self, text: str) -> tuple[ParseCandidate, ...]:
        return _parse_apa7_citations(text)

    def parse_references(self, text: str | Sequence[str]) -> tuple[ParseCandidate, ...]:
        return _parse_apa7_references(text)
