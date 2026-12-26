"""Leaf host-environment adapter and shared primitives for first-run setup."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
import sysconfig
import tomllib
from collections.abc import Callable, Sequence
from importlib.resources import files
from pathlib import Path
from typing import Any

from essay_writer._vendor import python_mcp_bootstrap as _bootstrap_core
from essay_writer.workspace.paths import is_link, refuse_internal_volume

PipRunner = Callable[[list[str], Path], dict[str, Any]]
Enable = Callable[[str], dict[str, Any]]

BUILD_REQUIREMENTS = "requirements-build.txt"
RUNTIME_REQUIREMENTS = "requirements-runtime.txt"
SHA256_HEX = re.compile(r"[0-9a-f]{64}")
_PIP_ONLY_FLAGS = frozenset({"--disable-pip-version-check"})


class InstallerUnavailableError(RuntimeError):
    """Neither pip nor uv is available to install into the target Python interpreter."""

    def __init__(self, detail: str, *, reason: str = "needs_uv") -> None:
        super().__init__(detail)
        self.reason = reason


def find_uv() -> str | None:
    """Locate ``uv`` using the vendored bootstrap search order."""
    return _bootstrap_core.find_uv()


def has_pip(python: str | Path | None = None) -> bool:
    """True when ``pip`` is importable in ``python`` (defaulting to ``sys.executable``)."""
    target = str(python) if python is not None else sys.executable
    if target == sys.executable:
        return importlib.util.find_spec("pip") is not None
    try:
        completed = subprocess.run(
            [
                target,
                "-c",
                "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('pip') else 1)",
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return completed.returncode == 0


def pip_install_command(
    args: Sequence[str],
    *,
    python: str | Path | None = None,
    uv: str | None = None,
) -> list[str]:
    """Build a ``pip install`` or ``uv pip install --python ...`` argv for ``python``.

    Uses ``<python> -m pip install <args>`` when ``pip`` is importable in the
    target interpreter, otherwise falls back to
    ``<uv> pip install --python <python> <args>`` (stripping pip-only flags such
    as ``--disable-pip-version-check``). Raises ``InstallerUnavailableError``
    (with ``reason='needs_uv'``) when neither ``pip`` nor ``uv`` is available.
    """
    target = str(python) if python is not None else sys.executable
    if has_pip(target):
        return [target, "-m", "pip", "install", *args]
    resolved_uv = uv if uv is not None else find_uv()
    if not resolved_uv:
        raise InstallerUnavailableError(
            "Neither pip nor uv is available for this Python environment. "
            "Install uv (https://docs.astral.sh/uv/) or seed pip in this environment, then retry.",
            reason="needs_uv",
        )
    uv_args = [arg for arg in args if arg not in _PIP_ONLY_FLAGS]
    return [resolved_uv, "pip", "install", "--python", target, *uv_args]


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
        "Build attach writes project .grok/config.toml and, when ~/.grok or GROK_HOME exists outside tests, "
        "the user config.toml, plus user ~/.cursor/mcp.json when ~/.cursor exists, "
        "then runs grok mcp enable when the grok binary is on PATH so an open Grok session picks up essay-writer. "
        "A config write alone is not enough when enable does not run."
    ),
}


def on_mac() -> bool:
    """True when this process is running on macOS."""
    return sys.platform == "darwin"


def on_windows() -> bool:
    """True when this process is running on Windows."""
    return sys.platform == "win32"


def package_root() -> Path:
    """Repo root that contains pyproject.toml and src/essay_writer."""
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "pyproject.toml").is_file() and (parent / "src" / "essay_writer").is_dir():
            return parent
    return here.parents[3]


def prompt_path() -> Path:
    return Path(__file__).resolve().parents[1] / "FIRST-RUN.txt"


def first_run_prompt() -> str:
    """Prompt text packaged at src/essay_writer/FIRST-RUN.txt."""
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

    return refuse_internal_volume(path)


def clone_url(value: str) -> bool:
    """True when ``value`` looks like a remote git clone URL."""
    text = value.strip()
    folded = text.casefold()
    if folded.startswith(("http://", "https://", "git@", "ssh://", "git://")):
        return True
    return folded.endswith(".git") and "://" in folded


def has_unsafe_argv_char(value: str) -> bool:
    """True when a launch command or argument contains a newline or NUL byte."""
    return "\r" in value or "\n" in value or "\x00" in value


def writer_script_candidates() -> list[Path]:
    """Places pip may have written the essay-writer script."""

    script_names = (
        ("essay-writer.exe", "essay-writer") if sys.platform == "win32" else ("essay-writer",)
    )
    found: list[Path] = []
    for scheme in ("posix_user", "nt_user", None):
        try:
            scripts = (
                sysconfig.get_path("scripts")
                if scheme is None
                else sysconfig.get_path("scripts", scheme)
            )
        except (KeyError, TypeError):
            scripts = None
        if scripts:
            for script_name in script_names:
                found.append(Path(scripts) / script_name)
    found.append(Path.home() / ".local" / "bin" / "essay-writer")
    unique: list[Path] = []
    seen: set[str] = set()
    for path in found:
        key = str(path)
        if key in seen:
            continue
        seen.add(key)
        unique.append(path)
    return unique


def writer_script() -> Path | None:
    """Installed essay-writer script, including one sitting off PATH."""
    for path in writer_script_candidates():
        if path.is_file():
            return path.resolve()
    return None


def serving_interpreter() -> Path | None:
    """Interpreter the bootstrap chose when it replaced the bare command.

    Set only when bootstrap had to change interpreters (a provisioned 3.15 or
    an explicit --python). The absolute path keeps the host off an old Python.
    """
    raw = os.environ.get("ESSAY_WRITER_INTERPRETER", "").strip()
    if not raw or has_unsafe_argv_char(raw):
        return None
    path = Path(raw)
    return path if path.is_file() else None


def mcp_template() -> dict[str, Any]:
    """Server entries declared in packaged runtime/mcp.config.json. Reviewer stays optional."""
    raw = files("essay_writer.runtime").joinpath("mcp.config.json").read_text(encoding="utf-8")
    data = json.loads(raw)
    servers = data.get("mcpServers") if isinstance(data, dict) else None
    if not isinstance(servers, dict) or "essay-writer" not in servers:
        raise ValueError("runtime/mcp.config.json is missing the essay-writer server")
    return servers


def pinned_install_commands(
    target_args: Sequence[str],
    *,
    python: str | Path | None = None,
    uv: str | None = None,
) -> list[list[str]]:
    """Build the two-step hash-pinned install commands for an unpacked release."""
    return [
        pip_install_command(
            ["--require-hashes", "-r", BUILD_REQUIREMENTS, "-r", RUNTIME_REQUIREMENTS],
            python=python,
            uv=uv,
        ),
        pip_install_command(
            ["--no-deps", "--no-build-isolation", *target_args],
            python=python,
            uv=uv,
        ),
    ]


def normalize_sha256(value: object) -> str | None:
    """Return a lowercased 64-character hex SHA-256 string, or None when invalid."""
    if not isinstance(value, str):
        return None
    normalized = value.strip().casefold()
    return normalized if SHA256_HEX.fullmatch(normalized) else None


def declares_essay_writer(text: str) -> bool:
    """True when ``pyproject.toml`` text declares ``project.name == 'essay-writer'``."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return False
    project = data.get("project")
    return isinstance(project, dict) and project.get("name") == "essay-writer"


def find_project_root(dest: Path) -> Path | None:
    """Locate ``dest`` or a direct child directory declaring the ``essay-writer`` project."""
    try:
        children = sorted(dest.iterdir(), key=lambda item: item.name)
    except OSError:
        return None
    for candidate in (dest, *children):
        pyproject = candidate / "pyproject.toml"
        if (
            is_link(candidate)
            or not candidate.is_dir()
            or is_link(pyproject)
            or not pyproject.is_file()
        ):
            continue
        try:
            text = pyproject.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if declares_essay_writer(text):
            return candidate
    return None


def fail(reason: str, **extra: Any) -> dict[str, Any]:
    """Build a failed first-run status payload."""
    body: dict[str, Any] = {"ok": False, "installed": False, "reason": reason}
    body.update(extra)
    return body
