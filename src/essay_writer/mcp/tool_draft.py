"""Handler and writing-sheet helpers for the ``essay_draft`` MCP tool."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, Literal

from mcp import types

from essay_writer.domain.consistency import check_citation_safe_trim
from essay_writer.domain.ir import StudentSeedNote
from essay_writer.domain.manuscript_codec import extract_citation_anchors
from essay_writer.domain.stylometry import classify_student_seed, recommended_writing_sheet_points
from essay_writer.engine.fsm import (
    HostSliceExecutor,
    apply_micro_writing_sheet,
    commit_section,
    compute_phase,
    next_section_slice,
    require_drafting_stops,
    skip_micro_writing_sheet,
)
from essay_writer.engine.sequence_eval import evaluate_sequence
from essay_writer.mcp.common import (
    coerce_bool,
    legacy_readonly_refusal,
    make_result,
    optional_str,
    parse_visuals,
    require_str,
    store_for,
    version_archived_refusal,
)
from essay_writer.mcp.confirm_mw import (
    build_confirmation_prompt,
    stage_pending_action,
    supports_elicitation,
)
from essay_writer.mcp.transactions import resolve_staged_tx
from essay_writer.prompt_loader import UNTRUSTED_FENCE
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.word.writing_sheet import (
    create_writing_sheet_docx,
    extract_student_seed_notes,
    read_writing_sheet_docx,
)
from essay_writer.workspace.voice_profile import load_saved_stylometric_profile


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


def _parse_seed_notes_from_args(
    args: Mapping[str, Any],
    *,
    store: SequenceStore | None = None,
) -> tuple[StudentSeedNote, ...]:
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


def _default_writing_sheet_sections(store: SequenceStore) -> list[dict[str, Any]]:
    """Derive sensible section headings from saved contract/claim graph when omitted."""
    contract = store.load_contract() if store.exists() else None
    claim_graph = store.load_claim_graph() if store.exists() else None
    if contract is not None and contract.required_headings:
        return [{"heading": h} for h in contract.required_headings]
    if claim_graph is not None and claim_graph.nodes:
        seen_ids = list(dict.fromkeys(node.section_id for node in claim_graph.nodes))
        return [{"heading": sid.replace("-", " ").replace("_", " ").title()} for sid in seen_ids]
    return [
        {"heading": "Introduction"},
        {"heading": "Main Argument"},
        {"heading": "Conclusion"},
    ]


@dataclass(frozen=True, slots=True)
class _DraftContext:
    action: str
    seq_id: str
    args: Mapping[str, Any]
    store: SequenceStore
    client_capabilities: Mapping[str, Any] | None


_ARCHIVED_GUARDED_ACTIONS: Final[frozenset[str]] = frozenset(
    {
        "writing_sheet_create",
        "writing_sheet_import",
        "writing_sheet_skip",
        "next_section",
        "commit_section",
        "confirm_action",
        "discard_action",
        "acknowledge_word_count",
    }
)

_READONLY_ACTIONS: Final[frozenset[str]] = frozenset({"gates", "trim_check"})


def _action_writing_sheet_create(ctx: _DraftContext) -> types.CallToolResult:
    contract = ctx.store.load_contract() if ctx.store.exists() else None
    word_target = ctx.args.get("word_target")
    if word_target is None and contract is not None:
        word_target = contract.word_band.target_words
    rec_points = (
        recommended_writing_sheet_points(int(word_target))
        if isinstance(word_target, int) and not isinstance(word_target, bool) and word_target > 0
        else None
    )
    title_arg = optional_str(ctx.args, "title") or (
        contract.question if contract is not None else ctx.seq_id
    )
    raw_sections = ctx.args.get("sections")
    sections_arg = (
        raw_sections
        if isinstance(raw_sections, list)
        else _default_writing_sheet_sections(ctx.store)
    )
    wt_arg = word_target if isinstance(word_target, (int, str)) else None
    voice_hint = optional_str(ctx.args, "voice_hint")
    copy_to_documents = coerce_bool(ctx.args.get("copy_to_documents"), default=True)
    created = create_writing_sheet_docx(
        ctx.seq_id,
        title=title_arg,
        sections=sections_arg,
        word_target=wt_arg,
        voice_hint=voice_hint,
        dest_dir=None,
        copy_to_documents=copy_to_documents,
    )
    point_note = (
        f" Aim for about {rec_points} quick rough points." if rec_points is not None else ""
    )
    summary = (
        f"Created your 1-page Micro Writing Sheet ({created['filename']}).{point_note} "
        "Open it in Microsoft Word, jot a few rough points under each heading, save it, "
        "and let me know when you are ready to import it."
    )
    return make_result(
        tool="essay_draft",
        action=ctx.action,
        ok=True,
        summary=summary,
        essay_id=ctx.seq_id,
        phase=compute_phase(ctx.store).value if ctx.store.exists() else None,
        data={"result": created, "recommended_points": rec_points},
    )


def _action_writing_sheet_skip(ctx: _DraftContext) -> types.CallToolResult:
    reason = optional_str(ctx.args, "reason") or ""
    stage_preview = (
        coerce_bool(ctx.args.get("stage_preview"), default=False)
        or optional_str(ctx.args, "step") == "preview"
        or supports_elicitation(ctx.client_capabilities)
    )
    if stage_preview:
        preview_lines = [
            "You can skip the short Micro Writing Sheet and start drafting right away.",
            "Plain academic style checks stay active automatically even when you skip.",
        ]
        if reason:
            preview_lines.append(f"Reason: {reason}")
        pending = stage_pending_action(
            ctx.store,
            action="writing_sheet_skip",
            summary=f"Skip the Micro Writing Sheet for {ctx.seq_id} and start drafting",
            diff_preview="\n".join(preview_lines),
            payload={"kind": "writing_sheet_skip", "reason": reason},
        )
        prompt = build_confirmation_prompt(pending, ctx.client_capabilities)
        return make_result(
            tool="essay_draft",
            action=ctx.action,
            ok=True,
            summary=(
                f"Ready to skip the Micro Writing Sheet for {ctx.seq_id} and unlock drafting. "
                "Confirm to start drafting now, or cancel to fill out the writing sheet first."
            ),
            essay_id=ctx.seq_id,
            phase=compute_phase(ctx.store).value
            if ctx.store.exists()
            else "MICRO_SHEET_AND_DRAFTING",
            data={"staged": True, "tx_id": pending.tx_id, "confirmation": prompt},
        )
    status = skip_micro_writing_sheet(ctx.store, actor="student", reason=reason)
    phase = compute_phase(ctx.store).value if ctx.store.exists() else "MICRO_SHEET_AND_DRAFTING"
    return make_result(
        tool="essay_draft",
        action=ctx.action,
        ok=True,
        summary=(
            "Skipped the Micro Writing Sheet for now and unlocked section drafting. "
            "Plain academic style checks stay active automatically."
        ),
        essay_id=ctx.seq_id,
        phase=phase,
        data={"writing_sheet_status": status},
    )


def _action_writing_sheet_import(ctx: _DraftContext) -> types.CallToolResult:
    notes = _parse_seed_notes_from_args(ctx.args, store=ctx.store)
    extracted_meta: dict[str, Any] | None = None
    if not notes and not any(
        ctx.args.get(k) is not None for k in ("seed_notes", "markdown", "sections")
    ):
        source_path = optional_str(ctx.args, "source_path")
        chosen_path, extracted, notes = read_writing_sheet_docx(
            ctx.seq_id,
            source_path=source_path,
            base_dir=None,
        )
        extracted_meta = {
            "source_file": chosen_path.name,
            "title": extracted.get("title"),
            "total_words": extracted.get("total_words", 0),
            "section_count": len(extracted.get("sections", ())),
        }

    if not notes:
        raise ValueError(
            "No student notes were found to import. Add at least one rough bullet or sentence."
        )

    profile, saved_ms = apply_micro_writing_sheet(
        ctx.store,
        notes,
        baseline_profile=load_saved_stylometric_profile(),
        actor="student",
    )
    phase = compute_phase(ctx.store).value
    return make_result(
        tool="essay_draft",
        action=ctx.action,
        ok=True,
        summary=(
            f"Imported {len(notes)} writing-sheet point(s) as your live voice anchor. "
            "We will keep your wording natural and match this tone across the rest of the essay."
        ),
        essay_id=ctx.seq_id,
        phase=phase,
        data={
            "imported_count": len(notes),
            "writing_sheet_status": ctx.store.get_writing_sheet_status(),
            "stylometric_profile": profile.to_dict(),
            "manuscript_revision": saved_ms.revision,
            "ir_sha256": saved_ms.ir_sha256,
            "writing_sheet": extracted_meta,
        },
    )


def _action_next_section(ctx: _DraftContext) -> types.CallToolResult:
    section_id = optional_str(ctx.args, "section_id")
    sec_slice = next_section_slice(ctx.store, section_id=section_id)
    brief_text = HostSliceExecutor().draft_section(sec_slice)
    slice_dict = sec_slice.to_dict()
    phase = compute_phase(ctx.store).value
    return make_result(
        tool="essay_draft",
        action=ctx.action,
        ok=True,
        summary=(
            f"Ready to draft section '{sec_slice.heading}' "
            f"(about {sec_slice.target_words} words, {len(sec_slice.claims)} claim(s), "
            f"{len(sec_slice.evidence)} verified source(s))."
        ),
        essay_id=ctx.seq_id,
        phase=phase,
        data={
            "section_slice": slice_dict,
            "anchored_evidence": slice_dict["anchored_evidence"],
            "slice_brief": brief_text,
            "untrusted": True,
            "untrusted_notice": UNTRUSTED_FENCE,
        },
    )


def _action_commit_section(ctx: _DraftContext) -> types.CallToolResult:
    section_id = require_str(ctx.args, "section_id", "a section ID")
    heading = require_str(ctx.args, "heading", "a section heading")
    body_markdown = require_str(ctx.args, "body_markdown", "the section draft text")
    actor = optional_str(ctx.args, "actor") or "assistant"
    heading_locked = coerce_bool(ctx.args.get("heading_locked"), default=False)
    visuals = parse_visuals(ctx.args.get("visuals"))
    title = optional_str(ctx.args, "title")
    diff_summary = optional_str(ctx.args, "summary") or f"Update section '{heading}'"
    wc_ack = ctx.args.get("word_count_acknowledged")
    wc_ack_opt = wc_ack if isinstance(wc_ack, bool) else None

    stage_preview = coerce_bool(ctx.args.get("stage_preview"), default=False) or (
        optional_str(ctx.args, "step") == "preview"
    )
    if stage_preview:
        require_drafting_stops(ctx.store)
        payload: dict[str, Any] = {
            "kind": "commit_section",
            "section_id": section_id,
            "heading": heading,
            "body_markdown": body_markdown,
            "actor": actor,
            "visuals": [v.to_dict() for v in visuals],
            "heading_locked": heading_locked,
            "title": title,
            "summary": diff_summary,
            "word_count_acknowledged": wc_ack_opt,
        }
        pending = stage_pending_action(
            ctx.store,
            action="commit_section",
            summary=diff_summary,
            diff_preview=body_markdown[:500],
            payload=payload,
        )
        prompt = build_confirmation_prompt(pending, ctx.client_capabilities)
        return make_result(
            tool="essay_draft",
            action=ctx.action,
            ok=True,
            summary=(f"Preview saved for '{heading}'. Confirm to apply it or discard to cancel."),
            essay_id=ctx.seq_id,
            phase=compute_phase(ctx.store).value,
            data={"staged": True, "tx_id": pending.tx_id, "confirmation": prompt},
        )

    commit_res = commit_section(
        ctx.store,
        section_id,
        heading,
        body_markdown,
        actor=actor,  # type: ignore[arg-type]
        visuals=visuals,
        heading_locked=heading_locked,
        title=title,
        summary=diff_summary,
        word_count_acknowledged=wc_ack_opt,
    )
    blockers_n = len(commit_res.gate_report.blockers)
    highlights_n = len(commit_res.polish_highlights)
    if blockers_n > 0:
        summary = (
            f"Saved draft of '{heading}' (body: {commit_res.gate_report.word_count} words, awaiting your review). "
            f"{blockers_n} required check(s) need fixing before independent review."
        )
    elif highlights_n > 0:
        summary = (
            f"Saved draft of '{heading}' (body: {commit_res.gate_report.word_count} words, awaiting your review). "
            f"All required checks passed, with {highlights_n} optional polish suggestion(s)."
        )
    else:
        summary = (
            f"Saved draft of '{heading}' (body: {commit_res.gate_report.word_count} words, awaiting your review). "
            "All required checks passed cleanly."
        )
    commit_dict = commit_res.to_dict()
    return make_result(
        tool="essay_draft",
        action=ctx.action,
        ok=True,
        summary=summary,
        essay_id=ctx.seq_id,
        phase=commit_res.phase.value,
        data={
            "staged": False,
            "revision": commit_res.manuscript.revision,
            "ir_sha256": commit_res.manuscript.ir_sha256,
            "draft_status": commit_res.draft_status,
            "student_approved": commit_res.student_approved,
            "actor": commit_res.actor,
            "gate_report": commit_dict["gate_report"],
            "polish_highlights": commit_dict["polish_highlights"],
            "unanchored_citation_notes": commit_dict["unanchored_citation_notes"],
        },
    )


def _action_acknowledge_word_count(ctx: _DraftContext) -> types.CallToolResult:
    acked_sha = ctx.store.acknowledge_word_count(actor="student")
    phase = compute_phase(ctx.store).value
    return make_result(
        tool="essay_draft",
        action=ctx.action,
        ok=True,
        summary=(
            "Noted that you accept the current word count for this draft. "
            "This choice stays saved even if you close the app and return later."
        ),
        essay_id=ctx.seq_id,
        phase=phase,
        data={"word_count_acknowledged": True, "ir_sha256": acked_sha},
    )


def _action_gates(ctx: _DraftContext) -> types.CallToolResult:
    wc_ack = ctx.args.get("word_count_acknowledged")
    explicit_wc_ack = wc_ack if isinstance(wc_ack, bool) else None
    evaluation = evaluate_sequence(
        ctx.store,
        word_count_acknowledged=explicit_wc_ack,
    )
    if evaluation.manuscript is None or evaluation.gate_report is None:
        raise ValueError("No draft has been saved yet. Draft at least one section first.")
    report = evaluation.gate_report
    if report.passed:
        summary = (
            f"All required checks passed ({report.word_count} body words, "
            f"{len(report.cited_ids)} cited source(s), "
            f"{len(report.polish_highlights)} polish suggestion(s))."
        )
    else:
        first_msg = report.blockers[0].message if report.blockers else "Check failed."
        summary = f"{len(report.blockers)} required check(s) still need fixing: {first_msg}"
    return make_result(
        tool="essay_draft",
        action=ctx.action,
        ok=True,
        summary=summary,
        essay_id=ctx.seq_id,
        phase=compute_phase(
            ctx.store,
            word_count_acknowledged=evaluation.word_count_acknowledged,
            evaluation=evaluation,
        ).value,
        data={"gate_report": report.to_dict()},
    )


def _action_trim_check(ctx: _DraftContext) -> types.CallToolResult:
    section_id = require_str(ctx.args, "section_id", "a section ID")
    raw_candidate = ctx.args.get("body_markdown")
    if not isinstance(raw_candidate, str):
        raise ValueError(
            "Please provide the candidate trimmed section text (body_markdown) to check."
        )
    if not ctx.store.exists():
        return make_result(
            tool="essay_draft",
            action=ctx.action,
            ok=False,
            error_code="missing-sequence",
            summary=(
                f"No saved essay record exists yet for {ctx.seq_id}. "
                "Save a section draft before running a trim check."
            ),
            essay_id=ctx.seq_id,
            phase="INGEST_CONTRACT",
        )
    manuscript = ctx.store.load_latest_manuscript()
    if manuscript is None:
        return make_result(
            tool="essay_draft",
            action=ctx.action,
            ok=False,
            error_code="missing-manuscript",
            summary="No draft has been saved yet. Save a section before running a trim check.",
            essay_id=ctx.seq_id,
            phase=compute_phase(ctx.store).value,
        )
    section = next((sec for sec in manuscript.sections if sec.section_id == section_id), None)
    if section is None:
        return make_result(
            tool="essay_draft",
            action=ctx.action,
            ok=False,
            error_code="not-found",
            summary=f"Section '{section_id}' does not exist in the saved draft yet.",
            essay_id=ctx.seq_id,
            phase=compute_phase(ctx.store).value,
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
        action=ctx.action,
        ok=True,
        summary=str(trim_report["summary"]),
        essay_id=ctx.seq_id,
        phase=compute_phase(ctx.store).value,
        data={
            "section_id": section.section_id,
            "heading": section.heading,
            "version_archived": ctx.store.is_version_archived(),
            **trim_report,
        },
    )


_ACTION_HANDLERS: Final[dict[str, Callable[[_DraftContext], types.CallToolResult]]] = {
    "writing_sheet_create": _action_writing_sheet_create,
    "writing_sheet_skip": _action_writing_sheet_skip,
    "writing_sheet_import": _action_writing_sheet_import,
    "next_section": _action_next_section,
    "commit_section": _action_commit_section,
    "acknowledge_word_count": _action_acknowledge_word_count,
    "gates": _action_gates,
    "trim_check": _action_trim_check,
}


def handle_draft(
    args: Mapping[str, Any],
    *,
    client_capabilities: Mapping[str, Any] | None = None,
    essay_project_delete_fn: Callable[..., Mapping[str, Any]] | None = None,
) -> types.CallToolResult:
    """Handle all ``essay_draft`` actions."""
    action = require_str(args, "action")
    seq_id = require_str(args, "essay_id", "an essay ID")
    refused = legacy_readonly_refusal("essay_draft", action, seq_id, args)
    if refused is not None:
        return refused
    if action in {"confirm_action", "discard_action"}:
        tx_id_opt = optional_str(args, "tx_id")
        if tx_id_opt is None:
            archived_refused = version_archived_refusal("essay_draft", action, seq_id, args)
            if archived_refused is not None:
                return archived_refused
            tx_id = require_str(args, "tx_id", "a saved preview ID")
        else:
            tx_id = tx_id_opt
        decision: Literal["confirm", "discard"] = (
            "confirm" if action == "confirm_action" else "discard"
        )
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
    if action in _ARCHIVED_GUARDED_ACTIONS:
        archived_refused = version_archived_refusal("essay_draft", action, seq_id, args)
        if archived_refused is not None:
            return archived_refused
    store = store_for(seq_id, args, read_only=(action in _READONLY_ACTIONS))

    handler = _ACTION_HANDLERS.get(action)
    if handler is None:
        return make_result(
            tool="essay_draft",
            action=action,
            ok=False,
            error_code="unknown-action",
            summary=(
                "Choose a drafting action: writing_sheet_create, writing_sheet_import, "
                "writing_sheet_skip, next_section, commit_section, confirm_action, "
                "discard_action, acknowledge_word_count, gates, or trim_check."
            ),
            essay_id=seq_id,
        )
    ctx = _DraftContext(
        action=action,
        seq_id=seq_id,
        args=args,
        store=store,
        client_capabilities=client_capabilities,
    )
    return handler(ctx)
