"""Handler and review parsing helpers for the isolated ``essay_review`` MCP tool."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from mcp import types

from essay_writer.domain.ir import (
    AssignmentContract,
    GateFinding,
    RevisionTicket,
    RubricRow,
)
from essay_writer.engine.reviewer import (
    build_review_verdict,
    inspect_for_review,
    record_review_verdict,
)
from essay_writer.mcp.common import (
    legacy_readonly_refusal,
    make_result,
    optional_db_path,
    parse_rubric_row,
    require_str,
    version_archived_refusal,
)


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
            if "message" not in normalized:
                for alias in ("note", "finding", "text", "comment"):
                    val = normalized.get(alias)
                    if isinstance(val, str) and val.strip():
                        normalized["message"] = val.strip()
                        break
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
        ("score", "Score"),
        ("status", "Status"),
        ("evidence", "Evidence"),
        ("feedback", "Feedback"),
        ("assessment", "Assessment"),
        ("comments", "Comments"),
    )
    for idx, item in enumerate(raw_rubric):
        if not isinstance(item, Mapping):
            raise ValueError(
                f"rubric_rows[{idx}] must be an object with 'criterion', got {type(item).__name__}."
            )
        normalized = dict(item)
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


def handle_review(args: Mapping[str, Any]) -> types.CallToolResult:
    """Handle all ``essay_review`` actions on the isolated read-only reviewer seat."""
    action = require_str(args, "action")
    seq_id = require_str(args, "essay_id", "an essay ID")
    refused = legacy_readonly_refusal("essay_review", action, seq_id, args)
    if refused is not None:
        return refused
    db_path = optional_db_path(args)
    wc_ack = args.get("word_count_acknowledged")
    wc_ack_opt = wc_ack if isinstance(wc_ack, bool) else None

    if action == "inspect":
        ctx = inspect_for_review(
            seq_id,
            db_path=db_path,
            word_count_acknowledged=wc_ack_opt,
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
                f"Inspected {seq_id} ({ctx.gate_report.word_count} words). "
                f"All required checks pass ({advisories_n} style/voice advisory note(s)). "
                "Ready to record your independent review verdict."
            )
        return make_result(
            tool="essay_review",
            action=action,
            ok=True,
            summary=summary,
            essay_id=ctx.essay_id,
            data={
                "review_context": ctx.to_dict(),
                "ir_sha256": ctx.manuscript.ir_sha256,
                "can_pass": blockers_n == 0,
            },
        )

    if action == "record_verdict":
        archived_refused = version_archived_refusal("essay_review", action, seq_id, args)
        if archived_refused is not None:
            return archived_refused
        if not isinstance(args.get("passed"), bool):
            raise ValueError(
                "Please specify passed as true or false when recording a review verdict."
            )
        requested_passed = bool(args["passed"])
        ctx = inspect_for_review(
            seq_id,
            db_path=db_path,
            word_count_acknowledged=wc_ack_opt,
        )

        rubric_rows = _parse_review_rubric_rows(args.get("rubric_rows"), contract=ctx.contract)
        extra_findings = _parse_review_craft_findings(args.get("craft_findings"))
        revision_tickets = _parse_review_tickets(args.get("revision_tickets"))

        verdict = build_review_verdict(
            ctx,
            passed=requested_passed,
            rubric_rows=rubric_rows,
            extra_craft_findings=extra_findings,
            revision_tickets=revision_tickets,
        )
        sealed = record_review_verdict(seq_id, verdict, db_path=db_path)
        blocked_override = requested_passed and not sealed.passed
        if sealed.passed:
            summary = (
                f"Independent review passed for {seq_id}. "
                "Your essay is sealed and ready to compile into final Word documents."
            )
        elif blocked_override:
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
            action=action,
            ok=True,
            summary=summary,
            essay_id=seq_id,
            data={
                "verdict": sealed.to_dict(),
                "blocked_by_required_checks": blocked_override,
            },
        )

    return make_result(
        tool="essay_review",
        action=action,
        ok=False,
        error_code="unknown-action",
        summary="Choose a review action: inspect or record_verdict.",
        essay_id=seq_id,
    )
