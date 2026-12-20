"""Pack backup and restore. Stable ids: AC1–AC6."""

from __future__ import annotations

import json
from pathlib import Path

from helpers import open_sequence

from essay_writer.diagnostics.debug_log import essay_debug_wipe
from essay_writer.diagnostics.pack_backup import (
    backups_dir,
    create_sequence_backup,
    list_sequence_backups,
    restore_sequence_backup,
    verify_sequence_backup,
)
from essay_writer.install.first_run import main as first_run_main
from essay_writer.install.mac_handoff import STAGE_DELIVERABLES as _STAGE_DELIVERABLES
from essay_writer.store.sequence_db import SEQUENCE_DB_NAME, SequenceStore, sequence_db_path
from essay_writer.workspace.paths import work_dir


def _output(seq: str) -> Path:
    return work_dir(seq) / "output"


def _snapshots(seq: str) -> list[Path]:
    root = backups_dir(seq)
    if not root.is_dir():
        return []
    return sorted(
        path for path in root.iterdir() if path.is_dir() and not path.name.startswith(".")
    )


def test_ac5_wipe_and_copy_to_mac_leave_backups_additive(workspace, tmp_path, monkeypatch):
    """AC5. Wipe and --copy-to-mac stay on their existing paths. The snapshot remains."""
    seq = open_sequence()
    SequenceStore(seq).initialize()
    create_sequence_backup(seq)
    snap = _snapshots(seq)[0]
    db_bytes = (snap / SEQUENCE_DB_NAME).read_bytes()
    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    log = workspace / "debug.log"
    log.write_text("operator line\n", encoding="utf-8")
    wiped = essay_debug_wipe("delete the logs")
    assert wiped["ok"] is True
    assert not log.exists()
    assert (snap / SEQUENCE_DB_NAME).read_bytes() == db_bytes

    mac = tmp_path / "mac"
    mac.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(mac))
    output = _output(seq)
    output.mkdir(parents=True, exist_ok=True)
    (output / "annotation.docx").write_bytes(b"ann-bytes")
    code = first_run_main(["--copy-to-mac", str(output)])
    assert code == 0
    copied = list(mac.rglob("*"))
    assert any(path.name == "annotation.docx" for path in copied)
    assert all(path.name != "backups" for path in copied)
    assert all("pack.json" not in path.name for path in copied)
    assert (snap / SEQUENCE_DB_NAME).read_bytes() == db_bytes
    assert _STAGE_DELIVERABLES == (
        "annotation.docx",
        "download-list.docx",
        "papers.zip",
        "critical-reviews.zip",
    )


def test_backup_and_restore_refuse_legacy_archived_and_symlinks(
    workspace: Path, tmp_path: Path
) -> None:
    import pytest

    # 1. Folder without sequence.db raises FileNotFoundError and stays untouched on create_sequence_backup
    legacy_seq = open_sequence()
    legacy_dir = work_dir(legacy_seq)
    (legacy_dir / "state.json").write_text('{"essay_id": "MOD1004AA-1"}\n', encoding="utf-8")
    before = {
        p.relative_to(legacy_dir).as_posix(): p.read_bytes()
        for p in legacy_dir.rglob("*")
        if p.is_file()
    }
    with pytest.raises(FileNotFoundError):
        create_sequence_backup(legacy_seq)
    after = {
        p.relative_to(legacy_dir).as_posix(): p.read_bytes()
        for p in legacy_dir.rglob("*")
        if p.is_file()
    }
    assert after == before

    # 2. Archived vNext version refused untouched on create_sequence_backup and restore_sequence_backup
    arch_seq = open_sequence()
    arch_store = SequenceStore(arch_seq)
    arch_store.initialize()
    arch_snap = create_sequence_backup(arch_seq)
    arch_store.mark_version_archived("a" * 64)
    arch_dir = work_dir(arch_seq)
    arch_before = {
        p.relative_to(arch_dir).as_posix(): p.read_bytes()
        for p in arch_dir.rglob("*")
        if p.is_file()
    }
    with pytest.raises(PermissionError):
        create_sequence_backup(arch_seq, db_path=sequence_db_path(arch_seq))
    with pytest.raises(PermissionError):
        restore_sequence_backup(arch_seq, arch_snap["snapshot_id"])
    arch_after = {
        p.relative_to(arch_dir).as_posix(): p.read_bytes()
        for p in arch_dir.rglob("*")
        if p.is_file()
    }
    assert arch_after == arch_before


def test_verify_sequence_backup_strict_sha_integrity_and_unified_root(
    workspace: Path, tmp_path: Path
) -> None:
    import pytest

    seq = open_sequence()
    store = SequenceStore(seq)
    store.initialize()
    store.set_meta("marker", "ok")

    # Passing explicit db_path stores under backups_dir(seq), not versions/<n>/backups/
    created = create_sequence_backup(seq, db_path=sequence_db_path(seq))
    assert not (work_dir(seq) / "backups").exists()
    assert created["snapshot_id"] in list_sequence_backups(seq)
    assert created["snapshot_id"] in list_sequence_backups(seq, db_path=sequence_db_path(seq))
    assert (
        verify_sequence_backup(seq, created["snapshot_id"])["sequence_db_sha256"]
        == created["sequence_db_sha256"]
    )

    # Symlink db_path pointing to real sequence.db must be refused
    sym_dir = tmp_path / "sym_db"
    sym_dir.mkdir()
    sym_db = sym_dir / SEQUENCE_DB_NAME
    sym_db.symlink_to(sequence_db_path(seq))
    with pytest.raises(ValueError, match="symbolic link"):
        list_sequence_backups(seq, db_path=sym_db)

    # Missing sequence_db_sha256 in sequence_db_v1 manifest refused
    snap_dir = backups_dir(seq) / created["snapshot_id"]
    man_path = snap_dir / "manifest.json"
    man = json.loads(man_path.read_text(encoding="utf-8"))
    man.pop("sequence_db_sha256", None)
    man_path.write_text(json.dumps(man), encoding="utf-8")
    with pytest.raises(ValueError, match="SHA-256"):
        verify_sequence_backup(seq, created["snapshot_id"])

    # Corrupt trailing B-tree page with matching SHA-256 still refused by PRAGMA quick_check
    corrupt = bytearray((snap_dir / SEQUENCE_DB_NAME).read_bytes())
    corrupt[-4096:] = b"\xff" * 4096
    (snap_dir / SEQUENCE_DB_NAME).write_bytes(bytes(corrupt))
    man["sequence_db_sha256"] = __import__("hashlib").sha256(bytes(corrupt)).hexdigest()
    man_path.write_text(json.dumps(man), encoding="utf-8")
    with pytest.raises(ValueError, match="corrupted"):
        verify_sequence_backup(seq, created["snapshot_id"])
    with pytest.raises(ValueError, match="corrupted"):
        restore_sequence_backup(seq, created["snapshot_id"])

    # Symlinked manifest.json and symlinked sequence.db inside snapshot must be rejected
    sym_snap = create_sequence_backup(seq)
    sym_snap_dir = backups_dir(seq) / sym_snap["snapshot_id"]
    orig_man = sym_snap_dir / "manifest.json"
    orig_db = sym_snap_dir / SEQUENCE_DB_NAME
    ext_man = tmp_path / "ext_manifest.json"
    ext_db = tmp_path / "ext_sequence.db"
    ext_man.write_bytes(orig_man.read_bytes())
    ext_db.write_bytes(orig_db.read_bytes())

    orig_man.unlink()
    orig_man.symlink_to(ext_man)
    with pytest.raises(ValueError, match="damaged"):
        verify_sequence_backup(seq, sym_snap["snapshot_id"])
    orig_man.unlink()
    orig_man.write_bytes(ext_man.read_bytes())

    orig_db.unlink()
    orig_db.symlink_to(ext_db)
    with pytest.raises(ValueError, match="damaged"):
        verify_sequence_backup(seq, sym_snap["snapshot_id"])

    # FIFO manifest.json and FIFO sequence.db inside snapshot must be rejected without blocking
    import os

    if hasattr(os, "mkfifo"):
        orig_db.unlink()
        orig_db.write_bytes(ext_db.read_bytes())

        orig_man.unlink()
        os.mkfifo(orig_man)
        with pytest.raises(ValueError, match="damaged"):
            verify_sequence_backup(seq, sym_snap["snapshot_id"])
        orig_man.unlink()
        orig_man.write_bytes(ext_man.read_bytes())

        orig_db.unlink()
        os.mkfifo(orig_db)
        with pytest.raises(ValueError, match=r"damaged|could not be read"):
            verify_sequence_backup(seq, sym_snap["snapshot_id"])
