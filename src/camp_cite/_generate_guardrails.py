"""Guardrail, diagnostic filtering, and verdict evaluation helpers for ``camp_cite.generate()``."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from camp_cite._coerce_provenance import derive_source_origin, has_unverified_inferred_core_fields
from camp_cite._title_casing_advisory import title_casing_advisories
from camp_cite.model import (
    CheckIssue,
    CitationCluster,
    CitationItem,
    DocumentCitationPlan,
    ReferenceEntry,
    SourceCard,
    SourceOrigin,
    Verdict,
)
from camp_cite.styles.base import StylePlugin
from camp_cite.styles.harvard_ctr._lean_sections import clean_field_text


def extract_plan_guardrails(
    plan: DocumentCitationPlan,
) -> tuple[Verdict, tuple[CheckIssue, ...], Mapping[str, str]]:
    """Read Lean verdict, diagnostics, and per-source section rule IDs from ``plan.extra``."""
    raw_verdict = str(plan.extra.get("lean_verdict", "ready")).strip().lower()
    if raw_verdict == "refused":
        verdict: Verdict = "refused"
    elif raw_verdict == "needs_input":
        verdict = "needs_input"
    else:
        verdict = "ready"
    raw_diags = plan.extra.get("lean_diagnostics", ())
    diags = (
        tuple(d for d in raw_diags if isinstance(d, CheckIssue))
        if isinstance(raw_diags, Sequence)
        else ()
    )
    raw_sections = plan.extra.get("lean_sections_by_id")
    sections: dict[str, str] = {}
    if isinstance(raw_sections, Mapping):
        for k, v in raw_sections.items():
            if isinstance(k, str) and isinstance(v, str) and v.strip():
                sections[k] = v.strip()
    return verdict, diags, sections


def filter_diagnostics_for_source(
    diagnostics: Sequence[CheckIssue],
    source_id: str,
) -> tuple[CheckIssue, ...]:
    """Return diagnostics attached to ``source_id`` plus document-global diagnostics."""
    clean_sid = clean_field_text(source_id)
    out: list[CheckIssue] = []
    seen: set[tuple[str, str, str]] = set()
    for diag in diagnostics:
        diag_sid = clean_field_text(diag.source_id)
        if diag_sid and diag_sid != clean_sid and diag.source_id != source_id:
            continue
        key = (diag.code, diag_sid, diag.message)
        if key not in seen:
            seen.add(key)
            out.append(diag)
    return tuple(out)


def check_missing_fields_from_plan(
    plugin: Any,
    plan: Any,
    card: SourceCard,
    *,
    plan_diagnostics: Sequence[CheckIssue] | None = None,
    was_bare_offline: bool = False,
    ignore_explicit_no_date: bool = False,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Derive ``(missing_fields, notes)`` from an already-computed Lean plan without a subprocess."""
    extra = getattr(plan, "extra", None)
    mapper = getattr(plugin, "missing_fields_from_diagnostics", None)
    if callable(mapper) and isinstance(extra, Mapping) and "lean_diagnostics" in extra:
        diags = (
            plan_diagnostics if plan_diagnostics is not None else extract_plan_guardrails(plan)[1]
        )
        card_diags = filter_diagnostics_for_source(diags, card.source_id)
        missing, notes = mapper(
            card,
            card_diags,
            was_bare_offline=was_bare_offline,
            ignore_explicit_no_date=ignore_explicit_no_date,
        )
        return tuple(missing), tuple(notes)
    if was_bare_offline or ignore_explicit_no_date:
        missing, notes = plugin.check_missing_fields(
            card,
            was_bare_offline=was_bare_offline,
            ignore_explicit_no_date=ignore_explicit_no_date,
        )
    else:
        missing, notes = plugin.check_missing_fields(card)
    return tuple(missing), tuple(notes)


def evaluate_source_guardrails(
    card: SourceCard,
    *,
    plan_verdict: Verdict,
    plan_diagnostics: Sequence[CheckIssue],
    missing_fields: tuple[str, ...],
    has_rendered_entry: bool,
    was_bare_offline: bool,
) -> tuple[Verdict, SourceOrigin, tuple[CheckIssue, ...], tuple[str, ...]]:
    """Compute per-source verdict, origin, diagnostics, and extra checklist notes."""
    source_diags = list(filter_diagnostics_for_source(plan_diagnostics, card.source_id))
    origin = derive_source_origin(card)
    extra_notes: list[str] = []
    label = clean_field_text(card.source_id)

    if origin == "unverified" or has_unverified_inferred_core_fields(card):
        origin = "unverified"
        unverified_issue = CheckIssue(
            code="UNVERIFIED_METADATA",
            severity="warning",
            message=(
                "Metadata for this source is marked unverified or inferred; "
                "confirm every bibliographic field against the original source before citing."
            ),
            source_id=label,
            suggestion=(
                "Verify author(s), year, title, and publication details against the PDF or a "
                "trusted registry, then re-generate without unverified guesses."
            ),
        )
        if not any(d.code == "UNVERIFIED_METADATA" for d in source_diags):
            source_diags.append(unverified_issue)
        extra_notes.append(
            f"{label}: Unverified or inferred metadata detected — confirm all bibliographic details before submitting."
        )

    is_refused = any(d.code == "UNSUPPORTED_SECTION" for d in source_diags) or (
        plan_verdict == "refused" and not has_rendered_entry and not card.in_text_only
    )
    if is_refused:
        verdict: Verdict = "refused"
    elif (
        origin == "unverified"
        or was_bare_offline
        or bool(missing_fields)
        or any(d.severity in {"error", "warning"} for d in source_diags)
    ):
        verdict = "needs_input"
    else:
        verdict = "ready"

    return verdict, origin, tuple(source_diags), tuple(extra_notes)


def merge_top_level_verdict(
    plan_verdict: Verdict,
    citation_verdicts: Sequence[Verdict],
) -> Verdict:
    """Combine Lean plan verdict with per-citation verdicts without downgrading ``refused``."""
    if plan_verdict == "refused" or any(v == "refused" for v in citation_verdicts):
        return "refused"
    if plan_verdict == "needs_input" or any(v == "needs_input" for v in citation_verdicts):
        return "needs_input"
    return "ready"


def merge_unique_diagnostics(
    base: Sequence[CheckIssue],
    extra: Sequence[CheckIssue],
) -> tuple[CheckIssue, ...]:
    """Merge diagnostics preserving order and removing exact ``(code, source_id, message)`` duplicates."""
    out: list[CheckIssue] = []
    seen: set[tuple[str, str, str]] = set()
    for item in (*base, *extra):
        key = (item.code, clean_field_text(item.source_id), item.message)
        if key not in seen:
            seen.add(key)
            out.append(item)
    return tuple(out)


def ordered_citation_ids(
    cards: Sequence[SourceCard],
    plan: DocumentCitationPlan,
    plan_verdict: Verdict,
    plan_diagnostics: Sequence[CheckIssue],
) -> tuple[str, ...]:
    """Return bibliography-ordered IDs plus any refused sources omitted from ``bibliography_order``."""
    out: list[str] = list(plan.bibliography_order)
    seen = set(out)
    refused_ids = {
        clean_field_text(d.source_id) for d in plan_diagnostics if d.code == "UNSUPPORTED_SECTION"
    }
    for card in cards:
        if card.source_id in seen:
            continue
        clean_sid = clean_field_text(card.source_id)
        if plan_verdict == "refused" or clean_sid in refused_ids or card.source_id in refused_ids:
            out.append(card.source_id)
            seen.add(card.source_id)
    return tuple(out)


def render_source_citation_fields(
    plugin: StylePlugin,
    plan: DocumentCitationPlan,
    *,
    pos: int,
    sid: str,
    entries_by_id: Mapping[str, ReferenceEntry],
    sections_by_id: Mapping[str, str],
    plan_verdict: Verdict,
    plan_diagnostics: Sequence[CheckIssue],
    bare_offline_ids: set[str],
    before_you_submit: list[str],
    warnings: list[str],
    extra_top_diagnostics: list[CheckIssue],
) -> dict[str, Any]:
    """Render one source's citation outputs and guardrail fields for ``GeneratedSourceOutput``."""
    card = plan.cards[sid]
    has_entry = sid in entries_by_id
    entry_obj = entries_by_id.get(sid) or ReferenceEntry(source_id=sid, text="", runs=())
    if has_entry:
        item = (CitationItem(source_id=sid),)
        rendered_p = plugin.render_cluster(
            CitationCluster(f"gen-p-{pos}", "parenthetical", item, pos * 2), plan
        )
        rendered_n = plugin.render_cluster(
            CitationCluster(f"gen-n-{pos}", "narrative", item, pos * 2 + 1), plan
        )
        p_text, n_text = rendered_p.inline_text, rendered_n.inline_text
        p_runs, n_runs = rendered_p.inline_runs, rendered_n.inline_runs
    else:
        p_text, n_text, p_runs, n_runs = "", "", (), ()

    missing, checklist_items = plugin.check_missing_fields(
        card, was_bare_offline=sid in bare_offline_ids
    )
    before_you_submit.extend(checklist_items)
    if has_entry:
        before_you_submit.extend(title_casing_advisories(card, entry_obj.text))
    if card.retracted:
        warnings.append(f"{clean_field_text(sid)}: Retracted work flagged.")

    cit_verdict, origin, cit_diags, extra_notes = evaluate_source_guardrails(
        card,
        plan_verdict=plan_verdict,
        plan_diagnostics=plan_diagnostics,
        missing_fields=missing,
        has_rendered_entry=has_entry,
        was_bare_offline=sid in bare_offline_ids,
    )
    before_you_submit.extend(extra_notes)
    extra_top_diagnostics.extend(cit_diags)
    return {
        "source_id": sid,
        "parenthetical": p_text,
        "narrative": n_text,
        "parenthetical_runs": p_runs,
        "narrative_runs": n_runs,
        "reference": entry_obj,
        "field_provenance": {str(k): str(v) for k, v in card.field_provenance.items()},
        "missing_fields": missing,
        "style_id": plugin.metadata.style_id,
        "section_rule_id": sections_by_id.get(sid, ""),
        "verdict": cit_verdict,
        "source_origin": origin,
        "diagnostics": cit_diags,
    }


def format_generate_summary(
    display_name: str,
    *,
    top_verdict: Verdict,
    top_diagnostics: Sequence[CheckIssue],
    entry_count: int,
    checklist_count: int,
) -> str:
    """Format the plain-English summary line for ``GenerateResult``."""
    if top_verdict == "refused":
        first_msg = top_diagnostics[0].message if top_diagnostics else "Unsupported citation rule."
        return f"Refused ({display_name}): {first_msg}"
    checklist_note = (
        f" {checklist_count} item(s) to check before submitting."
        if checklist_count
        else " All recommended fields are present."
    )
    return f"Generated {entry_count} reference(s) in {display_name}.{checklist_note}"
