"""Draft-then-confirm ledger.

A write is stored only when step is save and a preview of the same
arguments is already on disk. A changed payload is a different digest and
cannot reuse the old preview.

The fingerprint is the student arguments and the hashes of local files.
A live look-up body is not a fingerprint field. A drift in gathered-file
hashes refuses save even when the arguments are unchanged. A tool that
acts on a shown card stores that card on the preview and binds it with
previewFingerprint, so a local edit to the stored card is refused. The caller passes
that digest back on save; a preview with no stored digest cannot be
saved. The preview fingerprint is not a fingerprint field.
"""

from __future__ import annotations

import json
import re
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, TypedDict, cast

from essay_writer.student_voice import speak
from essay_writer.workspace import durable
from essay_writer.workspace.durable import write_json
from essay_writer.workspace.fingerprint import digest, dump
from essay_writer.workspace.paths import work_dir

PREVIEW = "preview"
SAVE = "save"
WRITER_CLEARS_LEFT = 0
PERSON_BLOCK = "You can't clear this review. Only the reviewer can clear it."


def writer_clears_left() -> int:
    return WRITER_CLEARS_LEFT


NO_MATCHING_DRAFT = (
    "This step is not waiting to be saved. Ask me to show it again. "
    "If it changed, ask me to show the new draft before saving."
)
_WRITE_ORDER = threading.Lock()
_LAST_WRITTEN_NS = 0


class _DraftRecordRequired(TypedDict):
    tool: str
    essay_id: str
    digest: str
    payload: dict[str, Any]
    fingerprint: dict[str, Any]
    created_at: str
    written_ns: int


class DraftRecord(_DraftRecordRequired, total=False):
    """On-disk schema for one Confirm draft ledger entry."""

    shown: dict[str, Any]
    previewFingerprint: str
    consumed: bool
    consumed_at: str


class RefusalBase(TypedDict):
    """Core fields present on every Confirm refusal payload."""

    ok: Literal[False]
    refused: str
    reason: str
    next: str
    wrote: Literal[False]
    stored: Literal[False]


def now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def _written_ns() -> int:
    """Later save, even when the file clock does not move."""
    global _LAST_WRITTEN_NS
    with _WRITE_ORDER:
        stamp = time.time_ns()
        if stamp <= _LAST_WRITTEN_NS:
            stamp = _LAST_WRITTEN_NS + 1
        _LAST_WRITTEN_NS = stamp
        return stamp


def card_digest(payload: dict[str, Any], shown: dict[str, Any]) -> str:
    """Digest of one shown card. Confirm rebuilds it from the draft record.

    The digest covers the payload and the card that was shown, so a local edit
    to the stored card changes it. It is not part of the fingerprint, and a
    look-up body is not a payload field.
    """
    return digest({"payload": payload, "shown": shown})


def refuse(code: str, reason: str, *, next: str, **extra: Any) -> dict[str, Any]:
    if not isinstance(next, str) or not next.strip():
        raise ValueError("refuse() requires a non-empty next string")
    base: RefusalBase = {
        "ok": False,
        "refused": code,
        "reason": reason,
        "next": next,
        "wrote": False,
        "stored": False,
    }
    body = {**base, **extra}
    try:
        from essay_writer.diagnostics.incident import note

        note(code, severity="error", disposition="refuse")
    except Exception:
        return speak(body)
    return speak(body)


def phase_refusal(phase: object) -> dict[str, Any] | None:
    if phase == PREVIEW or phase == SAVE:
        return None
    if phase is None:
        return refuse(
            "preview",
            "This step has not been shown yet. Ask me to show it, then save.",
            next="Ask me to show this step first, then save.",
        )
    return refuse(
        "preview",
        "That step was not shown in a form this chat can save.",
        next="Ask me to show this step again, then save.",
    )


def _draft_path(essay_id: str, tool: str, payload_digest: str, root: Path | None = None) -> Path:
    home = root if root is not None else work_dir(essay_id)
    return home / ".drafts" / tool / f"{payload_digest}.json"


def save_draft(
    essay_id: str,
    tool: str,
    payload: dict[str, Any],
    fingerprint: dict[str, Any],
    *,
    root: Path | None = None,
    shown: dict[str, Any] | None = None,
) -> str:
    """Store one draft.

    fingerprint is student arguments and local file hashes. shown is the card
    the student saw, including look-up rows. shown is not part of the
    fingerprint. A stored card carries previewFingerprint so save can prove the
    card was not edited after the draft. written_ns orders two saves that
    share a file clock. It is not a fingerprint field.
    """
    payload_digest = digest(payload)
    record: DraftRecord = {
        "tool": tool,
        "essay_id": essay_id,
        "digest": payload_digest,
        "payload": payload,
        "fingerprint": fingerprint,
        "created_at": now(),
        "written_ns": _written_ns(),
    }
    if shown is not None:
        record["shown"] = shown
        record["previewFingerprint"] = card_digest(payload, shown)
    path = _draft_path(essay_id, tool, payload_digest, root)

    write_json(path, cast(Any, record), mkdir=True)
    return payload_digest


def consume_draft(
    essay_id: str,
    tool: str,
    payload: dict[str, Any],
    *,
    root: Path | None = None,
    unlink: bool = False,
) -> None:
    """Mark a consumed draft record after its confirmed action completes."""
    payload_digest = digest(payload)
    path = _draft_path(essay_id, tool, payload_digest, root)
    if unlink:
        path.unlink(missing_ok=True)
        return
    if not path.is_file():
        return
    record = _read_draft_record(path, payload_digest)
    if record is None:
        path.unlink(missing_ok=True)
        return
    record["consumed"] = True
    record["consumed_at"] = now()
    try:
        write_json(path, cast(Any, record), mkdir=False)
    except OSError:
        pass


def _read_draft_record(path: Path, payload_digest: str) -> DraftRecord | None:
    if not path.is_file():
        return None
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(record, dict):
        return None
    payload = record.get("payload")
    if not isinstance(payload, dict):
        return None
    if digest(payload) != payload_digest or record.get("digest") != payload_digest:
        return None
    return cast(DraftRecord, record)


def load_draft(
    essay_id: str,
    tool: str,
    payload: dict[str, Any],
    *,
    root: Path | None = None,
) -> DraftRecord | None:
    payload_digest = digest(payload)
    path = _draft_path(essay_id, tool, payload_digest, root)
    return _read_draft_record(path, payload_digest)


def latest_draft(
    essay_id: str,
    tool: str,
    *,
    root: Path | None = None,
    stage: str | None = None,
    include_consumed: bool = False,
) -> DraftRecord | None:
    """Newest draft for this tool. Stage saves pass stage so another step is not reused.

    created_at is whole seconds, and the file clock can stay still across two
    writes. written_ns is that tie break. Directory order is not a clock.
    Consumed drafts are skipped unless include_consumed is True.
    """
    home = root if root is not None else work_dir(essay_id)
    folder = home / ".drafts" / tool
    if not folder.is_dir():
        return None
    best: DraftRecord | None = None
    best_key: tuple[str, float, int] | None = None
    for path in folder.glob("*.json"):
        if not path.is_file() or path.name.endswith(".tmp"):
            continue
        record = _read_draft_record(path, path.stem)
        if record is None:
            continue
        if not include_consumed and record.get("consumed") is True:
            continue
        payload = record.get("payload")
        if not isinstance(payload, dict):
            continue
        if payload.get("essay_id") not in (None, essay_id):
            continue
        if stage is not None and payload.get("stage") != stage:
            continue
        created = str(record.get("created_at") or "")
        try:
            modified = path.stat().st_mtime
        except OSError:
            modified = 0.0
        order = record.get("written_ns")
        if not isinstance(order, int):
            order = 0
        # created_at is whole seconds. The newer file is the waiting card.
        key = (created, modified, order)
        if best_key is None or key >= best_key:
            best = record
            best_key = key
    return best


def load_draft_by_digest(
    essay_id: str,
    tool: str,
    payload_digest: str,
    *,
    root: Path | None = None,
) -> DraftRecord | None:
    """The draft a Confirm card names. The digest is the file name, not a rebuilt payload."""
    if not isinstance(payload_digest, str) or re.fullmatch(r"[0-9a-f]{64}", payload_digest) is None:
        return None
    path = _draft_path(essay_id, tool, payload_digest, root)
    return _read_draft_record(path, payload_digest)


def _card_refusal(
    record: DraftRecord,
    card_digest_value: object,
    payload: dict[str, Any],
    *,
    card_shown: bool = True,
) -> dict[str, Any] | None:
    """Refuse unless the stored card and the caller's card digest both match.

    confirm_ready rebuilds the digest from the draft record's own payload and
    shown card. A draft written before the card was bound has no stored digest,
    so it cannot be confirmed. The caller must send the digest the draft reply
    returned; a missing or different value refuses.

    A door with no card, such as research, passes card_shown false so the
    refusal asks the student to say yes again rather than to pick a card.
    """
    again = (
        "Ask me to show it again, then pick the new card."
        if card_shown
        else "Ask me to show it again, then say yes to keep the new draft."
    )
    stored = record.get("previewFingerprint")
    if not isinstance(stored, str) or not stored.strip():
        early = (
            "This draft was saved before the card was bound to the save."
            if card_shown
            else "This draft was saved before its save step was bound."
        )
        return refuse("preview", early + " " + again, next=again, digest=digest(payload))
    shown = record.get("shown")
    if not isinstance(shown, dict):
        missing = (
            "The card that was shown is no longer part of this draft."
            if card_shown
            else "The draft that was shown is no longer part of this save."
        )
        return refuse("preview", missing + " " + again, next=again, digest=digest(payload))
    rebuilt = card_digest(record["payload"], shown)
    if rebuilt != stored:
        changed = (
            "The card that was shown changed after this step was saved."
            if card_shown
            else "The draft that was shown changed after this step was saved."
        )
        return refuse("preview", changed + " " + again, next=again, digest=digest(payload))
    caller = card_digest_value.strip() if isinstance(card_digest_value, str) else ""
    if not caller:
        named = (
            "Name the card that was shown before this step is saved."
            if card_shown
            else "Send the draft value this step returned before it is saved."
        )
        return refuse("preview", named + " " + again, next=again, digest=digest(payload))
    if caller != rebuilt:
        wrong = (
            "That is not the card this step showed."
            if card_shown
            else "That is not the draft this step showed."
        )
        return refuse("preview", wrong + " " + again, next=again, digest=digest(payload))
    return None


def confirm_ready(
    essay_id: str,
    tool: str,
    payload: dict[str, Any],
    fingerprint: dict[str, Any],
    *,
    root: Path | None = None,
    card_digest: str | None = None,
    require_card: bool = False,
    card_shown: bool = True,
) -> dict[str, Any]:
    """Return the draft record, or a refusal dict (ok false).

    A matching draft still refuses when fingerprint differs. That comparison
    is the gathered-file hashes and the student arguments. It is not a live
    look-up body. A door that acts on the shown card passes require_card so
    the stored card is rebuilt and must equal both the stored digest and the
    caller's card_digest. A caller that does not bind a card leaves both off.
    card_shown false marks a door whose draft returns no card, such as
    research, so its refusals ask for a yes rather than a card pick.
    """
    record = load_draft(essay_id, tool, payload, root=root)
    if record is None or record.get("consumed") is True:
        return refuse(
            "preview",
            NO_MATCHING_DRAFT,
            next="Ask me to show this step again before saving.",
            digest=digest(payload),
        )
    if dump(record.get("fingerprint")) != dump(fingerprint):
        return refuse(
            "preview",
            "The saved files changed after that step was shown. Ask me to show it again.",
            next="Ask me to show this step again before saving.",
            digest=digest(payload),
        )
    if require_card or card_digest is not None:
        refused = _card_refusal(
            record,
            card_digest,
            payload,
            card_shown=card_shown,
        )
        if refused is not None:
            return refused
    return cast(Any, record)


def guard_write_door(*paths: object) -> dict[str, object] | None:
    """Refuse a write door whose destination is the code checkout."""
    for raw in paths:
        if raw is None:
            continue
        path = raw if isinstance(raw, Path) else Path(str(raw))
        if durable.repo_save_refused(path):
            return refuse(
                "repo-not-save",
                "The code checkout is not a student save.",
                next="Save this in the essay folder, not in the code checkout.",
            )
    return None
