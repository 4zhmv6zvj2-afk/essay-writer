"""APA 7th Edition referencing style plugin for Camp Cite."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from types import MappingProxyType
from typing import Any, Literal

from camp_cite.model import (
    BibliographyLayout,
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
    merge_runs,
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


def validate_citation_form(raw: object) -> Literal["parenthetical", "narrative"]:
    """Validate and normalize an APA 7th in-text citation form."""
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
    """Return ``(org_key, full_name, abbreviation)`` when ``card`` has a sole group author with a verified abbreviation."""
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
    """Identify source IDs whose lead authors share a surname with different initials (APA 7th 8.20)."""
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


def _compute_et_al_shown_counts(
    cards: Sequence[SourceCard],
    *,
    lead_initials_ids: frozenset[str],
    et_al_from: int,
    missing_year: str,
) -> dict[str, int]:
    """Compute per-source in-text author display counts for APA 7th 8.18 ``et al.`` collision expansion.

    - Works with ``n < et_al_from`` display all ``n`` authors.
    - Works with ``n >= et_al_from`` start at ``1`` (``Smith et al.``).
    - When distinct author lists collide on ``(shortened_key, base_year)``, expand ``k``
      until distinct. Per APA 7th 8.18, never leave only 1 unprinted author behind
      ``et al.`` (if ``k == n - 1``, list all ``n`` authors).
    """
    creators_by_id: dict[str, tuple[Any, ...]] = {}
    folded_names_by_id: dict[str, tuple[str, ...]] = {}
    shown: dict[str, int] = {}
    identities: dict[str, str] = {}
    base_years: dict[str, str] = {}

    # Seed initial colliding buckets for works eligible for et al. shortening (O(total authors)).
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

    # Incrementally refine only active colliding buckets by the newly revealed author slot(s).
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


def _compute_year_suffixes(
    ordered_cards: Sequence[SourceCard],
    *,
    lead_initials_ids: frozenset[str],
    et_al_shown: Mapping[str, int],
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
            if creators:
                shown_count = int(
                    et_al_shown.get(
                        sid,
                        1 if (len(creators) >= et_al_from or card.has_et_al) else len(creators),
                    )
                )
                rendered_auth = format_in_text_authors(
                    creators,
                    shown_count=shown_count,
                    parenthetical=True,
                    include_lead_initials=(sid in lead_initials_ids),
                    has_et_al=card.has_et_al,
                    et_al_label=et_al_label,
                    parenthetical_and=parenthetical_and,
                    narrative_and=narrative_and,
                )
                creator_key = f"a:{fold_sort_text(rendered_auth)}"
            elif is_legal_source(card):
                _runs, legal_key = format_legal_in_text_runs(card)
                creator_key = f"l:{fold_sort_text(legal_key)}"
            else:
                runs, is_quoted = format_anonymous_in_text_title(card)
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


class Apa7Plugin(BaseStylePlugin):
    """Two-pass APA 7th Edition referencing plugin audited against official ``apa.csl``."""

    def __init__(self, style: Mapping[str, Any] | None = None) -> None:
        self._style: dict[str, Any] = dict(style) if style is not None else load_style()
        layout_cfg = self._style.get("bibliography_layout")
        layout = layout_cfg if isinstance(layout_cfg, Mapping) else {}
        heading_alignment: Literal["left", "center", "right"] = (
            "center" if layout.get("heading_centered", True) else "left"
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
            default_heading=str(layout.get("heading", "References")),
            bibliography_layout=BibliographyLayout(
                heading_alignment=heading_alignment,
                heading_bold=bool(layout.get("heading_bold", True)),
                line_spacing=float(layout.get("line_spacing", 2.0)),
                page_break_before=bool(layout.get("page_break_before", True)),
                hanging_indent_inches=float(layout.get("hanging_indent_inches", 0.5)),
                space_after_pt=float(layout.get("space_after_pt", 0.0)),
            ),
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
        et_al_from = int(self._style.get("et_al_from", 3))

        lead_initial_ids = _compute_lead_initial_disambiguation(ordered_cards)
        et_al_shown = _compute_et_al_shown_counts(
            ordered_cards,
            lead_initials_ids=lead_initial_ids,
            et_al_from=et_al_from,
            missing_year=missing_year,
        )
        year_suffixes = _compute_year_suffixes(
            ordered_cards,
            lead_initials_ids=lead_initial_ids,
            et_al_shown=et_al_shown,
            et_al_from=et_al_from,
            missing_year=missing_year,
            et_al_label=str(self._style.get("et_al_label", "et al.")),
            parenthetical_and=str(self._style.get("parenthetical_and", "&")),
            narrative_and=str(self._style.get("narrative_and", "and")),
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

    def _in_text_author_runs(
        self,
        card: SourceCard,
        *,
        occurrence_id: str,
        parenthetical: bool,
        plan: DocumentCitationPlan,
        introduced_orgs: set[str] | None = None,
        record_org_intro: bool = True,
    ) -> tuple[tuple[TextRun, ...], str, bool, str]:
        """Return ``(author_runs, collapse_key, is_quoted_title, narrative_paren_prefix)``.

        For a group author on first narrative mention, ``narrative_paren_prefix`` is
        ``"<ABBR>, "`` so narrative form renders ``World Health Organization (WHO, 2020)``.
        """
        if is_legal_source(card):
            runs, key = format_legal_in_text_runs(card)
            return (runs, key, False, "")

        org_info = _sole_group_org_key(card)
        if org_info is not None:
            org_key, full_name, abbr = org_info
            first_occ = plan.group_first_mention.get(org_key)
            already_introduced = introduced_orgs is not None and org_key in introduced_orgs
            is_first = (first_occ is None or first_occ == occurrence_id) and not already_introduced
            if is_first:
                if record_org_intro and introduced_orgs is not None:
                    introduced_orgs.add(org_key)
                if parenthetical:
                    text = f"{full_name} [{abbr}]"
                    return ((TextRun(text),), f"org:{org_key}", False, "")
                return ((TextRun(full_name),), f"org:{org_key}", False, f"{abbr}, ")
            return ((TextRun(abbr),), f"org:{org_key}", False, "")

        creators, _role = primary_creators(card)
        if not creators:
            runs, is_quoted = format_anonymous_in_text_title(card)
            key = ("q:" if is_quoted else "i:") + "".join(r.text for r in runs)
            return (runs, key, is_quoted, "")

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
        return ((TextRun(text),), f"{author_identity_key(card)}\x1f{text}", False, "")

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
            prim_title = fold_sort_text(clean_str(item.secondary_of.title))
            is_ascii_year = prim_year.isascii() and prim_year.isdigit() and len(prim_year) <= 4
            return (
                ((prim_author, ""),),
                (1, int(prim_year), 0, 0, "") if is_ascii_year else (0, 0, 0, 0, prim_year),
                "",
                prim_title,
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
        secondary_conn = str(self._style.get("secondary_connector", "as cited in"))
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
            """Render one item's inner runs, collapse key, date string, and locator string."""
            date_str = format_in_text_date(
                card,
                year_suffix=plan.year_suffixes.get(card.source_id, ""),
                missing_year=missing_year,
            )
            loc_str = format_locator_apa(item.locator)
            prefix = clean_str(item.prefix)
            suffix = clean_str(item.suffix)
            sec = item.secondary_of
            prim_author = clean_str(sec.author) if sec is not None else ""
            prim_year = clean_str(sec.year) if sec is not None else ""

            out: list[TextRun] = []
            if prefix:
                out.append(TextRun(f"{prefix} "))

            should_record = record_org_intro and (not suppress_author or bool(prim_author))
            author_runs, collapse_key, is_quoted, _narr_prefix = self._in_text_author_runs(
                card,
                occurrence_id=cluster.occurrence_id,
                parenthetical=parenthetical,
                plan=plan,
                introduced_orgs=introduced_orgs,
                record_org_intro=should_record,
            )

            if prim_author:
                if prim_year:
                    out.append(TextRun(f"{prim_author}, {prim_year}, {secondary_conn} "))
                else:
                    out.append(TextRun(f"{prim_author}, {secondary_conn} "))
                _append_item_core(out, author_runs, is_quoted, date_str, loc_str, suppress=False)
                collapse_key = ""
            else:
                _append_item_core(
                    out,
                    author_runs,
                    is_quoted,
                    date_str,
                    loc_str,
                    suppress=suppress_author,
                )

            if suffix:
                sep_s = "" if suffix[0] in ",;:" else ", "
                out.append(TextRun(f"{sep_s}{suffix}"))
            return (out, collapse_key, date_str, loc_str)

        # Single-item narrative citation (or same-author multi-item narrative)
        if form == "narrative" and not cluster.suppress_author:
            if len(rows) == 1:
                _idx, item, card = rows[0]
                date_str = format_in_text_date(
                    card,
                    year_suffix=plan.year_suffixes.get(card.source_id, ""),
                    missing_year=missing_year,
                )
                loc_str = format_locator_apa(item.locator)
                prefix = clean_str(item.prefix)
                suffix = clean_str(item.suffix)
                sec = item.secondary_of
                prim_author = clean_str(sec.author) if sec is not None else ""
                prim_year = clean_str(sec.year) if sec is not None else ""

                if prim_author:
                    sec_author_runs, _ck, sec_quoted, _np = self._in_text_author_runs(
                        card,
                        occurrence_id=cluster.occurrence_id,
                        parenthetical=True,
                        plan=plan,
                        introduced_orgs=introduced_orgs,
                    )
                    runs: list[TextRun] = [TextRun(f"{prim_author} (")]
                    if prefix:
                        runs.append(TextRun(f"{prefix} "))
                    if prim_year:
                        runs.append(TextRun(f"{prim_year}, {secondary_conn} "))
                    else:
                        runs.append(TextRun(f"{secondary_conn} "))
                    _append_item_core(
                        runs, sec_author_runs, sec_quoted, date_str, loc_str, suppress=False
                    )
                    if suffix:
                        sep_s = "" if suffix[0] in ",;:" else ", "
                        runs.append(TextRun(f"{sep_s}{suffix}"))
                    runs.append(TextRun(")"))
                    return RenderedCitation(inline_runs=merge_runs(runs))

                author_runs, _ck, is_quoted, narr_paren_prefix = self._in_text_author_runs(
                    card,
                    occurrence_id=cluster.occurrence_id,
                    parenthetical=False,
                    plan=plan,
                    introduced_orgs=introduced_orgs,
                )
                runs = []
                if is_quoted:
                    runs.append(TextRun('"'))
                    runs.extend(author_runs)
                    runs.append(TextRun('"'))
                else:
                    runs.extend(author_runs)
                inner_parts: list[str] = []
                if prefix:
                    inner_parts.append(prefix)
                if date_str:
                    date_piece = f"{narr_paren_prefix}{date_str}" if narr_paren_prefix else date_str
                    if loc_str:
                        date_piece = f"{date_piece}, {loc_str}"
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

            # Multi-item narrative: collapse when all items share the same author group
            if all(item.secondary_of is None for _i, item, _c in rows):
                first_runs, first_ckey, first_quoted, first_narr_prefix = self._in_text_author_runs(
                    rows[0][2],
                    occurrence_id=cluster.occurrence_id,
                    parenthetical=False,
                    plan=plan,
                    introduced_orgs=introduced_orgs,
                    record_org_intro=False,
                )
                all_same_author = bool(first_ckey) and all(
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
                if all_same_author:
                    runs = []
                    if first_quoted:
                        runs.append(TextRun('"'))
                        runs.extend(first_runs)
                        runs.append(TextRun('"'))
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
                        loc_str = format_locator_apa(item.locator)
                        prefix = clean_str(item.prefix)
                        suffix = clean_str(item.suffix)
                        piece = (
                            f"{first_narr_prefix}{date_str}"
                            if r_idx == 0 and first_narr_prefix
                            else date_str
                        )
                        if prefix:
                            piece = f"{prefix} {piece}"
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

        # Parenthetical (single or multi-source with APA 7th same-author year collapsing)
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


def _append_item_core(
    out: list[TextRun],
    author_runs: tuple[TextRun, ...],
    is_quoted: bool,
    date_str: str,
    loc_str: str,
    *,
    suppress: bool,
) -> None:
    if suppress or not author_runs:
        if date_str and loc_str:
            out.append(TextRun(f"{date_str}, {loc_str}"))
        elif date_str:
            out.append(TextRun(date_str))
        elif loc_str:
            out.append(TextRun(loc_str))
        return
    if is_quoted:
        raw_title = "".join(r.text for r in author_runs)
        if not date_str:
            out.append(TextRun(f'"{raw_title}"'))
        elif raw_title and raw_title[-1] in "?!":
            out.append(TextRun(f'"{raw_title}" {date_str}'))
        else:
            out.append(TextRun(f'"{raw_title}," {date_str}'))
    else:
        out.extend(author_runs)
        if date_str:
            out.append(TextRun(f", {date_str}"))
    if loc_str:
        out.append(TextRun(f", {loc_str}"))
