"""Handler and review parsing helpers for the isolated ``essay_review`` MCP tool."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from mcp import types

from essay_writer.domain.claim_audit import (
    build_examiner_briefing,
    format_claim_support_notes_payload,
    format_two_line_verification_note,
)
from essay_writer.domain.ir import (
    AssignmentContract,
    ClaimSupportNote,
    GateFinding,
    RevisionTicket,
    RubricRow,
)
from essay_writer.domain.review_enforcement import (
    required_disposition_targets,
    validate_record_verdict_completeness,
)
from essay_writer.engine.reviewer import (
    build_review_verdict,
    inspect_for_review,
    record_review_verdict,
)
from essay_writer.mcp.camp_cite_autofetch import run_with_camp_cite_autofetch
from essay_writer.mcp.common import (
    confine_db_path_for_sequence,
    error_result,
    make_result,
    optional_db_path,
    parse_rubric_row,
    require_str,
    version_archived_refusal,
)
from essay_writer.prompt_loader import UNTRUSTED_FENCE
from essay_writer.workspace.confirm import refuse


def _parse_review_craft_findings(raw_findings: Any) -> tuple[GateFinding, ...]:
    if raw_findings is None:
        return ()
    if isinstance(raw_findings, (str, bytes)) or not isinstance(raw_findings, Sequence):
        raise ValueError(
            "craft_findings must be a list of finding objects or plain-English strings."
        )
    parsed: list[GateFinding] = []
    for idx, item in enumerate(raw_findings):
        if isinstance(item, str):
            text = item.strip()
            if not text:
                continue
            parsed.append(
                GateFinding(
                    code="review-craft",
                    severity="advisory",
                    gate_group="stylometry",
                    message=text,
                )
            )
            continue
        if isinstance(item, Mapping):
            normalized = dict(item)
            for alias in ("note", "finding", "text", "comment"):
                if alias in normalized:
                    raise ValueError(
                        f"craft_findings[{idx}] field '{alias}' is not supported; use 'message'."
                    )
            normalized.setdefault("code", "review-craft")
            normalized.setdefault("severity", "advisory")
            normalized.setdefault("gate_group", "stylometry")
            parsed.append(GateFinding.from_dict(normalized))
            continue
        raise ValueError(
            f"craft_findings[{idx}] must be a finding object or plain-English string, "
            f"got {type(item).__name__}."
        )
    return tuple(parsed)


_REMOVED_RUBRIC_ALIASES: tuple[str, ...] = ("score", "assessment", "comments")


def _reject_removed_rubric_aliases(item: Mapping[str, Any], idx: int) -> None:
    for alias in _REMOVED_RUBRIC_ALIASES:
        if alias in item:
            raise ValueError(
                f"rubric_rows[{idx}] field '{alias}' is not supported; "
                "use qualitative fields ('band', 'status', 'weakness', 'fix_first', "
                "'section_refs', 'evidence', or 'feedback')."
            )


def _parse_review_rubric_rows(
    raw_rubric: Any,
    *,
    contract: AssignmentContract | None,
) -> tuple[RubricRow, ...]:
    if raw_rubric is None:
        return ()
    if isinstance(raw_rubric, (str, bytes)) or not isinstance(raw_rubric, Sequence):
        raise ValueError("rubric_rows must be a list of rubric criterion objects.")
    contract_by_criterion: dict[str, RubricRow] = (
        {row.criterion.strip().casefold(): row for row in contract.rubric_criteria}
        if contract is not None
        else {}
    )
    parsed: list[RubricRow] = []
    assessment_fields: tuple[tuple[str, str], ...] = (
        ("band", "Band"),
        ("status", "Status"),
        ("weakness", "Weakness"),
        ("fix_first", "Fix first"),
        ("section_refs", "Sections"),
        ("evidence", "Evidence"),
        ("feedback", "Feedback"),
    )
    for idx, item in enumerate(raw_rubric):
        if not isinstance(item, Mapping):
            raise ValueError(
                f"rubric_rows[{idx}] must be an object with 'criterion', got {type(item).__name__}."
            )
        normalized = dict(item)
        _reject_removed_rubric_aliases(normalized, idx)
        raw_criterion = normalized.get("criterion")
        if not isinstance(raw_criterion, str) or not raw_criterion.strip():
            raise ValueError(f"rubric_rows[{idx}] must include a non-empty 'criterion' string.")
        matched_contract = contract_by_criterion.get(raw_criterion.strip().casefold())
        if "weight_percent" not in normalized and "weight" not in normalized:
            normalized["weight_percent"] = (
                matched_contract.weight_percent if matched_contract is not None else 0.0
            )
        assessment_parts: list[str] = []
        for field_key, label in assessment_fields:
            raw_val = normalized.get(field_key)
            if isinstance(raw_val, bool):
                assessment_parts.append(f"{label}: {'yes' if raw_val else 'no'}")
            elif isinstance(raw_val, (int, float)):
                assessment_parts.append(f"{label}: {raw_val}")
            elif isinstance(raw_val, str) and raw_val.strip():
                assessment_parts.append(f"{label}: {raw_val.strip()}")
            elif (
                field_key == "section_refs"
                and isinstance(raw_val, Sequence)
                and not isinstance(raw_val, (str, bytes))
            ):
                refs = [str(r).strip() for r in raw_val if str(r).strip()]
                if refs:
                    assessment_parts.append(f"{label}: {', '.join(refs)}")
        assessment_summary = " | ".join(assessment_parts)

        base_desc = ""
        for desc_key in ("top_band_description", "description", "details"):
            val = normalized.get(desc_key)
            if isinstance(val, str) and val.strip():
                base_desc = val.strip()
                break
        if base_desc and assessment_summary:
            normalized["top_band_description"] = f"{base_desc} [{assessment_summary}]"
        elif assessment_summary:
            normalized["top_band_description"] = assessment_summary
        elif base_desc:
            normalized["top_band_description"] = base_desc
        elif matched_contract is not None:
            normalized["top_band_description"] = matched_contract.top_band_description
        else:
            normalized["top_band_description"] = ""

        parsed.append(parse_rubric_row(normalized))
    return tuple(parsed)


def _parse_review_tickets(raw_tickets: Any) -> tuple[RevisionTicket, ...]:
    if raw_tickets is None:
        return ()
    if isinstance(raw_tickets, (str, bytes)) or not isinstance(raw_tickets, Sequence):
        raise ValueError("revision_tickets must be a list of revision ticket objects.")
    parsed: list[RevisionTicket] = []
    for idx, item in enumerate(raw_tickets):
        if not isinstance(item, Mapping):
            raise ValueError(
                f"revision_tickets[{idx}] must be a revision ticket object, got {type(item).__name__}."
            )
        parsed.append(RevisionTicket.from_dict(item))
    return tuple(parsed)


def _parse_claim_support_notes(raw_notes: Any) -> tuple[ClaimSupportNote, ...]:
    if raw_notes is None:
        return ()
    if isinstance(raw_notes, (str, bytes)) or not isinstance(raw_notes, Sequence):
        raise ValueError("claim_support_notes must be a list of claim support note objects.")
    if not raw_notes:
        return ()

    parsed: list[ClaimSupportNote] = []
    for idx, item in enumerate(raw_notes):
        if not isinstance(item, Mapping):
            raise ValueError(
                f"claim_support_notes[{idx}] must be an object, got {type(item).__name__}."
            )
        normalized = dict(item)
        for alias, canonical in (
            ("claim", "essay_claim"),
            ("paper_says", "source_says"),
            ("fix", "suggested_fix"),
        ):
            if alias in normalized:
                raise ValueError(
                    f"claim_support_notes[{idx}] field '{alias}' is not supported; "
                    f"use '{canonical}'."
                )
        if isinstance(normalized.get("source_id"), str):
            normalized["source_id"] = normalized["source_id"].strip().lstrip("@")
        parsed.append(ClaimSupportNote.from_dict(normalized))
    return tuple(parsed)


def _action_inspect(seq_id: str, db_path: Any) -> types.CallToolResult:
    ctx = inspect_for_review(
        seq_id,
        db_path=db_path,
        word_count_acknowledged=None,
        include_semantic_audit=True,
    )
    blockers_n = len(ctx.gate_report.blockers)
    advisories_n = len(ctx.gate_report.advisories)
    if blockers_n > 0:
        summary = (
            f"Inspected {seq_id} ({ctx.gate_report.word_count} words). "
            f"{blockers_n} required check(s) still fail, so this draft cannot pass review yet."
        )
    else:
        summary = (
            f"Inspected {seq_id} ({ctx.gate_report.word_count} words, "
            f"{len(ctx.claim_audit_items)} cited sentence(s) paired with opened source excerpts). "
            f"All required checks pass ({advisories_n} style/voice advisory note(s)). "
            "Verify paraphrased claim support against the opened excerpts and record qualitative "
            "rubric feedback without numeric marks or predicted grades."
        )
    inspect_data: dict[str, Any] = {
        "review_context": ctx.to_dict(),
        "required_disposition_targets": list(required_disposition_targets(ctx.claim_audit_items)),
        "ir_sha256": ctx.manuscript.ir_sha256,
        "can_pass": blockers_n == 0,
        "untrusted": True,
        "untrusted_notice": UNTRUSTED_FENCE,
    }
    if ctx.decision_fallback is not None:
        inspect_data["decision_fallback"] = dict(ctx.decision_fallback)
    return make_result(
        tool="essay_review",
        action="inspect",
        ok=True,
        summary=summary,
        essay_id=ctx.essay_id,
        data=inspect_data,
    )


def _action_record_verdict(
    seq_id: str,
    db_path: Any,
    args: Mapping[str, Any],
) -> types.CallToolResult:
    archived_refused = version_archived_refusal("essay_review", "record_verdict", seq_id, args)
    if archived_refused is not None:
        return archived_refused
    if not isinstance(args.get("passed"), bool):
        raise ValueError("Please specify passed as true or false when recording a review verdict.")
    requested_passed = bool(args["passed"])
    raw_examiner_summary = args.get("examiner_summary", "")
    if raw_examiner_summary is None:
        examiner_summary = ""
    elif isinstance(raw_examiner_summary, str):
        examiner_summary = raw_examiner_summary
    else:
        raise ValueError("examiner_summary must be a plain-English string.")

    ctx = inspect_for_review(
        seq_id,
        db_path=db_path,
        word_count_acknowledged=None,
    )

    raw_ir = args.get("ir_sha256")
    provided_ir = raw_ir.strip() if isinstance(raw_ir, str) else ""
    if not provided_ir or provided_ir != ctx.manuscript.ir_sha256:
        stale_refused = refuse(
            "review-stale-draft",
            (
                "This review outcome could not be matched to the inspected draft, so nothing was recorded."
                if not provided_ir
                else "The saved draft changed after it was inspected, so this review outcome was not recorded."
            ),
            next=(
                "Inspect the latest saved draft first, then record the review outcome."
                if not provided_ir
                else "Inspect the latest saved draft again, then record the review outcome."
            ),
        )
        return error_result(
            "essay_review",
            "record_verdict",
            "review-stale-draft",
            str(stale_refused["reason"]),
            next_step=str(stale_refused["next"]),
            essay_id=seq_id,
            data={"stale_draft": True},
        )

    rubric_rows = _parse_review_rubric_rows(args.get("rubric_rows"), contract=ctx.contract)
    extra_findings = _parse_review_craft_findings(args.get("craft_findings"))
    revision_tickets = _parse_review_tickets(args.get("revision_tickets"))
    claim_support_notes = _parse_claim_support_notes(args.get("claim_support_notes"))

    verdict = build_review_verdict(
        ctx,
        passed=requested_passed,
        rubric_rows=rubric_rows,
        extra_craft_findings=extra_findings,
        revision_tickets=revision_tickets,
        claim_support_notes=claim_support_notes,
        examiner_summary=examiner_summary,
    )
    validate_record_verdict_completeness(
        passed=requested_passed,
        examiner_summary=examiner_summary,
        contract=ctx.contract,
        rubric_rows=rubric_rows,
        claim_support_notes=claim_support_notes,
        claim_audit_items=ctx.claim_audit_items,
    )
    sealed = record_review_verdict(seq_id, verdict, db_path=db_path)
    two_line_check = format_two_line_verification_note(ctx.gate_report, sealed, ctx.evidence)
    formatted_claim_notes = format_claim_support_notes_payload(
        sealed.claim_support_notes,
        ctx.evidence,
    )
    examiner_briefing = build_examiner_briefing(ctx.contract, sealed)
    blocker_claim_n = sum(1 for n in sealed.claim_support_notes if n.severity == "blocker")
    blocked_override = requested_passed and not sealed.passed
    if sealed.passed:
        summary = (
            f"Independent review passed for {seq_id}. "
            "Your essay is sealed and ready to compile into final Word documents."
        )
    elif blocked_override:
        if blocker_claim_n > 0 and len(ctx.gate_report.blockers) == 0:
            summary = (
                f"Independent review recorded as needs revision for {seq_id} because "
                f"{blocker_claim_n} cited sentence(s) do not match the opened paper(s)."
            )
        elif blocker_claim_n > 0:
            summary = (
                f"Independent review recorded as needs revision for {seq_id} because "
                f"{len(ctx.gate_report.blockers)} required check(s) and "
                f"{blocker_claim_n} claim-to-source mismatch(es) still need fixing."
            )
        else:
            summary = (
                f"Independent review recorded as needs revision for {seq_id} because "
                f"{len(ctx.gate_report.blockers)} required check(s) still fail."
            )
    else:
        summary = (
            f"Independent review recorded as needs revision for {seq_id} "
            f"({len(sealed.revision_tickets)} revision note(s))."
        )
    return make_result(
        tool="essay_review",
        action="record_verdict",
        ok=True,
        summary=summary,
        essay_id=seq_id,
        data={
            "verdict": sealed.to_dict(),
            "blocked_by_required_checks": blocked_override,
            "two_line_check": two_line_check,
            "claim_support_notes": formatted_claim_notes,
            "examiner_briefing": examiner_briefing,
        },
    )


def _dispatch_review_action(
    action: str,
    seq_id: str,
    args: Mapping[str, Any],
) -> types.CallToolResult:
    db_path = confine_db_path_for_sequence(seq_id, optional_db_path(args))
    if action == "inspect":
        return _action_inspect(seq_id, db_path)
    if action == "record_verdict":
        return _action_record_verdict(seq_id, db_path, args)
    return error_result(
        "essay_review",
        action,
        "unknown-action",
        "Choose a review action: inspect or record_verdict.",
        essay_id=seq_id,
    )


def handle_review(args: Mapping[str, Any]) -> types.CallToolResult:
    """Handle all ``essay_review`` actions on the isolated reviewer seat (read-only manuscript inspection; verdict-only writes)."""
    action = require_str(args, "action")
    seq_id = require_str(args, "essay_id", "an essay ID")
    return run_with_camp_cite_autofetch(
        "essay_review",
        action,
        lambda: _dispatch_review_action(action, seq_id, args),
        essay_id=seq_id,
    )
