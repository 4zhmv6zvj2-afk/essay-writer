"""Model-line and marker stripping for student-facing critical reviews."""

from __future__ import annotations

HOUSE_MODEL = "grok-4.7"
MODEL_LINE = f"Critical note: {HOUSE_MODEL}"


def trim_model_line(markdown: str) -> tuple[str, int]:
    """Drop only the repeated model line. Every other line stays."""
    kept: list[str] = []
    dropped = 0
    for line in markdown.splitlines():
        if line.strip() == MODEL_LINE:
            dropped += 1
            continue
        kept.append(line)
    text = "\n".join(kept)
    if markdown.endswith("\n") and text and not text.endswith("\n"):
        text += "\n"
    return text, dropped


def _marker_only(line: str) -> bool:
    """True when the line is the structural marker and nothing else."""
    return line.strip().casefold().rstrip(":") == "critical note"


def student_review_text(markdown: str) -> str:
    """Review text a student opens.

    The model-metadata line is removed, and so is a line that is only the
    structural marker. A quoted model name stays. The stored markdown that
    ``has_critical_note`` reads is a different copy and keeps that marker.
    """
    if not isinstance(markdown, str) or not markdown:
        return markdown
    cleaned, _dropped = trim_model_line(markdown)
    kept = [line for line in cleaned.splitlines() if not _marker_only(line)]
    text = "\n".join(kept)
    if cleaned.endswith("\n") and text and not text.endswith("\n"):
        text += "\n"
    return text
