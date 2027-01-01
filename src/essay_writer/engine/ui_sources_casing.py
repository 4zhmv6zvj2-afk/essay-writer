"""Citation guardrail, title-casing advisory, and override persistence for Companion UI."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from camp_cite import SourceCard, SourceOrigin, title_casing_advisories
from camp_cite._generate_guardrails import (
    check_missing_fields_from_plan,
    evaluate_source_guardrails,
    extract_plan_guardrails,
)
from essay_writer.citations.camp_cite_adapter import (
    evidence_record_to_source_card,
    get_essay_style,
    normalize_essay_style,
)
from essay_writer.citations.manual_citations import (
    check_source_unsupported_by_lean,
    plan_document_with_manual_partition,
)
from essay_writer.domain.ir import (
    SOURCE_ID_RE,
    VALID_TITLE_CASINGS,
    EvidenceCatalog,
    EvidenceRecord,
    ManuscriptIR,
)
from essay_writer.domain.manual_citation_codec import normalize_manual_citation
from essay_writer.domain.manuscript_codec import extract_citation_anchors
from essay_writer.engine.evidence_verify import resolve_verified_pdf_uri
from essay_writer.engine.ui_access import (
    UiActionError,
    has_forbidden_single_line_chars,
    validate_writable_essay,
)
from essay_writer.store.sequence_codecs import ArchivedSequenceError

__all__ = [
    "SourceCitationProjections",
    "count_cited_sources",
    "derive_evidence_source_origin",
    "format_sources_with_advisories",
    "format_sources_with_guardrails",
    "set_source_manual_citation",
    "set_source_title_casing",
]


@dataclass(frozen=True)
class SourceCitationProjections:
    """Rendered references, title-casing advisories, and Lean guardrails per source ID."""

    formatted_references_by_id: dict[str, str]
    title_casing_advisories_by_id: dict[str, tuple[str, ...]]
    citation_meta_by_id: dict[str, dict[str, Any]]


def derive_evidence_source_origin(record: EvidenceRecord) -> SourceOrigin:
    """Return one clean record-level ``source_origin`` for an ``EvidenceRecord``."""
    if record.source_origin:
        return record.source_origin
    if record.file_sha256 or record.locator.strip().lower().endswith(".pdf"):
        return "pdf"
    return "user_entered"


def _project_single_source(
    rec: EvidenceRecord,
    card: SourceCard,
    *,
    canon_style: str,
    plugin: Any,
    plan: Any,
    entries_by_id: dict[str, str],
) -> tuple[str, tuple[str, ...], dict[str, Any]]:
    plan_verdict, plan_diagnostics, sections_by_id = extract_plan_guardrails(plan)
    cleaned = entries_by_id.get(rec.source_id, "").strip()
    advisories = title_casing_advisories(card, cleaned) if cleaned else ()
    missing, _notes = check_missing_fields_from_plan(
        plugin, plan, card, plan_diagnostics=plan_diagnostics
    )
    cit_verdict, origin, cit_diags, _extra = evaluate_source_guardrails(
        card,
        plan_verdict=plan_verdict,
        plan_diagnostics=plan_diagnostics,
        missing_fields=missing,
        has_rendered_entry=bool(cleaned),
        was_bare_offline=False,
    )
    resolved_origin = derive_evidence_source_origin(rec) if not rec.source_origin else origin
    meta: dict[str, Any] = {
        "citation_style_id": canon_style,
        "citation_section_rule_id": sections_by_id.get(rec.source_id, ""),
        "citation_verdict": cit_verdict,
        "source_origin": resolved_origin,
        "missing_fields": list(missing),
        "citation_diagnostics": [
            {
                "code": d.code,
                "severity": d.severity,
                "message": d.message,
                "location": d.location,
                "source_id": d.source_id,
                "suggestion": d.suggestion,
            }
            for d in cit_diags
        ],
        "manual_citation": None,
    }
    return cleaned, advisories, meta


def _build_active_manual_meta(
    rec: EvidenceRecord,
    *,
    canon_style: str,
    partitioned: Any,
    active_manual: Any,
) -> dict[str, Any]:
    ref_diags = partitioned.lean_diagnostics_by_id.get(rec.source_id, ())
    return {
        "citation_style_id": canon_style,
        "citation_section_rule_id": partitioned.lean_sections_by_id.get(rec.source_id, ""),
        "citation_verdict": "manual_unverified",
        "source_origin": derive_evidence_source_origin(rec),
        "missing_fields": [],
        "citation_diagnostics": [
            {
                "code": d.code,
                "severity": d.severity,
                "message": d.message,
                "location": d.location,
                "source_id": d.source_id,
                "suggestion": d.suggestion,
            }
            for d in ref_diags
        ],
        "manual_citation": {
            "in_text": active_manual.in_text,
            "reference_text": active_manual.reference_text,
        },
    }


def _select_source_plan(
    plugin: Any,
    card: SourceCard,
    partitioned: Any,
    lean_entries: dict[str, str],
) -> tuple[Any, dict[str, str]]:
    if partitioned is not None and card.source_id in partitioned.per_card_plans:
        plan = partitioned.per_card_plans[card.source_id]
        return plan, {e.source_id: e.text for e in plugin.render_bibliography(plan)}
    if partitioned is not None and partitioned.lean_plan is not None:
        return partitioned.lean_plan, lean_entries
    plan = plugin.plan_document([card])
    return plan, {e.source_id: e.text for e in plugin.render_bibliography(plan)}


def format_sources_with_guardrails(
    evidence: EvidenceCatalog | None,
    referencing_style: str,
    *,
    manual_citations: Mapping[str, Mapping[str, Mapping[str, str]]] | None = None,
) -> SourceCitationProjections:
    """Render each source reference and project Lean rule, verdict, origin, and diagnostics."""
    if evidence is None or not evidence.records:
        return SourceCitationProjections({}, {}, {})
    formatted: dict[str, str] = {}
    advisories: dict[str, tuple[str, ...]] = {}
    citation_meta: dict[str, dict[str, Any]] = {}
    try:
        canon_style = normalize_essay_style(referencing_style)
        plugin = get_essay_style(canon_style)
    except (ValueError, TypeError, KeyError, AttributeError):
        return SourceCitationProjections({}, {}, {})

    cards: list[tuple[EvidenceRecord, SourceCard]] = []
    for rec in evidence.records:
        try:
            cards.append((rec, evidence_record_to_source_card(rec)))
        except (ValueError, TypeError, KeyError, AttributeError):
            formatted[rec.source_id] = ""
            advisories[rec.source_id] = ()

    partitioned = None
    lean_entries: dict[str, str] = {}
    if cards:
        try:
            partitioned = plan_document_with_manual_partition(
                plugin,
                [c for _r, c in cards],
                (),
                style_id=canon_style,
                manual_citations=manual_citations,
            )
            if partitioned.lean_plan is not None:
                lean_entries = {
                    e.source_id: e.text for e in plugin.render_bibliography(partitioned.lean_plan)
                }
        except (ValueError, TypeError, KeyError, AttributeError):
            partitioned = None

    for rec, card in cards:
        try:
            active_manual = (
                partitioned.active_manual_by_id.get(rec.source_id)
                if partitioned is not None
                else None
            )
            if active_manual is not None and partitioned is not None:
                formatted[rec.source_id] = active_manual.reference_text
                advisories[rec.source_id] = ()
                citation_meta[rec.source_id] = _build_active_manual_meta(
                    rec,
                    canon_style=canon_style,
                    partitioned=partitioned,
                    active_manual=active_manual,
                )
                continue

            plan, entries_by_id = _select_source_plan(plugin, card, partitioned, lean_entries)
            text, adv, meta = _project_single_source(
                rec,
                card,
                canon_style=canon_style,
                plugin=plugin,
                plan=plan,
                entries_by_id=entries_by_id,
            )
            formatted[rec.source_id] = text
            advisories[rec.source_id] = adv
            citation_meta[rec.source_id] = meta
        except (ValueError, TypeError, KeyError, AttributeError):
            formatted[rec.source_id] = ""
            advisories[rec.source_id] = ()

    return SourceCitationProjections(formatted, advisories, citation_meta)


def resolve_sources_pdfs(
    essay_id: str,
    evidence: EvidenceCatalog | None,
) -> tuple[dict[str, str], set[str]]:
    if evidence is None:
        return {}, set()
    pdf_uris: dict[str, str] = {}
    missing_ids: set[str] = set()
    for rec in evidence.records:
        uri, missing = resolve_verified_pdf_uri(
            essay_id,
            rec.locator,
            source_id=rec.source_id,
        )
        if uri is not None:
            pdf_uris[rec.source_id] = uri
        if missing:
            missing_ids.add(rec.source_id)
    return pdf_uris, missing_ids


def cited_source_ids(manuscript: ManuscriptIR) -> set[str]:
    """Collect distinct source IDs cited in ``manuscript`` prose or visuals."""
    seen: set[str] = set()
    for sec in manuscript.sections:
        for para in sec.paragraphs:
            for unit in para:
                for anchor in unit.locked_citations:
                    if anchor.source_id:
                        seen.add(anchor.source_id)
                for anchor in extract_citation_anchors(unit.text):
                    if anchor.source_id:
                        seen.add(anchor.source_id)
        for vis in sec.visuals:
            for anchor in vis.label_citations:
                if anchor.source_id:
                    seen.add(anchor.source_id)
            for txt in (vis.label, vis.caption, vis.source_note):
                if txt:
                    for anchor in extract_citation_anchors(txt):
                        if anchor.source_id:
                            seen.add(anchor.source_id)
    return seen


def count_cited_sources(manuscript: ManuscriptIR) -> int:
    """Count distinct source IDs cited in ``manuscript`` prose or visuals."""
    return len(cited_source_ids(manuscript))


def count_cited_manual_sources(
    manuscript: ManuscriptIR,
    citation_meta_by_id: Mapping[str, Mapping[str, Any]],
) -> int:
    """Count cited sources using an active ``manual_unverified`` citation."""
    return sum(
        1
        for sid in cited_source_ids(manuscript)
        if citation_meta_by_id.get(sid, {}).get("citation_verdict") == "manual_unverified"
    )


def format_sources_with_advisories(
    evidence: EvidenceCatalog | None,
    referencing_style: str,
) -> tuple[dict[str, str], dict[str, tuple[str, ...]]]:
    """Render each source reference in ``referencing_style`` and compute title-casing advisories."""
    proj = format_sources_with_guardrails(evidence, referencing_style)
    return proj.formatted_references_by_id, proj.title_casing_advisories_by_id


def set_source_title_casing(
    *,
    essay_id: object,
    source_id: object,
    title_casing: object,
) -> str:
    """Persist one source's ``title_casing`` override and return the validated essay ID."""
    writable = validate_writable_essay(essay_id)
    if (
        not isinstance(source_id, str)
        or has_forbidden_single_line_chars(source_id)
        or not SOURCE_ID_RE.fullmatch(source_id.strip())
    ):
        raise UiActionError(
            "invalid-input",
            "Use a valid source ID such as S1.",
            "Refresh the Sources tab and select a valid source.",
            essay_id=writable.essay_id,
            phase=writable.phase,
        )
    clean_sid = source_id.strip()

    if not isinstance(title_casing, str) or has_forbidden_single_line_chars(title_casing):
        raise UiActionError(
            "invalid-input",
            "Choose 'raw', 'sentence', or 'title' for title casing.",
            "Select a supported title casing mode and try again.",
            essay_id=writable.essay_id,
            phase=writable.phase,
        )
    clean_casing = title_casing.strip()
    if clean_casing not in VALID_TITLE_CASINGS:
        raise UiActionError(
            "invalid-input",
            "Choose 'raw', 'sentence', or 'title' for title casing.",
            "Select a supported title casing mode and try again.",
            essay_id=writable.essay_id,
            phase=writable.phase,
        )

    try:
        writable.store.set_evidence_title_casing(clean_sid, clean_casing, actor="student")
    except KeyError as exc:
        raise UiActionError(
            "invalid-input",
            f"Source {clean_sid} was not found for {writable.essay_id}.",
            "Refresh the Sources tab and select an existing source.",
            essay_id=writable.essay_id,
            phase=writable.phase,
        ) from exc
    except ArchivedSequenceError as exc:
        raise UiActionError(
            exc.code,
            str(exc),
            "Start a new version if you want to make changes.",
            essay_id=writable.essay_id,
            phase=writable.phase,
        ) from exc
    except ValueError as exc:
        raise UiActionError(
            "invalid-input",
            str(exc),
            "Check the selected source and title casing mode, then try again.",
            essay_id=writable.essay_id,
            phase=writable.phase,
        ) from exc

    return writable.essay_id


def set_source_manual_citation(
    *,
    essay_id: object,
    source_id: object,
    in_text: object = "",
    reference_text: object = "",
    clear: object = False,
) -> str:
    """Save or clear a double-locked manual citation for one Lean-refused source."""
    writable = validate_writable_essay(essay_id)
    if (
        not isinstance(source_id, str)
        or has_forbidden_single_line_chars(source_id)
        or not SOURCE_ID_RE.fullmatch(source_id.strip())
    ):
        raise UiActionError(
            "invalid-input",
            "Use a valid source ID such as S1.",
            "Refresh the Sources tab and select a valid source.",
            essay_id=writable.essay_id,
            phase=writable.phase,
        )
    clean_sid = source_id.strip()

    if not isinstance(clear, bool):
        raise UiActionError(
            "invalid-input",
            "clear must be true or false.",
            "Try saving or clearing the manual citation again.",
            essay_id=writable.essay_id,
            phase=writable.phase,
        )

    try:
        normalized_pair = normalize_manual_citation(in_text, reference_text, clear=clear)
    except ValueError as exc:
        raise UiActionError(
            "invalid-input",
            str(exc),
            "Check both fields and try again.",
            essay_id=writable.essay_id,
            phase=writable.phase,
        ) from exc

    evidence = writable.store.load_evidence()
    rec = evidence.get(clean_sid) if evidence is not None else None
    if rec is None:
        raise UiActionError(
            "invalid-input",
            f"Source {clean_sid} was not found for {writable.essay_id}.",
            "Refresh the Sources tab and select an existing source.",
            essay_id=writable.essay_id,
            phase=writable.phase,
        )

    contract = writable.store.load_contract()
    raw_style = (
        contract.referencing_style.strip()
        if contract is not None and contract.referencing_style.strip()
        else "harvard_ctr"
    )
    canon_style = normalize_essay_style(raw_style)

    if normalized_pair is not None:
        card = evidence_record_to_source_card(rec)
        is_unsupported, _plan = check_source_unsupported_by_lean(card, style_id=canon_style)
        if not is_unsupported:
            raise UiActionError(
                "manual-citation-not-refused",
                "Manual citations are only allowed when Camp Cite cannot format this source in the active style.",
                "This source is already handled automatically in the active referencing style.",
                essay_id=writable.essay_id,
                phase=writable.phase,
            )

    try:
        writable.store.set_manual_citation(
            clean_sid,
            canon_style,
            in_text=normalized_pair[0] if normalized_pair is not None else "",
            reference_text=normalized_pair[1] if normalized_pair is not None else "",
            clear=normalized_pair is None,
            actor="student",
        )
    except KeyError as exc:
        raise UiActionError(
            "invalid-input",
            f"Source {clean_sid} was not found for {writable.essay_id}.",
            "Refresh the Sources tab and select an existing source.",
            essay_id=writable.essay_id,
            phase=writable.phase,
        ) from exc
    except ArchivedSequenceError as exc:
        raise UiActionError(
            exc.code,
            str(exc),
            "Start a new version if you want to make changes.",
            essay_id=writable.essay_id,
            phase=writable.phase,
        ) from exc
    except ValueError as exc:
        raise UiActionError(
            "invalid-input",
            str(exc),
            "Check the selected source and manual citation text, then try again.",
            essay_id=writable.essay_id,
            phase=writable.phase,
        ) from exc

    return writable.essay_id
