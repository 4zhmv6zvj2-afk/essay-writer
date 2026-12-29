"""Decoder turning APA 7th Lean 4 JSON plans into Core ``DocumentCitationPlan`` models."""

from __future__ import annotations

import re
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
    ReferenceEntry,
    RenderedCitation,
    SourceCard,
    SourceType,
    TextRun,
    Verdict,
)
from camp_cite.styles.apa7._author_text import format_initials
from camp_cite.styles.harvard_ctr._lean_decode import (
    LeanOnDemandCache,
    cluster_signature,
    decode_rendered_citation,
    decode_text_runs,
)
from camp_cite.styles.harvard_ctr._lean_locator import LeanKernelUnavailableError
from camp_cite.styles.harvard_ctr._lean_sections import clean_field_text, sanitize_clean_text
from camp_cite.styles.harvard_ctr._lean_wire import EncodedWireDocument

__all__ = [
    "apa_lean_diagnostics_to_missing_fields",
    "decode_apa_lean_plan",
    "extract_apa_year_and_suffix",
]

_APA_PAREN_DATE_RE: Final[re.Pattern[str]] = re.compile(
    r"\(((?:ca\.\s++)?(?:\d{4}(?:\u2013\d{4})?|n\.d\.|in press|forthcoming)(?:-([a-z])|([a-z]))?(?:,\s*+[^()]{1,40})?)\)"
)
_VALID_SEVERITIES: Final[frozenset[str]] = frozenset({"error", "warning", "info"})
_APA_DIAG_TO_FIELD: Final[dict[str, str]] = {
    "MISSING_TITLE": "title",
    "MISSING_JOURNAL_TITLE": "journal",
    "MISSING_CONTAINER_TITLE": "container_title",
    "MISSING_CASE_NAME": "title",
    "MISSING_LEGISLATION_TITLE": "title",
    "INVALID_ARXIV_ID": "arxiv_id",
    "INVALID_HANDLE": "handle",
    "EPHEMERAL_SOCIAL_NO_URL": "url",
    "UNSUPPORTED_SECTION": "apa_section",
    "INVALID_DATE": "year",
    "INVALID_ORIGINAL_DATE": "original_date",
    "INVALID_ACCESSED_DATE": "accessed_date",
    "EMPTY_CREATOR_NAME": "authors",
    "INVALID_LOCATOR": "pages",
    "INVALID_DOI": "doi",
    "INVALID_URL": "url",
    "EMPTY_RECORD_ID": "source_id",
}


def extract_apa_year_and_suffix(text: str) -> tuple[str, str]:
    """Extract the APA 7th bibliography date label and optional disambiguation letter."""
    match = _APA_PAREN_DATE_RE.search(text)
    if match is None:
        return ("", "")
    suffix = match.group(2) or match.group(3) or ""
    return (match.group(1), suffix)


def _merge_apa_diagnostics(
    raw_diags: object, pre_wire: Sequence[CheckIssue]
) -> tuple[CheckIssue, ...]:
    merged: list[CheckIssue] = list(pre_wire)
    seen = {(d.code, d.source_id, d.message) for d in merged}
    if not isinstance(raw_diags, Sequence) or isinstance(raw_diags, (str, bytes)):
        return tuple(merged)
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


def _apa_verdict(raw_verdict: object, diagnostics: Sequence[CheckIssue]) -> Verdict:
    verdict_str = str(raw_verdict or "ready").strip().lower()
    if verdict_str == "refused" or any(d.code == "UNSUPPORTED_SECTION" for d in diagnostics):
        return "refused"
    if verdict_str == "needs_input" or any(d.severity == "error" for d in diagnostics):
        return "needs_input"
    return "ready"


def _decode_apa_clusters(
    raw_clusters: object,
    encoded: EncodedWireDocument,
) -> tuple[
    dict[tuple[str, tuple[Any, ...]], RenderedCitation],
    dict[tuple[Any, ...], RenderedCitation],
    dict[tuple[str, str], RenderedCitation],
]:
    by_wire_id: dict[str, RenderedCitation] = {}
    if isinstance(raw_clusters, Sequence) and not isinstance(raw_clusters, (str, bytes)):
        for entry in raw_clusters:
            if isinstance(entry, Mapping) and isinstance(entry.get("id"), str):
                by_wire_id[entry["id"]] = decode_rendered_citation(entry)

    by_id: dict[tuple[str, tuple[Any, ...]], RenderedCitation] = {}
    by_sig: dict[tuple[Any, ...], RenderedCitation] = {}
    for wire_id, cluster in encoded.cluster_ids:
        rendered = by_wire_id.get(wire_id)
        if rendered is not None:
            sig = cluster_signature(cluster)
            by_id[(cluster.occurrence_id, sig)] = rendered
            by_sig[sig] = rendered

    probes: dict[tuple[str, str], RenderedCitation] = {}
    for probe_id, (sid, mode) in encoded.probe_cluster_map.items():
        rendered = by_wire_id.get(probe_id)
        if rendered is not None:
            probes[(sid, mode)] = rendered
            probe_cl = CitationCluster(
                occurrence_id="",
                form=mode,  # type: ignore[arg-type]
                items=(CitationItem(source_id=sid),),
            )
            by_sig.setdefault(cluster_signature(probe_cl), rendered)
    return by_id, by_sig, probes


def _decode_apa_bibliography(
    raw_bib: object,
    card_map: Mapping[str, SourceCard],
    record_id_map: Mapping[str, str],
) -> tuple[dict[str, ReferenceEntry], tuple[str, ...], dict[str, str]]:
    entries: dict[str, ReferenceEntry] = {}
    order: list[str] = []
    suffixes: dict[str, str] = {}
    if not isinstance(raw_bib, Sequence) or isinstance(raw_bib, (str, bytes)):
        return entries, (), suffixes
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
        year_display, suffix = extract_apa_year_and_suffix(text)
        if suffix:
            suffixes[sid] = suffix
        order.append(sid)
        entries[sid] = ReferenceEntry(
            source_id=sid,
            text=text,
            runs=runs,
            year_display=year_display,
        )
    return entries, tuple(order), suffixes


def _detect_apa_initial_disambiguation(
    card_map: Mapping[str, SourceCard],
    probes: Mapping[tuple[str, str], RenderedCitation],
) -> frozenset[str]:
    flagged: set[str] = set()
    for sid, card in card_map.items():
        if not card.authors:
            continue
        lead = card.authors[0]
        if lead.is_organisation or lead.is_mononym or lead.static_ordering:
            continue
        inits = sanitize_clean_text(format_initials(lead.given))
        fam = clean_field_text(lead.family)
        ndp = clean_field_text(lead.non_dropping_particle)
        surname = join_non_dropping_particle(ndp, fam) if (ndp and fam) else fam
        if not inits or not surname:
            continue
        p_rend = probes.get((sid, "parenthetical"))
        n_rend = probes.get((sid, "narrative"))
        if (p_rend is not None and p_rend.inline_text.startswith(f"({inits} {surname}")) or (
            n_rend is not None and n_rend.inline_text.startswith(f"{inits} {surname} ")
        ):
            flagged.add(sid)
    return frozenset(flagged)


def decode_apa_lean_plan(
    reply: Mapping[str, Any],
    encoded: EncodedWireDocument,
    card_map: Mapping[str, SourceCard],
    *,
    style_id: str = "apa7",
) -> DocumentCitationPlan:
    """Decode an APA 7th Lean ``DocumentPlan`` reply into a Core ``DocumentCitationPlan``."""
    if "error" in reply and "verdict" not in reply:
        err_code = str(reply.get("error", "WIRE_ERROR"))
        err_msg = str(reply.get("message", "Lean kernel rejected the wire request."))
        raise LeanKernelUnavailableError(
            f"camp-cite-cli rejected wire request ({err_code}): {err_msg}",
            code="wire_error",
        )
    diagnostics = _merge_apa_diagnostics(reply.get("diagnostics"), encoded.diagnostics)
    verdict = _apa_verdict(reply.get("verdict"), diagnostics)
    by_id, by_sig, probes = _decode_apa_clusters(reply.get("renderedClusters"), encoded)
    bib_entries, bib_order, year_suffixes = _decode_apa_bibliography(
        reply.get("bibliography"), card_map, encoded.record_id_map
    )
    probe_ids = frozenset(encoded.probe_cluster_map)
    base_clusters = tuple(
        cl
        for cl in encoded.document.get("clusters", ())
        if isinstance(cl, Mapping) and cl.get("id") not in probe_ids
    )
    return DocumentCitationPlan(
        style_id=style_id,
        cards=card_map,
        bibliography_order=bib_order,
        year_suffixes=year_suffixes,
        author_initial_disambiguation=_detect_apa_initial_disambiguation(card_map, probes),
        extra={
            "lean_backend": "lean",
            "lean_verdict": verdict,
            "lean_diagnostics": diagnostics,
            "lean_sections_by_id": MappingProxyType(dict(encoded.sections_by_id)),
            "_lean_bib_entries": MappingProxyType(bib_entries),
            "_lean_clusters_by_id": MappingProxyType(by_id),
            "_lean_clusters_by_sig": MappingProxyType(by_sig),
            "_lean_ondemand_cache": LeanOnDemandCache(),
            "_lean_base_clusters": base_clusters,
            "_lean_wire_doc": encoded.document,
            "_lean_secondary_counter": encoded.secondary_counter,
        },
    )


_UNPUBLISHED_DATE_STATUSES: Final[frozenset[str]] = frozenset(
    {"in_press", "forthcoming", "advance_online"}
)


def _append_apa_missing_field_fallbacks(
    card: SourceCard,
    stype: SourceType,
    missing: list[str],
    notes: list[str],
    *,
    ignore_explicit_no_date: bool,
) -> None:
    label = clean_field_text(card.source_id)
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
            f"{label}: Missing publication year — confirm the date or verify that 'n.d.' is intended."
        )
    is_unpublished = (
        card.published_date is not None and card.published_date.status in _UNPUBLISHED_DATE_STATUSES
    )
    if (
        stype == SourceType.JOURNAL_ARTICLE
        and "volume" not in missing
        and not card.volume.strip()
        and not card.doi.strip()
        and not is_unpublished
    ):
        missing.append("volume")
        notes.append(f"{label}: Missing volume/pages or DOI — check the published article details.")


def apa_lean_diagnostics_to_missing_fields(
    card: SourceCard,
    diagnostics: Sequence[CheckIssue],
    *,
    was_bare_offline: bool = False,
    ignore_explicit_no_date: bool = False,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Map APA 7th Lean kernel diagnostics into ``(missing_fields, checklist_notes)``."""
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
        field_name = _APA_DIAG_TO_FIELD.get(diag.code, "")
        if field_name == "container_title" and stype == SourceType.BOOK_CHAPTER:
            field_name = "book_title"
        elif field_name == "title" and stype in {SourceType.CASE_LAW, SourceType.LEGISLATION}:
            field_name = "legal_citation" if card.title.strip() else "title"
        if field_name and field_name not in missing:
            missing.append(field_name)
        notes.append(f"{label}: {diag.message}")

    _append_apa_missing_field_fallbacks(
        card, stype, missing, notes, ignore_explicit_no_date=ignore_explicit_no_date
    )
    return tuple(missing), tuple(notes)
