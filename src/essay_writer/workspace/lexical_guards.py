"""Purely lexical pre-confinement path guards and private-file mode helpers."""

from __future__ import annotations

import os
import posixpath
import stat
import sys
from collections.abc import Sequence
from pathlib import Path, PurePosixPath
from typing import Final

from essay_writer.workspace.durable import replace_bytes, replace_secret_bytes
from essay_writer.workspace.setup_store import SETUP_SENSITIVE_FILES
from essay_writer.workspace.system_paths import check_system_or_unc_candidate

PRIVATE_DIAGNOSTIC_FILENAMES: Final[frozenset[str]] = frozenset(
    {
        "debug.log",
        "debug.log.1",
        "incident.jsonl",
        "incident.jsonl.1",
        "ml-events.jsonl",
        "ml-events.jsonl.1",
        "debug.zip",
        "support.zip",
        ".decision-audit-cache.json",
        ".decision-audit-provenance.json",
    }
)

_MAC_PRIVATE_ALIASES: Final[tuple[str, ...]] = ("/private/var/", "/private/tmp/", "/private/etc/")


def has_control_chars(raw: str) -> bool:
    return "\x00" in raw or "\n" in raw or "\r" in raw


def has_parent_traversal(raw: str) -> bool:
    return any(part == ".." for part in raw.replace("\\", "/").split("/"))


def is_backslash_rooted(raw: str) -> bool:
    return raw.startswith("\\")


def has_hidden_segment(path: Path) -> bool:
    return any(part.startswith(".") and part not in {"", "."} for part in path.parts)


def validate_lexical_path_text(
    raw: str,
    *,
    label: str = "path",
    reject_traversal: bool = True,
    reject_backslash_root: bool = False,
    reject_tilde: bool = False,
) -> Path:
    """Validate raw path text lexically without touching the filesystem."""
    if has_control_chars(raw):
        raise ValueError(f"That {label} is not valid.")
    if reject_traversal and has_parent_traversal(raw):
        raise ValueError(f"{label.capitalize()} cannot contain parent-directory traversal.")
    if reject_backslash_root and is_backslash_rooted(raw):
        raise ValueError(f"That {label} is not valid.")
    if reject_tilde and raw.startswith("~"):
        raise ValueError(f"That {label} is not valid.")
    check_system_or_unc_candidate(Path(raw))
    expanded = Path(raw).expanduser()
    check_system_or_unc_candidate(expanded)
    return expanded


def validate_optional_lexical_dir(
    raw: str | None,
    label: str,
    *,
    reject_tilde: bool = False,
) -> Path | None:
    """Validate an optional caller-supplied directory path lexically before any FS I/O."""
    if raw is None:
        return None
    return validate_lexical_path_text(
        raw,
        label=label,
        reject_traversal=True,
        reject_backslash_root=True,
        reject_tilde=reject_tilde,
    )


def _lexical_posix_norm(path: Path) -> PurePosixPath:
    text = posixpath.normpath(str(path).replace("\\", "/"))
    active_platform: str = sys.platform
    if active_platform in {"win32", "darwin"}:
        text = text.casefold()
    return PurePosixPath(text)


def _mac_alias_variants(norm: PurePosixPath) -> tuple[PurePosixPath, ...]:
    active_platform: str = sys.platform
    if active_platform != "darwin":
        return (norm,)
    text = norm.as_posix()
    for prefix in _MAC_PRIVATE_ALIASES:
        if text.startswith(prefix):
            return (norm, PurePosixPath("/" + text[len("/private/") :]))
    return (norm,)


def is_lexically_under_any(path: Path, roots: Sequence[Path]) -> bool:
    """True when ``path`` sits strictly beneath one of ``roots`` using lexical checks only."""
    cand_norm = _lexical_posix_norm(path)
    cand_variants = _mac_alias_variants(cand_norm)
    for root in roots:
        root_variants = _mac_alias_variants(_lexical_posix_norm(root))
        for cand in cand_variants:
            for base in root_variants:
                if cand != base and cand.is_relative_to(base):
                    return True
    return False


def validate_lexical_local_delete_path(
    raw: str,
    *,
    allowed_roots: Sequence[Path] | None,
    suffixes: frozenset[str],
) -> tuple[Path | None, str | None]:
    """Validate a candidate local deletion path lexically before any filesystem I/O."""
    try:
        path = validate_lexical_path_text(
            raw,
            label="local file path",
            reject_traversal=True,
            reject_backslash_root=True,
        )
    except ValueError as exc:
        return None, str(exc)
    if not path.is_absolute():
        return None, "Give a full absolute path for each local file."
    if path.suffix.lower() not in suffixes:
        return None, "Only .docx and .zip files on your computer can be removed."
    if has_hidden_segment(path):
        return None, "Hidden files cannot be removed."
    if allowed_roots is not None and not is_lexically_under_any(path, allowed_roots):
        return (
            None,
            "Only files inside this essay folder or your configured Documents/Essay Bot handoff folder can be removed.",
        )
    return path, None


def is_blocked_handoff_filename(name: str) -> bool:
    """True for hidden, setup-secret, or private diagnostic filenames blocked from Mac copies."""
    return name.startswith(".") or name.casefold() in {
        *SETUP_SENSITIVE_FILES,
        *PRIVATE_DIAGNOSTIC_FILENAMES,
    }


def is_private_mode(st_mode: int) -> bool:
    """True on POSIX when a regular file has zero group/other permission bits (e.g. 0600)."""
    return os.name != "nt" and stat.S_ISREG(st_mode) and (st_mode & 0o077) == 0


def is_private_source_file(path: Path) -> bool:
    """Return True if ``path`` is a regular POSIX file with restrictive mode (``& 0o077 == 0``)."""
    if os.name == "nt":
        return False
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return is_private_mode(st.st_mode)


def replace_preserving_privacy(target: Path, data: bytes, *, is_private: bool) -> None:
    """Atomically write ``data`` to ``target``, keeping ``0600`` when ``is_private`` is True."""
    if is_private:
        replace_secret_bytes(target, data)
    else:
        replace_bytes(target, data)
