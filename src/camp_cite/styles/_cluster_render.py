"""Shared author-date citation-cluster planning and rendering helpers."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from camp_cite.coerce import strip_control_and_bidi
from camp_cite.model import (
    CitationCluster,
    CitationItem,
    Contributor,
    DocumentCitationPlan,
    Locator,
    RenderedCitation,
    SourceCard,
    TextRun,
)
from camp_cite.names import fold_sort_text
from camp_cite.styles._shared_helpers import clean_str as _clean_str
from camp_cite.styles._style_common import (
    merge_runs,
    sole_group_org_key,
    validate_citation_form,
)


@dataclass(frozen=True, slots=True)
class InTextAuthorSlot:
    """Resolved in-text author/title runs and collapse metadata for one citation item."""

    runs: tuple[TextRun, ...]
    collapse_key: str
    is_quoted: bool = False
    use_comma: bool = True
    narrative_paren_prefix: str = ""


def make_group_mention_recorder(
    group_first_mention: dict[str, str],
    *,
    primary_creators_fn: Callable[[SourceCard], tuple[tuple[Contributor, ...], str]],
    verified_group_abbreviation_fn: Callable[[Contributor], str],
    group_in_text_name_fn: Callable[[Contributor], str],
) -> Callable[[CitationCluster, CitationItem, SourceCard], None]:
    """Build an ``on_item`` callback for ``collect_cited_cards`` recording first group mentions."""

    def _record(cluster: CitationCluster, _item: CitationItem, card: SourceCard) -> None:
        if cluster.suppress_author:
            return
        org_info = sole_group_org_key(
            card,
            primary_creators_fn=primary_creators_fn,
            verified_group_abbreviation_fn=verified_group_abbreviation_fn,
            group_in_text_name_fn=group_in_text_name_fn,
        )
        if org_info is not None and org_info[0] not in group_first_mention:
            group_first_mention[org_info[0]] = cluster.occurrence_id

    return _record


def cluster_item_sort_key_common(
    item: CitationItem,
    card: SourceCard,
    index: int,
    plan: DocumentCitationPlan,
    *,
    missing_year: str,
    title_sort_key_fn: Callable[[SourceCard], str],
    author_list_sort_key_fn: Callable[..., tuple[tuple[str, str], ...]],
    date_sort_key_fn: Callable[..., tuple[Any, ...]],
    secondary_year_key_fn: Callable[[str, bool], tuple[Any, ...]],
    clean_fn: Callable[[object], str] = _clean_str,
) -> tuple[Any, ...]:
    """Compute a sort key for one item inside a multi-source citation cluster."""
    if item.secondary_of is not None and clean_fn(item.secondary_of.author):
        prim_author = fold_sort_text(clean_fn(item.secondary_of.author))
        prim_year = clean_fn(item.secondary_of.year)
        prim_title = fold_sort_text(clean_fn(item.secondary_of.title))
        is_ascii_year = prim_year.isascii() and prim_year.isdigit() and len(prim_year) <= 4
        return (
            ((prim_author, ""),),
            secondary_year_key_fn(prim_year, is_ascii_year),
            "",
            prim_title,
            index,
        )
    t_key = title_sort_key_fn(card)
    return (
        author_list_sort_key_fn(card, fallback_title_sort=t_key),
        date_sort_key_fn(card, missing_year=missing_year),
        plan.year_suffixes.get(card.source_id, ""),
        t_key,
        index,
    )


def resolve_group_in_text_slot(
    card: SourceCard,
    *,
    occurrence_id: str,
    parenthetical: bool,
    plan: DocumentCitationPlan,
    primary_creators_fn: Callable[[SourceCard], tuple[tuple[Contributor, ...], str]],
    verified_group_abbreviation_fn: Callable[[Contributor], str],
    group_in_text_name_fn: Callable[[Contributor], str],
    introduced_orgs: set[str] | None,
    record_org_intro: bool,
    introduce_abbr_inline: bool,
    use_comma: bool,
) -> InTextAuthorSlot | None:
    """Resolve a sole group author with a verified abbreviation, or return ``None``."""
    org_info = sole_group_org_key(
        card,
        primary_creators_fn=primary_creators_fn,
        verified_group_abbreviation_fn=verified_group_abbreviation_fn,
        group_in_text_name_fn=group_in_text_name_fn,
    )
    if org_info is None:
        return None
    org_key, full_name, abbr = org_info
    first_occ = plan.group_first_mention.get(org_key)
    already_introduced = introduced_orgs is not None and org_key in introduced_orgs
    is_first = (first_occ is None or first_occ == occurrence_id) and not already_introduced
    if is_first:
        if record_org_intro and introduced_orgs is not None:
            introduced_orgs.add(org_key)
        if introduce_abbr_inline:
            if parenthetical:
                return InTextAuthorSlot(
                    runs=(TextRun(f"{full_name} [{abbr}]"),),
                    collapse_key=f"org:{org_key}",
                    use_comma=use_comma,
                )
            return InTextAuthorSlot(
                runs=(TextRun(full_name),),
                collapse_key=f"org:{org_key}",
                use_comma=use_comma,
                narrative_paren_prefix=f"{abbr}, ",
            )
        return InTextAuthorSlot(
            runs=(TextRun(full_name),),
            collapse_key=f"org:{org_key}",
            use_comma=use_comma,
        )
    return InTextAuthorSlot(
        runs=(TextRun(abbr),),
        collapse_key=f"org:{org_key}",
        use_comma=use_comma,
    )


def _append_item_core(
    out: list[TextRun],
    slot: InTextAuthorSlot,
    date_str: str,
    loc_str: str,
    *,
    suppress: bool,
    quote_char: str,
    comma_inside_quote: bool,
) -> None:
    if suppress or not slot.runs:
        if date_str and loc_str:
            out.append(TextRun(f"{date_str}, {loc_str}"))
        elif date_str:
            out.append(TextRun(date_str))
        elif loc_str:
            out.append(TextRun(loc_str))
        return

    if slot.is_quoted and comma_inside_quote:
        raw_title = "".join(r.text for r in slot.runs)
        if not date_str:
            out.append(TextRun(f"{quote_char}{raw_title}{quote_char}"))
        elif raw_title and raw_title[-1] in "?!":
            out.append(TextRun(f"{quote_char}{raw_title}{quote_char} {date_str}"))
        else:
            out.append(TextRun(f"{quote_char}{raw_title},{quote_char} {date_str}"))
    else:
        if slot.is_quoted:
            out.append(TextRun(quote_char))
            out.extend(slot.runs)
            out.append(TextRun(quote_char))
        else:
            out.extend(slot.runs)
        if date_str:
            sep = ", " if slot.use_comma else " "
            out.append(TextRun(f"{sep}{date_str}"))

    if loc_str:
        out.append(TextRun(f", {loc_str}"))


def _join_suffix(base: str, suffix: str) -> str:
    if not suffix:
        return base
    if not base:
        return suffix
    sep = "" if suffix[0] in ",;:" else ", "
    return f"{base}{sep}{suffix}"


def _wrap_slot_runs(slot: InTextAuthorSlot, quote_char: str) -> list[TextRun]:
    if slot.is_quoted:
        return [TextRun(quote_char), *slot.runs, TextRun(quote_char)]
    return list(slot.runs)


def render_author_date_cluster(
    cluster: CitationCluster,
    plan: DocumentCitationPlan,
    *,
    style: Mapping[str, Any],
    default_secondary_connector: str,
    quote_char: str,
    comma_inside_quote: bool,
    secondary_primary_comma: bool,
    include_primary_locator: bool,
    format_date_fn: Callable[..., str],
    format_locator_fn: Callable[[Locator | None], str],
    sort_key_fn: Callable[[CitationItem, SourceCard, int, DocumentCitationPlan], tuple[Any, ...]],
    author_slot_fn: Callable[..., InTextAuthorSlot],
    clean_fn: Callable[[object], str] = _clean_str,
) -> RenderedCitation:
    """Render an author-date citation cluster with narrative/parenthetical same-author collapsing."""
    form = validate_citation_form(cluster.form)
    if not cluster.items:
        return RenderedCitation(inline_runs=())

    missing_year = str(style.get("missing_year", "n.d."))
    secondary_conn = str(style.get("secondary_connector", default_secondary_connector))
    sep = str(style.get("citation_separator", "; "))

    rows: list[tuple[int, CitationItem, SourceCard]] = []
    for idx, item in enumerate(cluster.items):
        card = plan.cards.get(item.source_id)
        if card is None:
            raise ValueError(
                f"{' '.join(strip_control_and_bidi(item.source_id).split())} is not in the list."
            )
        rows.append((idx, item, card))
    if len(rows) > 1:
        rows.sort(key=lambda row: sort_key_fn(row[1], row[2], row[0], plan))

    introduced_orgs: set[str] = set()

    def _item_fields(
        item: CitationItem, card: SourceCard
    ) -> tuple[str, str, str, str, str, str, str]:
        date_str = format_date_fn(
            card,
            year_suffix=plan.year_suffixes.get(card.source_id, ""),
            missing_year=missing_year,
        )
        loc_str = format_locator_fn(item.locator)
        prefix = clean_fn(item.prefix)
        suffix = clean_fn(item.suffix)
        sec = item.secondary_of
        prim_author = clean_fn(sec.author) if sec is not None else ""
        prim_year = clean_fn(sec.year) if sec is not None else ""
        prim_loc = (
            format_locator_fn(sec.locator) if (sec is not None and include_primary_locator) else ""
        )
        return (date_str, loc_str, prefix, suffix, prim_author, prim_year, prim_loc)

    def _render_item(
        item: CitationItem,
        card: SourceCard,
        *,
        suppress_author: bool,
        record_org_intro: bool = True,
    ) -> tuple[list[TextRun], str, str, str]:
        date_str, loc_str, prefix, suffix, prim_author, prim_year, prim_loc = _item_fields(
            item, card
        )
        out: list[TextRun] = [TextRun(f"{prefix} ")] if prefix else []
        slot = author_slot_fn(
            card,
            occurrence_id=cluster.occurrence_id,
            parenthetical=True,
            plan=plan,
            introduced_orgs=introduced_orgs,
            record_org_intro=record_org_intro and (not suppress_author or bool(prim_author)),
        )
        if prim_author:
            prim_sep = ", " if secondary_primary_comma else " "
            prim_head = f"{prim_author}{prim_sep}{prim_year}" if prim_year else prim_author
            if prim_loc:
                prim_head = f"{prim_head}, {prim_loc}"
            out.append(TextRun(f"{prim_head}, {secondary_conn} "))
            _append_item_core(
                out,
                slot,
                date_str,
                loc_str,
                suppress=False,
                quote_char=quote_char,
                comma_inside_quote=comma_inside_quote,
            )
            collapse_key = ""
        else:
            _append_item_core(
                out,
                slot,
                date_str,
                loc_str,
                suppress=suppress_author,
                quote_char=quote_char,
                comma_inside_quote=comma_inside_quote,
            )
            collapse_key = slot.collapse_key
        if suffix:
            out.append(TextRun(("" if suffix[0] in ",;:" else ", ") + suffix))
        return (out, collapse_key, date_str, loc_str)

    if form == "narrative" and not cluster.suppress_author:
        if len(rows) == 1:
            _idx, item, card = rows[0]
            date_str, loc_str, prefix, suffix, prim_author, prim_year, prim_loc = _item_fields(
                item, card
            )
            if prim_author:
                sec_slot = author_slot_fn(
                    card,
                    occurrence_id=cluster.occurrence_id,
                    parenthetical=True,
                    plan=plan,
                    introduced_orgs=introduced_orgs,
                )
                runs: list[TextRun] = [TextRun(f"{prim_author} (")]
                if prefix:
                    runs.append(TextRun(f"{prefix} "))
                prim_inner = ", ".join(p for p in (prim_year, prim_loc) if p)
                runs.append(
                    TextRun(
                        f"{prim_inner}, {secondary_conn} " if prim_inner else f"{secondary_conn} "
                    )
                )
                _append_item_core(
                    runs,
                    sec_slot,
                    date_str,
                    loc_str,
                    suppress=False,
                    quote_char=quote_char,
                    comma_inside_quote=comma_inside_quote,
                )
                if suffix:
                    runs.append(TextRun(("" if suffix[0] in ",;:" else ", ") + suffix))
                runs.append(TextRun(")"))
                return RenderedCitation(inline_runs=merge_runs(runs))

            slot = author_slot_fn(
                card,
                occurrence_id=cluster.occurrence_id,
                parenthetical=False,
                plan=plan,
                introduced_orgs=introduced_orgs,
            )
            runs = _wrap_slot_runs(slot, quote_char)
            date_piece = f"{slot.narrative_paren_prefix}{date_str}" if date_str else ""
            if date_piece and loc_str:
                date_piece = f"{date_piece}, {loc_str}"
            elif not date_piece:
                date_piece = loc_str
            date_piece = _join_suffix(date_piece, suffix)
            inner = " ".join(p for p in (prefix, date_piece) if p)
            if inner:
                runs.append(TextRun(f" ({inner})"))
            return RenderedCitation(inline_runs=merge_runs(runs))

        if all(item.secondary_of is None for _i, item, _c in rows):
            first_slot = author_slot_fn(
                rows[0][2],
                occurrence_id=cluster.occurrence_id,
                parenthetical=False,
                plan=plan,
                introduced_orgs=introduced_orgs,
                record_org_intro=False,
            )
            all_same = bool(first_slot.collapse_key) and all(
                author_slot_fn(
                    c,
                    occurrence_id=cluster.occurrence_id,
                    parenthetical=False,
                    plan=plan,
                    introduced_orgs=introduced_orgs,
                    record_org_intro=False,
                ).collapse_key
                == first_slot.collapse_key
                for _i, _it, c in rows[1:]
            )
            if all_same:
                runs = _wrap_slot_runs(first_slot, quote_char)
                pieces: list[str] = []
                prev_had_detail = False
                for r_idx, (_orig_i, item, card) in enumerate(rows):
                    date_str, loc_str, prefix, suffix, _pa, _py, _pl = _item_fields(item, card)
                    piece = (
                        f"{first_slot.narrative_paren_prefix}{date_str}"
                        if r_idx == 0 and first_slot.narrative_paren_prefix
                        else date_str
                    )
                    if prefix:
                        piece = f"{prefix} {piece}"
                    if loc_str:
                        piece = f"{piece}, {loc_str}"
                    piece = _join_suffix(piece, suffix)
                    joiner = ("; " if (prev_had_detail or prefix) else ", ") if r_idx > 0 else ""
                    pieces.append(joiner + piece)
                    prev_had_detail = bool(loc_str or suffix)
                runs.append(TextRun(f" ({''.join(pieces)})"))
                return RenderedCitation(inline_runs=merge_runs(runs))

    grouped_runs: list[list[TextRun]] = []
    i = 0
    while i < len(rows):
        _idx, item, card = rows[i]
        can_collapse = (
            item.secondary_of is None
            and item.locator is None
            and not clean_fn(item.prefix)
            and not clean_fn(item.suffix)
        )
        item_runs, ckey, _first_date, _first_loc = _render_item(
            item, card, suppress_author=cluster.suppress_author
        )
        if can_collapse and ckey:
            extra_dates: list[str] = []
            j = i + 1
            while j < len(rows):
                _jdx, nxt_item, nxt_card = rows[j]
                if (
                    nxt_item.secondary_of is not None
                    or clean_fn(nxt_item.prefix)
                    or clean_fn(nxt_item.suffix)
                ):
                    break
                _nxt_runs, nxt_ckey, nxt_date, nxt_loc = _render_item(
                    nxt_item,
                    nxt_card,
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
