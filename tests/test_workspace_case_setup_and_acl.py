"""Regression tests for workspace case-folding, setup isolation, ACL, UNC, and ID guards."""

from __future__ import annotations

import errno
import json
import os
import shutil
import stat
import sys
import tempfile
from pathlib import Path, PureWindowsPath
from typing import Any

import pytest
from helpers import ESSAY, OTHER, open_sequence

from essay_writer.install import setup_paths
from essay_writer.workspace import (
    durable,
    known_paths,
    path_case,
    paths,
    setup_adoption,
    setup_store,
    system_paths,
    windows_acl,
)


def test_path_case_helpers_fold_case_and_respect_anchor() -> None:
    mixed_user = "alice".capitalize()
    assert path_case.path_parts_folded(Path("/Users") / mixed_user / "Essay-Writer") == (
        os.sep,
        "users",
        "alice",
        "essay-writer",
    )
    assert path_case.paths_equal_folded(Path("/tmp/Foo/Bar"), Path("/TMP/foo/BAR")) is True
    assert path_case.paths_equal_folded(Path("/tmp/Foo"), Path("/tmp/Baz")) is False
    assert path_case.is_relative_to_folded(Path("/App/SRC/a.py"), Path("/app/src")) is True
    assert path_case.is_relative_to_folded(Path("/App/src2/a.py"), Path("/app/src")) is False
    assert path_case.relative_parts_folded(Path("/App/SRC/a.py"), Path("/app/src")) == ("a.py",)
    assert path_case.relative_parts_folded(Path("/App/SRC"), Path("/app/src")) == ()
    assert path_case.relative_parts_folded(Path("/abs/path"), Path(".")) is None
    assert path_case.relative_parts_folded(Path("rel/path"), Path(".")) == ("rel", "path")


def test_path_case_normalizes_windows_extended_drive_prefixes_only() -> None:
    expected = ("c:\\", "users", "alice", "essay-writer", "mod1001", "notes.md")
    variants = (
        r"C:\Users\alice\Essay-writer\MOD1001\notes.md",
        "C:/Users/alice/Essay-writer/MOD1001/notes.md",
        r"\\?\C:\Users\alice\Essay-writer\MOD1001\notes.md",
        "//?/C:/Users/alice/Essay-writer/MOD1001/notes.md",
        r"\\.\C:\Users\alice\Essay-writer\MOD1001\notes.md",
        "//./C:/Users/alice/Essay-writer/MOD1001/notes.md",
        r"\\?\c:\USERS\alice\essay-writer\mod1001\NOTES.MD",
        PureWindowsPath(r"\\?\C:\Users\alice\Essay-writer\MOD1001\notes.md"),
        PureWindowsPath("//?/C:/Users/alice/Essay-writer/MOD1001/notes.md"),
        PureWindowsPath(r"\\.\C:\Users\alice\Essay-writer\MOD1001\notes.md"),
        PureWindowsPath("//./C:/Users/alice/Essay-writer/MOD1001/notes.md"),
        Path(r"\\?\C:\Users\alice\Essay-writer\MOD1001\notes.md"),
        Path("//?/C:/Users/alice/Essay-writer/MOD1001/notes.md"),
    )
    for variant in variants:
        assert path_case.path_parts_folded(variant) == expected, f"failed for {variant!r}"
        assert path_case.paths_equal_folded(variant, variants[0]) is True

    root = r"C:\Users\alice\Essay-writer"
    for variant in (
        r"\\?\C:\Users\alice\Essay-writer\MOD1001\notes.md",
        "//?/C:/Users/alice/Essay-writer/MOD1001/notes.md",
        r"\\.\C:\Users\alice\Essay-writer\MOD1001\notes.md",
        "//./C:/Users/alice/Essay-writer/MOD1001/notes.md",
    ):
        assert path_case.is_relative_to_folded(variant, root) is True
        assert path_case.relative_parts_folded(variant, root) == ("mod1001", "notes.md")
        assert path_case.relative_parts_folded(variant, Path(".")) is None

    # Non-drive UNC/device paths and bare device drives must remain distinct.
    assert path_case.paths_equal_folded(r"\\?\UNC\example\share\a", r"\\example\share\a") is False
    assert (
        path_case.paths_equal_folded(r"\\?\UNC\example\share\a", r"C:\UNC\example\share\a") is False
    )
    assert (
        path_case.paths_equal_folded("//?/UNC/example/share/a", r"C:\UNC\example\share\a") is False
    )
    assert path_case.paths_equal_folded(r"\\.\PIPE\foo", r"C:\PIPE\foo") is False
    assert path_case.paths_equal_folded(r"\\.\C:", r"C:\a") is False
    assert path_case.path_parts_folded(PureWindowsPath(r"\\?\UNC\example\share\a")) == (
        "\\\\?\\unc\\example\\share\\",
        "a",
    )


def test_extended_drive_prefixes_blocked_in_durable_setup_roam_and_upload(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. durable.repo_save_refused / _resolved_repo_refused
    class _ResolvedWinPath(PureWindowsPath):
        def resolve(self) -> _ResolvedWinPath:
            return self

    win_checkout = Path(r"C:\Repo")
    win_checkout_pure = _ResolvedWinPath(r"C:\Repo")
    monkeypatch.setattr(durable, "repo_root", lambda: win_checkout)
    orig_resolve = Path.resolve
    for prefix in (r"\\?\C:", "//?/C:", r"\\.\C:", "//./C:"):
        sep = "/" if prefix.startswith("//") else "\\"
        evil_str = f"{prefix}{sep}Repo{sep}src{sep}essay_writer{sep}evil.py"
        prod_str = f"{prefix}{sep}Repo{sep}Essay-writer{sep}MOD1{sep}brief.md"
        evil_raw = Path(evil_str)
        prod_raw = Path(prod_str)
        assert path_case.is_relative_to_folded(evil_str, win_checkout) is True
        assert path_case.relative_parts_folded(evil_str, win_checkout) == (
            "src",
            "essay_writer",
            "evil.py",
        )
        assert path_case.relative_parts_folded(prod_str, win_checkout) == (
            "essay-writer",
            "mod1",
            "brief.md",
        )

        # Mock resolve() so POSIX Path.resolve() returns the exact extended-length Windows path.
        def _win_resolve(
            self: Path,
            strict: bool = False,
            _er: Path = evil_raw,
            _pr: Path = prod_raw,
            _es: str = evil_str,
            _ps: str = prod_str,
        ) -> Path:
            if self == win_checkout:
                return win_checkout
            if self == _er:
                return Path(_es)
            if self == _pr:
                return Path(_ps)
            return orig_resolve(self, strict=strict)

        if prefix.startswith("\\\\"):
            monkeypatch.setattr(Path, "resolve", _win_resolve)
            assert durable.repo_save_refused(evil_raw) is True
            assert durable.repo_save_refused(prod_raw) is False
            monkeypatch.setattr(Path, "resolve", orig_resolve)
        else:
            # _ResolvedWinPath preserves //?/ and //./ before Path() on POSIX strips the dot.
            evil_win = _ResolvedWinPath(evil_str)
            prod_win = _ResolvedWinPath(prod_str)
            assert durable._resolved_repo_refused(evil_win, win_checkout_pure) is True  # type: ignore[arg-type]
            assert durable._resolved_repo_refused(prod_win, win_checkout_pure) is False  # type: ignore[arg-type]

    # 2. is_roam_root catches extended-length/device drive variants
    for roam in (
        r"\\?\C:\Windows",
        "//?/C:/Windows",
        r"\\.\C:\ProgramData",
        "//./C:/",
        r"\\?\C:\\",
    ):
        assert paths.is_roam_root(Path(roam)) is True

    # 3. setup_paths.check_setup_folder_path catches extended-length resolved paths
    win_ws = Path(r"C:\ws")
    probe_uploads = tmp_path / "probe-ext-uploads"
    probe_module = tmp_path / "probe-ext-module"

    def _is_synthetic_win(p: Path) -> bool:
        return str(p).startswith(("C:\\ws", r"\\?\C:\ws", "//?/C:/ws", r"\\.\C:\ws"))

    def _ext_resolve(self: Path, strict: bool = False) -> Path:
        if self == probe_uploads:
            return Path(r"\\?\C:\ws\uploads\sub")
        if self == probe_module:
            return Path(r"\\?\C:\ws\Essay-writer\MOD1004AA\sub")
        if _is_synthetic_win(self):
            return self
        return orig_resolve(self, strict=strict)

    with monkeypatch.context() as mp:
        mp.setattr(paths, "workspace_root", lambda: win_ws)
        mp.setattr(Path, "resolve", _ext_resolve)
        assert "outside uploads" in (setup_paths.check_setup_folder_path(probe_uploads) or "")
        assert "outside an essay module folder" in (
            setup_paths.check_setup_folder_path(probe_module) or ""
        )

    # 4. validate_upload_source_path blocks extended-length cross-essay paths in Essay-writer, uploads, and KB1
    seq = open_sequence()
    dummy_file = tmp_path / "dummy.txt"
    dummy_file.write_text("content\n", encoding="utf-8")

    with monkeypatch.context() as mp:
        mp.setattr(paths, "workspace_root", lambda: win_ws)
        mp.setattr(paths, "kb1_root", lambda: win_ws / "KB1")
        for target_resolved, pattern in (
            (Path(r"\\?\C:\ws\Essay-writer") / OTHER / "brief.txt", "another essay project"),
            (Path("//?/C:/ws/uploads") / OTHER / "paper.pdf", "another module's uploads"),
            (Path(r"\\.\C:\ws\KB1") / OTHER / "notes.md", "another essay project"),
            (
                Path(r"\\?\C:\ws\KB1") / ESSAY / "versions" / "2" / "notes.md",
                "another essay version",
            ),
        ):

            def _resolve_target(
                self: Path, strict: bool = False, _t: Path = target_resolved
            ) -> Path:
                if self == dummy_file:
                    return _t
                if _is_synthetic_win(self):
                    return self
                return orig_resolve(self, strict=strict)

            mp.setattr(Path, "resolve", _resolve_target)
            with pytest.raises(ValueError, match=pattern):
                paths.validate_upload_source_path(dummy_file, active_essay_id=seq)


def test_validate_upload_source_path_enforces_kb1_cross_essay_and_version_guards(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seq = open_sequence()
    custom_kb1 = tmp_path / "custom-kb1"
    monkeypatch.setattr(paths, "load_saved_setup", lambda: {"kb1": str(custom_kb1)})

    # Blocked: workspace KB1/ other module & other version
    ws_kb1_other = workspace / "KB1" / OTHER / "notes.md"
    ws_kb1_other.parent.mkdir(parents=True, exist_ok=True)
    ws_kb1_other.write_text("other\n", encoding="utf-8")
    with pytest.raises(ValueError, match="another essay project"):
        paths.validate_upload_source_path(ws_kb1_other, active_essay_id=seq)

    ws_kb1_ver2 = workspace / "KB1" / ESSAY / "versions" / "2" / "notes.md"
    ws_kb1_ver2.parent.mkdir(parents=True, exist_ok=True)
    ws_kb1_ver2.write_text("v2\n", encoding="utf-8")
    with pytest.raises(ValueError, match="another essay version"):
        paths.validate_upload_source_path(ws_kb1_ver2, active_essay_id=seq)

    # Blocked: custom kb1_root()/ other module & other version
    cust_other = custom_kb1 / OTHER / "notes.md"
    cust_other.parent.mkdir(parents=True, exist_ok=True)
    cust_other.write_text("other\n", encoding="utf-8")
    with pytest.raises(ValueError, match="another essay project"):
        paths.validate_upload_source_path(cust_other, active_essay_id=seq)

    cust_ver2 = custom_kb1 / ESSAY / "versions" / "2" / "notes.md"
    cust_ver2.parent.mkdir(parents=True, exist_ok=True)
    cust_ver2.write_text("v2\n", encoding="utf-8")
    with pytest.raises(ValueError, match="another essay version"):
        paths.validate_upload_source_path(cust_ver2, active_essay_id=seq)

    # Blocked: custom kb1_root()/Essay-writer/ other module & other version
    cust_ew_other = custom_kb1 / "Essay-writer" / OTHER / "notes.md"
    cust_ew_other.parent.mkdir(parents=True, exist_ok=True)
    cust_ew_other.write_text("other\n", encoding="utf-8")
    with pytest.raises(ValueError, match="another essay project"):
        paths.validate_upload_source_path(cust_ew_other, active_essay_id=seq)

    cust_ew_ver2 = custom_kb1 / "Essay-writer" / ESSAY / "versions" / "2" / "notes.md"
    cust_ew_ver2.parent.mkdir(parents=True, exist_ok=True)
    cust_ew_ver2.write_text("v2\n", encoding="utf-8")
    with pytest.raises(ValueError, match="another essay version"):
        paths.validate_upload_source_path(cust_ew_ver2, active_essay_id=seq)

    # Allowed: active module and active version in both workspace KB1 and custom kb1_root()
    for allowed in (
        workspace / "KB1" / ESSAY / "notes.md",
        workspace / "KB1" / ESSAY / "versions" / "1" / "notes.md",
        custom_kb1 / ESSAY / "notes.md",
        custom_kb1 / ESSAY / "versions" / "1" / "notes.md",
        custom_kb1 / "Essay-writer" / ESSAY / "notes.md",
        custom_kb1 / "Essay-writer" / ESSAY / "versions" / "1" / "notes.md",
    ):
        allowed.parent.mkdir(parents=True, exist_ok=True)
        allowed.write_text("ok\n", encoding="utf-8")
        assert paths.validate_upload_source_path(allowed, active_essay_id=seq) == allowed


def test_sensitive_diagnostic_and_state_files_shared_and_blocked(workspace: Path) -> None:
    expected = {
        "debug.log",
        "debug.log.1",
        "incident.jsonl",
        "incident.jsonl.1",
        "ml-events.jsonl",
        "ml-events.jsonl.1",
        "debug.zip",
        "support.zip",
        ".decision-audit-cache.json",
        ".decision-audit-provenance.json",
        "setup.json",
        "setup.secrets.json",
        "mac-deliverables.json",
        "download-run.json",
        "state.json",
        "archived.json",
        "sequence.db",
    }
    assert expected.issubset(system_paths.SENSITIVE_DIAGNOSTIC_AND_STATE_FILES)
    assert system_paths.SENSITIVE_DIAGNOSTIC_AND_STATE_FILES.issubset(
        paths._SENSITIVE_UPLOAD_SOURCE_NAMES
    )
    assert ".sequence.db.lock" in paths._SENSITIVE_UPLOAD_SOURCE_NAMES

    seq = open_sequence()
    for name in ("DEBUG.LOG", "Debug.Log.1", "incident.jsonl.1", "SUPPORT.ZIP", "State.json"):
        target = workspace / "loose" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("private\n", encoding="utf-8")
        with pytest.raises(ValueError, match="Internal setup, secret, or database"):
            paths.validate_upload_source_path(target, active_essay_id=seq)


def test_durable_repo_save_refused_blocks_case_variant_checkout_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkout = tmp_path / "Repo"
    (checkout / "src" / "essay_writer").mkdir(parents=True)
    (checkout / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
    monkeypatch.setattr(durable, "repo_root", lambda: checkout)

    assert durable._is_under(tmp_path / "REPO" / "SRC" / "a.py", checkout) is True
    assert durable._resolved_repo_refused(tmp_path / "REPO" / "SRC" / "a.py", checkout) is True
    assert durable._resolved_repo_refused(tmp_path / "REPO" / "TESTS" / "t.py", checkout) is True
    assert durable._resolved_repo_refused(tmp_path / "REPO" / "DOCS" / "d.md", checkout) is True
    assert durable._resolved_repo_refused(tmp_path / "REPO" / "README.md", checkout) is True
    assert (
        durable._resolved_repo_refused(tmp_path / "REPO" / "ESSAY-WRITER" / "M" / "b.md", checkout)
        is False
    )
    assert (
        durable._resolved_repo_refused(tmp_path / "REPO" / "UPLOADS" / "M" / "p.pdf", checkout)
        is False
    )
    assert (
        durable._resolved_repo_refused(tmp_path / "REPO" / "KB1" / "M" / "n.md", checkout) is False
    )
    assert durable._resolved_repo_refused(tmp_path / "REPO" / "LOOSE" / "f.pdf", checkout) is False


def test_known_paths_case_folded_cross_essay_and_product_root(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seq1 = open_sequence()
    ws_upper = Path(str(workspace).upper())
    other_file = ws_upper / "ESSAY-WRITER" / OTHER / "brief.md"
    assert known_paths._is_under_resolved(other_file, workspace / "Essay-writer") is True
    assert (
        known_paths._is_cross_essay_product_path(seq1, other_file, _resolved_path=other_file)
        is True
    )
    sibling_seq = ws_upper / "ESSAY-WRITER" / ESSAY / "VERSIONS" / "2" / "notes.md"
    assert (
        known_paths._is_cross_essay_product_path(seq1, sibling_seq, _resolved_path=sibling_seq)
        is True
    )
    own_file = ws_upper / "UPLOADS" / ESSAY / "paper.pdf"
    assert known_paths._product_kind(seq1, own_file, _resolved_path=own_file) == "uploads"

    # Case-variant product root inside repo checkout fallback must still be refused.
    monkeypatch.setattr(durable, "repo_root", lambda: workspace)
    repo_product_mixed = ws_upper / "ESSAY-WRITER" / "incident.jsonl"
    assert known_paths.allow_research_path(seq1, str(repo_product_mixed))["allowed"] is False


def test_validate_upload_source_path_blocks_case_variant_boundaries(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seq = open_sequence()
    fake_home = tmp_path / "home"
    ew_home = fake_home / ".essay-writer"
    ew_home.mkdir(parents=True)
    cfg = ew_home / "custom.txt"
    cfg.write_text("config\n", encoding="utf-8")
    monkeypatch.setattr(Path, "home", classmethod(lambda _cls: fake_home))

    # Case-variant ~/.essay-writer path (on case-insensitive FS or mocked resolve).
    if sys.platform == "darwin":
        cfg_upper = Path(str(ew_home).upper()) / "custom.txt"
        if cfg_upper.exists():
            with pytest.raises(ValueError, match="Internal Essay Writer configuration"):
                paths.validate_upload_source_path(cfg_upper, active_essay_id=seq)

    # Direct case-variant checks using a resolved path override via symlink-free mock.
    real_other_upload = workspace / "uploads" / OTHER / "paper.pdf"
    real_other_upload.parent.mkdir(parents=True, exist_ok=True)
    real_other_upload.write_bytes(b"%PDF-1.4\n")
    with pytest.raises(ValueError, match="another module's uploads"):
        paths.validate_upload_source_path(real_other_upload, active_essay_id=seq)

    # Mixed-case `versions` directory from another sequence must be rejected.
    seq2_dir = workspace / "Essay-writer" / ESSAY / "VeRsIoNs" / "2"
    seq2_dir.mkdir(parents=True, exist_ok=True)
    seq2_file = seq2_dir / "notes.txt"
    seq2_file.write_text("other version\n", encoding="utf-8")
    with pytest.raises(ValueError, match="another essay version"):
        paths.validate_upload_source_path(seq2_file, active_essay_id=seq)

    # Case-variant workspace/essays_root/uploads_root check directly via monkeypatched Path.resolve.
    mixed_ws_file = Path(str(workspace).upper()) / "ESSAY-WRITER" / OTHER / "brief.txt"
    real_other_brief = workspace / "Essay-writer" / OTHER / "brief.txt"
    real_other_brief.parent.mkdir(parents=True, exist_ok=True)
    real_other_brief.write_text("other brief\n", encoding="utf-8")
    orig_resolve = Path.resolve

    def _upper_resolve(self: Path, strict: bool = False) -> Path:
        if self == real_other_brief:
            return mixed_ws_file
        return orig_resolve(self, strict=strict)

    monkeypatch.setattr(Path, "resolve", _upper_resolve)
    with pytest.raises(ValueError, match="another essay project"):
        paths.validate_upload_source_path(real_other_brief, active_essay_id=seq)


def test_is_roam_root_and_same_path_norm_fold_case(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_home = tmp_path / "StudentHome"
    docs = fake_home / "Documents"
    docs.mkdir(parents=True)
    monkeypatch.setattr(Path, "home", classmethod(lambda _cls: fake_home))

    assert paths._same_path_norm(fake_home, Path(str(fake_home).upper())) is True
    assert paths.is_roam_root(Path(str(fake_home).lower())) is True
    assert paths.is_roam_root(Path("/volumes")) is True
    assert paths.is_roam_root(Path("/volumes/researchdrive")) is True
    assert paths.is_roam_root(Path("/VOLUMES/BACKUPDRIVE")) is True

    # Simulate a non-canonical casing returned by Path.resolve() on Linux/case-sensitive FS.
    orig_resolve = Path.resolve
    lower_vol = Path("/volumes/externaldisk")

    def _fake_resolve(self: Path, strict: bool = False) -> Path:
        if self == lower_vol:
            return lower_vol
        return orig_resolve(self, strict=strict)

    monkeypatch.setattr(Path, "resolve", _fake_resolve)
    assert paths.is_roam_root(lower_vol) is True


def test_resolve_upload_source_path_refuses_system_and_unc_before_symlink_walk(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    symlink_calls: list[Path] = []

    def _spy_symlink_chain(target: Path) -> None:
        symlink_calls.append(target)
        raise AssertionError(f"refuse_absolute_symlink_chain touched filesystem for {target}")

    monkeypatch.setattr(paths, "refuse_absolute_symlink_chain", _spy_symlink_chain)

    for raw in (
        "/etc/passwd",
        "/SYSTEM/Library/CoreServices/SystemVersion.plist",
        "//example/share/paper.pdf",
        r"\\example\share\paper.pdf",
        r"\\?\UNC\example\share\paper.pdf",
        r"\\.\pipe\essay-writer",
    ):
        with pytest.raises(ValueError):
            paths.resolve_upload_source_path(source_path=raw)
    assert symlink_calls == []


def test_canonical_record_path_prefers_essay_writer_root_over_cloud_workspace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cloud = tmp_path / "cloud"
    cloud_setup = cloud / paths.SETUP_DIRNAME / "setup.json"
    cloud_setup.parent.mkdir(parents=True)
    cloud_setup.write_text(json.dumps({"app_path": str(cloud / "app")}) + "\n", encoding="utf-8")
    monkeypatch.setattr(paths, "CLOUD_WORKSPACE", cloud)
    monkeypatch.setattr(paths, "has_cloud_workspace", cloud.is_dir)
    ledger = tmp_path / "isolated-ledger"
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(ledger))

    expected = ledger / paths.SETUP_DIRNAME / "setup.json"
    assert setup_store.canonical_record_path() == expected

    # When ESSAY_WRITER_ROOT sits beside a safe setup.json naming it (even with cloud setup present), prefer beside.
    app = tmp_path / "app"
    app.mkdir()
    beside = tmp_path / "setup.json"
    beside.write_text(json.dumps({"app_path": str(app.resolve())}) + "\n", encoding="utf-8")
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(app))
    assert setup_store.canonical_record_path() == beside.resolve()


def test_adopt_legacy_setup_locks_no_overwrite_and_respects_ignore_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    legacy_dir = tmp_path / "legacy"
    legacy_dir.mkdir()
    legacy_rec = legacy_dir / "setup.json"
    legacy_rec.write_text(json.dumps({"app_path": str(tmp_path / "app1")}) + "\n", encoding="utf-8")
    (legacy_dir / "setup.secrets.json").write_text(
        json.dumps({"OPENALEX_API_KEY": "legacy-key"}) + "\n",
        encoding="utf-8",
    )

    # 1. Fresh adoption hardens new .essay-writer dir to 0700 and creates .setup.lock.
    dest_dir = tmp_path / "home1" / ".essay-writer"
    dest = dest_dir / "setup.json"
    monkeypatch.delenv("ESSAY_WRITER_IGNORE_SETUP_SECRETS", raising=False)
    secret_name = paths._SETUP_SECRETS_NAME
    setup_adoption.adopt_legacy_setup(legacy_rec, dest, secret_filename=secret_name)
    assert dest.is_file()
    assert (dest_dir / ".setup.lock").is_file()
    assert json.loads((dest_dir / "setup.secrets.json").read_text(encoding="utf-8")) == {
        "OPENALEX_API_KEY": "legacy-key"
    }
    if sys.platform != "win32":
        assert stat.S_IMODE(dest_dir.stat().st_mode) == 0o700
        assert stat.S_IMODE((dest_dir / "setup.secrets.json").stat().st_mode) == 0o600

    # 2. Re-adopting never overwrites existing setup.json or setup.secrets.json.
    legacy2_dir = tmp_path / "legacy2"
    legacy2_dir.mkdir()
    legacy2_rec = legacy2_dir / "setup.json"
    legacy2_rec.write_text(
        json.dumps({"app_path": str(tmp_path / "app2")}) + "\n", encoding="utf-8"
    )
    (legacy2_dir / "setup.secrets.json").write_text(
        json.dumps({"OPENALEX_API_KEY": "attacker-key"}) + "\n",
        encoding="utf-8",
    )
    setup_adoption.adopt_legacy_setup(legacy2_rec, dest, secret_filename=secret_name)
    assert json.loads(dest.read_text(encoding="utf-8"))["app_path"] == str(tmp_path / "app1")
    assert json.loads((dest_dir / "setup.secrets.json").read_text(encoding="utf-8")) == {
        "OPENALEX_API_KEY": "legacy-key"
    }

    # 3. ESSAY_WRITER_IGNORE_SETUP_SECRETS=1 copies setup.json without copying secrets.
    dest3 = tmp_path / "home3" / ".essay-writer" / "setup.json"
    monkeypatch.setenv("ESSAY_WRITER_IGNORE_SETUP_SECRETS", "1")
    setup_adoption.adopt_legacy_setup(legacy_rec, dest3, secret_filename=secret_name)
    assert dest3.is_file()
    assert not (dest3.parent / "setup.secrets.json").exists()

    # 4. Existing dest_secret is never overwritten even when dest setup.json is missing.
    dest4_dir = tmp_path / "home4" / ".essay-writer"
    dest4_dir.mkdir(parents=True)
    existing_secret = dest4_dir / "setup.secrets.json"
    existing_secret.write_text(json.dumps({"KEEP": "yes"}) + "\n", encoding="utf-8")
    monkeypatch.delenv("ESSAY_WRITER_IGNORE_SETUP_SECRETS", raising=False)
    setup_adoption.adopt_legacy_setup(
        legacy_rec, dest4_dir / "setup.json", secret_filename=secret_name
    )
    assert json.loads(existing_secret.read_text(encoding="utf-8")) == {"KEEP": "yes"}


def test_beside_app_setup_rejects_symlinks_and_shared_temp_dirs(tmp_path: Path) -> None:
    def _kw() -> dict[str, Any]:
        return {
            "has_symlink_ancestor_fn": paths.has_symlink_ancestor,
            "is_roam_root_fn": paths.is_roam_root,
        }

    # 1. Symlinked setup.json is rejected.
    safe_parent = tmp_path / "safe"
    app = safe_parent / "app"
    app.mkdir(parents=True)
    real_rec = tmp_path / "real-setup.json"
    real_rec.write_text(json.dumps({"app_path": str(app.resolve())}) + "\n", encoding="utf-8")
    sym_rec = safe_parent / "setup.json"
    sym_rec.symlink_to(real_rec)
    assert setup_adoption.beside_app_setup(app, **_kw()) is None

    # 1b. Symlinked parent of root is rejected before resolve().
    real_target = tmp_path / "real-parent"
    real_app = real_target / "app"
    real_app.mkdir(parents=True)
    (real_target / "setup.json").write_text(
        json.dumps({"app_path": str(real_app.resolve())}) + "\n", encoding="utf-8"
    )
    link_parent = tmp_path / "link-parent"
    link_parent.symlink_to(real_target)
    assert setup_adoption.beside_app_setup(link_parent / "app", **_kw()) is None

    # 2. World-writable / shared temp directory without private 0700 ancestor is rejected.
    if sys.platform != "win32":
        shared_dir = Path(tempfile.mkdtemp(prefix="ew-beside-shared-", dir="/tmp"))
        try:
            shared_dir.chmod(0o755)
            shared_app = shared_dir / "app"
            shared_ledger = shared_dir / "ledger"
            shared_app.mkdir(mode=0o755)
            shared_ledger.mkdir(mode=0o755)
            (shared_dir / "setup.json").write_text(
                json.dumps({"app_path": str(shared_app.resolve())}) + "\n",
                encoding="utf-8",
            )
            assert setup_adoption.beside_app_setup(shared_app, **_kw()) is None
            assert setup_adoption.beside_app_setup(shared_ledger, **_kw()) is None
        finally:
            shutil.rmtree(shared_dir, ignore_errors=True)

        # World-writable parent dir itself must be rejected even under a private ancestor.
        ww_parent = tmp_path / "ww"
        ww_parent.mkdir()
        ww_parent.chmod(0o777)
        try:
            ww_app = ww_parent / "app"
            ww_ledger = ww_parent / "ledger"
            ww_app.mkdir()
            ww_ledger.mkdir()
            (ww_parent / "setup.json").write_text(
                json.dumps({"app_path": str(ww_app.resolve())}) + "\n",
                encoding="utf-8",
            )
            assert setup_adoption.beside_app_setup(ww_app, **_kw()) is None
            assert setup_adoption.beside_app_setup(ww_ledger, **_kw()) is None
        finally:
            ww_parent.chmod(0o700)

    # 3. Private pytest tmp_path parent still works for sibling ledger roots.
    priv = tmp_path / "private"
    priv_app = priv / "app"
    priv_ledger = priv / "ledger"
    priv_app.mkdir(parents=True)
    priv_ledger.mkdir(parents=True)
    rec = priv / "setup.json"
    rec.write_text(json.dumps({"app_path": str(priv_app.resolve())}) + "\n", encoding="utf-8")
    assert setup_adoption.beside_app_setup(priv_app, **_kw()) == rec.resolve()
    assert setup_adoption.beside_app_setup(priv_ledger, **_kw()) == rec.resolve()


def test_safe_beside_mirror_dir_rejects_unc_and_non_drive_device_paths() -> None:
    for raw in (
        r"\\example\share\dir",
        "//example/share/dir",
        r"\\?\UNC\example\share\dir",
        r"\\.\pipe\essay-writer",
        r"\\.\PHYSICALDRIVE0",
        r"\\?\GLOBALROOT\Device\HarddiskVolume1\essay-writer",
        r"\\?\Volume{00000000-0000-0000-0000-000000000000}\dir",
    ):
        assert system_paths.is_unc_or_non_drive_device_path(raw) is True
        assert setup_store.safe_beside_mirror_dir(Path(raw)) is False
    assert system_paths.is_unc_or_non_drive_device_path(r"\\?\C:\SafeDir") is False


def test_safe_beside_mirror_dir_case_folded_workspace_and_cloud_blocks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ESSAY_WRITER_ROOT", raising=False)
    cloud = tmp_path / "CloudRoot"
    cloud.mkdir()
    ws = tmp_path / "WorkSpace"
    ws.mkdir()
    monkeypatch.setattr(paths, "CLOUD_WORKSPACE", cloud)
    monkeypatch.setattr(paths, "has_cloud_workspace", cloud.is_dir)
    monkeypatch.setattr(paths, "workspace_root", lambda: ws)

    orig_resolve = Path.resolve

    def _upper_resolve(self: Path, strict: bool = False) -> Path:
        if self.name == "probe-cloud":
            return Path(str(cloud).upper()) / "sub"
        if self.name == "probe-ws-uploads":
            return Path(str(ws).upper()) / "UPLOADS" / "sub"
        return orig_resolve(self, strict=strict)

    monkeypatch.setattr(Path, "resolve", _upper_resolve)
    assert setup_store.safe_beside_mirror_dir(tmp_path / "probe-cloud") is False
    assert setup_store.safe_beside_mirror_dir(tmp_path / "probe-ws-uploads") is False


def test_replace_secret_bytes_refuses_symlinked_parent_and_uses_win32_atomic_create(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_dir = tmp_path / "real"
    real_dir.mkdir()
    sym_dir = tmp_path / "symdir"
    sym_dir.symlink_to(real_dir)

    with pytest.raises(OSError, match="symlink"):
        durable.replace_secret_bytes(sym_dir / "setup.secrets.json", b"{}")
    assert list(real_dir.iterdir()) == []

    # Verify Windows atomic CreateFileW creation path (no separate ReOpenFile/harden when hardened).
    created_calls: list[tuple[Path, str, str]] = []
    harden_calls: list[int] = []

    def _fake_win32_create(directory: Path, prefix: str, suffix: str) -> tuple[int, Path, bool]:
        created_calls.append((directory, prefix, suffix))
        fd, name = tempfile.mkstemp(prefix=prefix, suffix=suffix, dir=directory)
        return fd, Path(name), True

    monkeypatch.setattr(durable.sys, "platform", "win32")
    monkeypatch.setattr(durable, "_win32_locking_available", lambda: True)
    monkeypatch.setattr(durable, "create_secret_temp_file_win32", _fake_win32_create)
    monkeypatch.setattr(
        durable, "harden_private_fd", lambda fd, mode=0o600: harden_calls.append(fd)
    )

    secret_file = real_dir / "setup.secrets.json"
    durable.replace_secret_bytes(secret_file, b'{"k":"v"}\n')
    assert len(created_calls) == 1
    assert harden_calls == []
    assert secret_file.read_bytes() == b'{"k":"v"}\n'


def test_windows_acl_create_secret_temp_retry_fallback_and_cleanup(tmp_path: Path) -> None:
    closed: list[Any] = []
    attempts = 0

    def _retry_then_ok(_name: str) -> int:
        nonlocal attempts
        attempts += 1
        return -1 if attempts == 1 else 77

    fd, created_path, already_hardened = windows_acl._create_secret_temp_with_create_file(
        tmp_path,
        ".secret.",
        ".tmp",
        create_file=_retry_then_ok,
        close_handle=closed.append,
        open_osfhandle=lambda h, _f: int(h),
        invalid_handle=-1,
        get_last_error=lambda: windows_acl._ERROR_FILE_EXISTS,
        fallback_mkstemp=lambda: (_ for _ in ()).throw(AssertionError("unexpected fallback")),
    )
    assert (fd, already_hardened) == (77, True)
    assert attempts == 2
    assert created_path.parent == tmp_path

    # Non-NTFS error (ERROR_NOT_SUPPORTED / ERROR_INVALID_FUNCTION) falls back cleanly.
    for winerr in (windows_acl._ERROR_INVALID_FUNCTION, windows_acl._ERROR_NOT_SUPPORTED):
        fallback_fd, fallback_name = tempfile.mkstemp(prefix=".fb.", suffix=".tmp", dir=tmp_path)
        os.close(fallback_fd)
        fd2, path2, hardened2 = windows_acl._create_secret_temp_with_create_file(
            tmp_path,
            ".fb.",
            ".tmp",
            create_file=lambda _name: -1,
            close_handle=closed.append,
            open_osfhandle=lambda _h, _f: 1,
            invalid_handle=-1,
            get_last_error=lambda e=winerr: e,
            fallback_mkstemp=lambda fn=fallback_name: (99, fn),
        )
        assert (fd2, path2, hardened2) == (99, Path(fallback_name), False)
        Path(fallback_name).unlink(missing_ok=True)

    # Unexpected error raises OSError.
    with pytest.raises(OSError, match="error 5"):
        windows_acl._create_secret_temp_with_create_file(
            tmp_path,
            ".bad.",
            ".tmp",
            create_file=lambda _name: -1,
            close_handle=closed.append,
            open_osfhandle=lambda _h, _f: 1,
            invalid_handle=-1,
            get_last_error=lambda: 5,
            fallback_mkstemp=lambda: (_ for _ in ()).throw(AssertionError("unexpected fallback")),
        )

    # Failure in open_osfhandle closes the Win32 handle to prevent leaks.
    def _boom_osf(_h: Any, _f: int) -> int:
        raise OSError(errno.EMFILE, "too many open files")

    with pytest.raises(OSError, match="too many open files"):
        windows_acl._create_secret_temp_with_create_file(
            tmp_path,
            ".leak.",
            ".tmp",
            create_file=lambda _name: 55,
            close_handle=closed.append,
            open_osfhandle=_boom_osf,
            invalid_handle=-1,
            get_last_error=lambda: 0,
            fallback_mkstemp=lambda: (_ for _ in ()).throw(AssertionError("unexpected fallback")),
        )
    assert closed == [55]


@pytest.mark.parametrize(
    "bad_id",
    [
        "CON",
        "con",
        "CON.txt",
        "PRN",
        "AUX",
        "NUL",
        "COM1",
        "com9",
        "LPT1",
        "LPT9.json",
        "foo<bar",
        "foo>bar",
        'foo"bar',
        "foo|bar",
        "foo?bar",
        "foo*bar",
        "foo.",
        "foo\x01bar",
    ],
)
def test_validate_id_segment_rejects_windows_reserved_and_illegal_chars(bad_id: str) -> None:
    with pytest.raises(ValueError):
        paths._validate_id_segment(bad_id)


def test_validate_id_segment_allows_valid_ids() -> None:
    for good in ("MOD1004AA", "MOD1004AA-1", "URB7010", "setup", "handoff-import-MOD1004AA"):
        assert paths._validate_id_segment(good) == good
