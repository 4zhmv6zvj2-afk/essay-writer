"""DeepSeek Harness CLI discovery and Windows ``.cmd``/``.bat`` shim hardening."""

from __future__ import annotations

import os
import re
import shutil
import stat
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Final

from essay_writer.workspace.paths import has_symlink_ancestor, is_link

from .validation import has_control_chars

DSH_DEFAULT_APP_CLI: Final[Path] = Path(
    "/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh"
)

_WIN32_CLI_SUFFIXES: Final[frozenset[str]] = frozenset({".exe", ".com", ".cmd", ".bat"})
_WIN32_CMD_SHIM_SUFFIXES: Final[frozenset[str]] = frozenset({".cmd", ".bat"})
_WIN32_JS_SUFFIXES: Final[frozenset[str]] = frozenset({".js", ".mjs", ".cjs"})
_WIN32_CMD_META_RE: Final[re.Pattern[str]] = re.compile(r'[&|<>^%!()"\r\n\x00]')
_WIN32_DP0_JS_RE: Final[re.Pattern[str]] = re.compile(
    r'"?%~dp0[\\/]([^"\r\n&|<>^%!()]+?\.(?:mjs|cjs|js))"?',
    re.IGNORECASE,
)
_MAX_CMD_SHIM_BYTES: Final[int] = 16 * 1024
_STOP_WALK_ROOTS: Final[frozenset[Path]] = frozenset(
    {
        Path("/"),
        Path("/tmp"),  # noqa: S108
        Path("/private/tmp"),
        Path("/var/tmp"),  # noqa: S108
        Path("/private/var/tmp"),
    }
)


def _win32_stop_walk_candidates() -> list[Path]:
    sys_root = Path((os.environ.get("SystemRoot") or "").strip() or "C:\\Windows")
    sys_drive = (os.environ.get("SystemDrive") or "").strip() or "C:"
    stop_candidates: list[Path] = [
        sys_root,
        sys_root / "Temp",
        Path((os.environ.get("ProgramData") or "").strip() or "C:\\ProgramData"),
        Path((os.environ.get("ProgramFiles") or "").strip() or "C:\\Program Files"),
        Path((os.environ.get("ProgramFiles(x86)") or "").strip() or "C:\\Program Files (x86)"),
        Path((os.environ.get("PUBLIC") or "").strip() or f"{sys_drive}\\Users\\Public"),
    ]
    for env_key in ("LOCALAPPDATA", "USERPROFILE", "TEMP", "TMP"):
        configured = (os.environ.get(env_key) or "").strip()
        if configured and not has_control_chars(configured):
            stop_candidates.append(Path(configured))
    try:
        stop_candidates.append(Path.home().parent)
    except (OSError, RuntimeError):
        pass
    return stop_candidates


def is_stop_walk_root(path: Path) -> bool:
    """Return True when upward CLI discovery must stop at ``path``.

    ``_STOP_WALK_ROOTS`` is a read-only deny-list of shared/system roots where
    upward traversal stops; these paths are never written to.
    """
    if path.parent == path or path in _STOP_WALK_ROOTS:
        return True
    try:
        temp_root = Path(tempfile.gettempdir()).resolve()
        if path.resolve() == temp_root:
            return True
    except OSError:
        pass
    if sys.platform == "win32":
        path_norm = os.path.normcase(os.path.normpath(str(path)))
        for cand in _win32_stop_walk_candidates():
            try:
                if path.resolve() == cand.resolve():
                    return True
            except OSError:
                pass
            if path_norm == os.path.normcase(os.path.normpath(str(cand))):
                return True
        return False
    try:
        st = path.lstat()
    except OSError:
        return False
    return stat.S_ISDIR(st.st_mode) and bool(st.st_mode & 0o002)


def is_usable_cli(candidate: Path) -> bool:
    """Return True when ``candidate`` is a safe, executable DSH CLI file."""
    raw = str(candidate)
    if not raw or has_control_chars(raw):
        return False
    if sys.platform == "win32":
        allowed = _WIN32_CLI_SUFFIXES
        raw_pathext = (os.environ.get("PATHEXT") or "").strip()
        if raw_pathext:
            env_exts = {ext.strip().lower() for ext in raw_pathext.split(";") if ext.strip()}
            allowed = allowed & env_exts
        try:
            return candidate.is_file() and candidate.suffix.lower() in allowed
        except OSError:
            return False
    try:
        return candidate.is_file() and os.access(candidate, os.X_OK)
    except OSError:
        return False


def node_executable_cli_candidates(node_raw: str) -> list[Path]:
    """Derive bounded sibling ``cli/bin/dsh`` candidates from ``DSH_NODE_EXECUTABLE``."""
    raw = node_raw.strip()
    if not raw or has_control_chars(raw):
        return []
    node_path = Path(raw).expanduser()
    try:
        parent = node_path.resolve().parent
    except OSError:
        return []
    candidates: list[Path] = []
    seen: set[Path] = set()
    current = parent
    cli_names = ("dsh.exe", "dsh.cmd", "dsh.bat") if sys.platform == "win32" else ("dsh",)
    for _ in range(5):
        if is_stop_walk_root(current):
            break
        for rel_prefix in (("cli", "bin"), ("runtime", "cli", "bin")):
            for cli_name in cli_names:
                cand = current.joinpath(*rel_prefix, cli_name)
                if cand not in seen:
                    seen.add(cand)
                    candidates.append(cand)
        if current.parent == current:
            break
        current = current.parent
    return candidates


def win32_local_app_cli_candidates() -> list[Path]:
    """Return default Windows per-user DeepSeek Harness CLI candidate paths."""
    platform_name: str = sys.platform
    if platform_name != "win32":
        return []
    local_app_data = (os.environ.get("LOCALAPPDATA") or "").strip()
    if not local_app_data or has_control_chars(local_app_data):
        return []
    cli_dir = (
        Path(local_app_data)
        / "Programs"
        / "DeepSeek Harness"
        / "resources"
        / "runtime"
        / "cli"
        / "bin"
    )
    return [cli_dir / "dsh.exe", cli_dir / "dsh.cmd"]


def find_dsh_cli(*, which: Callable[[str], str | None] | None = None) -> Path | None:
    """Locate an executable DeepSeek Harness CLI without following unsafe paths.

    Accepts executable CLI shims/symlinks returned by ``which`` (preferring
    ``dsh.exe`` before ``dsh.cmd`` / ``dsh.bat`` on Windows and rejecting
    ``.ps1``), the default Desktop app CLI binary on macOS and Windows, or a
    sibling ``cli/bin/dsh`` derived from ``DSH_NODE_EXECUTABLE`` (stopping at
    ``/``, drive roots, or world-writable/temp/profile roots), while rejecting
    non-executable files and paths containing control characters.
    """
    finder = which or shutil.which
    names = ("dsh.exe", "dsh.cmd", "dsh.bat", "dsh") if sys.platform == "win32" else ("dsh",)
    for name in names:
        found = finder(name)
        if isinstance(found, str) and found.strip() and not has_control_chars(found):
            cand = Path(found.strip()).expanduser()
            if is_usable_cli(cand):
                return cand
    for win_cand in win32_local_app_cli_candidates():
        if is_usable_cli(win_cand):
            return win_cand
    if is_usable_cli(DSH_DEFAULT_APP_CLI):
        return DSH_DEFAULT_APP_CLI
    node_exe = os.environ.get("DSH_NODE_EXECUTABLE", "")
    if node_exe.strip():
        for cand in node_executable_cli_candidates(node_exe):
            if is_usable_cli(cand):
                return cand
    return None


def _find_sibling_node_exe(
    p1: Path,
    p2: Path,
    p3: Path,
    *,
    p2_allowed: bool,
    p3_allowed: bool,
) -> Path | None:
    node_candidates: list[Path] = [p1 / "node.exe"]
    if p2_allowed:
        node_candidates.append(p2 / "node.exe")
    if p3_allowed:
        node_candidates.extend(
            [
                p3 / "node" / "node.exe",
                p3 / "node" / "bin" / "node.exe",
            ]
        )
    env_node = (os.environ.get("DSH_NODE_EXECUTABLE") or "").strip()
    if env_node and not has_control_chars(env_node):
        node_candidates.append(Path(env_node).expanduser())

    for cand in node_candidates:
        try:
            if (
                cand.suffix.lower() == ".exe"
                and not is_link(cand)
                and not has_symlink_ancestor(cand)
                and cand.is_file()
                and not has_control_chars(str(cand))
            ):
                return cand
        except OSError:
            continue
    return None


def _find_cmd_shim_js_entrypoint(
    cli: Path,
    p1: Path,
    p2: Path,
    *,
    p2_allowed: bool,
    allowed_root: Path,
) -> Path | None:
    js_candidates: list[Path] = []
    try:
        if (
            not is_link(cli)
            and not has_symlink_ancestor(cli)
            and cli.is_file()
            and cli.stat().st_size <= _MAX_CMD_SHIM_BYTES
        ):
            shim_text = cli.read_text(encoding="utf-8", errors="replace")
            for match in _WIN32_DP0_JS_RE.finditer(shim_text):
                rel_raw = match.group(1).replace("\\", "/")
                if has_control_chars(rel_raw):
                    continue
                raw_js = p1 / rel_raw
                if is_link(raw_js) or has_symlink_ancestor(raw_js):
                    continue
                resolved_js = raw_js.resolve()
                if not resolved_js.is_relative_to(allowed_root) or not resolved_js.is_file():
                    continue
                js_candidates.append(resolved_js)
    except OSError:
        pass

    js_candidates.extend(
        [
            cli.with_suffix(".mjs"),
            cli.with_suffix(".cjs"),
            cli.with_suffix(".js"),
        ]
    )
    if p2_allowed:
        js_candidates.extend(
            [
                p2 / "dist" / "cli.js",
                p2 / "bin" / "dsh.js",
                p2 / "index.js",
            ]
        )

    for js_cand in js_candidates:
        try:
            if (
                js_cand.suffix.lower() in _WIN32_JS_SUFFIXES
                and not is_link(js_cand)
                and not has_symlink_ancestor(js_cand)
                and js_cand.is_file()
                and js_cand.resolve().is_relative_to(allowed_root)
                and not has_control_chars(str(js_cand))
            ):
                return js_cand
        except OSError:
            continue
    return None


def resolve_win32_cmd_node_entrypoint(cli: Path) -> tuple[Path, Path] | None:
    """Resolve a sibling ``node.exe`` + JS entrypoint for a Windows ``.cmd``/``.bat`` shim."""
    p1 = cli.parent
    if is_stop_walk_root(p1):
        return None
    p2 = p1.parent
    p2_allowed = p2 != p1 and not is_stop_walk_root(p2)
    p3 = p2.parent
    p3_allowed = p2_allowed and p3 != p2 and not is_stop_walk_root(p3)

    node_exe = _find_sibling_node_exe(p1, p2, p3, p2_allowed=p2_allowed, p3_allowed=p3_allowed)
    if node_exe is None:
        return None

    try:
        allowed_root = p2.resolve() if p2_allowed else p1.resolve()
    except OSError:
        return None

    js_entry = _find_cmd_shim_js_entrypoint(
        cli, p1, p2, p2_allowed=p2_allowed, allowed_root=allowed_root
    )
    if js_entry is None:
        return None
    return node_exe, js_entry


def _is_valid_cmd_exe(raw: str) -> bool:
    if not raw or any(ord(ch) < 32 for ch in raw):
        return False
    candidate = Path(raw)
    try:
        return (
            candidate.is_absolute()
            and candidate.name.casefold() == "cmd.exe"
            and not is_link(candidate)
            and not has_symlink_ancestor(candidate)
            and candidate.is_file()
        )
    except OSError:
        return False


def _safe_comspec() -> str:
    comspec_raw = (os.environ.get("ComSpec") or "").strip()
    if _is_valid_cmd_exe(comspec_raw):
        return comspec_raw
    sys_root = (os.environ.get("SystemRoot") or "").strip()
    if sys_root and not any(ord(ch) < 32 for ch in sys_root):
        fallback = str(Path(sys_root) / "System32" / "cmd.exe")
        if _is_valid_cmd_exe(fallback):
            return fallback
    return "cmd.exe"


def prepare_dsh_cli_argv(cli: Path, args: list[str]) -> list[str]:
    """Build a safe subprocess argv for ``dsh`` (hardened for Windows ``.cmd``/``.bat``)."""
    raw_argv = [str(cli), *args]
    platform_name: str = sys.platform
    if platform_name != "win32" or cli.suffix.lower() not in _WIN32_CMD_SHIM_SUFFIXES:
        return raw_argv

    resolved_node = resolve_win32_cmd_node_entrypoint(cli)
    if resolved_node is not None:
        node_exe, js_entry = resolved_node
        return [str(node_exe), str(js_entry), *args]

    for part in raw_argv:
        if _WIN32_CMD_META_RE.search(part):
            raise ValueError(
                "DeepSeek Harness CLI argument contains unsafe Windows batch metacharacters."
            )

    comspec = _safe_comspec()
    inner = " ".join(f'"{part}"' for part in raw_argv)
    quoted_cmdline = f'"{inner}"'
    return [comspec, "/d", "/s", "/c", quoted_cmdline]
