"""Confirm-gated portable sequence handoff (`essay_handoff`).

Exports one essay sequence (sequence files, module brief and kb1 notes,
module uploads, and KB1 files) into a deterministic, manifest-verified zip
archive, and imports a validated archive into another workspace without
overwriting existing sequences or differing shared module files.
"""

from __future__ import annotations

import errno
import hashlib
import io
import json
import os
import re
import shutil
import stat
import tempfile
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from essay_writer import __version__
from essay_writer.install.mac_handoff import copy_deliverable_to_mac
from essay_writer.store.sequence_db import (
    SEQUENCE_DB_NAME,
    is_version_archived_readonly,
    sanitize_imported_sequence_db,
    validate_sequence_db_bytes,
)
from essay_writer.student_voice import speak
from essay_writer.workspace.confirm import (
    PREVIEW,
    SAVE,
    confirm_ready,
    consume_draft,
    guard_write_door,
    now,
    phase_refusal,
    refuse,
    save_draft,
)
from essay_writer.workspace.durable import replace_bytes
from essay_writer.workspace.fingerprint import digest, file_sha256
from essay_writer.workspace.paths import (
    BRIEF_NAMES,
    SCHEME_NAMES,
    SEQUENCE_ID,
    STAGE_POINTER_REL,
    confine,
    essay_dir,
    essay_id_error,
    is_archived,
    is_link,
    kb1_module_dir,
    module_code,
    refuse_absolute_symlink_chain,
    refuse_symlink_chain,
    relative,
    sequence_dir,
    sequence_number,
    sequence_numbers,
    sequence_write_error,
    uploads_dir,
    validate_windows_safe_relative_path,
    work_dir,
    workspace_root,
    write_last_saved,
)
from essay_writer.workspace.setup_store import SETUP_SENSITIVE_FILES as _EXCLUDED_BASENAMES
from essay_writer.workspace.state import (
    STAGE_COMMIT,
    DamagedState,
    guard_damaged_records,
    load_state,
    parse_state_bytes,
    raise_if_journal_damaged,
    state_file_refusal,
    write_staged_state,
)
from essay_writer.workspace.vnext_projects import rewrite_sequence_tree, stage_name

TOOL = "essay_handoff"
HANDOFF_FORMAT = "essay-writer-sequence-handoff"
HANDOFF_VERSION = 1
MAX_ARCHIVE_FILES = 2_000
MAX_ARCHIVE_BYTES = 512 * 1024 * 1024
MAX_MANIFEST_BYTES = 4 * 1024 * 1024
MAX_COMPRESSION_RATIO = 100
MIN_COMPRESSION_RATIO_CHECK_BYTES = 1 * 1024 * 1024

_ALLOWED_PREFIXES = frozenset({"sequence", "module", "uploads", "kb1"})

_EXCLUDED_INTERNAL_FILES = frozenset({"debug.log", "ml-events.jsonl", "incident.jsonl"})
_EMBEDDED_PATH_KEYS = frozenset({"path", "locator", "file", "note"})
_LOCAL_MACHINE_PATH_RE = re.compile(
    r"(?:^|(?<=[\s\"'(]))(?:"
    r"/(?:Users|Volumes|home|private|var|tmp|etc|opt|mnt|media|root|System|Library|Applications|workspace)/"
    r"|~/"
    r"|[A-Za-z]:[\\/]"
    r"|\\\\[A-Za-z0-9_.-]+\\"
    r"|file:///"
    r")",
    re.IGNORECASE,
)
_JSON_PATH_CHECK_ENTRIES = frozenset(
    {
        "sequence/state.json",
        "sequence/download-run.json",
        "sequence/sources.json",
        "sequence/mac-deliverables.json",
        "sequence/tracking/mac-deliverables.json",
    }
)
_SHA256_RE = re.compile(r"[0-9a-f]{64}")
_DEFAULT_FILE_SHA256 = file_sha256
_FIXED_ZIP_TIME = (2026, 1, 1, 0, 0, 0)
_CHUNK_BYTES = 65_536


def _sequence_stage(essay_id: str, module: str, seq_num: int) -> str:
    root = work_dir(essay_id)
    pointer_file = root / STAGE_POINTER_REL
    commit_file = root / STAGE_COMMIT
    if pointer_file.is_file() or commit_file.is_file():
        raise_if_journal_damaged(root)
        current: object = None
        if commit_file.is_file():
            try:
                commit_data = json.loads(commit_file.read_text(encoding="utf-8"))
                ptr = commit_data.get("pointer") if isinstance(commit_data, dict) else None
                if isinstance(ptr, dict):
                    current = ptr.get("current")
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                current = None
        elif pointer_file.is_file():
            try:
                ptr_data = json.loads(pointer_file.read_text(encoding="utf-8"))
                if isinstance(ptr_data, dict):
                    current = ptr_data.get("current")
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                current = None
        if isinstance(current, str) and current.strip():
            return current.strip()
    return stage_name(load_state(essay_id))


def _is_hidden_parts(parts: tuple[str, ...]) -> bool:
    return any(part.startswith(".") for part in parts)


def _collect_tree(
    base: Path,
    prefix: str,
    *,
    skip: Callable[[tuple[str, ...]], bool] | None = None,
) -> list[tuple[str, Path]]:
    """Walk base without following symlinks; keep regular, non-hidden files."""
    if is_link(base) or not base.is_dir():
        return []
    found: list[tuple[str, Path]] = []
    for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
        current = Path(dirpath)
        rel_dir = current.relative_to(base)
        # Prune hidden directories and symlinks/junctions in-place so os.walk skips them.
        kept_dirs: list[str] = []
        for dirname in sorted(dirnames):
            candidate = current / dirname
            if dirname.startswith(".") or is_link(candidate):
                continue
            kept_dirs.append(dirname)
        dirnames[:] = kept_dirs

        for filename in sorted(filenames):
            folded_name = filename.casefold()
            if (
                filename.startswith(".")
                or folded_name in _EXCLUDED_BASENAMES
                or folded_name in _EXCLUDED_INTERNAL_FILES
                or folded_name.endswith(".lock")
            ):
                continue
            file_path = current / filename
            if is_link(file_path):
                continue
            try:
                st = file_path.lstat()
            except OSError:
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            rel_parts = (*rel_dir.parts, filename)
            if _is_hidden_parts(rel_parts):
                continue
            if skip is not None and skip(rel_parts):
                continue
            arcname = f"{prefix}/{'/'.join(rel_parts)}"
            found.append((arcname, file_path))
    return found


def _skip_sequence_entry(rel_parts: tuple[str, ...]) -> bool:
    folded = tuple(part.casefold() for part in rel_parts)
    if folded and folded[0] == "backups":
        return True
    if len(folded) >= 2 and folded[0] == "output" and folded[-1].endswith("-handoff.zip"):
        return True
    if folded and folded[-1].startswith(f"{SEQUENCE_DB_NAME}-"):
        return True
    return folded in {("mac-deliverables.json",), ("tracking", "mac-deliverables.json")}


_MODULE_EXPORT_FILES = frozenset(
    {
        *(name.casefold() for name in BRIEF_NAMES),
        *(name.casefold() for name in SCHEME_NAMES),
        "brief-meta.json",
    }
)


def _import_draft_root(module: str) -> Path:
    """Private draft root for handoff drafts; never creates a stray module directory."""
    return workspace_root() / "Essay-writer" / ".handoff-drafts" / module


def _clear_import_drafts(module: str) -> None:
    root = _import_draft_root(module)
    for directory in (root / ".drafts" / TOOL, root / ".drafts", root, root.parent):
        try:
            if directory.is_dir() and not is_link(directory):
                directory.rmdir()
        except OSError:
            break


def _collect_export_files(essay_id: str) -> list[tuple[str, Path]]:
    seq_root = work_dir(essay_id)
    mod_root = essay_dir(essay_id)
    files: list[tuple[str, Path]] = []
    files.extend(_collect_tree(seq_root, "sequence", skip=_skip_sequence_entry))

    if mod_root.is_dir() and not is_link(mod_root):
        for child in sorted(mod_root.iterdir(), key=lambda item: item.name):
            if child.name.startswith(".") or child.name in _EXCLUDED_BASENAMES or is_link(child):
                continue
            if child.name.casefold() in _MODULE_EXPORT_FILES:
                try:
                    st = child.lstat()
                except OSError:
                    continue
                if stat.S_ISREG(st.st_mode):
                    files.append((f"module/{child.name}", child))
        mod_tracking = mod_root / "tracking"
        mod_databases = mod_tracking / "databases.json"
        if mod_tracking.is_dir() and not is_link(mod_tracking) and not is_link(mod_databases):
            db_st: os.stat_result | None = None
            try:
                db_st = mod_databases.lstat()
            except OSError:
                db_st = None
            if db_st is not None and stat.S_ISREG(db_st.st_mode):
                files.append(("module/tracking/databases.json", mod_databases))
        files.extend(_collect_tree(mod_root / "kb1", "module/kb1"))

    files.extend(_collect_tree(uploads_dir(essay_id), "uploads"))
    files.extend(_collect_tree(kb1_module_dir(essay_id), "kb1"))
    files.sort(key=lambda item: item[0])
    return files


def _build_zip_bytes(manifest: dict[str, Any], payload_files: list[tuple[str, bytes]]) -> bytes:
    buffer = io.BytesIO()
    manifest_bytes = (json.dumps(manifest, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        man_info = zipfile.ZipInfo("manifest.json", date_time=_FIXED_ZIP_TIME)
        man_info.compress_type = zipfile.ZIP_DEFLATED
        man_info.external_attr = 0o100644 << 16
        archive.writestr(man_info, manifest_bytes)
        for arcname, data in payload_files:
            info = zipfile.ZipInfo(arcname, date_time=_FIXED_ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            archive.writestr(info, data)
    return buffer.getvalue()


def _read_export_file(
    path: Path, remaining_budget: int
) -> tuple[bytes | None, str | None, str | None]:
    """Open with O_NOFOLLOW (and lstat/samestat check on Windows), verify regular file and size."""
    if is_link(path):
        return None, None, "read-error"
    try:
        lstat_st = path.lstat()
    except OSError:
        return None, None, "read-error"
    if not stat.S_ISREG(lstat_st.st_mode):
        return None, None, "read-error"
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return None, None, "read-error"
    try:
        st = os.fstat(fd)
    except OSError:
        os.close(fd)
        return None, None, "read-error"
    if not os.path.samestat(lstat_st, st) or not stat.S_ISREG(st.st_mode):
        os.close(fd)
        return None, None, "read-error"
    if st.st_size < 0 or st.st_size > remaining_budget:
        os.close(fd)
        return None, None, "too-large"
    hasher = hashlib.sha256()
    chunks: list[bytes] = []
    read_total = 0
    try:
        with os.fdopen(fd, "rb") as handle:
            while True:
                chunk = handle.read(_CHUNK_BYTES)
                if not chunk:
                    break
                read_total += len(chunk)
                if read_total > remaining_budget:
                    return None, None, "too-large"
                hasher.update(chunk)
                chunks.append(chunk)
    except OSError:
        return None, None, "read-error"
    return b"".join(chunks), hasher.hexdigest(), None


def _refuse_symlink_paths(*paths: Path) -> dict[str, Any] | None:
    for path in paths:
        try:
            refuse_absolute_symlink_chain(path)
        except OSError:
            return refuse(
                "handoff",
                "Cannot export or import using a symbolic link folder.",
                next="Move the essay into a regular folder without symbolic links, then try again.",
            )
    return None


def _read_export_payloads(
    collected: list[tuple[str, Path]],
    module: str,
) -> tuple[list[tuple[str, bytes]], list[dict[str, Any]], int, dict[str, Any] | None]:
    payload_files: list[tuple[str, bytes]] = []
    manifest_files: list[dict[str, Any]] = []
    total_bytes = 0
    for arcname, path in collected:
        data, file_hash, err_kind = _read_export_file(path, MAX_ARCHIVE_BYTES - total_bytes)
        if err_kind == "too-large":
            return (
                [],
                [],
                0,
                refuse(
                    "handoff",
                    "This sequence is too large to export into one handoff archive.",
                    next="Remove large unneeded files from the essay folder before exporting.",
                ),
            )
        if err_kind is not None or data is None or file_hash is None:
            return (
                [],
                [],
                0,
                refuse(
                    "handoff",
                    f"Could not read {path.name} for export.",
                    next="Check that the essay files can be read, then try exporting again.",
                ),
            )
        embedded_err = _validate_embedded_json_paths(arcname, data, module, check_strict_keys=False)
        if embedded_err is not None:
            return (
                [],
                [],
                0,
                refuse(
                    "handoff",
                    embedded_err,
                    next="Remove local machine file paths from the essay JSON records, then export again.",
                ),
            )
        total_bytes += len(data)
        payload_files.append((arcname, data))
        manifest_files.append({"arcname": arcname, "sha256": file_hash, "bytes": len(data)})
    return payload_files, manifest_files, total_bytes, None


def _fresh_export_refusal(reason: str) -> dict[str, Any]:
    return refuse(
        "handoff",
        reason,
        next="Export a fresh handoff zip from the source app and try again.",
    )


def _validate_export_preconditions(
    essay_id: str,
    seq_root: Path,
    target_zip: Path,
    draft_root: Path,
) -> tuple[list[tuple[str, Path]], dict[str, Any] | None]:
    sym_err = _refuse_symlink_paths(
        essay_dir(essay_id),
        essay_dir(essay_id) / "versions",
        seq_root,
        seq_root / "output",
        target_zip,
        uploads_dir(essay_id),
        kb1_module_dir(essay_id),
        draft_root,
    )
    if sym_err is not None:
        return [], sym_err
    if is_version_archived_readonly(essay_id):
        return [], refuse(
            "handoff",
            f"{essay_id} is archived and read-only.",
            next="Create a new version from this essay if you want to continue and export it.",
        )
    collected = _collect_export_files(essay_id)
    for arcname, _path in collected:
        arc_err = _validate_arcname(arcname, is_dir=False)
        if arc_err is not None:
            return [], refuse(
                "handoff",
                f"Cannot export {arcname!r}: {arc_err}",
                next="Rename that file or folder to remove leading/trailing spaces or invalid characters, then export again.",
            )
    if len(collected) > MAX_ARCHIVE_FILES:
        return [], refuse(
            "handoff",
            f"This sequence has too many files to export ({len(collected)} > {MAX_ARCHIVE_FILES}).",
            next="Remove extra files from the essay folder before exporting.",
        )
    return collected, None


def _export_sequence(
    step: str | None,
    essay_id: str | None,
) -> dict[str, Any]:
    phase = phase_refusal(step)
    if phase is not None:
        return phase
    error = sequence_write_error(essay_id)
    if error:
        return refuse("essay-id", error, next="Name a saved essay sequence id to export.")
    if not isinstance(essay_id, str):
        return refuse(
            "essay-id",
            "Name the essay sequence id to export.",
            next="Name a saved essay sequence id to export.",
        )
    seq_root = work_dir(essay_id)
    blocked = guard_write_door(seq_root)
    if blocked is not None:
        return blocked
    module = module_code(essay_id)
    seq_num = sequence_number(essay_id)
    if seq_num is None:
        return refuse(
            "essay-id",
            "Name the essay sequence id to export.",
            next="Name a saved essay sequence id to export.",
        )

    filename = f"{essay_id}-handoff.zip"
    target_zip = seq_root / "output" / filename
    draft_root = _import_draft_root(module)
    collected, pre_err = _validate_export_preconditions(
        essay_id,
        seq_root,
        target_zip,
        draft_root,
    )
    if pre_err is not None:
        return pre_err

    load_state(essay_id)

    payload_files, manifest_files, total_bytes, read_err = _read_export_payloads(collected, module)
    if read_err is not None:
        return read_err

    stage = _sequence_stage(essay_id, module, seq_num)
    draft_key = f"handoff-export-{essay_id}"
    payload = {"action": "export", "essay_id": essay_id}
    fingerprint = {
        "essay_id": essay_id,
        "files": [[item["arcname"], item["sha256"]] for item in manifest_files],
    }

    if step == PREVIEW:
        draft_digest = save_draft(draft_key, TOOL, payload, fingerprint, root=draft_root)
        return speak(
            {
                "ok": True,
                "action": "export",
                "step": PREVIEW,
                "wrote": False,
                "stored": False,
                "essay_id": essay_id,
                "module": module,
                "stage": stage,
                "file_count": len(manifest_files),
                "total_bytes": total_bytes,
                "filename": filename,
                "digest": draft_digest,
                "next": (
                    f"Ready to export {essay_id} ({len(manifest_files)} files) into {filename}. "
                    "Confirm to create this handoff archive."
                ),
            }
        )

    ready = confirm_ready(draft_key, TOOL, payload, fingerprint, root=draft_root)
    if ready.get("ok") is False:
        return ready

    sym_err_save = _refuse_symlink_paths(seq_root, seq_root / "output", target_zip)
    if sym_err_save is not None:
        return sym_err_save

    manifest = {
        "format": HANDOFF_FORMAT,
        "format_version": HANDOFF_VERSION,
        "essay_id": essay_id,
        "module": module,
        "sequence": seq_num,
        "exported_at": now(),
        "package_version": __version__,
        "stage": stage,
        "files": manifest_files,
    }
    zip_bytes = _build_zip_bytes(manifest, payload_files)
    target_zip.parent.mkdir(parents=True, exist_ok=True)
    replace_bytes(target_zip, zip_bytes)
    zip_sha256 = hashlib.sha256(zip_bytes).hexdigest()
    mac_copy = copy_deliverable_to_mac(target_zip)
    consume_draft(draft_key, TOOL, payload, root=draft_root, unlink=True)
    _clear_import_drafts(module)
    next_line = f"Saved {filename} for {essay_id}. You can import it in the other app to continue."
    if mac_copy.get("copied") is True:
        next_line = (
            f"Saved {filename} and copied it to your Documents folder for {essay_id}. "
            "You can import that zip in the other app to continue."
        )
    return speak(
        {
            "ok": True,
            "action": "export",
            "step": SAVE,
            "wrote": True,
            "stored": True,
            "essay_id": essay_id,
            "module": module,
            "stage": stage,
            "filename": filename,
            "path": relative(target_zip),
            "sha256": zip_sha256,
            "file_count": len(manifest_files),
            "mac_copy": mac_copy,
            "digest": str(ready["digest"]),
            "next": next_line,
        }
    )


def _validate_arcname(raw_name: str, *, is_dir: bool) -> str | None:
    if (
        not raw_name
        or "\x00" in raw_name
        or "\\" in raw_name
        or "\n" in raw_name
        or "\r" in raw_name
    ):
        return "The handoff archive contains an invalid path."
    if raw_name != raw_name.strip():
        return "The handoff archive contains an invalid path with leading or trailing whitespace."
    if raw_name.startswith("/") or raw_name.startswith("~") or re.match(r"^[A-Za-z]:", raw_name):
        return "The handoff archive contains an absolute path."
    trimmed = raw_name[:-1] if is_dir and raw_name.endswith("/") else raw_name
    parts = trimmed.split("/")
    if not parts or any(
        part != part.strip() or part in ("", ".", "..") or part.startswith(".") for part in parts
    ):
        return "The handoff archive contains a hidden or parent-directory path."
    try:
        validate_windows_safe_relative_path(trimmed)
    except ValueError as exc:
        return f"The handoff archive contains a Windows-unsafe path ({exc})."
    leaf_folded = parts[-1].casefold()
    if leaf_folded in _EXCLUDED_BASENAMES:
        return "The handoff archive contains disallowed setup files."
    if (
        leaf_folded.startswith(f"{SEQUENCE_DB_NAME}-")
        or leaf_folded == ".sequence.db.lock"
        or leaf_folded.endswith(".lock")
    ):
        return "The handoff archive contains disallowed temporary database files."
    if raw_name == "manifest.json" and not is_dir:
        return None
    if len(parts) < 2 and not is_dir:
        return "The handoff archive contains an unrecognised top-level file."
    if parts[0] not in _ALLOWED_PREFIXES:
        return "The handoff archive contains a folder outside the sequence bundle."
    if parts[0] == "module":
        if is_dir:
            if len(parts) == 1:
                return None
            sub = parts[1].casefold()
            if (len(parts) == 2 and sub == "tracking") or sub == "kb1":
                return None
            return "The handoff archive tries to write a reserved module path."
        sub = parts[1].casefold()
        if len(parts) == 2 and sub in _MODULE_EXPORT_FILES:
            return None
        if len(parts) == 3 and sub == "tracking" and parts[2].casefold() == "databases.json":
            return None
        if len(parts) >= 3 and sub == "kb1":
            return None
        return "The handoff archive tries to write a reserved module path."
    return None


def _embedded_path_error(raw: str, module: str) -> str | None:
    text = raw.strip()
    if not text:
        return None
    if text.casefold().startswith(("http://", "https://")):
        return None
    if "\x00" in text or "\\" in text:
        return "The handoff archive contains an invalid embedded file path."
    if text.startswith("/") or text.startswith("~") or re.match(r"^[A-Za-z]:", text):
        return "The handoff archive contains an absolute embedded file path."
    parts = [part for part in text.split("/") if part not in ("", ".")]
    if not parts or any(part == ".." or part.startswith(".") for part in parts):
        return "The handoff archive contains a hidden or parent-directory embedded path."
    if parts[-1].casefold() in _EXCLUDED_BASENAMES:
        return "The handoff archive references disallowed setup files."
    if len(parts) < 3:
        return "The handoff archive references a path outside the sequence bundle."
    root = parts[0]
    if root not in {"uploads", "Essay-writer", "kb1", "KB1"}:
        return "The handoff archive references a path outside the sequence bundle."
    if parts[1] != module:
        return "The handoff archive references another module's path."
    return None


def _has_embedded_local_path(value: str) -> bool:
    text = value.strip()
    if not text or text.casefold().startswith(("http://", "https://")):
        return False
    return _LOCAL_MACHINE_PATH_RE.search(text) is not None


def _validate_embedded_json_paths(
    arcname: str,
    data: bytes,
    module: str,
    *,
    check_strict_keys: bool = True,
) -> str | None:
    folded = arcname.casefold()
    if folded in {"sequence/mac-deliverables.json", "sequence/tracking/mac-deliverables.json"}:
        return "The handoff archive contains machine-specific deliverable paths."
    if not folded.endswith(".json"):
        return None
    strict_entry = check_strict_keys and folded in _JSON_PATH_CHECK_ENTRIES
    if folded == "sequence/state.json":
        parsed: Any = parse_state_bytes(data, module)
    else:
        try:
            parsed = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            if strict_entry:
                return f"The handoff archive contains an unreadable JSON file ({arcname})."
            return None

    def walk(value: object) -> str | None:
        if isinstance(value, str):
            if _has_embedded_local_path(value):
                return "The handoff archive contains an embedded local machine path."
            return None
        if isinstance(value, dict):
            for key, item in value.items():
                if isinstance(key, str) and _has_embedded_local_path(key):
                    return "The handoff archive contains an embedded local machine path."
                if (
                    strict_entry
                    and isinstance(key, str)
                    and key in _EMBEDDED_PATH_KEYS
                    and isinstance(item, str)
                ):
                    err = _embedded_path_error(item, module)
                    if err is not None:
                        return err
                err = walk(item)
                if err is not None:
                    return err
        elif isinstance(value, list):
            for item in value:
                err = walk(item)
                if err is not None:
                    return err
        return None

    return walk(parsed)


def _is_zip_symlink(info: zipfile.ZipInfo) -> bool:
    return ((info.external_attr >> 16) & 0o170000) == 0o120000


def _compression_ratio_error(
    uncompressed_size: int,
    compress_size: int,
    archive_len: int,
) -> str | None:
    if compress_size > archive_len:
        return "The handoff archive contains an invalid compression header."
    if uncompressed_size > MIN_COMPRESSION_RATIO_CHECK_BYTES and (
        compress_size <= 0 or uncompressed_size > compress_size * MAX_COMPRESSION_RATIO
    ):
        return "The handoff archive has an unsafe compression ratio."
    return None


def _read_bounded_member(
    archive: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    remaining_budget: int,
    archive_len: int,
) -> tuple[bytes | None, str | None]:
    if info.file_size < 0 or info.file_size > remaining_budget:
        return None, "The handoff archive exceeds the maximum allowed size."
    ratio_err = _compression_ratio_error(info.file_size, info.compress_size, archive_len)
    if ratio_err is not None:
        return None, ratio_err
    chunks: list[bytes] = []
    read_total = 0
    with archive.open(info, "r") as handle:
        while True:
            chunk = handle.read(_CHUNK_BYTES)
            if not chunk:
                break
            read_total += len(chunk)
            if read_total > remaining_budget:
                return None, "The handoff archive exceeds the maximum allowed size."
            chunk_ratio_err = _compression_ratio_error(read_total, info.compress_size, archive_len)
            if chunk_ratio_err is not None:
                return None, chunk_ratio_err
            chunks.append(chunk)
    if read_total != info.file_size:
        return None, "The handoff archive entry size does not match its header."
    return b"".join(chunks), None


def _inspect_archive(archive_path: object) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    if not isinstance(archive_path, str) or not archive_path.strip():
        return None, refuse(
            "handoff",
            "Provide the path to the handoff zip file to import.",
            next="Send the path to a handoff .zip file to import.",
        )
    raw_path = Path(archive_path.strip()).expanduser()
    if raw_path.suffix.casefold() != ".zip":
        return None, refuse(
            "handoff",
            "Only a .zip handoff file can be imported.",
            next="Choose a .zip handoff archive file.",
        )
    if is_link(raw_path):
        return None, refuse(
            "handoff",
            "That handoff path is a link, not a regular zip file.",
            next="Choose the regular .zip handoff archive file itself.",
        )
    try:
        lstat_st = raw_path.lstat()
    except FileNotFoundError:
        return None, refuse(
            "handoff",
            "I could not find that handoff zip file.",
            next="Check the zip file path and try importing again.",
        )
    except OSError:
        return None, refuse(
            "handoff",
            "I could not read that handoff zip file.",
            next="Check permissions on the zip file and try importing again.",
        )
    if stat.S_ISLNK(lstat_st.st_mode):
        return None, refuse(
            "handoff",
            "That handoff path is a link, not a regular zip file.",
            next="Choose the regular .zip handoff archive file itself.",
        )
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(raw_path, flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            return None, refuse(
                "handoff",
                "That handoff path is a link, not a regular zip file.",
                next="Choose the regular .zip handoff archive file itself.",
            )
        if exc.errno in {errno.ENOENT, errno.ENOTDIR}:
            return None, refuse(
                "handoff",
                "I could not find that handoff zip file.",
                next="Check the zip file path and try importing again.",
            )
        if exc.errno == errno.EISDIR:
            return None, refuse(
                "handoff",
                "That handoff path is a folder, not a zip file.",
                next="Choose a .zip handoff archive file, not a folder.",
            )
        return None, refuse(
            "handoff",
            "I could not read that handoff zip file.",
            next="Check permissions on the zip file and try importing again.",
        )

    try:
        st = os.fstat(fd)
    except OSError:
        os.close(fd)
        return None, refuse(
            "handoff",
            "I could not read that handoff zip file.",
            next="Check permissions on the zip file and try importing again.",
        )
    if not os.path.samestat(lstat_st, st):
        os.close(fd)
        return None, refuse(
            "handoff",
            "That handoff path is a link, not a regular zip file.",
            next="Choose the regular .zip handoff archive file itself.",
        )
    if stat.S_ISDIR(st.st_mode):
        os.close(fd)
        return None, refuse(
            "handoff",
            "That handoff path is a folder, not a zip file.",
            next="Choose a .zip handoff archive file, not a folder.",
        )
    if not stat.S_ISREG(st.st_mode):
        os.close(fd)
        return None, refuse(
            "handoff",
            "That handoff path is not a regular zip file.",
            next="Choose a regular .zip handoff archive file.",
        )
    if st.st_size < 0 or st.st_size > MAX_ARCHIVE_BYTES:
        os.close(fd)
        return None, refuse(
            "handoff",
            "The handoff archive exceeds the maximum allowed size.",
            next="Use a smaller handoff archive.",
        )

    entries: dict[str, tuple[bytes, str, int]] = {}
    manifest_bytes: bytes | None = None
    seen_names: set[str] = set()
    declared_total = 0
    actual_total = 0
    archive_len = st.st_size

    with os.fdopen(fd, "rb") as archive_handle:
        try:
            if file_sha256 is not _DEFAULT_FILE_SHA256:
                archive_sha256 = file_sha256(raw_path)
            else:
                hasher = hashlib.sha256()
                hashed_bytes = 0
                while True:
                    chunk = archive_handle.read(_CHUNK_BYTES)
                    if not chunk:
                        break
                    hashed_bytes += len(chunk)
                    if hashed_bytes > MAX_ARCHIVE_BYTES:
                        return None, refuse(
                            "handoff",
                            "The handoff archive exceeds the maximum allowed size.",
                            next="Use a smaller handoff archive.",
                        )
                    hasher.update(chunk)
                archive_sha256 = hasher.hexdigest()
                archive_handle.seek(0)
        except OSError:
            return None, refuse(
                "handoff",
                "I could not read that handoff zip file.",
                next="Check permissions on the zip file and try importing again.",
            )

        try:
            with zipfile.ZipFile(archive_handle, "r") as archive:
                infos = archive.infolist()
                if len(infos) > MAX_ARCHIVE_FILES + 1:
                    return None, refuse(
                        "handoff",
                        f"The handoff archive has more than {MAX_ARCHIVE_FILES} entries.",
                        next="Use a smaller handoff archive with fewer files.",
                    )
                for info in infos:
                    folded = info.filename.casefold()
                    if folded in seen_names:
                        return None, _fresh_export_refusal(
                            "The handoff archive contains duplicate entries."
                        )
                    seen_names.add(folded)
                    if _is_zip_symlink(info):
                        return None, _fresh_export_refusal(
                            "The handoff archive contains a symbolic link."
                        )
                    is_dir = info.is_dir()
                    path_error = _validate_arcname(info.filename, is_dir=is_dir)
                    if path_error is not None:
                        return None, _fresh_export_refusal(path_error)
                    if is_dir:
                        continue
                    if info.filename == "manifest.json":
                        if info.file_size > MAX_MANIFEST_BYTES:
                            return None, _fresh_export_refusal(
                                "The handoff archive manifest exceeds the maximum allowed size."
                            )
                        declared_total += info.file_size
                        if declared_total > MAX_ARCHIVE_BYTES:
                            return None, refuse(
                                "handoff",
                                "The handoff archive exceeds the maximum allowed size.",
                                next="Use a smaller handoff archive.",
                            )
                        data, size_err = _read_bounded_member(
                            archive,
                            info,
                            min(MAX_MANIFEST_BYTES, MAX_ARCHIVE_BYTES - actual_total),
                            archive_len,
                        )
                        if size_err is not None or data is None:
                            return None, _fresh_export_refusal(size_err or "Invalid manifest.")
                        actual_total += len(data)
                        manifest_bytes = data
                        continue
                    if len(entries) >= MAX_ARCHIVE_FILES:
                        return None, refuse(
                            "handoff",
                            f"The handoff archive has more than {MAX_ARCHIVE_FILES} files.",
                            next="Use a smaller handoff archive with fewer files.",
                        )
                    declared_total += info.file_size
                    if declared_total > MAX_ARCHIVE_BYTES:
                        return None, refuse(
                            "handoff",
                            "The handoff archive exceeds the maximum allowed size.",
                            next="Use a smaller handoff archive.",
                        )
                    data, size_err = _read_bounded_member(
                        archive, info, MAX_ARCHIVE_BYTES - actual_total, archive_len
                    )
                    if size_err is not None or data is None:
                        return None, _fresh_export_refusal(size_err or "Corrupt archive entry.")
                    actual_total += len(data)
                    if (
                        actual_total > MIN_COMPRESSION_RATIO_CHECK_BYTES
                        and actual_total > max(archive_len, 1) * MAX_COMPRESSION_RATIO
                    ):
                        return None, _fresh_export_refusal(
                            "The handoff archive has an unsafe compression ratio."
                        )
                    entries[info.filename] = (data, hashlib.sha256(data).hexdigest(), len(data))
        except (OSError, zipfile.BadZipFile, RuntimeError):
            return None, refuse(
                "handoff",
                "That file is not a valid handoff zip archive.",
                next="Choose a valid .zip handoff archive from a sequence export and try again.",
            )

    if manifest_bytes is None:
        return None, _fresh_export_refusal("The handoff archive is missing manifest.json.")
    try:
        manifest = json.loads(manifest_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None, _fresh_export_refusal("The handoff archive manifest could not be read.")
    if not isinstance(manifest, dict):
        return None, _fresh_export_refusal("The handoff archive manifest is invalid.")
    if manifest.get("format") != HANDOFF_FORMAT:
        return None, refuse(
            "handoff",
            "That zip is not a valid sequence handoff archive.",
            next="Choose a handoff zip created by a sequence export and try again.",
        )
    if (
        type(manifest.get("format_version")) is not int
        or manifest.get("format_version") != HANDOFF_VERSION
    ):
        return None, refuse(
            "handoff",
            "This handoff archive version is not supported.",
            next="Export the sequence again using the same app version.",
        )

    module = manifest.get("module")
    if not isinstance(module, str) or essay_id_error(module) is not None:
        return None, _fresh_export_refusal("The handoff archive has an invalid module id.")
    source_essay_id = manifest.get("essay_id")
    if (
        not isinstance(source_essay_id, str)
        or SEQUENCE_ID.fullmatch(source_essay_id) is None
        or module_code(source_essay_id) != module
    ):
        return None, _fresh_export_refusal("The handoff archive has an invalid sequence id.")
    seq_num = manifest.get("sequence")
    if (
        isinstance(seq_num, bool)
        or not isinstance(seq_num, int)
        or seq_num < 1
        or sequence_number(source_essay_id) != seq_num
    ):
        return None, _fresh_export_refusal("The handoff archive sequence number does not match.")

    manifest_err = _validate_manifest_files(manifest, entries)
    if manifest_err is not None:
        return None, manifest_err

    entry_err = _validate_archive_entries(entries, module)
    if entry_err is not None:
        return None, entry_err

    raw_stage = manifest.get("stage")
    stage = raw_stage.strip() if isinstance(raw_stage, str) and raw_stage.strip() else "open"
    return (
        {
            "raw_path": raw_path,
            "archive_sha256": archive_sha256,
            "manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
            "module": module,
            "source_essay_id": source_essay_id,
            "seq_num": seq_num,
            "stage": stage,
            "entries": entries,
        },
        None,
    )


def _validate_manifest_files(
    manifest: dict[str, Any],
    entries: dict[str, tuple[bytes, str, int]],
) -> dict[str, Any] | None:
    raw_files = manifest.get("files")
    if not isinstance(raw_files, list) or len(raw_files) != len(entries):
        return _fresh_export_refusal(
            "The handoff archive contents do not match its manifest file list."
        )
    expected_names: set[str] = set()
    for item in raw_files:
        if not isinstance(item, dict):
            return _fresh_export_refusal("The handoff manifest lists an invalid file entry.")
        arcname = item.get("arcname")
        expected_sha = item.get("sha256")
        expected_bytes = item.get("bytes")
        if (
            not isinstance(arcname, str)
            or arcname == "manifest.json"
            or _validate_arcname(arcname, is_dir=False) is not None
            or arcname in expected_names
        ):
            return _fresh_export_refusal("The handoff manifest contains an invalid file path.")
        if not isinstance(expected_sha, str) or _SHA256_RE.fullmatch(expected_sha) is None:
            return _fresh_export_refusal("The handoff manifest contains an invalid checksum.")
        if (
            isinstance(expected_bytes, bool)
            or not isinstance(expected_bytes, int)
            or expected_bytes < 0
        ):
            return _fresh_export_refusal("The handoff manifest contains an invalid file size.")
        expected_names.add(arcname)
        actual = entries.get(arcname)
        if actual is None:
            return _fresh_export_refusal(
                "The handoff archive is missing a file listed in its manifest."
            )
        _data, actual_sha, actual_len = actual
        if actual_sha != expected_sha or actual_len != expected_bytes:
            return _fresh_export_refusal(
                "The handoff archive failed integrity verification (checksum mismatch)."
            )
    if expected_names != set(entries):
        return _fresh_export_refusal(
            "The handoff archive contents do not match its manifest file list."
        )
    return None


def _validate_archive_entries(
    entries: dict[str, tuple[bytes, str, int]],
    module: str,
) -> dict[str, Any] | None:
    file_folded: set[str] = set()
    dir_prefixes: set[str] = set()
    for arcname in entries:
        parts = arcname.casefold().split("/")
        file_folded.add("/".join(parts))
        for idx in range(1, len(parts)):
            dir_prefixes.add("/".join(parts[:idx]))
    if file_folded & dir_prefixes:
        return refuse(
            "handoff",
            "The handoff archive contains conflicting file and folder paths.",
            next="Export a fresh handoff zip from the source app and try again.",
        )

    for arcname, (data, _sha, _size) in entries.items():
        if arcname.casefold() == f"sequence/{SEQUENCE_DB_NAME}":
            try:
                validate_sequence_db_bytes(data, allow_droppable=True)
            except ValueError:
                return refuse(
                    "handoff",
                    "The handoff archive contains a damaged essay database.",
                    next="Export a fresh handoff zip from the source app and try again.",
                )
        try:
            embedded_error = _validate_embedded_json_paths(arcname, data, module)
        except DamagedState:
            return state_file_refusal()
        if embedded_error is not None:
            return refuse(
                "handoff",
                embedded_error,
                next="Export a fresh handoff zip from the source app and try again.",
            )
    return None


def _sanitize_imported_state(
    staging: Path, target_essay_id: str, target_num: int, *, remapped: bool
) -> None:
    """Strip any imported EQR verdicts/approvals/triggers and remap essay identifiers when required."""
    for child in sorted(staging.iterdir()):
        if child.is_file() and not child.is_symlink() and child.name.casefold() == SEQUENCE_DB_NAME:
            sanitize_imported_sequence_db(child, target_essay_id, remapped=remapped)
    state_path = staging / "state.json"
    if not state_path.is_file():
        return
    state = load_state(target_essay_id, path=state_path)
    changed = False
    if "eqr" in state:
        state.pop("eqr", None)
        changed = True
    if remapped:
        state["essay_id"] = target_essay_id
        if "sequence" in state:
            state["sequence"] = target_num
        if "sequence_id" in state:
            state["sequence_id"] = target_essay_id
        changed = True
    if changed:
        write_staged_state(staging, state)


def _resolve_shared_import_targets(
    shared_entries: list[tuple[Path, str, bytes]],
) -> tuple[list[tuple[Path, Path, bytes]], dict[str, Any] | None]:
    resolved_shared: list[tuple[Path, Path, bytes]] = []
    for target_root, rel, data in shared_entries:
        if rel != rel.strip() or any(part != part.strip() for part in rel.split("/")):
            return (
                [],
                refuse(
                    "handoff",
                    "Invalid shared file path during import.",
                    next="Export a fresh handoff zip from the source app and try again.",
                ),
            )
        raw_dest = target_root.joinpath(*rel.split("/"))
        try:
            refuse_absolute_symlink_chain(target_root)
            refuse_symlink_chain(raw_dest, target_root)
            dest = confine(target_root, rel)
        except (OSError, ValueError):
            return (
                [],
                refuse(
                    "handoff",
                    "Invalid shared file path during import.",
                    next="Export a fresh handoff zip from the source app and try again.",
                ),
            )
        cur = target_root
        for part in rel.split("/")[:-1]:
            cur = cur / part
            if cur.exists() and not cur.is_dir():
                return (
                    [],
                    refuse(
                        "handoff",
                        "Cannot write shared import files because a conflicting file exists.",
                        next="Remove or rename the conflicting file, then try importing again.",
                    ),
                )
        resolved_shared.append((target_root, dest, data))
    return resolved_shared, None


def _write_shared_import_files(
    resolved_shared: list[tuple[Path, Path, bytes]],
    final_seq_dir: Path,
    imported_files: list[str],
    kept_existing: list[str],
) -> dict[str, Any] | None:
    written_shared: list[Path] = []
    try:
        for target_root, dest, data in resolved_shared:
            refuse_symlink_chain(dest, target_root)
            if dest.is_symlink() or dest.exists():
                if not dest.is_symlink() and dest.is_file():
                    try:
                        if dest.read_bytes() == data:
                            continue
                    except OSError:
                        pass
                kept_existing.append(relative(dest))
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            replace_bytes(dest, data)
            written_shared.append(dest)
            imported_files.append(relative(dest))
    except OSError:
        for written in reversed(written_shared):
            written.unlink(missing_ok=True)
        shutil.rmtree(final_seq_dir, ignore_errors=True)
        return refuse(
            "handoff",
            "Could not write the imported sequence.",
            next="Check folder permissions and try importing again.",
        )
    return None


def _import_sequence(
    step: str | None,
    archive_path: str | None,
) -> dict[str, Any]:
    phase = phase_refusal(step)
    if phase is not None:
        return phase

    parsed, failure = _inspect_archive(archive_path)
    if failure is not None or parsed is None:
        return failure or refuse(
            "handoff",
            "The handoff archive could not be verified.",
            next="Choose a valid handoff .zip archive and try importing again.",
        )

    module: str = parsed["module"]
    source_essay_id: str = parsed["source_essay_id"]
    seq_num: int = parsed["seq_num"]
    stage: str = parsed["stage"]
    entries: dict[str, tuple[bytes, str, int]] = parsed["entries"]
    archive_sha256: str = parsed["archive_sha256"]
    manifest_sha256: str = parsed["manifest_sha256"]
    raw_path: Path = parsed["raw_path"]

    mod_dir = essay_dir(module)
    up_dir = uploads_dir(module)
    kb_dir = kb1_module_dir(module)
    draft_root = _import_draft_root(module)
    blocked = guard_write_door(mod_dir, up_dir, kb_dir)
    if blocked is not None:
        return blocked

    sym_err = _refuse_symlink_paths(mod_dir, mod_dir / "versions", up_dir, kb_dir, draft_root)
    if sym_err is not None:
        return sym_err

    if is_archived(module, folder=mod_dir):
        return refuse(
            "handoff",
            f"{module} is archived. Unarchive it before importing.",
            next=f"Unarchive {module}, then try importing again.",
        )

    existing = sequence_numbers(module)
    if seq_num not in existing:
        target_num = seq_num
        remapped = False
    else:
        target_num = max(existing) + 1
        remapped = True
    target_essay_id = f"{module}-{target_num}"

    draft_key = f"handoff-import-{module}"
    payload = {
        "action": "import",
        "archive_path": str(raw_path.resolve()),
        "module": module,
    }
    fingerprint = {
        "archive_sha256": archive_sha256,
        "target_essay_id": target_essay_id,
        "manifest_sha256": manifest_sha256,
    }

    if step == PREVIEW:
        draft_digest = save_draft(draft_key, TOOL, payload, fingerprint, root=draft_root)
        if remapped:
            next_line = (
                f"Ready to import {source_essay_id} as {target_essay_id} "
                f"({len(entries)} files, keeping your existing sequence intact). "
                "Confirm to import."
            )
        else:
            next_line = (
                f"Ready to import {source_essay_id} ({len(entries)} files) as {target_essay_id}. "
                "Confirm to import."
            )
        return speak(
            {
                "ok": True,
                "action": "import",
                "step": PREVIEW,
                "wrote": False,
                "stored": False,
                "source_essay_id": source_essay_id,
                "target_essay_id": target_essay_id,
                "remapped": remapped,
                "module": module,
                "stage": stage,
                "file_count": len(entries),
                "archive_sha256": archive_sha256,
                "digest": draft_digest,
                "next": next_line,
            }
        )

    ready = confirm_ready(draft_key, TOOL, payload, fingerprint, root=draft_root)
    if ready.get("ok") is False:
        return ready

    sequence_entries: list[tuple[str, bytes]] = []
    shared_entries: list[tuple[Path, str, bytes]] = []
    for arcname in sorted(entries):
        data, _sha, _size = entries[arcname]
        prefix, _, rel = arcname.partition("/")
        if prefix == "sequence":
            sequence_entries.append((rel, data))
        elif prefix == "module":
            shared_entries.append((mod_dir, rel, data))
        elif prefix == "uploads":
            shared_entries.append((up_dir, rel, data))
        elif prefix == "kb1":
            shared_entries.append((kb_dir, rel, data))

    resolved_shared, shared_err = _resolve_shared_import_targets(shared_entries)
    if shared_err is not None:
        return shared_err

    versions_dir = mod_dir / "versions"
    final_seq_dir = sequence_dir(module, target_num)
    sym_err_save = _refuse_symlink_paths(mod_dir, versions_dir, final_seq_dir, up_dir, kb_dir)
    if sym_err_save is not None:
        return sym_err_save
    versions_dir.mkdir(parents=True, exist_ok=True)
    if final_seq_dir.exists():
        return refuse(
            "handoff",
            f"{target_essay_id} already exists. Ask to show the preview again.",
            next="Ask me to preview the import again.",
        )

    staging = Path(tempfile.mkdtemp(prefix=f".handoff-{target_num}-", dir=versions_dir))
    imported_files: list[str] = []
    kept_existing: list[str] = []
    try:
        for rel, data in sequence_entries:
            if rel != rel.strip() or any(part != part.strip() for part in rel.split("/")):
                raise ValueError("Invalid sequence path with leading or trailing whitespace.")
            dest = confine(staging, rel)
            dest.parent.mkdir(parents=True, exist_ok=True)
            replace_bytes(dest, data)
        if remapped:
            rewrite_sequence_tree(
                staging,
                [
                    (source_essay_id, target_essay_id),
                    (f"versions/{seq_num}", f"versions/{target_num}"),
                ],
            )
        _sanitize_imported_state(staging, target_essay_id, target_num, remapped=remapped)
        staged_rels = sorted(
            path.relative_to(staging).as_posix()
            for path in staging.rglob("*")
            if not path.is_symlink() and path.is_file()
        )
        os.replace(staging, final_seq_dir)
    except DamagedState:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    except (OSError, ValueError):
        shutil.rmtree(staging, ignore_errors=True)
        return refuse(
            "handoff",
            "Could not write the imported sequence.",
            next="Check folder permissions and try importing again.",
        )

    for rel in staged_rels:
        imported_files.append(relative(final_seq_dir / rel))

    write_shared_err = _write_shared_import_files(
        resolved_shared, final_seq_dir, imported_files, kept_existing
    )
    if write_shared_err is not None:
        return write_shared_err

    write_last_saved(module, target_num)
    consume_draft(draft_key, TOOL, payload, root=draft_root, unlink=True)
    _clear_import_drafts(module)
    next_line = f"Imported {target_essay_id} at stage {stage}. You can continue this essay now."
    if kept_existing:
        next_line = (
            f"Imported {target_essay_id} at stage {stage} and kept existing shared module files. "
            "You can continue this essay now."
        )
    return speak(
        {
            "ok": True,
            "action": "import",
            "step": SAVE,
            "wrote": True,
            "stored": True,
            "source_essay_id": source_essay_id,
            "essay_id": target_essay_id,
            "remapped": remapped,
            "module": module,
            "stage": stage,
            "imported_files": sorted(imported_files),
            "kept_existing": sorted(kept_existing),
            "digest": digest({"essay_id": target_essay_id, "archive_sha256": archive_sha256}),
            "next": next_line,
        }
    )


@guard_damaged_records
def essay_handoff(
    action: str,
    step: str | None = None,
    essay_id: str | None = None,
    archive_path: str | None = None,
) -> dict[str, Any]:
    """Confirm-gated export or import of one portable sequence handoff zip."""
    if action == "export":
        return _export_sequence(step, essay_id)
    if action == "import":
        if (isinstance(essay_id, str) and essay_id.strip()) or (
            essay_id is not None and not isinstance(essay_id, str)
        ):
            return refuse(
                "handoff",
                "Do not pass a sequence when importing a handoff archive.",
                next="Import with the handoff zip path only.",
            )
        return _import_sequence(step, archive_path)
    return refuse(
        "handoff",
        "action must be export or import.",
        next="Send action as export or import.",
    )
