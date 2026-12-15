"""Zero-legacy project, archive, delete, clone, and unassigned-upload helpers for vNext.

Contains only pure workspace/sequence primitives and direct vNext operations with
zero imports from ``stages.*``, ``tools``, ``tool_reply``, ``word.review_state``,
``word.saved_draft``, ``workspace.new_version``, or ``install.first_run``.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from essay_writer.install.mac_handoff import (
    mac_deliverables_dir,
    mac_deliverables_record,
    recommended_mac_handoff_dir,
    sequence_mac_candidates,
)
from essay_writer.store.sequence_db import SequenceStore, is_legacy_readonly_folder
from essay_writer.student_voice import say, speak
from essay_writer.word.docx_primitives import (
    replace_sequence_token as _replace_token,
)
from essay_writer.word.docx_primitives import (
    rewrite_docx_token,
)
from essay_writer.workspace.confirm import (
    PREVIEW,
    SAVE,
    guard_write_door,
    now,
)
from essay_writer.workspace.durable import replace_bytes, replace_text, repo_save_refused
from essay_writer.workspace.paths import (
    ESSAY_ID,
    archived_path,
    confine,
    essay_dir,
    essay_id_error,
    is_archived,
    kb1_module_dir,
    kb1_root,
    kb1_sequence_dir,
    last_saved_path,
    read_last_saved,
    refuse_internal_volume,
    sequence_dir,
    sequence_numbers,
    unassigned_dir,
    uploads_dir,
    uploads_root,
    workspace_root,
    write_last_saved,
)

WHERE_GROKBOT = "grokbot"
WHERE_LOCAL = "local"
WHERE_BOTH = "both"
WHERE_CHOICES = frozenset({WHERE_GROKBOT, WHERE_LOCAL, WHERE_BOTH})
LOCAL_SUFFIXES = frozenset({".docx", ".zip"})
LOCAL_REMOVAL_SENTENCE = "files on your computer will be removed"


def _decline(code: str, reason: str, *, next: str) -> dict[str, Any]:
    """Structured plain-English refusal dict for vNext direct project operations."""
    return speak(
        {
            "ok": False,
            "wrote": False,
            "stored": False,
            "refused": code,
            "reason": reason,
            "next": next,
        }
    )


def _chain_has_symlink(path: Path, root: Path) -> bool:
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


def _owned_tree(path: Path, root: Path) -> Path | None:
    """Return resolved path strictly inside root with zero symlink components, or None."""
    if _chain_has_symlink(path, root):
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


def _remove_owned_tree(path: Path, root: Path) -> None:
    """Delete a directory tree only when strictly confined inside root with zero symlinks."""
    target = _owned_tree(path, root)
    if target is not None and target.is_dir():
        shutil.rmtree(target)


def sequence_id(module: str, number: int) -> str:
    return f"{module}-{number}"


def module_sequence_label(
    module: str,
    number: int | None = None,
    *,
    sequence: str | None = None,
) -> str:
    """User-visible module + sequence id. Bare module only when no sequence exists yet."""
    if isinstance(sequence, str) and sequence.strip():
        return sequence.strip()
    if number is not None:
        return sequence_id(module, number)
    return module


def canonical_version_number(raw: object) -> int | None:
    """Return a positive int only for strict canonical ASCII version numbers (no leading zeros)."""
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text or not text.isascii() or not text.isdigit() or text.startswith("0"):
        return None
    num = int(text)
    return num if num >= 1 else None


def parse_sequence_id(value: object) -> tuple[str, int] | None:
    if not isinstance(value, str) or "-" not in value:
        return None
    module, _, raw = value.rpartition("-")
    num = canonical_version_number(raw)
    if essay_id_error(module) or num is None or raw != str(num):
        return None
    return module, num


def normalize_version_target(module: str, raw: object) -> str | None:
    """Normalize a strict canonical version number or sequence ID for ``module``, or return None."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    num = canonical_version_number(text)
    if num is not None:
        return sequence_id(module, num)
    parsed = parse_sequence_id(text)
    if parsed is not None and parsed[0] == module:
        return sequence_id(parsed[0], parsed[1])
    return None


def strip_duplicate_card_ids(row: dict[str, Any]) -> dict[str, Any]:
    """Student-facing rows: one card id, not bare module plus the same sequence twice."""
    essay_id = row.get("essay_id")
    if isinstance(essay_id, str):
        if row.get("module") == essay_id or parse_sequence_id(essay_id):
            row.pop("module", None)
    version = row.get("version_id")
    if isinstance(version, str) and version == essay_id:
        row.pop("version_id", None)
    return row


def modules_on_disk() -> list[str]:
    found: set[str] = set()
    for folder in (workspace_root() / "Essay-writer", uploads_root(), kb1_root()):
        if not folder.is_dir():
            continue
        for child in folder.iterdir():
            if child.is_dir() and ESSAY_ID.fullmatch(child.name):
                found.add(child.name)
    return sorted(found)


def stage_name(state: dict[str, Any]) -> str:
    if state.get("shelf"):
        return "shelved"
    if state.get("revisions"):
        return "revised"
    if state.get("user_feedback"):
        return "user-feedback"
    if state.get("word"):
        return "word"
    if any(
        isinstance(item, dict) and item.get("ok")
        for item in (state.get("validations") or {}).values()
    ):
        return "validated"
    research = state.get("research") or {}
    if research.get("summary") or research.get("full"):
        return "research"
    return "open"


def _replace_tokens(text: str, replacements: list[tuple[str, str]]) -> str:
    updated = text
    for old, new in replacements:
        updated = _replace_token(updated, old, new)
    return updated


def _rewrite_value(value: Any, replacements: list[tuple[str, str]]) -> Any:
    if isinstance(value, str):
        return _replace_tokens(value, replacements)
    if isinstance(value, list):
        return [_rewrite_value(item, replacements) for item in value]
    if isinstance(value, dict):
        return {
            (_replace_tokens(key, replacements) if isinstance(key, str) else key): _rewrite_value(
                item, replacements
            )
            for key, item in value.items()
        }
    return value


def rewrite_sequence_tree(root: Path, replacements: list[tuple[str, str]]) -> None:
    """Rewrite sequence id and version path tokens across JSON, text, docx, and filenames."""
    if not root.is_dir() or not replacements:
        return
    text_suffixes = {".md", ".txt", ".csv", ".html", ".htm"}
    files = [path for path in root.rglob("*") if not path.is_symlink() and path.is_file()]
    for path in files:
        suffix = path.suffix.lower()
        if suffix == ".json":
            try:
                raw_text = path.read_bytes().decode("utf-8")
            except (OSError, UnicodeDecodeError):
                raw_text = None
            if raw_text is not None:
                try:
                    data = json.loads(raw_text)
                except json.JSONDecodeError:
                    updated_raw = _replace_tokens(raw_text, replacements)
                    if updated_raw != raw_text:
                        replace_text(path, updated_raw)
                else:
                    rewritten = _rewrite_value(data, replacements)
                    if rewritten != data:
                        replace_text(
                            path,
                            json.dumps(rewritten, indent=2, ensure_ascii=False) + "\n",
                        )
        elif suffix in text_suffixes:
            try:
                text = path.read_bytes().decode("utf-8")
            except (OSError, UnicodeDecodeError):
                text = None
            if text is not None:
                updated = _replace_tokens(text, replacements)
                if updated != text:
                    replace_text(path, updated)
        elif suffix == ".docx":
            for src_tok, dst_tok in replacements:
                rewrite_docx_token(path, src_tok, dst_tok)
        renamed = _replace_tokens(path.name, replacements)
        if renamed != path.name:
            path.rename(path.with_name(renamed))


def _module_error(module: object) -> str | None:
    if not isinstance(module, str) or not module.strip():
        return "Give a module code."
    text = module.strip()
    if parse_sequence_id(text):
        return f"Give the module code without a sequence number (for example {text.rpartition('-')[0]})."
    return essay_id_error(text)


def _snapshot(module: str) -> dict[str, Any]:
    numbers = sequence_numbers(module)
    versions = [sequence_id(module, number) for number in numbers]
    saved = read_last_saved(module)
    return {
        "module": module,
        "versions": versions,
        "last_saved": sequence_id(module, saved) if saved is not None else None,
        "archived": is_archived(module),
    }


def archive_module_direct(module: str) -> dict[str, Any]:
    """Archive a module atomically via archived.json without creating legacy .drafts/ files."""
    error = _module_error(module)
    if error:
        return _decline(
            "essay-id",
            error,
            next="Give a valid module code, then ask to archive it again.",
        )
    mod_dir = essay_dir(module)
    if mod_dir.is_symlink():
        raise OSError("Module folder cannot be a symlink.")
    blocked = guard_write_door(mod_dir)
    if blocked:
        return blocked
    if module not in modules_on_disk():
        return _decline(
            "archive",
            f"{module} is not on disk.",
            next="Check your module list and choose a module that exists before archiving.",
        )
    if is_archived(module):
        return _decline(
            "archive",
            f"{module} is already archived.",
            next="No change is needed; unarchive the module if you want to work on it again.",
        )
    path = archived_path(module)
    if path.is_symlink():
        raise OSError("Archive marker cannot be a symlink.")
    snapshot = _snapshot(module)
    marker = {
        "module": module,
        "archived_at": now(),
        "versions": snapshot["versions"],
    }
    replace_text(path, json.dumps(marker, indent=2) + "\n", mkdir=True)
    return {
        "ok": True,
        "module": module,
        "versions": snapshot["versions"],
        "wrote": True,
        "stored": True,
        "archived": True,
    }


def unarchive_module_direct(module: str) -> dict[str, Any]:
    """Unarchive a module cleanly without creating legacy .drafts/ files."""
    error = _module_error(module)
    if error:
        return _decline(
            "essay-id",
            error,
            next="Give a valid module code, then ask to unarchive it again.",
        )
    mod_dir = essay_dir(module)
    if mod_dir.is_symlink():
        raise OSError("Module folder cannot be a symlink.")
    blocked = guard_write_door(mod_dir)
    if blocked:
        return blocked
    if not is_archived(module):
        return _decline(
            "unarchive",
            f"{module} is not archived.",
            next="No change is needed; this module is already active.",
        )
    path = archived_path(module)
    if path.is_symlink():
        raise OSError("Archive marker cannot be a symlink.")
    snapshot = _snapshot(module)
    path.unlink()
    return {
        "ok": True,
        "module": module,
        "versions": snapshot["versions"],
        "wrote": True,
        "stored": True,
        "archived": False,
    }


def _normalize_local_paths(local_paths: list[str] | str | None) -> list[str]:
    if local_paths is None:
        return []
    if isinstance(local_paths, str):
        return [local_paths.strip()] if local_paths.strip() else []
    return [item.strip() for item in local_paths if isinstance(item, str) and item.strip()]


_DELETE_PREVIEW_DIRNAME = ".pending-delete"
_MAC_OS_ROOT_SYMLINKS = frozenset({"var", "tmp", "etc"})


def _delete_preview_fingerprint(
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


def _delete_ledger_path(fp: str) -> Path:
    return workspace_root() / _DELETE_PREVIEW_DIRNAME / f"{fp}.json"


def _save_delete_preview_ledger(
    fp: str,
    module: str,
    seq_num: int | None,
    where: str,
    local_paths: list[Path],
) -> None:
    ledger = _delete_ledger_path(fp)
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


def _verify_and_consume_delete_preview_ledger(
    expected_fp: str,
    supplied_fp: str | None,
    module: str,
    seq_num: int | None,
    where: str,
    local_paths: list[Path],
) -> bool:
    if supplied_fp is not None and supplied_fp.strip() != expected_fp:
        return False
    ledger = _delete_ledger_path(expected_fp)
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


def _allowed_local_delete_roots(module: str, seq_num: int | None) -> tuple[list[Path], set[Path]]:
    roots: list[Path] = []
    if seq_num is not None:
        roots.append(sequence_dir(module, seq_num))
    else:
        roots.append(essay_dir(module))
    for mac_root in (mac_deliverables_dir(), recommended_mac_handoff_dir()):
        if mac_root is not None:
            roots.append(mac_root)
    resolved_roots: list[Path] = []
    for r in roots:
        try:
            resolved_roots.append(r.expanduser().resolve())
        except OSError:
            continue
    allowed_exact: set[Path] = set()
    ids = (
        [sequence_id(module, seq_num)]
        if seq_num is not None
        else [sequence_id(module, num) for num in sequence_numbers(module)]
    )
    for sid in ids:
        for raw in sequence_mac_candidates(sid):
            try:
                allowed_exact.add(Path(raw).expanduser().resolve())
            except OSError:
                continue
    return resolved_roots, allowed_exact


def _validate_local_file(
    raw: str,
    *,
    allowed_roots: list[Path] | None = None,
    allowed_exact: set[Path] | None = None,
) -> tuple[Path | None, str | None]:
    if "\x00" in raw or "\n" in raw or "\r" in raw:
        return None, "That local file path is not valid."
    path = Path(raw).expanduser()
    if ".." in path.parts or not path.is_absolute():
        return None, "Give a full absolute path for each local file."
    if path.suffix.lower() not in LOCAL_SUFFIXES:
        return None, "Only .docx and .zip files on your computer can be removed."
    if refuse_internal_volume(path):
        return None, "That path is on a protected volume and cannot be removed."
    if repo_save_refused(path):
        return None, "Files inside the code checkout cannot be removed."
    cur = path
    while True:
        is_os_root_link = cur.parent == cur.parent.parent and cur.name in _MAC_OS_ROOT_SYMLINKS
        if cur.is_symlink() and not is_os_root_link:
            return None, "Symbolic links cannot be removed."
        if cur.parent == cur:
            break
        cur = cur.parent
    if not path.is_file():
        return None, f"Could not find {raw} on this computer."
    try:
        resolved = path.resolve()
    except OSError:
        return None, "That local file path is not valid."
    if any(part.startswith(".") for part in resolved.parts if part not in {"", "."}):
        return None, "Hidden files cannot be removed."
    if allowed_roots is not None or allowed_exact is not None:
        in_exact = bool(allowed_exact and resolved in allowed_exact)
        in_roots = bool(
            allowed_roots
            and any(resolved.is_relative_to(root) and resolved != root for root in allowed_roots)
        )
        if not (in_exact or in_roots):
            return (
                None,
                "Only files inside this essay folder or your configured Documents/Essay Bot handoff folder can be removed.",
            )
    return path, None


def _reusable_local_paths(module: str, seq_num: int | None) -> list[str]:
    ids = (
        [sequence_id(module, seq_num)]
        if seq_num is not None
        else [sequence_id(module, num) for num in sequence_numbers(module)]
    )
    found: list[str] = []
    seen: set[str] = set()
    for sid in ids:
        for raw in sequence_mac_candidates(sid):
            if raw in seen:
                continue
            path, err = _validate_local_file(raw)
            if err is None and path is not None:
                seen.add(raw)
                found.append(str(path))
    return found


def vnext_project_delete(
    module: str,
    step: str | None = None,
    where: str | None = None,
    localPaths: list[str] | str | None = None,
    version: str | None = None,
    *,
    previewFingerprint: str | None = None,
) -> dict[str, Any]:
    """Zero-legacy delete for vNext sequences or modules (never writes .drafts/)."""
    error = _module_error(module)
    if error:
        return _decline("essay-id", error, next="Give a valid module code and try again.")
    if is_archived(module):
        return _decline(
            "archived",
            f"{module} is archived. Unarchive {module} first before deleting.",
            next=f"Unarchive {module} first, then try deleting again.",
        )
    chosen_step = (step or PREVIEW).strip().casefold()
    if chosen_step not in {PREVIEW, SAVE}:
        return _decline(
            "step", "Step must be preview or save.", next="Preview first, then confirm."
        )
    chosen_where = (where or WHERE_GROKBOT).strip().casefold()
    if chosen_where not in WHERE_CHOICES:
        return _decline(
            "where",
            "Choose grokbot, local, or both.",
            next="Specify where to delete: grokbot, local, or both.",
        )

    seq_num: int | None = None
    if version is not None and str(version).strip():
        raw_ver = str(version).strip()
        bare_num = canonical_version_number(raw_ver)
        if bare_num is not None:
            seq_num = bare_num
        else:
            parsed = parse_sequence_id(raw_ver)
            if parsed is None or parsed[0] != module:
                return _decline(
                    "version",
                    f"{raw_ver} is not a valid sequence for {module}.",
                    next=f"Give a sequence id such as {module}-1.",
                )
            seq_num = parsed[1]

    workspace_scope = chosen_where in {WHERE_GROKBOT, WHERE_BOTH}
    local_scope = chosen_where in {WHERE_LOCAL, WHERE_BOTH}
    ws_root = workspace_root()
    kb_root = kb1_root()

    if workspace_scope:
        mod_dir = essay_dir(module)
        up_dir = uploads_dir(module)
        kb_mod_dir = kb1_module_dir(module)
        if (
            _chain_has_symlink(mod_dir, ws_root)
            or _chain_has_symlink(up_dir, ws_root)
            or _chain_has_symlink(kb_mod_dir, kb_root)
        ):
            return _decline(
                "delete",
                "Cannot delete through a symbolic link in the essay workspace.",
                next="Remove or replace the symbolic link before deleting.",
            )
        if seq_num is not None and (
            _chain_has_symlink(sequence_dir(module, seq_num), ws_root)
            or _chain_has_symlink(kb1_sequence_dir(module, seq_num), kb_root)
        ):
            return _decline(
                "delete",
                "Cannot delete through a symbolic link in the essay workspace.",
                next="Remove or replace the symbolic link before deleting.",
            )
        for folder in (mod_dir, up_dir, kb_mod_dir):
            blocked = guard_write_door(folder)
            if blocked:
                return blocked
        if module not in modules_on_disk():
            return _decline(
                "delete",
                f"{module} is not on disk.",
                next="Check your module list before deleting.",
            )
        if seq_num is not None and not sequence_dir(module, seq_num).is_dir():
            return _decline(
                "delete",
                f"{sequence_id(module, seq_num)} is not on disk.",
                next="Check the sequence number and try again.",
            )

    if not workspace_scope and module not in modules_on_disk():
        return _decline(
            "delete",
            f"{module} is not on disk.",
            next="Check your module list before deleting.",
        )

    explicit_local = _normalize_local_paths(localPaths)
    resolved_local: list[Path] = []
    if local_scope:
        candidates = explicit_local
        if not candidates and chosen_where == WHERE_BOTH:
            candidates = _reusable_local_paths(module, seq_num)
        if chosen_where == WHERE_LOCAL and not candidates:
            return _decline(
                "local-paths",
                "Name each Word or zip file on your computer to remove.",
                next="Provide the full file path(s) to remove.",
            )
        allowed_roots, allowed_exact = _allowed_local_delete_roots(module, seq_num)
        for raw in candidates:
            path, err = _validate_local_file(
                raw,
                allowed_roots=allowed_roots,
                allowed_exact=allowed_exact,
            )
            if err is not None or path is None:
                return _decline("local-paths", err or "Invalid local path.", next="Check the path.")
            resolved_local.append(path)

    target_label = sequence_id(module, seq_num) if seq_num is not None else module
    notice = (
        f"The following {LOCAL_REMOVAL_SENTENCE}: {', '.join(str(p) for p in resolved_local)}."
        if resolved_local
        else ""
    )

    expected_fp = _delete_preview_fingerprint(module, seq_num, chosen_where, resolved_local)

    body: dict[str, Any] = {
        "ok": True,
        "module": module,
        "where": chosen_where,
        "target": target_label,
        "local_files": [str(p) for p in resolved_local],
        "notice": notice,
        "wrote": False,
        "stored": False,
        "next": (
            f"Confirm to permanently delete {target_label}."
            if chosen_step == PREVIEW
            else f"Deleted {target_label}."
        ),
    }
    if seq_num is not None:
        body["essay_id"] = target_label
        body["scope"] = "sequence"
    else:
        body["versions"] = [sequence_id(module, num) for num in sequence_numbers(module)]
        body["scope"] = "module"

    if chosen_step == PREVIEW:
        try:
            _save_delete_preview_ledger(expected_fp, module, seq_num, chosen_where, resolved_local)
        except OSError:
            return _decline(
                "delete",
                "Could not prepare the delete preview safely.",
                next="Check your workspace folder permissions and try again.",
            )
        body["previewFingerprint"] = expected_fp
        return speak(body)

    if not _verify_and_consume_delete_preview_ledger(
        expected_fp,
        previewFingerprint,
        module,
        seq_num,
        chosen_where,
        resolved_local,
    ):
        return _decline(
            "preview-required",
            "Preview this delete request before confirming.",
            next="Preview the delete first, then confirm.",
        )

    removed_local: list[str] = []
    if local_scope:
        for path in resolved_local:
            cur = path
            while True:
                is_os_root_link = (
                    cur.parent == cur.parent.parent and cur.name in _MAC_OS_ROOT_SYMLINKS
                )
                if cur.is_symlink() and not is_os_root_link:
                    return _decline(
                        "local-paths",
                        "Symbolic links cannot be removed.",
                        next="Nothing further was removed.",
                    )
                if cur.parent == cur:
                    break
                cur = cur.parent
            if path.is_file():
                path.unlink()
                removed_local.append(str(path))
        body["removed_local"] = removed_local
        body["deleted_local"] = True

    if workspace_scope:
        if seq_num is not None:
            _remove_owned_tree(sequence_dir(module, seq_num), ws_root)
            _remove_owned_tree(kb1_sequence_dir(module, seq_num), kb_root)
            remaining = sequence_numbers(module)
            saved = read_last_saved(module)
            if saved == seq_num:
                last_path = last_saved_path(module)
                if not _chain_has_symlink(last_path, ws_root):
                    if remaining:
                        write_last_saved(module, remaining[-1])
                    elif last_path.is_file():
                        last_path.unlink()
            rec = mac_deliverables_record(sequence_id(module, seq_num))
            if not _chain_has_symlink(rec, ws_root) and rec.is_file():
                rec.unlink()
        else:
            _remove_owned_tree(essay_dir(module), ws_root)
            _remove_owned_tree(uploads_dir(module), ws_root)
            _remove_owned_tree(kb1_module_dir(module), kb_root)
        body["deleted"] = True

    body["wrote"] = True
    body["stored"] = True
    return speak(body)


def _copy_tree_no_legacy(src: Path, dst: Path) -> None:
    """Copy a sequence folder cleanly, omitting symlinks, lock files, and .drafts."""
    dst.mkdir(parents=True, exist_ok=True)
    for dirpath, dirnames, filenames in os.walk(src, followlinks=False):
        current = Path(dirpath)
        rel = current.relative_to(src)
        dirnames[:] = [
            name
            for name in sorted(dirnames)
            if name != ".drafts" and not (current / name).is_symlink()
        ]
        target_dir = dst / rel
        target_dir.mkdir(parents=True, exist_ok=True)
        for name in sorted(filenames):
            if name.endswith(".lock") or name.startswith(".tmp-"):
                continue
            src_file = current / name
            if src_file.is_symlink() or not src_file.is_file():
                continue
            replace_bytes(target_dir / name, src_file.read_bytes())


def vnext_sequence_clone(
    module: str,
    step: str | None = None,
    *,
    parent: str | None = None,
    start_stage: str | None = None,
    previewFingerprint: str | None = None,
) -> dict[str, Any]:
    """Zero-legacy sequence clone for vNext (atomic staging + token rewrite, zero .drafts/)."""
    del start_stage, previewFingerprint
    error = _module_error(module)
    if error:
        return _decline("essay-id", error, next="Give a valid module code and try again.")
    chosen_step = (step or PREVIEW).strip().casefold()
    if chosen_step not in {PREVIEW, SAVE}:
        return _decline("step", "Step must be preview or save.", next="Preview first, then save.")
    ws_root = workspace_root()
    mod_dir = essay_dir(module)
    if _chain_has_symlink(mod_dir, ws_root) or _chain_has_symlink(mod_dir / "versions", ws_root):
        return _decline(
            "version",
            "Cannot clone through a symbolic link in the essay workspace.",
            next="Remove or replace the symbolic link before cloning.",
        )
    blocked = guard_write_door(mod_dir)
    if blocked:
        return blocked
    if is_archived(module):
        return _decline(
            "archived",
            f"{module} is archived.",
            next=f"Unarchive {module} before cloning a sequence.",
        )

    numbers = sequence_numbers(module)
    if not numbers:
        return _decline(
            "version",
            f"{module} has no sequence to clone yet.",
            next=f"Create {module}-1 first.",
        )
    parent_num: int
    if parent is not None and str(parent).strip():
        raw_parent = str(parent).strip()
        bare_parent = canonical_version_number(raw_parent)
        if bare_parent is not None:
            parent_num = bare_parent
        else:
            parsed = parse_sequence_id(raw_parent)
            if parsed is None or parsed[0] != module:
                return _decline(
                    "version",
                    f"{raw_parent} is not a sequence in {module}.",
                    next=f"Choose a sequence from {module}.",
                )
            parent_num = parsed[1]
    else:
        saved = read_last_saved(module)
        parent_num = saved if saved in numbers else numbers[-1]

    if parent_num not in numbers:
        return _decline(
            "version",
            f"{sequence_id(module, parent_num)} does not exist.",
            next="Choose an existing sequence to clone.",
        )

    child_num = max(numbers) + 1
    parent_id = sequence_id(module, parent_num)
    child_id = sequence_id(module, child_num)

    if chosen_step == PREVIEW:
        return speak(
            {
                "ok": True,
                "wrote": False,
                "stored": False,
                "module": module,
                "parent": parent_id,
                "essay_id": child_id,
                "version_id": child_id,
                "next": f"Ready to clone {parent_id} into {child_id}.",
            }
        )

    src_dir = sequence_dir(module, parent_num)
    dst_dir = sequence_dir(module, child_num)
    staging = dst_dir.with_name(f".{child_num}.partial")
    last_path = last_saved_path(module)
    if (
        _chain_has_symlink(src_dir, ws_root)
        or _chain_has_symlink(dst_dir, ws_root)
        or _chain_has_symlink(staging, ws_root)
        or _chain_has_symlink(last_path, ws_root)
    ):
        return _decline(
            "version",
            "Cannot clone through a symbolic link in the essay workspace.",
            next="Remove or replace the symbolic link before cloning.",
        )
    if dst_dir.exists():
        return _decline("version", f"{child_id} already exists.", next="Preview cloning again.")
    try:
        _remove_owned_tree(staging, ws_root)
        _copy_tree_no_legacy(src_dir, staging)
        rewrite_sequence_tree(
            staging,
            [
                (parent_id, child_id),
                (f"versions/{parent_num}", f"versions/{child_num}"),
            ],
        )
        os.replace(staging, dst_dir)
    except OSError:
        _remove_owned_tree(staging, ws_root)
        return _decline(
            "version",
            f"Could not finish cloning {parent_id} into {child_id}.",
            next="Try cloning again.",
        )
    write_last_saved(module, child_num)
    return speak(
        {
            "ok": True,
            "wrote": True,
            "stored": True,
            "module": module,
            "parent": parent_id,
            "essay_id": child_id,
            "version_id": child_id,
            "cloned_at": datetime.now(UTC).replace(microsecond=0).isoformat(),
            "next": f"Created {child_id} from {parent_id}.",
        }
    )


def vnext_upload_unassigned(
    name: str,
    step: str | None = None,
    *,
    module: str | None = None,
    create: bool = False,
    rollForward: bool = False,
    reading: str | None = None,
) -> dict[str, Any]:
    """Zero-legacy unassigned file filing helper for vNext essay_intake(action='upload_file')."""
    del rollForward, reading
    cleaned_name = Path(str(name or "").strip()).name
    if not cleaned_name or cleaned_name in {".", ".."} or "/" in str(name) or "\\" in str(name):
        return _decline(
            "intake",
            "Give a plain filename without folder separators.",
            next="Name the file you want to add.",
        )
    if not module or not module.strip():
        return _decline(
            "intake",
            "Choose a module code or essay_id for this file.",
            next="Provide module or essay_id and try uploading again.",
        )
    mod = module.strip()
    err = _module_error(mod)
    if err:
        return _decline("essay-id", err, next="Give a valid module code and try again.")
    if is_archived(mod):
        return _decline("archived", f"{mod} is archived.", next=f"Unarchive {mod} first.")
    if is_legacy_readonly_folder(essay_dir(mod)) or any(
        is_legacy_readonly_folder(sequence_dir(mod, num)) for num in sequence_numbers(mod)
    ):
        return _decline(
            "legacy-format-readonly",
            f"{mod} was created in a previous version of Essay Writer and is kept read-only.",
            next="Start a fresh essay in the new format before uploading.",
        )
    for num in sequence_numbers(mod):
        try:
            ro_cand = SequenceStore.open_readonly(sequence_id(mod, num))
            if ro_cand.exists() and ro_cand.is_version_archived():
                return _decline(
                    "version-archived-readonly",
                    f"Version {sequence_id(mod, num)} is finished and archived.",
                    next="Pass an active essay_id to upload into a newer version.",
                )
        except (ValueError, OSError):
            continue
    ws_root = workspace_root()
    src_root = unassigned_dir()
    if _chain_has_symlink(src_root, ws_root):
        return _decline(
            "intake",
            "Unassigned uploads folder cannot be or sit inside a symbolic link.",
            next="Replace the symbolic link with a regular folder and try again.",
        )
    raw_source = src_root / cleaned_name
    if _chain_has_symlink(raw_source, src_root):
        return _decline(
            "intake",
            "Symbolic links in the unassigned uploads folder cannot be filed.",
            next="Place a regular file in your uploads folder and try again.",
        )
    try:
        source = confine(src_root, cleaned_name)
    except ValueError:
        return _decline("intake", "That file path is not valid.", next="Check the filename.")
    if source.is_symlink() or not source.is_file():
        return _decline(
            "intake",
            say(f"Could not find {cleaned_name} in your unassigned uploads folder."),
            next=f"Place {cleaned_name} in your uploads folder or pass file_path with essay_id.",
        )
    dest_dir = uploads_dir(mod)
    dest = dest_dir / cleaned_name
    if (
        _chain_has_symlink(essay_dir(mod), ws_root)
        or _chain_has_symlink(dest_dir, ws_root)
        or _chain_has_symlink(dest, ws_root)
    ):
        return _decline(
            "intake",
            "Destination folder cannot be or sit inside a symbolic link.",
            next="Check your uploads folder and try again.",
        )
    blocked = guard_write_door(dest_dir)
    if blocked:
        return blocked
    if not create and mod not in modules_on_disk():
        return _decline(
            "intake",
            f"{mod} does not exist yet.",
            next="Pass create=True or create the project first.",
        )
    chosen_step = (step or PREVIEW).strip().casefold()
    if chosen_step == PREVIEW:
        return speak(
            {
                "ok": True,
                "wrote": False,
                "module": mod,
                "name": cleaned_name,
                "next": f"Ready to file {cleaned_name} under {mod}.",
            }
        )
    dest.parent.mkdir(parents=True, exist_ok=True)
    replace_bytes(dest, source.read_bytes())
    source.unlink(missing_ok=True)
    return speak(
        {
            "ok": True,
            "wrote": True,
            "stored": True,
            "module": mod,
            "name": cleaned_name,
            "next": f"Filed {cleaned_name} under {mod}.",
        }
    )
