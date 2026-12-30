"""Decoder and O(1) cache helpers turning Lean CTR 13th JSON plans into Core models."""

from __future__ import annotations

import re
import threading
from collections.abc import Mapping, Sequence
from types import MappingProxyType
from typing import Any, Final

from camp_cite._coerce_ctr import join_non_dropping_particle
from camp_cite.coerce import normalize_source_type
from camp_cite.model import (
    CheckIssue,
    CitationCluster,
    CitationItem,
    DocumentCitationPlan,
    IssueSeverity,
    Locator,
    ReferenceEntry,
    RenderedCitation,
    SecondaryRef,
    SourceCard,
    SourceType,
    TextRun,
    Verdict,
)
from camp_cite.styles._style_common import validate_citation_form
from camp_cite.styles.harvard_ctr._author_text import given_initials
from camp_cite.styles.harvard_ctr._lean_locator import LeanKernelUnavailableError
from camp_cite.styles.harvard_ctr._lean_sections import clean_field_text, sanitize_clean_text
from camp_cite.styles.harvard_ctr._lean_wire import EncodedWireDocument

__all__ = [
    "LeanOnDemandCache",
    "cluster_signature",
    "decode_lean_plan",
    "decode_rendered_citation",
    "decode_text_runs",
    "lean_diagnostics_to_missing_fields",
    "lookup_lean_cluster",
    "plan_lean_subset",
    "render_lean_bibliography",
]


class LeanOnDemandCache:
    """Thread-safe per-plan memoization cache and call counter for on-demand cluster renders."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._clusters: dict[tuple[Any, ...], RenderedCitation] = {}
        self._call_count = 0

    def get(self, sig: tuple[Any, ...]) -> RenderedCitation | None:
        with self._lock:
            return self._clusters.get(sig)

    def try_reserve_call(self, limit: int) -> bool:
        with self._lock:
            if self._call_count >= limit:
                return False
            self._call_count += 1
            return True

    def put(self, sig: tuple[Any, ...], rendered: RenderedCitation) -> None:
        with self._lock:
            self._clusters[sig] = rendered


_LEAN_PAREN_DATE_RE: Final[re.Pattern[str]] = re.compile(
    r"\(((?:\d{4}(?:\u2013\d{4})?|no date|in press|forthcoming)(?:\s*+([a-z]))?)\)"
)
_VALID_SEVERITIES: Final[frozenset[str]] = frozenset({"error", "warning", "info"})


def decode_text_runs(raw_runs: object) -> tuple[TextRun, ...]:
    """Decode Lean ``StyledText`` JSON run dicts into Core ``TextRun`` tuples."""
    if not isinstance(raw_runs, Sequence) or isinstance(raw_runs, (str, bytes)):
        return ()
    out: list[TextRun] = []
    for item in raw_runs:
        if not isinstance(item, Mapping):
            continue
        text = item.get("text")
        if not isinstance(text, str) or not text:
            continue
        style = str(item.get("style", "plain"))
        out.append(
            TextRun(
                text=text,
                italic=(style == "italic"),
                bold=(style == "bold"),
                superscript=(style == "superscript"),
                small_caps=(style == "small_caps"),
            )
        )
    return tuple(out)


def decode_rendered_citation(raw_cluster: Mapping[str, Any]) -> RenderedCitation:
    """Decode one Lean rendered cluster JSON object into ``RenderedCitation``."""
    runs = decode_text_runs(raw_cluster.get("runs"))
    if not runs:
        plain = raw_cluster.get("plain")
        if isinstance(plain, str) and plain:
            runs = (TextRun(plain),)
    return RenderedCitation(
        inline_runs=runs,
        note_runs=(),
        placement="inline",
        replaces_sentence_author=False,
    )


def _locator_sig(loc: Locator | None) -> tuple[str, str, str, str] | None:
    if loc is None:
        return None
    return (loc.kind, loc.value.strip(), (loc.end_value or "").strip(), loc.raw.strip())


def _secondary_sig(
    sec: SecondaryRef | None,
) -> tuple[str, str, str, tuple[str, str, str, str] | None] | None:
    if sec is None:
        return None
    return (sec.author.strip(), sec.year.strip(), sec.title.strip(), _locator_sig(sec.locator))


def cluster_signature(cluster: CitationCluster) -> tuple[Any, ...]:
    """Return a canonical hashable structural key for O(1) cluster cache lookup."""
    form = validate_citation_form(cluster.form)
    item_sigs = tuple(
        (
            item.source_id,
            item.prefix.strip(),
            item.suffix.strip(),
            _locator_sig(item.locator),
            _secondary_sig(item.secondary_of),
        )
        for item in cluster.items
    )
    return (form, bool(cluster.suppress_author), bool(cluster.suppress_date), item_sigs)


def _extract_year_and_suffix(text: str) -> tuple[str, str]:
    match = _LEAN_PAREN_DATE_RE.search(text)
    if match is None:
        return ("", "")
    return (match.group(1), match.group(2) or "")


def _detect_initial_disambiguation(
    card_map: Mapping[str, SourceCard],
    probe_rendered: Mapping[tuple[str, str], RenderedCitation],
) -> frozenset[str]:
    flagged: set[str] = set()
    for sid, card in card_map.items():
        if not card.authors:
            continue
        lead = card.authors[0]
        if lead.is_organisation or lead.is_mononym or lead.static_ordering:
            continue
        inits = sanitize_clean_text(given_initials(lead.given))
        if not inits:
            continue
        raw_fam = clean_field_text(lead.family)
        ndp = clean_field_text(lead.non_dropping_particle)
        surname = join_non_dropping_particle(ndp, raw_fam) if (ndp and raw_fam) else raw_fam
        if not surname:
            continue
        p_rend = probe_rendered.get((sid, "parenthetical"))
        if p_rend is not None and p_rend.inline_text.startswith(f"({inits} {surname}"):
            flagged.add(sid)
            continue
        n_rend = probe_rendered.get((sid, "narrative"))
        if n_rend is not None and n_rend.inline_text.startswith(f"{inits} {surname} "):
            flagged.add(sid)
    return frozenset(flagged)


def _decode_diagnostics(
    raw_diags: object,
    pre_wire: Sequence[CheckIssue],
) -> tuple[CheckIssue, ...]:
    merged: list[CheckIssue] = list(pre_wire)
    seen: set[tuple[str, str, str]] = {(d.code, d.source_id, d.message) for d in merged}
    if isinstance(raw_diags, Sequence) and not isinstance(raw_diags, (str, bytes)):
        for item in raw_diags:
            if not isinstance(item, Mapping):
                continue
            code = clean_field_text(str(item.get("code", ""))) or "LEAN_DIAGNOSTIC"
            raw_sev = str(item.get("severity", "warning")).strip().lower()
            sev: IssueSeverity = raw_sev if raw_sev in _VALID_SEVERITIES else "warning"  # type: ignore[assignment]
            msg = clean_field_text(str(item.get("message", ""))) or code
            rec_id = item.get("recordId")
            sid = clean_field_text(rec_id) if isinstance(rec_id, str) else ""
            key = (code, sid, msg)
            if key not in seen:
                seen.add(key)
                merged.append(CheckIssue(code=code, severity=sev, message=msg, source_id=sid))
    return tuple(merged)


def _compute_merged_verdict(raw_verdict: object, diagnostics: Sequence[CheckIssue]) -> Verdict:
    verdict_str = str(raw_verdict or "ready").strip().lower()
    if verdict_str == "refused" or any(d.code == "UNSUPPORTED_SECTION" for d in diagnostics):
        return "refused"
    if verdict_str == "needs_input" or any(d.severity == "error" for d in diagnostics):
        return "needs_input"
    return "ready"


def _decode_rendered_clusters(
    raw_clusters: object,
    encoded: EncodedWireDocument,
) -> tuple[
    dict[tuple[str, tuple[Any, ...]], RenderedCitation],
    dict[tuple[Any, ...], RenderedCitation],
    dict[tuple[str, str], RenderedCitation],
]:
    rendered_by_wire_id: dict[str, RenderedCitation] = {}
    if isinstance(raw_clusters, Sequence) and not isinstance(raw_clusters, (str, bytes)):
        for item in raw_clusters:
            if isinstance(item, Mapping) and isinstance(item.get("id"), str):
                rendered_by_wire_id[item["id"]] = decode_rendered_citation(item)

    clusters_by_id: dict[tuple[str, tuple[Any, ...]], RenderedCitation] = {}
    clusters_by_sig: dict[tuple[Any, ...], RenderedCitation] = {}
    for wire_id, cluster in encoded.cluster_ids:
        rendered = rendered_by_wire_id.get(wire_id)
        if rendered is not None:
            sig = cluster_signature(cluster)
            clusters_by_id[(cluster.occurrence_id, sig)] = rendered
            clusters_by_sig[sig] = rendered

    probe_rendered: dict[tuple[str, str], RenderedCitation] = {}
    for probe_id, (sid, mode) in encoded.probe_cluster_map.items():
        rendered = rendered_by_wire_id.get(probe_id)
        if rendered is not None:
            probe_rendered[(sid, mode)] = rendered
            probe_cluster = CitationCluster(
                occurrence_id="",
                form=mode,  # type: ignore[arg-type]
                items=(CitationItem(source_id=sid),),
            )
            clusters_by_sig.setdefault(cluster_signature(probe_cluster), rendered)
    return clusters_by_id, clusters_by_sig, probe_rendered


def _decode_bibliography(
    raw_bib: object,
    card_map: Mapping[str, SourceCard],
    record_id_map: Mapping[str, str],
) -> tuple[dict[str, ReferenceEntry], tuple[str, ...], dict[str, str]]:
    bib_entries: dict[str, ReferenceEntry] = {}
    bib_order: list[str] = []
    year_suffixes: dict[str, str] = {}
    if not isinstance(raw_bib, Sequence) or isinstance(raw_bib, (str, bytes)):
        return bib_entries, (), year_suffixes
    for item in raw_bib:
        if not isinstance(item, Mapping):
            continue
        wire_sid = item.get("recordId")
        if not isinstance(wire_sid, str):
            continue
        sid = record_id_map.get(wire_sid, wire_sid)
        if sid not in card_map:
            continue
        runs = decode_text_runs(item.get("runs"))
        plain = item.get("plain")
        text = plain if isinstance(plain, str) else "".join(r.text for r in runs)
        if not runs and text:
            runs = (TextRun(text),)
        year_display, suffix = _extract_year_and_suffix(text)
        if suffix:
            year_suffixes[sid] = suffix
        bib_order.append(sid)
        bib_entries[sid] = ReferenceEntry(
            source_id=sid,
            text=text,
            runs=runs,
            year_display=year_display,
        )
    return bib_entries, tuple(bib_order), year_suffixes


def decode_lean_plan(
    reply: Mapping[str, Any],
    encoded: EncodedWireDocument,
    card_map: Mapping[str, SourceCard],
    *,
    style_id: str = "harvard_ctr",
) -> DocumentCitationPlan:
    """Decode a Lean ``DocumentPlan`` JSON reply into a Core ``DocumentCitationPlan``."""
    if "error" in reply and "verdict" not in reply:
        err_code = str(reply.get("error", "WIRE_ERROR"))
        err_msg = str(reply.get("message", "Lean kernel rejected the wire request."))
        raise LeanKernelUnavailableError(
            f"camp-cite-cli rejected wire request ({err_code}): {err_msg}",
            code="wire_error",
        )

    diagnostics = _decode_diagnostics(reply.get("diagnostics"), encoded.diagnostics)
    verdict = _compute_merged_verdict(reply.get("verdict"), diagnostics)
    clusters_by_id, clusters_by_sig, probe_rendered = _decode_rendered_clusters(
        reply.get("renderedClusters"), encoded
    )
    bib_entries, bib_order, year_suffixes = _decode_bibliography(
        reply.get("bibliography"), card_map, encoded.record_id_map
    )
    probe_ids = frozenset(encoded.probe_cluster_map)
    base_clusters = tuple(
        cl
        for cl in encoded.document.get("clusters", ())
        if isinstance(cl, Mapping) and cl.get("id") not in probe_ids
    )
    initial_ids = _detect_initial_disambiguation(card_map, probe_rendered)
    return DocumentCitationPlan(
        style_id=style_id,
        cards=card_map,
        bibliography_order=bib_order,
        year_suffixes=year_suffixes,
        author_initial_disambiguation=initial_ids,
        extra={
            "lean_backend": "lean",
            "lean_verdict": verdict,
            "lean_diagnostics": diagnostics,
            "lean_sections_by_id": MappingProxyType(dict(encoded.sections_by_id)),
            "_lean_bib_entries": MappingProxyType(bib_entries),
            "_lean_clusters_by_id": MappingProxyType(clusters_by_id),
            "_lean_clusters_by_sig": MappingProxyType(clusters_by_sig),
            "_lean_ondemand_cache": LeanOnDemandCache(),
            "_lean_base_clusters": base_clusters,
            "_lean_wire_doc": encoded.document,
            "_lean_secondary_counter": encoded.secondary_counter,
        },
    )


def lookup_lean_cluster(
    cluster: CitationCluster,
    plan: DocumentCitationPlan,
) -> RenderedCitation | None:
    """Return a cached Lean ``RenderedCitation`` in O(1) time, or ``None`` if unseen."""
    sig = cluster_signature(cluster)
    by_id = plan.extra.get("_lean_clusters_by_id")
    if isinstance(by_id, Mapping):
        hit = by_id.get((cluster.occurrence_id, sig))
        if isinstance(hit, RenderedCitation):
            return hit
    by_sig = plan.extra.get("_lean_clusters_by_sig")
    if isinstance(by_sig, Mapping):
        hit = by_sig.get(sig)
        if isinstance(hit, RenderedCitation):
            return hit
    ondemand = plan.extra.get("_lean_ondemand_cache")
    if isinstance(ondemand, LeanOnDemandCache):
        return ondemand.get(sig)
    return None


def render_lean_bibliography(plan: DocumentCitationPlan) -> tuple[ReferenceEntry, ...]:
    """Return cached Lean bibliography entries in ``plan.bibliography_order`` with zero subprocesses."""
    bib_map = plan.extra.get("_lean_bib_entries")
    if not isinstance(bib_map, Mapping):
        return ()
    return tuple(
        bib_map[sid]
        for sid in plan.bibliography_order
        if isinstance(bib_map.get(sid), ReferenceEntry)
    )


def plan_lean_subset(
    plan: DocumentCitationPlan,
    source_ids: Sequence[str],
) -> DocumentCitationPlan:
    """Build a zero-subprocess Lean bibliography subset preserving disambiguation suffixes."""
    chosen: list[str] = []
    seen: set[str] = set()
    for sid in source_ids:
        if not sid or sid in seen:
            continue
        if sid not in plan.cards:
            raise ValueError(f"{clean_field_text(sid)} is not in the list.")
        seen.add(sid)
        chosen.append(sid)

    order_rank = {sid: idx for idx, sid in enumerate(plan.bibliography_order)}
    ordered = tuple(
        sorted(
            chosen,
            key=lambda sid: (0, order_rank[sid]) if sid in order_rank else (1, chosen.index(sid)),
        )
    )
    return DocumentCitationPlan(
        style_id=plan.style_id,
        cards=plan.cards,
        bibliography_order=ordered,
        year_suffixes=plan.year_suffixes,
        author_initial_disambiguation=plan.author_initial_disambiguation,
        extra=plan.extra,
    )


_DIAG_CODE_TO_FIELD: Final[dict[str, str]] = {
    "MISSING_TITLE": "title",
    "MISSING_PROMPT": "title",
    "MISSING_JOURNAL_TITLE": "journal",
    "MISSING_CONTAINER_TITLE": "container_title",
    "MISSING_SOURCE_TITLE": "container_title",
    "MISSING_LAW_REPORT": "container_title",
    "MISSING_ACCESSED_DATE": "accessed_date",
    "MISSING_ONLINE_LOCATION": "url",
    "MISSING_STREAMING_SERVICE": "url",
    "MISSING_INSTITUTION": "institution",
    "MISSING_PUBLISHER": "publisher",
    "MISSING_CREATOR": "authors",
    "PARTIAL_AUTHOR_LIST_ET_AL": "authors",
    "MISSING_IDENTIFIER": "identifier",
    "MISSING_NEUTRAL_CITATION": "legal_citation",
    "MISSING_TRANSLATOR": "translators",
    "INVALID_DATE": "year",
    "UNSUPPORTED_SECTION": "ctr_section",
}


def lean_diagnostics_to_missing_fields(
    card: SourceCard,
    diagnostics: Sequence[CheckIssue],
    *,
    was_bare_offline: bool = False,
    ignore_explicit_no_date: bool = False,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Convert Lean kernel diagnostics for one card into ``(missing_fields, checklist_notes)``."""
    missing: list[str] = []
    notes: list[str] = []
    label = clean_field_text(card.source_id)
    stype = normalize_source_type(card.source_type)

    if card.retracted:
        retraction_doi = clean_field_text(card.retraction_doi or "")
        notice = f" (notice DOI: {retraction_doi})" if retraction_doi else ""
        notes.append(
            f"{label}: This work is flagged as retracted{notice} — verify whether it should be cited."
        )
    if was_bare_offline:
        notes.append(
            f"{label}: Generated offline from an identifier/title only — supply full bibliographic details or enable online lookup."
        )

    for diag in diagnostics:
        field_name = _DIAG_CODE_TO_FIELD.get(diag.code, "")
        if field_name == "container_title" and stype == SourceType.BOOK_CHAPTER:
            field_name = "book_title"
        elif field_name == "identifier" and stype in {SourceType.LEGISLATION, SourceType.CASE_LAW}:
            field_name = "legal_citation"
        if field_name and field_name not in missing:
            missing.append(field_name)
        notes.append(f"{label}: {diag.message}")

    if (
        "year" not in missing
        and stype not in {SourceType.LEGISLATION, SourceType.CASE_LAW}
        and (
            card.published_date is None
            or (card.published_date.status == "no_date" and not ignore_explicit_no_date)
        )
    ):
        missing.append("year")
        notes.append(
            f"{label}: Missing publication year — confirm the date or verify that 'no date' is intended."
        )

    if (
        "publisher" not in missing
        and stype in {SourceType.BOOK, SourceType.BOOK_CHAPTER}
        and not card.publisher.strip()
    ):
        missing.append("publisher")
        notes.append(f"{label}: Missing publisher name.")

    return tuple(missing), tuple(notes)
