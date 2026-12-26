"""Single-owner transaction ID validation and chat-fallback marker cleanup helpers."""

from __future__ import annotations

import contextlib
import re
import stat
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Final

from essay_writer.workspace.durable import (
    RepoSaveRefused,
    is_allowed_os_link,
    is_link,
    refuse_repo_write,
)

CHAT_FALLBACK_DIRNAME: Final[str] = ".pending-chat-fallback"
_TX_ID_RE: Final[re.Pattern[str]] = re.compile(r"^tx-[0-9a-f]{16}$")


def is_valid_tx_id(tx_id: Any) -> bool:
    """Return True when ``tx_id`` matches the strict ``tx-<16 hex>`` transaction format."""
    return isinstance(tx_id, str) and _TX_ID_RE.fullmatch(tx_id.strip()) is not None


def _has_disallowed_symlink(target: Path) -> bool:
    if is_link(target):
        return True
    starts = (target.parent, Path.cwd()) if not target.is_absolute() else (target.parent,)
    for start in starts:
        current = start
        while True:
            if is_link(current) and not is_allowed_os_link(current):
                return True
            if current.parent == current:
                break
            current = current.parent
    return False


def clear_chat_fallback_markers(
    ws_root: Path,
    tx_ids: Iterable[str],
    *,
    dirname: str = CHAT_FALLBACK_DIRNAME,
) -> None:
    """Safely remove chat-fallback markers without following symlinks or junctions."""
    cleaned = [raw.strip() for raw in tx_ids if is_valid_tx_id(raw)]
    if not cleaned:
        return
    fallback_dir = Path(ws_root) / dirname
    try:
        refuse_repo_write(fallback_dir)
    except RepoSaveRefused:
        return
    if _has_disallowed_symlink(fallback_dir) or not fallback_dir.is_dir():
        return
    for tx_id in cleaned:
        target = fallback_dir / f"{tx_id}.json"
        if is_link(target):
            continue
        with contextlib.suppress(OSError):
            if stat.S_ISREG(target.lstat().st_mode):
                target.unlink(missing_ok=True)
    with contextlib.suppress(OSError):
        if not is_link(fallback_dir) and fallback_dir.is_dir() and not any(fallback_dir.iterdir()):
            fallback_dir.rmdir()
