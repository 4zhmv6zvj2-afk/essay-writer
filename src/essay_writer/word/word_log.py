"""Word pack hydration, quiet middle-step formatting, and product logging helpers."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from essay_writer.brief.cover_spec import _cover_stored_title
from essay_writer.student_voice import say
from essay_writer.workspace.state import load_state

QUIET_STEP = "Wait while the first draft is written."
FIRST_DRAFT_READY = "Read the first draft in this chat."
_LEAKS = (
    "Essay-writer/",
    "uploads/",
    "tracking/",
    "versions/",
    "~/",
    "/Users/",
    "/Volumes/",
    "ResearchDrive",
    "BackupDrive",
    "Backup-Drive",
    "ArchiveDrive",
    "Archive-Drive",
    "Apply every line",
)


def chat_leaks(text: str) -> bool:
    """Checklist dump or a file path in the line a person would hear."""
    return any(token in text for token in _LEAKS)


def completed_draft_chat(prose: str) -> str:
    """The finished first draft, or a short ready line when the prose would leak."""
    spoken = say(prose).strip() if prose else ""
    if not spoken or chat_leaks(spoken):
        return FIRST_DRAFT_READY
    return spoken


def draft_prose(pack: dict[str, Any] | None) -> str:
    """Extract joined body prose from a pack's sections."""
    if not isinstance(pack, dict):
        return ""
    sections = pack.get("sections")
    if not isinstance(sections, list):
        return ""
    parts: list[str] = []
    for section in sections:
        if isinstance(section, dict) and isinstance(section.get("body"), str):
            text = section["body"].strip()
            if text:
                parts.append(text)
    return "\n\n".join(parts)


def mark_quiet(
    body: dict[str, Any], chat: str, *, step: str, speak_next: bool = True
) -> dict[str, Any]:
    """Attach quiet-step response fields to a stage payload."""
    body["quiet"] = True
    body["step"] = step
    body["checklist_in_chat"] = False
    body["chat"] = chat
    if speak_next:
        body["next"] = chat
    body["confirm_line"] = chat
    body.pop("tracking_path", None)
    return body


def quiet_word_step(body: dict[str, Any], pack: dict[str, Any] | None) -> dict[str, Any]:
    """Word preview is the quiet middle pass. Confirm shows the finished draft."""
    blocked = body.get("ok") is False or bool(body.get("blockers")) or bool(body.get("refused"))
    if blocked:
        body["quiet"] = False
        body["step"] = "5b"
        body["checklist_in_chat"] = False
        return body
    if body.get("wrote"):
        prose = draft_prose(pack)
        essay_id = body.get("essay_id")
        if isinstance(essay_id, str) and essay_id.strip():
            from essay_writer.specialists.writer import first_draft_below_minimum

            short = first_draft_below_minimum(essay_id, prose)
            if short is not None:
                reason = str(short.get("reason") or "")
                return mark_quiet(body, reason, step="5b")
        return mark_quiet(body, completed_draft_chat(prose), step="5b")
    kept = body.get("next")
    if isinstance(kept, str) and "Say yes to keep this step." in kept:
        return mark_quiet(body, kept, step="5b")
    return mark_quiet(body, QUIET_STEP, step="5b")


def log_word_manifest(
    essay_id: str,
    pack: dict[str, Any],
    report: dict[str, Any],
    *,
    product_log: bool = True,
) -> None:
    """Log the resolved cover, source, and reference counts for word_manifest."""
    if not product_log:
        return
    from essay_writer.diagnostics.debug_log import log_word_step, pack_log_title

    cover = report.get("cover") if isinstance(report.get("cover"), list) else []
    log_word_step(
        "word_manifest",
        essay_id,
        title=pack_log_title(pack),
        cover=cover,
        sources_count=len(report.get("sources") or []),
        refs_count=len(report.get("references") or []),
    )


def log_word_docx_written(
    essay_id: str,
    pack: dict[str, Any],
    report: dict[str, Any],
    cover: list[str],
    path: Path,
    *,
    product_log: bool = True,
) -> None:
    """Log completion and output path after write_docx saves a sequence Word file."""
    if not product_log:
        return
    from essay_writer.diagnostics.debug_log import log_word_step, pack_log_title

    log_word_step(
        "write_docx",
        essay_id,
        title=pack_log_title(pack),
        cover=cover,
        sources_count=len(report.get("sources") or []),
        refs_count=len(report.get("references") or []),
        output_path=path,
    )


def infer_source_origin(locator: str) -> str:
    """Classify a gathered source locator into upload, kb1, or brief."""
    lowered = locator.strip().casefold()
    if lowered.startswith("uploads/"):
        return "upload"
    if lowered.startswith("essay-writer/") or lowered.startswith("kb1/"):
        return "kb1"
    return "brief"


def pack_sources(essay_id: str, pack: dict[str, Any]) -> list[dict[str, Any]]:
    """Sources for Word: pack list, then the stored pack, then confirmed research."""
    raw = pack.get("sources")
    if isinstance(raw, list) and raw:
        return [item for item in raw if isinstance(item, dict)]
    if pack.get("recovered_from_docx") is True and isinstance(raw, list):
        return [item for item in raw if isinstance(item, dict)]
    saved = load_state(essay_id).get("saved_pack")
    if isinstance(saved, dict):
        stored = saved.get("sources")
        if isinstance(stored, list) and stored:
            return [item for item in stored if isinstance(item, dict)]
    from essay_writer.word.essay_draft import bibliography_sources

    rows: list[dict[str, Any]] = []
    for item in bibliography_sources(essay_id):
        if not isinstance(item, dict):
            continue
        row = dict(item)
        locator = row.get("locator")
        if isinstance(locator, str) and locator.strip() and not row.get("origin"):
            row["origin"] = infer_source_origin(locator)
        rows.append(row)
    return rows


def word_pack(essay_id: str, pack: dict[str, Any]) -> dict[str, Any]:
    """Pack fields Word and inspect_pack need after a body-only recovery from .docx."""
    filled = dict(pack)
    sources = pack_sources(essay_id, filled)
    if sources:
        filled["sources"] = sources

    assessment = filled.get("assessment")
    if not _cover_stored_title(assessment):
        title = _cover_stored_title(filled.get("title"))
        if title:
            filled["assessment"] = title
    if not filled.get("referencing"):
        filled["referencing"] = "harvard"
    return filled
