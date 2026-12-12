"""Essay Bot. Helpful friend.

One student-facing personality, whichever stage is calling. The confirm
ledger stays in essay_writer.workspace.confirm. confirm_gate runs before a stage save.
Sequence-delete speech stays here. Mid-build progress sentences are said from
here. A stage save is a clickable Confirm card from this layer.
Research, writing, and independent review stay behind the curtain.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, NamedTuple

from essay_writer.brief import assignment_gate as essay_assignment_gate
from essay_writer.brief.assignment_gate import assignment_gate, mark_scheme_text
from essay_writer.prompt_loader import text
from essay_writer.student_voice import say, speak
from essay_writer.workspace.confirm import PREVIEW, refuse
from essay_writer.workspace.durable import replace_text
from essay_writer.workspace.paths import workspace_root
from essay_writer.workspace.state import load_state, refusal_for_damage, save_state, state_lock

# Canonical client-language rule. Shells and the bot sheet use this text.
LANGUAGE = (
    "Default to English in student chat. Match the language of the student's current "
    "message: reply in the same language family they used. Word files, stages, "
    "helpers, Harvard Referencing, not-in-sources, and tool names stay English "
    "unless the brief requires otherwise. Do not translate authors, journals, paper "
    "titles, DOIs/URLs, Harvard cites, module ids, tool names, or file names."
)

CHECKLIST_WALK = text("chat/chat.md", "checklist_walk")

# Delete uses the same Confirm card as a stage save. A typed yes still does not remove.

_FILE_ONLY = frozenset({"annotation.docx", "download-list.docx", "papers.zip"})
CRITICAL_REVIEWS_ZIP = "critical-reviews.zip"


CARD_CONFIRM = "save"
CARD_NOT_YET = "not_yet"
_TYPED_SAVE = frozenset({"confirm", "yes", "ok"})

_PRESS_CONFIRM = re.compile(
    r"^press confirm(?: for stage (?P<stage>[0-9]+[a-z]?|annotated[- ]bibliography|critical[- ]review|n))?$",
    re.IGNORECASE,
)


def confirm_reply_fields(digest: str) -> dict[str, str]:
    """The save call copies these. They are the waiting draft, not a new digest."""
    return {"cardAction": CARD_CONFIRM, "previewFingerprint": digest}


def confirm_card(
    essay_id: str,
    stage: str,
    digest: str,
    summary: str,
    *,
    stage_title: str,
) -> dict[str, object]:
    """One chat card. The label stays on the action. Speech does not scrub it."""
    return {
        "deliver": "chat",
        "kind": "confirm",
        "name": stage_title,
        "essay_id": essay_id,
        "stage": stage,
        "digest": digest,
        **confirm_reply_fields(digest),
        "text": summary,
        "actions": [
            {"id": CARD_CONFIRM, "label": "Confirm"},
            {"id": CARD_NOT_YET, "label": "Not yet"},
        ],
    }


def typed_save_word(value: str | None) -> bool:
    """True when the whole reply is Confirm, yes, or ok. The card id confirm is not this."""
    if not isinstance(value, str):
        return False
    token = re.sub(r"[^A-Za-z]+", "", value).casefold()
    return token in _TYPED_SAVE


def press_confirm_stage(value: str | None) -> str | None:
    """Stage named by a room press. Empty string means this call's stage. None if this is not a press."""
    if not isinstance(value, str):
        return None
    token = re.sub(r"\s+", " ", value).strip().strip(" .!\"'`")
    match = _PRESS_CONFIRM.fullmatch(token)
    if match is None:
        return None
    named = match.group("stage")
    if named is None or named.casefold() == "n":
        return ""
    lowered = named.casefold().replace(" ", "-")
    if lowered in {"annotated-bibliography", "critical-review"}:
        return lowered
    if named[-1].isalpha():
        return named[:-1] + named[-1].casefold()
    return named


def accept_card_pick(card_action: str | None):
    """None when the person picked the card. Any other reply refuses."""

    if card_action == CARD_CONFIRM:
        return None
    if card_action == CARD_NOT_YET:
        return refuse(
            "confirm-card",
            "Not yet leaves this step unsaved.",
            wrote=False,
            stored=False,
            advanced=False,
            next="Say yes to save this step, or say not yet to leave it.",
        )
    return refuse(
        "confirm-card",
        "A typed reply does not save this step. Pick the card in the draft reply.",
        wrote=False,
        stored=False,
        advanced=False,
    )


def delete_confirm_card(
    module: str,
    digest: str,
    summary: str,
    *,
    version: str | None = None,
) -> dict[str, object]:
    """Delete look, then the same Confirm / Not yet card. A typed yes does not remove."""
    label = version or module
    return {
        "deliver": "chat",
        "kind": "confirm",
        "name": f"Delete {label}",
        "essay_id": label,
        "digest": digest,
        **confirm_reply_fields(digest),
        "text": summary,
        "actions": [
            {"id": CARD_CONFIRM, "label": "Confirm"},
            {"id": CARD_NOT_YET, "label": "Not yet"},
        ],
    }


def card_next(stage: str, title: str) -> str:
    """One next step: the Confirm card, or Not yet. A typed reply does not save."""
    del stage
    return f"Open the Confirm card to save {title}, or choose Not yet to keep working in this chat."


# One sentence after the stage 9 save. Citations and the brief's person stay.
STAGE9_OWN_WORDS = text("chat/chat.md", "stage9_own_words")
# The one save that happens by itself. Said when stage 5 opens. No Confirm card.
STAGE5_SAVE_LINE = text("chat/chat.md", "stage5_save_line")


def saved_next(stage: str, title: str) -> str:
    """The student-facing step after a save. Host actions stay in the prompt.

    Stage 5 stores on its draft and has no Confirm card between it and stage 6.
    The line that opens stage 5 says the first full draft is saved when it is
    written, then shown. After stage 9, the student next line names the
    own-words rewrite.
    """
    lead = f"Start {title} in this chat."
    if stage == "10":
        return f"{STAGE9_OWN_WORDS} {lead}"
    if stage == "5":
        return f"{lead} {STAGE5_SAVE_LINE}"
    return lead


def missing_confirm_next(stage: str, title: str) -> str:
    """A refused Confirm still names the card. The turn does not end with no ask."""
    del stage
    return (
        f"Open the Confirm card for {title} in this chat. "
        "If you cannot use the card, type yes to save that step."
    )


def revisit_plan_next(title: str) -> str:
    return f"Open {title} in this chat, then start the first draft."


def stage7_lead(questions: list[str], title: str) -> str:
    """Stage 7 opens with the student line, then the questions and the Confirm card."""
    from essay_writer.student_turns import STAGE7_LINE

    if not questions:
        return f"{STAGE7_LINE} {card_next('7', title)}"
    numbered = " ".join(f"{index}. {question}" for index, question in enumerate(questions, 1))
    return (
        f"{STAGE7_LINE} "
        "Please answer these questions in this chat. "
        f"{numbered} "
        f"Then open the Confirm card to save {title}, "
        "or choose Not yet to keep working."
    )


def wait_next() -> str:
    return "Wait while this step finishes in this chat."


# First time the writer path needs independent review before Word. Spoken once per workspace.
EQR_FIRST_RUN_SPEECH = text("chat/chat.md", "eqr_first_run_speech")


def _eqr_first_run_marker_path() -> Path | None:

    root = workspace_root() / "Essay-writer"
    if not root.is_dir() and not os.environ.get("ESSAY_WRITER_ROOT"):
        try:
            root.mkdir(parents=True, exist_ok=True)
        except OSError:
            return None
    return root / ".eqr-first-run.json"


def _eqr_first_run_seen() -> bool:
    path = _eqr_first_run_marker_path()
    if path is None or not path.is_file():
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return False
    return isinstance(data, dict) and data.get("spoken") is True


def _mark_eqr_first_run_seen() -> None:
    path = _eqr_first_run_marker_path()
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    replace_text(path, json.dumps({"spoken": True}, indent=2) + "\n")


def _take_eqr_first_run_intro() -> str | None:
    if _eqr_first_run_seen():
        return None
    _mark_eqr_first_run_seen()
    return EQR_FIRST_RUN_SPEECH


def attach_eqr_first_run_speech(body: dict[str, object]) -> dict[str, object]:
    """Mark the one-time independent review path line on the writer Word door. Grok Bot and Grok Build share this."""
    stage = body.get("stage")
    if stage not in {"6", "9"} or body.get("eqr") == "PASS":
        return body
    intro = _take_eqr_first_run_intro()
    if intro:
        body["eqr_first_run_line"] = intro
    return body


_CURTAIN = re.compile(
    r"cli-prompt|agent-cli\.log|5-draft-scratch|status\S{0,40}\.txt|launching\s+cursor\s+cli|"
    r"\bcursor\s+cli\b|\bagent\s+--model\b|--model\b|\bmid_office_launch\b|"
    r"\b(?:Researcher|Writer|Reviewer|EQR)\b|\b(?:mid|front)[ -]office\b|"
    r"(?:Essay-writer|uploads|tracking|sequences)/",
    re.IGNORECASE,
)
_CURTAIN_FALLBACK = "I am still with you on this step. The next choice is in this chat."


def hide_curtain(text: str) -> str:
    """Student speech is what happened and what is next. Not the machinery."""
    if not isinstance(text, str) or not text:
        return text
    if _CURTAIN.search(text):
        return _CURTAIN_FALLBACK
    return text


def _hide_reply(body: dict[str, object]) -> dict[str, object]:
    """Drop the launch payload and any curtain echo from speech fields."""

    intro = body.pop("eqr_first_run_line", None)
    body.pop("mid_office_launch", None)
    for key in ("next", "chat", "reason", "confirm_line"):
        value = body.get(key)
        if isinstance(value, str):
            body[key] = hide_curtain(value)
    status = body.get("status")
    if isinstance(status, list):
        body["status"] = [hide_curtain(line) if isinstance(line, str) else line for line in status]
    if isinstance(intro, str) and intro.strip():
        tail = body.get("next")
        if isinstance(tail, str) and tail.strip():
            body["next"] = say(f"{intro} {tail}")
        else:
            body["next"] = say(intro)
    return body


def confirm_line(stage: str, genre: str | None, *, revisit: bool = False) -> str:
    """The same save line for every stage. The stage title comes from the overlay."""
    from essay_writer.stages.stage_llm import stage_settings, stage_title

    if revisit and stage == "2":
        return (
            "Confirm to save this kept decision, then save the plan "
            f"(**{stage_title('3', genre)}**) before the first draft."
        )
    if revisit and stage == "3":
        return f"Confirm to save the plan, then go to **{stage_title('5', genre)}**."
    item = stage_settings(stage, genre)
    following = item["next_stage"]
    if following:
        return f"Confirm to save your sentence for this stage and go to **{item['next_stage_title']}**."
    return "Confirm to save your sentence for this stage. The tool does not submit."


class BasicsOpening(NamedTuple):
    """One load: whether a brief is active, and the three opening lines."""

    active: bool
    lines: tuple[str, str, str]


_RUBRIC_FIRST_CELL_HEADERS = frozenset(
    {
        "criterion",
        "criteria",
        "item/criterion",
        "item/criteria",
        "item / criterion",
        "item / criteria",
        "marking criterion",
        "marking criteria",
        "assessment criterion",
        "assessment criteria",
        "component",
        "dimension",
        "aspect",
        "section",
        "element",
    }
)
_RUBRIC_TOTAL_CELLS = frozenset({"total", "overall"})


def _pipe_cells(line: str) -> list[str]:
    raw = line.strip()
    if raw.startswith("|"):
        raw = raw[1:]
    if raw.endswith("|"):
        raw = raw[:-1]
    return [re.sub(r"\s+", " ", re.sub(r"[*_`]+", "", cell)).strip() for cell in raw.split("|")]


def _is_markdown_separator_row(cells: list[str]) -> bool:
    return bool(cells) and all(not cell or set(cell) <= set("-: ") for cell in cells)


def _format_plain_list(items: list[str]) -> str:
    if len(items) == 1:
        return items[0]
    if len(items) == 2:
        return f"{items[0]} and {items[1]}"
    return f"{', '.join(items[:-1])}, and {items[-1]}"


def _markdown_table_scores_summary(scheme: str, matched_index: int, band: str) -> str:
    """Plain-English summary for a Markdown rubric table row. Never emits raw pipes."""
    lines = scheme.splitlines()
    matched_cells = _pipe_cells(lines[matched_index])
    non_empty = [cell for cell in matched_cells if cell and not set(cell) <= set("-: ")]
    if not non_empty:
        return band

    next_is_sep = False
    for line in lines[matched_index + 1 :]:
        if not line.strip():
            break
        if "|" in line:
            next_is_sep = _is_markdown_separator_row(_pipe_cells(line))
        break

    first_folded = non_empty[0].casefold()
    is_header = next_is_sep or first_folded in _RUBRIC_FIRST_CELL_HEADERS
    if is_header:
        top_label = next(
            (cell for cell in non_empty if band.casefold() in cell.casefold()),
            band,
        )
        criteria: list[str] = []
        seen: set[str] = set()
        for line in lines[matched_index + 1 :]:
            if not line.strip() or "|" not in line:
                break
            cells = _pipe_cells(line)
            if _is_markdown_separator_row(cells) or not cells:
                continue
            name = cells[0].strip(" .:—-")
            folded = name.casefold()
            if (
                not name
                or folded in _RUBRIC_FIRST_CELL_HEADERS
                or folded in _RUBRIC_TOTAL_CELLS
                or folded in seen
            ):
                continue
            seen.add(folded)
            criteria.append(name)
        if criteria:
            summary = f"{_format_plain_list(criteria)} (top band: {top_label})"
        else:
            summary = top_label
    elif len(non_empty) >= 2:
        summary = f"{non_empty[0]}: {'; '.join(non_empty[1:])}"
    else:
        summary = non_empty[0]

    summary = re.sub(r"\s+", " ", summary.replace("|", " ")).strip().rstrip(".")
    if not summary or band.casefold() not in summary.casefold():
        return band
    return summary


def _three_opening_lines(essay_id: str, record: dict[str, Any]) -> tuple[str, str, str]:
    """The three opening lines from an assignment record this ask already loaded."""
    scheme = mark_scheme_text(essay_id)
    band = record.get("highest_band") if isinstance(record.get("highest_band"), str) else ""
    snippet = ""
    if record.get("mark_scheme") and band:
        for index, line in enumerate(scheme.splitlines()):
            if band.casefold() in line.casefold() and line.strip():
                if "|" in line:
                    snippet = _markdown_table_scores_summary(scheme, index, band)
                else:
                    snippet = re.sub(r"\s+", " ", line).strip()
                break
    from essay_writer.brief.brief_contract import FINDINGS_HOW_TO_SCORE_HIGH, FINDINGS_NONE

    # The assignment label picks the sentence. A later type uses the same label.
    kind = record.get("findings_opening")
    if kind == FINDINGS_HOW_TO_SCORE_HIGH and record.get("mark_scheme") and band:
        from essay_writer.brief.diary import top_column_quote

        quoted = top_column_quote(scheme, band)
        scores = f"How to score high: {quoted}."
    elif kind == FINDINGS_NONE or not record.get("mark_scheme"):
        if essay_assignment_gate.percentage_weights_only(essay_id):
            scores = essay_assignment_gate.PERCENTAGE_WEIGHTS
        else:
            scores = essay_assignment_gate.NO_MARK_SCHEME
    elif snippet:
        scores = f"The mark scheme scores {snippet}."
    elif band:
        scores = f"The mark scheme scores {band}."
    else:
        scores = "The mark scheme is on this module and does not name what it scores."
    format_line = essay_assignment_gate.format_gap_line(essay_id, record.get("format"))
    question_line = essay_assignment_gate.question_gap_line(essay_id, record.get("question"))
    return scores, format_line, question_line


def read_basics_opening(essay_id: str) -> BasicsOpening:
    """Whether a brief is active, and the three opening lines.

    One draft ask loads the assignment once. A later call in that ask reuses
    the opening. A call outside an ask loads once for itself.
    """
    from essay_writer.brief.brief_io import (
        begin_brief_ask,
        brief_ask_active,
        end_brief_ask,
        keep_opening,
        take_opening,
    )

    own = None
    if not brief_ask_active():
        own = begin_brief_ask()
    try:
        cached = take_opening(essay_id)
        if isinstance(cached, BasicsOpening):
            return cached
        record = essay_assignment_gate.read_assignment(essay_id)
        opening = BasicsOpening(
            active=record.get("active") is True,
            lines=_three_opening_lines(essay_id, record),
        )
        keep_opening(essay_id, opening)
        return opening
    finally:
        if own is not None:
            end_brief_ask(own)


def basics_pass_lines(essay_id: str) -> tuple[str, str, str]:
    """The three lines chat shows before a save. The question stays in the student's words."""
    return read_basics_opening(essay_id).lines


def standard_opening(essay_id: str) -> str:
    """The one scores line wherever a standard sentence is required.

    A diary table prints How to score high and the printed top column.
    An essay or a report with a scheme prints what the mark scheme scores.
    With no scheme, the line says no mark scheme is on the module.
    A later writing type uses this function. It does not grow a second sentence.
    """
    return basics_pass_lines(essay_id)[0]


def basics_pass_opens(text: str, lines: tuple[str, str, str]) -> bool:
    opened = [line.strip() for line in text.splitlines() if line.strip()]
    return len(opened) >= 3 and tuple(opened[:3]) == lines


def _scores_line_shaped(line: str) -> bool:
    return (
        line.startswith("The mark scheme scores")
        or line.startswith("How to score high:")
        or line.startswith(essay_assignment_gate.NO_MARK_SCHEME)
        or line == essay_assignment_gate.PERCENTAGE_WEIGHTS
        or line == "The mark scheme is on this module and does not name what it scores."
    )


def basics_pass_replaced_wrong(text: str, lines: tuple[str, str, str]) -> bool:
    """True when the note opens with three Basics-shaped lines that are not the brief's pass."""
    opened = [line.strip() for line in text.splitlines() if line.strip()]
    if len(opened) < 3:
        return False
    triple = tuple(opened[:3])
    if triple == lines:
        return False
    scores, format_line, question_line = triple
    if not format_line.startswith("Format:") or not question_line.startswith("Question:"):
        return False
    return _scores_line_shaped(scores)


def cached_approved_look(essay_id: str) -> str | None:

    value = load_state(essay_id).get("approved_look")
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def remember_approved_look(essay_id: str, look: str) -> None:

    if not isinstance(look, str) or not look.strip():
        return
    with state_lock(essay_id):
        state = load_state(essay_id)
        state["approved_look"] = look.strip()
        save_state(essay_id, state)


def seed_basics_look(
    essay_id: str,
    text: str,
    lines: tuple[str, str, str] | None = None,
) -> str:
    """Prefill the three Basics lines from this ask, or reuse the last approved look.

    Pass the lines this ask already loaded. A call without them loads once.
    """
    if lines is None:
        lines = read_basics_opening(essay_id).lines
    if basics_pass_opens(text, lines):
        return text
    cached = cached_approved_look(essay_id)
    stripped = text.strip()
    if not stripped:
        return cached if cached else "\n".join(lines)
    prefix = "\n".join(lines)
    if cached and basics_pass_opens(cached, lines):
        tail = stripped
        if tail.casefold() == cached.casefold():
            return cached
        return f"{prefix}\n{tail}"
    return f"{prefix}\n{stripped}"


def maybe_seed_basics_on_draft(
    essay_id: str,
    stage: str,
    confirm_phase: str | None,
    text: str,
    *,
    minting: bool,
) -> tuple[str, bool, BasicsOpening | None]:
    """On draft, prepend the Basics pass instead of refusing when the note never opened with it.

    Stage 5 does not read the brief here. Every other stage reads it once and
    returns that load for the reply and the guidance in the same build.
    """

    if stage == "5":
        return text, False, None
    opening = read_basics_opening(essay_id)
    if minting or confirm_phase != PREVIEW or not opening.active:
        return text, False, opening
    lines = opening.lines
    if basics_pass_opens(text, lines) or basics_pass_replaced_wrong(text, lines):
        return text, False, opening
    from essay_writer.chat_rules import seed_inherited_look

    seeded = seed_basics_look(essay_id, seed_inherited_look(essay_id, stage, text), lines)
    return seeded, seeded != text, opening


def delivery_file_only(text: str) -> bool:
    """True when the note is only a delivered file name. That is not the Basics pass."""
    return text.strip().casefold() in _FILE_ONLY


def critical_reviews_delivery_next(next_line: str) -> str:
    """Name the critical review zip in chat, then the following stage ask."""
    lead = f"{CRITICAL_REVIEWS_ZIP} is attached in this chat."
    if not isinstance(next_line, str) or not next_line.strip():
        return lead
    return f"{lead} {next_line.strip()}"


def findings_delivery_next(
    filename: str,
    *,
    unmounted: bool,
    next_line: str | None = None,
) -> str:
    """Name the findings Word file in chat after a review save."""
    if unmounted:
        lead = (
            f"The review opened the saved Word file. "
            f"{filename} is attached in this chat. "
            "The Mac folder is not on this computer, so the findings stay on this sequence."
        )
    else:
        lead = f"The review opened the saved Word file. {filename} is attached in this chat."
    if isinstance(next_line, str) and next_line.strip():
        return f"{lead} {next_line.strip()}"
    return lead


def basics_pass_block(essay_id: str, text: str) -> dict[str, object] | None:
    """Refuse a save while the short Basics pass is not the first three lines.

    Daily use, with no brief and no mark scheme, is unchanged. Stage 5 does not call this.
    This ask loads the brief once and does not change the student's note.
    """

    opening = read_basics_opening(essay_id)
    if not opening.active:
        return None
    lines = opening.lines
    if basics_pass_opens(text, lines):
        return None
    if basics_pass_replaced_wrong(text, lines):
        reason = (
            "Before the save, the chat opens with the short opening summary. "
            "The first three lines are what the mark scheme scores, "
            "the format the brief names, and the assignment question in the student's words. "
            "Those three lines must match the brief on this module."
        )
    else:
        reason = (
            "Before the save, the chat opens with the short opening summary. "
            "The first three lines are what the mark scheme scores, "
            "the format the brief names, and the assignment question in the student's words. "
            "Delivering annotation.docx alone is not this pass."
        )
    return refuse(
        "basics-pass",
        reason,
        basics_pass=list(lines),
    )


def attach_basics_pass(essay_id: str) -> list[str] | None:
    """The three lines for a reply, when a brief or mark scheme is on the module."""

    opening = read_basics_opening(essay_id)
    if not opening.active:
        return None
    return list(opening.lines)


def confirm_gate(essay_id: str, look: str) -> dict[str, object] | None:
    """Refuse Confirm while the assignment requirements check is on and the note misses it."""

    report = assignment_gate(essay_id, look, seat="grok_bot")
    if report.get("ok") is True:
        return None
    return refuse("assignment-gate", str(report.get("reason") or ""), assignment=report)


def sequence_delete_speech(sequence_id: str, *, computer: bool) -> str:
    """Client speech for deleting one sequence. The whole module uses other words."""

    if computer:
        text = (
            f"This deletes only {sequence_id} in this essay workspace, "
            "and it removes the Word and zip files listed for your computer. "
            "Other sequences, the brief, and uploads stay. "
            "Open the Confirm card to remove this list, or choose Not yet to keep it. "
            "These files on your computer will be removed."
        )
    else:
        text = (
            f"This deletes only {sequence_id}. "
            "Other sequences, the brief, and uploads stay. "
            "Copies on your computer stay. "
            "Open the Confirm card to remove this list, or choose Not yet to keep it."
        )
    return say(text)


# Standing chat heading. Sequence id alone. There is no host call that renames
# the Grok chat or the agent, so FO posts this line from the reply field.
_PREFIXED_SEQUENCE = re.compile(r"^(?P<module>[A-Za-z0-9]+)\s*[·•]\s*(?P<sequence>\S+?)\s*$")
_HEADING_SKIP = frozenset(
    {
        "essay_debug_wipe",
        "essay_health",
        "essay_setup",
        "essay_projects",
        "essay_project_archive",
        "essay_project_unarchive",
        "essay_project_delete",
        "essay_files_sort",
        "essay_intake",
    }
)
_LAST_STANDING_HEADING: dict[str, str] = {}


def standing_heading_label(value: object, module: str | None = None) -> str | None:
    """Sequence id alone. A module prefix is dropped when the id already starts with it."""
    from essay_writer.workspace.projects import parse_sequence_id, sequence_id

    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    prefixed = _PREFIXED_SEQUENCE.fullmatch(text)
    if prefixed:
        text = prefixed.group("sequence").strip()
    parsed = parse_sequence_id(text)
    if parsed is None:
        return None
    label = sequence_id(parsed[0], parsed[1])
    named = module.strip() if isinstance(module, str) else ""
    if named and label.casefold().startswith(named.casefold()):
        return label
    return label


def _heading_phase(arguments: dict[str, object], body: dict[str, object]) -> str:
    phase = arguments.get("step")
    if not isinstance(phase, str) or not phase.strip():
        phase = body.get("step")
    if not isinstance(phase, str):
        return ""
    return phase.strip()


def _heading_module(arguments: dict[str, object], body: dict[str, object]) -> str | None:
    for source in (body, arguments):
        module = source.get("module")
        if isinstance(module, str) and module.strip():
            return module.strip()
    return None


def _active_sequence_label(arguments: dict[str, object], body: dict[str, object]) -> str | None:
    module = _heading_module(arguments, body)
    candidates: list[object] = [
        arguments.get("essay_id"),
        arguments.get("version"),
        body.get("version_id"),
        body.get("essay_id"),
    ]
    card = body.get("card")
    if isinstance(card, dict):
        candidates.append(card.get("essay_id"))
    for item in candidates:
        label = standing_heading_label(item, module=module)
        if label:
            return label
    return None


def _heading_workspace_key() -> str:

    return str(workspace_root())


def attach_standing_heading(
    body: dict[str, object],
    *,
    tool: str,
    arguments: dict[str, object],
) -> dict[str, object]:
    """Set heading to the sequence id at open, after stage Confirm, and on a switch.

    Later turns of the same essay omit the field so the line is not dumped every turn.
    """
    if body.get("ok") is False or tool in _HEADING_SKIP:
        return body
    phase = _heading_phase(arguments, body)
    stored = body.get("stored") is True
    if tool == "essay_version_new" and not (phase == "save" and stored):
        return body
    label = _active_sequence_label(arguments, body)
    if label is None:
        return body
    key = _heading_workspace_key()
    previous = _LAST_STANDING_HEADING.get(key)
    opened = tool == "essay_version_new" and phase == "save" and stored
    after_confirm = tool == "essay_stage" and phase == "save" and stored
    if opened or after_confirm or previous != label:
        body["heading"] = label
        _LAST_STANDING_HEADING[key] = label
    return body


def front_office_stage9(essay_id: str) -> dict[str, object]:
    """Thin stop before the final Word. Read the submit-file pass. Do not mark again."""
    from essay_writer.word.review import submit_pass_unlocked

    report = submit_pass_unlocked(essay_id)
    unlocked = report.get("unlocked") is True
    return {
        "stopped": not unlocked,
        "remarked": False,
        "freeflow": False,
        "gap_fill": False,
        "eqr": report.get("eqr") or "missing",
        "reason": report.get("reason") or "",
    }


def front_office_call(name: str, arguments: dict[str, object]) -> dict[str, object]:
    """Say one writer-door reply. The function is HANDLERS[name]."""
    from essay_writer.diagnostics.debug_log import note_call
    from essay_writer.diagnostics.incident import call_frame, note, note_exception
    from essay_writer.server import HANDLERS

    handler = HANDLERS[name]
    with call_frame(name, arguments):
        try:
            result = handler(**arguments)
        except Exception as exc:
            refused = refusal_for_damage(exc)
            if refused is None:
                note_call(name, arguments, error=exc)
                note_exception(exc)
                raise
            result = refused
        note_call(name, arguments, result=result)
        if isinstance(result, dict) and isinstance(result.get("refused"), str):
            note(result["refused"], severity="error", disposition="refuse")
    if isinstance(result, dict):
        spoken = speak(result)
        from essay_writer.diagnostics.build_status import reply_status, take_idle
        from essay_writer.student_progress import shape_student_reply

        mid_started = spoken.get("mid_started") is True
        lines = reply_status(name, arguments, spoken)
        from essay_writer.workspace.paths import ESSAY_ID, SEQUENCE_ID

        found = spoken.get("essay_id")
        raw_essay_id = (
            found if isinstance(found, str) and found.strip() else arguments.get("essay_id")
        )
        essay_id = raw_essay_id.strip() if isinstance(raw_essay_id, str) else ""
        if not (ESSAY_ID.fullmatch(essay_id) or SEQUENCE_ID.fullmatch(essay_id)):
            essay_id = ""
        if essay_id:
            for line in take_idle(essay_id):
                if line not in lines:
                    lines.append(line)
        spoken = shape_student_reply(
            spoken,
            tool=name,
            mid_started=mid_started,
            status_lines=lines,
        )
        spoken.pop("mid_phases", None)
        spoken.pop("mid_started", None)
        if (
            spoken.get("ok") is not False
            and spoken.get("status")
            and not isinstance(spoken.get("next"), str)
        ):
            spoken["next"] = wait_next()
        return attach_standing_heading(_hide_reply(spoken), tool=name, arguments=arguments)
    return result
