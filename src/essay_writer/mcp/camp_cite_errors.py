"""Plain-English refusal formatting and early platform warnings for ``camp-cite-cli``."""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Any, Final

from essay_writer.citations.lean_kernel import (
    ENV_ALLOW_UNPINNED,
    ENV_CLI_PATH,
    LeanKernelUnavailableError,
    detect_platform,
    unsupported_platform_message,
)
from essay_writer.engine.compiler import CompileError
from essay_writer.research import safe_url

CAMP_CITE_UNAVAILABLE_CODE: Final[str] = "camp-cite-cli-unavailable"
ENV_NO_AUTO_DOWNLOAD: Final[str] = "CAMP_CITE_NO_AUTO_DOWNLOAD"
_DISABLED_VALUES: Final[frozenset[str]] = frozenset({"1", "true", "yes", "on"})
LEAN_BACKED_STYLES: Final[frozenset[str]] = frozenset({"harvard_ctr", "harvard_au", "apa7"})

DEFAULT_UNAVAILABLE_NEXT_STEP: Final[str] = (
    "Connect to the internet and try again so Essay Writer can download and verify "
    "camp-cite-cli automatically, or set CAMP_CITE_CLI_PATH to a verified binary."
)


def is_lean_backed_style(style_id: str) -> bool:
    """Return True when ``style_id`` executes citation formatting via ``camp-cite-cli``."""
    return style_id in LEAN_BACKED_STYLES


def is_no_auto_download_env(env: Mapping[str, str] | None = None) -> bool:
    """Return True when ``CAMP_CITE_NO_AUTO_DOWNLOAD`` is explicitly enabled."""
    active_env = os.environ if env is None else env
    return active_env.get(ENV_NO_AUTO_DOWNLOAD, "").strip().casefold() in _DISABLED_VALUES


def is_resolvers_off(env: Mapping[str, str] | None = None) -> bool:
    """Return True when ``ESSAY_WRITER_RESOLVERS=off`` puts Essay Writer in offline mode."""
    if env is None:
        return safe_url.resolver_mode() == "off"
    mode = env.get("ESSAY_WRITER_RESOLVERS", "live").strip().casefold() or "live"
    return mode == "off"


def is_auto_download_disabled(env: Mapping[str, str] | None = None) -> bool:
    """Return True when env guards prohibit lazy ``camp-cite-cli`` downloads."""
    return is_no_auto_download_env(env) or is_resolvers_off(env)


def has_explicit_cli_path(env: Mapping[str, str] | None = None) -> bool:
    """Return True when the caller explicitly configured ``CAMP_CITE_CLI_PATH``."""
    active_env = os.environ if env is None else env
    return bool(active_env.get(ENV_CLI_PATH, "").strip())


def has_unpinned_cli_override(env: Mapping[str, str] | None = None) -> bool:
    """Return True when both ``CAMP_CITE_CLI_PATH`` and ``CAMP_CITE_ALLOW_UNPINNED_CLI=1`` are set."""
    active_env = os.environ if env is None else env
    return (
        has_explicit_cli_path(active_env) and active_env.get(ENV_ALLOW_UNPINNED, "").strip() == "1"
    )


def extract_lean_kernel_error(exc: BaseException) -> LeanKernelUnavailableError | None:
    """Unwrap a direct ``LeanKernelUnavailableError`` or one chained under ``CompileError``."""
    if isinstance(exc, LeanKernelUnavailableError):
        return exc
    if isinstance(exc, CompileError) and isinstance(exc.__cause__, LeanKernelUnavailableError):
        return exc.__cause__
    return None


def unsupported_platform_warning(
    *,
    style_id: str | None = None,
    env: Mapping[str, str] | None = None,
) -> str | None:
    """Return Core's canonical unsupported-platform warning when Lean is unavailable here."""
    if style_id is not None and not is_lean_backed_style(style_id):
        return None
    if has_unpinned_cli_override(env) or detect_platform() is not None:
        return None
    return unsupported_platform_message()


def attach_platform_warning(
    summary: str,
    data: dict[str, Any],
    *,
    style_id: str | None = None,
) -> str:
    """Append an early unsupported-platform warning to summary and data when applicable."""
    warning = unsupported_platform_warning(style_id=style_id)
    if warning is None:
        return summary
    data["platform_warning"] = warning
    return f"{summary} Note: {warning}"


def _unsupported_platform_parts(raw_message: str) -> tuple[str, str]:
    summary = raw_message.strip() or unsupported_platform_message()
    next_step = (
        "Build camp-cite-cli from source and set CAMP_CITE_CLI_PATH (with "
        "CAMP_CITE_ALLOW_UNPINNED_CLI=1 for a local build), or run on macOS Apple Silicon "
        "(macos-arm64), Linux x86_64 (linux-x64), or 64-bit Windows (windows-x64)."
    )
    return summary, next_step


def _format_download_failure(
    download_result: Mapping[str, Any],
) -> tuple[str, str, dict[str, Any]]:
    reason = str(download_result.get("reason") or "download_failed")
    raw_msg = str(download_result.get("message") or "").strip()
    data: dict[str, Any] = {"reason": reason, "auto_download_attempted": True}

    if reason == "download_failed":
        detail = f" ({raw_msg})" if raw_msg else ""
        summary = (
            "The verified citation binary (camp-cite-cli) is not cached locally and could not be "
            f"downloaded right now{detail}."
        )
        next_step = (
            "Connect to the internet and try again so Essay Writer can download and verify "
            "camp-cite-cli automatically, or copy a verified binary into your cache and set "
            "CAMP_CITE_CLI_PATH."
        )
        return summary, next_step, data

    if reason == "hash_mismatch":
        summary = (
            "The downloaded camp-cite-cli binary failed SHA-256 checksum verification and was "
            "rejected for safety."
        )
        next_step = (
            "Check your network connection or proxy and try again, or install the pinned "
            "camp-cite-cli release manually and point CAMP_CITE_CLI_PATH to it."
        )
        return summary, next_step, data

    if reason == "symlink_refused":
        summary = (
            "Could not install camp-cite-cli because the cache directory or target path uses a "
            "symbolic link or shortcut."
        )
        next_step = (
            "Use a regular directory (not a symlink or alias) for the cache, or set "
            "CAMP_CITE_CACHE_DIR to a regular folder and try again."
        )
        return summary, next_step, data

    if reason == "unsupported_platform":
        summary, next_step = _unsupported_platform_parts(raw_msg)
        return summary, next_step, data

    summary = raw_msg or "The verified citation binary (camp-cite-cli) could not be installed."
    next_step = (
        "Check folder permissions for the Essay Writer cache directory, or set "
        "CAMP_CITE_CACHE_DIR or CAMP_CITE_CLI_PATH to a writable regular path and try again."
    )
    return summary, next_step, data


def format_lean_kernel_error(
    exc: LeanKernelUnavailableError,
    *,
    download_result: Mapping[str, Any] | None = None,
    auto_download_attempted: bool = False,
    env: Mapping[str, str] | None = None,
) -> tuple[str, str, str, dict[str, Any]]:
    """Map ``LeanKernelUnavailableError`` (and optional download result) to MCP refusal parts."""
    if download_result is not None and download_result.get("ok") is not True:
        dl_summary, dl_next_step, dl_data = _format_download_failure(download_result)
        return CAMP_CITE_UNAVAILABLE_CODE, dl_summary, dl_next_step, dl_data

    code = exc.code or "unavailable"
    explicit_path = has_explicit_cli_path(env)
    data: dict[str, Any] = {
        "reason": code,
        "auto_download_attempted": auto_download_attempted,
    }

    if code == "unsupported_platform":
        summary, next_step = _unsupported_platform_parts(str(exc))
        return CAMP_CITE_UNAVAILABLE_CODE, summary, next_step, data

    if code == "missing_binary":
        if explicit_path:
            data["reason"] = "explicit_path_missing"
            summary = (
                "The camp-cite-cli binary configured by CAMP_CITE_CLI_PATH was not found or could "
                "not be opened."
            )
            next_step = (
                "Check that CAMP_CITE_CLI_PATH points to an existing verified camp-cite-cli "
                "binary, or unset CAMP_CITE_CLI_PATH so Essay Writer can download the pinned "
                "release automatically."
            )
            return CAMP_CITE_UNAVAILABLE_CODE, summary, next_step, data
        if is_no_auto_download_env(env):
            data["reason"] = "auto_download_disabled"
            summary = (
                "The verified citation binary (camp-cite-cli) is not installed yet, and automatic "
                "download is disabled by CAMP_CITE_NO_AUTO_DOWNLOAD."
            )
            next_step = (
                "Unset CAMP_CITE_NO_AUTO_DOWNLOAD so Essay Writer can download it automatically, "
                "run the Essay Writer installer or update command while online, or set "
                "CAMP_CITE_CLI_PATH to a verified binary."
            )
            return CAMP_CITE_UNAVAILABLE_CODE, summary, next_step, data
        if is_resolvers_off(env):
            data["reason"] = "auto_download_disabled"
            summary = (
                "The verified citation binary (camp-cite-cli) is not installed yet, and automatic "
                "download is skipped while ESSAY_WRITER_RESOLVERS=off."
            )
            next_step = (
                "Unset ESSAY_WRITER_RESOLVERS=off (or set it to live) so Essay Writer can "
                "download camp-cite-cli automatically, run the Essay Writer installer while "
                "online, or set CAMP_CITE_CLI_PATH to a verified binary."
            )
            return CAMP_CITE_UNAVAILABLE_CODE, summary, next_step, data
        summary = (
            "The verified citation binary (camp-cite-cli) is not installed locally yet and could "
            "not be loaded."
        )
        return CAMP_CITE_UNAVAILABLE_CODE, summary, DEFAULT_UNAVAILABLE_NEXT_STEP, data

    if code == "hash_mismatch":
        summary = (
            "The camp-cite-cli binary failed SHA-256 checksum verification and was refused for "
            "safety."
        )
        next_step = (
            "Replace the binary at CAMP_CITE_CLI_PATH with a verified release, or unset "
            "CAMP_CITE_CLI_PATH and re-run the Essay Writer installer to restore a verified binary."
            if explicit_path
            else "Delete the corrupted cached camp-cite-cli binary and try again while online so "
            "Essay Writer can download a fresh verified copy."
        )
        return CAMP_CITE_UNAVAILABLE_CODE, summary, next_step, data

    if code == "symlink_refused":
        summary = (
            "The camp-cite-cli binary was refused because its path or cache folder uses a "
            "symbolic link or shortcut."
        )
        next_step = (
            "Point CAMP_CITE_CLI_PATH or CAMP_CITE_CACHE_DIR to a regular file in a regular "
            "folder (not a symlink or alias), then try again."
        )
        return CAMP_CITE_UNAVAILABLE_CODE, summary, next_step, data

    if code == "not_regular_file":
        summary = "The configured camp-cite-cli path is not a regular executable file."
        next_step = (
            "Point CAMP_CITE_CLI_PATH to the camp-cite-cli executable file itself (not a folder), "
            "or unset it to use the managed cache."
        )
        return CAMP_CITE_UNAVAILABLE_CODE, summary, next_step, data

    if code == "execution_failed":
        detail = str(exc).strip()
        summary = (
            f"The verified citation binary (camp-cite-cli) could not run cleanly: {detail}"
            if detail
            else "The verified citation binary (camp-cite-cli) could not run cleanly."
        )
        next_step = (
            "Check that the binary matches your system architecture and has execute permission, "
            "or re-run the Essay Writer installer and try again."
        )
        return CAMP_CITE_UNAVAILABLE_CODE, summary, next_step, data

    summary = str(exc).strip() or "The verified citation binary (camp-cite-cli) is unavailable."
    return CAMP_CITE_UNAVAILABLE_CODE, summary, DEFAULT_UNAVAILABLE_NEXT_STEP, data


def format_lean_kernel_student_error(exc: LeanKernelUnavailableError) -> tuple[str, str, str]:
    """Return ``(error_code, summary, next_step)`` for ``common.format_student_error``."""
    code, summary, next_step, _data = format_lean_kernel_error(exc)
    return code, summary, next_step
