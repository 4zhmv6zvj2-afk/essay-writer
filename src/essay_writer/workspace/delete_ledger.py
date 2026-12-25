"""Preview ledger helpers for confirm-gated project and local-file deletion."""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

from essay_writer.workspace.confirm import now
from essay_writer.workspace.durable import replace_text
from essay_writer.workspace.paths import workspace_root

DELETE_PREVIEW_DIRNAME = ".pending-delete"


def delete_preview_fingerprint(
    module: str,
    seq_num: int | None,
    where: str,
    local_paths: list[Path],
) -> str:
    payload = {
        "module": module,
        "seq_num": seq_num,
        "where": where,
        "local_paths": sorted(str(p.resolve()) for p in local_paths),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:32]


def delete_ledger_path(fp: str) -> Path:
    return workspace_root() / DELETE_PREVIEW_DIRNAME / f"{fp}.json"


def save_delete_preview_ledger(
    fp: str,
    module: str,
    seq_num: int | None,
    where: str,
    local_paths: list[Path],
) -> None:
    ledger = delete_ledger_path(fp)
    if ledger.parent.is_symlink() or ledger.is_symlink():
        raise OSError("Delete preview ledger cannot be a symlink.")
    ledger.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "fingerprint": fp,
        "module": module,
        "seq_num": seq_num,
        "where": where,
        "local_paths": sorted(str(p.resolve()) for p in local_paths),
        "created_at": now(),
    }
    replace_text(ledger, json.dumps(record, sort_keys=True) + "\n")


def verify_and_consume_delete_preview_ledger(
    expected_fp: str,
    supplied_fp: str | None,
    module: str,
    seq_num: int | None,
    where: str,
    local_paths: list[Path],
) -> bool:
    if supplied_fp is not None and supplied_fp.strip() != expected_fp:
        return False
    ledger = delete_ledger_path(expected_fp)
    if ledger.is_symlink() or not ledger.is_file():
        return False
    try:
        data = json.loads(ledger.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    if not isinstance(data, dict):
        return False
    expected_paths = sorted(str(p.resolve()) for p in local_paths)
    if (
        data.get("fingerprint") != expected_fp
        or data.get("module") != module
        or data.get("seq_num") != seq_num
        or data.get("where") != where
        or data.get("local_paths") != expected_paths
    ):
        return False
    try:
        ledger.unlink(missing_ok=True)
    except OSError:
        pass
    return True


def chain_has_symlink(path: Path, root: Path) -> bool:
    """True when root, any component from root to path, or path itself is a symlink or escapes root."""
    if root.is_symlink() or path.is_symlink():
        return True
    try:
        rel = path.relative_to(root)
    except ValueError:
        return True
    if ".." in rel.parts:
        return True
    current = root
    for part in rel.parts:
        current = current / part
        if current.is_symlink():
            return True
    return False


def owned_tree(path: Path, root: Path) -> Path | None:
    """Return resolved path strictly inside root with zero symlink components, or None."""
    if chain_has_symlink(path, root):
        return None
    try:
        rel = path.relative_to(root)
    except ValueError:
        return None
    if not rel.parts or not path.exists():
        return None
    resolved = path.resolve()
    base = root.resolve()
    if resolved == base or not resolved.is_relative_to(base):
        return None
    return resolved


def remove_owned_tree(path: Path, root: Path) -> None:
    """Delete a directory tree only when strictly confined inside root with zero symlinks."""
    target = owned_tree(path, root)
    if target is not None and target.is_dir():
        shutil.rmtree(target)
