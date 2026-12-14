"""Essay Bot student-voice constants and legacy confirm-card helpers.

Holds the canonical chat-language rule (``LANGUAGE``) and clickable confirm-card
helpers used by wrapped workspace utilities. The confirm ledger lives in
``essay_writer.workspace.confirm``, Basics-opening checks live in
``essay_writer.brief.basics_opening``, and vNext student-facing MCP replies are
shaped in ``essay_writer.mcp.server_vnext``.
"""

from __future__ import annotations

import re

from essay_writer.student_voice import say
from essay_writer.workspace.confirm import refuse

# Canonical client-language rule. Shells and the bot sheet use this text.
LANGUAGE = (
    "Default to English in student chat. Match the language of the student's current "
    "message: reply in the same language family they used. Word files, stages, "
    "helpers, Harvard Referencing, not-in-sources, and tool names stay English "
    "unless the brief requires otherwise. Do not translate authors, journals, paper "
    "titles, DOIs/URLs, Harvard cites, module ids, tool names, or file names."
)

# Delete uses the same Confirm card as a stage save. A typed yes still does not remove.

_FILE_ONLY = frozenset({"annotation.docx", "download-list.docx", "papers.zip"})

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
        next="Pick the Confirm card in the draft reply to save this step.",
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


def delivery_file_only(text: str) -> bool:
    """True when the note is only a delivered file name. That is not the Basics pass."""
    return text.strip().casefold() in _FILE_ONLY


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
