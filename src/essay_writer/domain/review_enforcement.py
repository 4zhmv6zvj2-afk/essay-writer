"""Pure, zero-I/O deterministic review enforcement and claim-support formatting helpers."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any, Final

from essay_writer.domain.ir import (
    AssignmentContract,
    ClaimSupportNote,
    ReviewVerdict,
    RubricRow,
)
from essay_writer.domain.ir_primitives import VALID_CLAIM_SUPPORT_SEVERITIES

_SIGNAL_PRIORITY: Final[dict[str, int]] = {
    "number_mismatch": 0,
    "no_overlap": 1,
    "excerpt_unlocated": 2,
}
DETERMINISTIC_REQUIRED_SUPPORT_SIGNALS: Final[frozenset[str]] = frozenset(_SIGNAL_PRIORITY)
MAX_REQUIRED_DISPOSITION_TARGETS: Final[int] = 12


def required_disposition_targets(
    claim_audit_items: Sequence[Mapping[str, Any]],
) -> tuple[dict[str, str], ...]:
    """Return prioritized, deduplicated, capped deterministic targets needing review notes."""
    best_by_key: dict[tuple[str, str, str], tuple[int, int, str]] = {}
    order = 0
    for item in claim_audit_items:
        section_id = item.get("section_id")
        sentence_id = item.get("sentence_id")
        citations = item.get("citations")
        if (
            not isinstance(section_id, str)
            or not section_id.strip()
            or not isinstance(sentence_id, str)
            or not sentence_id.strip()
            or not isinstance(citations, Sequence)
            or isinstance(citations, (str, bytes))
        ):
            continue
        sec = section_id.strip()
        sent = sentence_id.strip()
        for cite in citations:
            if not isinstance(cite, Mapping):
                continue
            source_id = cite.get("source_id")
            signal = cite.get("support_signal")
            if (
                not isinstance(source_id, str)
                or not source_id.strip()
                or not isinstance(signal, str)
                or signal not in _SIGNAL_PRIORITY
            ):
                continue
            key = (sec, sent, source_id.strip())
            tier = _SIGNAL_PRIORITY[signal]
            existing = best_by_key.get(key)
            if existing is None:
                best_by_key[key] = (tier, order, signal)
                order += 1
            elif tier < existing[0]:
                best_by_key[key] = (tier, existing[1], signal)
    ranked = sorted(best_by_key.items(), key=lambda entry: (entry[1][0], entry[1][1]))
    return tuple(
        {
            "section_id": sec,
            "sentence_id": sent,
            "source_id": src,
            "support_signal": signal,
        }
        for (sec, sent, src), (_tier, _idx, signal) in ranked[:MAX_REQUIRED_DISPOSITION_TARGETS]
    )


def _missing_rubric_criteria(
    contract: AssignmentContract | None,
    rubric_rows: Sequence[RubricRow],
) -> list[str]:
    if contract is None or not contract.rubric_criteria:
        return []
    covered_criteria = {
        row.criterion.strip().casefold() for row in rubric_rows if row.criterion.strip()
    }
    missing: list[str] = []
    seen_missing: set[str] = set()
    for row in contract.rubric_criteria:
        key = row.criterion.strip().casefold()
        if key not in covered_criteria and key not in seen_missing:
            seen_missing.add(key)
            missing.append(row.criterion)
    return missing


def _missing_disposition_targets(
    claim_audit_items: Sequence[Mapping[str, Any]],
    claim_support_notes: Sequence[ClaimSupportNote],
) -> list[dict[str, str]]:
    required_targets = required_disposition_targets(claim_audit_items)
    if not required_targets:
        return []
    covered_targets = {
        (note.section_id.strip(), note.sentence_id.strip(), note.source_id.strip())
        for note in claim_support_notes
        if note.sentence_id
        and note.sentence_id.strip()
        and note.severity in VALID_CLAIM_SUPPORT_SEVERITIES
    }
    return [
        target
        for target in required_targets
        if (target["section_id"], target["sentence_id"], target["source_id"]) not in covered_targets
    ]


def actionable_claim_support_notes(
    notes: Sequence[ClaimSupportNote],
) -> tuple[ClaimSupportNote, ...]:
    """Return claim-support notes that require attention, excluding ``supported`` checks."""
    return tuple(note for note in notes if note.severity != "supported")


def validate_record_verdict_completeness(
    *,
    passed: bool,
    examiner_summary: str,
    contract: AssignmentContract | None,
    rubric_rows: Sequence[RubricRow],
    claim_support_notes: Sequence[ClaimSupportNote],
    claim_audit_items: Sequence[Mapping[str, Any]],
) -> None:
    """Reject blank review summaries and incomplete PASS verdicts with plain-English guidance."""
    if not examiner_summary.strip():
        raise ValueError(
            "Please include a non-empty plain-English examiner_summary (2-4 sentences) "
            "before recording a review verdict, whether it passes or needs revision."
        )
    if not passed:
        return

    problems: list[str] = []
    missing_criteria = _missing_rubric_criteria(contract, rubric_rows)
    if missing_criteria:
        problems.append(
            "Missing qualitative rubric_rows feedback for saved rubric criterion/criteria: "
            f"{', '.join(missing_criteria)}."
        )

    missing_targets = _missing_disposition_targets(claim_audit_items, claim_support_notes)
    if missing_targets:
        labels = [
            f"{t['section_id']} {t['sentence_id']} @{t['source_id']} ({t['support_signal']})"
            for t in missing_targets
        ]
        problems.append(
            "Missing claim_support_notes dispositions (supported, advisory, or blocker) "
            f"for required target(s): {', '.join(labels)}."
        )

    if problems:
        raise ValueError(
            f"{' '.join(problems)} Add the missing items and record the verdict again."
        )


def format_claim_support_note_text(note: ClaimSupportNote, *, cite: str) -> str:
    """Render a claim-support note as positive verification or mismatch guidance."""
    source_says = note.source_says.strip().rstrip(".")
    if note.severity == "supported":
        return (
            f"Section {note.section_id} ({cite}): Checked — this sentence matches the opened paper "
            f"({source_says})."
        )
    essay_claim = note.essay_claim.strip().rstrip(".")
    fix = (
        note.suggested_fix.strip().rstrip(".")
        if note.suggested_fix.strip()
        else "change the sentence or cite a different paper"
    )
    return (
        f"Section {note.section_id} ({cite}): This sentence says {essay_claim}, "
        f"but the opened paper says {source_says} — {fix}."
    )


def build_claim_check_line(
    verdict: ReviewVerdict | None,
    format_note: Callable[[ClaimSupportNote], str],
) -> tuple[str, bool]:
    """Build the claim-check line and pass boolean for the two-line verification summary."""
    if verdict is None:
        return (
            "Claim check: waiting for independent review to verify that your paraphrased "
            "sentences match what the opened papers say.",
            False,
        )
    blocker_notes = [n for n in verdict.claim_support_notes if n.severity == "blocker"]
    advisory_notes = [n for n in verdict.claim_support_notes if n.severity == "advisory"]
    supported_notes = [n for n in verdict.claim_support_notes if n.severity == "supported"]
    if blocker_notes:
        formatted = format_note(blocker_notes[0])
        extra = f" (+{len(blocker_notes) - 1} more mismatch(es))." if len(blocker_notes) > 1 else ""
        return f"Claim check: {formatted}{extra}", False
    if advisory_notes and verdict.passed:
        formatted = format_note(advisory_notes[0])
        noun = "note" if len(advisory_notes) == 1 else "notes"
        return (
            f"Claim check: independent review did not flag a contradiction, with "
            f"{len(advisory_notes)} small precision {noun} — {formatted}",
            True,
        )
    if verdict.passed and supported_notes:
        count = len(supported_notes)
        noun = "sentence" if count == 1 else "sentences"
        return (
            f"Claim check: independent review checked {count} cited {noun} without "
            "flagging a mismatch between your sentences and the opened papers.",
            True,
        )
    if verdict.passed:
        return (
            "Claim check: independent review did not flag a mismatch between "
            "your sentences and the opened papers.",
            True,
        )
    return (
        "Claim check: independent review requested revisions before approval "
        "(no paper contradictions were flagged).",
        False,
    )


def manual_citation_summary_note(advisories: Sequence[Any]) -> tuple[int, str]:
    """Return ``(manual_count, plain_english_note)`` from gate advisories."""
    manual_count = sum(
        1 for a in advisories if getattr(a, "code", None) == "citation-manual-unverified"
    )
    if manual_count == 1:
        return 1, "1 citation entered manually, not checked."
    if manual_count > 1:
        return manual_count, f"{manual_count} citations entered manually, not checked."
    return 0, ""


def build_file_check_line(
    gate_passed: bool,
    blockers: Sequence[Any],
    citation_blockers: Sequence[Any],
    manual_note: str,
) -> str:
    """Render the File Check line for the student-facing two-line status summary."""
    if gate_passed:
        file_line = (
            "File check: opened PDFs, real page numbers, and word-for-word direct quotes "
            "all check out."
        )
    elif citation_blockers:
        first_msg = str(getattr(citation_blockers[0], "message", "citation check failed")).strip()
        noun = "check" if len(citation_blockers) == 1 else "checks"
        file_line = (
            f"File check: {len(citation_blockers)} source or citation {noun} still need fixing "
            f"({first_msg})."
        )
    else:
        first_msg = (
            str(getattr(blockers[0], "message", "assignment check failed")).strip()
            if blockers
            else "assignment check failed"
        )
        noun = "check" if len(blockers) == 1 else "checks"
        file_line = (
            "File check: opened PDFs, real page numbers, and direct quotes check out, "
            f"but {len(blockers)} assignment {noun} still need fixing ({first_msg})."
        )
    return f"{file_line} {manual_note}" if manual_note else file_line


def criterion_label(criterion: str, weight_percent: float) -> str:
    if weight_percent > 0:
        pct = int(weight_percent) if weight_percent.is_integer() else round(weight_percent, 1)
        return f"{criterion} ({pct}%)"
    return criterion
