"""The one writer for the stage "what happens next" sentence.

Every essay_stage reply stores that sentence here. The stage reply, hold,
landing, and finish paths do not assign it. Cleaning the words a person
reads does not choose which stage sentence wins.
"""

from __future__ import annotations

import re
from typing import Any

from essay_writer.prompt_loader import text as prompt_text
from essay_writer.student_voice import say

_OPERATOR_CONFIRM = re.compile(
    r"(?:do not|don't)\s+(?:show|click|press|open|post|save|invent|warn).{0,120}?\bconfirm\b",
    re.IGNORECASE,
)
_CONFIRM_SPEECH = re.compile(
    r"\bconfirm\b|\bbutton above\b|carddigest|cardaction|not yet to keep",
    re.IGNORECASE,
)
_CARD_NEXT = re.compile(r"^open the confirm card\b", re.IGNORECASE)
_PHANTOM_STAGE = re.compile(
    r"(?:do not|don't)\s+click\b.{0,80}?\bstage\s+(?:[0-9]+|annotated[- ]bibliography|critical[- ]review)\b",
    re.IGNORECASE,
)
_GATHERING = re.compile(r"\bgathering\b", re.IGNORECASE)
_STAGE7_ASK = re.compile(r"\bplease answer these questions\b", re.IGNORECASE)

_MID_WAIT: dict[str, str] = {
    "annotated-bibliography": "Wait while the sources are gathered for this step.",
    "critical-review": "Wait while the notes on each source are written for this step.",
    "5": "Wait while the first draft is written.",
    "6": "Wait while this step finishes in this chat.",
    "7": "Wait while this step finishes in this chat.",
    "8": "Wait while this step finishes in this chat.",
    "9": "Wait while this step finishes in this chat.",
    "10": "Wait while this step finishes in this chat.",
}

# Spoken when the final Word stays in this chat because the Mac folder is absent.
STAGE10_UNMOUNTED = (
    "The Mac folder is not on this computer. "
    "The final Word stays in this chat and on this sequence. "
    "This tool does not submit."
)
_KEEP_COPY = "Keep a copy. This tool does not submit."
_CLOSED = "The last stage is already saved. This tool does not submit."
ANSWER_NEXT = (
    "I have stored that answer beside the brief. This stage still needs one sentence of your own."
)
CLEARED_NEXT = (
    "I have cleared that answer beside the brief. This stage still needs one sentence of your own."
)
IGNORED_NEXT = "I have not stored that answer. This stage still needs one sentence of your own."
_ANSWER_TAIL = "This stage still needs one sentence of your own."
CRITICAL_REVIEWS_ZIP = "critical-reviews.zip"
# One sentence after the stage 9 save. Citations and the brief's person stay.
STAGE9_OWN_WORDS = prompt_text("chat/chat.md", "stage9_own_words")
# The one save that happens by itself. Said when stage 5 opens. No Confirm card.
STAGE5_SAVE_LINE = prompt_text("chat/chat.md", "stage5_save_line")


def card_next(stage: str, title: str) -> str:
    """One next step: the Confirm card, or Not yet. A typed reply does not save."""
    del stage
    return f"Open the Confirm card to save {title}, or choose Not yet to keep working in this chat."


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


def critical_reviews_delivery_next(next_line: str) -> str:
    """Name the critical review zip in chat, then the following stage ask."""
    lead = f"{CRITICAL_REVIEWS_ZIP} is attached in this chat."
    if not isinstance(next_line, str) or not next_line.strip():
        return lead
    return f"{lead} {next_line.strip()}"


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


def write_stage_next(body: dict[str, Any], sentence: str) -> dict[str, Any]:
    """Store the one next-step line sentence. This is the only such store."""
    body["next"] = sentence
    return body


def waiting_confirm_card(body: dict[str, Any]) -> bool:
    card = body.get("card")
    if not isinstance(card, dict) or card.get("kind") != "confirm":
        return False
    digest = body.get("previewFingerprint") or card.get("digest")
    return isinstance(digest, str) and len(digest) == 64


def upload_reconcile_next(check: object) -> str | None:
    """After a PDF lands on disk, name the file and continue the stage work."""
    if not isinstance(check, dict):
        return None
    matched = check.get("matched")
    if not isinstance(matched, list) or not matched:
        return None
    names = [
        str(item.get("name")).strip()
        for item in matched
        if isinstance(item, dict) and isinstance(item.get("name"), str) and item.get("name")
    ]
    if not names:
        return None
    if len(names) == 1:
        return say(f"I saved {names[0]}. I am continuing this step.")
    if len(names) == 2:
        return say(f"I saved {names[0]} and {names[1]}. I am continuing this step.")
    head = ", ".join(names[:-1])
    return say(f"I saved {head}, and {names[-1]}. I am continuing this step.")


def mid_run_wait_next(stage: str, title: str = "") -> str:
    del title
    return say(_MID_WAIT.get(stage, "Wait while this step finishes in this chat."))


def confirm_in_speech(text: str) -> bool:
    """True when a progress line still names the save card or its fields."""
    return bool(_CONFIRM_SPEECH.search(text))


def may_speak_confirm(body: dict[str, Any], *, mid_started: bool) -> bool:
    if mid_started:
        return False
    if upload_reconcile_next(body.get("download_check")):
        return False
    return waiting_confirm_card(body)


def _strip_confirm_speech(text: str) -> str:
    if not text:
        return text
    cleaned = _OPERATOR_CONFIRM.sub("", text)
    cleaned = _PHANTOM_STAGE.sub("", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip(" .")
    return cleaned


def _line_ok_for_stage(line: str, stage: str | None) -> bool:
    if not stage or stage != "critical-review":
        return True
    lowered = line.casefold()
    if "annotated bibliography" in lowered and "critical review" not in lowered:
        return False
    if _GATHERING.search(line) and "annotat" not in lowered:
        return False
    return True


def sanitize_progress_line(line: str, *, allow_confirm: bool, stage: str | None) -> str:
    if not isinstance(line, str) or not line.strip():
        return ""
    spoken = say(line.strip())
    if not _line_ok_for_stage(spoken, stage):
        return ""
    if allow_confirm:
        return spoken
    if _CONFIRM_SPEECH.search(spoken):
        spoken = _strip_confirm_speech(spoken)
        spoken = _CONFIRM_SPEECH.sub("", spoken)
        spoken = re.sub(r"\s{2,}", " ", spoken).strip(" .")
    return spoken


def wait_fallback() -> str:
    return "Wait while this step finishes in this chat."


def quiet_stage_line(stage: str, *, blocked: bool, place: str) -> str | None:
    """The quiet line after a late stage. None leaves the sentence alone."""
    if blocked:
        return "Read the independent review note in this chat before the final Word file."
    if stage == "10":
        return place
    return None


def _questions(body: dict[str, Any]) -> list[str]:
    raw = body.get("questions")
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, str)]


def _title(body: dict[str, Any]) -> str:
    title = body.get("stage_title")
    return title if isinstance(title, str) else ""


def write_draft_stage_next(body: dict[str, Any], *, stage: str, essay_id: str) -> dict[str, Any]:
    """The draft sentence: upload line, stage 7 ask, mid-run wait, or the card."""
    from essay_writer.stages.stage7 import stage7_edited

    upload_next = upload_reconcile_next(body.get("download_check"))
    stage7_ask = stage == "7" and not stage7_edited(essay_id)
    title = _title(body)
    if upload_next:
        sentence = upload_next
    elif stage7_ask:
        sentence = stage7_lead(_questions(body), title)
    elif body.get("mid_started") is True:
        sentence = mid_run_wait_next(stage, title)
    else:
        sentence = card_next(stage, title)
    return write_stage_next(body, sentence)


def write_following_stage_next(
    body: dict[str, Any], following: str | None, title: str
) -> dict[str, Any]:
    """The sentence after a save. The last stage keeps a copy and does not submit."""
    if following:
        return write_stage_next(body, saved_next(following, title))
    return write_stage_next(body, _KEEP_COPY)


def write_revisit_stage_next(
    body: dict[str, Any], *, stage: str, genre: str | None
) -> dict[str, Any]:
    """After a saved revisit, open the plan or the first draft."""
    from essay_writer.stages.stage_llm import stage_title

    if stage == "2":
        return write_stage_next(body, revisit_plan_next(stage_title("3", genre)))
    return write_stage_next(body, saved_next("5", stage_title("5", genre)))


def write_no_card_between_next(body: dict[str, Any]) -> dict[str, Any]:
    """A step that moves on by itself does not offer a save card."""
    return write_stage_next(
        body,
        say(
            "This step moves on when the draft is stored. "
            "There is no Confirm card between this step and the next."
        ),
    )


def answer_next(format_outcome: str | None, question_outcome: str | None) -> str:
    """The draft line for this call. A mixed call names each field."""
    sent = [
        (label, outcome)
        for label, outcome in (("format", format_outcome), ("question", question_outcome))
        if outcome is not None
    ]
    kinds = {outcome for _label, outcome in sent}
    if kinds == {"stored"}:
        return ANSWER_NEXT
    if kinds == {"cleared"}:
        return CLEARED_NEXT
    if not kinds or kinds == {"ignored"}:
        return IGNORED_NEXT
    stored = [label for label, outcome in sent if outcome == "stored"]
    cleared = [label for label, outcome in sent if outcome == "cleared"]
    ignored = [label for label, outcome in sent if outcome == "ignored"]
    if stored and cleared:
        lead = f"I have stored the {stored[0]} and cleared the {cleared[0]} beside the brief."
    elif stored:
        lead = f"I have stored the {stored[0]} beside the brief."
    else:
        lead = f"I have cleared the {cleared[0]} beside the brief."
    if ignored:
        return f"{lead} I have not stored the {ignored[0]}. {_ANSWER_TAIL}"
    return f"{lead} {_ANSWER_TAIL}"


def write_critical_reviews_next(body: dict[str, Any]) -> dict[str, Any]:
    """Name the saved critical-review file, then the following sentence."""
    current = body.get("next")
    text = current if isinstance(current, str) else ""
    body.pop("delivery_speech", None)
    spoken = critical_reviews_delivery_next(text)
    delivery = body.get("delivery")
    if isinstance(delivery, dict):
        note = delivery.get("student_note")
        if isinstance(note, str) and note.strip() and note.strip() not in spoken:
            spoken = f"{spoken} {note.strip()}"
    return write_stage_next(body, spoken)


def write_closed_stage_next(body: dict[str, Any]) -> dict[str, Any]:
    """An already saved last stage names that fact."""
    reason = body.get("reason")
    sentence = reason if isinstance(reason, str) and reason else _CLOSED
    return write_stage_next(body, sentence)


def write_blocked_card_next(
    body: dict[str, Any], opened_next: object, *, stage: str, title: str
) -> dict[str, Any]:
    """Use the open card's sentence, or name the missing card."""
    if isinstance(opened_next, str) and opened_next.strip():
        return write_stage_next(body, opened_next)
    return write_stage_next(body, missing_confirm_next(stage, title))


def write_stage7_skip_next(
    body: dict[str, Any], *, reason: str, questions: list[str], title: str
) -> dict[str, Any]:
    """A skipped stage 7 ask is said again. It does not save."""
    lead = stage7_lead(questions, title)
    return write_stage_next(body, say(f"{reason} {lead}"))


def write_reoffer_next(
    body: dict[str, Any],
    *,
    lead: str | None,
    replayed: bool,
    stage: str,
    title: str,
) -> dict[str, Any]:
    """A confirm that does not save still says what to do."""
    if isinstance(lead, str) and lead.strip():
        return write_stage_next(body, say(lead.strip()))
    if not replayed:
        return write_stage_next(body, say(missing_confirm_next(stage, title)))
    return body


def append_conclusion_next(body: dict[str, Any], line: str) -> dict[str, Any]:
    """Add the written-conclusion sentence after the stage sentence."""
    current = body.get("next")
    if isinstance(current, str) and current.strip():
        if line in current:
            return body
        return write_stage_next(body, f"{current.rstrip()} {line}")
    return write_stage_next(body, line)


def apply_finished_stage_next(
    body: dict[str, Any],
    essay_id: str,
    stage: str,
    *,
    place: str,
) -> dict[str, Any]:
    """The finish-path sentence. The caller has already stored the other fields."""
    if body.get("stored") and stage in {"7", "8", "9"}:
        run = body.get("next_run")
        blocked = bool(run.get("blocked")) if isinstance(run, dict) else False
        line = quiet_stage_line(stage, blocked=blocked, place=place)
        if line:
            write_stage_next(body, say(line))
    elif stage in {"8", "9"} and not body.get("stored"):
        line = quiet_stage_line(stage, blocked=False, place=place)
        if line:
            write_stage_next(body, say(line))
    if stage == "10" and body.get("stored"):
        final = body.get("final_word")
        if body.get("ok") is False and body.get("refused") == "word":
            reason = body.get("reason")
            write_stage_next(body, say(reason if isinstance(reason, str) else ""))
        elif isinstance(final, dict) and final.get("reason") == "mac-not-mounted":
            write_stage_next(body, say(STAGE10_UNMOUNTED))
        elif isinstance(final, dict):
            findings = final.get("findings_place") or ""
            note = f" The review note is {findings}." if findings else ""
            write_stage_next(
                body,
                say(f"Open {final['place']} and keep a copy.{note} This tool does not submit."),
            )
    elif stage == "10" and not body.get("stored"):
        from essay_writer.word.review import final_review

        blocked_text, _verdict = final_review(essay_id)
        if blocked_text:
            write_stage_next(body, say(blocked_text))
    if stage == "9" and body.get("stored"):
        current = body.get("next")
        text = current if isinstance(current, str) else ""
        if STAGE9_OWN_WORDS not in text:
            write_stage_next(body, say(f"{STAGE9_OWN_WORDS} {text}".strip()))
    return body


def rewritten_stage_next(body: dict[str, Any], *, mid_started: bool) -> str | None:
    """The essay_stage rewrite. None means this reply has no next sentence to store.

    A returned string, including an empty one, replaces the sentence. The upload
    line, the stage 7 ask, the mid-run wait, and Confirm wording stripped during
    a mid-run are decided here.
    """
    stage = body.get("stage") if isinstance(body.get("stage"), str) else None
    allow_confirm = may_speak_confirm(body, mid_started=mid_started)
    upload_next = upload_reconcile_next(body.get("download_check"))
    if upload_next:
        return upload_next
    nxt = body.get("next")
    if not isinstance(nxt, str):
        return None
    stage7_ask = stage == "7" and waiting_confirm_card(body) and _STAGE7_ASK.search(say(nxt))
    if stage7_ask:
        return say(nxt)
    if mid_started or not allow_confirm:
        if _CARD_NEXT.match(say(nxt)) or _CONFIRM_SPEECH.search(nxt):
            return mid_run_wait_next(stage or "") if stage else say(wait_fallback())
        return sanitize_progress_line(nxt, allow_confirm=False, stage=stage)
    return say(nxt)


def rewrite_essay_stage_next(body: dict[str, Any], *, mid_started: bool) -> dict[str, Any]:
    """Store the rewritten essay_stage sentence. A refusal is left as it was."""
    if body.get("ok") is False:
        return body
    sentence = rewritten_stage_next(body, mid_started=mid_started)
    if sentence is None:
        return body
    return write_stage_next(body, sentence)
