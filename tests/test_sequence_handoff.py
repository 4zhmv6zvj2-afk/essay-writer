"""Tests for Confirm-gated portable sequence handoff (`essay_handoff`)."""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import zipfile
from pathlib import Path
from typing import Any

import pytest
from helpers import ESSAY, OTHER, open_sequence, plant_saved_draft, write_upload

from essay_writer import __version__
from essay_writer.brief.basics_opening import standard_opening
from essay_writer.install.antigravity_plugin import render_plugin_rules
from essay_writer.server import HANDLERS, REVIEW_HANDLERS, build_review_server, build_server
from essay_writer.shells import front_office_call
from essay_writer.word.review import CLAIM_CHECKS, NORTH_STAR, eqr_verdict
from essay_writer.workspace import fingerprint, sequence_handoff
from essay_writer.workspace.confirm import NO_MATCHING_DRAFT
from essay_writer.workspace.projects import essay_projects
from essay_writer.workspace.sequence_handoff import (
    HANDOFF_FORMAT,
    HANDOFF_VERSION,
    MAX_ARCHIVE_BYTES,
    MAX_ARCHIVE_FILES,
    TOOL,
    essay_handoff,
)
from essay_writer.workspace.state import load_state, save_state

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
        "essay_writer.install.first_run_mac.visible_canonical_mac_handoff_dir", lambda: None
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
        "essay_writer.install.first_run_mac.visible_canonical_mac_handoff_dir", lambda: None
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
    assert essay_projects("continue")["rows"] == []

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
    assert essay_projects("continue")["rows"] == []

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

    cont = essay_projects("continue")
    assert len(cont["rows"]) == 1
    assert cont["rows"][0]["essay_id"] == "MOD1004AA-1"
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
    cont2 = essay_projects("continue")
    assert cont2["rows"][0]["essay_id"] == "MOD1004AA-2"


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
    assert "essay_handoff" in HANDLERS
    assert "essay_handoff" not in REVIEW_HANDLERS

    writer_server = build_server()
    reviewer_server = build_review_server()
    writer_tools = {t.name for t in asyncio.run(writer_server.list_tools())}
    reviewer_tools = {t.name for t in asyncio.run(reviewer_server.list_tools())}
    assert "essay_handoff" in writer_tools
    assert "essay_handoff" not in reviewer_tools

    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(ws))
    _seed_sequence(ws, "MOD1004AA-1")
    reply = front_office_call(
        "essay_handoff",
        {"action": "export", "step": "preview", "essay_id": "MOD1004AA-1"},
    )
    assert reply["ok"] is True
    assert reply["wrote"] is False

    rules = render_plugin_rules(vnext=False)
    assert "essay_handoff" in rules
    assert "invent-forbid" not in rules.casefold()

    vnext_rules = render_plugin_rules()
    assert 'essay_project(action="export"|"import")' in vnext_rules
    assert "invent-forbid" not in vnext_rules.casefold()

    guide = (REPO / "docs" / "antigravity-setup.md").read_text(encoding="utf-8")
    assert "essay_handoff" in guide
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


def test_handoff_import_strips_forged_eqr_and_stage6_verdict_requires_draft_tie(
    workspace: Path, tmp_path: Path
) -> None:
    question = "How do chokepoints constrain the corridor?"
    findings = "\n".join(
        [
            NORTH_STAR,
            standard_opening("MOD1004AA-1"),
            "Format: report.",
            "The assignment question is answered.",
            CLAIM_CHECKS,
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
    assert eqr_verdict("MOD1004AA-1", "6") is None
    assert eqr_verdict("MOD1004AA-1", "9") is None

    # Remapped import also strips eqr verdicts while rewriting identifiers.
    preview2 = essay_handoff("import", "preview", archive_path=str(bundle))
    assert preview2["ok"] is True, preview2
    imported2 = essay_handoff("import", "save", archive_path=str(bundle))
    assert imported2["ok"] is True, imported2
    assert imported2["essay_id"] == "MOD1004AA-2"
    state2 = load_state("MOD1004AA-2")
    assert state2["essay_id"] == "MOD1004AA-2"
    assert "eqr" not in state2
    assert eqr_verdict("MOD1004AA-2", "6") is None

    # Stage 6 eqr_verdict requires non-empty matching draft_text when word_opened is False.
    seq = open_sequence()
    draft_look = f"This report answers the assignment. {question}"
    plant_saved_draft(seq, draft_look)
    state = load_state(seq)
    for bad_extra in ({}, {"draft_text": "   \n"}, {"draft_text": "Different draft."}):
        state["eqr"] = {
            "6": {
                "verdict": "PASS",
                "seat": "reviewer",
                "stage": "6",
                "word_opened": False,
                "findings": findings,
                **bad_extra,
            }
        }
        save_state(seq, state)
        assert eqr_verdict(seq, "6") is None

    state["eqr"]["6"]["draft_text"] = draft_look
    save_state(seq, state)
    assert eqr_verdict(seq, "6") == "PASS"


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


def test_import_rejects_apfs_case_collisions_single_open_and_curtain_safe_format_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.tool_reply import hide_curtain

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

    # 2. Wrong format reason does not get swallowed by hide_curtain().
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
    assert hide_curtain(res_fmt["reason"]) == res_fmt["reason"]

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
