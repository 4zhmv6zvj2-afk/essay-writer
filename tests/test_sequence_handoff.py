"""Tests for Confirm-gated portable sequence handoff (`essay_handoff`)."""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from pathlib import Path
from typing import Any

import pytest
from helpers import ESSAY, OTHER, open_sequence, write_upload

from essay_writer import __version__
from essay_writer.install.antigravity_plugin import render_plugin_rules
from essay_writer.mcp.server_vnext import (
    REVIEWER_TOOL_NAMES,
    WRITER_TOOL_NAMES,
    dispatch_writer_tool,
)
from essay_writer.workspace import fingerprint, sequence_handoff
from essay_writer.workspace.confirm import NO_MATCHING_DRAFT
from essay_writer.workspace.sequence_handoff import (
    HANDOFF_FORMAT,
    HANDOFF_VERSION,
    MAX_ARCHIVE_BYTES,
    MAX_ARCHIVE_FILES,
    TOOL,
    essay_handoff,
)
from essay_writer.workspace.state import load_state

REPO = Path(__file__).resolve().parents[1]


def _seed_sequence(root: Path, essay_id: str = "MOD1004AA-1") -> Path:
    module, _, num = essay_id.rpartition("-")
    seq_dir = root / "Essay-writer" / module / "versions" / num
    (seq_dir / "tracking").mkdir(parents=True, exist_ok=True)
    (seq_dir / "output").mkdir(parents=True, exist_ok=True)
    (seq_dir / "state.json").write_text(
        json.dumps(
            {
                "essay_id": essay_id,
                "sequence": int(num),
                "sequence_id": essay_id,
                "research": {"summary": True},
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (seq_dir / "tracking" / "stage.json").write_text(
        json.dumps({"current": "5", "saved": ["1", "2", "3", "4a", "4b"]}, indent=2) + "\n",
        encoding="utf-8",
    )
    (seq_dir / "tracking" / "01.md").write_text(
        "# Stage 1\nApproved brief notes.\n", encoding="utf-8"
    )
    (seq_dir / "sources.json").write_text(
        json.dumps([{"id": "S1", "title": "Sample Study", "year": 2024}], indent=2) + "\n",
        encoding="utf-8",
    )
    mod_dir = root / "Essay-writer" / module
    (mod_dir / "brief.md").write_text("# Assignment Brief\nWrite 2000 words.\n", encoding="utf-8")
    (mod_dir / "kb1").mkdir(parents=True, exist_ok=True)
    (mod_dir / "kb1" / "notes.md").write_text("Module KB1 note.\n", encoding="utf-8")
    (mod_dir / "last-saved.json").write_text(
        json.dumps({"sequence": int(num), "sequence_id": essay_id}, indent=2) + "\n",
        encoding="utf-8",
    )

    uploads = root / "uploads" / module
    uploads.mkdir(parents=True, exist_ok=True)
    (uploads / "paper.pdf").write_bytes(b"%PDF-1.4\n%fake-pdf\n")

    kb1 = root / "KB1" / module
    kb1.mkdir(parents=True, exist_ok=True)
    (kb1 / "ref.md").write_text("External KB1 note.\n", encoding="utf-8")
    return seq_dir


def _build_handoff_zip(
    dest: Path,
    entries: dict[str, bytes],
    *,
    manifest: dict | None = None,
    symlink_entries: tuple[str, ...] = (),
    stage: str = "5",
) -> Path:
    file_records = []
    for arcname in sorted(entries):
        data = entries[arcname]
        file_records.append(
            {
                "arcname": arcname,
                "sha256": hashlib.sha256(data).hexdigest(),
                "bytes": len(data),
            }
        )
    if manifest is None:
        manifest = {
            "format": HANDOFF_FORMAT,
            "format_version": HANDOFF_VERSION,
            "essay_id": "MOD1004AA-1",
            "module": "MOD1004AA",
            "sequence": 1,
            "exported_at": "2026-12-10T00:00:00+00:00",
            "package_version": __version__,
            "stage": stage,
            "files": file_records,
        }
    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", json.dumps(manifest, indent=2) + "\n")
        for arcname in sorted(entries):
            archive.writestr(arcname, entries[arcname])
        for sym_name in symlink_entries:
            info = zipfile.ZipInfo(sym_name)
            info.create_system = 3
            info.external_attr = (0o120777) << 16
            archive.writestr(info, b"/etc/passwd")
    return dest


def test_invalid_action_and_step_refuse_cleanly(tmp_path, monkeypatch):
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(tmp_path))
    assert TOOL == "essay_handoff"
    assert MAX_ARCHIVE_FILES == 2_000
    assert MAX_ARCHIVE_BYTES == 512 * 1024 * 1024

    for bad_action in ("sync", "", None):
        res = essay_handoff(bad_action, step="preview", essay_id="MOD1004AA-1")  # type: ignore[arg-type]
        assert res["ok"] is False
        assert res["wrote"] is False
        assert res["stored"] is False
        assert res["refused"] == "handoff"

    missing_step = essay_handoff("export", step=None, essay_id="MOD1004AA-1")
    assert missing_step["ok"] is False
    assert missing_step["refused"] == "preview"
    assert missing_step["wrote"] is False

    bad_step = essay_handoff("export", step="run", essay_id="MOD1004AA-1")
    assert bad_step["ok"] is False
    assert bad_step["refused"] == "preview"
    assert bad_step["wrote"] is False


def test_export_validation_confirm_exclusions_and_mac_copy(tmp_path, monkeypatch):
    root = tmp_path / "ws"
    root.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(root))
    seq_dir = _seed_sequence(root, "MOD1004AA-1")

    # Excluded entries: hidden files, symlink, setup.json, setup.secrets.json, prior *-handoff.zip.
    (seq_dir / ".hidden-note").write_text("secret\n", encoding="utf-8")
    (seq_dir / "setup.json").write_text("{}\n", encoding="utf-8")
    (seq_dir / "setup.secrets.json").write_text("{}\n", encoding="utf-8")
    (seq_dir / "output" / "MOD1004AA-1-handoff.zip").write_bytes(b"old-zip")
    sym = seq_dir / "link.txt"
    sym.symlink_to(seq_dir / "sources.json")
    (root / "uploads" / "MOD1004AA" / ".DS_Store").write_bytes(b"mac")

    # Bare module code, missing sequence, archived module refused.
    assert essay_handoff("export", step="preview", essay_id="MOD1004AA")["ok"] is False
    assert essay_handoff("export", step="preview", essay_id="MOD1004AA-9")["ok"] is False

    archived = root / "Essay-writer" / "MOD1004AA" / "archived.json"
    archived.write_text('{"archived": true}\n', encoding="utf-8")
    assert essay_handoff("export", step="preview", essay_id="MOD1004AA-1")["ok"] is False
    archived.unlink()

    # Save without preview refuses.
    no_draft = essay_handoff("export", step="save", essay_id="MOD1004AA-1")
    assert no_draft["ok"] is False
    assert no_draft["reason"] == NO_MATCHING_DRAFT

    # Preview writes no new zip (remove stale zip first to verify cleanly).
    (seq_dir / "output" / "MOD1004AA-1-handoff.zip").unlink()
    preview = essay_handoff("export", step="preview", essay_id="MOD1004AA-1")
    assert preview["ok"] is True
    assert preview["action"] == "export"
    assert preview["step"] == "preview"
    assert preview["wrote"] is False
    assert preview["stored"] is False
    assert preview["essay_id"] == "MOD1004AA-1"
    assert preview["module"] == "MOD1004AA"
    assert preview["stage"] == "5"
    assert preview["filename"] == "MOD1004AA-1-handoff.zip"
    assert preview["file_count"] == 8
    assert preview["total_bytes"] > 0
    assert isinstance(preview["digest"], str) and preview["digest"]
    assert isinstance(preview["next"], str) and preview["next"]
    assert not (seq_dir / "output" / "MOD1004AA-1-handoff.zip").exists()

    # Drift between preview and save refuses.
    (seq_dir / "tracking" / "01.md").write_text("# Stage 1\nEdited!\n", encoding="utf-8")
    drifted = essay_handoff("export", step="save", essay_id="MOD1004AA-1")
    assert drifted["ok"] is False
    assert drifted["wrote"] is False
    assert not (seq_dir / "output" / "MOD1004AA-1-handoff.zip").exists()

    # Fresh preview + save with Mac handoff folder configured.
    mac_dir = tmp_path / "mac-handoff"
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(mac_dir))
    preview2 = essay_handoff("export", step="preview", essay_id="MOD1004AA-1")
    assert preview2["ok"] is True
    saved = essay_handoff("export", step="save", essay_id="MOD1004AA-1")
    assert saved["ok"] is True
    assert saved["action"] == "export"
    assert saved["step"] == "save"
    assert saved["wrote"] is True
    assert saved["stored"] is True
    assert saved["essay_id"] == "MOD1004AA-1"
    assert saved["module"] == "MOD1004AA"
    assert saved["stage"] == "5"
    assert saved["filename"] == "MOD1004AA-1-handoff.zip"
    assert saved["path"] == "Essay-writer/MOD1004AA/versions/1/output/MOD1004AA-1-handoff.zip"
    assert saved["file_count"] == 8
    assert isinstance(saved["sha256"], str) and len(saved["sha256"]) == 64
    assert isinstance(saved["digest"], str) and saved["digest"]
    assert isinstance(saved["next"], str) and saved["next"]
    assert saved["mac_copy"]["copied"] is True
    mac_zip = mac_dir / "MOD1004AA" / "MOD1004AA-1" / "MOD1004AA-1-handoff.zip"
    assert mac_zip.is_file()

    # Verify archive contents and exclusions.
    target_zip = seq_dir / "output" / "MOD1004AA-1-handoff.zip"
    assert hashlib.sha256(target_zip.read_bytes()).hexdigest() == saved["sha256"]
    with zipfile.ZipFile(target_zip) as archive:
        names = set(archive.namelist())
        assert "manifest.json" in names
        assert not any(n.endswith((".hidden-note", ".DS_Store", "link.txt")) for n in names)
        assert not any(n.endswith(("setup.json", "setup.secrets.json")) for n in names)
        assert not any(n.endswith("-handoff.zip") for n in names)
        manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
        assert manifest["format"] == HANDOFF_FORMAT
        assert manifest["format_version"] == HANDOFF_VERSION
        assert manifest["essay_id"] == "MOD1004AA-1"
        assert manifest["module"] == "MOD1004AA"
        assert manifest["sequence"] == 1
        assert manifest["stage"] == "5"
        assert [item["arcname"] for item in manifest["files"]] == sorted(
            item["arcname"] for item in manifest["files"]
        )


def test_export_without_mac_folder_does_not_invent_documents(tmp_path, monkeypatch):
    root = tmp_path / "ws"
    root.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(root))
    monkeypatch.delenv("ESSAY_WRITER_MAC_DIR", raising=False)
    monkeypatch.setattr(
        "essay_writer.install.mac_handoff.visible_canonical_mac_handoff_dir", lambda: None
    )
    _seed_sequence(root, "MOD1004AA-1")

    assert essay_handoff("export", step="preview", essay_id="MOD1004AA-1")["ok"] is True
    saved = essay_handoff("export", step="save", essay_id="MOD1004AA-1")
    assert saved["ok"] is True
    assert saved["mac_copy"]["copied"] is False
    assert saved["mac_copy"]["reason"] == "mac-not-mounted"


def test_cross_workspace_export_then_import_and_collision_remap(tmp_path, monkeypatch):
    ws_a = tmp_path / "ws-a"
    ws_b = tmp_path / "ws-b"
    ws_a.mkdir()
    ws_b.mkdir()
    monkeypatch.delenv("ESSAY_WRITER_MAC_DIR", raising=False)
    monkeypatch.setattr(
        "essay_writer.install.mac_handoff.visible_canonical_mac_handoff_dir", lambda: None
    )

    # Export from workspace A.
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(ws_a))
    _seed_sequence(ws_a, "MOD1004AA-1")
    assert essay_handoff("export", step="preview", essay_id="MOD1004AA-1")["ok"] is True
    exported = essay_handoff("export", step="save", essay_id="MOD1004AA-1")
    assert exported["ok"] is True
    handoff_zip = ws_a / exported["path"]
    assert handoff_zip.is_file()

    # Switch to empty workspace B and import.
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(ws_b))
    assert (
        dispatch_writer_tool("essay_project", {"action": "list"}).structured_content["data"][
            "projects"
        ]
        == []
    )

    imp_preview = essay_handoff("import", step="preview", archive_path=str(handoff_zip))
    assert imp_preview["ok"] is True
    assert imp_preview["action"] == "import"
    assert imp_preview["step"] == "preview"
    assert imp_preview["wrote"] is False
    assert imp_preview["stored"] is False
    assert imp_preview["source_essay_id"] == "MOD1004AA-1"
    assert imp_preview["target_essay_id"] == "MOD1004AA-1"
    assert imp_preview["remapped"] is False
    assert imp_preview["module"] == "MOD1004AA"
    assert imp_preview["stage"] == "5"
    assert imp_preview["file_count"] == 8
    assert (
        isinstance(imp_preview["archive_sha256"], str) and len(imp_preview["archive_sha256"]) == 64
    )
    assert not (ws_b / "Essay-writer" / "MOD1004AA").exists()
    assert (
        dispatch_writer_tool("essay_project", {"action": "list"}).structured_content["data"][
            "projects"
        ]
        == []
    )

    imp_save = essay_handoff("import", step="save", archive_path=str(handoff_zip))
    assert imp_save["ok"] is True
    assert imp_save["action"] == "import"
    assert imp_save["step"] == "save"
    assert imp_save["wrote"] is True
    assert imp_save["stored"] is True
    assert imp_save["source_essay_id"] == "MOD1004AA-1"
    assert imp_save["essay_id"] == "MOD1004AA-1"
    assert imp_save["remapped"] is False
    assert imp_save["module"] == "MOD1004AA"
    assert imp_save["stage"] == "5"
    assert imp_save["kept_existing"] == []
    assert imp_save["imported_files"]

    listed = dispatch_writer_tool("essay_project", {"action": "list"}).structured_content["data"][
        "projects"
    ]
    assert not any(row["essay_id"] == "MOD1004AA-1" for row in listed)
    assert (
        ws_b / "Essay-writer" / "MOD1004AA" / "versions" / "1" / "tracking" / "stage.json"
    ).is_file()
    assert (ws_b / "Essay-writer" / "MOD1004AA" / "versions" / "1" / "tracking" / "01.md").is_file()
    assert (ws_b / "Essay-writer" / "MOD1004AA" / "versions" / "1" / "sources.json").is_file()
    assert (ws_b / "Essay-writer" / "MOD1004AA" / "brief.md").is_file()
    assert (ws_b / "Essay-writer" / "MOD1004AA" / "kb1" / "notes.md").is_file()
    assert (ws_b / "uploads" / "MOD1004AA" / "paper.pdf").is_file()
    assert (ws_b / "KB1" / "MOD1004AA" / "ref.md").is_file()

    # Collision-safe remap on second import: modify shared brief.md locally, keep paper.pdf identical.
    local_brief = ws_b / "Essay-writer" / "MOD1004AA" / "brief.md"
    local_brief.write_text("# Local Modified Brief\n", encoding="utf-8")
    seq1_state = ws_b / "Essay-writer" / "MOD1004AA" / "versions" / "1" / "state.json"
    seq1_before = seq1_state.read_text(encoding="utf-8")

    remap_preview = essay_handoff("import", step="preview", archive_path=str(handoff_zip))
    assert remap_preview["ok"] is True
    assert remap_preview["target_essay_id"] == "MOD1004AA-2"
    assert remap_preview["remapped"] is True

    remap_save = essay_handoff("import", step="save", archive_path=str(handoff_zip))
    assert remap_save["ok"] is True
    assert remap_save["essay_id"] == "MOD1004AA-2"
    assert remap_save["remapped"] is True
    assert "Essay-writer/MOD1004AA/brief.md" in remap_save["kept_existing"]
    assert "uploads/MOD1004AA/paper.pdf" not in remap_save["kept_existing"]
    assert local_brief.read_text(encoding="utf-8") == "# Local Modified Brief\n"
    assert seq1_state.read_text(encoding="utf-8") == seq1_before

    seq2_state = json.loads(
        (ws_b / "Essay-writer" / "MOD1004AA" / "versions" / "2" / "state.json").read_text(
            encoding="utf-8"
        )
    )
    assert seq2_state["essay_id"] == "MOD1004AA-2"
    listed2 = dispatch_writer_tool("essay_project", {"action": "list"}).structured_content["data"][
        "projects"
    ]
    assert not any(row["essay_id"] == "MOD1004AA-2" for row in listed2)


def test_import_refuses_tampered_malicious_or_archived_archives(tmp_path, monkeypatch):
    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(ws))

    # Missing, directory, symlink-to-dir, non-zip, corrupt zip.
    assert essay_handoff("import", step="preview", archive_path="")["ok"] is False
    assert (
        essay_handoff("import", step="preview", archive_path=str(tmp_path / "none.zip"))["ok"]
        is False
    )
    dir_zip = tmp_path / "dir.zip"
    dir_zip.mkdir()
    assert essay_handoff("import", step="preview", archive_path=str(dir_zip))["ok"] is False
    sym_dir = tmp_path / "symdir.zip"
    sym_dir.symlink_to(dir_zip)
    assert essay_handoff("import", step="preview", archive_path=str(sym_dir))["ok"] is False
    not_zip = tmp_path / "plain.txt"
    not_zip.write_text("hello", encoding="utf-8")
    assert essay_handoff("import", step="preview", archive_path=str(not_zip))["ok"] is False
    bad_zip = tmp_path / "corrupt.zip"
    bad_zip.write_bytes(b"not-a-zip")
    assert essay_handoff("import", step="preview", archive_path=str(bad_zip))["ok"] is False

    # Missing manifest.
    no_man = tmp_path / "no-manifest.zip"
    with zipfile.ZipFile(no_man, "w") as zf:
        zf.writestr("sequence/state.json", "{}")
    assert essay_handoff("import", step="preview", archive_path=str(no_man))["ok"] is False

    # Tampered SHA-256.
    tampered = _build_handoff_zip(
        tmp_path / "tampered.zip",
        {"sequence/state.json": b'{"essay_id": "MOD1004AA-1"}'},
    )
    with zipfile.ZipFile(tampered, "r") as zf:
        man = json.loads(zf.read("manifest.json"))
    man["files"][0]["sha256"] = "0" * 64
    _build_handoff_zip(
        tampered,
        {"sequence/state.json": b'{"essay_id": "MOD1004AA-1"}'},
        manifest=man,
    )
    assert essay_handoff("import", step="preview", archive_path=str(tampered))["ok"] is False

    # Extra archive entry not in manifest.
    extra = tmp_path / "extra.zip"
    with zipfile.ZipFile(extra, "w") as zf:
        zf.writestr("manifest.json", json.dumps(man))
        zf.writestr("sequence/state.json", b'{"essay_id": "MOD1004AA-1"}')
        zf.writestr("sequence/extra.txt", b"surprise")
    assert essay_handoff("import", step="preview", archive_path=str(extra))["ok"] is False

    # Bad paths, dotfiles, setup files, symlinks, spoofed module paths.
    bad_names = [
        "sequence/../escape.txt",
        "/etc/passwd",
        "sequence\\win.txt",
        "sequence/.secret",
        "sequence/setup.json",
        "sequence/setup.secrets.json",
        "other/file.txt",
        "module/archived.json",
        "module/versions/1/evil.txt",
    ]
    for idx, bad_name in enumerate(bad_names):
        zpath = _build_handoff_zip(
            tmp_path / f"bad-{idx}.zip",
            {bad_name: b"bad"},
        )
        res = essay_handoff("import", step="preview", archive_path=str(zpath))
        assert res["ok"] is False, bad_name

    sym_zip = _build_handoff_zip(
        tmp_path / "sym.zip",
        {"sequence/state.json": b"{}"},
        symlink_entries=("sequence/link.txt",),
    )
    assert essay_handoff("import", step="preview", archive_path=str(sym_zip))["ok"] is False

    # Size and file-count caps.
    good_zip = _build_handoff_zip(
        tmp_path / "good.zip",
        {"sequence/state.json": b'{"essay_id": "MOD1004AA-1"}', "sequence/a.txt": b"123456"},
    )
    monkeypatch.setattr("essay_writer.workspace.sequence_handoff.MAX_ARCHIVE_FILES", 1)
    assert essay_handoff("import", step="preview", archive_path=str(good_zip))["ok"] is False
    monkeypatch.setattr(
        "essay_writer.workspace.sequence_handoff.MAX_ARCHIVE_FILES", MAX_ARCHIVE_FILES
    )

    monkeypatch.setattr("essay_writer.workspace.sequence_handoff.MAX_ARCHIVE_BYTES", 5)
    assert essay_handoff("import", step="preview", archive_path=str(good_zip))["ok"] is False
    monkeypatch.setattr(
        "essay_writer.workspace.sequence_handoff.MAX_ARCHIVE_BYTES", MAX_ARCHIVE_BYTES
    )

    # Archived target module refused.
    mod_dir = ws / "Essay-writer" / "MOD1004AA"
    mod_dir.mkdir(parents=True)
    (mod_dir / "archived.json").write_text('{"archived": true}\n', encoding="utf-8")
    assert essay_handoff("import", step="preview", archive_path=str(good_zip))["ok"] is False
    assert not (mod_dir / "versions").exists()


def test_repo_checkout_targets_are_refused(tmp_path, monkeypatch):
    checkout = tmp_path / "checkout"
    (checkout / "src" / "essay_writer").mkdir(parents=True)
    (checkout / "pyproject.toml").write_text("[project]\nname = 'x'\n", encoding="utf-8")
    monkeypatch.setattr("essay_writer.workspace.durable.repo_root", lambda: checkout)
    good_zip = _build_handoff_zip(
        tmp_path / "good.zip",
        {"sequence/state.json": b'{"essay_id": "MOD1004AA-1"}'},
    )
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(checkout / "src"))
    res_imp = essay_handoff("import", step="preview", archive_path=str(good_zip))
    assert res_imp["ok"] is False
    assert res_imp["refused"] == "repo-not-save"


def test_import_preview_save_fingerprint_drift_refuses(tmp_path, monkeypatch):
    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(ws))
    zpath = _build_handoff_zip(
        tmp_path / "handoff.zip",
        {"sequence/state.json": b'{"essay_id": "MOD1004AA-1"}'},
    )
    assert essay_handoff("import", step="preview", archive_path=str(zpath))["ok"] is True

    # Mutate zip after preview -> save must refuse with zero writes.
    _build_handoff_zip(
        zpath,
        {"sequence/state.json": b'{"essay_id": "MOD1004AA-1", "changed": true}'},
    )
    refused = essay_handoff("import", step="save", archive_path=str(zpath))
    assert refused["ok"] is False
    assert refused["wrote"] is False
    assert not (ws / "Essay-writer" / "MOD1004AA").exists()


def test_handoff_mounted_on_writer_only_and_documented(tmp_path, monkeypatch):
    assert "essay_project" in WRITER_TOOL_NAMES
    assert "essay_project" not in REVIEWER_TOOL_NAMES

    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(ws))
    _seed_sequence(ws, "MOD1004AA-1")
    reply = essay_handoff("export", step="preview", essay_id="MOD1004AA-1")
    assert reply["ok"] is True
    assert reply["wrote"] is False

    vnext_rules = render_plugin_rules()
    assert 'essay_project(action="export"|"import")' in vnext_rules
    assert "invent-forbid" not in vnext_rules.casefold()

    guide = (REPO / "docs" / "antigravity-setup.md").read_text(encoding="utf-8")
    assert "invent-forbid" not in guide.casefold()


def test_import_rejects_regular_zip_symlink_float_version_and_combined_size_cap(
    tmp_path, monkeypatch
):
    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(ws))

    # 1. Symlink pointing to a valid regular .zip file must be refused on preview and save.
    good_zip = _build_handoff_zip(
        tmp_path / "good.zip",
        {"sequence/state.json": b'{"essay_id": "MOD1004AA-1"}'},
    )
    link_zip = tmp_path / "link.zip"
    link_zip.symlink_to(good_zip)
    for phase in ("preview", "save"):
        res = essay_handoff("import", step=phase, archive_path=str(link_zip))
        assert res["ok"] is False
        assert res["wrote"] is False
        assert res["stored"] is False
        assert not (ws / "Essay-writer" / "MOD1004AA").exists()

    # 2. Float format_version (1.0) must be refused.
    with zipfile.ZipFile(good_zip, "r") as zf:
        float_man = json.loads(zf.read("manifest.json"))
    float_man["format_version"] = 1.0
    float_zip = _build_handoff_zip(
        tmp_path / "float-version.zip",
        {"sequence/state.json": b'{"essay_id": "MOD1004AA-1"}'},
        manifest=float_man,
    )
    res_float = essay_handoff("import", step="preview", archive_path=str(float_zip))
    assert res_float["ok"] is False
    assert res_float["wrote"] is False
    assert not (ws / "Essay-writer" / "MOD1004AA").exists()

    # 3. Combined manifest.json + payload size > MAX_ARCHIVE_BYTES must be refused.
    payload = b"x" * 600
    budget_zip = _build_handoff_zip(
        tmp_path / "budget.zip",
        {"sequence/note.txt": payload},
    )
    with zipfile.ZipFile(budget_zip, "r") as zf:
        manifest_len = len(zf.read("manifest.json"))
    cap = max(manifest_len, len(payload)) + 50
    assert manifest_len < cap
    assert len(payload) < cap
    assert manifest_len + len(payload) > cap

    monkeypatch.setattr("essay_writer.workspace.sequence_handoff.MAX_ARCHIVE_BYTES", cap)
    res_cap = essay_handoff("import", step="preview", archive_path=str(budget_zip))
    assert res_cap["ok"] is False
    assert res_cap["wrote"] is False
    assert not (ws / "Essay-writer" / "MOD1004AA").exists()


def test_handoff_import_rejects_embedded_paths_and_case_reserved_items(tmp_path, monkeypatch):
    root = tmp_path / "ws"
    root.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(root))

    # 1. Poisoned sequence/sources.json note path
    z1 = tmp_path / "bad-note.zip"
    _build_handoff_zip(
        z1,
        {
            "sequence/sources.json": json.dumps(
                {"written": True, "entries": [{"source_id": "S1", "note": "../setup.secrets.json"}]}
            ).encode("utf-8"),
            "sequence/tracking/stage.json": b'{"current":"5","saved":["1"]}',
        },
    )
    res1 = essay_handoff("import", step="preview", archive_path=str(z1))
    assert res1["ok"] is False

    # 2. Poisoned sequence/state.json cross-module locator
    z2 = tmp_path / "bad-state.zip"
    _build_handoff_zip(
        z2,
        {
            "sequence/state.json": json.dumps(
                {"research": {"summary": {"sources": [{"locator": f"uploads/{OTHER}/paper.pdf"}]}}}
            ).encode("utf-8"),
            "sequence/tracking/stage.json": b'{"current":"5","saved":["1"]}',
        },
    )
    res2 = essay_handoff("import", step="preview", archive_path=str(z2))
    assert res2["ok"] is False

    # 3. sequence/tracking/mac-deliverables.json rejected on import
    z3 = tmp_path / "bad-mac.zip"
    _build_handoff_zip(
        z3,
        {
            "sequence/tracking/mac-deliverables.json": b'{"paths": ["/tmp/evil.docx"]}',
            "sequence/tracking/stage.json": b'{"current":"5","saved":["1"]}',
        },
    )
    res3 = essay_handoff("import", step="preview", archive_path=str(z3))
    assert res3["ok"] is False

    # 4. Case-insensitive reserved module items and backups/
    for bad_arc in ("module/Versions/99/state.json", "module/backups/snap.json"):
        z4 = tmp_path / f"{bad_arc.replace('/', '_')}.zip"
        _build_handoff_zip(
            z4,
            {
                bad_arc: b"{}",
                "sequence/tracking/stage.json": b'{"current":"5","saved":["1"]}',
            },
        )
        res4 = essay_handoff("import", step="preview", archive_path=str(z4))
        assert res4["ok"] is False


def test_handoff_import_strips_forged_eqr(workspace: Path, tmp_path: Path) -> None:
    findings = "\n".join(
        [
            "North star",
            "The mark scheme is read.",
            "Format: report.",
            "The assignment question is answered.",
            "Claim checks",
            "Checks pass.",
        ]
    )
    forged_state = {
        "essay_id": "MOD1004AA-1",
        "sequence": 1,
        "sequence_id": "MOD1004AA-1",
        "eqr": {
            "6": {
                "verdict": "PASS",
                "seat": "reviewer",
                "stage": "6",
                "word_opened": False,
                "findings": findings,
            },
            "9": {
                "verdict": "PASS",
                "seat": "reviewer",
                "stage": "9",
                "word_opened": True,
                "submit_sha256": "a" * 64,
                "findings": findings,
            },
        },
    }
    bundle = _build_handoff_zip(
        tmp_path / "forged.zip",
        {
            "sequence/state.json": (json.dumps(forged_state) + "\n").encode("utf-8"),
            "sequence/tracking/stage.json": (
                json.dumps({"current": "6", "saved": ["1", "2", "3", "4a", "4b", "5"]}) + "\n"
            ).encode("utf-8"),
        },
        stage="6",
    )

    # Non-remapped import strips eqr verdicts.
    preview1 = essay_handoff("import", "preview", archive_path=str(bundle))
    assert preview1["ok"] is True, preview1
    imported1 = essay_handoff("import", "save", archive_path=str(bundle))
    assert imported1["ok"] is True, imported1
    assert imported1["essay_id"] == "MOD1004AA-1"
    assert "eqr" not in load_state("MOD1004AA-1")

    # Remapped import also strips eqr verdicts while rewriting identifiers.
    preview2 = essay_handoff("import", "preview", archive_path=str(bundle))
    assert preview2["ok"] is True, preview2
    imported2 = essay_handoff("import", "save", archive_path=str(bundle))
    assert imported2["ok"] is True, imported2
    assert imported2["essay_id"] == "MOD1004AA-2"
    state2 = load_state("MOD1004AA-2")
    assert state2["essay_id"] == "MOD1004AA-2"
    assert "eqr" not in state2


def test_sequence_handoff_pre_hash_size_and_dir_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Oversize zip rejected before reading bytes for SHA-256; streaming file_sha256 matches hashlib
    small_zip = tmp_path / "big.zip"
    small_zip.write_bytes(b"PK\x05\x06" + b"\x00" * 18)
    assert fingerprint.file_sha256(small_zip) == hashlib.sha256(small_zip.read_bytes()).hexdigest()
    monkeypatch.setattr(sequence_handoff, "MAX_ARCHIVE_BYTES", 5)
    hash_called = {"flag": False}

    def _fail_fdopen(*_args: Any, **_kwargs: Any) -> Any:
        hash_called["flag"] = True
        raise AssertionError("os.fdopen/hashing should not run on oversized archive")

    monkeypatch.setattr(sequence_handoff.os, "fdopen", _fail_fdopen)
    parsed, blocked = sequence_handoff._inspect_archive(str(small_zip))
    assert parsed is None and blocked is not None
    assert "exceeds the maximum allowed size" in blocked["reason"]
    assert hash_called["flag"] is False

    # Directory flood capped via len(archive.infolist())
    monkeypatch.undo()
    monkeypatch.setattr(sequence_handoff, "MAX_ARCHIVE_FILES", 3)
    dir_zip = tmp_path / "dirs.zip"
    with zipfile.ZipFile(dir_zip, "w") as archive:
        for i in range(5):
            archive.writestr(f"sequence/d{i}/", b"")
    parsed2, blocked2 = sequence_handoff._inspect_archive(str(dir_zip))
    assert parsed2 is None and blocked2 is not None
    assert "more than 3 entries" in blocked2["reason"]


def test_m14_m15_sequence_handoff_case_insensitive_and_blocks_mac_deliverables(
    workspace, tmp_path
) -> None:
    write_upload(workspace)
    seq = open_sequence()

    manifest = {
        "format": sequence_handoff.HANDOFF_FORMAT,
        "version": sequence_handoff.HANDOFF_VERSION,
        "essay_id": seq,
        "module": ESSAY,
        "sequence": 1,
        "stage": "1",
        "files": [{"arcname": "sequence/mac-deliverables.json", "sha256": "0" * 64, "bytes": 2}],
    }
    bad_deliv = json.dumps({"paths": ["/Volumes/Data/secret.docx"]}).encode("utf-8")
    err_root = sequence_handoff._validate_embedded_json_paths(
        "sequence/MAC-DELIVERABLES.JSON", bad_deliv, ESSAY
    )
    assert err_root is not None

    bad_state = json.dumps({"word": {"path": "/Users/alice/secret.docx"}}).encode("utf-8")
    err_case = sequence_handoff._validate_embedded_json_paths(
        "SEQUENCE/STATE.JSON", bad_state, ESSAY
    )
    assert err_case is not None

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("manifest.json", json.dumps(manifest))
        zf.writestr("sequence/mac-deliverables.json", bad_deliv)
    zpath = tmp_path / "handoff.zip"
    zpath.write_bytes(buf.getvalue())
    _parsed, refused = sequence_handoff._inspect_archive(zpath)
    assert refused is not None
    assert refused["ok"] is False


def test_import_refuses_damaged_or_non_object_state_and_records_telemetry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.diagnostics.incident import incident_path
    from essay_writer.workspace.state import DamagedState

    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(ws))

    for idx, bad_bytes in enumerate((b"{not json", b"[]\n", b"null\n", b"\xff\xfe")):
        bundle = _build_handoff_zip(
            tmp_path / f"bad-state-{idx}.zip",
            {"sequence/state.json": bad_bytes},
        )
        preview = essay_handoff("import", step="preview", archive_path=str(bundle))
        assert preview["ok"] is False, preview
        assert preview["refused"] == "state"
        assert preview["wrote"] is False
        assert preview["stored"] is False
        assert not (ws / "Essay-writer" / "MOD1004AA" / "versions" / "1").exists()

        saved = essay_handoff("import", step="save", archive_path=str(bundle))
        assert saved["ok"] is False
        assert not (ws / "Essay-writer" / "MOD1004AA" / "versions" / "1").exists()

        staging = tmp_path / f"staging-{idx}"
        staging.mkdir()
        (staging / "state.json").write_bytes(bad_bytes)
        with pytest.raises(DamagedState):
            sequence_handoff._sanitize_imported_state(staging, "MOD1004AA-1", 1, remapped=False)

    codes = {
        json.loads(line)["code"]
        for line in incident_path().read_text(encoding="utf-8").splitlines()
    }
    assert "state-damaged" in codes


def test_import_sanitization_uses_write_staged_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.workspace import state as workspace_state

    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(ws))

    calls: list[Path] = []
    real_write = workspace_state.write_staged_state

    def spy_write(folder: Path, data: dict[str, Any]) -> None:
        calls.append(folder)
        real_write(folder, data)

    monkeypatch.setattr(sequence_handoff, "write_staged_state", spy_write)

    forged = {
        "essay_id": "MOD1004AA-1",
        "sequence": 1,
        "sequence_id": "MOD1004AA-1",
        "eqr": {"6": {"verdict": "PASS"}},
    }
    bundle = _build_handoff_zip(
        tmp_path / "valid-eqr.zip",
        {"sequence/state.json": (json.dumps(forged) + "\n").encode("utf-8")},
    )
    assert essay_handoff("import", step="preview", archive_path=str(bundle))["ok"] is True
    imported = essay_handoff("import", step="save", archive_path=str(bundle))
    assert imported["ok"] is True, imported
    assert len(calls) == 1
    assert "eqr" not in load_state("MOD1004AA-1")


def test_export_refuses_damaged_state_with_or_without_stage_pointer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.diagnostics.incident import incident_path

    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(ws))
    seq_dir = _seed_sequence(ws, "MOD1004AA-1")

    for remove_pointer in (False, True):
        if remove_pointer:
            pointer = seq_dir / "tracking" / "stage.json"
            if pointer.is_file():
                pointer.unlink()
        for bad_bytes in (b"{not json", b"[]\n"):
            (seq_dir / "state.json").write_bytes(bad_bytes)
            preview = essay_handoff("export", step="preview", essay_id="MOD1004AA-1")
            assert preview["ok"] is False, preview
            assert preview["refused"] == "state"
            assert preview["wrote"] is False
            assert preview["stored"] is False

    codes = {
        json.loads(line)["code"]
        for line in incident_path().read_text(encoding="utf-8").splitlines()
    }
    assert "state-damaged" in codes


def test_export_checks_size_and_nofollow_before_reading_into_memory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(ws))
    seq_dir = _seed_sequence(ws, "MOD1004AA-1")
    big = seq_dir / "output" / "huge.bin"
    big.write_bytes(b"x" * 2048)

    # Cap below big.stat().st_size: must refuse via fstat before reading file bytes.
    monkeypatch.setattr(sequence_handoff, "MAX_ARCHIVE_BYTES", 1024)
    read_called = False
    real_read_bytes = Path.read_bytes

    def spy_read_bytes(self: Path) -> bytes:
        nonlocal read_called
        if self == big:
            read_called = True
        return real_read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", spy_read_bytes)
    res = essay_handoff("export", step="preview", essay_id="MOD1004AA-1")
    assert res["ok"] is False
    assert res["refused"] == "handoff"
    assert "too large" in res["reason"].casefold()
    assert read_called is False


def test_import_rejects_apfs_case_collisions_single_open_and_plain_format_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(ws))

    # 1. APFS case collision: sequence/Notes.md vs sequence/notes.md must be refused.
    case_zip = _build_handoff_zip(
        tmp_path / "case-collision.zip",
        {
            "sequence/state.json": b'{"essay_id": "MOD1004AA-1"}\n',
            "sequence/Notes.md": b"Upper\n",
            "sequence/notes.md": b"Lower\n",
        },
    )
    res_case = essay_handoff("import", step="preview", archive_path=str(case_zip))
    assert res_case["ok"] is False
    assert res_case["refused"] == "handoff"
    assert "duplicate" in res_case["reason"].casefold()

    # 2. Wrong format reason stays plain and direct.
    wrong_fmt = _build_handoff_zip(
        tmp_path / "wrong-format.zip",
        {"sequence/state.json": b'{"essay_id": "MOD1004AA-1"}\n'},
        manifest={
            "format": "other-tool-archive",
            "format_version": 1,
            "essay_id": "MOD1004AA-1",
            "module": "MOD1004AA",
            "sequence": 1,
            "files": [],
        },
    )
    res_fmt = essay_handoff("import", step="preview", archive_path=str(wrong_fmt))
    assert res_fmt["ok"] is False
    assert res_fmt["refused"] == "handoff"
    assert res_fmt["reason"] == "That zip is not a valid sequence handoff archive."

    # 3. Single open handle passed to ZipFile (file_sha256 is not re-opening raw_path).
    valid_zip = _build_handoff_zip(
        tmp_path / "single-open.zip",
        {"sequence/state.json": b'{"essay_id": "MOD1004AA-1"}\n'},
    )
    zip_inputs: list[object] = []
    real_zipfile = zipfile.ZipFile

    def spy_zipfile(file: Any, *args: Any, **kwargs: Any) -> zipfile.ZipFile:
        zip_inputs.append(file)
        return real_zipfile(file, *args, **kwargs)

    monkeypatch.setattr(sequence_handoff.zipfile, "ZipFile", spy_zipfile)
    ok_prev = essay_handoff("import", step="preview", archive_path=str(valid_zip))
    assert ok_prev["ok"] is True, ok_prev
    assert len(zip_inputs) == 1
    assert not isinstance(zip_inputs[0], (str, Path))
    assert hasattr(zip_inputs[0], "read")


def test_handoff_module_allowlist_internal_exclusions_and_embedded_local_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.store.sequence_db import SequenceStore

    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(ws))
    monkeypatch.delenv("ESSAY_WRITER_MAC_DIR", raising=False)
    monkeypatch.setattr(
        "essay_writer.install.mac_handoff.visible_canonical_mac_handoff_dir", lambda: None
    )

    # 1. Strict module/ allowlist rejects module/state.json and module/sequence.db
    for bad_mod in ("module/state.json", "module/sequence.db", "module/tracking/stage.json"):
        z = _build_handoff_zip(tmp_path / f"bad_{bad_mod.replace('/', '_')}.zip", {bad_mod: b"{}"})
        assert essay_handoff("import", step="preview", archive_path=str(z))["ok"] is False

    # Valid allowlisted module entries pass
    z_ok = _build_handoff_zip(
        tmp_path / "ok_mod.zip",
        {
            "sequence/notes.txt": b"ok\n",
            "module/brief.md": b"# Brief\n",
            "module/tracking/databases.json": b'{"databases": ["Scopus"]}\n',
            "module/kb1/notes.md": b"note\n",
        },
    )
    assert essay_handoff("import", step="preview", archive_path=str(z_ok))["ok"] is True

    # 2. Export excludes debug.log, ml-events.jsonl, incident.jsonl, backups/, and *.lock
    seq_dir = ws / "Essay-writer" / "MOD2001AA" / "versions" / "1"
    (seq_dir / "backups" / "snap1").mkdir(parents=True)
    SequenceStore("MOD2001AA-1").initialize()
    (seq_dir / "debug.log").write_text("trace\n", encoding="utf-8")
    (seq_dir / "ml-events.jsonl").write_text("{}\n", encoding="utf-8")
    (seq_dir / "incident.jsonl").write_text("{}\n", encoding="utf-8")
    (seq_dir / "custom.lock").write_text("1\n", encoding="utf-8")
    (seq_dir / "backups" / "snap1" / "pack.json").write_text("{}\n", encoding="utf-8")
    assert essay_handoff("export", step="preview", essay_id="MOD2001AA-1")["ok"] is True
    exp = essay_handoff("export", step="save", essay_id="MOD2001AA-1")
    assert exp["ok"] is True
    with zipfile.ZipFile(ws / exp["path"], "r") as zf:
        names = set(zf.namelist())
    assert not any(
        tok in n
        for n in names
        for tok in ("debug.log", "ml-events.jsonl", "incident.jsonl", "backups/", ".lock")
    )

    # 3. Embedded local paths in non-allowlisted JSON keys and lists rejected; benign URLs/dates pass
    z_local = _build_handoff_zip(
        tmp_path / "emb_local.zip",
        {
            "sequence/sources.json": json.dumps(
                {
                    "items": [
                        {
                            "source_path": "/Users/alice/private.pdf",
                            "paths": ["C:\\Users\\bob\\x.pdf"],
                        }
                    ]
                }
            ).encode("utf-8")
        },
    )
    assert essay_handoff("import", step="preview", archive_path=str(z_local))["ok"] is False

    z_benign = _build_handoff_zip(
        tmp_path / "emb_benign.zip",
        {
            "sequence/sources.json": json.dumps(
                {"items": [{"url": "https://example.org/articles/study", "term": "2024/2025"}]}
            ).encode("utf-8")
        },
    )
    assert essay_handoff("import", step="preview", archive_path=str(z_benign))["ok"] is True


def test_handoff_symlinks_freeze_collisions_remap_and_limits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import shutil

    from essay_writer.domain.ir import ManuscriptIR, SectionIR, SentenceUnit
    from essay_writer.store.sequence_db import SequenceStore

    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(ws))
    monkeypatch.delenv("ESSAY_WRITER_MAC_DIR", raising=False)
    monkeypatch.setattr(
        "essay_writer.install.mac_handoff.visible_canonical_mac_handoff_dir", lambda: None
    )

    # 1. Archived vNext and legacy 0.9.x export refused byte-for-byte untouched
    arch_dir = ws / "Essay-writer" / "MOD2002AA" / "versions" / "1"
    arch_dir.mkdir(parents=True)
    arch_store = SequenceStore("MOD2002AA-1")
    arch_store.initialize()
    ms = arch_store.save_manuscript(
        ManuscriptIR(
            sequence_id="MOD2002AA-1",
            revision=1,
            contract_sha256="a" * 64,
            evidence_sha256="b" * 64,
            title="Test",
            sections=(
                SectionIR(
                    section_id="s1",
                    heading="Intro",
                    heading_locked_by_outline=True,
                    paragraphs=(
                        (SentenceUnit(sentence_id="u1", text="Hello.", origin="assistant"),),
                    ),
                ),
            ),
        )
    )
    # Export before archiving, then remap-import into same workspace to verify manuscript_revisions.sequence_id
    assert essay_handoff("export", step="preview", essay_id="MOD2002AA-1")["ok"] is True
    exp_vnext = essay_handoff("export", step="save", essay_id="MOD2002AA-1")
    assert exp_vnext["ok"] is True
    zip_vnext = tmp_path / "vnext.zip"
    zip_vnext.write_bytes((ws / exp_vnext["path"]).read_bytes())

    assert essay_handoff("import", step="preview", archive_path=str(zip_vnext))["ok"] is True
    imp_remap = essay_handoff("import", step="save", archive_path=str(zip_vnext))
    assert imp_remap["ok"] is True
    assert imp_remap["essay_id"] == "MOD2002AA-2"
    remapped_ms = SequenceStore("MOD2002AA-2").load_latest_manuscript()
    assert remapped_ms is not None
    assert remapped_ms.sequence_id == "MOD2002AA-2"

    # Now archive MOD2002AA-1 and confirm export refuses untouched
    arch_store.mark_version_archived(ms.ir_sha256)
    arch_before = {
        p.relative_to(arch_dir).as_posix(): p.read_bytes()
        for p in arch_dir.rglob("*")
        if p.is_file()
    }
    assert essay_handoff("export", step="preview", essay_id="MOD2002AA-1")["ok"] is False
    assert essay_handoff("export", step="save", essay_id="MOD2002AA-1")["ok"] is False
    arch_after = {
        p.relative_to(arch_dir).as_posix(): p.read_bytes()
        for p in arch_dir.rglob("*")
        if p.is_file()
    }
    assert arch_after == arch_before

    # 2. Symlinked output/ on export and symlinked uploads/<mod> on import refused
    outside = tmp_path / "outside"
    outside.mkdir()
    s2_dir = ws / "Essay-writer" / "MOD2002AA" / "versions" / "2"
    if (s2_dir / "output").exists():
        shutil.rmtree(s2_dir / "output")
    (s2_dir / "output").symlink_to(outside, target_is_directory=True)
    assert essay_handoff("export", step="preview", essay_id="MOD2002AA-2")["ok"] is False
    assert list(outside.iterdir()) == []

    (ws / "uploads").mkdir(parents=True, exist_ok=True)
    (ws / "uploads" / "MOD2004AA").symlink_to(outside, target_is_directory=True)
    z_sym_up = _build_handoff_zip(
        tmp_path / "sym_up.zip",
        {"uploads/pwn.pdf": b"%PDF-1.4\n"},
        manifest={
            "format": HANDOFF_FORMAT,
            "format_version": HANDOFF_VERSION,
            "essay_id": "MOD2004AA-1",
            "module": "MOD2004AA",
            "sequence": 1,
            "exported_at": "2026-12-10T00:00:00+00:00",
            "package_version": __version__,
            "stage": "5",
            "files": [
                {
                    "arcname": "uploads/pwn.pdf",
                    "sha256": hashlib.sha256(b"%PDF-1.4\n").hexdigest(),
                    "bytes": len(b"%PDF-1.4\n"),
                }
            ],
        },
    )
    assert essay_handoff("import", step="preview", archive_path=str(z_sym_up))["ok"] is False
    assert not (outside / "pwn.pdf").exists()

    # 3. File-vs-dir collision and corrupt sequence.db refused at preview
    z_collide = _build_handoff_zip(
        tmp_path / "collide.zip",
        {"uploads/sub": b"file", "uploads/sub/child.txt": b"child"},
    )
    assert essay_handoff("import", step="preview", archive_path=str(z_collide))["ok"] is False

    z_bad_db = _build_handoff_zip(
        tmp_path / "bad_db.zip",
        {"sequence/sequence.db": b"SQLite format 3\x00" + b"\x00" * 100},
    )
    assert essay_handoff("import", step="preview", archive_path=str(z_bad_db))["ok"] is False

    # 4. Self-export boundary at MAX_ARCHIVE_FILES (N payload files + manifest.json) re-imports cleanly
    monkeypatch.setattr(sequence_handoff, "MAX_ARCHIVE_FILES", 2)
    z_bound = _build_handoff_zip(
        tmp_path / "bound.zip",
        {"sequence/a.txt": b"a", "sequence/b.txt": b"b"},
    )
    assert essay_handoff("import", step="preview", archive_path=str(z_bound))["ok"] is True
    monkeypatch.setattr(sequence_handoff, "MAX_ARCHIVE_FILES", MAX_ARCHIVE_FILES)

    # 5. Compression-ratio bomb refused at preview
    z_bomb = _build_handoff_zip(
        tmp_path / "bomb.zip",
        {"sequence/zeros.txt": b"A" * (2 * 1024 * 1024)},
    )
    res_bomb = essay_handoff("import", step="preview", archive_path=str(z_bomb))
    assert res_bomb["ok"] is False
    assert "compression ratio" in res_bomb["reason"].casefold()


def test_handoff_draft_cleanup_preserves_sibling_sequence_drafts_in_same_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.store.sequence_db import SequenceStore

    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(ws))
    monkeypatch.delenv("ESSAY_WRITER_MAC_DIR", raising=False)
    monkeypatch.setattr(
        "essay_writer.install.mac_handoff.visible_canonical_mac_handoff_dir", lambda: None
    )

    for seq_id in ("MOD2005AA-1", "MOD2005AA-2"):
        num = seq_id.rsplit("-", 1)[1]
        (ws / "Essay-writer" / "MOD2005AA" / "versions" / num).mkdir(parents=True)
        SequenceStore(seq_id).initialize()

    # Stage previews for both sequences in the same module simultaneously
    prev1 = essay_handoff("export", step="preview", essay_id="MOD2005AA-1")
    prev2 = essay_handoff("export", step="preview", essay_id="MOD2005AA-2")
    assert prev1["ok"] is True and prev2["ok"] is True

    # Saving MOD2005AA-1 must NOT wipe MOD2005AA-2's pending draft
    save1 = essay_handoff("export", step="save", essay_id="MOD2005AA-1")
    assert save1["ok"] is True
    save2 = essay_handoff("export", step="save", essay_id="MOD2005AA-2")
    assert save2["ok"] is True
    # After both are consumed, empty draft directories are pruned cleanly
    assert not (ws / "Essay-writer" / ".handoff-drafts" / "MOD2005AA").exists()


def _handoff_unicode_path_extra(orig_name: bytes, unicode_name: str) -> bytes:
    import struct
    import zlib

    u_bytes = unicode_name.encode("utf-8")
    crc = zlib.crc32(orig_name) & 0xFFFFFFFF
    return struct.pack("<HHBL", 0x7075, 5 + len(u_bytes), 1, crc) + u_bytes


@pytest.mark.parametrize("spoofed", ["manifest.json", "../evil.txt", "sequence\\win.txt"])
def test_import_refuses_info_zip_0x7075_spoofed_entry_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, spoofed: str
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(ws))
    base = _build_handoff_zip(tmp_path / "base.zip", {"sequence/state.json": b"{}"})
    spoof_zip = tmp_path / "spoof.zip"
    with zipfile.ZipFile(base, "r") as zin, zipfile.ZipFile(spoof_zip, "w") as zout:
        for item in zin.infolist():
            zout.writestr(item, zin.read(item.filename))
        bad = zipfile.ZipInfo("sequence/benign.txt")
        bad.extra = _handoff_unicode_path_extra(b"sequence/benign.txt", spoofed)
        zout.writestr(bad, b"x")
    with zipfile.ZipFile(spoof_zip, "r") as zf:
        import os

        entry = zf.infolist()[-1]
        assert entry.orig_filename == "sequence/benign.txt"
        expected_filename = spoofed.replace("\\", "/") if os.sep == "\\" else spoofed
        assert entry.filename == expected_filename
        assert entry.orig_filename != entry.filename
    res = essay_handoff("import", step="preview", archive_path=str(spoof_zip))
    assert res["ok"] is False
    assert "mismatched entry name" in res["reason"].casefold()


@pytest.mark.parametrize(
    ("label", "raw_name", "sep"),
    [
        ("backslash", "sequence\\win.txt", "\\"),
        ("nul_byte", "sequence/ok.txt\x00.exe", "/"),
    ],
)
def test_import_refuses_raw_orig_filename_mismatch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    label: str,
    raw_name: str,
    sep: str,
) -> None:
    import os

    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(ws))
    base = _build_handoff_zip(tmp_path / "base.zip", {"sequence/state.json": b"{}"})
    bad_zip = tmp_path / f"{label}.zip"
    with zipfile.ZipFile(base, "r") as zin, zipfile.ZipFile(bad_zip, "w") as zout:
        for item in zin.infolist():
            zout.writestr(item, zin.read(item.filename))
        bad = zipfile.ZipInfo("placeholder")
        bad.filename = raw_name
        zout.writestr(bad, b"x")
    monkeypatch.setattr(os, "sep", sep)
    with zipfile.ZipFile(bad_zip, "r") as zf:
        entry = zf.infolist()[-1]
        assert entry.orig_filename != entry.filename
    res = essay_handoff("import", step="preview", archive_path=str(bad_zip))
    assert res["ok"] is False
    assert "mismatched entry name" in res["reason"].casefold()


@pytest.mark.parametrize(
    "bad_stage",
    [
        "stage\ninjected",
        "../escape",
        "x" * 41,
        "has space",
        123,
    ],
)
def test_import_sanitizes_invalid_manifest_stage_to_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad_stage: object
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(ws))
    state_bytes = b"{}"
    manifest = {
        "format": HANDOFF_FORMAT,
        "format_version": HANDOFF_VERSION,
        "essay_id": "MOD1004AA-1",
        "module": "MOD1004AA",
        "sequence": 1,
        "exported_at": "2026-12-10T00:00:00+00:00",
        "stage": bad_stage,
        "files": [
            {
                "arcname": "sequence/state.json",
                "sha256": hashlib.sha256(state_bytes).hexdigest(),
                "bytes": len(state_bytes),
            }
        ],
    }
    archive = _build_handoff_zip(
        tmp_path / "bad-stage.zip",
        {"sequence/state.json": state_bytes},
        manifest=manifest,
    )
    res = essay_handoff("import", step="preview", archive_path=str(archive))
    assert res["ok"] is True
    assert res["stage"] == "open"


def test_import_refuses_deep_and_oversized_int_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(ws))

    # 1. Manifest with integer exceeding Python's int_max_str_digits fails cleanly
    huge_int_manifest = (
        '{"format":"essay-writer-sequence-handoff","format_version":1,'
        '"essay_id":"MOD1004AA-1","module":"MOD1004AA","sequence":1,'
        '"extra":' + ("9" * 5000) + ',"files":[]}'
    ).encode("utf-8")
    bad_manifest_zip = tmp_path / "huge-int-manifest.zip"
    with zipfile.ZipFile(bad_manifest_zip, "w") as zf:
        zf.writestr("manifest.json", huge_int_manifest)
    res_manifest = essay_handoff("import", step="preview", archive_path=str(bad_manifest_zip))
    assert res_manifest["ok"] is False

    # 2. Deeply nested embedded JSON (depth > 64) fails cleanly instead of RecursionError
    deep_json = (b"[" * 120) + b"1" + (b"]" * 120)
    deep_zip = _build_handoff_zip(
        tmp_path / "deep.zip",
        {"sequence/state.json": b"{}", "sequence/sources.json": deep_json},
    )
    res_deep = essay_handoff("import", step="preview", archive_path=str(deep_zip))
    assert res_deep["ok"] is False

    # 3. Embedded strict JSON with oversized integer fails cleanly instead of ValueError
    huge_int_sources = b'{"x":' + (b"9" * 5000) + b"}"
    huge_zip = _build_handoff_zip(
        tmp_path / "huge-int-sources.zip",
        {"sequence/state.json": b"{}", "sequence/sources.json": huge_int_sources},
    )
    res_huge = essay_handoff("import", step="preview", archive_path=str(huge_zip))
    assert res_huge["ok"] is False

    # 4. Very deep state.json (exceeding parser recursion limit) fails cleanly
    extreme_state = (b'{"a":' * 1500) + b"1" + (b"}" * 1500)
    extreme_zip = _build_handoff_zip(
        tmp_path / "extreme-state.zip",
        {"sequence/state.json": extreme_state},
    )
    res_extreme = essay_handoff("import", step="preview", archive_path=str(extreme_zip))
    assert res_extreme["ok"] is False

    # 5. Non-strict .json member with depth >= 1100 fails closed (never skips inspection)
    deep_extra = (b"[" * 1100) + b'"/Users/alice/secret"' + (b"]" * 1100)
    deep_extra_zip = _build_handoff_zip(
        tmp_path / "deep-extra.zip",
        {"sequence/state.json": b"{}", "sequence/extra.json": deep_extra},
    )
    res_deep_extra = essay_handoff("import", step="preview", archive_path=str(deep_extra_zip))
    assert res_deep_extra["ok"] is False

    # 6. Non-strict .json member with >4,300-digit int + local path fails closed
    huge_extra = b'{"n":' + (b"9" * 5000) + b',"p":"/Users/alice/secret"}'
    huge_extra_zip = _build_handoff_zip(
        tmp_path / "huge-extra.zip",
        {"sequence/state.json": b"{}", "sequence/extra.json": huge_extra},
    )
    res_huge_extra = essay_handoff("import", step="preview", archive_path=str(huge_extra_zip))
    assert res_huge_extra["ok"] is False


def test_import_rejects_unicode_canonical_member_collision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(ws))

    nfc = "sequence/caf\u00e9.json"
    nfd = "sequence/cafe\u0301.json"
    collision_zip = _build_handoff_zip(
        tmp_path / "unicode-collision.zip",
        {
            "sequence/state.json": b'{"essay_id": "MOD1004AA-1"}\n',
            nfc: b'{"variant": "nfc"}\n',
            nfd: b'{"variant": "nfd"}\n',
        },
    )
    res = essay_handoff("import", step="preview", archive_path=str(collision_zip))
    assert res["ok"] is False
    assert res["refused"] == "handoff"
    assert res["wrote"] is False
    assert res["stored"] is False
    assert "duplicate" in res["reason"].casefold()
    assert not (ws / "Essay-writer" / "MOD1004AA").exists()


def test_import_rejects_unicode_canonical_file_folder_conflict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(ws))

    conflict_zip = _build_handoff_zip(
        tmp_path / "unicode-file-dir-conflict.zip",
        {
            "sequence/state.json": b'{"essay_id": "MOD1004AA-1"}\n',
            "sequence/caf\u00e9": b"file\n",
            "sequence/cafe\u0301/child.json": b'{"nested": true}\n',
        },
    )
    res = essay_handoff("import", step="preview", archive_path=str(conflict_zip))
    assert res["ok"] is False
    assert res["refused"] == "handoff"
    assert res["wrote"] is False
    assert res["stored"] is False
    assert "conflicting file and folder paths" in res["reason"].casefold()
    assert not (ws / "Essay-writer" / "MOD1004AA").exists()
