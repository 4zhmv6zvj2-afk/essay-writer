"""Leaf host-environment adapter and shared primitives for first-run setup."""

from __future__ import annotations

import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PipRunner = Callable[[list[str], Path], dict[str, Any]]
Enable = Callable[[str], dict[str, Any]]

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


def on_mac() -> bool:
    """True when this process is running on macOS."""
    return sys.platform == "darwin"


def package_root() -> Path:
    """Repo root that contains pyproject.toml and src/essay_writer."""
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "pyproject.toml").is_file() and (parent / "src" / "essay_writer").is_dir():
            return parent
    return here.parents[3]


def prompt_path() -> Path:
    packaged = Path(__file__).resolve().parents[1] / "FIRST-RUN.txt"
    if packaged.is_file():
        return packaged
    return package_root() / "FIRST-RUN.txt"


def first_run_prompt() -> str:
    """Prompt text that ships in this copy and inside the package."""
    return prompt_path().read_text(encoding="utf-8")


def under(path: Path, root: Path) -> bool:
    """True when ``path`` resolves inside ``root``."""
    try:
        path.resolve().relative_to(root.resolve())
    except (OSError, ValueError):
        return False
    return True


def internal_volume(path: Path) -> bool:
    """True when ``path`` hits a reserved host volume (ResearchDrive/BackupDrive/ArchiveDrive)."""
    from essay_writer.workspace.paths import refuse_internal_volume

    return refuse_internal_volume(path)


def clone_url(value: str) -> bool:
    """True when ``value`` looks like a remote git clone URL."""
    text = value.strip()
    folded = text.casefold()
    if folded.startswith(("http://", "https://", "git@", "ssh://", "git://")):
        return True
    return folded.endswith(".git") and "://" in folded


def fail(reason: str, **extra: Any) -> dict[str, Any]:
    """Build a failed first-run status payload."""
    body: dict[str, Any] = {"ok": False, "installed": False, "reason": reason}
    body.update(extra)
    return body


@dataclass(frozen=True)
class HostEnv:
    """Injectable host probes for first-run install, host attach, and Mac handoff."""

    is_mac: Callable[[], bool] | None = None
    root: Callable[[], Path] | None = None
    is_internal_volume: Callable[[Path], bool] | None = None

    def check_mac(self) -> bool:
        return self.is_mac() if self.is_mac is not None else on_mac()

    def repo_root(self) -> Path:
        return self.root() if self.root is not None else package_root()

    def check_internal_volume(self, path: Path) -> bool:
        return (
            self.is_internal_volume(path)
            if self.is_internal_volume is not None
            else internal_volume(path)
        )
