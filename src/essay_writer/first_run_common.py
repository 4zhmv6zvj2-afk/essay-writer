"""Shared primitives for the first-run modules.

Path discovery, prompt text, and the small path guards are shared by the
install, host-config, Mac-handoff, and CLI modules. Keeping them here means
those modules can depend on one another without a cycle.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

PipRunner = Callable[[list[str], Path], dict[str, Any]]
Enable = Callable[[str], dict[str, Any]]


def package_root() -> Path:
    """Repo root that contains pyproject.toml and src/essay_writer."""
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "pyproject.toml").is_file() and (parent / "src" / "essay_writer").is_dir():
            return parent
    return here.parents[2]


def prompt_path() -> Path:
    packaged = Path(__file__).resolve().parent / "FIRST-RUN.txt"
    if packaged.is_file():
        return packaged
    return package_root() / "FIRST-RUN.txt"


def first_run_prompt() -> str:
    """Prompt text that ships in this copy and inside the package."""
    return prompt_path().read_text(encoding="utf-8")


def _under(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
    except (OSError, ValueError):
        return False
    return True


def _internal_volume(path: Path) -> bool:
    from essay_writer.paths import _refuse_internal_volume

    return _refuse_internal_volume(path)


def _clone_url(value: str) -> bool:
    text = value.strip()
    folded = text.casefold()
    if folded.startswith(("http://", "https://", "git@", "ssh://", "git://")):
        return True
    return folded.endswith(".git") and "://" in folded


def _fail(reason: str, **extra: Any) -> dict[str, Any]:
    body: dict[str, Any] = {"ok": False, "installed": False, "reason": reason}
    body.update(extra)
    return body


RESIDUALS: dict[str, str] = {
    "context-flag": (
        "The per-stage context_window is applied on grok --rules via stage_launch "
        "(Context window N in the rules text). "
        "The grok CLI sets the model with --model and the reasoning effort with --effort. "
        "It has no separate context-window flag."
    ),
    "install-root": (
        "Unpack and pip install -e . use /workspace/essay-writer-install when /workspace exists. "
        "GROK_HOME and ~/.grok are the grok config home, not an essay install folder."
    ),
    "deliverable-packing": (
        "Build handoff copies annotation.docx, download-list.docx, papers.zip, and critical-reviews.zip "
        "when those files are already in the sequence output. It does not write them. "
        "A missing file stays missing. "
        "An ad-hoc folder that is not a sequence still copies an existing .docx or .zip only."
    ),
    "mac-handoff": (
        "When this computer is not the Mac, set ESSAY_WRITER_MAC_DIR to the mounted "
        "Documents/Essay Bot folder on the Mac, or use Documents/Essay Bot when that folder "
        "already exists on a visible Mac home. Per-sequence Word and zip copies land under "
        "Essay Bot/<module>/<essay_id>/; module-shared files use Essay Bot/<module>/shared/. "
        "Otherwise the copy returns mac-not-mounted and leaves the file in place."
    ),
    "open-grok-session": (
        "Build attach writes project .grok/config.toml and, when ~/.grok or GROK_HOME exists outside tests, the user config.toml, "
        "then runs grok mcp enable when the grok binary is on PATH so an open Grok session picks up essay-writer. "
        "A config write alone is not enough when enable does not run."
    ),
}
