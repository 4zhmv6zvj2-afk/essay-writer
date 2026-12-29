"""Single-owner double-locked manual citation partitioning, rendering, sorting, and Gate 1 auditing."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Final

from camp_cite import (
    CheckIssue,
    CitationCluster,
    CitationItem,
    DocumentCitationPlan,
    ReferenceEntry,
    RenderedCitation,
    SourceCard,
    StylePlugin,
    TextRun,
    get_style,
)
from camp_cite._generate_guardrails import (
    extract_plan_guardrails,
    filter_diagnostics_for_source,
)
from essay_writer.domain.ir import normalize_referencing_style
from essay_writer.domain.manual_citation_codec import (
    normalize_manual_citation,
    normalize_manual_citations_map,
)
from essay_writer.domain.text_norm import strip_control_and_bidi, transliterate_unicode

__all__ = [
    "STYLE_DISPLAY",
    "ManualCitationEntry",
    "PartitionedCitationPlan",
    "check_source_unsupported_by_lean",
    "format_manual_inline_item",
    "is_plan_refused_unsupported",
    "manual_reference_sort_key",
    "plan_document_with_manual_partition",
    "render_cluster_with_manual",
    "resolve_active_manual_entry",
    "sort_and_merge_bibliography_rows",
]

STYLE_DISPLAY: Final[dict[str, str]] = {
    "harvard_ctr": "Harvard (Cite Them Right, UK)",
    "harvard_au": "Harvard (Australian / UNSW)",
    "apa7": "APA 7th Edition",
}
_YEAR_IN_PARENS_RE: Final[re.Pattern[str]] = re.compile(
    r"\(\s*((?:1[6-9]|20)\d{2}[a-z]?|n\.d\.(?:-[a-z])?|in press|forthcoming)\b",
    re.IGNORECASE,
)
_BARE_YEAR_RE: Final[re.Pattern[str]] = re.compile(r"\b((?:1[6-9]|20)\d{2}[a-z]?)\b")
_LOCATOR_PREFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:pp?\.|paras?\.|ch\.|chap\.|sec\.|ss?\.|fig\.|table|vol\.|part)(?:\s|$)",
    re.IGNORECASE,
)
_RANGE_DASHES: Final[tuple[str, ...]] = ("-", "\u2013", "\u2014")
_LEADING_SORT_PUNCT: Final[str] = " \"'\u2018\u2019\u201c\u201d(["


@dataclass(frozen=True)
class ManualCitationEntry:
    """Validated manual citation entry active for one refused source in one style."""

    source_id: str
    style_id: str
    in_text: str
    reference_text: str


@dataclass(frozen=True)
class PartitionedCitationPlan:
    """Result of double-locked Lean batch planning with refused-card partitioning."""

    style_id: str
    plugin: StylePlugin
    lean_plan: DocumentCitationPlan | None
    refused_unsupported_ids: frozenset[str]
    active_manual_by_id: Mapping[str, ManualCitationEntry]
    refused_without_manual_ids: frozenset[str]
    lean_diagnostics_by_id: Mapping[str, tuple[CheckIssue, ...]]
    lean_sections_by_id: Mapping[str, str]
    per_card_plans: Mapping[str, DocumentCitationPlan] = MappingProxyType({})


def is_plan_refused_unsupported(
    plan: DocumentCitationPlan,
    *,
    source_id: str | None = None,
) -> bool:
    """Return True iff Lean returned ``verdict == 'refused'`` with ``UNSUPPORTED_SECTION``."""
    verdict, diagnostics, _sections = extract_plan_guardrails(plan)
    if verdict != "refused":
        return False
    relevant = (
        filter_diagnostics_for_source(diagnostics, source_id)
        if source_id is not None
        else diagnostics
    )
    return any(d.code == "UNSUPPORTED_SECTION" for d in relevant)


def check_source_unsupported_by_lean(
    card: SourceCard,
    *,
    style_id: str,
    plugin: StylePlugin | None = None,
) -> tuple[bool, DocumentCitationPlan]:
    """Run live single-card Lean evaluation and return ``(is_unsupported, plan)``."""
    canon_style = normalize_referencing_style(style_id)
    active_plugin = plugin if plugin is not None else get_style(canon_style)
    plan = active_plugin.plan_document([card])
    return is_plan_refused_unsupported(plan, source_id=card.source_id), plan


def resolve_active_manual_entry(
    source_id: str,
    style_id: str,
    manual_citations: Mapping[str, Mapping[str, Mapping[str, str]]] | None,
) -> ManualCitationEntry | None:
    """Return a validated ``ManualCitationEntry`` for ``(source_id, style_id)`` or ``None``."""
    if not manual_citations:
        return None
    canon_style = normalize_referencing_style(style_id)
    normalized = normalize_manual_citations_map(manual_citations)
    style_map = normalized.get(source_id)
    if not style_map:
        return None
    raw = style_map.get(canon_style)
    if not raw:
        return None
    try:
        pair = normalize_manual_citation(raw.get("in_text"), raw.get("reference_text"))
    except ValueError:
        return None
    if pair is None:
        return None
    return ManualCitationEntry(
        source_id=source_id,
        style_id=canon_style,
        in_text=pair[0],
        reference_text=pair[1],
    )


def _build_lean_clusters_for_partition(
    clusters: Sequence[CitationCluster],
    lean_card_ids: AbstractSet[str],
    refused_ids: AbstractSet[str],
) -> list[CitationCluster]:
    lean_clusters: list[CitationCluster] = []
    for cl in clusters:
        has_refused = any(item.source_id in refused_ids for item in cl.items)
        if not has_refused:
            if all(item.source_id in lean_card_ids for item in cl.items):
                lean_clusters.append(cl)
            continue
        for idx, item in enumerate(cl.items):
            if item.source_id not in lean_card_ids:
                continue
            lean_clusters.append(
                CitationCluster(
                    occurrence_id=f"{cl.occurrence_id}__m{idx}",
                    form="parenthetical",
                    items=(item,),
                    position_index=cl.position_index,
                    suppress_author=cl.suppress_author,
                    suppress_date=cl.suppress_date,
                )
            )
    return lean_clusters


def _identify_refused_cards(
    plugin: StylePlugin,
    cards: Sequence[SourceCard],
    candidate_plan: DocumentCitationPlan,
) -> tuple[
    set[str],
    dict[str, tuple[CheckIssue, ...]],
    dict[str, str],
    dict[str, DocumentCitationPlan],
]:
    _verdict, diags, _secs = extract_plan_guardrails(candidate_plan)
    suspect_ids = {
        d.source_id.strip()
        for d in diags
        if d.code == "UNSUPPORTED_SECTION" and isinstance(d.source_id, str) and d.source_id.strip()
    }
    cards_by_id = {c.source_id: c for c in cards}
    refused_ids: set[str] = set()
    refused_diags: dict[str, tuple[CheckIssue, ...]] = {}
    refused_secs: dict[str, str] = {}
    per_card_plans: dict[str, DocumentCitationPlan] = {}

    def _probe(card: SourceCard) -> None:
        if card.source_id in per_card_plans:
            return
        single_plan = plugin.plan_document([card])
        per_card_plans[card.source_id] = single_plan
        if is_plan_refused_unsupported(single_plan, source_id=card.source_id):
            refused_ids.add(card.source_id)
            _sv, s_diags, s_secs = extract_plan_guardrails(single_plan)
            refused_diags[card.source_id] = filter_diagnostics_for_source(s_diags, card.source_id)
            if card.source_id in s_secs:
                refused_secs[card.source_id] = s_secs[card.source_id]

    for sid in sorted(suspect_ids):
        if sid in cards_by_id:
            _probe(cards_by_id[sid])

    remaining = [c for c in cards if c.source_id not in refused_ids]
    if remaining and (
        not refused_ids or is_plan_refused_unsupported(plugin.plan_document(remaining))
    ):
        for card in remaining:
            _probe(card)
    return refused_ids, refused_diags, refused_secs, per_card_plans


def plan_document_with_manual_partition(
    plugin: StylePlugin,
    cards: Sequence[SourceCard],
    clusters: Sequence[CitationCluster] = (),
    *,
    style_id: str,
    manual_citations: Mapping[str, Mapping[str, Mapping[str, str]]] | None = None,
) -> PartitionedCitationPlan:
    """Fast-path whole-document Lean planning, partitioning refused cards only on ``UNSUPPORTED_SECTION``."""
    canon_style = normalize_referencing_style(style_id)
    if not cards:
        empty_plan = plugin.plan_document((), ())
        return PartitionedCitationPlan(
            style_id=canon_style,
            plugin=plugin,
            lean_plan=empty_plan,
            refused_unsupported_ids=frozenset(),
            active_manual_by_id=MappingProxyType({}),
            refused_without_manual_ids=frozenset(),
            lean_diagnostics_by_id=MappingProxyType({}),
            lean_sections_by_id=MappingProxyType({}),
        )

    candidate = plugin.plan_document(cards, clusters)
    if not is_plan_refused_unsupported(candidate):
        return PartitionedCitationPlan(
            style_id=canon_style,
            plugin=plugin,
            lean_plan=candidate,
            refused_unsupported_ids=frozenset(),
            active_manual_by_id=MappingProxyType({}),
            refused_without_manual_ids=frozenset(),
            lean_diagnostics_by_id=MappingProxyType({}),
            lean_sections_by_id=MappingProxyType({}),
        )

    refused_ids, refused_diags, refused_secs, per_card_plans = _identify_refused_cards(
        plugin, cards, candidate
    )
    active_manual: dict[str, ManualCitationEntry] = {}
    without_manual: set[str] = set()
    for sid in sorted(refused_ids):
        entry = resolve_active_manual_entry(sid, canon_style, manual_citations)
        if entry is not None:
            active_manual[sid] = entry
        else:
            without_manual.add(sid)

    lean_cards = [c for c in cards if c.source_id not in refused_ids]
    lean_card_ids = {c.source_id for c in lean_cards}
    lean_plan: DocumentCitationPlan | None = None
    if lean_cards:
        lean_clusters = _build_lean_clusters_for_partition(clusters, lean_card_ids, refused_ids)
        lean_plan = plugin.plan_document(lean_cards, lean_clusters)

    return PartitionedCitationPlan(
        style_id=canon_style,
        plugin=plugin,
        lean_plan=lean_plan,
        refused_unsupported_ids=frozenset(refused_ids),
        active_manual_by_id=MappingProxyType(active_manual),
        refused_without_manual_ids=frozenset(without_manual),
        lean_diagnostics_by_id=MappingProxyType(refused_diags),
        lean_sections_by_id=MappingProxyType(refused_secs),
        per_card_plans=MappingProxyType(per_card_plans),
    )


def _format_locator_fragment(raw_locator: str) -> str:
    cleaned = " ".join(strip_control_and_bidi(raw_locator).split()).strip()
    if not cleaned:
        return ""
    if _LOCATOR_PREFIX_RE.match(cleaned) is not None:
        return cleaned
    if any(dash in cleaned for dash in _RANGE_DASHES):
        return f"pp. {cleaned}"
    return f"p. {cleaned}"


def _locator_text_from_item(item: CitationItem) -> str:
    loc = item.locator
    if loc is None:
        return ""
    raw = str(getattr(loc, "raw", "") or "").strip()
    if raw:
        return _format_locator_fragment(raw)
    val = str(getattr(loc, "value", "") or "").strip()
    return _format_locator_fragment(val) if val else ""


def format_manual_inline_item(
    entry: ManualCitationEntry,
    *,
    locator: str = "",
    form: str = "parenthetical",
    strip_outer_parens: bool = False,
    scrub_fn: Callable[[str], str] | None = None,
) -> str:
    """Format one manual citation item, appending locator and handling mixed-cluster parens."""
    raw_in_text = scrub_fn(entry.in_text) if scrub_fn is not None else entry.in_text
    base = strip_control_and_bidi(raw_in_text).strip()
    loc_text = _format_locator_fragment(locator) if locator else ""
    wrapped = len(base) >= 2 and base.startswith("(") and base.endswith(")")
    inner = base[1:-1].strip() if wrapped else base
    with_loc = f"{inner}, {loc_text}" if loc_text else inner

    if strip_outer_parens:
        return with_loc
    if wrapped:
        return f"({with_loc})"
    if not loc_text:
        return base
    if form == "narrative":
        return f"{base} ({loc_text})"
    return f"({with_loc})"


def _strip_outer_paren_runs(runs: Sequence[TextRun], fallback_text: str) -> tuple[TextRun, ...]:
    if runs:
        source_runs = list(runs)
    elif fallback_text:
        source_runs = [TextRun(fallback_text)]
    else:
        return ()
    joined = "".join(r.text for r in source_runs)
    if not (joined.startswith("(") and joined.endswith(")")):
        return tuple(source_runs)
    first = source_runs[0]
    source_runs[0] = replace(first, text=first.text[1:])
    last = source_runs[-1]
    source_runs[-1] = replace(last, text=last.text[:-1])
    return tuple(r for r in source_runs if r.text)


def render_cluster_with_manual(
    cluster: CitationCluster,
    partitioned: PartitionedCitationPlan,
    *,
    scrub_fn: Callable[[str], str] | None = None,
) -> RenderedCitation:
    """Render a Lean, manual, or mixed citation cluster using ``partitioned``."""
    for item in cluster.items:
        if item.source_id in partitioned.refused_without_manual_ids:
            style_name = STYLE_DISPLAY.get(partitioned.style_id, partitioned.style_id)
            raise ValueError(
                f"{item.source_id}: citation is not supported in {style_name} and has no manual citation."
            )

    has_manual = any(item.source_id in partitioned.active_manual_by_id for item in cluster.items)
    if not has_manual:
        if partitioned.lean_plan is None:
            raise ValueError("No Lean citation plan is available for this citation.")
        return partitioned.plugin.render_cluster(cluster, partitioned.lean_plan)

    if len(cluster.items) == 1:
        only = cluster.items[0]
        entry = partitioned.active_manual_by_id[only.source_id]
        text = format_manual_inline_item(
            entry,
            locator=_locator_text_from_item(only),
            form=cluster.form,
            strip_outer_parens=False,
            scrub_fn=scrub_fn,
        )
        return RenderedCitation(inline_runs=(TextRun(text),))

    combined_runs: list[TextRun] = [TextRun("(")]
    for idx, item in enumerate(cluster.items):
        if idx > 0:
            combined_runs.append(TextRun("; "))
        manual_entry = partitioned.active_manual_by_id.get(item.source_id)
        if manual_entry is not None:
            piece = format_manual_inline_item(
                manual_entry,
                locator=_locator_text_from_item(item),
                form="parenthetical",
                strip_outer_parens=True,
                scrub_fn=scrub_fn,
            )
            combined_runs.append(TextRun(piece))
        else:
            if partitioned.lean_plan is None:
                raise ValueError(f"{item.source_id}: missing Lean plan for mixed citation cluster.")
            sub_cluster = CitationCluster(
                occurrence_id=f"{cluster.occurrence_id}__m{idx}",
                form="parenthetical",
                items=(item,),
                position_index=cluster.position_index,
                suppress_author=cluster.suppress_author,
                suppress_date=cluster.suppress_date,
            )
            rendered = partitioned.plugin.render_cluster(sub_cluster, partitioned.lean_plan)
            inner_runs = _strip_outer_paren_runs(rendered.inline_runs, rendered.inline_text)
            combined_runs.extend(inner_runs)
    combined_runs.append(TextRun(")"))
    return RenderedCitation(inline_runs=tuple(combined_runs))


def manual_reference_sort_key(text: str) -> tuple[str, str, str]:
    """Deterministic best-effort ``(first_author_surname, year, raw)`` sort key for references."""
    cleaned = " ".join(strip_control_and_bidi(text).split()).strip()
    folded_raw = transliterate_unicode(cleaned)
    if not cleaned:
        return ("", "", "")

    year = ""
    prefix = cleaned
    paren_match = _YEAR_IN_PARENS_RE.search(cleaned)
    if paren_match is not None:
        year = transliterate_unicode(paren_match.group(1))
        prefix = cleaned[: paren_match.start()].strip()
    else:
        bare_match = _BARE_YEAR_RE.search(cleaned)
        if bare_match is not None:
            year = transliterate_unicode(bare_match.group(1))
            prefix = cleaned[: bare_match.start()].strip()

    lead = prefix.lstrip(_LEADING_SORT_PUNCT)
    if "," in lead:
        surname = lead.split(",", 1)[0].strip(" .")
    else:
        surname = lead.strip(" .")
    folded_surname = transliterate_unicode(surname) if surname else folded_raw
    return (folded_surname, year, folded_raw)


def sort_and_merge_bibliography_rows(
    lean_entries: Sequence[ReferenceEntry],
    active_manual_entries: Sequence[ManualCitationEntry],
    *,
    omitted_ids: AbstractSet[str] = frozenset(),
    scrub_fn: Callable[[str], str] | None = None,
) -> list[tuple[TextRun, ...]]:
    """Merge active manual reference rows alphabetically into Lean bibliography rows."""
    scrubber: Callable[[str], str] = scrub_fn if scrub_fn is not None else (lambda s: s)
    lean_rows: list[tuple[str, tuple[TextRun, ...]]] = []
    for entry in lean_entries:
        if entry.source_id in omitted_ids:
            continue
        clean_text = strip_control_and_bidi(entry.text).strip()
        if clean_text:
            lean_rows.append((clean_text, entry.runs))

    manual_rows: list[tuple[str, tuple[TextRun, ...]]] = []
    for m_entry in active_manual_entries:
        if m_entry.source_id in omitted_ids:
            continue
        scrubbed = scrubber(strip_control_and_bidi(m_entry.reference_text)).strip()
        if scrubbed:
            manual_rows.append((scrubbed, (TextRun(scrubbed),)))

    if not manual_rows:
        return [runs for _txt, runs in lean_rows]

    manual_rows.sort(key=lambda item: manual_reference_sort_key(item[0]))
    merged: list[tuple[str, tuple[TextRun, ...]]] = list(lean_rows)
    for m_text, m_runs in manual_rows:
        m_key = manual_reference_sort_key(m_text)
        insert_at = len(merged)
        for idx, (existing_text, _existing_runs) in enumerate(merged):
            if m_key < manual_reference_sort_key(existing_text):
                insert_at = idx
                break
        merged.insert(insert_at, (m_text, m_runs))
    return [runs for _txt, runs in merged]
