"""Pack backup and restore. Stable ids: AC1–AC6."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from helpers import ESSAY, marker_pack, open_sequence

from essay_writer.diagnostics.debug_log import essay_debug_wipe
from essay_writer.diagnostics.pack_backup import (
    backups_dir,
    create_sequence_backup,
    essay_pack_restore,
    list_sequence_backups,
    restore_sequence_backup,
    snapshot_after_pack_validate,
    snapshot_after_stage_save,
    verify_sequence_backup,
)
from essay_writer.install.first_run import main as first_run_main
from essay_writer.install.mac_handoff import STAGE_DELIVERABLES as _STAGE_DELIVERABLES
from essay_writer.store.sequence_db import SEQUENCE_DB_NAME, SequenceStore, sequence_db_path
from essay_writer.word.draft_from_review import stored_critical_reviews
from essay_writer.workspace.paths import work_dir
from essay_writer.workspace.state import load_state, save_state

REVIEW_A = "Alpha critical note stays on the sequence.\n"
REVIEW_B = "Beta critical note stays on the sequence.\n"
ANNOTATION = (
    json.dumps(
        {"sources": [{"id": "src-1", "annotation": "Kept annotation note."}]},
        indent=2,
    )
    + "\n"
)
LOOK = "Saved from the brief."
PACK_ONLY_A = "Alpha note stays in the pack.\n"
PACK_ONLY_B = "Beta note stays in the pack.\n"


def _output(seq: str) -> Path:
    return work_dir(seq) / "output"


def _snapshots(seq: str) -> list[Path]:
    root = backups_dir(seq)
    if not root.is_dir():
        return []
    return sorted(
        path for path in root.iterdir() if path.is_dir() and not path.name.startswith(".")
    )


def _plant_reports(seq: str) -> None:
    output = _output(seq)
    reviews = output / "reviews"
    reviews.mkdir(parents=True)
    (reviews / "paper-a.md").write_text(REVIEW_A, encoding="utf-8")
    (reviews / "paper-b.md").write_text(REVIEW_B, encoding="utf-8")
    (output / "annotation-report.json").write_text(ANNOTATION, encoding="utf-8")


def _review_map(seq: str) -> dict[str, str]:
    return {row["paper_id"]: row["markdown"] for row in stored_critical_reviews(seq)}


def test_stage_save_snapshots_pack_annotation_and_reviews(workspace):
    """AC1. snapshot_after_stage_save writes pack JSON, and the report and reviews when they exist."""
    seq = open_sequence()
    assert _snapshots(seq) == []
    _plant_reports(seq)
    snap_info = snapshot_after_stage_save(seq, "1", LOOK)
    assert snap_info is not None
    snaps = _snapshots(seq)
    assert len(snaps) == 1
    snap = snaps[0]
    assert snap.parent.name == seq
    assert snap.parent.parent.name == "backups"
    pack_body = json.loads((snap / "pack.json").read_text(encoding="utf-8"))
    assert pack_body["essay_id"] == seq
    assert pack_body["stage"] == "1"
    assert {row["paper_id"]: row["markdown"] for row in pack_body["critical_reviews"]} == {
        "paper-a": REVIEW_A,
        "paper-b": REVIEW_B,
    }
    assert (snap / "annotation-report.json").read_text(encoding="utf-8") == ANNOTATION
    assert (snap / "reviews" / "paper-a.md").read_text(encoding="utf-8") == REVIEW_A
    assert (snap / "reviews" / "paper-b.md").read_text(encoding="utf-8") == REVIEW_B
    manifest = json.loads((snap / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["reason"] == "stage-save"
    assert manifest["reviews"] == ["reviews/paper-a.md", "reviews/paper-b.md"]
    assert manifest["annotation_report"] == "annotation-report.json"


def test_pack_validate_snapshots_same_shape(workspace):
    """AC2. snapshot_after_pack_validate writes the same snapshot shape."""
    seq = open_sequence()
    _plant_reports(seq)
    body = marker_pack()
    snap_info = snapshot_after_pack_validate(seq, body)
    assert snap_info is not None
    snaps = _snapshots(seq)
    assert len(snaps) == 1
    snap = snaps[0]
    assert snap.parent.name == seq
    assert snap.parent.parent.name == "backups"
    pack_body = json.loads((snap / "pack.json").read_text(encoding="utf-8"))
    assert pack_body["essay_id"] == ESSAY
    assert pack_body["title"] == body["title"]
    assert {row["paper_id"]: row["markdown"] for row in pack_body["critical_reviews"]} == {
        "paper-a": REVIEW_A,
        "paper-b": REVIEW_B,
    }
    assert (snap / "annotation-report.json").read_text(encoding="utf-8") == ANNOTATION
    assert (snap / "reviews" / "paper-a.md").read_bytes() == REVIEW_A.encode("utf-8")
    assert (snap / "reviews" / "paper-b.md").read_bytes() == REVIEW_B.encode("utf-8")
    manifest = json.loads((snap / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["reason"] == "pack-validate"
    assert manifest["annotation_report"] == "annotation-report.json"
    assert manifest["reviews"] == ["reviews/paper-a.md", "reviews/paper-b.md"]


def test_ac3_pack_restore_puts_reviews_and_pack_back(workspace):
    """AC3. essay_pack_restore puts a chosen snapshot back, including reviews held only in draft JSON."""
    seq = open_sequence()
    SequenceStore(seq).initialize()
    _plant_reports(seq)
    snapshot_after_stage_save(seq, "1", LOOK)
    snap = _snapshots(seq)[0]
    shutil.rmtree(_output(seq) / "reviews")
    (_output(seq) / "annotation-report.json").unlink()
    state = load_state(seq)
    state["saved_pack"] = None
    save_state(seq, state)
    assert stored_critical_reviews(seq) == []
    preview = essay_pack_restore(seq, snap.name, "preview")
    assert preview["ok"] is True, preview
    assert preview["wrote"] is False
    assert preview["stored"] is False
    assert stored_critical_reviews(seq) == []
    restored = essay_pack_restore(seq, snap.name, "save")
    assert restored["ok"] is True, restored
    assert restored["stored"] is True
    assert restored["pack_restored"] is True
    assert restored["reviews"] == ["paper-a", "paper-b"]
    assert _review_map(seq) == {"paper-a": REVIEW_A, "paper-b": REVIEW_B}
    assert (_output(seq) / "annotation-report.json").read_text(encoding="utf-8") == ANNOTATION
    saved_pack = load_state(seq)["saved_pack"]
    assert saved_pack["essay_id"] == seq
    assert {row["paper_id"]: row["markdown"] for row in saved_pack["critical_reviews"]} == {
        "paper-a": REVIEW_A,
        "paper-b": REVIEW_B,
    }

    shutil.rmtree(_output(seq) / "reviews")
    state = load_state(seq)
    state["saved_pack"] = {
        "essay_id": seq,
        "title": "Pack holds the reviews",
        "sections": [{"heading": "Introduction", "body": "Draft body."}],
        "critical_reviews": [
            {"paper_id": "alpha", "markdown": PACK_ONLY_A},
            {"paper_id": "beta", "markdown": PACK_ONLY_B},
        ],
    }
    save_state(seq, state)
    snapshot_after_stage_save(seq, "2", LOOK)
    pack_snap = _snapshots(seq)[-1]
    manifest = json.loads((pack_snap / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["reviews"] == []
    assert not (pack_snap / "reviews").exists()
    held = json.loads((pack_snap / "pack.json").read_text(encoding="utf-8"))
    assert [row["paper_id"] for row in held["critical_reviews"]] == ["alpha", "beta"]
    state = load_state(seq)
    state["saved_pack"] = None
    save_state(seq, state)
    again = essay_pack_restore(seq, pack_snap.name, "preview")
    assert again["wrote"] is False
    put_back = essay_pack_restore(seq, pack_snap.name, "save")
    assert put_back["stored"] is True, put_back
    assert put_back["reviews"] == ["alpha", "beta"]
    assert _review_map(seq) == {"alpha": PACK_ONLY_A, "beta": PACK_ONLY_B}
    assert load_state(seq)["saved_pack"]["title"] == "Pack holds the reviews"
    names = sorted(path.name for path in (_output(seq) / "reviews").glob("*.md"))
    assert names == ["alpha.md", "beta.md"]


def test_ac4_restore_refuses_missing_and_corrupt_without_inventing(workspace):
    """AC4. A missing or damaged snapshot is refused and no review file is created."""
    seq = open_sequence()
    missing = essay_pack_restore(seq, "no-such-snapshot", "preview")
    assert missing["ok"] is False
    assert missing["refused"] == "snapshot-missing"
    assert missing["wrote"] is False
    assert missing["stored"] is False
    assert not (_output(seq) / "reviews").exists()
    escaped = essay_pack_restore(seq, "../secrets", "preview")
    assert escaped["refused"] == "snapshot-missing"
    assert escaped["wrote"] is False
    assert not (_output(seq) / "reviews").exists()

    sentinel = _output(seq) / "reviews" / "keep-me.md"
    sentinel.parent.mkdir(parents=True)
    sentinel.write_text("Keep this review.\n", encoding="utf-8")
    root = backups_dir(seq)
    damaged = root / "damaged-pack"
    damaged.mkdir(parents=True)
    manifest = {
        "essay_id": seq,
        "snapshot_id": "damaged-pack",
        "reason": "stage-save",
        "stage": "1",
        "created_at": "2026-01-01T00:00:00+00:00",
        "pack": "pack.json",
        "annotation_report": None,
        "reviews": [],
    }
    (damaged / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (damaged / "pack.json").write_text("{not json", encoding="utf-8")
    broken = essay_pack_restore(seq, "damaged-pack", "preview")
    assert broken["ok"] is False
    assert broken["refused"] == "snapshot-corrupt"
    assert broken["wrote"] is False
    assert broken["stored"] is False
    assert sentinel.read_text(encoding="utf-8") == "Keep this review.\n"
    assert sorted(path.name for path in sentinel.parent.glob("*.md")) == ["keep-me.md"]

    partial = root / "partial-reviews"
    partial.mkdir()
    partial_manifest = dict(manifest)
    partial_manifest["snapshot_id"] = "partial-reviews"
    (partial / "manifest.json").write_text(json.dumps(partial_manifest), encoding="utf-8")
    (partial / "pack.json").write_text(
        json.dumps(
            {
                "essay_id": seq,
                "critical_reviews": [{"paper_id": "alpha"}],
            }
        ),
        encoding="utf-8",
    )
    invented = essay_pack_restore(seq, "partial-reviews", "save")
    assert invented["ok"] is False
    assert invented["refused"] == "snapshot-corrupt"
    assert invented["wrote"] is False
    assert not (sentinel.parent / "alpha.md").exists()
    assert sentinel.read_text(encoding="utf-8") == "Keep this review.\n"
    assert load_state(seq).get("saved_pack") in (None, {})


def test_ac5_wipe_and_copy_to_mac_leave_backups_additive(workspace, tmp_path, monkeypatch):
    """AC5. Wipe and --copy-to-mac stay on their existing paths. The snapshot remains."""
    seq = open_sequence()
    _plant_reports(seq)
    snapshot_after_stage_save(seq, "1", LOOK)
    snap = _snapshots(seq)[0]
    pack_bytes = (snap / "pack.json").read_bytes()
    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    log = workspace / "debug.log"
    log.write_text("operator line\n", encoding="utf-8")
    wiped = essay_debug_wipe("delete the logs")
    assert wiped["ok"] is True
    assert not log.exists()
    assert (snap / "pack.json").read_bytes() == pack_bytes

    mac = tmp_path / "mac"
    mac.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(mac))
    output = _output(seq)
    (output / "annotation.docx").write_bytes(b"ann-bytes")
    code = first_run_main(["--copy-to-mac", str(output)])
    assert code == 0
    copied = list(mac.rglob("*"))
    assert any(path.name == "annotation.docx" for path in copied)
    assert all(path.name != "backups" for path in copied)
    assert all("pack.json" not in path.name for path in copied)
    assert (snap / "pack.json").read_bytes() == pack_bytes
    assert _STAGE_DELIVERABLES == (
        "annotation.docx",
        "download-list.docx",
        "papers.zip",
        "critical-reviews.zip",
    )


def test_ac6_single_snapshot_owner():
    """AC6. Snapshot helpers live solely in diagnostics.pack_backup."""
    assert snapshot_after_stage_save.__module__ == "essay_writer.diagnostics.pack_backup"
    assert snapshot_after_pack_validate.__module__ == "essay_writer.diagnostics.pack_backup"
    assert essay_pack_restore.__module__ == "essay_writer.diagnostics.pack_backup"


def test_stage_save_restore_does_not_poison_saved_pack(workspace):
    """Restoring a sectionless stage-save snapshot keeps an existing real saved_pack clean."""
    seq = open_sequence()
    SequenceStore(seq).initialize()
    _plant_reports(seq)
    snapshot_after_stage_save(seq, "1", LOOK)
    snap = _snapshots(seq)[0]

    real_pack = {
        "essay_id": seq,
        "title": "Real validated draft",
        "sections": [{"heading": "Introduction", "body": "Substantive argument body."}],
    }
    state = load_state(seq)
    state["saved_pack"] = real_pack
    save_state(seq, state)

    shutil.rmtree(_output(seq) / "reviews")
    prev = essay_pack_restore(seq, snap.name, "preview")
    assert prev["ok"] is True, prev
    restored = essay_pack_restore(seq, snap.name, "save")
    assert restored["ok"] is True, restored
    assert _review_map(seq) == {"paper-a": REVIEW_A, "paper-b": REVIEW_B}
    assert load_state(seq)["saved_pack"] == real_pack


def test_backup_and_restore_refuse_legacy_archived_and_symlinks(
    workspace: Path, tmp_path: Path
) -> None:
    import pytest

    # 1. Legacy 0.9.x folder refused untouched on essay_pack_restore and create_sequence_backup
    legacy_seq = open_sequence()
    legacy_dir = work_dir(legacy_seq)
    (legacy_dir / "state.json").write_text('{"essay_id": "MOD1004AA-1"}\n', encoding="utf-8")
    snap = snapshot_after_stage_save(legacy_seq, "1", "legacy")
    before = {
        p.relative_to(legacy_dir).as_posix(): p.read_bytes()
        for p in legacy_dir.rglob("*")
        if p.is_file()
    }
    assert essay_pack_restore(legacy_seq, snap["snapshot_id"], "preview")["ok"] is False
    assert essay_pack_restore(legacy_seq, snap["snapshot_id"], "save")["ok"] is False
    with pytest.raises(PermissionError):
        create_sequence_backup(legacy_seq)
    after = {
        p.relative_to(legacy_dir).as_posix(): p.read_bytes()
        for p in legacy_dir.rglob("*")
        if p.is_file()
    }
    assert after == before

    # 2. Archived vNext version refused untouched on restore and create_sequence_backup(db_path=...)
    arch_seq = open_sequence()
    arch_store = SequenceStore(arch_seq)
    arch_store.initialize()
    _plant_reports(arch_seq)
    arch_snap = snapshot_after_stage_save(arch_seq, "5", "arch")
    arch_store.mark_version_archived("a" * 64)
    arch_dir = work_dir(arch_seq)
    arch_before = {
        p.relative_to(arch_dir).as_posix(): p.read_bytes()
        for p in arch_dir.rglob("*")
        if p.is_file()
    }
    assert essay_pack_restore(arch_seq, arch_snap["snapshot_id"], "preview")["ok"] is False
    assert essay_pack_restore(arch_seq, arch_snap["snapshot_id"], "save")["ok"] is False
    with pytest.raises(PermissionError):
        create_sequence_backup(arch_seq, db_path=sequence_db_path(arch_seq))
    arch_after = {
        p.relative_to(arch_dir).as_posix(): p.read_bytes()
        for p in arch_dir.rglob("*")
        if p.is_file()
    }
    assert arch_after == arch_before

    # 3. Symlinked review & annotation files are never copied into snapshots
    sym_seq = open_sequence()
    SequenceStore(sym_seq).initialize()
    secret = tmp_path / "outside_secret.txt"
    secret.write_text("SECRET_OUTSIDE_CONTENT\n", encoding="utf-8")
    out_dir = _output(sym_seq)
    (out_dir / "reviews").mkdir(parents=True)
    (out_dir / "reviews" / "S1.md").symlink_to(secret)
    (out_dir / "annotation-report.json").symlink_to(secret)
    sym_snap = snapshot_after_stage_save(sym_seq, "5", "sym-test")
    snap_dir = backups_dir(sym_seq) / sym_snap["snapshot_id"]
    assert not (snap_dir / "reviews" / "S1.md").exists()
    assert not (snap_dir / "annotation-report.json").exists()
    assert "SECRET_OUTSIDE_CONTENT" not in (snap_dir / "pack.json").read_text(encoding="utf-8")

    # 4. Symlinked output/ refused during restore
    outside = tmp_path / "outside_out"
    outside.mkdir()
    shutil.rmtree(out_dir)
    out_dir.symlink_to(outside, target_is_directory=True)
    assert essay_pack_restore(sym_seq, sym_snap["snapshot_id"], "preview")["ok"] is False
    assert essay_pack_restore(sym_seq, sym_snap["snapshot_id"], "save")["ok"] is False
    assert list(outside.iterdir()) == []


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
