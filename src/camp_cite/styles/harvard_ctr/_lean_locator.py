"""Zero-network verified binary locator and bounded runner for ``camp-cite-cli``."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import platform
import stat
import subprocess
import sys
import threading
from collections.abc import Mapping
from pathlib import Path, PureWindowsPath
from typing import Any

from camp_cite._docx_security import _is_link
from camp_cite.styles.harvard_ctr._lean_manifest import (
    ENV_ALLOW_UNPINNED,
    ENV_CACHE_DIR,
    ENV_CLI_PATH,
    SUPPORTED_PLATFORMS,
    LeanKernelUnavailableError,
    LeanManifest,
    PlatformAsset,
    default_cache_root,
    detect_platform,
    expected_binary_path,
    load_lean_manifest,
    unsupported_platform_message,
)

__all__ = [
    "DEFAULT_TIMEOUT_S",
    "ENV_ALLOW_UNPINNED",
    "ENV_CACHE_DIR",
    "ENV_CLI_PATH",
    "LeanKernelUnavailableError",
    "LeanManifest",
    "PlatformAsset",
    "SUPPORTED_PLATFORMS",
    "clear_verified_hash_cache",
    "default_cache_root",
    "describe_lean_kernel_status",
    "detect_platform",
    "expected_binary_path",
    "load_lean_manifest",
    "locate_camp_cite_cli",
    "run_camp_cite_cli",
    "run_camp_cite_cli_json",
    "unsupported_platform_message",
]

DEFAULT_TIMEOUT_S = 15.0
_READ_CHUNK_BYTES = 64 * 1024
_MAX_CACHE_ENTRIES = 64
_OS_ROOT_SYMLINK_NAMES = frozenset({"var", "tmp", "etc"})
_WIN32_ALLOWED_HOME_JUNCTION_NAMES = frozenset({"documents", "desktop", "downloads", "appdata"})
_ONEDRIVE_ENV_VARS = ("OneDrive", "OneDriveCommercial", "OneDriveConsumer")

_CACHE_LOCK = threading.Lock()
_VERIFIED_HASH_CACHE: dict[tuple[str, int, int, int, int, str], bool] = {}


def clear_verified_hash_cache() -> None:
    """Clear the in-process stat-keyed SHA-256 verification cache."""
    with _CACHE_LOCK:
        _VERIFIED_HASH_CACHE.clear()


def _win32_norm(raw: str) -> str:
    return os.path.normcase(os.path.normpath(raw.replace("/", "\\")))


def _is_allowed_os_ancestor_link(
    path: Path,
    *,
    sys_platform: str,
    env: Mapping[str, str],
) -> bool:
    if sys_platform != "win32":
        return (
            path.is_absolute()
            and path.parent == path.parent.parent
            and path.name in _OS_ROOT_SYMLINK_NAMES
        )
    win_p = PureWindowsPath(str(path).replace("/", "\\"))
    if not win_p.is_absolute():
        return False
    p_norm = _win32_norm(str(win_p))
    for env_key in _ONEDRIVE_ENV_VARS:
        configured = env.get(env_key, "").strip()
        if configured and p_norm == _win32_norm(configured):
            return True
    try:
        win_home = PureWindowsPath(str(Path.home()).replace("/", "\\"))
    except (OSError, RuntimeError):
        return False
    home_norm = _win32_norm(str(win_home))
    if p_norm == home_norm:
        return True
    if win_p.name.casefold() == "users" and win_p.parent == win_p.parent.parent:
        sys_drive = env.get("SystemDrive", "").strip()
        allowed_users = {_win32_norm(str(win_home.parent))}
        if sys_drive:
            allowed_users.add(_win32_norm(f"{sys_drive}\\Users"))
        return p_norm in allowed_users
    if _win32_norm(str(win_p.parent)) == home_norm:
        folded = win_p.name.casefold()
        return (
            folded in _WIN32_ALLOWED_HOME_JUNCTION_NAMES
            or folded == "onedrive"
            or folded.startswith("onedrive - ")
        )
    return False


def _refuse_symlink_chain(
    target: Path,
    *,
    sys_platform: str,
    env: Mapping[str, str],
) -> None:
    if _is_link(target):
        raise LeanKernelUnavailableError(
            f"Refusing camp-cite-cli binary because '{target.name}' is a symbolic link or junction.",
            code="symlink_refused",
        )
    starts = (target.parent, Path.cwd()) if not target.is_absolute() else (target.parent,)
    for start in starts:
        current = start
        while True:
            if _is_link(current) and not _is_allowed_os_ancestor_link(
                current, sys_platform=sys_platform, env=env
            ):
                raise LeanKernelUnavailableError(
                    f"Refusing camp-cite-cli path because ancestor '{current.name or current}' "
                    "is a symbolic link or junction.",
                    code="symlink_refused",
                )
            if current.parent == current:
                break
            current = current.parent


def _hash_fd(fd: int) -> str:
    digest = hashlib.sha256()
    while True:
        chunk = os.read(fd, _READ_CHUNK_BYTES)
        if not chunk:
            break
        digest.update(chunk)
    return digest.hexdigest()


def _resolve_candidate(
    manifest: LeanManifest,
    platform_key: str,
    env: Mapping[str, str],
) -> tuple[Path, str, bool]:
    explicit = env.get(ENV_CLI_PATH, "").strip()
    if explicit:
        allow_unpinned = env.get(ENV_ALLOW_UNPINNED, "").strip() == "1"
        return Path(explicit).expanduser(), "env", allow_unpinned
    return expected_binary_path(manifest, platform_key=platform_key, env=env), "cache", False


def _open_binary_fd(candidate: Path) -> int:
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    try:
        return os.open(candidate, flags)
    except FileNotFoundError as exc:
        raise LeanKernelUnavailableError(
            f"camp-cite-cli binary was not found at '{candidate}'. "
            "Run the Essay Writer installer or update command to download it.",
            code="missing_binary",
        ) from exc
    except OSError as exc:
        if _is_link(candidate):
            raise LeanKernelUnavailableError(
                f"Refusing camp-cite-cli binary because '{candidate.name}' is a symbolic link.",
                code="symlink_refused",
            ) from exc
        if candidate.is_dir():
            raise LeanKernelUnavailableError(
                f"camp-cite-cli path '{candidate}' is a directory, not a regular file.",
                code="not_regular_file",
            ) from exc
        raise LeanKernelUnavailableError(
            f"Could not open camp-cite-cli binary at '{candidate}': {exc}",
            code="missing_binary",
        ) from exc


def _open_and_verify_binary(
    candidate: Path,
    *,
    expected_sha256: str,
    allow_unpinned: bool,
    sys_platform: str,
    env: Mapping[str, str],
) -> tuple[Path, bool]:
    _refuse_symlink_chain(candidate, sys_platform=sys_platform, env=env)
    fd = _open_binary_fd(candidate)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise LeanKernelUnavailableError(
                f"camp-cite-cli path '{candidate}' is not a regular file.",
                code="not_regular_file",
            )
        resolved = candidate.resolve()
        if allow_unpinned:
            return resolved, False
        cache_key = (
            str(resolved),
            st.st_dev,
            st.st_ino,
            st.st_size,
            st.st_mtime_ns,
            expected_sha256,
        )
        with _CACHE_LOCK:
            if _VERIFIED_HASH_CACHE.get(cache_key) is True:
                return resolved, True
        actual = _hash_fd(fd)
        if not hmac.compare_digest(actual, expected_sha256):
            raise LeanKernelUnavailableError(
                f"camp-cite-cli binary at '{resolved}' failed SHA-256 verification "
                f"(expected {expected_sha256[:12]}..., got {actual[:12]}...). "
                "Re-run the Essay Writer installer to restore a verified binary.",
                code="hash_mismatch",
            )
        with _CACHE_LOCK:
            if len(_VERIFIED_HASH_CACHE) >= _MAX_CACHE_ENTRIES:
                _VERIFIED_HASH_CACHE.clear()
            _VERIFIED_HASH_CACHE[cache_key] = True
        return resolved, True
    finally:
        os.close(fd)


def locate_camp_cite_cli(
    *,
    env: Mapping[str, str] | None = None,
    sys_platform: str | None = None,
    machine: str | None = None,
) -> Path:
    """Locate and SHA-256 verify ``camp-cite-cli``, failing closed on any problem."""
    active_env = os.environ if env is None else env
    plat = (sys.platform if sys_platform is None else sys_platform).lower()
    mach = (platform.machine() if machine is None else machine).lower()
    platform_key = detect_platform(sys_platform=plat, machine=mach)
    if platform_key is None:
        raise LeanKernelUnavailableError(
            unsupported_platform_message(sys_platform=plat, machine=mach),
            code="unsupported_platform",
        )
    manifest = load_lean_manifest()
    asset = manifest.platforms[platform_key]
    candidate, _source, allow_unpinned = _resolve_candidate(manifest, platform_key, active_env)
    resolved, _verified = _open_and_verify_binary(
        candidate,
        expected_sha256=asset.sha256,
        allow_unpinned=allow_unpinned,
        sys_platform=plat,
        env=active_env,
    )
    return resolved


def describe_lean_kernel_status(
    *,
    env: Mapping[str, str] | None = None,
    sys_platform: str | None = None,
    machine: str | None = None,
) -> dict[str, Any]:
    """Read-only status report for ``--health`` (zero network, zero subprocesses)."""
    active_env = os.environ if env is None else env
    plat = (sys.platform if sys_platform is None else sys_platform).lower()
    mach = (platform.machine() if machine is None else machine).lower()
    manifest = load_lean_manifest()
    platform_key = detect_platform(sys_platform=plat, machine=mach)
    if platform_key is None:
        return {
            "status": "unsupported",
            "ok": False,
            "platform": None,
            "os_arch": f"{plat}/{mach}",
            "manifest_version": manifest.version,
            "manifest_tag": manifest.tag,
            "expected_sha256": None,
            "resolved_path": None,
            "source": None,
            "unpinned_override": False,
            "reason": "unsupported_platform",
            "message": unsupported_platform_message(sys_platform=plat, machine=mach),
        }
    asset = manifest.platforms[platform_key]
    candidate, source, allow_unpinned = _resolve_candidate(manifest, platform_key, active_env)
    base_report: dict[str, Any] = {
        "platform": platform_key,
        "os_arch": f"{plat}/{mach}",
        "manifest_version": manifest.version,
        "manifest_tag": manifest.tag,
        "expected_sha256": asset.sha256,
        "resolved_path": str(candidate),
        "source": source,
        "unpinned_override": allow_unpinned,
    }
    try:
        resolved, hash_verified = _open_and_verify_binary(
            candidate,
            expected_sha256=asset.sha256,
            allow_unpinned=allow_unpinned,
            sys_platform=plat,
            env=active_env,
        )
    except LeanKernelUnavailableError as exc:
        status = "missing" if exc.code == "missing_binary" else "unverified"
        return {
            **base_report,
            "status": status,
            "ok": False,
            "reason": exc.code,
            "message": str(exc),
        }
    if not hash_verified:
        return {
            **base_report,
            "status": "unverified",
            "ok": False,
            "resolved_path": str(resolved),
            "reason": "unpinned_override",
            "message": (
                f"camp-cite-cli at '{resolved}' is running with "
                f"{ENV_ALLOW_UNPINNED}=1 (SHA-256 check skipped for local development)."
            ),
        }
    return {
        **base_report,
        "status": "verified",
        "ok": True,
        "resolved_path": str(resolved),
        "reason": None,
        "message": f"camp-cite-cli {manifest.tag} ({platform_key}) is present and SHA-256 verified.",
    }


def _subprocess_creationflags() -> int:
    platform_name: str = sys.platform
    if platform_name != "win32":
        return 0
    return int(getattr(subprocess, "CREATE_NO_WINDOW", 0))


def run_camp_cite_cli(
    payload: bytes,
    *,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    binary_path: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> bytes:
    """Invoke ``camp-cite-cli`` with bounded timeout and ``shell=False``."""
    binary = locate_camp_cite_cli(env=env) if binary_path is None else Path(binary_path)
    run_kwargs: dict[str, Any] = {
        "input": payload,
        "capture_output": True,
        "shell": False,
        "timeout": timeout_s,
        "check": False,
    }
    creationflags = _subprocess_creationflags()
    if creationflags:
        run_kwargs["creationflags"] = creationflags
    try:
        completed = subprocess.run([str(binary)], **run_kwargs)
    except subprocess.TimeoutExpired as exc:
        raise LeanKernelUnavailableError(
            f"camp-cite-cli timed out after {timeout_s:g}s.",
            code="execution_failed",
        ) from exc
    except OSError as exc:
        raise LeanKernelUnavailableError(
            f"Could not execute camp-cite-cli at '{binary}': {exc}",
            code="execution_failed",
        ) from exc
    if completed.returncode != 0:
        detail = completed.stderr.decode("utf-8", errors="replace").strip()[:400]
        suffix = f": {detail}" if detail else ""
        raise LeanKernelUnavailableError(
            f"camp-cite-cli exited with status {completed.returncode}{suffix}",
            code="execution_failed",
        )
    return bytes(completed.stdout)


def run_camp_cite_cli_json(
    request: Mapping[str, Any],
    *,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    binary_path: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Send one JSON request to ``camp-cite-cli`` and decode its JSON object reply."""
    payload = json.dumps(request, ensure_ascii=False).encode("utf-8")
    raw_out = run_camp_cite_cli(payload, timeout_s=timeout_s, binary_path=binary_path, env=env)
    try:
        parsed = json.loads(raw_out.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise LeanKernelUnavailableError(
            f"camp-cite-cli returned invalid JSON: {exc}",
            code="execution_failed",
        ) from exc
    if not isinstance(parsed, dict):
        raise LeanKernelUnavailableError(
            "camp-cite-cli response must be a JSON object.",
            code="execution_failed",
        )
    return parsed
