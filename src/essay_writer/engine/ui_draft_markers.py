"""Citation formatting, boundary-aware marker reattachment, and lock verification for Draft edits."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Final

from camp_cite import SourceCard
from essay_writer.citations.camp_cite_adapter import (
    evidence_record_to_source_card,
    get_essay_style,
    marker_span_to_cluster,
    normalize_essay_style,
)
from essay_writer.citations.manual_citations import (
    PartitionedCitationPlan,
    plan_document_with_manual_partition,
    render_cluster_with_manual,
)
from essay_writer.citations.writer_markers import (
    MarkerSpan,
    parse_markers,
)
from essay_writer.domain.claim_audit import short_citation_for_record
from essay_writer.domain.ir import (
    CitationAnchor,
    EvidenceCatalog,
    EvidenceRecord,
    SentenceUnit,
)
from essay_writer.domain.manuscript_codec import (
    NARRATIVE_CITE_PREFIX_CHARS,
    extract_citation_anchors,
)

_CLOSING_QUOTE_OR_PAREN_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:\.{3}|…|[.!?。！？]+)[”’\"'」』）)\]】]+$"
)
_ELLIPSIS_END_RE: Final[re.Pattern[str]] = re.compile(r"(?:\.{3}|…)$")
_TERMINAL_PUNCT_RE: Final[re.Pattern[str]] = re.compile(r"([.!?。！？]+)$")

_OPEN_BRACKETS: Final[str] = "[［【"
_CLOSE_TO_OPEN: Final[dict[str, str]] = {"]": "[", "］": "［", "】": "【"}
_FORBIDDEN_PREV_CHARS: Final[str] = f"{NARRATIVE_CITE_PREFIX_CHARS}{_OPEN_BRACKETS}@"
_FORBIDDEN_NEXT_CHARS: Final[str] = "]］】@"

CanonicalCitationKey = tuple[str, str | None, str | None, str | None]


def _format_fallback_anchor(
    source_id: str,
    page: str | None,
    rec: EvidenceRecord | None,
    *,
    narrative: bool = False,
) -> str:
    short = short_citation_for_record(rec, source_id).strip() or source_id
    if narrative:
        return short
    if page:
        locator = f"pp. {page}" if any(ch in page for ch in ("-", "–", "—")) else f"p. {page}"
        return f"({short}, {locator})"
    return f"({short})"


def build_citation_formatter(
    referencing_style: str,
    evidence: EvidenceCatalog | None,
    spans_to_plan: Sequence[MarkerSpan],
    *,
    manual_citations: Mapping[str, Mapping[str, Mapping[str, str]]] | None = None,
) -> tuple[Any, Any, dict[str, EvidenceRecord]]:
    records_by_id: dict[str, EvidenceRecord] = {}
    cards: list[SourceCard] = []
    if evidence is not None:
        for rec in evidence.records:
            records_by_id[rec.source_id] = rec
            try:
                cards.append(evidence_record_to_source_card(rec))
            except (ValueError, TypeError):
                continue
    norm_style = normalize_essay_style(referencing_style or "harvard_ctr")
    plugin = get_essay_style(norm_style)
    clusters = []
    for idx, span in enumerate(spans_to_plan):
        try:
            clusters.append(
                marker_span_to_cluster(span, occurrence_id=f"d{idx}", position_index=idx)
            )
        except (ValueError, TypeError):
            continue
    try:
        plan: Any = plan_document_with_manual_partition(
            plugin,
            cards,
            clusters,
            style_id=norm_style,
            manual_citations=manual_citations,
        )
    except (ValueError, TypeError, KeyError):
        plan = None
    return plugin, plan, records_by_id


def render_span_text(
    span: MarkerSpan,
    *,
    pos_index: int,
    plugin: Any,
    plan: Any,
    records_by_id: Mapping[str, EvidenceRecord],
) -> str:
    if plan is not None:
        try:
            cluster = marker_span_to_cluster(
                span,
                occurrence_id=f"s{pos_index}",
                position_index=pos_index,
            )
            rendered = (
                render_cluster_with_manual(cluster, plan)
                if isinstance(plan, PartitionedCitationPlan)
                else plugin.render_cluster(cluster, plan)
            )
            text = str(getattr(rendered, "inline_text", "") or "").strip()
            if text:
                return text
        except (ValueError, TypeError, KeyError):
            pass
    parts: list[str] = []
    for item in span.items:
        rec = records_by_id.get(item.source_id)
        parts.append(
            _format_fallback_anchor(
                item.source_id,
                item.page or None,
                rec,
                narrative=(span.form == "narrative"),
            )
        )
    if span.form == "parenthetical" and len(parts) > 1:
        inner = "; ".join(p[1:-1] if p.startswith("(") and p.endswith(")") else p for p in parts)
        return f"({inner})"
    return " ".join(parts)


def _format_anchor_as_bracket(anchor: CitationAnchor) -> str:
    if anchor.primary_author and anchor.primary_year:
        base = f"{anchor.primary_author}, {anchor.primary_year}, cited in @{anchor.source_id}"
    else:
        base = f"@{anchor.source_id}"
    if anchor.page:
        sep = "pp." if any(ch in anchor.page for ch in ("-", "–", "—")) else "p."
        return f"[{base}, {sep} {anchor.page}]"
    return f"[{base}]"


def _insert_markers_with_punctuation(clean_prose: str, marker_block: str) -> str:
    """Attach ``marker_block`` cleanly relative to ellipses, quotes, CJK, and ASCII periods."""
    if _CLOSING_QUOTE_OR_PAREN_RE.search(clean_prose) is not None:
        return f"{clean_prose} {marker_block}"
    if _ELLIPSIS_END_RE.search(clean_prose) is not None:
        return f"{clean_prose} {marker_block}"
    match = _TERMINAL_PUNCT_RE.search(clean_prose)
    if match is not None:
        head = clean_prose[: match.start()].rstrip()
        tail = match.group(1)
        if head:
            return f"{head} {marker_block}{tail}"
        return f"{marker_block}{tail}"
    return f"{clean_prose} {marker_block}."


def _canonical_marker_key(
    source_id: str,
    page: str | None = None,
    primary_author: str | None = None,
    primary_year: str | None = None,
) -> CanonicalCitationKey:
    return (source_id, page or None, primary_author or None, primary_year or None)


def _advance_bracket_depths_clamped(depths: dict[str, int], segment: str) -> None:
    for ch in segment:
        if ch in depths:
            depths[ch] += 1
        elif (opener := _CLOSE_TO_OPEN.get(ch)) is not None:
            depths[opener] = max(0, depths[opener] - 1)


def _find_safe_narrative_match(text: str, label: str) -> int:
    """Return the first ``label`` index outside brackets with safe marker boundaries."""
    if not label:
        return -1
    text_len = len(text)
    label_len = len(label)
    depths: dict[str, int] = dict.fromkeys(_OPEN_BRACKETS, 0)
    scanned = 0
    start = 0
    while True:
        idx = text.find(label, start)
        if idx < 0:
            return -1
        _advance_bracket_depths_clamped(depths, text[scanned:idx])
        scanned = idx
        end = idx + label_len
        prev_ok = idx == 0 or (
            not text[idx - 1].isalnum() and text[idx - 1] not in _FORBIDDEN_PREV_CHARS
        )
        next_ok = end >= text_len or (
            not text[end].isalnum() and text[end] not in _FORBIDDEN_NEXT_CHARS
        )
        if prev_ok and next_ok and not any(depths.values()):
            return idx
        start = idx + 1


def reattach_locked_markers(
    prose: str,
    target: SentenceUnit,
    *,
    referencing_style: str = "harvard_ctr",
    evidence: EvidenceCatalog | None = None,
    all_manuscript_spans: Sequence[MarkerSpan] | None = None,
    manual_citations: Mapping[str, Mapping[str, Mapping[str, str]]] | None = None,
) -> str:
    """Re-attach ``target``'s locked citation marker(s) cleanly, preserving narrative spans."""
    clean_prose = " ".join(prose.split()).strip()
    scan = parse_markers(target.text)

    narrative_spans = [sp for sp in scan.spans if sp.form == "narrative"]
    placed_keys: set[CanonicalCitationKey] = set()
    seen_markers: set[str] = set()

    if narrative_spans:
        plan_spans = all_manuscript_spans if all_manuscript_spans is not None else narrative_spans
        plugin, plan, records_by_id = build_citation_formatter(
            referencing_style, evidence, plan_spans, manual_citations=manual_citations
        )
        for idx, span in enumerate(narrative_spans):
            span_keys = {
                _canonical_marker_key(a.source_id, a.page, a.primary_author, a.primary_year)
                for a in extract_citation_anchors(span.raw)
            }
            if span_keys and span_keys.issubset(placed_keys):
                continue
            rendered_label = render_span_text(
                span,
                pos_index=idx,
                plugin=plugin,
                plan=plan,
                records_by_id=records_by_id,
            )
            candidates = [rendered_label]
            for item in span.items:
                rec = records_by_id.get(item.source_id)
                short_lbl = short_citation_for_record(rec, item.source_id).strip()
                if short_lbl and short_lbl not in candidates:
                    candidates.append(short_lbl)
            for label in candidates:
                match_idx = _find_safe_narrative_match(clean_prose, label)
                if match_idx >= 0:
                    clean_prose = (
                        f"{clean_prose[:match_idx]}{span.raw}"
                        f"{clean_prose[match_idx + len(label) :]}"
                    )
                    placed_keys.update(span_keys)
                    seen_markers.add(span.raw.strip())
                    break

    markers: list[str] = []
    for span in scan.spans:
        span_anchors = extract_citation_anchors(span.raw)
        span_keys = {
            _canonical_marker_key(a.source_id, a.page, a.primary_author, a.primary_year)
            for a in span_anchors
        }
        if span_keys and span_keys.issubset(placed_keys):
            continue
        raw_marker = span.raw.strip()
        if not raw_marker:
            continue
        candidate = (
            f"[{raw_marker}]"
            if span.form == "narrative" and not raw_marker.startswith("[")
            else raw_marker
        )
        if candidate not in seen_markers:
            seen_markers.add(candidate)
            markers.append(candidate)
        placed_keys.update(span_keys)

    for anchor in target.locked_citations:
        a_key = _canonical_marker_key(
            anchor.source_id, anchor.page, anchor.primary_author, anchor.primary_year
        )
        if a_key in placed_keys:
            continue
        raw_m = anchor.raw_marker.strip()
        if raw_m.startswith("[") and raw_m.endswith("]"):
            candidate = raw_m
        else:
            candidate = _format_anchor_as_bracket(anchor)
        if candidate not in seen_markers:
            seen_markers.add(candidate)
            markers.append(candidate)
        placed_keys.add(a_key)

    if not markers:
        return clean_prose
    return _insert_markers_with_punctuation(clean_prose, " ".join(markers))


def _expected_marker_keys(target: SentenceUnit) -> set[CanonicalCitationKey]:
    keys = {
        _canonical_marker_key(item.source_id, item.page, item.primary_author, item.primary_year)
        for span in parse_markers(target.text).spans
        for item in span.items
    }
    for anchor in target.locked_citations:
        raw_m = anchor.raw_marker.strip()
        if raw_m:
            m_scan = parse_markers(raw_m)
            if m_scan.spans:
                for span in m_scan.spans:
                    for item in span.items:
                        keys.add(
                            _canonical_marker_key(
                                item.source_id,
                                item.page,
                                item.primary_author,
                                item.primary_year,
                            )
                        )
                continue
        keys.add(
            _canonical_marker_key(
                anchor.source_id,
                anchor.page,
                anchor.primary_author,
                anchor.primary_year,
            )
        )
    return keys


def _expected_anchor_keys(target: SentenceUnit) -> set[CanonicalCitationKey]:
    keys = {
        _canonical_marker_key(a.source_id, a.page, a.primary_author, a.primary_year)
        for a in extract_citation_anchors(target.text)
    }
    for anchor in target.locked_citations:
        raw_m = anchor.raw_marker.strip()
        candidate = (
            raw_m
            if (raw_m.startswith("[") and raw_m.endswith("]"))
            else _format_anchor_as_bracket(anchor)
        )
        parsed = extract_citation_anchors(candidate)
        if parsed:
            for a in parsed:
                keys.add(
                    _canonical_marker_key(a.source_id, a.page, a.primary_author, a.primary_year)
                )
        else:
            keys.add(
                _canonical_marker_key(
                    anchor.source_id,
                    anchor.page,
                    anchor.primary_author,
                    anchor.primary_year,
                )
            )
    return keys


def verify_reattached_citations(rebuilt_text: str, target: SentenceUnit) -> str | None:
    """Return an error message if ``rebuilt_text`` breaks or alters ``target``'s locked citations."""
    scan = parse_markers(rebuilt_text)
    if scan.broken:
        return "Citations could not be kept cleanly because of unmatched brackets or markers."
    expected_marker_keys = _expected_marker_keys(target)
    actual_marker_keys = {
        _canonical_marker_key(item.source_id, item.page, item.primary_author, item.primary_year)
        for span in scan.spans
        for item in span.items
    }
    if actual_marker_keys != expected_marker_keys:
        return "Citations are kept automatically and cannot be added, removed, or altered."
    expected_anchor_keys = _expected_anchor_keys(target)
    actual_anchor_keys = {
        _canonical_marker_key(a.source_id, a.page, a.primary_author, a.primary_year)
        for a in extract_citation_anchors(rebuilt_text)
    }
    if actual_anchor_keys != expected_anchor_keys:
        return "Citations are kept automatically and cannot be added, removed, or altered."
    return None


_PAGE_PREFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:(?:pp?\.|pages?)\s*|pp?\s+)", re.IGNORECASE
)
_PAGE_LIST_SPLIT_RE: Final[re.Pattern[str]] = re.compile(r"[,;]")
_PAGE_RANGE_SPLIT_RE: Final[re.Pattern[str]] = re.compile(r"[-–—\u2212]")


def resolve_citation_pdf_page(
    source_id: str,
    page: str | None,
    *,
    pdf_page_maps_by_id: Mapping[str, Mapping[str, int]],
    pdf_total_pages_by_id: Mapping[str, int],
    strip_forbidden_fn: Callable[[str], str],
) -> tuple[int | None, int | None]:
    if not source_id or not isinstance(page, str):
        return None, None
    page_map = pdf_page_maps_by_id.get(source_id)
    if not page_map:
        return None, None
    total_pages = pdf_total_pages_by_id.get(source_id)
    cleaned = " ".join(strip_forbidden_fn(page).split()).strip()
    if not cleaned:
        return None, None
    candidates: list[str] = [cleaned]
    stripped = _PAGE_PREFIX_RE.sub("", cleaned).strip()
    if stripped and stripped not in candidates:
        candidates.append(stripped)
    first_part = _PAGE_LIST_SPLIT_RE.split(stripped or cleaned, maxsplit=1)[0].strip()
    first_part = _PAGE_PREFIX_RE.sub("", first_part).strip()
    if first_part and first_part not in candidates:
        candidates.append(first_part)
    leading = _PAGE_RANGE_SPLIT_RE.split(first_part, maxsplit=1)[0].strip()
    if leading and leading not in candidates:
        candidates.append(leading)
    for token in candidates:
        found = page_map.get(token)
        if found is None:
            found = page_map.get(token.lower())
        if found is not None:
            return found, total_pages
    return None, None
