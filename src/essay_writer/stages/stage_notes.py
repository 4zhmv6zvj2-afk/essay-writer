"""Tracking-note text for one stage.

stage_notes renders the stage markdown and reads the working or final look
back out of that markdown. It does not touch the progress record or the commit
save log.
"""

from __future__ import annotations

from pathlib import Path

from essay_writer.stages.stage_llm import stage_settings, stage_title, tracking_file
from essay_writer.workspace.paths import work_dir


def note_path(essay_id: str, stage: str) -> Path:
    """Path to one stage's tracking note inside a sequence folder."""
    name = tracking_file(stage)
    if name is None:
        raise KeyError(stage)
    return work_dir(essay_id) / name


def render_tracking(
    stage: str,
    *,
    status: str,
    look: str,
    genre: str | None = None,
    essay_id: str | None = None,
) -> str:
    """Markdown from that stage's guidance, plus a non-empty working or final look.

    An empty look omits the look heading. The stage guidance is not written in its place.
    """
    item = stage_settings(stage, genre)
    title = stage_title(stage, genre)
    sequence_line = f"Sequence id: {essay_id}\n\n" if essay_id else ""
    head = f"# {title}\n\n{sequence_line}Status: {status}\n\n{item['rules']}\n"
    if not isinstance(look, str) or not look.strip():
        return head
    heading = "Final look" if status == "final" else "Working look"
    return f"{head}\n## {heading}\n\n{look}\n"


def note_look(
    essay_id: str,
    stage: str,
    *,
    final_only: bool = False,
    folder: Path | None = None,
) -> str | None:
    """Look last written into this stage's tracking note."""
    if folder is not None:
        name = tracking_file(stage)
        if name is None:
            return None
        path = folder / name
    else:
        try:
            path = note_path(essay_id, stage)
        except KeyError:
            return None
    if not path.is_file():
        return None
    text = path.read_text(encoding="utf-8")
    if final_only:
        marker = "\n## Final look\n\n"
        if marker not in text:
            return None
        header, body = text.split(marker, 1)
        if "\n## " in header or "Status: final" not in header.splitlines():
            return None
        return body.removesuffix("\n")
    for heading in ("## Final look\n\n", "## Working look\n\n"):
        if heading in text:
            body = text.rsplit(heading, 1)[1]
            body = body.removesuffix("\n")
            return body
    return None
