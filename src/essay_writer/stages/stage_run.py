"""Tracking note for each writing stage.

The note lives at Essay-writer/<module>/versions/<n>/tracking/<stage>.md.
It is that stage's guidance. Draft writes the working note and does not
advance. A card pick saves the final look in the same file, then
tracking/stage.json moves to the next stage. Stage 5 stores on the
draft and starts stage 6 when the north-star gate passes and the look
is the report or essay argument. A failed gate does not store. Stage 10
does not submit.

After critical review is saved and before stage 5 is saved, stages 2 and 3
may be saved again. Stage 2 is only for a broken lock. A plan change
stays on stage 3. The first draft waits until that save. A broken
lock is saved on stage 2, then the plan is saved again on stage 3.

Grok Bot and Grok Build both read the path and the rules from
essay_writer.stages.stage_llm.stage_settings. Only the stage state layer writes it.
The note and the progress record fields that name it are one commit under the
stage lock. A confirm clears waiting_stage and waiting_digest. It does not
assign the next stage's card, and a missing card does not roll the save back.
Stage 5 and the last stage name an advance with no card. A newer current
or saved list is left in place.

This module is the stage orchestrator. The helpers it keeps are named in
`ARCHITECTURE.md`, not here.
"""

from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path
from typing import Annotated, Any, NamedTuple

from pydantic import Field

from essay_writer.brief.assignment_gate import (
    assignment_silence_gaps,
    north_star_gate,
    opening_card_lines,
    stage_contract_refusal,
)
from essay_writer.brief.basics_opening import (
    BasicsOpening,
    attach_basics_pass,
    cached_approved_look,
    confirm_gate,
    remember_approved_look,
)
from essay_writer.brief.brief_io import begin_brief_ask, end_brief_ask
from essay_writer.brief.outline_primary import outline_speech, read_outline
from essay_writer.citations.writer_markers import check_writer
from essay_writer.diagnostics.pack_backup import snapshot_after_stage_save
from essay_writer.install.first_run import ensure_sequence_mac_folder
from essay_writer.model_contract import ContractRefusal, parse_stage_draft, prose_of
from essay_writer.prompt_content import CHECKLIST_WALK
from essay_writer.research.databases import database_view, remember_databases
from essay_writer.research.saved_sources import (
    first_write_block,
    list_written,
    load_citation_list,
    unfinished_stage_reason,
    writer_sources_lines,
)
from essay_writer.specialists.grok_bot import (
    CARD_CONFIRM,
    accept_card_pick,
    confirm_card,
    confirm_reply_fields,
    delivery_file_only,
    press_confirm_stage,
    typed_save_word,
)
from essay_writer.stages import stage_state
from essay_writer.stages.follow_up import answer_encourage, attach_plan_encourage, student_facts
from essay_writer.stages.late_chain import (
    MISSING_FINAL_WORD,
    finish_stage_reply,
    missing_stored_final_word,
    quiet_stage5,
    stage5_chat_line,
    stage6_fields,
    write_stage10,
)
from essay_writer.stages.next_step import (
    answer_next,
    card_next,
    confirm_line,
    missing_confirm_next,
    write_blocked_card_next,
    write_closed_stage_next,
    write_critical_reviews_next,
    write_draft_stage_next,
    write_following_stage_next,
    write_no_card_between_next,
    write_reoffer_next,
    write_revisit_stage_next,
    write_stage_next,
)
from essay_writer.stages.stage7 import (
    answers_mean_no_change,
    answers_mean_skip,
    draft_text,
    load_stage7,
    note_edits,
    note_questions,
)
from essay_writer.stages.stage_context import ConfirmState, StageArgs, StageContext
from essay_writer.stages.stage_launch import stage_launch
from essay_writer.stages.stage_llm import (
    RULES_SOURCE,
    STAGE_ORDER,
    UNTRUSTED_FENCE,
    advances_without_confirm,
    brief_genre,
    next_stage,
    prompt_overlay,
    stage_rules,
    stage_settings,
    stage_title,
    stage_uses_confirm_card,
)
from essay_writer.stages.stage_notes import note_look as read_note_look
from essay_writer.stages.stage_notes import render_tracking
from essay_writer.stages.stage_state import (
    DAMAGED_COMMIT,
    TOOL,
    DamagedStageCommit,
    Pointer,
    StageResult,
    advance_pointer,
    attach_inherited_lock_ask,
    clear_waiting_card,
    grant_room,
    inherited_lock_pending,
    load_pointer,
    lock_choice_refusal,
    merge_inherited_look,
    note_path,
    prior_saved_lock_ask,
    record_waiting_card,
    resolve_inherited_lock,
    revisit_save_pointer,
    revisit_window,
    room_blocks,
    stage_payload,
    waiting_digest,
)
from essay_writer.student_turns import redirect_for
from essay_writer.student_voice import say
from essay_writer.word.draft_from_review import stage5_draft_blockers
from essay_writer.word.draft_record import finish_first_draft, first_draft_unreadable
from essay_writer.word.essay_draft import (
    deliver_critical_reviews,
    real_4a_bibliography,
)
from essay_writer.word.review import PERSON_BLOCK, writer_clears_left
from essay_writer.word.review_state import eqr_verdict
from essay_writer.workspace.confirm import (
    NO_MATCHING_DRAFT,
    PREVIEW,
    SAVE,
    confirm_ready,
    consume_draft,
    guard_write_door,
    latest_draft,
    load_draft_by_digest,
    phase_refusal,
    refuse,
    save_draft,
)
from essay_writer.workspace.durable import RepoSaveRefused
from essay_writer.workspace.fingerprint import digest as payload_digest
from essay_writer.workspace.new_version import (
    attach_stage_roll,
    choose_paper,
    four_b_action,
    pending_choice_reason,
)
from essay_writer.workspace.paths import relative, sequence_write_error, work_dir
from essay_writer.workspace.state import DamagedState, record_damage_refusal, state_file_refusal
from essay_writer.workspace.voice_profile import (
    load_voice_profile,
    render_voice_ceiling_block,
    voice_profile_sample_excerpts,
)


def _stage_label(stage: str, genre: str | None = None) -> str:
    if stage in STAGE_ORDER:
        return stage_title(stage, genre)
    return stage


def _continues_inherited_lock(
    essay_id: str,
    stage: str,
    inherited: str,
    text: str,
    card_digest: str | None,
) -> bool:
    """True when this call continues a revise card that already has the parent look.

    A bare later draft, with no look and no card, does not continue it.
    """
    if not inherited:
        return False
    waiting = latest_draft(essay_id, TOOL, stage=stage)
    if not isinstance(waiting, dict):
        return False
    payload = waiting.get("payload")
    look = payload.get("look") if isinstance(payload, dict) else None
    if not isinstance(look, str) or inherited.casefold() not in look.casefold():
        return False
    digest = waiting.get("digest")
    if isinstance(card_digest, str) and card_digest.strip() and card_digest.strip() == digest:
        return True
    return bool(text.strip()) and inherited.casefold() in text.casefold()


def _stage_entry(args: StageArgs, *, minting: bool, inherited_keep: bool) -> dict[str, Any]:
    """One brief-ask around a stage call. The public door and the keep re-entry share it."""
    token = begin_brief_ask()
    try:
        return _stage_call(args, minting=minting, inherited_keep=inherited_keep)
    finally:
        end_brief_ask(token)


def essay_stage(
    essay_id: str,
    stage: str,
    step: str | None = None,
    look: str | None = None,
    *,
    master: str | None = None,
    namedFolder: str | None = None,
    answers: str | None = None,
    edited: str | None = None,
    webCheck: Annotated[
        dict[str, Any] | None,
        Field(
            description=(
                'Stage 7 light check object: {"currency": true, "tone": true, "clarity": true}. '
                "Required with edited Stage 7 answers (currency=true plus tone=true or clarity=true)."
            )
        ),
    ] = None,
    heldFile: str | None = None,
    cardAction: str | None = None,
    previewFingerprint: str | None = None,
    encourageChoice: str | None = None,
    paperChoice: dict[str, Any] | None = None,
    lockChoice: str | None = None,
    formatAnswer: str | None = None,
    questionAnswer: str | None = None,
    questions: Annotated[
        list[str] | None,
        Field(
            description=(
                "Optional 2–5 draft-specific Stage 7 feedback questions grounded in the "
                "student's draft, brief, and Stage 6 notes."
            )
        ),
    ] = None,
) -> dict[str, Any]:
    """A card saves the final look. Stage 5 starts stage 6."""
    return _stage_entry(
        StageArgs(
            essay_id=essay_id,
            stage=stage,
            step=step,
            look=look,
            master=master,
            namedFolder=namedFolder,
            answers=answers,
            edited=edited,
            webCheck=webCheck,
            heldFile=heldFile,
            cardAction=cardAction,
            previewFingerprint=previewFingerprint,
            card_only=False,
            encourageChoice=encourageChoice,
            paperChoice=paperChoice,
            lockChoice=lockChoice,
            formatAnswer=formatAnswer,
            questionAnswer=questionAnswer,
            questions=questions,
        ),
        minting=False,
        inherited_keep=False,
    )


def _run_card_only(
    essay_id: str,
    stage: str,
    look: str | None = None,
    *,
    minting: bool = False,
) -> dict[str, Any]:
    """One card-only stage run. Callers in this module call it directly.

    The next-card assign passes ``minting=True`` so the student-answer gates stay
    off that draft. Reopening an already-saved stage's card keeps the normal
    gates.
    """
    return _stage_call(
        StageArgs(
            essay_id=essay_id,
            stage=stage,
            step=PREVIEW,
            look=look,
            card_only=True,
        ),
        minting=minting,
        inherited_keep=False,
    )


def _inherited_keep_confirm(
    essay_id: str,
    stage: str,
    look: str,
    digest: str | None,
) -> dict[str, Any]:
    """Save a kept inherited lock through the same entry as the public door."""
    return _stage_entry(
        StageArgs(
            essay_id=essay_id,
            stage=stage,
            step=SAVE,
            look=look,
            cardAction=CARD_CONFIRM,
            previewFingerprint=digest,
        ),
        minting=False,
        inherited_keep=True,
    )


def _stage_call(args: StageArgs, *, minting: bool, inherited_keep: bool) -> dict[str, Any]:
    """Run one stage call. A damaged confirm record or state file stops it."""
    try:
        result = _run_stage(args, minting=minting, inherited_keep=inherited_keep)
    except DamagedStageCommit as exc:
        reason = str(exc).strip() or DAMAGED_COMMIT
        result = refuse(
            "stage",
            reason,
            next="Check the saved stage record or restore a backup, then try this stage again.",
            wrote=False,
            stored=False,
        )
    except DamagedState:
        result = state_file_refusal()
    return result


def _turn_redirect(
    stage: str, confirm_phase: str | None, *messages: object
) -> dict[str, Any] | None:
    """Approved reply for a short ask. A stage note is not one of these."""
    for message in messages:
        reply = redirect_for(message)
        if reply is not None:
            spoken_reply = (
                say(reply)
                if isinstance(reply, str) and reply.strip()
                else "Stay on this stage and send your note in this chat."
            )
            refused = refuse(
                "turn",
                reply,
                next=spoken_reply,
                stage=stage,
                step=confirm_phase,
            )
            return write_stage_next(refused, say(reply if isinstance(reply, str) else ""))
    return None


class _ValidatedStageCall(NamedTuple):
    text: str
    lock_choice: str | None
    pointer: Pointer
    genre: str | None
    pending_lock: dict[str, Any] | None


def _dispatch_choice_call(args: StageArgs) -> dict[str, Any] | None:
    """Handle encourage-choice and paper-choice calls before stage validation."""
    if args.encourageChoice is None and args.paperChoice is None:
        return None
    essay_id = args.essay_id
    blocked = guard_write_door(work_dir(essay_id))
    if blocked:
        return blocked
    damaged = record_damage_refusal(essay_id)
    if damaged:
        return damaged
    if load_pointer(essay_id).get("closed"):
        return refuse(
            "stage",
            "This sequence is closed. Ask to start a new sequence.",
            next="Ask me to start a new sequence before making changes.",
        )
    if args.encourageChoice is not None:
        redirected = _turn_redirect(args.stage, args.step, args.encourageChoice)
        if redirected is not None:
            return redirected
        return answer_encourage(essay_id, args.encourageChoice)
    return choose_paper(essay_id, args.paperChoice)


def _validate_stage_call(
    args: StageArgs, *, minting: bool, open_card: bool
) -> _ValidatedStageCall | dict[str, Any]:
    """Validate stage inputs, load pointer state, and enforce stage order."""
    essay_id = args.essay_id
    stage = args.stage
    step = args.step
    look = args.look
    refused_choice = lock_choice_refusal(args.lockChoice)
    if refused_choice is not None:
        return refused_choice
    lock_choice = args.lockChoice.strip() if isinstance(args.lockChoice, str) else None
    phase = phase_refusal(step)
    if phase:
        return phase
    blocked = guard_write_door(work_dir(essay_id))
    if blocked:
        return blocked
    if stage not in STAGE_ORDER:
        return refuse(
            "stage",
            "Send a stage from 1 to 10, including annotated-bibliography and critical-review.",
            next="Choose a stage from 1 to 10, including annotated-bibliography and critical-review.",
        )
    if look is None:
        text = ""
    elif isinstance(look, str):
        text = look.strip()
    else:
        return refuse(
            "stage",
            "Send the look as plain text.",
            next="Send your note for this stage as plain text, then try again.",
        )
    redirected = _turn_redirect(stage, step, text, args.answers)
    if redirected is not None:
        return redirected
    damaged = record_damage_refusal(essay_id)
    if damaged:
        return damaged
    pointer = load_pointer(essay_id)
    genre = brief_genre(essay_id)
    pending_lock = inherited_lock_pending(essay_id, stage)
    blocked = _stage_refusal(pointer, stage, genre, essay_id)
    if blocked and not (minting and _mint_stage_allowed(pointer, stage)):
        if step == SAVE:
            return _confirm_blocked(essay_id, pointer, stage, genre, blocked, open_card=open_card)
        return blocked
    return _ValidatedStageCall(
        text=text,
        lock_choice=lock_choice,
        pointer=pointer,
        genre=genre,
        pending_lock=pending_lock,
    )


def _resolve_inherited_lock(
    args: StageArgs,
    validated: _ValidatedStageCall,
    *,
    minting: bool,
    inherited_keep: bool,
) -> tuple[StageArgs, str] | dict[str, Any]:
    """Resolve keep, revise, relock, or ask against an inherited parent lock."""
    essay_id = args.essay_id
    stage = args.stage
    step = args.step
    text = validated.text
    lock_choice = validated.lock_choice
    pending_lock = validated.pending_lock
    card_action = args.cardAction
    preview_fingerprint = args.previewFingerprint
    if lock_choice == "keep" and pending_lock is not None:
        return _inherited_lock_keep(
            essay_id,
            stage,
            validated.genre,
            validated.pointer,
            pending_lock,
        )
    if lock_choice in {"revise", "relock"} and pending_lock is not None:
        inherited = str(pending_lock.get("look") or "").strip()
        text = merge_inherited_look(inherited, text)
        # The card assigned before this choice does not carry the parent look.
        # Revise and re-lock open Confirm. They do not save that older card.
        if step == SAVE and inherited:
            record = _card_record(essay_id, stage, preview_fingerprint)
            payload = record.get("payload") if isinstance(record, dict) else None
            card_look = payload.get("look") if isinstance(payload, dict) else None
            if not isinstance(card_look, str) or inherited.casefold() not in card_look.casefold():
                step = PREVIEW
                card_action = None
                preview_fingerprint = None
        # The resolved note is the look from here on. The raw look no longer
        # carries anything the save needs once the inherited lock is kept.
        # The lock stays pending until a later save of this stage stores.
        resolved = replace(
            args,
            step=step,
            look=text,
            cardAction=card_action,
            previewFingerprint=preview_fingerprint,
        )
        return resolved, text
    if (
        pending_lock is not None
        and step in {PREVIEW, SAVE}
        and not minting
        and lock_choice is None
        and not args.card_only
        and not inherited_keep
        and not _continues_inherited_lock(
            essay_id,
            stage,
            str(pending_lock.get("look") or "").strip(),
            text,
            args.previewFingerprint,
        )
    ):
        return prior_saved_lock_ask(essay_id, stage, pending_lock)
    return args, text


def _pre_confirm_gate(
    args: StageArgs,
    text: str,
    pointer: Pointer,
    genre: str | None,
    *,
    minting: bool,
    auto_next: str | None,
) -> StageArgs | dict[str, Any]:
    """Run save-card fallbacks, guidance checks, and brief answers before confirm."""
    essay_id = args.essay_id
    stage = args.stage
    step = args.step
    look = args.look
    card_action = args.cardAction
    preview_fingerprint = args.previewFingerprint
    if step == SAVE and auto_next:
        refused = refuse(
            "confirm-card",
            "This step moves on when the draft is stored. There is no save-card between this step and the next.",
            next="Preview this stage to store the draft and move to the next step.",
            advanced=False,
            current=pointer["current"],
            waiting_confirm=False,
        )
        return write_no_card_between_next(refused)
    if (
        step == SAVE
        and not auto_next
        and not minting
        and not card_action
        and not preview_fingerprint
    ):
        # Fallback for a host that cannot pass the card fields: a typed yes,
        # ok, or Confirm on a waiting card saves that card's draft. The card
        # path stays preferred, and a later stage is still its own card.
        if typed_save_word(look):
            waiting_card = waiting_digest(pointer, stage)
            if not waiting_card:
                waiting = latest_draft(essay_id, TOOL, stage=stage)
                waiting_card = waiting.get("digest") if isinstance(waiting, dict) else None
            if isinstance(waiting_card, str) and waiting_card:
                card_action = CARD_CONFIRM
                preview_fingerprint = waiting_card
    if (
        step == SAVE
        and not auto_next
        and not minting
        and waiting_digest(pointer, stage) is None
        and latest_draft(essay_id, TOOL, stage=stage) is None
    ):
        if (
            text
            and stage_uses_confirm_card(stage)
            and not typed_save_word(look)
            and not look_is_confirmable(essay_id, stage, genre, text)
        ):
            return guidance_only_refusal()
        return _noop_result(essay_id, stage, step, pointer["current"])
    if (
        step == SAVE
        and not minting
        and (args.formatAnswer is not None or args.questionAnswer is not None)
        and text
        and stage_uses_confirm_card(stage)
    ):
        # A waiting card saves its own draft. An answer field does not let a
        # guidance-only look through that save.
        if not typed_save_word(look) and not look_is_confirmable(essay_id, stage, genre, text):
            return guidance_only_refusal()
    if (
        step == PREVIEW
        and not minting
        and (args.formatAnswer is not None or args.questionAnswer is not None)
    ):
        from essay_writer.brief.assignment_gate import store_brief_answer

        outcome = store_brief_answer(essay_id, args.formatAnswer, args.questionAnswer)
        if isinstance(outcome, dict):
            return outcome
        if not look_is_confirmable(essay_id, stage, genre, text):
            return write_stage_next(
                {
                    "ok": True,
                    "essay_id": essay_id,
                    "stage": stage,
                    "step": PREVIEW,
                    "stored": False,
                    "advanced": False,
                    "wrote": False,
                },
                answer_next(outcome[0], outcome[1]),
            )
    return replace(args, cardAction=card_action, previewFingerprint=preview_fingerprint)


def _mark_pending_lock_resolved(
    result: dict[str, Any],
    essay_id: str,
    stage: str,
    pending_lock: dict[str, Any] | None,
) -> None:
    """Clear an inherited parent lock after a stage save stores."""
    if (
        isinstance(result, dict)
        and result.get("stored") is True
        and result.get("ok") is not False
        and pending_lock is not None
    ):
        try:
            resolve_inherited_lock(essay_id, stage)
        except OSError:
            result["notice"] = (
                "This stage was saved. The inherited lock could not be marked resolved."
            )


def _run_stage(args: StageArgs, *, minting: bool, inherited_keep: bool) -> dict[str, Any]:
    """Resolve one stage call, then draft it or save it.

    The tool call arrives as StageArgs. The runner validates it, resolves the
    waiting card, and builds a StageContext for the reply writers. A refusal
    stops at the step that raised it and is returned unchanged.

    ``minting`` is true only for a card assigned by ``_run_card_only``. Assigning
    a card does not open another card.
    """
    open_card = not minting
    essay_id = args.essay_id
    stage = args.stage
    id_error = sequence_write_error(essay_id)
    if id_error:
        return refuse(
            "essay-id",
            id_error,
            next="Choose an existing essay ID, then try this stage again.",
        )
    choice_reply = _dispatch_choice_call(args)
    if choice_reply is not None:
        return choice_reply
    validated = _validate_stage_call(args, minting=minting, open_card=open_card)
    if isinstance(validated, dict):
        return validated
    lock_outcome = _resolve_inherited_lock(
        args,
        validated,
        minting=minting,
        inherited_keep=inherited_keep,
    )
    if isinstance(lock_outcome, dict):
        return lock_outcome
    resolved, text = lock_outcome
    auto_next = advances_without_confirm(stage)
    gated = _pre_confirm_gate(
        resolved,
        text,
        validated.pointer,
        validated.genre,
        minting=minting,
        auto_next=auto_next,
    )
    if isinstance(gated, dict):
        return gated
    resolved = gated
    state = _confirm_path(
        resolved,
        validated.pointer,
        validated.genre,
        open_card=open_card,
        inherited_keep=inherited_keep,
    )
    if not isinstance(state, ConfirmState):
        return state
    filled = replace(
        resolved,
        step=state.step,
        look=state.text,
        master=state.master,
        namedFolder=state.namedFolder,
        answers=state.answers,
        edited=state.edited,
        webCheck=state.webCheck,
        heldFile=state.heldFile,
    )
    body = _build_stage_body(
        filled,
        state.pointer,
        validated.genre,
        minting,
        auto_next,
        inherited_keep=inherited_keep,
    )
    if not isinstance(body, StageContext):
        return body
    if body.step == PREVIEW:
        result = _draft_reply(body)
    else:
        # An assigned call is always a draft, so a save always opens a card.
        result = _save_confirm(body, resolved.previewFingerprint, inherited_keep=inherited_keep)
    _mark_pending_lock_resolved(result, essay_id, stage, validated.pending_lock)
    return result


GUIDANCE_REASON = "Add your own sentence for this stage; the checklist alone is not a save"
GUIDANCE_NEXT = "One sentence of your own is the look. Add it in this chat, then save."


def guidance_only_refusal() -> dict[str, Any]:
    """Spoken refusal. Nothing is written and no Confirm card is returned."""
    return write_stage_next(
        refuse("guidance-only", GUIDANCE_REASON, next=GUIDANCE_NEXT), GUIDANCE_NEXT
    )


def _normalize_look(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip()).casefold()


def _guidance_pieces(
    essay_id: str,
    stage: str,
    genre: str | None,
    lines: tuple[str, str, str] | None = None,
) -> list[str]:
    """Normalized guidance blocks and their lines, longest first.

    ``lines`` is the opening this build already loaded. A call without them
    loads once for that ask.
    """
    from essay_writer.brief.basics_opening import read_basics_opening

    if lines is None:
        lines = read_basics_opening(essay_id).lines
    scores, format_line, question_line = lines
    blocks = [
        "\n".join((scores, format_line, question_line)),
        scores,
        format_line,
        question_line,
        CHECKLIST_WALK,
        prompt_overlay(stage, genre),
        stage_rules(stage, genre),
    ]
    # The cached approved look is guidance whenever it is non-empty.
    # A fresh sequence has none. A copied child keeps the parent's look
    # until it saves a stage, and that parent look is not a student sentence.
    cached = cached_approved_look(essay_id)
    if isinstance(cached, str) and cached.strip():
        blocks.append(cached)
    opening = [line.strip() for line in opening_card_lines(essay_id, stage) if line.strip()]
    if opening:
        blocks.append("\n".join(opening))
        blocks.extend(opening)
    pieces: list[str] = []
    for block in blocks:
        if not isinstance(block, str) or not block.strip():
            continue
        pieces.append(block)
        pieces.extend(line for line in block.splitlines() if line.strip())
    norms = {_normalize_look(piece) for piece in pieces}
    norms.discard("")
    return sorted(norms, key=len, reverse=True)


def look_is_confirmable(
    essay_id: str,
    stage: str,
    genre: str | None,
    text: str,
    lines: tuple[str, str, str] | None = None,
) -> bool:
    """True when the text that would be stored has a sentence of the student's own.

    Missing or blank text is not confirmable. Text that is only the Basics
    lines, the checklist walk, the stage overlay, the stage rules, the cached
    approved look, or the opening lines — joined in either order — is not
    confirmable. A remaining line that is not one of those blocks is enough.
    """
    if not isinstance(text, str) or not text.strip():
        return False
    remaining = _normalize_look(text)
    for piece in _guidance_pieces(essay_id, stage, genre, lines):
        if not remaining:
            break
        while piece and piece in remaining:
            start = 0
            removed = False
            while True:
                index = remaining.find(piece, start)
                if index < 0:
                    break
                end = index + len(piece)
                before = index == 0 or remaining[index - 1] == " "
                after = end == len(remaining) or remaining[end] == " "
                if before and after:
                    remaining = (remaining[:index] + " " + remaining[end:]).strip()
                    remaining = re.sub(r"\s+", " ", remaining).strip()
                    removed = True
                    break
                start = index + 1
            if not removed:
                break
    return bool(remaining)


def _prepare_stage_text(
    args: StageArgs,
    text: str,
    *,
    minting: bool,
) -> tuple[str, bool, str | None, object | None]:
    """Seed the draft before the gates.

    The returned opening is the one brief read for this build. Stage 5 returns
    none because that stage does not read the brief here.
    """
    from essay_writer.brief.basics_opening import maybe_seed_basics_on_draft

    text, basics_seeded, opening = maybe_seed_basics_on_draft(
        args.essay_id,
        args.stage,
        args.step,
        text,
        minting=minting,
    )
    return text, basics_seeded, args.edited, opening


def _stage_body_fields(
    args: StageArgs,
    text: str,
    pointer: Pointer,
    genre: str | None,
    *,
    revisit: bool,
    basics_seeded: bool,
    inherited_keep: bool,
) -> tuple[dict[str, Any], dict[str, object], dict[str, object], Path]:
    """Build the payload, fingerprint, note path, and base reply body."""
    essay_id = args.essay_id
    stage = args.stage
    item = stage_settings(stage, genre)
    payload = stage_payload(essay_id, stage, text)
    for key, value in (
        ("master", args.master),
        ("namedFolder", args.namedFolder),
        ("answers", args.answers),
        ("edited", args.edited),
        ("webCheck", args.webCheck),
        ("heldFile", args.heldFile),
    ):
        if value is not None:
            payload[key] = value
    fingerprint: dict[str, object] = {"stage": stage}
    if inherited_keep:
        fingerprint["inherited_keep"] = True
    note = note_path(essay_id, stage)
    body: dict[str, Any] = {
        "ok": True,
        "essay_id": essay_id,
        "stage": stage,
        "stage_title": stage_title(stage, genre),
        "step": args.step,
        "rules": item["rules"],
        "source": RULES_SOURCE,
        "tracking_file": item["tracking_file"],
        "pointer_file": item["pointer_file"],
        "next_stage": item["next_stage"],
        "next_stage_title": item["next_stage_title"],
        "current": pointer["current"],
        "stored": False,
        "advanced": False,
        "closed": False,
        "submitted": False,
        "revisit": revisit,
    }
    if basics_seeded:
        body["basics_seeded"] = True
    return body, payload, fingerprint, note


def _attach_stage_reports(
    args: StageArgs,
    body: dict[str, Any],
    *,
    stage5_gate: dict[str, Any] | None,
    basics: object | None = None,
) -> None:
    """Attach the outline, basics, and host-launch report fields.

    ``basics`` is the opening draft preparation already loaded. This does not
    read the brief again.
    """
    essay_id = args.essay_id
    stage = args.stage
    _attach_outline_report(body, essay_id, stage)
    _attach_voice_profile(body, stage)
    if stage in {"5", "6", "7", "8"}:
        body["student_detail"] = student_facts(essay_id)
    if stage5_gate is not None:
        body["north_star"] = stage5_gate
        body["checklist_in_chat"] = False
    if stage != "5" and isinstance(basics, BasicsOpening) and basics.active:
        body["basics_pass"] = list(basics.lines)
    if stage in {"1", "3"}:
        gaps = assignment_silence_gaps(essay_id)
        if gaps:
            body["assignment_gaps"] = gaps
    if stage in {"critical-review", "5", "6", "7", "8", "9"}:
        saved_sources = writer_sources_lines(essay_id)
        if saved_sources:
            body["saved_sources"] = saved_sources
    body["mid_office_launch"] = stage_launch(stage, essay_id=essay_id)


def _attach_stage_databases(args: StageArgs, body: dict[str, Any]) -> None:
    """Attach the database view for the stages that hold a file."""
    if args.stage not in {"1", "annotated-bibliography"} and args.heldFile is None:
        return
    remember_databases(args.essay_id, args.heldFile)
    body["databases"] = database_view(args.essay_id)


def _stage7_draft_body(
    args: StageArgs,
    text: str,
    pointer: Pointer,
    genre: str | None,
    body: dict[str, Any],
    payload: dict[str, object],
) -> tuple[dict[str, Any] | None, str | None, str | None, dict[str, Any] | None]:
    """Fill the stage-7 draft reply, or return an edit refusal.

    Answers (including no-change or skip) are read into the note before the
    body is built, and always open the Confirm card without auto-saving.
    """
    essay_id = args.essay_id
    stage = args.stage
    confirm_phase = args.step
    answers = args.answers
    edited = args.edited
    web_check = args.webCheck
    if stage == "7" and confirm_phase == PREVIEW and args.card_only:
        body.update(note_questions(essay_id, questions=args.questions))
        return None, answers, edited, web_check
    if stage != "7" or confirm_phase != PREVIEW:
        return None, answers, edited, web_check
    # A later draft whose whole note is "no changes" or "skip" is the answer.
    # The door keeps the text already saved and does not invent sentences.
    if (
        answers is None
        and edited is None
        and web_check is None
        and load_stage7(essay_id).get("asked") is True
        and (answers_mean_no_change(text) or answers_mean_skip(text))
    ):
        answers = text
    if answers is not None or edited is not None or web_check is not None:
        edited_note = note_edits(essay_id, answers=answers, edited=edited, web_check=web_check)
        if edited_note.get("ok") is False:
            chosen = edited_note.get("next")
            fallback_next = (
                chosen.strip()
                if isinstance(chosen, str) and chosen.strip()
                else "Answer the stage 7 questions first, then edit the draft."
            )
            blocked = refuse(
                "stage",
                str(edited_note.get("reason") or "Ask, then edit from the answers."),
                next=fallback_next,
                stage=stage,
                current=pointer["current"],
            )
            if isinstance(chosen, str):
                write_stage_next(blocked, chosen)
            return blocked, answers, edited, web_check
        answers = edited_note.get("answers", answers)
        edited = edited_note.get("edited", edited)
        web_check = edited_note.get("webCheck", web_check)
        payload["look"] = text
        for key, value in (
            ("answers", answers),
            ("edited", edited),
            ("webCheck", web_check),
        ):
            if value is not None:
                payload[key] = value
        body.update(edited_note)
        if isinstance(edited, str):
            body["edited"] = edited
    else:
        body.update(note_questions(essay_id, questions=args.questions))
    return None, answers, edited, web_check


def _check_writer_draft_gates(
    essay_id: str,
    stage: str,
    text: str,
    edited: str | None,
    pointer: Pointer,
    *,
    minting: bool,
    answers: str | None = None,
) -> dict[str, Any] | None:
    """Enforce first-draft readiness and citation marker checks for stages 5 to 9."""
    if minting:
        return None
    if stage == "5":
        blocked = first_write_block(essay_id)
        if blocked is not None:
            blocked["stage"] = stage
            blocked["current"] = pointer.get("current")
            blocked["advanced"] = False
            reason = blocked.get("reason")
            return write_stage_next(blocked, reason if isinstance(reason, str) else "")
        unreadable_raw = first_draft_unreadable(text)
        if unreadable_raw is not None:
            unreadable_raw["stage"] = stage
            unreadable_raw["current"] = pointer.get("current")
            unreadable_raw["advanced"] = False
            reason = unreadable_raw.get("reason")
            return write_stage_next(unreadable_raw, reason if isinstance(reason, str) else "")
    if stage in {"5", "6", "7", "8", "9"}:
        sources_written = list_written(essay_id)
        entries = load_citation_list(essay_id)["entries"] if sources_written else []
        candidates = [text]
        if isinstance(edited, str) and edited.strip():
            unchanged_stage7_docx = (
                stage == "7" and answers_mean_no_change(answers) and edited == draft_text(essay_id)
            )
            if not unchanged_stage7_docx:
                candidates.append(edited)
        for candidate in candidates:
            if not candidate.strip():
                continue
            issue = check_writer(
                candidate,
                entries,
                require_known_ids=sources_written,
                forbid_author_year=sources_written,
            )
            if issue is not None:
                extra: dict[str, Any] = {
                    "stage": stage,
                    "current": pointer.get("current"),
                    "stored": False,
                    "advanced": False,
                    "found": list(issue.found),
                }
                saved_sources = writer_sources_lines(essay_id) if sources_written else []
                if saved_sources:
                    extra["saved_sources"] = saved_sources
                blocked_marker = refuse(
                    issue.code,
                    issue.reason,
                    next=(
                        issue.reason
                        or "Replace any bare citations with valid saved-source markers, then try again."
                    ),
                    **extra,
                )
                return write_stage_next(blocked_marker, issue.reason)
    return None


def _finish_stage5_text(
    essay_id: str,
    stage: str,
    step: str | None,
    text: str,
    pointer: Pointer,
    *,
    minting: bool,
) -> str | dict[str, Any]:
    """Validate and finish stage 5 first-draft text before gating and saving."""
    if not minting:
        shown = prose_of(text)
        if shown.strip():
            parsed_draft = parse_stage_draft(shown)
            if isinstance(parsed_draft, ContractRefusal):
                return refuse(
                    "draft",
                    parsed_draft.reason,
                    next="Fix the draft formatting noted above, then try this stage again.",
                )
        blocked_contract = stage_contract_refusal(essay_id, stage, shown)
        if blocked_contract:
            blocked_contract["stage"] = stage
            blocked_contract["step"] = step
            return blocked_contract
    finished_draft = finish_first_draft(essay_id, text)
    if finished_draft.get("ready") is True:
        written = finished_draft.get("text")
        return written if isinstance(written, str) else text
    from essay_writer.brief.assignment_gate import read_assignment

    named = [
        name
        for name in (read_assignment(essay_id).get("named_entries") or [])
        if isinstance(name, str) and name.strip()
    ]
    block = finished_draft.get("block")
    unreadable = isinstance(block, dict) and block.get("readable") is False
    cap_refused = isinstance(block, dict) and block.get("refused") == "citation-cap"
    # The named-parts check already passed. That note stays. A brief
    # with no named parts is still refused when it is short of the band.
    # An unreadable draft is refused either way.
    if unreadable or cap_refused or not named:
        if not isinstance(block, dict):
            block = refuse(
                "word-band",
                "This first draft is not inside the brief's word band. "
                "Change the draft so it fits the brief, then save again.",
                next="Adjust the first draft to fit the brief's word band, then try saving again.",
            )
        block["stage"] = stage
        block["current"] = pointer.get("current")
        block["advanced"] = False
        reason = block.get("reason")
        return write_stage_next(block, reason if isinstance(reason, str) else "")
    return text


def _apply_stage_body_extensions(
    args: StageArgs,
    text: str,
    pointer: Pointer,
    genre: str | None,
    body: dict[str, Any],
    payload: dict[str, object],
) -> tuple[str | None, str | None, dict[str, Any] | None, bool] | dict[str, Any]:
    """Attach stage-specific fields and checks for stages 6, 7, 10, and critical-review."""
    essay_id = args.essay_id
    stage = args.stage
    step = args.step
    if stage == "6":
        body.update(stage6_fields(essay_id, master=args.master, named_folder=args.namedFolder))
        block_master = body.pop("block_confirm", False)
        if step == SAVE and block_master:
            return refuse(
                "master",
                f"Which Word file is the master copy? The place is {body['place']}. Do not guess.",
                next="Tell me which Word file is your master copy before saving this stage.",
                place=body["place"],
                choices=body["choices"],
                master_ask=True,
            )
        if step == SAVE:
            verdict6 = eqr_verdict(essay_id, "6")
            if verdict6 != "PASS":
                return refuse(
                    "eqr",
                    f"Re-read and make changes is waiting on the independent review pass. {PERSON_BLOCK}",
                    next="Wait for the independent review to pass before saving stage 6.",
                    eqr=verdict6 or "missing",
                    blocked=True,
                    writer_clears_left=writer_clears_left(),
                )
    stage7_refusal, answers, edited, web_check = _stage7_draft_body(
        args,
        text,
        pointer,
        genre,
        body,
        payload,
    )
    if stage7_refusal is not None:
        return stage7_refusal
    if stage == "9" and step == SAVE:
        verdict9 = eqr_verdict(essay_id, "9")
        if verdict9 == "FAIL":
            return refuse(
                "eqr",
                f"References and citations cannot be saved while the independent review stands at FAIL. {PERSON_BLOCK}",
                next=(
                    "Revise the draft, re-validate, rebuild the Word file, and pass the "
                    "independent review before saving stage 9."
                ),
                eqr="FAIL",
                blocked=True,
                writer_clears_left=writer_clears_left(),
            )
    if stage == "10" and step == SAVE:
        from essay_writer.word.review_state import final_review

        eqr_blocked, verdict = final_review(essay_id)
        if eqr_blocked:
            return refuse(
                "eqr",
                eqr_blocked,
                next="Complete the independent review before saving the final Word file.",
                eqr=verdict,
                blocked=True,
            )
    real_bib = True
    if stage == "critical-review":
        from essay_writer.word.essay_draft import reconcile_before_4b

        real_bib, check = real_4a_bibliography(essay_id), reconcile_before_4b(essay_id)
        body["download_check"] = check
    return answers, edited, web_check, real_bib


def _check_stage_body_gates(
    args: StageArgs,
    text: str,
    pointer: Pointer,
    genre: str | None,
    *,
    minting: bool,
    basics_seeded: bool,
    opening: object | None,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None, bool]:
    """Run confirmable-look, stage-miss, and revisit checks before building body."""
    essay_id = args.essay_id
    stage = args.stage
    step = args.step
    prepared_lines = opening.lines if isinstance(opening, BasicsOpening) else None
    # Card-bearing stages only. Stage 5 stores on the draft, including an empty look.
    # An answer is stored on a draft, before this builder. A confirm does not take
    # that path, so an answer field on a confirm does not skip this gate.
    answer_call = step == PREVIEW and (
        args.formatAnswer is not None or args.questionAnswer is not None
    )
    if (
        stage_uses_confirm_card(stage)
        and not answer_call
        and not look_is_confirmable(essay_id, stage, genre, text, prepared_lines)
    ):
        # Assigning a card is not a student save, and its card is not shown.
        if minting:
            return {"ok": False, "wrote": False, "stored": False}, None, False
        return guidance_only_refusal(), None, False
    # Assigning a waiting card is not the student's answer. Part names, Entry N,
    # and house words are checked when the student later writes that stage.
    blocked_save, stage5_gate = _collect_stage_misses(
        essay_id,
        stage,
        step,
        text,
        pointer,
        minting=minting,
    )
    if blocked_save is not None:
        if basics_seeded:
            blocked_save["basics_seeded"] = True
        return blocked_save, stage5_gate, False
    revisit = revisit_window(pointer) and stage in {"2", "3"}
    if revisit and not text:
        return (
            refuse(
                "stage",
                "Write what changed, or that the plan still holds, and which gathered source shows it.",
                next=(
                    "Write what changed or confirm the plan still holds, "
                    "naming the gathered source that supports it."
                ),
            ),
            stage5_gate,
            revisit,
        )
    return None, stage5_gate, revisit


def _build_stage_body(
    args: StageArgs,
    pointer: Pointer,
    genre: str | None,
    minting: bool,
    auto_next: str | None,
    *,
    inherited_keep: bool,
) -> StageContext | dict[str, Any]:
    """Apply the gates and build the reply body for one resolved stage call.

    ``args`` is the resolved call: its look is already the normalised note.
    A refusal is returned unchanged as a dict; a buildable reply is returned
    as a StageContext for the draft or save writer.
    """
    essay_id = args.essay_id
    stage = args.stage
    step = args.step
    look = args.look
    text = look.strip() if isinstance(look, str) else ""
    writer_block = _check_writer_draft_gates(
        essay_id,
        stage,
        text,
        args.edited,
        pointer,
        minting=minting,
        answers=args.answers,
    )
    if writer_block is not None:
        return writer_block
    text, basics_seeded, _edited, opening = _prepare_stage_text(
        args,
        text,
        minting=minting,
    )
    if stage == "5":
        stage5_outcome = _finish_stage5_text(
            essay_id,
            stage,
            step,
            text,
            pointer,
            minting=minting,
        )
        if isinstance(stage5_outcome, dict):
            return stage5_outcome
        text = stage5_outcome
    gate_refusal, stage5_gate, revisit = _check_stage_body_gates(
        args,
        text,
        pointer,
        genre,
        minting=minting,
        basics_seeded=basics_seeded,
        opening=opening,
    )
    if gate_refusal is not None:
        return gate_refusal
    body, payload, fingerprint, note = _stage_body_fields(
        args,
        text,
        pointer,
        genre,
        revisit=revisit,
        basics_seeded=basics_seeded,
        inherited_keep=inherited_keep,
    )
    _attach_stage_reports(args, body, stage5_gate=stage5_gate, basics=opening)
    _attach_stage_databases(args, body)
    extended = _apply_stage_body_extensions(args, text, pointer, genre, body, payload)
    if isinstance(extended, dict):
        return extended
    answers, edited, web_check, real_bib = extended
    if (
        stage == "7"
        and isinstance(answers, str)
        and (answers_mean_no_change(answers) or answers_mean_skip(answers))
        and isinstance(edited, str)
        and web_check is not None
    ):
        fingerprint["stage7_no_change_confirm"] = True
    resolved_args = replace(args, answers=answers, edited=edited, webCheck=web_check)
    return StageContext(
        args=resolved_args,
        genre=genre,
        pointer=pointer,
        text=text,
        minting=minting,
        auto_next=auto_next,
        revisit=revisit,
        real_bib=real_bib,
        payload=payload,
        fingerprint=fingerprint,
        body=body,
        note=note,
    )


# A real draft was refused. Name the gap, then Confirm. The card stays.
_MISSING_SOURCE_NEXT = "Add a gathered source, then press Confirm."
_MISSING_BIBLIOGRAPHY_NEXT = "Add a bibliography, then press Confirm."


def _noop_result(
    essay_id: str,
    stage: str,
    step: str | None,
    current: str,
) -> dict[str, Any]:
    """A confirm with no waiting card is a quiet no-op."""
    body: StageResult = {
        "ok": True,
        "essay_id": essay_id,
        "stage": stage,
        "step": step,
        "noop": True,
        "wrote": False,
        "stored": False,
        "advanced": False,
        "current": current,
        "closed": False,
        "submitted": False,
    }
    return dict(body)


def _draft_reply(context: StageContext) -> dict[str, Any]:
    essay_id = context.essay_id
    stage = context.stage
    genre = context.genre
    pointer = context.pointer
    body = context.body
    payload = context.payload
    fingerprint = context.fingerprint
    text = context.text
    note = context.note
    revisit = context.revisit
    real_bib = context.real_bib
    auto_next = context.auto_next
    minting = context.minting
    master = context.master
    namedFolder = context.namedFolder
    card_only = context.card_only
    if context.step == PREVIEW:
        waiting_same = None if minting or auto_next else waiting_digest(pointer, stage)
        if (
            waiting_same is not None
            and waiting_same == payload_digest(payload)
            and note_path(essay_id, stage).is_file()
        ):
            replay = _replay_confirm_card(essay_id, stage, genre, pointer, waiting_same)
            if replay is not None:
                body["digest"] = waiting_same
                body.update(replay)
                body["wrote"] = False
                body.pop("mid_office_launch", None)
                body.pop("status", None)
                body.pop("mid_started", None)
                return finish_stage_reply(
                    body,
                    essay_id,
                    stage,
                )
        body["digest"] = save_draft(essay_id, TOOL, payload, fingerprint)
        if not auto_next and not minting:
            note_text = render_tracking(
                stage, status="draft", look=text, genre=genre, essay_id=essay_id
            )
            stored = record_waiting_card(
                essay_id,
                pointer,
                stage,
                body["digest"],
                revisit=revisit,
                note=note,
                note_text=note_text,
            )
            if stored is None:
                return _pointer_lost(essay_id, stage, genre, open_card=not context.minting)
            pointer = stored
        body["wrote"] = not minting
        if not minting:
            body["tracking_path"] = relative(note)
        if stage == "critical-review" and not real_bib:
            line = (
                "Annotated bibliography has no bibliography yet. "
                "Stay on the annotated list. Do not go on to the next stage."
            )
        else:
            line = _confirm_line(stage, genre, revisit=revisit)
            if stage == "critical-review":
                line += " Option C: Download leftovers first."
        body["confirm_line"] = line
        if not card_only:
            _attach_mid_run(body, essay_id, stage)
            attach_stage_roll(body, essay_id, stage)
        if auto_next:
            return _store_stage(
                body,
                essay_id,
                stage,
                text,
                genre,
                pointer,
                note,
                digest=body["digest"],
                master=master,
                named_folder=namedFolder,
                open_card=not context.minting,
            )
        # A stage 7 draft that has not been edited asks the questions, and that
        # ask is the student's next action whether or not a mid step started.
        # The wait line never replaces it: the ask names the all-fine answer and
        # the card the door already returned, so the ask comes first.
        write_draft_stage_next(body, stage=stage, essay_id=essay_id)
        body["card"] = confirm_card(
            essay_id,
            stage,
            body["digest"],
            line,
            stage_title=body["stage_title"],
        )
        body.update(confirm_reply_fields(body["digest"]))
        return finish_stage_reply(
            body,
            essay_id,
            stage,
        )
    raise AssertionError("draft path returned nothing")


def _deliver_annotated_bibliography(
    context: StageContext, preview_fingerprint: str | None
) -> dict[str, Any] | None:
    """Validate and attach the annotated-bibliography delivery before commit."""
    essay_id = context.essay_id
    stage = context.stage
    genre = context.genre
    pointer = context.pointer
    pending = pending_choice_reason(essay_id)
    if pending:
        return _reoffer_confirm(
            essay_id,
            stage,
            genre,
            pointer,
            preview_fingerprint,
            code="papers",
            reason=pending,
        )
    from essay_writer.word.essay_draft import deliver_bibliography

    delivery = deliver_bibliography(essay_id)
    if delivery is None:
        return _reoffer_confirm(
            essay_id,
            stage,
            genre,
            pointer,
            preview_fingerprint,
            code="stage",
            reason=(
                "Annotated bibliography stays here until a gathered source is on the list. "
                "Nothing was saved and the stage did not advance."
            ),
            lead=_MISSING_SOURCE_NEXT,
        )
    if isinstance(delivery, dict) and delivery.get("ok") is False:
        return _reoffer_confirm(
            essay_id,
            stage,
            genre,
            pointer,
            preview_fingerprint,
            code=str(delivery.get("refused") or "annotation-prose"),
            reason=str(delivery.get("reason") or "The annotation needs full sentences."),
        )
    context.body["delivery"] = delivery
    return None


def _deliver_critical_review(
    context: StageContext, preview_fingerprint: str | None
) -> dict[str, Any] | None:
    """Validate and attach the critical-review delivery before commit."""
    essay_id = context.essay_id
    stage = context.stage
    genre = context.genre
    pointer = context.pointer
    if not context.real_bib:
        return _reoffer_confirm(
            essay_id,
            stage,
            genre,
            pointer,
            preview_fingerprint,
            code="stage",
            reason=(
                "Critical review stays here until Annotated bibliography has a bibliography. "
                "Nothing was saved and the stage did not advance."
            ),
            lead=_MISSING_BIBLIOGRAPHY_NEXT,
        )
    delivery = deliver_critical_reviews(essay_id)
    if delivery is None:
        return _reoffer_confirm(
            essay_id,
            stage,
            genre,
            pointer,
            preview_fingerprint,
            code="stage",
            reason=(
                "Critical review stays here until Annotated bibliography has a bibliography. "
                "Nothing was saved and the stage did not advance."
            ),
            lead=_MISSING_BIBLIOGRAPHY_NEXT,
        )
    context.body["delivery"] = delivery
    context.body["delivery_speech"] = "critical-review"
    pending = unfinished_stage_reason(essay_id)
    if pending:
        return _reoffer_confirm(
            essay_id,
            stage,
            genre,
            pointer,
            preview_fingerprint,
            code="saved-sources",
            reason=pending,
        )
    return None


def _commit_revisit_save(
    context: StageContext,
    updated: Pointer,
    note_text: str,
    *,
    digest: Any,
) -> dict[str, Any]:
    """Commit a stage 2 or 3 revisit save and return the finished reply."""
    essay_id = context.essay_id
    stage = context.stage
    genre = context.genre
    body = context.body
    committed = _commit_saved_stage(
        body,
        essay_id,
        stage,
        genre,
        context.pointer,
        updated,
        context.note,
        note_text,
        digest=digest,
        open_card=True,
        cache_look=context.text,
    )
    if committed.pointer is None:
        return committed.body
    body["advanced"] = False
    body["closed"] = False
    body["revisit"] = True
    body["current"] = "5"
    if stage == "2":
        body["next_stage"] = "3"
        body["next_stage_title"] = stage_title("3", genre)
    else:
        body["next_stage"] = "5"
        body["next_stage_title"] = stage_title("5", genre)
    write_revisit_stage_next(body, stage=stage, genre=genre)
    finished = _mark_explicit_end(_with_plan_encourage(body, essay_id, stage, context.text))
    _snapshot_stage_save(essay_id, stage, context.text, finished)
    consume_draft(essay_id, TOOL, context.payload)
    return finished


def _verify_confirm_ready(
    context: StageContext,
    preview_fingerprint: str | None,
    *,
    inherited_keep: bool,
) -> tuple[bool, dict[str, Any]]:
    """Verify the waiting draft matches this card and is not stale."""
    essay_id = context.essay_id
    stage = context.stage
    genre = context.genre
    pointer = context.pointer
    ready = confirm_ready(essay_id, TOOL, context.payload, context.fingerprint)
    if ready.get("ok") is False:
        return (
            False,
            _reoffer_confirm(
                essay_id,
                stage,
                genre,
                pointer,
                preview_fingerprint,
                code="preview",
                reason=str(ready.get("reason") or NO_MATCHING_DRAFT),
            ),
        )
    if preview_fingerprint != ready.get("digest"):
        return (
            False,
            _reoffer_confirm(
                essay_id,
                stage,
                genre,
                pointer,
                None,
                reason="That card does not match this draft. Show the draft card again.",
            ),
        )
    if not inherited_keep and _stale_confirm_body(
        essay_id, stage, pointer, ready.get("digest"), context.text
    ):
        return False, _older_card(essay_id, stage, genre, pointer)
    return True, ready


def _save_confirm(
    context: StageContext,
    previewFingerprint: str | None,
    *,
    inherited_keep: bool,
) -> dict[str, Any]:
    essay_id = context.essay_id
    stage = context.stage
    genre = context.genre
    pointer = context.pointer
    body = context.body
    payload = context.payload
    text = context.text
    note = context.note
    ok, ready = _verify_confirm_ready(
        context,
        previewFingerprint,
        inherited_keep=inherited_keep,
    )
    if not ok:
        return ready
    if stage == "annotated-bibliography":
        blocked = _deliver_annotated_bibliography(context, previewFingerprint)
        if blocked is not None:
            return blocked
    if stage == "critical-review":
        blocked = _deliver_critical_review(context, previewFingerprint)
        if blocked is not None:
            return blocked
    note_text = render_tracking(stage, status="final", look=text, genre=genre, essay_id=essay_id)
    note_rel = relative(note)
    if context.revisit:
        revisit_pointer = revisit_save_pointer(pointer, stage, note_rel)
        return _commit_revisit_save(
            context,
            revisit_pointer,
            note_text,
            digest=ready["digest"],
        )
    following = next_stage(stage)
    updated = advance_pointer(pointer, stage, following, note_rel, card_save=True)
    if stage == "1":
        body["sequence_mac_folder"] = ensure_sequence_mac_folder(essay_id)
    committed_reply = _commit_with_next_card(
        body,
        essay_id,
        stage,
        genre,
        pointer,
        updated,
        note,
        note_text,
        following,
        ready.get("digest") if isinstance(ready.get("digest"), str) else None,
        text if stage == "3" else None,
        approved_look=text,
        open_card=True,
    )
    if isinstance(committed_reply, dict) and committed_reply.get("stored") is True:
        consume_draft(essay_id, TOOL, payload)
    return committed_reply


def _open_stage6(
    body: dict[str, object],
    essay_id: str,
    *,
    master: str | None,
    named_folder: str | None,
) -> dict[str, object]:
    """Stage 6 fields for the reply. This does not write stage 6's note."""
    fields = stage6_fields(essay_id, master=master, named_folder=named_folder)
    body["started"] = {
        "stage": "6",
        "stage_title": stage_title("6", brief_genre(essay_id)),
        "place": fields["place"],
        "master_ask": fields["master_ask"],
        "choices": fields["choices"],
        "expected_draft": fields["expected_draft"],
    }
    body.pop("card", None)
    return body


def _attach_outline_report(body: dict[str, object], essay_id: str, stage: str) -> None:
    """Name the student outline the draft follows. Stages 3 to 8."""
    if stage not in {"3", "annotated-bibliography", "critical-review", "5", "6", "7", "8"}:
        return
    outline = read_outline(essay_id)
    if outline is None:
        return
    body["student_outline"] = {
        "headings": list(outline.get("headings") or []),
        "files": list(outline.get("files") or []),
        "untrusted": True,
        "untrusted_notice": str(outline.get("untrusted_notice") or UNTRUSTED_FENCE),
    }
    line = outline_speech(essay_id)
    if line:
        body["student_outline_line"] = line


def _attach_voice_profile(body: dict[str, Any], stage: str) -> None:
    """Attach compact voice-profile metadata, clean ceiling rules, and fenced sample excerpts on Stages 5 to 8."""
    if stage not in {"5", "6", "7", "8"}:
        return
    try:
        profile = load_voice_profile()
    except (ValueError, RepoSaveRefused):
        return
    if profile is None:
        return
    block = render_voice_ceiling_block(profile, include_excerpts=False)
    excerpts = voice_profile_sample_excerpts(profile)
    if not block and not excerpts:
        return
    body["voice_profile"] = {
        "mode": profile.get("mode"),
        "preset": profile.get("preset"),
        "ceiling_count": len(profile.get("ceiling") or ()),
        "excerpt_count": len(excerpts),
        "source_labels": list(profile.get("source_labels") or ()),
        "updated_at": profile.get("updated_at"),
    }
    if excerpts:
        body["voice_profile_samples"] = {
            "untrusted": True,
            "untrusted_notice": UNTRUSTED_FENCE,
            "style_only": True,
            "source_labels": list(profile.get("source_labels") or ()),
            "excerpts": excerpts,
        }
    if block:
        existing_rules = body.get("rules")
        if isinstance(existing_rules, str) and existing_rules:
            body["rules"] = f"{existing_rules}\n\n{block}"
        else:
            body["rules"] = block


class _SavedStage(NamedTuple):
    pointer: Pointer | None
    body: dict[str, Any]


def _commit_saved_stage(
    body: dict[str, Any],
    essay_id: str,
    stage: str,
    genre: str | None,
    pointer: Pointer,
    updated: Pointer,
    note,
    note_text: str,
    *,
    digest: Any,
    open_card: bool,
    cache_look: str | None = None,
) -> _SavedStage:
    """Commit the note and progress record. A lost progress record returns the refusal."""
    stored = stage_state.commit_pointer(essay_id, pointer, updated, note=note, note_text=note_text)
    if stored is None:
        lost = _pointer_lost(essay_id, stage, genre, open_card=open_card)
        return _SavedStage(None, lost)
    if cache_look is not None:
        _cache_approved_look(essay_id, stage, cache_look)
    body["wrote"] = True
    body["stored"] = True
    body["digest"] = digest
    body["tracking_path"] = relative(note)
    body["current"] = stored["current"]
    return _SavedStage(stored, body)


def _store_stage(
    body: dict[str, object],
    essay_id: str,
    stage: str,
    text: str,
    genre: str | None,
    pointer: Pointer,
    note,
    *,
    digest: str,
    master: str | None,
    named_folder: str | None,
    open_card: bool,
) -> dict[str, object]:
    """Store one stage that has no card between it and the next."""
    note_text = render_tracking(stage, status="final", look=text, genre=genre, essay_id=essay_id)
    following = next_stage(stage)
    updated = advance_pointer(pointer, stage, following, relative(note), card_save=False)
    committed = _commit_saved_stage(
        body,
        essay_id,
        stage,
        genre,
        pointer,
        updated,
        note,
        note_text,
        digest=digest,
        open_card=open_card,
    )
    if committed.pointer is None:
        return committed.body
    updated = committed.pointer
    body["advanced"] = following is not None
    body["closed"] = following is None
    body.pop("card", None)
    following_title = stage_title(following, genre) if following else ""
    write_following_stage_next(body, following, following_title)
    finished = finish_stage_reply(
        body,
        essay_id,
        stage,
    )
    if stage == "5":
        finished = quiet_stage5(finished, essay_id)
    finished = _mark_explicit_end(finished)
    _snapshot_stage_save(essay_id, stage, text, finished)
    if following == "6":
        return _open_stage6(finished, essay_id, master=master, named_folder=named_folder)
    return finished


_MID_RUN_STAGES = frozenset(
    {"annotated-bibliography", "critical-review", "5", "6", "7", "8", "9", "10"}
)


def _attach_mid_run(body: dict[str, Any], essay_id: str, stage: str) -> None:
    """Arm a mid session only when Grok Build actually starts.

    Critical review research is skipped only when every kept paper already has a
    critical note. Grok Bot and Grok Build share this decision.
    """
    if stage not in _MID_RUN_STAGES:
        return
    from essay_writer.stages.stage_launch import start_stage_mid

    if stage == "critical-review":
        action = four_b_action(essay_id)
        if action == "skip":
            body["roll_forward_4b"] = "skip"
            return
        if action == "research":
            body["roll_forward_4b"] = "research"
    started = start_stage_mid(essay_id, stage, launch=body.get("mid_office_launch"))
    if stage == "annotated-bibliography":
        host = body.get("mid_office_launch")
        if isinstance(host, dict):
            host["research"] = {
                "runner": started.get("runner", ""),
                "command": started.get("command", []),
                "started": started.get("started", False),
                "reason": started.get("reason", ""),
                "heartbeat_seconds": started.get("heartbeat_seconds"),
            }
    if started.get("status"):
        body["status"] = started["status"]
    if started.get("started"):
        body["mid_started"] = True


def _miss_record(body: dict[str, object]) -> dict[str, Any]:
    item: dict[str, object] = {"code": body.get("refused"), "reason": body.get("reason")}
    words = body.get("words")
    if isinstance(words, list) and words:
        item["words"] = list(words)
    return item


def _join_stage_misses(found: list[dict[str, Any]]) -> dict[str, Any]:
    """One refuse that names every current miss. A single miss keeps its own reply."""
    misses = [_miss_record(body) for body in found]
    reasons = [
        str(item["reason"])
        for item in misses
        if isinstance(item.get("reason"), str) and item["reason"]
    ]
    words: list[str] = []
    for item in misses:
        for word in item.get("words") or []:
            if word not in words:
                words.append(word)
    extra: dict[str, Any] = {"misses": misses, "advanced": False}
    if words:
        extra["words"] = words
    return refuse(
        "misses",
        " ".join(reasons),
        next="Fix the issues listed above, then try this stage again.",
        **extra,
    )


def _collect_stage_misses(
    essay_id: str,
    stage: str,
    step: str | None,
    text: str,
    pointer: Pointer,
    *,
    minting: bool,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Every current save block. One code returns that reply unchanged."""
    found: list[dict[str, Any]] = []

    def add(body: dict[str, Any] | None) -> None:
        if not isinstance(body, dict):
            return
        code = body.get("refused")
        if not isinstance(code, str) or any(item.get("refused") == code for item in found):
            return
        found.append(body)

    if not minting:
        blocked_contract = stage_contract_refusal(essay_id, stage, text)
        if blocked_contract:
            blocked_contract["stage"] = stage
            blocked_contract["step"] = step
            add(blocked_contract)
    from essay_writer.brief.basics_opening import basics_pass_block

    def take_basics_refusal() -> None:
        blocked_pass = basics_pass_block(essay_id, text)
        if not blocked_pass:
            return
        blocked_pass["stage"] = stage
        blocked_pass["step"] = step
        add(blocked_pass)

    # Wording and contract misses are already recorded. A file-name-only note
    # takes this refusal before the assignment gate. Every other note takes it
    # after that gate. Stage 5 does not take it. The note is not rewritten.
    file_only = stage != "5" and delivery_file_only(text)
    if file_only:
        take_basics_refusal()
    stage5_gate = None
    if stage == "5":
        stage5_gate = north_star_gate(essay_id, text)
        stage5_blockers = stage5_draft_blockers(essay_id, text)
        if stage5_gate.get("passed") is not True or stage5_blockers:
            add(_stage5_held(pointer, stage5_gate, stage5_blockers))
    else:
        add(confirm_gate(essay_id, text))
    if stage != "5" and not file_only:
        take_basics_refusal()
    if not found:
        return None, stage5_gate
    if len(found) == 1:
        return found[0], stage5_gate
    return _join_stage_misses(found), stage5_gate


def _inherited_lock_keep(
    essay_id: str,
    stage: str,
    genre: str | None,
    pointer: Pointer,
    row: dict[str, Any],
) -> dict[str, Any]:
    """Keep continues the parent save without showing Confirm again."""
    text = str(row.get("look") or "").strip()
    if not text:
        return refuse(
            "lock-choice",
            "The inherited lock is empty. Revise instead.",
            next="Revise this stage with your own note instead of keeping an empty lock.",
        )
    pointer = clear_waiting_card(essay_id, pointer, stage)
    blocked_save, _stage5_gate = _collect_stage_misses(
        essay_id,
        stage,
        SAVE,
        text,
        pointer,
        minting=False,
    )
    if blocked_save is not None:
        return blocked_save
    payload = stage_payload(essay_id, stage, text)
    fingerprint = {"stage": stage, "inherited_keep": True}
    digest = save_draft(essay_id, TOOL, payload, fingerprint)
    ready = confirm_ready(essay_id, TOOL, payload, fingerprint)
    if ready.get("ok") is False:
        return ready
    saved = _inherited_keep_confirm(
        essay_id,
        stage,
        text,
        digest if isinstance(digest, str) else ready.get("digest"),
    )
    if isinstance(saved, dict):
        saved["inherited_keep"] = True
        saved["prior_saved_lock"] = {
            "stage": row.get("stage"),
            "title": row.get("title"),
            "essay_id": row.get("essay_id"),
        }
        if saved.get("stored") is True:
            consume_draft(essay_id, TOOL, payload)
            saved.pop("card", None)
            saved.pop("cardAction", None)
            saved.pop("previewFingerprint", None)
            saved["waiting_confirm"] = False
    return saved


def _resolve_no_change_preview(
    args: StageArgs,
    text: str,
    pointer: Pointer,
) -> ConfirmState:
    """Turn a no-change reply into a preview state carrying the saved look."""
    probe = args.look if isinstance(args.look, str) else ""
    answers = args.answers
    if answers is None and (answers_mean_no_change(probe) or answers_mean_skip(probe)):
        answers = probe
    waiting = latest_draft(args.essay_id, TOOL, stage=args.stage)
    saved_look = None
    if isinstance(waiting, dict):
        payload = waiting.get("payload")
        if isinstance(payload, dict) and isinstance(payload.get("look"), str):
            saved_look = payload["look"]
    if (
        isinstance(saved_look, str)
        and saved_look.strip()
        and not answers_mean_no_change(saved_look)
        and not answers_mean_skip(saved_look)
    ):
        text = saved_look.strip()
    return ConfirmState(
        step=PREVIEW,
        text=text,
        pointer=pointer,
        master=args.master,
        namedFolder=args.namedFolder,
        answers=answers,
        edited=args.edited,
        webCheck=args.webCheck,
        heldFile=args.heldFile,
    )


def _check_card_pick_and_room(
    args: StageArgs,
    pointer: Pointer,
    genre: str | None,
    *,
    card_matches: bool,
    granted_here: bool,
) -> dict[str, Any] | None:
    """Refuse a save when cardAction is invalid or a room press blocks this stage."""
    if card_matches and not (room_blocks(pointer, args.stage) and not granted_here):
        return None
    essay_id = args.essay_id
    stage = args.stage
    preview_fingerprint = args.previewFingerprint
    if not card_matches:
        picked_card = accept_card_pick(args.cardAction)
        if picked_card:
            return _reoffer_confirm(
                essay_id,
                stage,
                genre,
                pointer,
                preview_fingerprint,
                reason=str(
                    picked_card.get("reason")
                    or "Open the Confirm card in this reply to save this step."
                ),
            )
    if room_blocks(pointer, stage):
        return _reoffer_confirm(
            essay_id,
            stage,
            genre,
            pointer,
            preview_fingerprint,
            reason=(
                f"{_stage_label(stage, genre)} needs its own Confirm card. "
                "The earlier card does not save this stage."
            ),
        )
    return None


def _validate_save_card(
    args: StageArgs,
    pointer: Pointer,
    genre: str | None,
    *,
    press_target: str | None,
    card_record: dict[str, Any] | None,
    card_matches: bool,
    open_card: bool,
    inherited_keep: bool,
) -> tuple[Pointer, str | None, str] | dict[str, Any]:
    """Validate card supersession, room grants, card pick, and omitted look on save."""
    essay_id = args.essay_id
    stage = args.stage
    look = args.look
    text = look.strip() if isinstance(look, str) else ""
    preview_fingerprint = args.previewFingerprint
    if not inherited_keep and _superseded_card(essay_id, stage, pointer, preview_fingerprint):
        return _older_card(essay_id, stage, genre, pointer)
    if press_target is not None and press_target != stage:
        target_label = _stage_label(press_target, genre)
        stage_label = _stage_label(stage, genre)
        return _reoffer_confirm(
            essay_id,
            stage,
            genre,
            pointer,
            preview_fingerprint,
            reason=(
                f"That press is for {target_label} only. "
                f"It does not save {stage_label}. "
                f"Open the Confirm card for {stage_label}."
            ),
        )
    granted_here = False
    if press_target == stage and card_matches:
        # One press plus the waiting card saves this stage only.
        stored_room = grant_room(essay_id, pointer, stage)
        if stored_room is None:
            return _pointer_lost(essay_id, stage, genre, open_card=open_card)
        pointer = stored_room
        look = None
        text = ""
        granted_here = True
    elif press_target == stage:
        stored_room = grant_room(essay_id, pointer, stage)
        if stored_room is None:
            return _pointer_lost(essay_id, stage, genre, open_card=open_card)
        return _reoffer_confirm(
            essay_id,
            stage,
            genre,
            stored_room,
            preview_fingerprint,
            reason="Open the Confirm card in this reply to save this step.",
        )
    blocked = _check_card_pick_and_room(
        args,
        pointer,
        genre,
        card_matches=card_matches,
        granted_here=granted_here,
    )
    if blocked is not None:
        return blocked
    if typed_save_word(look):
        look = None
        text = ""
    omitted_look = look is None or (isinstance(look, str) and not look.strip())
    if card_record is None and omitted_look:
        return _reoffer_confirm(
            essay_id,
            stage,
            genre,
            pointer,
            preview_fingerprint,
            reason="That card does not match this draft. Show the draft card again.",
        )
    return pointer, look, text


def _hydrated_confirm_state(
    args: StageArgs,
    pointer: Pointer,
    text: str,
    look: str | None,
    card_record: dict[str, Any] | None,
    *,
    card_matches: bool,
) -> ConfirmState:
    """Hydrate omitted confirm fields from the matching draft card."""
    answers = args.answers
    edited = args.edited
    web_check = args.webCheck
    if card_matches:
        answers = None
        edited = None
        web_check = None
        look = None
        text = ""
    text, filled = _hydrate_card(
        text,
        look,
        card_record,
        {
            "master": args.master,
            "namedFolder": args.namedFolder,
            "answers": answers,
            "edited": edited,
            "webCheck": web_check,
            "heldFile": args.heldFile,
        },
    )
    return ConfirmState(
        step=args.step,
        text=text,
        pointer=pointer,
        master=filled["master"],
        namedFolder=filled["namedFolder"],
        answers=filled["answers"],
        edited=filled["edited"],
        webCheck=filled["webCheck"],
        heldFile=filled["heldFile"],
    )


def _matches_existing_stage7_no_change_card(
    card_record: dict[str, Any] | None,
    *,
    probe: str,
    answer_text: str,
) -> bool:
    """True when the matched Stage 7 card is already the explicit no-change Confirm preview for this reply."""
    if not isinstance(card_record, dict):
        return False
    fp = card_record.get("fingerprint")
    if not isinstance(fp, dict) or fp.get("stage7_no_change_confirm") is not True:
        return False
    payload = card_record.get("payload")
    if not isinstance(payload, dict) or payload.get("stage") != "7":
        return False
    card_answers = payload.get("answers")
    if not isinstance(card_answers, str):
        return False
    if not (
        (answers_mean_no_change(card_answers) or answers_mean_skip(card_answers))
        and isinstance(payload.get("edited"), str)
        and payload.get("webCheck") is not None
    ):
        return False
    norm_card = card_answers.strip().casefold()
    probe_is_no_change = answers_mean_no_change(probe) or answers_mean_skip(probe)
    if not probe_is_no_change:
        return True
    if probe.strip().casefold() == norm_card:
        return True
    return bool(answer_text.strip() and answer_text.strip().casefold() == norm_card)


def _confirm_path(
    args: StageArgs,
    pointer: Pointer,
    genre: str | None,
    *,
    open_card: bool,
    inherited_keep: bool,
) -> ConfirmState | dict[str, Any]:
    """Resolve the confirm phase against the waiting card.

    A refusal is returned unchanged as a dict. The resolved fields come back
    as a ConfirmState and are fed to the body builder.
    """
    essay_id = args.essay_id
    stage = args.stage
    step = args.step
    look = args.look
    text = look.strip() if isinstance(look, str) else ""
    if step != SAVE:
        return ConfirmState(
            step=step,
            text=text,
            pointer=pointer,
            master=args.master,
            namedFolder=args.namedFolder,
            answers=args.answers,
            edited=args.edited,
            webCheck=args.webCheck,
            heldFile=args.heldFile,
        )
    named = press_confirm_stage(args.cardAction)
    if named is None:
        named = press_confirm_stage(look)
    press_target = (stage if named == "" else named) if named is not None else None
    card_record = _card_record(essay_id, stage, args.previewFingerprint)
    card_matches = args.cardAction == CARD_CONFIRM and card_record is not None
    probe = look if isinstance(look, str) else ""
    answer_text = args.answers if isinstance(args.answers, str) else ""
    already_no_change_card = card_matches and _matches_existing_stage7_no_change_card(
        card_record,
        probe=probe,
        answer_text=answer_text,
    )
    # "All fine" or "skip" is the answer. A waiting questions card copied into that same call
    # does not save, whereas confirming an already-opened no-change Confirm card saves and advances.
    stage7_no_change = (
        stage == "7"
        and not already_no_change_card
        and (
            answers_mean_no_change(probe)
            or answers_mean_no_change(answer_text)
            or answers_mean_skip(probe)
            or answers_mean_skip(answer_text)
        )
    )
    no_card_no_change = (not card_matches) and (
        answers_mean_no_change(probe) or answers_mean_no_change(answer_text)
    )
    if stage7_no_change or no_card_no_change:
        # "All fine" / "skip" opens the Confirm card. It does not save on this call.
        return _resolve_no_change_preview(args, text, pointer)
    validated = _validate_save_card(
        args,
        pointer,
        genre,
        press_target=press_target,
        card_record=card_record,
        card_matches=card_matches,
        open_card=open_card,
        inherited_keep=inherited_keep,
    )
    if isinstance(validated, dict):
        return validated
    pointer, look, text = validated
    return _hydrated_confirm_state(
        args,
        pointer,
        text,
        look,
        card_record,
        card_matches=card_matches,
    )


def _own_door_card(
    opened: dict[str, object] | None, essay_id: str, stage: str
) -> dict[str, object] | None:
    """The door card when it names this sequence and this stage."""
    if not isinstance(opened, dict) or opened.get("ok") is False:
        return None
    card = opened.get("card")
    if not isinstance(card, dict) or card.get("kind") != "confirm":
        return None
    if card.get("essay_id") != essay_id or card.get("stage") != stage:
        return None
    digest = opened.get("previewFingerprint") or card.get("digest")
    if not isinstance(digest, str) or len(digest) != 64:
        return None
    if card.get("digest") not in (None, digest):
        return None
    return opened


def door_card_reply(essay_id: str) -> dict[str, object] | None:
    """Confirm card for this sequence's open stage.

    A fresh stage 1, with nothing saved, gets that stage's door card.
    New version from the edited file starts the child on stage 1 and returns that card.
    A card from another sequence is not returned.
    """
    pointer = load_pointer(essay_id)
    if pointer.get("closed") is True:
        return None
    current = pointer.get("current")
    if not isinstance(current, str) or not stage_uses_confirm_card(current):
        return None
    saved = pointer.get("saved") or []
    if current in saved:
        return None
    replay = _replay_confirm_card(essay_id, current, brief_genre(essay_id), pointer, None)
    own = _own_door_card(replay, essay_id, current)
    if own is not None:
        return own
    if current == "1" and not saved:
        return _own_door_card(_draft_next_card(essay_id, "1"), essay_id, "1")
    return None


def _pointer_lost(
    essay_id: str,
    stage: str,
    genre: str | None,
    *,
    open_card: bool,
) -> dict[str, object]:
    """The progress record moved after this call read it. The newer progress record stays."""
    fresh = load_pointer(essay_id)
    blocked = _stage_refusal(fresh, stage, genre, essay_id)
    if blocked is not None:
        return _confirm_blocked(essay_id, fresh, stage, genre, blocked, open_card=open_card)
    return refuse(
        "pointer",
        f"This step was saved in another chat. The current stage is {_stage_label(str(fresh['current']), genre)}.",
        next=f"Continue from {_stage_label(str(fresh['current']), genre)} in this chat.",
        current=fresh["current"],
        stage=stage,
        waiting_confirm=True,
        stored=False,
        advanced=False,
        wrote=False,
    )


def _confirm_blocked(
    essay_id: str,
    pointer: Pointer,
    stage: str,
    genre: str | None,
    blocked: dict[str, object],
    *,
    open_card: bool,
) -> dict[str, object]:
    """An already-saved stage does not replay its card. The draft card is for current."""
    current = pointer["current"]
    blocked["waiting_confirm"] = False
    blocked["stored"] = False
    blocked["advanced"] = False
    blocked["repost"] = False
    blocked.pop("card", None)
    blocked.pop("cardAction", None)
    blocked.pop("previewFingerprint", None)
    saved = pointer.get("saved") or []
    if pointer.get("closed") is True or current in saved:
        return write_closed_stage_next(blocked)
    opened = None
    if stage_uses_confirm_card(current) and current != stage:
        opened = _replay_confirm_card(essay_id, current, genre, pointer, None)
        if opened is None and open_card:
            opened = _run_card_only(essay_id, current, None, minting=False)
    opened_reply = opened if isinstance(opened, dict) else None
    card = opened_reply.get("card") if isinstance(opened_reply, dict) else None
    digest = opened_reply.get("previewFingerprint") if isinstance(opened_reply, dict) else None
    if (
        isinstance(opened_reply, dict)
        and isinstance(card, dict)
        and card.get("essay_id") == essay_id
        and card.get("stage") == current
        and card.get("stage") != stage
        and opened_reply.get("cardAction") == "save"
        and isinstance(digest, str)
        and len(digest) == 64
    ):
        blocked["card"] = card
        if opened_reply.get("cardAction"):
            blocked["cardAction"] = opened_reply["cardAction"]
        if opened_reply.get("previewFingerprint"):
            blocked["previewFingerprint"] = opened_reply["previewFingerprint"]
        return write_blocked_card_next(
            blocked,
            opened_reply.get("next"),
            stage=current,
            title=stage_title(current, genre),
        )
    return write_stage_next(blocked, missing_confirm_next(current, stage_title(current, genre)))


def _opening_look(essay_id: str) -> str:
    """A next-stage draft the assignment check can hold. Daily use stays empty."""
    cached = cached_approved_look(essay_id)
    if cached:
        return cached
    lines = attach_basics_pass(essay_id)
    if not lines:
        return ""
    return "\n".join(lines)


def _next_card_look(essay_id: str, stage: str) -> str:
    """Opening note the next Confirm card can save. The brief's own names stay in it."""
    lines: list[str] = []
    opening = _opening_look(essay_id)
    if opening:
        lines.extend(line for line in opening.splitlines() if line)
    text = "\n".join(lines)
    for extra in opening_card_lines(essay_id, stage):
        if extra.casefold() not in text.casefold():
            lines.append(extra)
            text = "\n".join(lines)
    return "\n".join(lines)


def _draft_next_card(essay_id: str, following: str) -> dict[str, object]:
    """One card-only draft of the next stage. It does not move the progress record.

    Student-answer rules (part names, Entry N, house words) stay off this assign.
    They run when the student later writes that stage.
    """
    return _run_card_only(
        essay_id,
        following,
        _next_card_look(essay_id, following),
        minting=True,
    )


def _expects_next_card(following: str | None) -> bool:
    """True when this advance must carry the next stage's Confirm card."""
    return bool(following) and stage_uses_confirm_card(following or "")


def _mint_stage_allowed(pointer: Pointer, stage: str) -> bool:
    """The next card may be assigned while the progress record is still on the stage being confirmed."""
    if pointer.get("closed") is True or stage in (pointer.get("saved") or []):
        return False
    current = pointer.get("current")
    if current not in STAGE_ORDER:
        return False
    return next_stage(current) == stage


def _hold_confirm(
    essay_id: str,
    stage: str,
    genre: str | None,
    pointer: Pointer,
    card_digest: str | None,
    opened: dict[str, Any] | None,
    following: str,
) -> dict[str, object]:
    """The next card was not assigned. The progress record and the waiting card stay."""
    reason = "The next Confirm card was not returned. This step was not saved."
    code = "card"
    if isinstance(opened, dict):
        if isinstance(opened.get("reason"), str) and opened["reason"].strip():
            reason = f"{opened['reason'].strip()} This step was not saved."
        if isinstance(opened.get("refused"), str) and opened["refused"].strip():
            code = opened["refused"].strip()
    held = _reoffer_confirm(
        essay_id,
        stage,
        genre,
        pointer,
        card_digest,
        code=code,
        reason=reason,
    )
    held["next_card_stage"] = following
    held["advanced"] = False
    held["stored"] = False
    return held


def _attach_minted_card(
    body: dict[str, object],
    opened: dict[str, object],
    fields: dict[str, object],
) -> dict[str, object]:
    """Put the already-minted next card on a confirm that has been stored."""
    body["repost"] = False
    body["card"] = fields["card"]
    body["cardAction"] = fields["cardAction"]
    body["previewFingerprint"] = fields["previewFingerprint"]
    chain = body.get("next_run") or body.get("blocked") or body.get("final_word")
    nxt = opened.get("next")
    if not chain and isinstance(nxt, str) and nxt.strip():
        write_stage_next(body, nxt)
    if "status" not in body:
        status = opened.get("status")
        if isinstance(status, list) and any(isinstance(line, str) and line for line in status):
            body["status"] = [line for line in status if isinstance(line, str) and line]
    questions = opened.get("questions")
    if isinstance(questions, list) and questions:
        body["questions"] = questions
    return body


def _mark_explicit_end(body: dict[str, object]) -> dict[str, object]:
    """Stage 5 and the last stage advance with no Confirm card. That end is named."""
    body["repost"] = False
    body.pop("card", None)
    body.pop("cardAction", None)
    body.pop("previewFingerprint", None)
    body["explicit_end"] = True
    return body


def _render_stage10_before_close(
    body: dict[str, object],
    essay_id: str,
    stage: str,
    genre: str | None,
    pointer: Pointer,
    card_digest: str | None,
) -> dict[str, object] | None:
    """Check and copy the reviewed Word file before the progress record can close.

    A missing file, a failed check, or a review-hash mismatch keeps the
    Confirm card and leaves the sequence closed flag false. The tracking note
    is not recorded as final.
    """
    rendered = write_stage10(essay_id)
    written = rendered.pop("sequence_written", False) is True and rendered.get("ok") is True
    if written:
        body["final_word"] = rendered
        delivery = rendered.get("delivery")
        if isinstance(delivery, dict):
            body["delivery"] = delivery
        return None
    reason_raw = rendered.get("reason")
    reason = reason_raw if isinstance(reason_raw, str) else ""
    if not reason.strip():
        reason = "The final Word file was not written. This step was not saved."
    code_raw = rendered.get("refused")
    code = code_raw if isinstance(code_raw, str) else ""
    if not code.strip():
        code = "stage"
    held = _reoffer_confirm(
        essay_id,
        stage,
        genre,
        pointer,
        card_digest,
        code=code.strip(),
        reason=reason.strip(),
    )
    held["closed"] = False
    held["ok"] = False
    return held


def _with_plan_encourage(
    body: dict[str, object],
    essay_id: str,
    stage: str,
    plan_text: str | None,
) -> dict[str, object]:
    """One plan question after Stage 3 is stored. Silence still leaves the save in place."""
    if stage != "3" or body.get("stored") is not True or not isinstance(plan_text, str):
        return body
    return attach_plan_encourage(body, essay_id, plan_text)


def _cache_approved_look(essay_id: str, stage: str, look: str) -> None:
    if stage == "5":
        return
    remember_approved_look(essay_id, look)


def _snapshot_stage_save(
    essay_id: str, stage: str, look: str | None, body: dict[str, object]
) -> None:
    """Auto-snapshot after a stage save that stored. A refusal writes no snapshot."""
    if body.get("stored") is not True:
        return
    snapshot_after_stage_save(essay_id, stage, look if isinstance(look, str) else "")


def _commit_with_next_card(
    body: dict[str, object],
    essay_id: str,
    stage: str,
    genre: str | None,
    pointer: Pointer,
    updated: Pointer,
    note,
    note_text: str,
    following: str | None,
    card_digest: str | None,
    plan_text: str | None = None,
    *,
    approved_look: str | None = None,
    open_card: bool,
) -> dict[str, object]:
    """One write advances the progress record and stores the tracking note.

    The next stage's Confirm card is not assigned on this path. A missing card
    does not roll the save back. Both waiting fields are cleared. Stage 10
    copies the reviewed Word file before the progress record can close. Stage 5 and
    the last stage name an advance with no card.
    """
    if stage == "10":
        held = _render_stage10_before_close(body, essay_id, stage, genre, pointer, card_digest)
        if held is not None:
            return held
    pending_next = inherited_lock_pending(essay_id, following)
    cache_look = approved_look if isinstance(approved_look, str) and approved_look.strip() else None
    committed = _commit_saved_stage(
        body,
        essay_id,
        stage,
        genre,
        pointer,
        updated,
        note,
        note_text,
        digest=card_digest,
        open_card=open_card,
        cache_look=cache_look,
    )
    if committed.pointer is None:
        return committed.body
    updated = committed.pointer
    body["advanced"] = following is not None
    body["closed"] = following is None
    following_title = stage_title(following, genre) if following else ""
    write_following_stage_next(body, following, following_title)
    finished = finish_stage_reply(
        body,
        essay_id,
        stage,
    )
    if finished.get("delivery_speech") == "critical-review" and isinstance(
        finished.get("next"), str
    ):
        write_critical_reviews_next(finished)
    if pending_next is not None and following:
        finished = attach_inherited_lock_ask(finished, essay_id, following, pending_next)
    elif not _expects_next_card(following):
        finished = _mark_explicit_end(finished)
    else:
        finished["repost"] = False
        finished.pop("card", None)
        finished.pop("cardAction", None)
        finished.pop("previewFingerprint", None)
    finished = _with_plan_encourage(finished, essay_id, stage, plan_text)
    _snapshot_stage_save(
        essay_id,
        stage,
        approved_look if isinstance(approved_look, str) else "",
        finished,
    )
    return finished


_CARD_FIELDS = ("master", "namedFolder", "answers", "edited", "webCheck", "heldFile")


def _replay_confirm_card(
    essay_id: str,
    stage: str,
    genre: str | None,
    pointer: Pointer,
    card_digest: str | None,
) -> dict[str, object] | None:
    """The waiting Confirm card. Typed Confirm, yes, or ok shows it again."""
    record = _card_record(essay_id, stage, card_digest)
    if record is None:
        record = _card_record(essay_id, stage, waiting_digest(pointer, stage))
    if record is None:
        record = latest_draft(essay_id, TOOL, stage=stage)
    if record is None:
        return None
    digest = record.get("digest")
    if not isinstance(digest, str) or not digest:
        return None
    revisit = revisit_window(pointer) and stage in {"2", "3"}
    line = _confirm_line(stage, genre, revisit=revisit)
    title = stage_title(stage, genre)
    card = confirm_card(
        essay_id,
        stage,
        digest,
        line,
        stage_title=title,
    )
    replayed: dict[str, Any] = {
        "card": card,
        "digest": digest,
        **confirm_reply_fields(digest),
        "confirm_line": line,
        "stored": False,
        "advanced": False,
        "wrote": False,
    }
    return write_stage_next(replayed, card_next(stage, title))


def _reoffer_confirm(
    essay_id: str,
    stage: str,
    genre: str | None,
    pointer: Pointer,
    card_digest: str | None,
    *,
    reason: str,
    code: str = "confirm-card",
    lead: str | None = None,
) -> dict[str, object]:
    """A confirm that does not save still leaves the Confirm card, or a next ask.

    ``lead`` is the spoken next when this draft was refused for a missing
    source or bibliography. It replaces the card ask and keeps the card.
    Other refusals still name the card. When no card can be replayed, the
    typed-yes fallback stays.
    """
    replay = _replay_confirm_card(essay_id, stage, genre, pointer, card_digest)
    extra: dict[str, object] = {
        "stage": stage,
        "step": SAVE,
        "current": pointer["current"],
        "waiting_confirm": True,
        "stored": False,
        "advanced": False,
        "wrote": False,
    }
    if replay:
        extra.update(replay)
    reoffer_next = extra.pop("next", None)
    if not isinstance(reoffer_next, str) or not reoffer_next.strip():
        reoffer_next = (
            lead.strip()
            if isinstance(lead, str) and lead.strip()
            else "Open the Confirm card for this step, or ask me to show it again."
        )
    refused = refuse(code, reason, next=reoffer_next, **extra)
    return write_reoffer_next(
        refused,
        lead=lead,
        replayed=replay is not None,
        stage=stage,
        title=stage_title(stage, genre),
    )


def _card_record(essay_id: str, stage: str, card_digest: str | None):
    """Draft named by the Confirm card, when it is this stage's draft."""
    if not isinstance(card_digest, str) or not card_digest.strip():
        return None
    record = load_draft_by_digest(essay_id, TOOL, card_digest.strip())
    if record is None:
        return None
    payload = record.get("payload")
    if not isinstance(payload, dict):
        return None
    if payload.get("essay_id") != essay_id or payload.get("stage") != stage:
        return None
    return record


def _hydrate_card(
    text: str,
    look: str | None,
    record: dict[str, Any] | None,
    fields: dict[str, object],
) -> tuple[str, dict[str, Any]]:
    """Fill omitted Confirm fields from the card draft. A different look stays a new payload."""
    if record is None:
        return text, fields
    payload = record["payload"]
    omitted = look is None or (isinstance(look, str) and not look.strip())
    saved_look = payload.get("look")
    if omitted and isinstance(saved_look, str):
        text = saved_look.strip()
    filled = dict(fields)
    for key in _CARD_FIELDS:
        if filled.get(key) is None and key in payload:
            filled[key] = payload[key]
    return text, filled


def _superseded_card(
    essay_id: str,
    stage: str,
    pointer: Pointer,
    card_digest: str | None,
) -> bool:
    """True when this card is an older draft of the same stage than the one waiting."""
    record = _card_record(essay_id, stage, card_digest)
    if record is None:
        return False
    card = record.get("digest")
    waiting = waiting_digest(pointer, stage)
    if waiting is not None:
        return card != waiting
    payload = record.get("payload")
    look = payload.get("look") if isinstance(payload, dict) else None
    note_look = read_note_look(essay_id, stage)
    if isinstance(note_look, str) and isinstance(look, str) and look != note_look:
        return True
    latest = latest_draft(essay_id, TOOL, stage=stage)
    if isinstance(latest, dict) and latest.get("digest") != card:
        return True
    return False


def _older_card(
    essay_id: str,
    stage: str,
    genre: str | None,
    pointer: Pointer,
) -> dict[str, object]:
    return _reoffer_confirm(
        essay_id,
        stage,
        genre,
        pointer,
        None,
        code="preview",
        reason=(
            "That card is an older draft of this step. "
            "Show the latest draft again before it can be saved."
        ),
    )


def _stale_confirm_body(
    essay_id: str,
    stage: str,
    pointer: Pointer,
    digest: object,
    look_text: str,
) -> bool:
    """True unless this confirm is the waiting draft and that draft's look."""
    waiting = waiting_digest(pointer, stage)
    if waiting is not None:
        if digest != waiting:
            return True
        record = load_draft_by_digest(essay_id, TOOL, waiting)
        payload = record.get("payload") if isinstance(record, dict) else None
        if not isinstance(payload, dict):
            return True
        return payload.get("look") != look_text
    note_look = read_note_look(essay_id, stage)
    if isinstance(note_look, str) and note_look != look_text:
        return True
    latest = latest_draft(essay_id, TOOL, stage=stage)
    if not isinstance(latest, dict) or latest.get("digest") != digest:
        return True
    payload = latest.get("payload")
    if not isinstance(payload, dict):
        return True
    return payload.get("look") != look_text


def _stage_refusal(
    pointer: Pointer,
    stage: str,
    genre: str | None,
    essay_id: str | None = None,
) -> dict[str, object] | None:
    current = pointer["current"]
    if pointer.get("closed"):
        if isinstance(essay_id, str) and essay_id.strip():
            if missing_stored_final_word(essay_id):
                stopped = refuse("word", MISSING_FINAL_WORD, next=MISSING_FINAL_WORD)
                reason = stopped.get("reason")
                return write_stage_next(stopped, say(reason if isinstance(reason, str) else ""))
        return refuse(
            "stage",
            "The last stage is already saved. Ask me to show the finished step. "
            "This tool does not submit.",
            next="Ask me to show the finished step, or start a new sequence.",
        )
    window = revisit_window(pointer)
    if window and stage in {"2", "3"}:
        if stage == "3" and pointer.get("revisit_open") == "2":
            if genre == "report":
                reason = "Save purpose and scope first. Then save the plan before the first draft."
            elif genre == "essay":
                reason = "Save the thesis first. Then save the plan before the first draft."
            elif genre == "diary":
                reason = "Save the entries first. Then save the plan before the first draft."
            else:
                reason = "Save the earlier kept decision first. Then save the plan before the first draft."
            return refuse("stage", reason, next=reason)
        return None
    if stage == "5" and window and pointer.get("revisit_open"):
        return refuse(
            "stage",
            "Save the plan note first. The first draft waits until that save.",
            next="Save the plan note first, then return to the first draft.",
        )
    if stage == "5" and window and pointer.get("revisit_after_lock"):
        return refuse(
            "stage",
            "Save the plan again before the first draft. The earlier kept decision changed.",
            next="Save the updated plan first, then return to the first draft.",
        )
    if stage in pointer["saved"]:
        return refuse(
            "stage",
            f"{_stage_label(stage, genre)} is already saved. The current stage is {_stage_label(current, genre)}.",
            next=f"Continue from {_stage_label(current, genre)} in this chat.",
        )
    if stage != current:
        return refuse(
            "stage",
            (
                f"The current stage is {_stage_label(current, genre)}. "
                f"Finish that step in this chat before {_stage_label(stage, genre)}."
            ),
            next=f"Finish {_stage_label(current, genre)} in this chat first.",
        )
    return None


def _stage5_held(
    pointer: Pointer,
    gate: dict[str, Any],
    blockers: list[dict[str, str]],
) -> dict[str, object]:
    """A failed north-star or a notes-shaped draft does not store and does not advance."""
    if blockers:
        code = blockers[0].get("code") or "argument"
        reason = (
            blockers[0].get("reason")
            or "Write your first draft carries the report or essay argument."
        )
    else:
        code = "north-star"
        reason = gate.get("reason") or "The first draft does not pass the assignment check yet."
    line = stage5_chat_line(reason, "The first draft is not ready yet.")
    refused = refuse(
        code,
        reason,
        next=say(line),
        advanced=False,
        current=pointer["current"],
        north_star=gate,
        blockers=blockers,
        quiet=True,
        step="5",
        checklist_in_chat=False,
        chat=line,
        confirm_line=line,
    )
    return write_stage_next(refused, say(line))


def _confirm_line(stage: str, genre: str | None, *, revisit: bool = False) -> str:
    return confirm_line(stage, genre, revisit=revisit)
