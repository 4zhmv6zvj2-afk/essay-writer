"""Australian Harvard (UNSW / Classic Australian) referencing style plugin for Camp Cite."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any, Final, Literal

from camp_cite.model import (
    CheckCoverage,
    CheckIssue,
    CheckReport,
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
from camp_cite.styles._parse_common import lead_author_key, normalize_year_token, org_acronym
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
from camp_cite.styles.base import (
    BaseStylePlugin,
    ExtractedCitationInfo,
    InTextCheckContext,
    ParsedReferenceInfo,
    ReferenceAuthorYearSplit,
    StyleDetectionScore,
    StyleDetectionSignals,
)
from camp_cite.styles.harvard_au._audit import (
    check_unsw_in_text_citation,
    check_unsw_missing_fields,
    check_unsw_reference_entry,
    is_unsw_legal_citation_optional,
    is_unsw_reference_italic_exempt,
    is_unsw_title_led_without_author,
    score_unsw_style_detection,
    split_unsw_reference_author_year,
    unsw_reference_sort_author_key,
    unsw_reference_sort_key,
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
from camp_cite.styles.harvard_au._extended import (
    format_legal_in_text_runs,
    is_legal_source,
)
from camp_cite.styles.harvard_au._format import (
    CORE_SUPPORTED_SOURCE_TYPES,
    date_sort_key,
    format_anonymous_in_text_title,
    format_in_text_date,
    format_locator_unsw,
    format_reference_styled,
    is_supported_source_type,
    title_sort_key,
)
from camp_cite.styles.harvard_au._parse import (
    parse_citations as _parse_unsw_citations,
)
from camp_cite.styles.harvard_au._parse import (
    parse_references as _parse_unsw_references,
)
from camp_cite.styles.harvard_au._style import load_style

__all__ = [
    "CORE_SUPPORTED_SOURCE_TYPES",
    "HarvardAuPlugin",
    "is_supported_source_type",
    "load_style",
    "validate_citation_form",
]

_UNPAREN_NO_DATE_SLOT_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?P<author>[^'\u2018]{2,180}?)\s++(?P<year>no\s++date(?:\s++[a-z])?),\s++(?P<after>.+)$",
    re.IGNORECASE,
)


class HarvardAuPlugin(BaseStylePlugin):
    """Two-pass Australian Harvard (UNSW / Classic Australian) referencing plugin."""

    def __init__(self, style: Mapping[str, Any] | None = None) -> None:
        self._style: dict[str, Any] = dict(style) if style is not None else load_style()
        default_heading, layout = build_bibliography_layout(
            self._style,
            default_heading_centered=False,
            default_line_spacing=1.5,
            default_page_break_before=False,
            default_space_after_pt=6.0,
        )
        self._metadata = StyleMetadata(
            style_id="harvard_au",
            display_name=str(self._style.get("display_name", "Harvard (Australian / UNSW)")),
            family="author_date",
            aliases=(
                "australian_harvard",
                "au_harvard",
                "harvard_australian",
                "unsw_harvard",
                "harvard_unsw",
                "agps_harvard",
                "harvard_agps",
            ),
            default_heading=default_heading,
            bibliography_layout=layout,
            capabilities=StyleCapabilities(
                supports_parse=True,
                supports_check=True,
                supports_convert=True,
                supports_secondary_citations=True,
                supports_disambiguation_letters=True,
                supports_group_abbreviations=True,
                supports_original_date=False,
                supports_elided_authors=False,
                in_text_et_al_from=int(self._style.get("et_al_from", 4)),
            ),
            edition=str(self._style.get("edition", "UNSW Sydney Harvard (AGPS-aligned)")),
            source=str(self._style.get("source", "")),
        )

    @property
    def metadata(self) -> StyleMetadata:
        return self._metadata

    def supports_source_type(self, source_type: str) -> bool:
        """True when UNSW Harvard ships a template for ``source_type``."""
        return is_supported_source_type(source_type)

    def _bibliography_sort_key(self, card: SourceCard) -> tuple[Any, ...]:
        missing_year = str(self._style.get("missing_year", "n.d."))
        t_key = title_sort_key(card)
        return (
            author_list_sort_key(card, fallback_title_sort=t_key),
            date_sort_key(card, missing_year=missing_year),
            t_key,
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
        et_al_from = int(self._style.get("et_al_from", 4))

        lead_initial_ids = compute_lead_initial_disambiguation(
            ordered_cards,
            lead_author_fn=lead_author_surname_and_initials,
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
            style_id=self._metadata.style_id,
            cards=card_map,
            bibliography_order=tuple(card.source_id for card in ordered_cards),
            year_suffixes=year_suffixes,
            author_initial_disambiguation=lead_initial_ids,
            group_first_mention=group_first_mention,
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
            et_al_from=int(self._style.get("et_al_from", 4)),
            et_al_label=str(self._style.get("et_al_label", "et al.")),
            parenthetical_and=str(self._style.get("parenthetical_and", "&")),
            narrative_and=str(self._style.get("narrative_and", "and")),
        )
        return InTextAuthorSlot(
            runs=(TextRun(text),),
            collapse_key=f"{author_identity_key(card)}\x1f{text}",
            use_comma=False,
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
                (0, int(yr), "") if is_num else (1, 0, yr.casefold())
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
            default_secondary_connector="cited in",
            quote_char="'",
            comma_inside_quote=False,
            secondary_primary_comma=False,
            include_primary_locator=True,
            format_date_fn=format_in_text_date,
            format_locator_fn=format_locator_unsw,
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

    def _is_title_led_without_author(self, card: SourceCard) -> bool:
        return is_unsw_title_led_without_author(card)

    def _is_legal_citation_optional(self, card: SourceCard) -> bool:
        return is_unsw_legal_citation_optional(card)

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
        return check_unsw_missing_fields(card, missing, notes)

    def split_reference_author_year(self, raw: str) -> ReferenceAuthorYearSplit | None:
        unsw_split = split_unsw_reference_author_year(raw)
        if unsw_split is not None:
            return unsw_split
        return super().split_reference_author_year(raw)

    def reference_sort_author_key(self, author_slot: str) -> tuple[Any, ...]:
        return unsw_reference_sort_author_key(author_slot)

    def reference_sort_key(self, ref: ParsedReferenceInfo) -> tuple[Any, ...]:
        return unsw_reference_sort_key(ref)

    def check_in_text_citation(
        self,
        citation: ExtractedCitationInfo,
        *,
        context: InTextCheckContext,
    ) -> tuple[CheckIssue, ...]:
        return check_unsw_in_text_citation(citation, context=context)

    def is_reference_italic_exempt(self, ref: ParsedReferenceInfo) -> bool:
        return is_unsw_reference_italic_exempt(ref)

    def check_reference_entry(
        self,
        ref: ParsedReferenceInfo,
        *,
        from_docx: bool = False,
    ) -> tuple[CheckIssue, ...]:
        del from_docx
        return check_unsw_reference_entry(ref)

    def score_style_detection(self, signals: StyleDetectionSignals) -> StyleDetectionScore:
        return score_unsw_style_detection(signals)

    def check(
        self,
        cards: Sequence[SourceCard],
        clusters: Sequence[CitationCluster] = (),
        references: Sequence[str] = (),
    ) -> CheckReport:
        """Run standalone UNSW style validation over structured cards/clusters and raw references."""
        issues: list[CheckIssue] = []
        card_ids = {card.source_id for card in cards}
        for cluster in clusters:
            for item in cluster.items:
                if card_ids and item.source_id not in card_ids:
                    issues.append(
                        CheckIssue(
                            code="orphan-citation",
                            severity="error",
                            message=f"Citation item {item.source_id!r} has no matching SourceCard.",
                            location=cluster.occurrence_id,
                            source_id=item.source_id,
                        )
                    )
        for idx, raw_ref in enumerate(references):
            text = " ".join(raw_ref.strip().split())
            if not text:
                continue
            loc = f"References entry #{idx + 1}"
            split = self.split_reference_author_year(text)
            if split is not None:
                author_slot = split.author_slot
                year_raw = split.year_raw
                after_date = split.after_date
                year_norm, raw_status, year_int, _suf = normalize_year_token(year_raw)
                date_status = "in_press" if raw_status == "forthcoming" else raw_status
                has_paren = split.has_paren_year
                has_unparen = split.has_unparen_year
                is_film = split.is_title_led_film
            else:
                no_date_m = _UNPAREN_NO_DATE_SLOT_RE.match(text[:400])
                if no_date_m is not None:
                    author_slot = no_date_m.group("author").strip(" ,")
                    year_raw = no_date_m.group("year").strip()
                    after_date = text[no_date_m.start("after") :].strip()
                    year_norm, raw_status, year_int, _suf = normalize_year_token(year_raw)
                    date_status = "in_press" if raw_status == "forthcoming" else raw_status
                else:
                    author_slot = text.split(".", 1)[0].strip()
                    year_raw = ""
                    after_date = text
                    year_norm = ""
                    date_status = "no_date"
                    year_int = None
                has_paren = False
                has_unparen = False
                is_film = False
            parsed = ParsedReferenceInfo(
                index=idx,
                raw=text,
                author_slot=author_slot,
                after_date=after_date,
                lead_key=lead_author_key(author_slot),
                org_acronym=org_acronym(author_slot),
                year_raw=year_raw,
                year_norm=year_norm,
                date_status=date_status,
                date_year_int=year_int,
                has_italics=False,
                location=loc,
                has_paren_year=has_paren,
                has_unparen_year=has_unparen,
                is_title_led_film=is_film,
            )
            issues.extend(self.check_reference_entry(parsed, from_docx=False))
        verdict: Literal["ready", "needs_input", "refused"] = (
            "needs_input" if any(i.severity in {"error", "warning"} for i in issues) else "ready"
        )
        return CheckReport(
            style_id=self._metadata.style_id,
            verdict=verdict,
            issues=tuple(issues),
            coverage=CheckCoverage(references_scanned=len(references)),
            summary=(
                f"Checked {len(references)} reference(s) in {self._metadata.display_name} "
                f"({len(issues)} issue(s))."
            ),
        )

    def parse_citations(self, text: str) -> tuple[ParseCandidate, ...]:
        return _parse_unsw_citations(text)

    def parse_references(self, text: str | Sequence[str]) -> tuple[ParseCandidate, ...]:
        return _parse_unsw_references(text)
