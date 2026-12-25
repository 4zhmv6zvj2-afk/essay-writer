"""Tests for vNext project/sequence delete, archive/unarchive, local-path reuse, and symlink safety."""

from __future__ import annotations

import json
from pathlib import Path

from helpers import open_sequence

from essay_writer.install.first_run import MAC_DELIVERABLES_NAME, copy_deliverable_to_mac
from essay_writer.workspace.paths import (
    essay_dir,
    kb1_module_dir,
    kb1_sequence_dir,
    read_last_saved,
    sequence_dir,
    uploads_dir,
    write_last_saved,
)
from essay_writer.workspace.vnext_projects import (
    archive_module_direct,
    unarchive_module_direct,
    vnext_project_delete,
    vnext_upload_unassigned,
)

MODULE = "MOD1011AA"


def _two_sequences() -> None:
    open_sequence(MODULE)
    open_sequence(MODULE)
    write_last_saved(MODULE, 2)
    (sequence_dir(MODULE, 1) / "keep.txt").write_text("one\n", encoding="utf-8")
    (sequence_dir(MODULE, 2) / "drop.txt").write_text("two\n", encoding="utf-8")
    upload = uploads_dir(MODULE) / "paper.md"
    upload.parent.mkdir(parents=True, exist_ok=True)
    upload.write_text("shared\n", encoding="utf-8")
    brief = essay_dir(MODULE) / "brief.md"
    brief.write_text("brief\n", encoding="utf-8")
    note = kb1_module_dir(MODULE) / "module.md"
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text("module note\n", encoding="utf-8")
    seq_note = kb1_sequence_dir(MODULE, 2) / "note.md"
    seq_note.parent.mkdir(parents=True, exist_ok=True)
    seq_note.write_text("sequence note\n", encoding="utf-8")
    kept = kb1_sequence_dir(MODULE, 1) / "note.md"
    kept.parent.mkdir(parents=True, exist_ok=True)
    kept.write_text("kept note\n", encoding="utf-8")


def _paths(body: dict) -> set[Path]:
    return {Path(item).resolve() for item in body["local_files"]}


def _store_mac_copy(sequence: int, folder: Path, name: str, payload: bytes) -> Path:
    source = sequence_dir(MODULE, sequence) / "output" / name
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(payload)
    essay_id = f"{MODULE}-{sequence}"
    copied = copy_deliverable_to_mac(source, mac_dir=folder / essay_id)
    assert copied["copied"] is True
    return folder / essay_id / name


def test_sequence_delete_preview_and_save_leaves_sibling_and_module(workspace):
    _two_sequences()
    target = f"{MODULE}-2"
    draft = vnext_project_delete(MODULE, "preview", version=target)
    assert draft["ok"] is True
    assert draft["wrote"] is False
    assert draft["stored"] is False
    assert draft["scope"] == "sequence"
    assert draft["essay_id"] == target
    assert draft["target"] == target
    assert sequence_dir(MODULE, 2).is_dir()

    deleted = vnext_project_delete(MODULE, "save", version=target)
    assert deleted["ok"] is True
    assert deleted["deleted"] is True
    assert deleted["scope"] == "sequence"
    assert not sequence_dir(MODULE, 2).exists()
    assert not kb1_sequence_dir(MODULE, 2).exists()
    assert sequence_dir(MODULE, 1).is_dir()
    assert (sequence_dir(MODULE, 1) / "keep.txt").read_text(encoding="utf-8") == "one\n"
    assert (kb1_sequence_dir(MODULE, 1) / "note.md").is_file()
    assert (uploads_dir(MODULE) / "paper.md").is_file()
    assert (essay_dir(MODULE) / "brief.md").is_file()
    assert (kb1_module_dir(MODULE) / "module.md").is_file()
    assert read_last_saved(MODULE) in (None, 1)


def test_deleting_an_older_sequence_leaves_the_last_saved_pointer(workspace):
    _two_sequences()
    assert read_last_saved(MODULE) == 2
    draft = vnext_project_delete(MODULE, "preview", version=f"{MODULE}-1")
    assert draft["ok"] is True
    deleted = vnext_project_delete(
        MODULE, "save", version=f"{MODULE}-1", previewFingerprint=draft["previewFingerprint"]
    )
    assert deleted["deleted"] is True
    assert not sequence_dir(MODULE, 1).exists()
    assert sequence_dir(MODULE, 2).is_dir()
    assert read_last_saved(MODULE) == 2


def test_module_delete_removes_every_sequence(workspace):
    _two_sequences()
    draft = vnext_project_delete(MODULE, "preview")
    assert draft["ok"] is True
    assert draft["scope"] == "module"
    assert draft["versions"] == [f"{MODULE}-1", f"{MODULE}-2"]

    deleted = vnext_project_delete(MODULE, "save")
    assert deleted["deleted"] is True
    assert not essay_dir(MODULE).exists()
    assert not uploads_dir(MODULE).exists()
    assert not kb1_module_dir(MODULE).exists()


def test_sequence_delete_refuses_invalid_inputs_and_symlinks(workspace, tmp_path):
    _two_sequences()
    assert vnext_project_delete("bad module!", "preview")["ok"] is False
    assert vnext_project_delete(MODULE, "bad-step")["ok"] is False
    assert vnext_project_delete(MODULE, "preview", where="mars")["ok"] is False
    assert vnext_project_delete(MODULE, "preview", version="MOD1004AA-2")["ok"] is False
    assert vnext_project_delete(MODULE, "preview", version=f"{MODULE}-9")["ok"] is False
    assert vnext_project_delete("MOD9999ZZ", "preview")["ok"] is False
    assert vnext_project_delete(MODULE, "preview", where="local")["ok"] is False

    # Symlink local path refused on preview & save.
    real_doc = tmp_path / "real.docx"
    real_doc.write_bytes(b"real")
    sym_doc = tmp_path / "sym.docx"
    sym_doc.symlink_to(real_doc)
    refused_sym = vnext_project_delete(MODULE, "preview", where="local", localPaths=[str(sym_doc)])
    assert refused_sym["ok"] is False
    assert real_doc.is_file()

    # Non-deliverable extension refused.
    txt_file = tmp_path / "notes.txt"
    txt_file.write_text("keep", encoding="utf-8")
    assert (
        vnext_project_delete(MODULE, "preview", where="local", localPaths=[str(txt_file)])["ok"]
        is False
    )

    # Symlinked sequence folder refused without touching target.
    outside = tmp_path / "outside-seq"
    outside.mkdir()
    (outside / "keep.txt").write_text("precious", encoding="utf-8")
    seq3 = sequence_dir(MODULE, 3)
    seq3.symlink_to(outside)
    refused_dir = vnext_project_delete(MODULE, "save", version=f"{MODULE}-3")
    assert refused_dir["ok"] is False
    assert (outside / "keep.txt").is_file()


def test_sequence_both_reuses_saved_mac_path_and_explicit_local_paths_win(workspace, monkeypatch):
    _two_sequences()
    mac = workspace.parent / f"{workspace.name}-mac"
    mac.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(mac))
    saved = _store_mac_copy(2, mac, f"{MODULE}-2.docx", b"saved-copy")
    stray = mac / "notes.docx"
    stray.write_bytes(b"stray")
    record = json.loads(
        (sequence_dir(MODULE, 2) / MAC_DELIVERABLES_NAME).read_text(encoding="utf-8")
    )
    assert str(saved.resolve()) in record["paths"]

    draft = vnext_project_delete(MODULE, "preview", where="both", version=f"{MODULE}-2")
    assert draft["ok"] is True
    assert saved.resolve() in _paths(draft)
    assert stray.resolve() not in _paths(draft)
    assert saved.is_file()

    deleted = vnext_project_delete(MODULE, "save", where="both", version=f"{MODULE}-2")
    assert deleted["deleted"] is True
    assert deleted["deleted_local"] is True
    assert not saved.exists()
    assert stray.is_file()

    # Explicit localPaths win over remembered paths.
    saved1 = _store_mac_copy(1, mac, f"{MODULE}-1.docx", b"saved-1")
    named = mac / "named.docx"
    named.write_bytes(b"named")
    draft_named = vnext_project_delete(
        MODULE, "preview", where="both", version=f"{MODULE}-1", localPaths=[str(named)]
    )
    assert _paths(draft_named) == {named.resolve()}
    deleted_named = vnext_project_delete(
        MODULE, "save", where="both", version=f"{MODULE}-1", localPaths=[str(named)]
    )
    assert deleted_named["deleted_local"] is True
    assert not named.exists()
    assert saved1.is_file()


def test_archive_unarchive_and_unassigned_upload(workspace, tmp_path):
    _two_sequences()
    arch = archive_module_direct(MODULE)
    assert arch["ok"] is True
    assert arch["archived"] is True
    assert archive_module_direct("MOD9999ZZ")["ok"] is False

    unarch = unarchive_module_direct(MODULE)
    assert unarch["ok"] is True
    assert unarch["archived"] is False
    assert unarchive_module_direct("MOD9999ZZ")["ok"] is False

    # Unassigned upload helper files a plain loose/ file into uploads/<module>/ and refuses traversal/symlinks.
    loose = workspace / "loose"
    loose.mkdir(parents=True, exist_ok=True)
    src_file = loose / "lecture.md"
    src_file.write_text("# Notes\n", encoding="utf-8")
    prev_up = vnext_upload_unassigned("lecture.md", "preview", module=MODULE)
    assert prev_up["ok"] is True
    assert prev_up["wrote"] is False
    saved_up = vnext_upload_unassigned("lecture.md", "save", module=MODULE)
    assert saved_up["ok"] is True
    assert (uploads_dir(MODULE) / "lecture.md").is_file()
    assert vnext_upload_unassigned("../escape.md", "preview", module=MODULE)["ok"] is False
    sym = loose / "sym.md"
    sym.symlink_to(tmp_path / "outside.md")
    assert vnext_upload_unassigned("sym.md", "preview", module=MODULE)["ok"] is False


def test_tx_snapshots_refuse_symlink_ancestors_and_prune_ntfs_junctions(
    tmp_path: Path, monkeypatch
) -> None:
    from essay_writer.mcp import tx_snapshots

    outside = tmp_path / "outside"
    outside.mkdir()
    secret = outside / "secret.txt"
    secret.write_text("secret\n", encoding="utf-8")

    # 1. _local_files_digest_entries marks symlinked ancestor and junctions without hashing.
    sym_dir = tmp_path / "sym-parent"
    sym_dir.symlink_to(outside, target_is_directory=True)
    via_ancestor = sym_dir / "secret.txt"
    anc_entries = tx_snapshots._local_files_digest_entries([str(via_ancestor)])
    assert anc_entries == [{"path": str(via_ancestor), "symlink": True, "target": "ancestor"}]

    junc_file = tmp_path / "junc-file.txt"
    junc_file.write_text("x\n", encoding="utf-8")
    real_is_junction = getattr(Path, "is_junction", None)
    monkeypatch.setattr(
        Path,
        "is_junction",
        lambda self: (
            True
            if self == junc_file
            else (bool(real_is_junction(self)) if callable(real_is_junction) else False)
        ),
        raising=False,
    )
    junc_entries = tx_snapshots._local_files_digest_entries([str(junc_file)])
    assert len(junc_entries) == 1
    assert junc_entries[0]["symlink"] is True
    assert "sha256" not in junc_entries[0]

    # 2. _tree_digest_entries treats NTFS junction directories as links and prunes descent.
    root = tmp_path / "tree"
    root.mkdir()
    (root / "real.txt").write_text("ok\n", encoding="utf-8")
    junc_subdir = root / "linked-dir"
    junc_subdir.mkdir()
    (junc_subdir / "hidden.txt").write_text("should-not-descend\n", encoding="utf-8")

    monkeypatch.setattr(
        Path,
        "is_junction",
        lambda self: (
            True
            if self == junc_subdir
            else (bool(real_is_junction(self)) if callable(real_is_junction) else False)
        ),
        raising=False,
    )
    tree_entries = tx_snapshots._tree_digest_entries(root, tmp_path)
    by_path = {entry["path"]: entry for entry in tree_entries}
    assert "real.txt" in by_path
    assert by_path["linked-dir"]["symlink"] is True
    assert "linked-dir/hidden.txt" not in by_path
