"""Decoder turning UNSW Harvard Lean 4 JSON plans into Core ``DocumentCitationPlan`` models."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from types import MappingProxyType
from typing import Any, Final

from camp_cite._coerce_ctr import join_non_dropping_particle
from camp_cite.coerce import normalize_jurisdiction, normalize_source_type
from camp_cite.model import (
    CheckIssue,
    DocumentCitationPlan,
    ReferenceEntry,
    RenderedCitation,
    SourceCard,
    SourceType,
    TextRun,
)
from camp_cite.names import fold_sort_text, normalize_surname_case
from camp_cite.styles._author_common import extract_initial_tokens
from camp_cite.styles.harvard_au._lean_sections import (
    harvard_au_lean_primary_creators,
    is_harvard_au_title_led_av,
)
from camp_cite.styles.harvard_ctr._lean_decode import (
    LeanOnDemandCache,
    _compute_merged_verdict,
    _decode_diagnostics,
    _decode_rendered_clusters,
    decode_text_runs,
)
from camp_cite.styles.harvard_ctr._lean_locator import LeanKernelUnavailableError
from camp_cite.styles.harvard_ctr._lean_sections import clean_field_text, sanitize_clean_text
from camp_cite.styles.harvard_ctr._lean_wire import EncodedWireDocument

__all__ = [
    "decode_harvard_au_lean_plan",
    "extract_harvard_au_year_and_suffix",
    "harvard_au_lean_diagnostics_to_missing_fields",
]

_UNSW_REF_YEAR_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:^|[\s,(\[:])((?:ca\.\s++)?(?:(?:\d{4}(?:-\d{4})?|n\.d\.)([a-z])?|(?:in press|forthcoming)(?:\s++([a-z]))?))(?=[,).\]/:]|$)"
)
_UNSW_TRAILING_COURT_YEAR_RE: Final[re.Pattern[str]] = re.compile(r"\([^()]{1,60}\s++(\d{4})\)\.?$")
_UNPUBLISHED_DATE_STATUSES: Final[frozenset[str]] = frozenset(
    {"in_press", "forthcoming", "advance_online"}
)
_AU_STATE_CODES: Final[frozenset[str]] = frozenset(
    {
        "nsw",
        "new south wales",
        "vic",
        "victoria",
        "qld",
        "queensland",
        "wa",
        "western australia",
        "sa",
        "south australia",
        "tas",
        "tasmania",
        "act",
        "australian capital territory",
        "nt",
        "northern territory",
    }
)
_HARVARD_AU_DIAG_TO_FIELD: Final[dict[str, str]] = {
    "MISSING_TITLE": "title",
    "MISSING_JOURNAL_TITLE": "journal",
    "MISSING_CONTAINER_TITLE": "container_title",
    "MISSING_CASE_NAME": "title",
    "MISSING_LEGISLATION_TITLE": "title",
    "MISSING_PUBLISHER_PLACE": "publisher_place",
    "MISSING_PUBLISHER": "publisher",
    "MISSING_ACCESSED_DATE": "accessed_date",
    "MISSING_INSTITUTION": "institution",
    "MISSING_CREATOR": "authors",
    "INVALID_ARXIV_ID": "arxiv_id",
    "INVALID_HANDLE": "handle",
    "UNSUPPORTED_SECTION": "harvard_au_section",
    "INVALID_DATE": "year",
    "INVALID_ACCESSED_DATE": "accessed_date",
    "INVALID_CONFERENCE_DATE": "conference_date",
    "EMPTY_CREATOR_NAME": "authors",
    "INVALID_LOCATOR": "pages",
    "INVALID_DOI": "doi",
    "INVALID_URL": "url",
    "EMPTY_RECORD_ID": "source_id",
}


def extract_harvard_au_year_and_suffix(text: str) -> tuple[str, str]:
    """Extract the UNSW Harvard bibliography date label and optional disambiguation suffix."""
    head = text.split("'", 1)[0]
    if " v " in head or " v. " in head:
        if (trail := _UNSW_TRAILING_COURT_YEAR_RE.search(text.strip())) is not None:
            return (trail.group(1), "")
    match = _UNSW_REF_YEAR_RE.search(head) or _UNSW_REF_YEAR_RE.search(text)
    if match is None:
        return ("", "")
    suffix = match.group(2) or match.group(3) or ""
    return (match.group(1), suffix)


def _decode_bibliography(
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
        year_display, suffix = extract_harvard_au_year_and_suffix(text)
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


def _detect_initial_disambiguation(
    card_map: Mapping[str, SourceCard],
    probes: Mapping[tuple[str, str], RenderedCitation],
) -> frozenset[str]:
    flagged: set[str] = set()
    for sid, card in card_map.items():
        creators, _role = harvard_au_lean_primary_creators(card)
        if not creators:
            continue
        lead = creators[0]
        if lead.is_organisation or lead.is_mononym or lead.static_ordering:
            continue
        inits = sanitize_clean_text(
            " ".join(extract_initial_tokens(lead.given, dotted=False, expand_stacked=True))
        )
        fam = normalize_surname_case(clean_field_text(lead.family))
        ndp = clean_field_text(lead.non_dropping_particle)
        surname = join_non_dropping_particle(ndp, fam) if (ndp and fam) else fam
        if not inits or not surname:
            continue
        folded_p = fold_sort_text(f"({surname}, {inits} ")
        folded_n = fold_sort_text(f"{inits} {surname} ")
        p_rend = probes.get((sid, "parenthetical"))
        n_rend = probes.get((sid, "narrative"))
        if (p_rend is not None and fold_sort_text(p_rend.inline_text).startswith(folded_p)) or (
            n_rend is not None and fold_sort_text(n_rend.inline_text).startswith(folded_n)
        ):
            flagged.add(sid)
    return frozenset(flagged)


def decode_harvard_au_lean_plan(
    reply: Mapping[str, Any],
    encoded: EncodedWireDocument,
    card_map: Mapping[str, SourceCard],
    *,
    style_id: str = "harvard_au",
    group_first_mention: Mapping[str, str] | None = None,
) -> DocumentCitationPlan:
    """Decode a ``harvard_au`` Lean ``DocumentPlan`` reply into a ``DocumentCitationPlan``."""
    if "error" in reply and "verdict" not in reply:
        err_code = str(reply.get("error", "WIRE_ERROR"))
        err_msg = str(reply.get("message", "Lean kernel rejected the wire request."))
        raise LeanKernelUnavailableError(
            f"camp-cite-cli rejected wire request ({err_code}): {err_msg}",
            code="wire_error",
        )
    diagnostics = _decode_diagnostics(reply.get("diagnostics"), encoded.diagnostics)
    verdict = _compute_merged_verdict(reply.get("verdict"), diagnostics)
    by_id, by_sig, probes = _decode_rendered_clusters(reply.get("renderedClusters"), encoded)
    bib_entries, bib_order, year_suffixes = _decode_bibliography(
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
        author_initial_disambiguation=_detect_initial_disambiguation(card_map, probes),
        group_first_mention=dict(group_first_mention) if group_first_mention else {},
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


def _is_au_legislation(card: SourceCard) -> bool:
    jur = clean_field_text(card.jurisdiction).strip("()").strip()
    if not jur:
        return False
    low = jur.casefold()
    if low in _AU_STATE_CODES:
        return True
    norm = normalize_jurisdiction(jur)
    return norm == "AU" or norm.casefold() in _AU_STATE_CODES


def _has_any_creator(card: SourceCard, stype: SourceType) -> bool:
    if card.authors or card.editors:
        return True
    if stype == SourceType.AUDIOVISUAL and (card.other_contributors or card.handle.strip()):
        return True
    return stype == SourceType.SOCIAL_MEDIA and bool(card.handle.strip())


def _append_unsw_fallbacks(
    card: SourceCard,
    stype: SourceType,
    missing: list[str],
    notes: list[str],
    *,
    ignore_explicit_no_date: bool,
) -> None:
    label = clean_field_text(card.source_id)
    is_legal = stype in {SourceType.LEGISLATION, SourceType.CASE_LAW}
    if (
        not is_legal
        and not is_harvard_au_title_led_av(card)
        and not _has_any_creator(card, stype)
        and "authors" not in missing
    ):
        missing.append("authors")
        notes.append(
            f"{label}: Missing author or organisation name — add the author(s) before submitting."
        )
    has_conf_year = (
        stype == SourceType.CONFERENCE_PAPER
        and card.conference_date is not None
        and card.conference_date.year is not None
    )
    if (
        "year" not in missing
        and not is_legal
        and not has_conf_year
        and (
            card.published_date is None
            or (card.published_date.status == "no_date" and not ignore_explicit_no_date)
        )
    ):
        missing.append("year")
        notes.append(
            f"{label}: Missing publication year — confirm the date or verify that 'n.d.' is intended."
        )
    _append_unsw_type_fallbacks(card, stype, missing, notes)


def _append_unsw_type_fallbacks(
    card: SourceCard,
    stype: SourceType,
    missing: list[str],
    notes: list[str],
) -> None:
    label = clean_field_text(card.source_id)
    is_unpublished = (
        card.published_date is not None and card.published_date.status in _UNPUBLISHED_DATE_STATUSES
    )
    checks = _missing_core_type_checks(
        card, stype, label, is_unpublished=is_unpublished
    ) + _missing_extended_type_checks(card, stype, label)
    for condition, field_name, note in checks:
        if condition and field_name not in missing:
            missing.append(field_name)
            notes.append(note)


def _missing_core_type_checks(
    card: SourceCard,
    stype: SourceType,
    label: str,
    *,
    is_unpublished: bool,
) -> tuple[tuple[bool, str, str], ...]:
    is_book_or_ch = stype in {SourceType.BOOK, SourceType.BOOK_CHAPTER}
    return (
        (
            stype == SourceType.JOURNAL_ARTICLE
            and not card.volume.strip()
            and not card.doi.strip()
            and not is_unpublished,
            "volume",
            f"{label}: Missing volume/pages or DOI — check the published article details.",
        ),
        (
            stype == SourceType.BOOK_CHAPTER and not card.editors,
            "editors",
            f"{label}: Missing book editor(s) for this chapter.",
        ),
        (
            stype == SourceType.BOOK_CHAPTER and not card.pages.strip(),
            "pages",
            f"{label}: Missing chapter page range.",
        ),
        (
            is_book_or_ch and not card.publisher_place.strip(),
            "publisher_place",
            f"{label}: Missing city/place of publication (required in Harvard (Australian / UNSW)).",
        ),
        (
            is_book_or_ch and not card.publisher.strip(),
            "publisher",
            f"{label}: Missing publisher name.",
        ),
    )


def _missing_extended_type_checks(
    card: SourceCard,
    stype: SourceType,
    label: str,
) -> tuple[tuple[bool, str, str], ...]:
    is_legal = stype in {SourceType.LEGISLATION, SourceType.CASE_LAW}
    is_au_statute = stype == SourceType.LEGISLATION and _is_au_legislation(card)
    return (
        (
            stype == SourceType.SOCIAL_MEDIA and not card.url.strip() and not card.doi.strip(),
            "url",
            f"{label}: Missing URL for social media post.",
        ),
        (
            stype == SourceType.THESIS
            and not card.institution.strip()
            and not card.publisher.strip(),
            "institution",
            f"{label}: Missing awarding university/institution.",
        ),
        (
            is_legal and not card.legal_citation.strip() and not is_au_statute,
            "legal_citation",
            f"{label}: Missing official statutory, neutral, reporter, or docket citation ('legal_citation') — verify against the primary legal source.",
        ),
        (
            bool(card.url.strip()) and not card.doi.strip() and card.accessed_date is None,
            "accessed_date",
            f"{label}: Missing accessed date for online source (Harvard (Australian / UNSW) includes ', accessed Day Month Year, <URL>.').",
        ),
    )


def harvard_au_lean_diagnostics_to_missing_fields(
    card: SourceCard,
    diagnostics: Sequence[CheckIssue],
    *,
    was_bare_offline: bool = False,
    ignore_explicit_no_date: bool = False,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Map UNSW Harvard Lean diagnostics into ``(missing_fields, checklist_notes)``."""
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
        field_name = _HARVARD_AU_DIAG_TO_FIELD.get(diag.code, "")
        if field_name == "authors" and is_harvard_au_title_led_av(card):
            continue
        if field_name == "container_title" and stype == SourceType.BOOK_CHAPTER:
            field_name = "book_title"
        elif field_name == "title" and stype in {SourceType.CASE_LAW, SourceType.LEGISLATION}:
            if stype == SourceType.LEGISLATION and _is_au_legislation(card) and card.title.strip():
                continue
            field_name = "legal_citation" if card.title.strip() else "title"
        if field_name and field_name not in missing:
            missing.append(field_name)
        notes.append(f"{label}: {diag.message}")

    _append_unsw_fallbacks(
        card, stype, missing, notes, ignore_explicit_no_date=ignore_explicit_no_date
    )
    return tuple(missing), tuple(notes)
