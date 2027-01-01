"""Stop 3 Micro Writing Sheet parsing, staging, and confirmed-import helpers."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from mcp import types

from essay_writer.domain.ir import ClaimGraph, StudentSeedNote
from essay_writer.domain.manuscript_codec import extract_citation_anchors
from essay_writer.domain.stylometry import classify_student_seed
from essay_writer.engine.fsm import (
    WorkflowGateError,
    apply_micro_writing_sheet,
    compute_phase,
)
from essay_writer.mcp.action_helpers import staged_preview_result
from essay_writer.mcp.common import optional_str
from essay_writer.mcp.confirm_mw import stage_pending_action
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.word.writing_sheet import extract_student_seed_notes
from essay_writer.workspace.voice_profile import load_saved_stylometric_profile

_INLINE_ARG_KEYS: tuple[str, ...] = ("seed_notes", "markdown", "sections")


def default_writing_sheet_sections(store: SequenceStore) -> list[dict[str, Any]]:
    """Derive sensible section headings (with saved guide paragraphs) when omitted."""
    store_exists = store.exists()
    contract = store.load_contract() if store_exists else None
    claim_graph = store.load_claim_graph() if store_exists else None
    saved_guides = store.load_writing_sheet_guides() if store_exists else {}
    if contract is not None and contract.required_headings:
        heading_map = _heading_to_section_id_map(store) if saved_guides else {}
        sections_out: list[dict[str, Any]] = []
        for heading in contract.required_headings:
            entry: dict[str, Any] = {"heading": heading}
            sid = heading_map.get(_normalize_heading_key(heading)) or _slugify_section_heading(
                heading, ""
            )
            if sid and (guide := saved_guides.get(sid)):
                entry["guide_paragraph"] = guide
            sections_out.append(entry)
        return sections_out
    if claim_graph is not None and claim_graph.nodes:
        seen_ids = list(dict.fromkeys(node.section_id for node in claim_graph.nodes))
        sections_out = []
        for sid in seen_ids:
            entry = {"heading": sid.replace("-", " ").replace("_", " ").title()}
            if guide := saved_guides.get(sid):
                entry["guide_paragraph"] = guide
            sections_out.append(entry)
        return sections_out
    return [
        {"heading": "Introduction"},
        {"heading": "Main Argument"},
        {"heading": "Conclusion"},
    ]


def extract_section_guides_for_graph(
    raw_guides: object,
    valid_section_ids: set[str],
) -> dict[str, str]:
    """Extract guide paragraphs matching ``valid_section_ids`` from mapping or list-of-objects input."""
    extracted: dict[str, str] = {}
    if isinstance(raw_guides, Mapping):
        for raw_sid, raw_text in raw_guides.items():
            if not isinstance(raw_sid, str) or not isinstance(raw_text, str):
                continue
            sid = raw_sid.strip()
            text = raw_text.strip()
            if sid in valid_section_ids and text:
                extracted[sid] = text
        return extracted
    if isinstance(raw_guides, Sequence) and not isinstance(raw_guides, (str, bytes)):
        for item in raw_guides:
            if not isinstance(item, Mapping):
                continue
            raw_sid = item.get("section_id")
            if not isinstance(raw_sid, str):
                continue
            sid = raw_sid.strip()
            if sid not in valid_section_ids:
                continue
            for key in ("guide_paragraph", "draft_paragraph", "guide", "text"):
                val = item.get(key)
                if isinstance(val, str) and val.strip():
                    extracted[sid] = val.strip()
                    break
    return extracted


def persist_claim_graph_with_guides(
    store: SequenceStore,
    graph: ClaimGraph,
    raw_guides: object,
) -> dict[str, str]:
    """Save ``graph`` and persist/prune plan-aligned Writing Sheet guide paragraphs."""
    store.save_claim_graph(graph, actor="assistant")
    if raw_guides is None:
        return store.load_writing_sheet_guides()
    valid_ids = {node.section_id for node in graph.nodes if node.section_id}
    filtered = extract_section_guides_for_graph(raw_guides, valid_ids)
    return store.save_writing_sheet_guides(filtered, actor="assistant")


def _extract_guides_from_sheet_sections(
    store: SequenceStore,
    sections: Sequence[Any],
) -> dict[str, str]:
    heading_map = _heading_to_section_id_map(store)
    extracted: dict[str, str] = {}
    for item in sections:
        if not isinstance(item, Mapping):
            continue
        guide_text = ""
        for key in ("guide_paragraph", "draft_paragraph"):
            val = item.get(key)
            if isinstance(val, str) and val.strip():
                guide_text = val.strip()
                break
        if not guide_text:
            continue
        raw_sid = item.get("section_id")
        sid = ""
        if isinstance(raw_sid, str) and raw_sid.strip():
            sid = raw_sid.strip()
        else:
            raw_heading = item.get("heading") or item.get("title") or item.get("name")
            if isinstance(raw_heading, str) and raw_heading.strip():
                sid = heading_map.get(_normalize_heading_key(raw_heading), "")
        if sid:
            extracted[sid] = guide_text
    return extracted


def resolve_writing_sheet_create_sections(
    store: SequenceStore,
    raw_sections: object,
) -> list[dict[str, Any]]:
    """Resolve sections for ``writing_sheet_create``, syncing explicit guide paragraphs to SQLite."""
    if isinstance(raw_sections, list):
        if store.exists():
            extracted = _extract_guides_from_sheet_sections(store, raw_sections)
            if extracted:
                merged = {**store.load_writing_sheet_guides(), **extracted}
                store.save_writing_sheet_guides(merged, actor="assistant")
        return raw_sections
    return default_writing_sheet_sections(store)


def has_inline_writing_sheet_args(args: Mapping[str, Any]) -> bool:
    """Return True when the caller supplied inline writing-sheet content rather than reading Word."""
    return any(args.get(k) is not None for k in _INLINE_ARG_KEYS)


def _slugify_section_heading(heading: str, fallback: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", heading.strip().casefold()).strip("-")
    return slug or fallback


def _append_seed_note(
    parsed: list[StudentSeedNote],
    *,
    sec_id: str,
    text: str,
    note_id: str | None = None,
) -> None:
    cleaned = text.strip()
    if not cleaned:
        return
    kind = classify_student_seed(cleaned)
    anchors = extract_citation_anchors(cleaned)
    cids = tuple(dict.fromkeys(a.source_id for a in anchors))
    seq_num = len(parsed) + 1
    parsed.append(
        StudentSeedNote(
            note_id=note_id or f"{sec_id}.note-{seq_num}",
            section_id=sec_id,
            kind=kind,
            raw_text=cleaned,
            citation_ids=cids,
        )
    )


def _normalize_heading_key(text: str) -> str:
    cleaned = re.sub(r"^(?:sec|section)[-_ ]+", "", text.strip(), flags=re.IGNORECASE)
    cleaned = re.sub(r"[^a-z0-9]+", " ", cleaned.casefold())
    return " ".join(cleaned.split())


def _heading_to_section_id_map(store: SequenceStore | None) -> dict[str, str]:
    if store is None or not store.exists():
        return {}
    contract = store.load_contract()
    claim_graph = store.load_claim_graph()
    manuscript = store.load_latest_manuscript()
    mapping: dict[str, str] = {}

    planned_ids = (
        tuple(dict.fromkeys(node.section_id for node in claim_graph.nodes))
        if claim_graph is not None
        else ()
    )
    req_headings = contract.required_headings if contract is not None else ()
    for idx, sid in enumerate(planned_ids):
        sid_key = _normalize_heading_key(sid)
        if sid_key:
            mapping.setdefault(sid_key, sid)
        matched_heading: str | None = None
        for req in req_headings:
            if _normalize_heading_key(req) == sid_key:
                matched_heading = req
                break
        if matched_heading is None and idx < len(req_headings):
            matched_heading = req_headings[idx]
        if matched_heading:
            h_key = _normalize_heading_key(matched_heading)
            if h_key:
                mapping[h_key] = sid

    if manuscript is not None:
        for sec in manuscript.sections:
            sec_key = _normalize_heading_key(sec.heading)
            if sec_key:
                mapping[sec_key] = sec.section_id
            sid_key = _normalize_heading_key(sec.section_id)
            if sid_key:
                mapping.setdefault(sid_key, sec.section_id)

    return mapping


def parse_seed_notes_from_args(
    args: Mapping[str, Any],
    *,
    store: SequenceStore | None = None,
) -> tuple[StudentSeedNote, ...]:
    """Parse inline ``seed_notes``, ``markdown``, or ``sections`` into typed seed notes."""
    raw_notes = args.get("seed_notes")
    if isinstance(raw_notes, Sequence) and not isinstance(raw_notes, (str, bytes)):
        heading_map = _heading_to_section_id_map(store)
        parsed: list[StudentSeedNote] = []
        for idx, item in enumerate(raw_notes, start=1):
            if isinstance(item, str):
                _append_seed_note(parsed, sec_id=f"sec-{idx}", text=item)
                continue
            if not isinstance(item, Mapping):
                continue
            if {"note_id", "section_id", "kind", "raw_text"} <= set(item.keys()):
                parsed.append(StudentSeedNote.from_dict(item))
                continue

            raw_sec = item.get("section_id")
            raw_heading = item.get("heading")
            if isinstance(raw_sec, str) and raw_sec.strip():
                sec_id = raw_sec.strip()
            elif isinstance(raw_heading, str) and raw_heading.strip():
                resolved_sid = heading_map.get(_normalize_heading_key(raw_heading))
                sec_id = resolved_sid or _slugify_section_heading(raw_heading, f"sec-{idx}")
            else:
                sec_id = f"sec-{idx}"

            explicit_note_id = (
                str(item["note_id"]).strip()
                if isinstance(item.get("note_id"), str) and item["note_id"].strip()
                else None
            )
            single_text = ""
            for key in ("raw_text", "text", "note", "bullet"):
                val = item.get(key)
                if isinstance(val, str) and val.strip():
                    single_text = val.strip()
                    break
            if single_text:
                _append_seed_note(parsed, sec_id=sec_id, text=single_text, note_id=explicit_note_id)

            for list_key in ("notes", "bullets", "points"):
                raw_list = item.get(list_key)
                if isinstance(raw_list, str) and raw_list.strip():
                    _append_seed_note(parsed, sec_id=sec_id, text=raw_list)
                elif isinstance(raw_list, Sequence) and not isinstance(raw_list, (str, bytes)):
                    for entry in raw_list:
                        if isinstance(entry, str) and entry.strip():
                            _append_seed_note(parsed, sec_id=sec_id, text=entry)
        if parsed:
            return tuple(parsed)

    raw_md = optional_str(args, "markdown")
    if raw_md:
        return extract_student_seed_notes(raw_md)

    raw_sections = args.get("sections")
    if isinstance(raw_sections, Sequence) and not isinstance(raw_sections, (str, bytes)):
        return extract_student_seed_notes(raw_sections)

    return ()


def build_writing_sheet_preview(
    seq_id: str,
    notes: Sequence[StudentSeedNote],
) -> tuple[str, str]:
    """Build a concise student-facing summary and preview for inline writing-sheet import."""
    count = len(notes)
    summary = f"Import {count} writing-sheet note(s) for {seq_id}"
    preview_lines = [f"- [{note.section_id}] {note.raw_text.strip()[:140]}" for note in notes[:6]]
    if count > 6:
        preview_lines.append(f"... and {count - 6} more note(s).")
    return summary, "\n".join(preview_lines)


def stage_writing_sheet_import(
    store: SequenceStore,
    *,
    seq_id: str,
    notes: Sequence[StudentSeedNote],
    client_capabilities: Mapping[str, Any] | None,
) -> types.CallToolResult:
    """Stage a durable ``pending_tx`` for inline ``writing_sheet_import`` confirmation."""
    summary, diff_preview = build_writing_sheet_preview(seq_id, notes)
    pending = stage_pending_action(
        store,
        action="writing_sheet_import",
        summary=summary,
        diff_preview=diff_preview,
        payload={
            "kind": "writing_sheet_import",
            "plan_sha256": store.current_plan_sha256(),
            "notes": [note.to_dict() for note in notes],
        },
    )
    return staged_preview_result(
        pending,
        tool="essay_draft",
        action="writing_sheet_import",
        summary=(
            f"Ready to import {len(notes)} writing-sheet note(s) for {seq_id}. "
            "Confirm to save these notes as your voice anchor, or discard to cancel."
        ),
        essay_id=seq_id,
        phase=compute_phase(store).value if store.exists() else "MICRO_SHEET_AND_DRAFTING",
        client_capabilities=client_capabilities,
        extra_data={"imported_count": len(notes)},
    )


def stage_writing_sheet_skip(
    store: SequenceStore,
    *,
    tool: str,
    action: str,
    seq_id: str,
    plan_sha256: str | None,
    reason: str,
    phase: str | None,
    client_capabilities: Mapping[str, Any] | None,
) -> types.CallToolResult:
    """Stage a durable ``pending_tx`` for ``writing_sheet_skip`` confirmation."""
    preview_lines = [
        "You can skip the short Micro Writing Sheet and start drafting right away.",
        "Plain academic style checks stay active automatically even when you skip.",
    ]
    if reason:
        preview_lines.append(f"Reason: {reason}")
    pending = stage_pending_action(
        store,
        action="writing_sheet_skip",
        summary=f"Skip the Micro Writing Sheet for {seq_id} and start drafting",
        diff_preview="\n".join(preview_lines),
        payload={
            "kind": "writing_sheet_skip",
            "plan_sha256": plan_sha256,
            "reason": reason,
        },
    )
    return staged_preview_result(
        pending,
        tool=tool,
        action=action,
        summary=(
            f"Ready to skip the Micro Writing Sheet for {seq_id} and unlock drafting. "
            "Confirm to start drafting now, or cancel to fill out the writing sheet first."
        ),
        essay_id=seq_id,
        phase=phase,
        client_capabilities=client_capabilities,
    )


def require_plan_approved_for_sheet(store: SequenceStore, action_verb: str) -> str:
    """Require an approved current plan before writing-sheet import or skip and return its SHA."""
    plan_sha = store.current_plan_sha256() if store.exists() else None
    if not plan_sha or not store.is_plan_approved():
        raise WorkflowGateError(
            "plan-approval-required",
            f"Approve your essay plan first before {action_verb}.",
            next_step=(
                "Review and approve your assignment summary and section argument plan, "
                f"then try {action_verb} again."
            ),
        )
    return plan_sha


def verify_writing_sheet_plan(
    store: SequenceStore,
    payload: Mapping[str, Any],
    *,
    retry_action: str,
    tx_id: str | None = None,
) -> None:
    """Verify plan approval and ``plan_sha256`` binding before confirming a writing-sheet action."""
    raw_plan_sha = payload.get("plan_sha256")
    expected_plan_sha = raw_plan_sha.strip() if isinstance(raw_plan_sha, str) else ""
    current_plan_sha = store.current_plan_sha256() if store.exists() else None
    if (
        not store.exists()
        or not store.is_plan_approved()
        or not expected_plan_sha
        or current_plan_sha is None
        or current_plan_sha != expected_plan_sha
    ):
        if tx_id and store.exists() and not store.is_version_archived():
            store.discard_pending_tx(tx_id)
        raise WorkflowGateError(
            "plan-approval-required",
            (
                "Your assignment summary or argument plan is unapproved or changed after this "
                f"writing-sheet preview was created. Review and approve the plan, then {retry_action} again."
            ),
            next_step=(
                "Review and approve your assignment summary and section argument plan, "
                f"then {retry_action} again."
            ),
        )


def execute_writing_sheet_import(
    store: SequenceStore,
    payload: Mapping[str, Any],
    *,
    tx_id: str | None = None,
) -> dict[str, Any]:
    """Confirm and apply a staged inline ``writing_sheet_import`` payload."""
    verify_writing_sheet_plan(store, payload, retry_action="import your notes", tx_id=tx_id)
    raw_notes = payload.get("notes")
    if not isinstance(raw_notes, Sequence) or isinstance(raw_notes, (str, bytes)):
        raise ValueError("Staged writing-sheet notes are missing or invalid.")
    notes = tuple(
        StudentSeedNote.from_dict(item) for item in raw_notes if isinstance(item, Mapping)
    )
    if not notes:
        raise ValueError(
            "No student notes were found to import. Add at least one short writing note or sentence."
        )
    profile, saved_ms = apply_micro_writing_sheet(
        store,
        notes,
        baseline_profile=load_saved_stylometric_profile(),
        actor="student",
    )
    return {
        "imported_count": len(notes),
        "writing_sheet_status": store.get_writing_sheet_status(),
        "stylometric_profile": profile.to_dict(),
        "manuscript_revision": saved_ms.revision,
        "ir_sha256": saved_ms.ir_sha256,
        "phase": compute_phase(store).value,
    }
