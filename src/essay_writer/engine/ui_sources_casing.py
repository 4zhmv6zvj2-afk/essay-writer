"""Citation guardrail, title-casing advisory, and override persistence for Companion UI."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from camp_cite import SourceCard, SourceOrigin, title_casing_advisories
from camp_cite._generate_guardrails import (
    evaluate_source_guardrails,
    extract_plan_guardrails,
)
from essay_writer.citations.camp_cite_adapter import (
    evidence_record_to_source_card,
    get_essay_style,
    normalize_essay_style,
)
from essay_writer.domain.ir import (
    SOURCE_ID_RE,
    VALID_TITLE_CASINGS,
    EvidenceCatalog,
    EvidenceRecord,
    ManuscriptIR,
)
from essay_writer.domain.manuscript_codec import extract_citation_anchors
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
    missing, _notes = plugin.check_missing_fields(card)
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
    }
    return cleaned, advisories, meta


def format_sources_with_guardrails(
    evidence: EvidenceCatalog | None,
    referencing_style: str,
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
            card = evidence_record_to_source_card(rec)
            cards.append((rec, card))
        except (ValueError, TypeError, KeyError, AttributeError):
            formatted[rec.source_id] = ""
            advisories[rec.source_id] = ()

    batch_plan: Any = None
    batch_entries: dict[str, str] = {}
    if cards:
        try:
            candidate_plan = plugin.plan_document([c for _r, c in cards])
            plan_verdict, _diags, _secs = extract_plan_guardrails(candidate_plan)
            if plan_verdict != "refused" or len(cards) == 1:
                batch_plan = candidate_plan
                batch_entries = {
                    e.source_id: e.text for e in plugin.render_bibliography(batch_plan)
                }
        except (ValueError, TypeError, KeyError, AttributeError):
            batch_plan = None

    for rec, card in cards:
        try:
            if batch_plan is not None:
                plan = batch_plan
                entries_by_id = batch_entries
            else:
                plan = plugin.plan_document([card])
                entries_by_id = {e.source_id: e.text for e in plugin.render_bibliography(plan)}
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


def count_cited_sources(manuscript: ManuscriptIR) -> int:
    """Count distinct source IDs cited in ``manuscript`` prose or visuals."""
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
    return len(seen)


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
