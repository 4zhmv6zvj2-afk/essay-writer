"""Fail-closed filesystem snapshot hashing and preview-ledger cleanup for MCP transactions."""

from __future__ import annotations

import hashlib
import os
import re
import stat
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from essay_writer.domain.ir import content_sha256
from essay_writer.engine.compiler import CompileError, verify_ready_for_compile
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.workspace.durable import is_link
from essay_writer.workspace.paths import (
    essay_id_error,
    has_symlink_ancestor,
    kb1_module_dir,
    kb1_root,
    path_has_symlink_from,
    sequence_dir,
    sequence_number,
    sequence_numbers,
    uploads_dir,
    workspace_root,
)

_DELETE_PREVIEW_DIRNAME: Final[str] = ".pending-delete"
_PREVIEW_FP_RE: Final[re.Pattern[str]] = re.compile(r"^[0-9a-f]{32}$")

PASSTHROUGH_STAGED_KEYS: Final[tuple[str, ...]] = (
    "source_disagreements",
    "plan_evidence_warnings",
    "two_line_check",
    "claim_support_notes",
    "examiner_briefing",
)
PROMOTED_RESULT_KEYS: Final[tuple[str, ...]] = (
    "plan_approved",
    "plan_approved_sha256",
    "recommended_sheet_points",
    "writing_sheet_status",
    "imported_count",
    "stylometric_profile",
    "manuscript_revision",
    "ready",
    "student_approved",
    "draft_approved_for_compile",
    "ir_sha256",
)


def cleanup_delete_preview_ledger(fp: Any) -> bool:
    """Safely remove a workspace ``.pending-delete/<fp>.json`` ledger if confined and not symlinked."""
    if not isinstance(fp, str):
        return False
    cleaned = fp.strip().casefold()
    if not _PREVIEW_FP_RE.fullmatch(cleaned):
        return False
    ws_root = workspace_root()
    pending_dir = ws_root / _DELETE_PREVIEW_DIRNAME
    target = pending_dir / f"{cleaned}.json"
    if path_has_symlink_from(pending_dir, ws_root) or path_has_symlink_from(target, ws_root):
        return False
    if not target.is_file():
        return False
    target.unlink(missing_ok=True)
    try:
        if pending_dir.is_dir() and not any(pending_dir.iterdir()):
            pending_dir.rmdir()
    except OSError:
        pass
    return True


def _sha256_file_bytes(path: Path) -> str:
    if is_link(path):
        raise OSError(f"Refusing to hash symbolic link: {path}")
    lstat_st = path.lstat()
    if stat.S_ISLNK(lstat_st.st_mode):
        raise OSError(f"Refusing to hash symbolic link: {path}")
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_BINARY", 0)
    )
    fd = os.open(path, flags)
    try:
        fst = os.fstat(fd)
        if not os.path.samestat(lstat_st, fst):
            raise OSError(f"Refusing to hash replaced file: {path}")
        if not stat.S_ISREG(fst.st_mode):
            raise OSError(f"Refusing to hash non-regular file: {path}")
        handle = os.fdopen(fd, "rb")
        fd = -1
        digest = hashlib.sha256()
        with handle:
            while True:
                chunk = handle.read(65536)
                if not chunk:
                    break
                digest.update(chunk)
        return digest.hexdigest()
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass


def _link_target(path: Path) -> str:
    try:
        return os.readlink(path)
    except OSError:
        return "link"


def _tree_digest_entries(root: Path, base_root: Path) -> list[dict[str, Any]]:
    """Hash relative paths, sizes, sha256 digests, and symlink markers without following symlinks."""
    if not root.exists() and not is_link(root):
        return []
    if path_has_symlink_from(root, base_root) or is_link(root):
        target = _link_target(root) if is_link(root) else "ancestor"
        return [{"path": ".", "symlink": True, "target": target}]

    def _raise_walk_error(exc: OSError) -> None:
        raise exc

    entries: list[dict[str, Any]] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False, onerror=_raise_walk_error):
        dir_p = Path(dirpath)
        dirnames.sort()
        filenames.sort()
        kept_dirnames: list[str] = []
        for dname in dirnames:
            full_d = dir_p / dname
            rel_d = full_d.relative_to(root).as_posix()
            if is_link(full_d):
                entries.append({"path": rel_d, "symlink": True, "target": _link_target(full_d)})
            else:
                kept_dirnames.append(dname)
        dirnames[:] = kept_dirnames
        for fname in filenames:
            full_f = dir_p / fname
            rel_f = full_f.relative_to(root).as_posix()
            if is_link(full_f):
                entries.append({"path": rel_f, "symlink": True, "target": _link_target(full_f)})
            else:
                st = full_f.stat()
                entries.append(
                    {
                        "path": rel_f,
                        "symlink": False,
                        "size": st.st_size,
                        "sha256": _sha256_file_bytes(full_f),
                    }
                )
    entries.sort(key=lambda item: str(item["path"]))
    return entries


def _local_files_digest_entries(local_files: Sequence[str] | None) -> list[dict[str, Any]]:
    if not local_files:
        return []
    entries: list[dict[str, Any]] = []
    for raw in sorted(set(str(p) for p in local_files)):
        path = Path(raw)
        if is_link(path):
            entries.append({"path": raw, "symlink": True, "target": _link_target(path)})
        elif has_symlink_ancestor(path):
            entries.append({"path": raw, "symlink": True, "target": "ancestor"})
        elif path.is_file():
            st = path.stat()
            entries.append(
                {
                    "path": raw,
                    "exists": True,
                    "symlink": False,
                    "size": st.st_size,
                    "sha256": _sha256_file_bytes(path),
                }
            )
        else:
            entries.append({"path": raw, "exists": path.exists(), "symlink": False})
    return entries


def module_delete_snapshot_sha256(
    module: str,
    *,
    local_files: Sequence[str] | None = None,
) -> str:
    """Compute a fail-closed snapshot hash covering sequence DBs, uploads, KB1, and local files."""
    clean_module = module.strip()
    if sequence_number(clean_module) is not None or essay_id_error(clean_module) is not None:
        raise ValueError(f"Invalid module code for delete snapshot: {module!r}")
    ws_root = workspace_root()
    kb_root = kb1_root()
    seq_entries: list[dict[str, Any]] = []
    for num in sequence_numbers(clean_module):
        seq_id = f"{clean_module}-{num}"
        seq_folder = sequence_dir(clean_module, num)
        ro = SequenceStore.open_readonly(seq_id)
        if ro.exists():
            if path_has_symlink_from(ro.db_path, ws_root):
                raise OSError(f"Refusing to snapshot symlinked database for {seq_id}.")
            ms = ro.load_latest_manuscript()
            ir_sha = ms.ir_sha256 if ms is not None else ""
            wal_path = ro.db_path.with_name(f"{ro.db_path.name}-wal")
            if path_has_symlink_from(wal_path, ws_root):
                raise OSError(f"Refusing to snapshot symlinked WAL file for {seq_id}.")
            wal_sha = _sha256_file_bytes(wal_path) if wal_path.is_file() else ""
            seq_entries.append(
                {
                    "essay_id": seq_id,
                    "db_exists": True,
                    "ir_sha256": ir_sha,
                    "db_sha256": _sha256_file_bytes(ro.db_path),
                    "wal_sha256": wal_sha,
                }
            )
        else:
            seq_entries.append(
                {
                    "essay_id": seq_id,
                    "db_exists": False,
                    "entries": _tree_digest_entries(seq_folder, ws_root),
                }
            )
    return content_sha256(
        {
            "module": clean_module,
            "sequences": seq_entries,
            "uploads": _tree_digest_entries(uploads_dir(clean_module), ws_root),
            "kb1": _tree_digest_entries(kb1_module_dir(clean_module), kb_root),
            "local_files": _local_files_digest_entries(local_files),
        }
    )


def scrub_module_delete_resolution(resolution: Mapping[str, Any]) -> dict[str, Any]:
    """Strip internal preview fingerprint metadata from module-delete resolution payloads."""
    out = dict(resolution)
    action_data = out.get("action")
    if isinstance(action_data, Mapping):
        clean_action = dict(action_data)
        payload = clean_action.get("payload")
        if isinstance(payload, Mapping):
            clean_action["payload"] = {
                k: v for k, v in payload.items() if k != "internal_preview_fp"
            }
        out["action"] = clean_action
    return out


def execute_approve_draft_payload(
    store: SequenceStore,
    payload: Mapping[str, Any],
    *,
    tx_id: str | None = None,
) -> dict[str, Any]:
    """Execute a confirmed ``approve_draft`` staged payload against live review/gate state."""
    raw_target = payload.get("ir_sha256")
    expected_ir_sha = raw_target.strip() if isinstance(raw_target, str) else ""
    raw_contract_sha = payload.get("contract_sha256")
    expected_contract_sha = raw_contract_sha.strip() if isinstance(raw_contract_sha, str) else None
    raw_evidence_sha = payload.get("evidence_sha256")
    expected_evidence_sha = raw_evidence_sha.strip() if isinstance(raw_evidence_sha, str) else None
    raw_manual_sha = payload.get("manual_citations_sha256")
    expected_manual_sha = raw_manual_sha.strip() if isinstance(raw_manual_sha, str) else None

    try:
        readiness = verify_ready_for_compile(
            store,
            require_student_approval=False,
            expected_ir_sha256=expected_ir_sha,
            expected_contract_sha256=expected_contract_sha,
            expected_evidence_sha256=expected_evidence_sha,
            expected_manual_citations_sha256=expected_manual_sha,
            word_count_acknowledged=None,
        )
    except CompileError as exc:
        if tx_id and exc.code in {
            "missing-manuscript",
            "unreviewed-manuscript",
            "plan-approval-required",
            "gate-blockers",
        }:
            store.discard_pending_tx(tx_id)
        raise

    approved_sha = store.approve_draft_for_compile(readiness.manuscript.ir_sha256, actor="student")
    return {
        "ready": True,
        "student_approved": True,
        "draft_approved_for_compile": True,
        "ir_sha256": approved_sha,
        "phase": readiness.evaluation.phase_after_draft_approval().value,
    }
