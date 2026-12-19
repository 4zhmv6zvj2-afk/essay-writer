"""Stage-pack snapshots. One writer for Grok Bot and Grok Build.

A successful stage save and a successful pack validate each write
``Essay-writer/<module>/backups/<essay_id>/<snapshot_id>/``. The snapshot
holds pack.json, plus the annotation report and review markdown when those
files or notes are already on the sequence. ``essay_draft_restore`` puts one
snapshot back. A missing or damaged snapshot is refused. No review text is
created from nothing.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from essay_writer.store.sequence_db import (
    SEQUENCE_DB_NAME,
    SequenceStore,
    is_legacy_readonly_folder,
    is_version_archived_readonly,
    sequence_db_path,
    validate_sequence_db_bytes,
)
from essay_writer.student_voice import speak
from essay_writer.workspace.confirm import (
    PREVIEW,
    SAVE,
    confirm_ready,
    consume_draft,
    guard_write_door,
    load_draft_by_digest,
    phase_refusal,
    refuse,
    save_draft,
)
from essay_writer.workspace.durable import (
    RepoSaveRefused,
    file_lock,
    refuse_repo_write,
    replace_bytes,
)
from essay_writer.workspace.paths import (
    essay_dir,
    has_symlink_ancestor,
    refuse_absolute_symlink_chain,
    sequence_write_error,
    work_dir,
)
from essay_writer.workspace.state import guard_damaged_records, load_state, update_state

TOOL = "essay_draft_restore"
REASON_STAGE = "stage-save"
REASON_VALIDATE = "pack-validate"
_REASONS = frozenset({REASON_STAGE, REASON_VALIDATE})
_PAPER_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$")
_SNAPSHOT_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}$")
_SHA256_HEX = re.compile(r"^[0-9a-f]{64}$")
_ANNOTATION_NAMES = frozenset({"annotation-report.json", "annotation-report.md"})


def backups_dir(essay_id: str) -> Path:
    """``backups/<essay_id>/`` under the module folder."""
    return essay_dir(essay_id) / "backups" / essay_id


def snapshot_after_stage_save(essay_id: str, stage: str, look: str | None = None) -> dict[str, Any]:
    """Write one snapshot after a stage save that stored."""
    text = look if isinstance(look, str) else ""
    pack = _pack_for_stage(essay_id, stage, text)
    return _write_snapshot(essay_id, reason=REASON_STAGE, stage=stage, pack=pack)


def snapshot_after_pack_validate(essay_id: str, pack: dict[str, Any]) -> dict[str, Any]:
    """Write one snapshot after a pack validate that stored."""
    body = _embed_reviews(essay_id, copy.deepcopy(pack))
    return _write_snapshot(essay_id, reason=REASON_VALIDATE, stage=None, pack=body)


def _read_regular_file_nofollow(path: Path) -> bytes | None:
    if path.is_symlink():
        return None
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    if hasattr(os, "O_CLOEXEC"):
        flags |= os.O_CLOEXEC
    try:
        fd = os.open(path, flags)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            os.close(fd)
            return None
        handle = os.fdopen(fd, "rb")
    except OSError:
        try:
            os.close(fd)
        except OSError:
            pass
        return None
    try:
        with handle:
            return handle.read()
    except OSError:
        return None


def _refuse_readonly_restore_target(essay_id: str) -> dict[str, Any] | None:
    folder = work_dir(essay_id)
    if is_legacy_readonly_folder(folder):
        return refuse(
            "essay-id",
            f"{essay_id} was created in a previous version of Essay Writer and is read-only. Nothing was written.",
            next="Start a new essay sequence if you want to continue working.",
            wrote=False,
            stored=False,
        )
    if is_version_archived_readonly(essay_id):
        return refuse(
            "essay-id",
            f"{essay_id} is archived and read-only. Nothing was written.",
            next="Create a new version from this essay if you want to make further changes.",
            wrote=False,
            stored=False,
        )
    return None


@guard_damaged_records
def essay_pack_restore(
    essay_id: str,
    snapshot: str | None = None,
    step: str | None = None,
) -> dict[str, Any]:
    """Restore one snapshot. Preview writes nothing. Save writes that snapshot only."""
    id_error = sequence_write_error(essay_id)
    if id_error:
        return refuse(
            "essay-id",
            id_error,
            next="Choose an existing essay ID, then ask to restore a snapshot again.",
        )
    phase = phase_refusal(step)
    if phase:
        return phase

    folder = work_dir(essay_id)
    bkp_root = backups_dir(essay_id)
    blocked = guard_write_door(folder, bkp_root)
    if blocked:
        return blocked
    readonly_err = _refuse_readonly_restore_target(essay_id)
    if readonly_err is not None:
        return readonly_err
    for candidate in (folder, folder / "output", folder / "output" / "reviews", bkp_root):
        if has_symlink_ancestor(candidate):
            return _corrupt("Cannot restore using a symbolic link folder. Nothing was written.")
    if snapshot is None or (isinstance(snapshot, str) and not snapshot.strip()):
        if step == SAVE:
            return refuse(
                "snapshot-missing",
                "Name the snapshot to restore. Nothing was written.",
                next="Ask me to list the saved snapshots first, then name one to restore.",
            )
        return speak(
            {
                "ok": True,
                "essay_id": essay_id,
                "step": step,
                "wrote": False,
                "stored": False,
                "snapshots": _snapshot_ids(essay_id),
                "next": "Name the snapshot to restore.",
            }
        )
    if not isinstance(snapshot, str):
        return refuse(
            "snapshot-missing",
            "Name the snapshot to restore. Nothing was written.",
            next="Name the snapshot to restore as plain text, then try again.",
        )
    loaded = _read_snapshot(essay_id, snapshot.strip())
    if loaded.get("ok") is False:
        return loaded
    payload = {"essay_id": essay_id, "snapshot": snapshot.strip()}
    fingerprint = loaded["fingerprint"]
    if step == PREVIEW:
        body: dict[str, Any] = {
            "ok": True,
            "essay_id": essay_id,
            "step": PREVIEW,
            "wrote": False,
            "stored": False,
            "snapshot_id": loaded["snapshot_id"],
            "reason": loaded["manifest"].get("reason"),
            "reviews": [item["paper_id"] for item in loaded["reviews"]],
            "annotation_report": loaded["annotation"] is not None,
            "digest": save_draft(essay_id, TOOL, payload, fingerprint),
            "next": "Show this restore. Save it only after an explicit yes, with the same snapshot.",
        }
        if loaded.get("sequence_db") is not None:
            body["sequence_db"] = True
        return speak(body)
    ready = confirm_ready(essay_id, TOOL, payload, fingerprint)
    if ready.get("ok") is False:
        ready["step"] = SAVE
        ready["wrote"] = False
        ready["stored"] = False
        return speak(ready)
    again = _read_snapshot(essay_id, snapshot.strip())
    if again.get("ok") is False:
        return again
    try:
        _apply_snapshot(essay_id, again)
    except (PermissionError, OSError, ValueError):
        return _corrupt("That snapshot could not be restored safely. Nothing was written.")
    consume_draft(essay_id, TOOL, payload)
    reviews = [item["paper_id"] for item in again["reviews"]]
    if reviews:
        nxt = "That snapshot is back. The critical reviews from it are on this sequence again."
    else:
        nxt = "That snapshot is back on this sequence."
    save_body: dict[str, Any] = {
        "ok": True,
        "essay_id": essay_id,
        "step": SAVE,
        "wrote": True,
        "stored": True,
        "snapshot_id": again["snapshot_id"],
        "reviews": reviews,
        "annotation_report": again["annotation"] is not None,
        "pack_restored": True,
        "digest": ready.get("digest"),
        "next": nxt,
    }
    if again.get("sequence_db") is not None:
        save_body["sequence_db"] = True
    return speak(save_body)


def _now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def _pack_for_stage(essay_id: str, stage: str, look: str) -> dict[str, Any]:
    durable = durable_pack(essay_id)
    if durable is None:
        pack: dict[str, Any] = {"essay_id": essay_id, "stage": stage, "look": look}
    else:
        pack = durable
    return _embed_reviews(essay_id, pack)


VALIDATE_TOOL = "essay_draft_validate"


def durable_pack(essay_id: str) -> dict[str, Any] | None:

    state = load_state(essay_id)
    saved = state.get("saved_pack")
    if isinstance(saved, dict):
        return copy.deepcopy(saved)
    validations = state.get("validations")
    if not isinstance(validations, dict) or not validations:
        return None
    best_digest = ""
    best_at = ""
    for key, item in validations.items():
        if not isinstance(item, dict):
            continue
        stamp = item.get("confirmed_at")
        stamp_text = stamp if isinstance(stamp, str) else ""
        digest = item.get("pack_digest")
        if not isinstance(digest, str) or not digest:
            digest = key if isinstance(key, str) else ""
        if not digest:
            continue
        if best_digest == "" or stamp_text >= best_at:
            best_at = stamp_text
            best_digest = digest
    if not best_digest:
        return None
    record = load_draft_by_digest(essay_id, VALIDATE_TOOL, best_digest)
    if not isinstance(record, dict):
        return None
    payload = record.get("payload")
    if not isinstance(payload, dict):
        return None
    pack = payload.get("pack")
    if isinstance(pack, dict):
        return copy.deepcopy(pack)
    return None


def _safe_stored_critical_reviews(essay_id: str) -> list[dict[str, str]]:
    """Read regular non-symlink critical review markdown files already on this sequence."""
    folder = work_dir(essay_id) / "output" / "reviews"
    if has_symlink_ancestor(folder) or not folder.is_dir():
        return []
    rows: list[dict[str, str]] = []
    for path in sorted(folder.glob("*.md")):
        raw = _read_regular_file_nofollow(path)
        if raw is None:
            continue
        try:
            markdown = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if not markdown.strip():
            continue
        paper_id = path.stem
        record_path = path.with_name(f"{path.stem}.record.json")
        record_raw = _read_regular_file_nofollow(record_path)
        if record_raw is not None:
            try:
                meta = json.loads(record_raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                meta = None
            if isinstance(meta, dict):
                raw_id = meta.get("source_id") or meta.get("id")
                if isinstance(raw_id, str) and raw_id.strip():
                    paper_id = raw_id.strip()
        rows.append({"paper_id": paper_id, "markdown": markdown})
    return rows


def _embed_reviews(essay_id: str, pack: dict[str, Any]) -> dict[str, Any]:
    """Copy review markdown already on disk into the pack when the pack has none."""
    if "critical_reviews" in pack:
        return pack

    rows = _safe_stored_critical_reviews(essay_id)
    if not rows:
        return pack
    body = copy.deepcopy(pack)
    body["critical_reviews"] = rows
    return body


def _review_files(essay_id: str) -> list[tuple[str, bytes]]:
    folder = work_dir(essay_id) / "output" / "reviews"
    if has_symlink_ancestor(folder) or not folder.is_dir():
        return []
    found: list[tuple[str, bytes]] = []
    for path in sorted(folder.glob("*.md")):
        if not _PAPER_ID.fullmatch(path.stem):
            continue
        data = _read_regular_file_nofollow(path)
        if data is None:
            continue
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if not data.strip():
            continue
        found.append((f"reviews/{path.name}", data))
    return found


def _annotation_bytes(essay_id: str) -> tuple[str, bytes] | None:
    output = work_dir(essay_id) / "output"
    if not has_symlink_ancestor(output):
        for name in ("annotation-report.json", "annotation-report.md"):
            data = _read_regular_file_nofollow(output / name)
            if data:
                return name, data

    research = load_state(essay_id).get("research")
    if not isinstance(research, dict):
        return None
    rows: list[dict[str, str]] = []
    seen: set[str] = set()
    for depth in ("summary", "full"):
        record = research.get(depth)
        if not isinstance(record, dict):
            continue
        sources = record.get("sources")
        if not isinstance(sources, list):
            continue
        for source in sources:
            if not isinstance(source, dict):
                continue
            paper_id = source.get("id")
            note = source.get("annotation")
            if not isinstance(paper_id, str) or not paper_id.strip():
                continue
            if not isinstance(note, str) or not note.strip():
                continue
            if paper_id in seen:
                continue
            seen.add(paper_id)
            rows.append({"id": paper_id, "annotation": note})
    if not rows:
        return None
    payload = {"essay_id": essay_id, "sources": rows}
    data = (json.dumps(payload, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    return "annotation-report.json", data


def _unique_id(root: Path, reason: str, stage: str | None) -> str:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    label = reason if not stage else f"{reason}-{stage}"
    base = f"{stamp}-{label}"
    candidate = base
    number = 2
    while (root / candidate).exists() or (root / f".{candidate}.tmp").exists():
        candidate = f"{base}-{number}"
        number += 1
    return candidate


def _fsync_path(path: Path) -> None:
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        return
    finally:
        os.close(fd)


def _write_tree(dest: Path, files: dict[str, bytes]) -> None:
    refuse_repo_write(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=f".{dest.name}.", dir=dest.parent))
    renamed = False
    try:
        for rel, data in files.items():
            path = temporary / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            _fsync_path(path)
        _fsync_path(temporary)
        os.rename(temporary, dest)
        renamed = True
        _fsync_path(dest.parent)
    finally:
        if not renamed:
            shutil.rmtree(temporary, ignore_errors=True)


def _sequence_db_bytes(essay_id: str) -> bytes | None:
    """Return consistent bytes of ``sequence.db`` when present on this sequence."""
    try:
        return SequenceStore(essay_id).read_db_bytes()
    except (OSError, ValueError, RepoSaveRefused, RuntimeError):
        return None


def _write_snapshot(
    essay_id: str,
    *,
    reason: str,
    stage: str | None,
    pack: dict[str, Any],
) -> dict[str, Any]:
    root = backups_dir(essay_id)
    refuse_absolute_symlink_chain(root)
    refuse_repo_write(root / "snapshot")
    with file_lock(root / ".backups.lock"):
        snapshot_id = _unique_id(root, reason, stage)
        reviews = _review_files(essay_id)
        annotation = _annotation_bytes(essay_id)
        seq_db = _sequence_db_bytes(essay_id)
        created = _now()
        manifest: dict[str, Any] = {
            "essay_id": essay_id,
            "snapshot_id": snapshot_id,
            "reason": reason,
            "stage": stage,
            "created_at": created,
            "pack": "pack.json",
            "annotation_report": None if annotation is None else annotation[0],
            "reviews": [rel for rel, _data in reviews],
        }
        if seq_db is not None:
            manifest["sequence_db"] = SEQUENCE_DB_NAME
        files: dict[str, bytes] = {
            "pack.json": (json.dumps(pack, indent=2, ensure_ascii=False) + "\n").encode("utf-8"),
            "manifest.json": (json.dumps(manifest, indent=2, ensure_ascii=False) + "\n").encode(
                "utf-8"
            ),
        }
        for rel, data in reviews:
            files[rel] = data
        if annotation is not None:
            files[annotation[0]] = annotation[1]
        if seq_db is not None:
            files[SEQUENCE_DB_NAME] = seq_db
        dest = root / snapshot_id
        _write_tree(dest, files)
    return {"ok": True, "snapshot_id": snapshot_id, "reason": reason}


def _snapshot_ids(essay_id: str) -> list[str]:
    root = backups_dir(essay_id)
    if has_symlink_ancestor(root) or not root.is_dir():
        return []
    names: list[str] = []
    for path in sorted(root.iterdir()):
        if (
            path.is_dir()
            and _snapshot_child(root, path.name) is not None
            and (path / "pack.json").is_file()
        ):
            names.append(path.name)
    return names


def _snapshot_child(root: Path, snapshot_id: str) -> Path | None:
    if not isinstance(snapshot_id, str) or _SNAPSHOT_ID.fullmatch(snapshot_id) is None:
        return None
    if snapshot_id.endswith(".tmp"):
        return None
    try:
        base = root.resolve()
        path = (root / snapshot_id).resolve()
        path.relative_to(base)
    except (OSError, ValueError):
        return None
    if path.parent != base:
        return None
    return path


def _corrupt(reason: str) -> dict[str, Any]:
    return refuse(
        "snapshot-corrupt",
        reason,
        next="Choose a different saved snapshot or check the saved draft, then try again.",
        wrote=False,
        stored=False,
    )


def _missing(reason: str) -> dict[str, Any]:
    return refuse(
        "snapshot-missing",
        reason,
        next="Ask me to list the saved snapshots, then choose one that exists.",
        wrote=False,
        stored=False,
    )


def _stored_file(path: Path) -> bool:
    """A regular file stored in the snapshot. A link is not the snapshot's bytes."""
    return path.is_file() and not path.is_symlink()


def _read_json_object(path: Path) -> dict[str, Any] | None:
    if not _stored_file(path):
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    return data


def _review_rel_ok(name: object) -> bool:
    if not isinstance(name, str) or "\\" in name or name.startswith("/") or ".." in name.split("/"):
        return False
    parts = name.split("/")
    if len(parts) != 2 or parts[0] != "reviews" or not parts[1].endswith(".md"):
        return False
    return _PAPER_ID.fullmatch(parts[1][:-3]) is not None


def _reviews_from_pack(pack: dict[str, Any]) -> list[dict[str, str]] | None:
    """Review rows copied from pack JSON. None means the list is damaged."""
    raw = pack.get("critical_reviews", None)
    if raw is None:
        return []
    if not isinstance(raw, list):
        return None
    rows: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            return None
        paper_id = item.get("paper_id")
        markdown = item.get("markdown")
        if not isinstance(paper_id, str) or _PAPER_ID.fullmatch(paper_id) is None:
            return None
        if paper_id in seen:
            return None
        if not isinstance(markdown, str) or not markdown.strip():
            return None
        seen.add(paper_id)
        rows.append({"paper_id": paper_id, "markdown": markdown})
    return rows


def _read_snapshot(essay_id: str, snapshot_id: str) -> dict[str, Any]:
    root = backups_dir(essay_id)
    if has_symlink_ancestor(root):
        return _corrupt("The backups folder cannot be a symbolic link. Nothing was written.")
    path = _snapshot_child(root, snapshot_id)
    if path is None or not path.is_dir():
        return _missing("That snapshot is not on disk. Nothing was written.")
    manifest = _read_json_object(path / "manifest.json")
    if manifest is None:
        return _corrupt("That snapshot is damaged. Nothing was written.")
    if manifest.get("essay_id") != essay_id or manifest.get("snapshot_id") != snapshot_id:
        return _corrupt("That snapshot is damaged. Nothing was written.")
    if manifest.get("reason") not in _REASONS or manifest.get("pack") != "pack.json":
        return _corrupt("That snapshot is damaged. Nothing was written.")
    pack_path = path / "pack.json"
    pack = _read_json_object(pack_path)
    if pack is None:
        return _corrupt("That snapshot is damaged. Nothing was written.")
    try:
        pack_bytes = pack_path.read_bytes()
    except OSError:
        return _corrupt("That snapshot is damaged. Nothing was written.")
    listed = manifest.get("reviews")
    if not isinstance(listed, list) or not all(_review_rel_ok(item) for item in listed):
        return _corrupt("That snapshot is damaged. Nothing was written.")
    review_dir = path / "reviews"
    on_disk: list[str] = []
    if review_dir.exists():
        if review_dir.is_symlink() or not review_dir.is_dir():
            return _corrupt("That snapshot is damaged. Nothing was written.")
        for child in sorted(review_dir.iterdir()):
            rel = f"reviews/{child.name}"
            if child.is_symlink() or not child.is_file():
                return _corrupt("That snapshot is damaged. Nothing was written.")
            on_disk.append(rel)
    if sorted(listed) != on_disk:
        return _corrupt("That snapshot is damaged. Nothing was written.")
    reviews: list[dict[str, Any]] = []
    review_bytes: list[bytes] = []
    for rel in listed:
        file_path = path / rel
        if not _stored_file(file_path):
            return _corrupt("That snapshot is damaged. Nothing was written.")
        try:
            data = file_path.read_bytes()
            text = data.decode("utf-8")
        except (OSError, UnicodeDecodeError):
            return _corrupt("That snapshot is damaged. Nothing was written.")
        if not text.strip():
            return _corrupt("That snapshot is damaged. Nothing was written.")
        reviews.append({"paper_id": Path(rel).stem, "markdown": text, "bytes": data})
        review_bytes.append(data)
    if not reviews:
        from_pack = _reviews_from_pack(pack)
        if from_pack is None:
            return _corrupt("That snapshot is damaged. Nothing was written.")
        for item in from_pack:
            data = item["markdown"].encode("utf-8")
            reviews.append(
                {"paper_id": item["paper_id"], "markdown": item["markdown"], "bytes": data}
            )
            review_bytes.append(data)
    ann_name = manifest.get("annotation_report")
    annotation: tuple[str, bytes] | None = None
    ann_bytes = b""
    if ann_name is not None:
        if not isinstance(ann_name, str) or ann_name not in _ANNOTATION_NAMES:
            return _corrupt("That snapshot is damaged. Nothing was written.")
        ann_path = path / ann_name
        if not _stored_file(ann_path):
            return _corrupt("That snapshot is damaged. Nothing was written.")
        try:
            ann_path.resolve().relative_to(path.resolve())
            ann_bytes = ann_path.read_bytes()
        except (OSError, ValueError):
            return _corrupt("That snapshot is damaged. Nothing was written.")
        if not ann_bytes or ann_path.parent.resolve() != path.resolve():
            return _corrupt("That snapshot is damaged. Nothing was written.")
        annotation = (ann_name, ann_bytes)
    seq_db_name = manifest.get("sequence_db")
    seq_db_bytes: bytes | None = None
    if seq_db_name is not None:
        if not isinstance(seq_db_name, str) or seq_db_name != SEQUENCE_DB_NAME:
            return _corrupt("That snapshot is damaged. Nothing was written.")
        seq_db_path = path / seq_db_name
        if not _stored_file(seq_db_path):
            return _corrupt("That snapshot is damaged. Nothing was written.")
        try:
            seq_db_path.resolve().relative_to(path.resolve())
            raw_db = seq_db_path.read_bytes()
        except (OSError, ValueError):
            return _corrupt("That snapshot is damaged. Nothing was written.")
        if seq_db_path.parent.resolve() != path.resolve():
            return _corrupt("That snapshot is damaged. Nothing was written.")
        try:
            validate_sequence_db_bytes(raw_db)
        except ValueError:
            return _corrupt("That snapshot is damaged. Nothing was written.")
        seq_db_bytes = raw_db
    fingerprint = {
        "snapshot_id": snapshot_id,
        "pack_sha256": hashlib.sha256(pack_bytes).hexdigest(),
        "reviews_sha256": hashlib.sha256(b"".join(review_bytes)).hexdigest(),
        "annotation_sha256": hashlib.sha256(ann_bytes).hexdigest(),
    }
    if seq_db_bytes is not None:
        fingerprint["sequence_db_sha256"] = hashlib.sha256(seq_db_bytes).hexdigest()
    return {
        "ok": True,
        "snapshot_id": snapshot_id,
        "manifest": manifest,
        "pack": pack,
        "reviews": reviews,
        "annotation": annotation,
        "sequence_db": seq_db_bytes,
        "fingerprint": fingerprint,
    }


def _has_real_sections(pack: object) -> bool:
    """True when pack carries a real essay sections list (not a stage-save pseudo-pack)."""
    return (
        isinstance(pack, dict)
        and isinstance(pack.get("sections"), list)
        and bool(pack.get("sections"))
    )


def _apply_snapshot(essay_id: str, loaded: dict[str, Any]) -> None:
    folder = work_dir(essay_id)
    output = folder / "output"
    refuse_absolute_symlink_chain(folder)
    refuse_absolute_symlink_chain(output)
    refuse_absolute_symlink_chain(output / "reviews")
    refuse_repo_write(output)
    annotation = loaded.get("annotation")
    if isinstance(annotation, tuple):
        ann_dest = output / annotation[0]
        if ann_dest.is_symlink():
            raise OSError(f"{ann_dest.name} cannot be a symlink.")
    for item in loaded["reviews"]:
        rev_dest = output / "reviews" / f"{item['paper_id']}.md"
        if rev_dest.is_symlink():
            raise OSError(f"{rev_dest.name} cannot be a symlink.")
    seq_db = loaded.get("sequence_db")
    if isinstance(seq_db, bytes):
        SequenceStore(essay_id).restore_db_bytes(seq_db)
    if isinstance(annotation, tuple):
        name, data = annotation
        dest = output / name
        if dest.is_symlink():
            raise OSError(f"{dest.name} cannot be a symlink.")
        dest.parent.mkdir(parents=True, exist_ok=True)
        _replace_bytes(dest, data)
    for item in loaded["reviews"]:
        dest = output / "reviews" / f"{item['paper_id']}.md"
        if dest.is_symlink():
            raise OSError(f"{dest.name} cannot be a symlink.")
        dest.parent.mkdir(parents=True, exist_ok=True)
        _replace_bytes(dest, item["bytes"])
    pack = loaded.get("pack")

    def _set_pack(state: dict[str, Any]) -> bool:
        if not _has_real_sections(pack) and _has_real_sections(state.get("saved_pack")):
            return False
        state["saved_pack"] = pack
        return True

    update_state(essay_id, _set_pack)


def _replace_bytes(path: Path, data: bytes) -> None:

    replace_bytes(path, data)


_SEQUENCE_BACKUP_FORMAT = "sequence_db_v1"


def _validate_sequence_backup_db_path(essay_id: str, db_path: Path | None) -> Path | None:
    expected_raw = sequence_db_path(essay_id)
    if has_symlink_ancestor(expected_raw):
        raise OSError("The essay database path cannot use symbolic links.")
    if db_path is None:
        return None
    raw = str(db_path)
    if "\x00" in raw or "\n" in raw or "\r" in raw or raw.startswith("~"):
        raise ValueError("Custom database paths are not allowed.")
    cand = Path(db_path)
    if ".." in cand.parts or cand.name.casefold() != SEQUENCE_DB_NAME:
        raise ValueError("Custom database paths are not allowed.")
    if has_symlink_ancestor(cand):
        raise ValueError("Custom database paths cannot use symbolic links.")
    expected = expected_raw.resolve()
    try:
        resolved = cand.resolve()
    except OSError as exc:
        raise ValueError("Custom database paths are not allowed.") from exc
    if resolved != expected:
        raise ValueError("Backup database path must stay inside the active essay folder.")
    return cand


def _sequence_backups_root(essay_id: str, db_path: Path | None = None) -> Path:
    _validate_sequence_backup_db_path(essay_id, db_path)
    return backups_dir(essay_id)


def create_sequence_backup(
    essay_id: str,
    *,
    db_path: Path | None = None,
    reason: str = "manual",
) -> dict[str, Any]:
    """Create a native single-database backup snapshot of ``sequence.db`` with SHA-256 manifest."""
    validated_db = _validate_sequence_backup_db_path(essay_id, db_path)
    folder = validated_db.parent if validated_db is not None else work_dir(essay_id)
    if is_legacy_readonly_folder(folder):
        raise PermissionError(
            "This folder was created in a previous version of Essay Writer and is read-only."
        )
    if is_version_archived_readonly(essay_id, db_path=validated_db):
        raise PermissionError("This completed essay version is archived and read-only.")
    store = SequenceStore(essay_id, db_path=validated_db)
    raw_db = store.read_db_bytes()
    if raw_db is None:
        raise FileNotFoundError(f"No saved essay database exists yet for {essay_id}.")
    root = _sequence_backups_root(essay_id, db_path=validated_db)
    refuse_absolute_symlink_chain(root)
    refuse_repo_write(root / "snapshot")
    digest = hashlib.sha256(raw_db).hexdigest()
    created = _now()
    with file_lock(root / ".backups.lock"):
        snapshot_id = _unique_id(root, "sequence-db", None)
        manifest: dict[str, Any] = {
            "format": _SEQUENCE_BACKUP_FORMAT,
            "essay_id": essay_id,
            "snapshot_id": snapshot_id,
            "reason": reason,
            "created_at": created,
            "sequence_db": SEQUENCE_DB_NAME,
            "sequence_db_sha256": digest,
            "size_bytes": len(raw_db),
        }
        files: dict[str, bytes] = {
            "manifest.json": (json.dumps(manifest, indent=2, ensure_ascii=False) + "\n").encode(
                "utf-8"
            ),
            SEQUENCE_DB_NAME: raw_db,
        }
        _write_tree(root / snapshot_id, files)
    return {
        "ok": True,
        "format": _SEQUENCE_BACKUP_FORMAT,
        "essay_id": essay_id,
        "snapshot_id": snapshot_id,
        "created_at": created,
        "sequence_db_sha256": digest,
        "size_bytes": len(raw_db),
    }


def list_sequence_backups(
    essay_id: str,
    *,
    db_path: Path | None = None,
) -> list[str]:
    """List backup snapshot IDs containing a valid ``sequence.db`` snapshot for ``essay_id``."""
    root = _sequence_backups_root(essay_id, db_path=db_path)
    if has_symlink_ancestor(root) or not root.is_dir():
        return []
    names: list[str] = []
    for path in sorted(root.iterdir()):
        if (
            not path.is_symlink()
            and path.is_dir()
            and _snapshot_child(root, path.name) is not None
            and _stored_file(path / "manifest.json")
            and _stored_file(path / SEQUENCE_DB_NAME)
        ):
            names.append(path.name)
    return names


def verify_sequence_backup(
    essay_id: str,
    snapshot_id: str,
    *,
    db_path: Path | None = None,
    expected_sha256: str | None = None,
) -> dict[str, Any]:
    """Read and integrity-verify a ``sequence.db`` snapshot without mutating the live database."""
    root = _sequence_backups_root(essay_id, db_path=db_path)
    refuse_absolute_symlink_chain(root)
    path = _snapshot_child(root, snapshot_id.strip())
    if path is None or not path.is_dir():
        raise FileNotFoundError(f"Backup snapshot {snapshot_id!r} was not found on disk.")
    manifest = _read_json_object(path / "manifest.json")
    if manifest is None:
        raise ValueError("That backup snapshot is damaged. Nothing was changed.")
    if manifest.get("essay_id") != essay_id or manifest.get("snapshot_id") != snapshot_id.strip():
        raise ValueError("That backup snapshot does not match this essay. Nothing was changed.")
    if manifest.get("sequence_db") != SEQUENCE_DB_NAME:
        raise ValueError("That backup snapshot does not contain a vNext essay database.")
    seq_db_path = path / SEQUENCE_DB_NAME
    if not _stored_file(seq_db_path):
        raise ValueError("That backup snapshot is damaged. Nothing was changed.")
    try:
        seq_db_path.resolve().relative_to(path.resolve())
        raw_db = seq_db_path.read_bytes()
    except (OSError, ValueError) as exc:
        raise ValueError("That backup snapshot could not be read safely.") from exc
    if seq_db_path.parent.resolve() != path.resolve():
        raise ValueError("That backup snapshot is corrupted. Nothing was changed.")
    try:
        validate_sequence_db_bytes(raw_db)
    except ValueError as exc:
        raise ValueError("That backup snapshot is corrupted. Nothing was changed.") from exc
    actual_sha = hashlib.sha256(raw_db).hexdigest()
    recorded_sha = manifest.get("sequence_db_sha256")
    if manifest.get("format") == _SEQUENCE_BACKUP_FORMAT:
        if (
            not isinstance(recorded_sha, str)
            or _SHA256_HEX.fullmatch(recorded_sha.strip().casefold()) is None
        ):
            raise ValueError(
                "That backup snapshot is missing a valid SHA-256 checksum. Nothing was changed."
            )
        if actual_sha != recorded_sha.strip().casefold():
            raise ValueError(
                "That backup snapshot failed SHA-256 integrity verification. Nothing was changed."
            )
    elif (
        isinstance(recorded_sha, str)
        and recorded_sha.strip()
        and actual_sha != recorded_sha.strip().casefold()
    ):
        raise ValueError(
            "That backup snapshot failed SHA-256 integrity verification. Nothing was changed."
        )
    if expected_sha256 and actual_sha != expected_sha256:
        raise ValueError(
            "That backup snapshot changed after preview and failed verification. Nothing was changed."
        )
    return {
        "snapshot_id": snapshot_id.strip(),
        "manifest": manifest,
        "sequence_db": raw_db,
        "sequence_db_sha256": actual_sha,
        "size_bytes": len(raw_db),
    }


def restore_sequence_backup(
    essay_id: str,
    snapshot_id: str,
    *,
    db_path: Path | None = None,
    expected_sha256: str | None = None,
) -> dict[str, Any]:
    """Verify and atomically restore ``sequence.db`` from a snapshot with zero legacy file writes."""
    validated_db = _validate_sequence_backup_db_path(essay_id, db_path)
    folder = validated_db.parent if validated_db is not None else work_dir(essay_id)
    if is_legacy_readonly_folder(folder):
        raise PermissionError(
            "This folder was created in a previous version of Essay Writer and is read-only."
        )
    if is_version_archived_readonly(essay_id, db_path=validated_db):
        raise PermissionError("This completed essay version is archived and read-only.")
    verified = verify_sequence_backup(
        essay_id,
        snapshot_id,
        db_path=validated_db,
        expected_sha256=expected_sha256,
    )
    store = SequenceStore(essay_id, db_path=validated_db)
    store.restore_db_bytes(verified["sequence_db"])
    return {
        "ok": True,
        "essay_id": essay_id,
        "snapshot_id": verified["snapshot_id"],
        "sequence_db_sha256": verified["sequence_db_sha256"],
        "size_bytes": verified["size_bytes"],
    }
