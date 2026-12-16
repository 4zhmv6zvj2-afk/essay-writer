"""Australian Harvard (UNSW / Classic Australian) referencing style plugin for Camp Cite."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any, Final, Literal

from camp_cite.model import (
    BibliographyLayout,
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
from camp_cite.styles._parse_common import lead_author_key, normalize_year_token, org_acronym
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
    merge_runs,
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


def validate_citation_form(raw: object) -> Literal["parenthetical", "narrative"]:
    """Validate and normalize an Australian Harvard in-text citation form."""
    value = raw or "parenthetical"
    if value == "parenthetical":
        return "parenthetical"
    if value == "narrative":
        return "narrative"
    raise ValueError("The citation form is not parenthetical or narrative.")


def _letter(index: int) -> str:
    if 0 <= index < 26:
        return chr(ord("a") + index)
    raise ValueError("Too many works share this author and year.")


def _sole_group_org_key(card: SourceCard) -> tuple[str, str, str] | None:
    """Return ``(org_key, full_name, abbreviation)`` for a sole group author with a verified abbreviation."""
    creators, _role = primary_creators(card)
    if len(creators) != 1 or card.has_et_al:
        return None
    sole = creators[0]
    abbr = verified_group_abbreviation(sole)
    if not abbr:
        return None
    full_name = group_in_text_name(sole)
    if not full_name:
        return None
    return (fold_sort_text(full_name), full_name, abbr)


def _compute_lead_initial_disambiguation(cards: Sequence[SourceCard]) -> frozenset[str]:
    """Identify source IDs whose lead authors share a surname with different initials."""
    by_surname: dict[str, dict[str, list[str]]] = {}
    for card in cards:
        info = lead_author_surname_and_initials(card)
        if info is None:
            continue
        sur, inits = info
        by_surname.setdefault(sur, {}).setdefault(inits, []).append(card.source_id)

    flagged: set[str] = set()
    for initials_map in by_surname.values():
        if len(initials_map) >= 2:
            for sids in initials_map.values():
                flagged.update(sids)
    return frozenset(flagged)


def _compute_year_suffixes(
    ordered_cards: Sequence[SourceCard],
    *,
    lead_initials_ids: frozenset[str],
    et_al_from: int,
    missing_year: str,
    et_al_label: str = "et al.",
    parenthetical_and: str = "&",
    narrative_and: str = "and",
) -> dict[str, str]:
    """Assign ``a``/``b``/... suffixes in bibliography order when rendered in-text citations collide."""
    groups: dict[tuple[str, str], list[str]] = {}
    for card in ordered_cards:
        sid = card.source_id
        org_info = _sole_group_org_key(card)
        if org_info is not None:
            creator_key = f"org:{org_info[0]}"
        else:
            creators, _role = primary_creators(card)
            if len(creators) == 1 and not card.has_et_al and creators[0].is_organisation:
                full_name = group_in_text_name(creators[0])
                creator_key = f"org:{fold_sort_text(full_name)}"
            elif creators:
                rendered_auth = format_in_text_authors(
                    creators,
                    parenthetical=True,
                    include_lead_initials=(sid in lead_initials_ids),
                    has_et_al=card.has_et_al,
                    et_al_from=et_al_from,
                    et_al_label=et_al_label,
                    parenthetical_and=parenthetical_and,
                    narrative_and=narrative_and,
                )
                creator_key = f"a:{fold_sort_text(rendered_auth)}"
            elif is_legal_source(card):
                _runs, legal_key = format_legal_in_text_runs(card)
                creator_key = f"l:{fold_sort_text(legal_key)}"
            else:
                runs, is_quoted, _comma = format_anonymous_in_text_title(card)
                title_txt = fold_sort_text("".join(r.text for r in runs))
                creator_key = ("q:" if is_quoted else "i:") + title_txt

        date_key = format_in_text_date(card, year_suffix="", missing_year=missing_year)
        groups.setdefault((creator_key, date_key), []).append(sid)

    suffixes: dict[str, str] = {}
    for sids in groups.values():
        if len(sids) < 2:
            continue
        for idx, sid in enumerate(sids):
            suffixes[sid] = _letter(idx)
    return suffixes


class HarvardAuPlugin(BaseStylePlugin):
    """Two-pass Australian Harvard (UNSW / Classic Australian) referencing plugin."""

    def __init__(self, style: Mapping[str, Any] | None = None) -> None:
        self._style: dict[str, Any] = dict(style) if style is not None else load_style()
        layout_cfg = self._style.get("bibliography_layout")
        layout = layout_cfg if isinstance(layout_cfg, Mapping) else {}
        heading_alignment: Literal["left", "center", "right"] = (
            "center" if layout.get("heading_centered", False) else "left"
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
            default_heading=str(layout.get("heading", "References")),
            bibliography_layout=BibliographyLayout(
                heading_alignment=heading_alignment,
                heading_bold=bool(layout.get("heading_bold", True)),
                line_spacing=float(layout.get("line_spacing", 1.5)),
                page_break_before=bool(layout.get("page_break_before", False)),
                hanging_indent_inches=float(layout.get("hanging_indent_inches", 0.5)),
                space_after_pt=float(layout.get("space_after_pt", 6.0)),
            ),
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
        card_map: dict[str, SourceCard] = {}
        for card in cards:
            if not card.source_id or card.source_id in card_map:
                continue
            card_map[card.source_id] = card

        group_first_mention: dict[str, str] = {}
        if clusters:
            cited_ids: list[str] = []
            seen: set[str] = set()
            for cluster in sorted(clusters, key=lambda c: c.position_index):
                for item in cluster.items:
                    if item.source_id not in card_map:
                        raise ValueError(f"{item.source_id} is not in the list.")
                    if item.source_id not in seen:
                        seen.add(item.source_id)
                        cited_ids.append(item.source_id)
                    if not cluster.suppress_author:
                        org_info = _sole_group_org_key(card_map[item.source_id])
                        if org_info is not None and org_info[0] not in group_first_mention:
                            group_first_mention[org_info[0]] = cluster.occurrence_id
        else:
            cited_ids = list(card_map.keys())

        active_cards = [card_map[sid] for sid in cited_ids]
        ordered_cards = sorted(active_cards, key=self._bibliography_sort_key)

        missing_year = str(self._style.get("missing_year", "n.d."))
        et_al_from = int(self._style.get("et_al_from", 4))

        lead_initial_ids = _compute_lead_initial_disambiguation(ordered_cards)
        year_suffixes = _compute_year_suffixes(
            ordered_cards,
            lead_initials_ids=lead_initial_ids,
            et_al_from=et_al_from,
            missing_year=missing_year,
            et_al_label=str(self._style.get("et_al_label", "et al.")),
            parenthetical_and=str(self._style.get("parenthetical_and", "&")),
            narrative_and=str(self._style.get("narrative_and", "and")),
        )

        return DocumentCitationPlan(
            style_id=self._metadata.style_id,
            cards=card_map,
            bibliography_order=tuple(card.source_id for card in ordered_cards),
            year_suffixes=year_suffixes,
            author_initial_disambiguation=lead_initial_ids,
            group_first_mention=group_first_mention,
        )

    def _in_text_author_runs(
        self,
        card: SourceCard,
        *,
        occurrence_id: str,
        parenthetical: bool,
        plan: DocumentCitationPlan,
        introduced_orgs: set[str] | None = None,
        record_org_intro: bool = True,
    ) -> tuple[tuple[TextRun, ...], str, bool, bool]:
        """Return ``(author_runs, collapse_key, is_quoted_title, use_comma_before_year)``.

        UNSW group abbreviations:
        - First mention spells out full organisation name: ``(Australian Bureau of Statistics 2005)``.
        - Subsequent mentions use verified abbreviation: ``(ABS 2005)``.
        """
        if is_legal_source(card):
            runs, key = format_legal_in_text_runs(card)
            return (runs, key, False, False)

        org_info = _sole_group_org_key(card)
        if org_info is not None:
            org_key, full_name, abbr = org_info
            first_occ = plan.group_first_mention.get(org_key)
            already_introduced = introduced_orgs is not None and org_key in introduced_orgs
            is_first = (first_occ is None or first_occ == occurrence_id) and not already_introduced
            if is_first:
                if record_org_intro and introduced_orgs is not None:
                    introduced_orgs.add(org_key)
                return ((TextRun(full_name),), f"org:{org_key}", False, False)
            return ((TextRun(abbr),), f"org:{org_key}", False, False)

        creators, _role = primary_creators(card)
        if not creators:
            runs, is_quoted, use_comma = format_anonymous_in_text_title(card)
            key = ("q:" if is_quoted else "i:") + "".join(r.text for r in runs)
            return (runs, key, is_quoted, use_comma)
        if len(creators) == 1 and not card.has_et_al and creators[0].is_organisation:
            full_name = group_in_text_name(creators[0])
            if full_name:
                return ((TextRun(full_name),), f"org:{fold_sort_text(full_name)}", False, False)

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
        return ((TextRun(text),), f"{author_identity_key(card)}\x1f{text}", False, False)

    def _cluster_item_sort_key(
        self,
        item: CitationItem,
        card: SourceCard,
        index: int,
        plan: DocumentCitationPlan,
    ) -> tuple[Any, ...]:
        missing_year = str(self._style.get("missing_year", "n.d."))
        if item.secondary_of is not None and clean_str(item.secondary_of.author):
            prim_author = fold_sort_text(clean_str(item.secondary_of.author))
            prim_year = clean_str(item.secondary_of.year)
            is_ascii_year = prim_year.isascii() and prim_year.isdigit() and len(prim_year) <= 4
            return (
                ((prim_author, ""),),
                (0, int(prim_year), "") if is_ascii_year else (1, 0, prim_year.casefold()),
                "",
                fold_sort_text(clean_str(item.secondary_of.title)),
                index,
            )
        t_key = title_sort_key(card)
        return (
            author_list_sort_key(card, fallback_title_sort=t_key),
            date_sort_key(card, missing_year=missing_year),
            plan.year_suffixes.get(card.source_id, ""),
            t_key,
            index,
        )

    def render_cluster(
        self,
        cluster: CitationCluster,
        plan: DocumentCitationPlan,
    ) -> RenderedCitation:
        form = validate_citation_form(cluster.form)
        if not cluster.items:
            return RenderedCitation(inline_runs=())

        missing_year = str(self._style.get("missing_year", "n.d."))
        secondary_conn = str(self._style.get("secondary_connector", "cited in"))
        sep = str(self._style.get("citation_separator", "; "))

        rows: list[tuple[int, CitationItem, SourceCard]] = []
        for idx, item in enumerate(cluster.items):
            card = plan.cards.get(item.source_id)
            if card is None:
                raise ValueError(f"{item.source_id} is not in the list.")
            rows.append((idx, item, card))

        if len(rows) > 1:
            rows.sort(key=lambda row: self._cluster_item_sort_key(row[1], row[2], row[0], plan))

        introduced_orgs: set[str] = set()

        def _render_author_year_runs(
            item: CitationItem,
            card: SourceCard,
            *,
            parenthetical: bool,
            suppress_author: bool,
            record_org_intro: bool = True,
        ) -> tuple[list[TextRun], str, str, str]:
            date_str = format_in_text_date(
                card,
                year_suffix=plan.year_suffixes.get(card.source_id, ""),
                missing_year=missing_year,
            )
            loc_str = format_locator_unsw(item.locator)
            prefix = clean_str(item.prefix)
            suffix = clean_str(item.suffix)
            sec = item.secondary_of
            prim_author = clean_str(sec.author) if sec is not None else ""
            prim_year = clean_str(sec.year) if sec is not None else ""
            prim_loc = format_locator_unsw(sec.locator) if sec is not None else ""

            out: list[TextRun] = []
            if prefix:
                out.append(TextRun(f"{prefix} "))

            should_record = record_org_intro and (not suppress_author or bool(prim_author))
            author_runs, collapse_key, is_quoted, use_comma = self._in_text_author_runs(
                card,
                occurrence_id=cluster.occurrence_id,
                parenthetical=parenthetical,
                plan=plan,
                introduced_orgs=introduced_orgs,
                record_org_intro=should_record,
            )

            if prim_author:
                # Official UNSW secondary citation:
                # (Gibbs 1981, p. 39, cited in Bowden & Marton 1998, p. 35)
                prim_head = f"{prim_author} {prim_year}" if prim_year else prim_author
                if prim_loc:
                    prim_head = f"{prim_head}, {prim_loc}"
                out.append(TextRun(f"{prim_head}, {secondary_conn} "))
                _append_item_core(
                    out,
                    author_runs,
                    is_quoted,
                    use_comma,
                    date_str,
                    loc_str,
                    suppress=False,
                )
                collapse_key = ""
            else:
                _append_item_core(
                    out,
                    author_runs,
                    is_quoted,
                    use_comma,
                    date_str,
                    loc_str,
                    suppress=suppress_author,
                )

            if suffix:
                sep_s = "" if suffix[0] in ",;:" else ", "
                out.append(TextRun(f"{sep_s}{suffix}"))
            return (out, collapse_key, date_str, loc_str)

        # Narrative form (single or same-author multi-item)
        if form == "narrative" and not cluster.suppress_author:
            if len(rows) == 1:
                _idx, item, card = rows[0]
                date_str = format_in_text_date(
                    card,
                    year_suffix=plan.year_suffixes.get(card.source_id, ""),
                    missing_year=missing_year,
                )
                loc_str = format_locator_unsw(item.locator)
                prefix = clean_str(item.prefix)
                suffix = clean_str(item.suffix)
                sec = item.secondary_of
                prim_author = clean_str(sec.author) if sec is not None else ""
                prim_year = clean_str(sec.year) if sec is not None else ""
                prim_loc = format_locator_unsw(sec.locator) if sec is not None else ""

                if prim_author:
                    sec_author_runs, _ck, sec_quoted, sec_comma = self._in_text_author_runs(
                        card,
                        occurrence_id=cluster.occurrence_id,
                        parenthetical=True,
                        plan=plan,
                        introduced_orgs=introduced_orgs,
                    )
                    runs: list[TextRun] = [TextRun(f"{prim_author} (")]
                    if prefix:
                        runs.append(TextRun(f"{prefix} "))
                    prim_inner_parts: list[str] = []
                    if prim_year:
                        prim_inner_parts.append(prim_year)
                    if prim_loc:
                        prim_inner_parts.append(prim_loc)
                    if prim_inner_parts:
                        runs.append(TextRun(f"{', '.join(prim_inner_parts)}, {secondary_conn} "))
                    else:
                        runs.append(TextRun(f"{secondary_conn} "))
                    _append_item_core(
                        runs,
                        sec_author_runs,
                        sec_quoted,
                        sec_comma,
                        date_str,
                        loc_str,
                        suppress=False,
                    )
                    if suffix:
                        sep_s = "" if suffix[0] in ",;:" else ", "
                        runs.append(TextRun(f"{sep_s}{suffix}"))
                    runs.append(TextRun(")"))
                    return RenderedCitation(inline_runs=merge_runs(runs))

                author_runs, _ck, is_quoted, _use_comma = self._in_text_author_runs(
                    card,
                    occurrence_id=cluster.occurrence_id,
                    parenthetical=False,
                    plan=plan,
                    introduced_orgs=introduced_orgs,
                )
                runs = []
                if is_quoted:
                    runs.append(TextRun("'"))
                    runs.extend(author_runs)
                    runs.append(TextRun("'"))
                else:
                    runs.extend(author_runs)
                inner_parts: list[str] = []
                if prefix:
                    inner_parts.append(prefix)
                if date_str:
                    date_piece = f"{date_str}, {loc_str}" if loc_str else date_str
                else:
                    date_piece = loc_str
                if suffix:
                    if date_piece:
                        sep_s = "" if suffix[0] in ",;:" else ", "
                        date_piece = f"{date_piece}{sep_s}{suffix}"
                    else:
                        date_piece = suffix
                if date_piece:
                    inner_parts.append(date_piece)
                if inner_parts:
                    runs.append(TextRun(f" ({' '.join(inner_parts)})"))
                return RenderedCitation(inline_runs=merge_runs(runs))

            # Multi-item same-author narrative collapse: Smith (1981, 1984, 1985)
            if all(item.secondary_of is None for _i, item, _c in rows):
                first_runs, first_ckey, first_quoted, _fc = self._in_text_author_runs(
                    rows[0][2],
                    occurrence_id=cluster.occurrence_id,
                    parenthetical=False,
                    plan=plan,
                    introduced_orgs=introduced_orgs,
                    record_org_intro=False,
                )
                all_same = bool(first_ckey) and all(
                    self._in_text_author_runs(
                        c,
                        occurrence_id=cluster.occurrence_id,
                        parenthetical=False,
                        plan=plan,
                        introduced_orgs=introduced_orgs,
                        record_org_intro=False,
                    )[1]
                    == first_ckey
                    for _i, _it, c in rows[1:]
                )
                if all_same:
                    runs = []
                    if first_quoted:
                        runs.append(TextRun("'"))
                        runs.extend(first_runs)
                        runs.append(TextRun("'"))
                    else:
                        runs.extend(first_runs)
                    pieces: list[str] = []
                    prev_had_detail = False
                    for r_idx, (_orig_i, item, card) in enumerate(rows):
                        date_str = format_in_text_date(
                            card,
                            year_suffix=plan.year_suffixes.get(card.source_id, ""),
                            missing_year=missing_year,
                        )
                        loc_str = format_locator_unsw(item.locator)
                        prefix = clean_str(item.prefix)
                        suffix = clean_str(item.suffix)
                        piece = f"{prefix} {date_str}" if prefix else date_str
                        if loc_str:
                            piece = f"{piece}, {loc_str}"
                        if suffix:
                            sep_s = "" if suffix[0] in ",;:" else ", "
                            piece = f"{piece}{sep_s}{suffix}"
                        if r_idx > 0:
                            joiner = "; " if (prev_had_detail or prefix) else ", "
                            pieces.append(joiner + piece)
                        else:
                            pieces.append(piece)
                        prev_had_detail = bool(loc_str or suffix)
                    runs.append(TextRun(f" ({''.join(pieces)})"))
                    return RenderedCitation(inline_runs=merge_runs(runs))

        # Parenthetical (single or multi-source with UNSW same-author year collapsing)
        grouped_runs: list[list[TextRun]] = []
        i = 0
        while i < len(rows):
            _idx, item, card = rows[i]
            can_collapse = (
                item.secondary_of is None
                and item.locator is None
                and not clean_str(item.prefix)
                and not clean_str(item.suffix)
            )
            item_runs, ckey, _first_date, _first_loc = _render_author_year_runs(
                item,
                card,
                parenthetical=True,
                suppress_author=cluster.suppress_author,
            )
            if can_collapse and ckey:
                extra_dates: list[str] = []
                j = i + 1
                while j < len(rows):
                    _jdx, nxt_item, nxt_card = rows[j]
                    nxt_collapsible = (
                        nxt_item.secondary_of is None
                        and not clean_str(nxt_item.prefix)
                        and not clean_str(nxt_item.suffix)
                    )
                    if not nxt_collapsible:
                        break
                    _nxt_runs, nxt_ckey, nxt_date, nxt_loc = _render_author_year_runs(
                        nxt_item,
                        nxt_card,
                        parenthetical=True,
                        suppress_author=cluster.suppress_author,
                        record_org_intro=False,
                    )
                    if nxt_ckey != ckey:
                        break
                    if nxt_loc:
                        extra_dates.append(f"{nxt_date}, {nxt_loc}")
                        j += 1
                        break
                    extra_dates.append(nxt_date)
                    j += 1
                if extra_dates:
                    item_runs.append(TextRun(", " + ", ".join(extra_dates)))
                grouped_runs.append(item_runs)
                i = j
            else:
                grouped_runs.append(item_runs)
                i += 1

        final_runs: list[TextRun] = [TextRun("(")]
        for idx, segment in enumerate(grouped_runs):
            if idx > 0:
                final_runs.append(TextRun(sep))
            final_runs.extend(segment)
        final_runs.append(TextRun(")"))
        return RenderedCitation(
            inline_runs=merge_runs(final_runs),
            note_runs=(),
            placement="inline",
            replaces_sentence_author=False,
        )

    def render_bibliography(
        self,
        plan: DocumentCitationPlan,
    ) -> tuple[ReferenceEntry, ...]:
        missing_year = str(self._style.get("missing_year", "n.d."))
        entries: list[ReferenceEntry] = []
        for sid in plan.bibliography_order:
            card = plan.cards.get(sid)
            if card is None:
                continue
            year_suffix = plan.year_suffixes.get(sid, "")
            styled = format_reference_styled(card, year_suffix=year_suffix, style=self._style)
            year_display = format_in_text_date(
                card,
                year_suffix=year_suffix,
                missing_year=missing_year,
            )
            entries.append(
                ReferenceEntry(
                    source_id=sid,
                    text=styled.text,
                    runs=styled.runs,
                    year_display=year_display,
                )
            )
        return tuple(entries)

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
        """Run standalone UNSW style validation over structured cards/clusters and raw references.

        Delegates reference-entry validation to ``check_reference_entry`` so direct
        ``plugin.check()`` and ``camp_cite.check(style_id='harvard_au')`` share one rule owner.
        """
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


def _append_item_core(
    out: list[TextRun],
    author_runs: tuple[TextRun, ...],
    is_quoted: bool,
    use_comma: bool,
    date_str: str,
    loc_str: str,
    *,
    suppress: bool,
) -> None:
    """Append author + year + optional locator into ``out``.

    UNSW rules:
    - Author-led entries have NO comma between author and year: ``(Karskens 1997, p. 23)``
    - Title-led films have a comma before the year: ``(*My Brilliant Career*, 1979)``
    - Legislation with embedded year omits duplicate year: ``(*Privacy Act 1988* (Cth), s. 13)``
    """
    if suppress:
        if date_str:
            out.append(TextRun(date_str))
            if loc_str:
                out.append(TextRun(f", {loc_str}"))
        elif loc_str:
            out.append(TextRun(loc_str))
        return

    if is_quoted:
        out.append(TextRun("'"))
        out.extend(author_runs)
        out.append(TextRun("'"))
    else:
        out.extend(author_runs)

    if date_str:
        sep = ", " if use_comma else " "
        out.append(TextRun(f"{sep}{date_str}"))
    if loc_str:
        out.append(TextRun(f", {loc_str}"))
