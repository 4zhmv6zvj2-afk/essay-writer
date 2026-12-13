"""Record feedback on the same essay. Does not write a new Word file."""

from __future__ import annotations

from essay_writer.student_voice import say
from essay_writer.word.validate import inspect_pack
from essay_writer.workspace.confirm import (
    PREVIEW,
    SAVE,
    confirm_ready,
    consume_draft,
    now,
    phase_refusal,
    refuse,
    save_draft,
)
from essay_writer.workspace.known_paths import guard_write_door
from essay_writer.workspace.paths import sequence_write_error, work_dir
from essay_writer.workspace.state import guard_damaged_records, load_state, save_state

TOOL = "essay_revise"


@guard_damaged_records
def essay_revise(
    essay_id: str,
    message: str,
    step: str | None = None,
    pack: dict[str, object] | None = None,
) -> dict[str, object]:
    id_error = sequence_write_error(essay_id)
    if id_error:
        return refuse(
            "essay-id",
            id_error,
            next="Choose an existing essay ID, then ask to revise again.",
        )
    phase = phase_refusal(step)
    if phase:
        return phase

    blocked = guard_write_door(work_dir(essay_id))
    if blocked:
        return blocked
    if not isinstance(message, str) or not message.strip():
        return refuse(
            "revise",
            "message says what to change. I do not invent the revision.",
            next="Say what to change.",
        )
    state = load_state(essay_id)
    has_research = any((state.get("research") or {}).get(depth) for depth in ("summary", "full"))
    has_word = bool(state.get("word"))
    if not has_research and not has_word:
        return refuse(
            "revise",
            "Nothing is confirmed yet. Confirm research, or Word, before revise.",
            next="Confirm your research or Word file first, then ask to revise.",
        )
    from essay_writer.citations.writer_markers import check_writer
    from essay_writer.research.saved_sources import (
        list_written,
        load_citation_list,
        writer_sources_lines,
    )

    written = list_written(essay_id)
    listed_entries = load_citation_list(essay_id)["entries"] if written else []
    saved_sources = writer_sources_lines(essay_id) if written else []
    msg_issue = check_writer(
        message,
        listed_entries,
        require_known_ids=written,
        forbid_author_year=written,
    )
    if msg_issue is not None:
        extra: dict[str, object] = {"wrote": False, "stored": False, "found": list(msg_issue.found)}
        if saved_sources:
            extra["saved_sources"] = saved_sources
        return refuse(
            msg_issue.code,
            msg_issue.reason,
            next=(
                "Replace any bare citations in your revision note with saved-source markers, "
                "then try again."
            ),
            **extra,
        )
    if isinstance(pack, dict):
        pack_issue = check_writer(
            pack,
            listed_entries,
            require_known_ids=written,
            forbid_author_year=written,
        )
        if pack_issue is not None:
            extra = {"wrote": False, "stored": False, "found": list(pack_issue.found)}
            if saved_sources:
                extra["saved_sources"] = saved_sources
            return refuse(
                pack_issue.code,
                pack_issue.reason,
                next=(
                    "Replace any bare citations in the draft with saved-source markers, "
                    "then try again."
                ),
                **extra,
            )
    note = message.strip()
    # A revision note can carry the ask for shorter citations. The limit is
    # kept on the sequence, and a proposed draft is cut to it here.
    from essay_writer.citations.shorter_citations import (
        apply_short_cite_request,
        remember_limit,
        shorten_sections,
    )

    short_report = apply_short_cite_request(essay_id, note, answers=note, persist=False)
    note = short_report["text"]
    if isinstance(pack, dict) and isinstance(short_report.get("limit"), int):
        sections = pack.get("sections")
        if isinstance(sections, list):
            cut_sections, cut = shorten_sections(sections, short_report["limit"])
            if cut:
                pack = dict(pack)
                pack["sections"] = cut_sections
                short_report["cut"] = list(short_report.get("cut") or []) + cut
                short_report["applied"] = True
    report = None
    if pack is not None:
        report = inspect_pack(essay_id, pack)
        hard = [
            item for item in report["blockers"] if item["code"] in {"not-in-sources", "cross-essay"}
        ]
        if hard:
            return refuse(
                hard[0]["code"],
                hard[0]["reason"],
                next="Use only gathered sources from this essay, then ask to revise again.",
                blockers=report["blockers"],
            )
    payload: dict[str, object] = {"essay_id": essay_id, "message": note}
    if pack is not None:
        payload["pack"] = pack
    fingerprint = {
        "files": {} if report is None else report["files"],
        "word": sorted((state.get("word") or {}).keys()),
    }
    body: dict[str, object] = {
        "ok": True,
        "essay_id": essay_id,
        "step": step,
        "wrote": False,
        "stored": False,
        "message": note,
        "word_rewritten": False,
        "proposed_blockers": [] if report is None else report["blockers"],
        "proposed_notes": [] if report is None else report["notes"],
        "same_arguments_required": True,
        "next": say(
            "Say yes to keep this step. This records the note and does not write a Word file. "
            "A changed draft still needs a check, then Word."
        ),
    }
    _quiet_revise(essay_id, body)
    _attach_short_report(body, short_report)
    if step == PREVIEW:
        body["digest"] = save_draft(essay_id, TOOL, payload, fingerprint)
        if body.get("quiet") is not True:
            from essay_writer.diagnostics.build_status import begin_mid_build

            body["status"] = begin_mid_build(essay_id, "work")
            body["mid_started"] = True
        return body
    ready = confirm_ready(essay_id, TOOL, payload, fingerprint)
    if ready.get("ok") is False:
        ready["step"] = SAVE
        ready["word_rewritten"] = False
        return ready
    if short_report.get("asked") and isinstance(short_report.get("limit"), int):
        remember_limit(essay_id, short_report["limit"])
    state = load_state(essay_id)
    entry = {
        "digest": ready["digest"],
        "message": note,
        "confirmed_at": now(),
        "word_stale": bool(state.get("word")),
        "proposed_pack": pack is not None,
    }
    state.setdefault("revisions", []).append(entry)
    save_state(essay_id, state)
    consume_draft(essay_id, TOOL, payload)
    body["stored"] = True
    body["digest"] = ready["digest"]
    body["word_stale"] = entry["word_stale"]
    body["confirmed_at"] = entry["confirmed_at"]
    _quiet_revise(essay_id, body)
    if body.get("quiet") is not True:
        from essay_writer.diagnostics.build_status import complete_job

        body["status"] = complete_job(essay_id)
    return body


def _attach_short_report(body: dict[str, object], report: dict[str, object] | None) -> None:
    """Say the cite length the ask set, and how many long stretches were cut."""
    if not isinstance(report, dict):
        return
    limit = report.get("limit")
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
        return
    raw_cut = report.get("cut")
    cut = raw_cut if isinstance(raw_cut, list) else []
    if report.get("applied") is not True and not cut and report.get("asked") is not True:
        return
    from essay_writer.citations.citation_limits import in_line
    from essay_writer.citations.shorter_citations import short_line

    body["cite_short"] = {"limit": limit, "cut": len(cut)}
    body["cite_short_line"] = short_line(limit)
    in_line(body, "cite_short_line")


def _quiet_revise(essay_id: str, body: dict[str, object]) -> bool:
    """Middle revise during the first draft stays quiet unless the call was refused."""
    from essay_writer.stages.stage_state import in_first_draft
    from essay_writer.word.word_log import QUIET_STEP, mark_quiet

    if body.get("ok") is False or not in_first_draft(essay_id):
        return False
    mark_quiet(body, QUIET_STEP, step="revise")
    return True
