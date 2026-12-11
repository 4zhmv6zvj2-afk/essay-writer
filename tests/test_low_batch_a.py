"""Regression tests for security audit Low Batch A (CI, supply chain, permissions, paths)."""

from __future__ import annotations

import hashlib
import json
import os
import stat
from pathlib import Path
from typing import Any

import pytest
from helpers import ESSAY, open_sequence

from essay_writer import (
    assignment_gate,
    build_status,
    essay_draft,
    first_run_install,
    first_run_mac,
    incident,
    known_paths,
    mac_keys_dialog,
    new_version,
    quarantine,
    update,
    user_place,
)

REPO = Path(__file__).resolve().parents[1]


def test_ci_and_reproduce_workflows_harden_grep_wheel_and_ref_checks() -> None:
    ci = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "git ls-files -z" in ci
    assert "xargs -0 -r grep -noE --" in ci
    assert "xargs -0 -r grep -nE --" in ci
    assert "pip install --require-hashes -r requirements-runtime.txt" in ci
    assert "pip install --no-deps dist/*.whl" in ci

    reproduce = (REPO / ".github" / "workflows" / "reproduce.yml").read_text(encoding="utf-8")
    assert "\nenv:\n  GH_TOKEN:" not in reproduce
    assert "Verify the checked-out tag sits on main" in reproduce
    assert "git merge-base --is-ancestor" in reproduce
    assert "'--jq' '.draft'" not in reproduce  # uses --jq '.draft'
    assert "--jq '.draft'" in reproduce

    gates = (REPO / "tools" / "run_gates.py").read_text(encoding="utf-8")
    assert '"--no-build-isolation"' in gates
    assert '"uv", "sync"' not in gates


def test_upload_checksum_rejects_malformed_and_conflicting_sha256sums(tmp_path: Path) -> None:
    archive = tmp_path / "release.zip"
    archive.write_bytes(b"zip-bytes")
    digest_a = hashlib.sha256(b"zip-bytes").hexdigest()
    digest_b = hashlib.sha256(b"other").hexdigest()

    sums = tmp_path / "SHA256SUMS"
    sums.write_text(f"not-a-hash  {archive.name}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="malformed"):
        first_run_install._upload_checksum(archive, None)

    sums.write_text(f"malformed-line\n{digest_a}  {archive.name}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="malformed"):
        first_run_install._upload_checksum(archive, None)

    sums.write_text(
        f"{digest_a}  {archive.name}\n{digest_b}  {archive.name}\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="conflicting"):
        first_run_install._upload_checksum(archive, None)

    sums.write_text(
        f"# header comment\n\n{digest_a}  *{archive.name}\n",
        encoding="utf-8",
    )
    matched, label = first_run_install._upload_checksum(archive, None)
    assert matched == digest_a
    assert label == f"SHA256SUMS ({archive.name})"


def test_download_grok_installer_rejects_oversize_and_cleans_tempdir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    created_dirs: list[Path] = []
    real_mkdtemp = first_run_install.tempfile.mkdtemp

    def tracking_mkdtemp(*, prefix: str = "") -> str:
        path = Path(real_mkdtemp(prefix=prefix, dir=tmp_path))
        created_dirs.append(path)
        return str(path)

    monkeypatch.setattr(first_run_install.shutil, "which", lambda _name: "/usr/bin/curl")
    monkeypatch.setattr(first_run_install.tempfile, "mkdtemp", tracking_mkdtemp)
    monkeypatch.setattr(first_run_install, "MAX_GROK_INSTALLER_BYTES", 32)

    def fake_run(argv: list[str], **_kwargs: Any) -> Any:
        out_path = Path(argv[argv.index("-o") + 1])
        out_path.write_bytes(b"x" * 64)

        class _Completed:
            returncode = 0
            stdout = ""
            stderr = ""

        return _Completed()

    monkeypatch.setattr(first_run_install.subprocess, "run", fake_run)
    result = first_run_install._download_grok_installer()
    assert result["returncode"] == 1
    assert result["reason"] == "grok-install-download-failed"
    assert created_dirs and not created_dirs[0].exists()


def test_quarantine_and_mac_copy_reject_symlinks_preserve_marks_and_skip_zips(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = tmp_path / "secret.docx"
    secret.write_bytes(b"secret-docx")
    link = tmp_path / "link.docx"
    link.symlink_to(secret)

    mac = tmp_path / "mac"
    mac.mkdir()

    refused = first_run_mac.copy_deliverable_to_mac(link, mac_dir=mac)
    assert refused["ok"] is False
    assert refused["copied"] is False
    assert not (mac / "link.docx").exists()

    removed_calls: list[Path] = []
    monkeypatch.setattr(
        os,
        "removexattr",
        lambda path, _name, **_kwargs: removed_calls.append(Path(path)),
        raising=False,
    )
    clear_sym = quarantine.clear_mac_quarantine(link)
    assert clear_sym["noop"] is True
    assert removed_calls == []

    # App-generated .zip keeps quarantine (skipped=True); .docx clears quarantine.
    out = workspace / "Essay-writer" / "MOD1011AA" / "versions" / "1" / "output"
    out.mkdir(parents=True)
    gen_zip = out / "papers.zip"
    gen_zip.write_bytes(b"PK\x05\x06" + b"\x00" * 18)
    zip_reply = first_run_mac.copy_deliverable_to_mac(gen_zip, mac_dir=mac)
    assert zip_reply["copied"] is True
    assert zip_reply["quarantine"]["skipped"] is True
    assert zip_reply["quarantine"]["reason"] == "archive-keeps-quarantine"

    # Non-generated copy preserves quarantine xattr across replace_bytes.
    loose_src = tmp_path / "Downloads" / "draft.docx"
    loose_src.parent.mkdir()
    loose_src.write_bytes(b"user-draft")
    attrs: dict[tuple[Path, str], bytes] = {
        (loose_src, "com.apple.quarantine"): b"0083;00000000;Safari"
    }

    def _getxattr(path: Any, name: str, **_k: Any) -> bytes:
        key = (Path(path), name)
        if key not in attrs:
            raise OSError("xattr absent")
        return attrs[key]

    monkeypatch.setattr(os, "getxattr", _getxattr, raising=False)

    def _setxattr(path: Any, name: str, value: bytes, **_k: Any) -> None:
        attrs[(Path(path), name)] = bytes(value)

    monkeypatch.setattr(os, "setxattr", _setxattr, raising=False)
    loose_reply = first_run_mac.copy_deliverable_to_mac(loose_src, mac_dir=mac)
    assert loose_reply["copied"] is True
    assert loose_reply["quarantine"]["skipped"] is True
    assert attrs.get((mac / "draft.docx", "com.apple.quarantine")) == b"0083;00000000;Safari"


def test_incident_support_zip_mode_0600_and_sequence_length_cap(tmp_path: Path) -> None:
    dest = tmp_path / "support.zip"
    incident._write_zip(dest, [("a.txt", b"hello")])
    assert dest.is_file()
    assert stat.S_IMODE(dest.stat().st_mode) == 0o600

    long_seq = "MOD1004AA-" + ("9" * 200)
    assert incident._sequence({"essay_id": long_seq}) == ""
    assert incident._kept_sequence(long_seq) == ""
    assert incident._kept_sequence("MOD1004AA-1") == "MOD1004AA-1"


def test_update_lock_private_dir_and_rejects_symlinks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ESSAY_WRITER_UPDATE_LOCK", raising=False)
    monkeypatch.setattr(update.tempfile, "gettempdir", lambda: str(tmp_path))
    lock_path = update._lock_path()
    assert lock_path.parent != tmp_path
    with update._update_lock():
        assert lock_path.is_file()
        assert stat.S_IMODE(lock_path.parent.stat().st_mode) == 0o700
        assert stat.S_IMODE(lock_path.stat().st_mode) == 0o600

    sym_target = tmp_path / "real.lock"
    sym_target.write_bytes(b"")
    sym_lock = tmp_path / "sym.lock"
    sym_lock.symlink_to(sym_target)
    monkeypatch.setenv("ESSAY_WRITER_UPDATE_LOCK", str(sym_lock))
    with pytest.raises(update.UpdateError, match="symbolic link"):
        with update._update_lock():
            pass


def test_mac_keys_dialog_refuses_repo_mkdir(tmp_path: Path) -> None:
    target_dir = known_paths.repo_root() / "src" / "essay_writer" / "nonexistent_keys_dir"
    assert not target_dir.exists()
    with pytest.raises(mac_keys_dialog.RepoSaveRefused):
        mac_keys_dialog._persist_updates(
            tmp_path / "setup.json",
            target_dir / "setup.secrets.json",
            {"OPENALEX_API_KEY": "ok-123"},
        )
    assert not target_dir.exists()


def test_assignment_gate_build_status_known_paths_new_version_and_user_place_confinement(
    workspace: Path, tmp_path: Path
) -> None:
    seq1 = open_sequence()
    open_sequence()

    # 1. assignment_gate._scheme_file ignores symlinks and passes essay_id confinement
    scheme_real = tmp_path / "outside-scheme.txt"
    scheme_real.write_text("secret rubric", encoding="utf-8")
    mod_folder = workspace / "Essay-writer" / ESSAY
    (mod_folder / "mark-scheme.txt").symlink_to(scheme_real)
    assert assignment_gate._scheme_file(seq1) == ""

    # 2. build_status._load_payload refuses index entries pointing outside Essay-writer
    outside_session = tmp_path / ".build-session.json"
    outside_session.write_text(json.dumps({"pid": 999999, "activity": "x"}), encoding="utf-8")
    index_path = workspace / ".build-sessions.json"
    index_path.write_text(json.dumps({seq1: str(outside_session)}), encoding="utf-8")
    assert build_status._load_payload(seq1) is None
    assert outside_session.is_file()  # must not be unlinked

    # 3. known_paths excludes sibling sequence versions/<other> and _gathered_texts skips external files
    seq2_note = workspace / "Essay-writer" / ESSAY / "versions" / "2" / "tracking" / "notes.md"
    seq2_note.parent.mkdir(parents=True, exist_ok=True)
    seq2_note.write_text("sibling secret note", encoding="utf-8")
    assert known_paths.allow_research_path(seq1, str(seq2_note), save=False)["allowed"] is False

    external_doc = tmp_path / "outside.txt"
    external_doc.write_text("outside body", encoding="utf-8")
    assert essay_draft._gathered_texts(seq1, [{"locator": str(external_doc)}]) == {}

    # 4. new_version._file_still_there rejects traversal and symlinks outside workspace
    assert new_version._file_still_there({"path": "../outside.txt"}) is False
    assert new_version._file_still_there({"path": "/etc/passwd"}) is False
    sym_paper = workspace / "uploads" / "sym.pdf"
    sym_paper.parent.mkdir(parents=True, exist_ok=True)
    sym_paper.symlink_to(external_doc)
    assert new_version._file_still_there({"path": "uploads/sym.pdf"}) is False

    # 5. user_place._folder refuses arbitrary host folders, hidden folders, and symlinks
    hidden_ws = workspace / ".hidden-folder"
    hidden_ws.mkdir()
    sym_ws = workspace / "sym-folder"
    sym_ws.symlink_to(workspace / "Essay-writer" / ESSAY)
    assert user_place._folder(str(known_paths.repo_root() / "src")) is None
    assert user_place._folder(str(hidden_ws)) is None
    assert user_place._folder(str(sym_ws)) is None
    assert user_place._folder(str(workspace / "Essay-writer" / ESSAY)) is not None
