"""Trim-check and staged-preview confirmation helpers for the ``essay_draft`` MCP tool."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, Literal

from mcp import types

from essay_writer.domain.consistency import check_citation_safe_trim
from essay_writer.engine.fsm import compute_phase
from essay_writer.mcp.common import (
    error_result,
    make_result,
    optional_str,
    require_str,
    version_archived_refusal,
)
from essay_writer.mcp.elicitation import supports_elicitation
from essay_writer.mcp.transactions import resolve_staged_tx
from essay_writer.mcp.tx_fallback import is_chat_fallback
from essay_writer.store.sequence_db import SequenceStore


def run_trim_check_action(
    store: SequenceStore,
    *,
    action: str,
    seq_id: str,
    args: Mapping[str, Any],
) -> types.CallToolResult:
    """Run citation-safe trim verification for a single saved manuscript section."""
    section_id = require_str(args, "section_id", "a section ID")
    raw_candidate = args.get("body_markdown")
    if not isinstance(raw_candidate, str):
        raise ValueError(
            "Please provide the candidate trimmed section text (body_markdown) to check."
        )
    if not store.exists():
        return error_result(
            "essay_draft",
            action,
            "missing-sequence",
            (
                f"No saved essay record exists yet for {seq_id}. "
                "Save a section draft before running a trim check."
            ),
            essay_id=seq_id,
            phase="INGEST_CONTRACT",
        )
    manuscript = store.load_latest_manuscript()
    if manuscript is None:
        return error_result(
            "essay_draft",
            action,
            "missing-manuscript",
            "No draft has been saved yet. Save a section before running a trim check.",
            essay_id=seq_id,
            phase=compute_phase(store).value,
        )
    section = next((sec for sec in manuscript.sections if sec.section_id == section_id), None)
    if section is None:
        return error_result(
            "essay_draft",
            action,
            "not-found",
            f"Section '{section_id}' does not exist in the saved draft yet.",
            essay_id=seq_id,
            phase=compute_phase(store).value,
            data={"available_section_ids": [sec.section_id for sec in manuscript.sections]},
        )
    original_markdown = "\n\n".join(
        " ".join(unit.text.strip() for unit in para if unit.text.strip())
        for para in section.paragraphs
        if para
    )
    trim_report = check_citation_safe_trim(original_markdown, raw_candidate)
    return make_result(
        tool="essay_draft",
        action=action,
        ok=True,
        summary=str(trim_report["summary"]),
        essay_id=seq_id,
        phase=compute_phase(store).value,
        data={
            "section_id": section.section_id,
            "heading": section.heading,
            "version_archived": store.is_version_archived(),
            **trim_report,
        },
    )


def resolve_draft_confirmation_action(
    *,
    action: str,
    seq_id: str,
    args: Mapping[str, Any],
    client_capabilities: Mapping[str, Any] | None,
    essay_project_delete_fn: Callable[..., Mapping[str, Any]] | None,
) -> types.CallToolResult:
    """Resolve ``confirm_action`` or ``discard_action`` with archive and elicitation guards."""
    tx_id_opt = optional_str(args, "tx_id")
    if tx_id_opt is None:
        archived_refused = version_archived_refusal("essay_draft", action, seq_id, args)
        if archived_refused is not None:
            return archived_refused
        tx_id = require_str(args, "tx_id", "a saved preview ID")
    else:
        tx_id = tx_id_opt
    if (
        action == "confirm_action"
        and supports_elicitation(client_capabilities)
        and not is_chat_fallback(tx_id)
    ):
        return error_result(
            "essay_draft",
            action,
            "elicitation-required",
            (
                "This host supports native confirmation popups, so this preview must be "
                "confirmed in the popup instead of through confirm_action."
            ),
            next_step=(
                "Confirm or cancel in the native confirmation popup. Only use confirm_action "
                "when the popup could not be shown and the preview entered chat fallback."
            ),
            essay_id=seq_id,
        )
    decision: Literal["confirm", "discard"] = "confirm" if action == "confirm_action" else "discard"
    return resolve_staged_tx(
        tool="essay_draft",
        action=action,
        essay_id=seq_id,
        tx_id=tx_id,
        decision=decision,
        args=args,
        tx_kind="auto",
        essay_project_delete_fn=essay_project_delete_fn,
    )
