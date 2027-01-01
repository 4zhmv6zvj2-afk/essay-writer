"""Tests for OneDrive-aware Windows Documents detection, install UX, and update lock guidance."""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tarfile
from pathlib import Path
from typing import Any

import pytest

from essay_writer.install import (
    antigravity_plugin,
    first_run_host,
    host_env,
    mac_handoff,
)
from essay_writer.install import (
    update as install_update,
)
from essay_writer.workspace import durable, paths, setup_store, voice_profile


def _mock_win32_known_folders(
    monkeypatch: pytest.MonkeyPatch,
    *,
    docs: Path | None,
    profile: Path | None,
) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(durable, "windows_documents_dir", lambda: docs)
    monkeypatch.setattr(durable, "windows_profile_dir", lambda: profile)


def _sdist_bytes(tmp_path: Path, version: str = "9.9.9") -> bytes:
    buf = io.BytesIO()
    prefix = f"essay_writer-{version}"
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        files = {
            f"{prefix}/pyproject.toml": (
                f'[project]\nname = "essay-writer"\nversion = "{version}"\n'.encode()
            ),
            f"{prefix}/requirements-build.txt": (
                f"setuptools==84.2.1 --hash=sha256:{'0' * 64}\n".encode()
            ),
            f"{prefix}/requirements-runtime.txt": (
                f"mcp==2.3.0 --hash=sha256:{'0' * 64}\n".encode()
            ),
        }
        for name, content in files.items():
            info = tarfile.TarInfo(name=name)
            info.size = len(content)
            tf.addfile(info, io.BytesIO(content))
    return buf.getvalue()


def _fake_release(version: str = "9.9.9") -> dict[str, Any]:
    archive = f"essay_writer-{version}.tar.gz"
    return {
        "tag_name": f"v{version}",
        "html_url": f"https://github.com/example/essay-writer/releases/tag/v{version}",
        "assets": [
            {
                "name": archive,
                "browser_download_url": (
                    f"https://github.com/example/essay-writer/releases/download/v{version}/{archive}"
                ),
            },
            {
                "name": "SHA256SUMS",
                "browser_download_url": (
                    f"https://github.com/example/essay-writer/releases/download/v{version}/SHA256SUMS"
                ),
            },
        ],
    }


@pytest.mark.skipif(sys.platform != "win32", reason="Real SHGetKnownFolderPath runs on Windows")
def test_real_windows_known_folder_helpers_return_existing_dirs() -> None:
    docs = durable.windows_documents_dir()
    profile = durable.windows_profile_dir()
    assert docs is not None and docs.is_absolute()
    assert docs.is_dir() or docs.name.casefold() == "documents"
    assert profile is not None and profile.is_absolute() and profile.is_dir()


@pytest.mark.skipif(sys.platform == "win32", reason="Non-Windows platforms return None")
def test_windows_known_folder_helpers_return_none_on_posix() -> None:
    assert durable.windows_documents_dir() is None
    assert durable.windows_profile_dir() is None


def test_user_documents_dir_and_documents_root_onedrive_and_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_home = tmp_path / "real-home"
    real_home.mkdir()
    redirected = tmp_path / "OneDrive - University" / "Documents"
    redirected.mkdir(parents=True)
    isolated_home = tmp_path / "isolated-home"
    (isolated_home / "Documents").mkdir(parents=True)

    monkeypatch.delenv("ESSAY_WRITER_MAC_DIR", raising=False)
    monkeypatch.delenv("ESSAY_WRITER_ROOT", raising=False)
    _mock_win32_known_folders(monkeypatch, docs=redirected, profile=real_home)

    # Matching profile -> uses redirected OneDrive Documents.
    monkeypatch.setattr(Path, "home", lambda: real_home)
    assert paths.user_documents_dir() == redirected
    assert paths.documents_root() == redirected

    # Isolation switches still win on Windows.
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(tmp_path / "ledger"))
    assert paths.documents_root() is None
    monkeypatch.delenv("ESSAY_WRITER_ROOT", raising=False)

    override = tmp_path / "override-docs"
    assert paths.documents_root(override) == override
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(override))
    assert paths.documents_root() == override
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", "open")
    assert paths.documents_root() is None
    monkeypatch.delenv("ESSAY_WRITER_MAC_DIR", raising=False)

    # Isolated Path.home() != windows_profile_dir() -> never leaks real Documents.
    monkeypatch.setattr(Path, "home", lambda: isolated_home)
    assert paths.user_documents_dir() == isolated_home / "Documents"
    assert paths.documents_root() == isolated_home / "Documents"

    # known_profile is None -> fail closed to home / "Documents" (never leak host docs).
    _mock_win32_known_folders(monkeypatch, docs=redirected, profile=None)
    assert paths.user_documents_dir() == isolated_home / "Documents"

    # known_docs is None -> falls back to home / "Documents".
    _mock_win32_known_folders(monkeypatch, docs=None, profile=real_home)
    assert paths.user_documents_dir() == isolated_home / "Documents"

    # POSIX always returns home / "Documents".
    monkeypatch.setattr(sys, "platform", "linux")
    assert paths.user_documents_dir() == isolated_home / "Documents"
    assert paths.documents_root() is None


def test_is_roam_root_and_student_chat_path_for_redirected_documents(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setattr(paths, "has_cloud_workspace", lambda: False)

    # 1. Drive-letter OneDrive path (e.g. D:\OneDrive - Contoso\Documents).
    win_docs = Path(r"D:\OneDrive - Contoso\Documents")
    _mock_win32_known_folders(monkeypatch, docs=win_docs, profile=home)

    assert paths.is_roam_root(win_docs) is True
    assert paths.is_roam_root(Path(r"\\?\D:\OneDrive - Contoso\Documents")) is True
    assert paths.is_roam_root(Path("d:/onedrive - contoso/documents/")) is True
    assert paths.is_roam_root(Path(r"D:\OneDrive - Contoso\Documents\Essay Bot")) is False

    assert paths.student_chat_path(r"D:\OneDrive - Contoso\Documents") == "Documents"
    assert (
        paths.student_chat_path(r"D:\OneDrive - Contoso\Documents\Essay Bot\draft.docx")
        == "Documents/Essay Bot/draft.docx"
    )
    assert (
        paths.student_chat_path("d:/onedrive - contoso/documents/draft.docx")
        == "Documents/draft.docx"
    )

    # Bypass shapes must never leak drive letter, username, OneDrive name, or render as Documents.
    for blocked in (
        r"D:\OneDrive - Contoso\Documents\ResearchDrive\secret.pdf",
        r"\\?\D:\OneDrive - Contoso\Documents\draft.docx",
        r"\\example\share\OneDrive - Contoso\Documents\draft.docx",
        r"D:OneDrive - Contoso\Documents\draft.docx",
        r"D:\OneDrive - Contoso\Documents\..\secret.docx",
        r"D:\OneDrive - Contoso\secret.docx",
    ):
        spoken = paths.student_chat_path(blocked)
        assert spoken == "a folder you named on this computer", (blocked, spoken)
        assert "contoso" not in spoken.casefold()
        assert "onedrive" not in spoken.casefold()
        assert "d:" not in spoken.casefold()

    # 2. OneDrive Documents nested inside Path.home() (most common Windows setup).
    nested_docs = home / "OneDrive - Contoso" / "Documents"
    nested_docs.mkdir(parents=True)
    _mock_win32_known_folders(monkeypatch, docs=nested_docs, profile=home)
    assert paths.is_roam_root(nested_docs) is True
    assert paths.student_chat_path(str(nested_docs)) == "Documents"
    spoken_nested = paths.student_chat_path(str(nested_docs / "essay.docx"))
    assert spoken_nested == "Documents/essay.docx"
    assert "contoso" not in spoken_nested.casefold()
    assert "onedrive" not in spoken_nested.casefold()


def test_safe_beside_mirror_dir_rejects_redirected_documents_on_any_drive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    (home / "Documents").mkdir(parents=True)
    per_user_temp = home / "AppData" / "Local" / "Temp"
    per_user_temp.mkdir(parents=True)
    safe_dir = per_user_temp / "safe-app-parent"
    safe_dir.mkdir()
    redirected_local = tmp_path / "CloudDocs" / "Documents"
    redirected_local.mkdir(parents=True)

    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setattr(setup_store.tempfile, "gettempdir", lambda: str(per_user_temp))
    monkeypatch.setenv("OneDrive", str(tmp_path / "OneDrive"))
    _mock_win32_known_folders(monkeypatch, docs=redirected_local, profile=home)

    assert setup_store.safe_beside_mirror_dir(home / "Documents") is False
    assert setup_store.safe_beside_mirror_dir(home / "Documents" / "sub") is False
    assert setup_store.safe_beside_mirror_dir(redirected_local) is False
    assert setup_store.safe_beside_mirror_dir(redirected_local / "nested") is False
    assert setup_store.safe_beside_mirror_dir(safe_dir) is True

    # Also reject cross-drive Windows paths (C: and D:), device-prefixed paths,
    # and OneDrive sibling folders even when OneDrive env vars are unset.
    monkeypatch.delenv("OneDrive", raising=False)
    for drive_docs in (r"C:\OneDrive - Uni\Documents", r"D:\OneDrive\Documents"):
        _mock_win32_known_folders(monkeypatch, docs=Path(drive_docs), profile=home)
        parent = Path(drive_docs).parent
        assert setup_store.safe_beside_mirror_dir(Path(drive_docs)) is False
        assert setup_store.safe_beside_mirror_dir(Path(f"{drive_docs}\\Essay")) is False
        assert setup_store.safe_beside_mirror_dir(Path(f"\\\\?\\{drive_docs}")) is False
        assert setup_store.safe_beside_mirror_dir(parent / "EssayWriter") is False
        assert setup_store.safe_beside_mirror_dir(Path(f"\\\\?\\{parent}\\EssayWriter")) is False


def test_voice_profile_sample_allowed_roots_includes_redirected_documents(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    home_docs = home / "Documents"
    home_docs.mkdir(parents=True)
    redirected = tmp_path / "OneDrive - Uni" / "Documents"
    redirected.mkdir(parents=True)
    sample_file = redirected / "sample.txt"
    sample_file.write_text(
        "This is a sample writing excerpt for voice profiling.", encoding="utf-8"
    )
    ws = tmp_path / "workspace"
    ws.mkdir()

    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setattr(voice_profile, "workspace_root", lambda: ws)
    monkeypatch.setattr(voice_profile, "mac_deliverables_dir", lambda: None)
    monkeypatch.delenv("ESSAY_WRITER_ROOT", raising=False)
    monkeypatch.delenv("ESSAY_WRITER_MAC_DIR", raising=False)
    _mock_win32_known_folders(monkeypatch, docs=redirected, profile=home)

    resolved_roots = {resolved for _raw, resolved in voice_profile._sample_allowed_roots()}
    assert redirected.resolve() in resolved_roots
    assert home_docs.resolve() in resolved_roots

    # Untrusted symlink/junction at user_documents_dir must be excluded even when
    # documents_root() returns it directly, and _validate_sample_path must refuse it.
    real_is_junction = getattr(Path, "is_junction", None)
    target_norm = os.path.normcase(os.path.normpath(str(redirected)))

    def _fake_is_junction(self: Path) -> bool:
        if os.path.normcase(os.path.normpath(str(self))) == target_norm:
            return True
        if callable(real_is_junction):
            return bool(real_is_junction(self))
        return False

    monkeypatch.setattr(Path, "is_junction", _fake_is_junction, raising=False)
    assert voice_profile.documents_root() == redirected
    after_link = {resolved for _raw, resolved in voice_profile._sample_allowed_roots()}
    assert redirected.resolve() not in after_link
    assert home_docs.resolve() in after_link
    validated, refusal = voice_profile._validate_sample_path(str(sample_file))
    assert validated is None
    assert refusal is not None

    # A junction beneath an allowed root must also be refused by _validate_sample_path.
    monkeypatch.setattr(Path, "is_junction", real_is_junction, raising=False)
    nested_dir = home_docs / "linked-sub"
    nested_dir.mkdir()
    nested_sample = nested_dir / "nested.txt"
    nested_sample.write_text("Nested writing sample text for junction check.", encoding="utf-8")
    nested_norm = os.path.normcase(os.path.normpath(str(nested_dir)))

    def _fake_nested_junction(self: Path) -> bool:
        if os.path.normcase(os.path.normpath(str(self))) == nested_norm:
            return True
        if callable(real_is_junction):
            return bool(real_is_junction(self))
        return False

    monkeypatch.setattr(Path, "is_junction", _fake_nested_junction, raising=False)
    nested_validated, nested_refusal = voice_profile._validate_sample_path(str(nested_sample))
    assert nested_validated is None
    assert nested_refusal is not None


def test_host_env_and_mac_handoff_windows_documents(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "win-home"
    home.mkdir()
    redirected = tmp_path / "OneDrive - Uni" / "Documents"
    redirected.mkdir(parents=True)
    explicit_home = tmp_path / "explicit-home"
    explicit_home.mkdir()

    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setattr(host_env, "on_mac", lambda: False)
    monkeypatch.setattr(paths, "has_cloud_workspace", lambda: False)
    monkeypatch.delenv("ESSAY_WRITER_MAC_HOME", raising=False)
    _mock_win32_known_folders(monkeypatch, docs=redirected, profile=home)

    assert host_env.on_windows() is True
    assert mac_handoff.friend_mac_home() == home
    assert mac_handoff.recommended_mac_handoff_dir() == redirected / "Essay Bot"

    # Explicit home_fn stays honored without Known Folder override.
    assert (
        mac_handoff.recommended_mac_handoff_dir(home_fn=lambda: explicit_home)
        == explicit_home / "Documents" / "Essay Bot"
    )

    # ESSAY_WRITER_MAC_HOME override stays honored.
    monkeypatch.setenv("ESSAY_WRITER_MAC_HOME", str(explicit_home))
    assert mac_handoff.friend_mac_home() == explicit_home
    assert mac_handoff.recommended_mac_handoff_dir() == explicit_home / "Documents" / "Essay Bot"

    # Cloud workspace prevents local Windows fallback.
    monkeypatch.delenv("ESSAY_WRITER_MAC_HOME", raising=False)
    monkeypatch.setattr(paths, "has_cloud_workspace", lambda: True)
    monkeypatch.setattr(mac_handoff, "_one_mounted_mac_home", lambda: None)
    assert mac_handoff.friend_mac_home() is None
    assert mac_handoff.recommended_mac_handoff_dir() is None


def test_windows_launch_entries_use_python_module_and_no_symlinks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.delenv("ESSAY_WRITER_INTERPRETER", raising=False)

    fake_exe = tmp_path / "Scripts" / "essay-writer.exe"
    fake_exe.parent.mkdir(parents=True)
    fake_exe.write_bytes(b"MZ")
    monkeypatch.setattr(antigravity_plugin, "writer_script", lambda: fake_exe)
    monkeypatch.setattr(first_run_host.shutil, "which", lambda _name: str(fake_exe))

    expected_py = str(Path(sys.executable).resolve())
    writer_entry = {"command": "essay-writer", "args": ["--vnext"]}
    reviewer_entry = {"command": "essay-writer", "args": ["--vnext", "--reviewer"]}

    assert antigravity_plugin.antigravity_launch_entry(
        "essay-writer", writer_entry, which=lambda _name: str(fake_exe)
    ) == {"command": expected_py, "args": ["-P", "-m", "essay_writer"]}
    assert antigravity_plugin.antigravity_launch_entry(
        "essay-reviewer", reviewer_entry, which=lambda _name: str(fake_exe)
    ) == {"command": expected_py, "args": ["-P", "-m", "essay_writer", "--reviewer"]}

    assert first_run_host._launch_entry("essay-writer", writer_entry) == {
        "command": expected_py,
        "args": ["-P", "-m", "essay_writer"],
    }
    assert first_run_host._launch_entry("essay-reviewer", reviewer_entry) == {
        "command": expected_py,
        "args": ["-P", "-m", "essay_writer", "--reviewer"],
    }

    # Explicit ESSAY_WRITER_INTERPRETER still wins on win32 (and keeps -P).
    interp = tmp_path / "venv" / "Scripts" / "python.exe"
    interp.parent.mkdir(parents=True)
    interp.write_bytes(b"MZ")
    monkeypatch.setenv("ESSAY_WRITER_INTERPRETER", str(interp))
    assert antigravity_plugin.antigravity_launch_entry(
        "essay-writer", writer_entry, which=lambda _name: str(fake_exe)
    ) == {"command": str(interp), "args": ["-P", "-m", "essay_writer"]}
    assert first_run_host._launch_entry("essay-writer", writer_entry) == {
        "command": str(interp),
        "args": ["-P", "-m", "essay_writer"],
    }

    # writer_script_candidates includes essay-writer.exe on win32.
    monkeypatch.setattr(
        host_env.sysconfig,
        "get_path",
        lambda name, _scheme=None: str(tmp_path / "Scripts") if name == "scripts" else None,
    )
    candidates = host_env.writer_script_candidates()
    assert any(path.name == "essay-writer.exe" for path in candidates)
    assert any(path.name == "essay-writer" for path in candidates)

    # expose_writer_on_path never attempts symlink_to on win32.
    search = tmp_path / "bin"
    search.mkdir()
    assert (
        first_run_host.expose_writer_on_path(
            script=fake_exe,
            search_dirs=[str(search)],
            which=lambda _name: str(fake_exe),
        )
        == "essay-writer"
    )
    assert (
        first_run_host.expose_writer_on_path(
            script=fake_exe,
            search_dirs=[str(search)],
            which=lambda _name: None,
        )
        is None
    )
    assert list(search.iterdir()) == []


@pytest.mark.parametrize(
    ("step_fail_index", "stderr", "stdout", "expect_lock"),
    [
        (0, "ERROR: [WinError 5] Access is denied: 'foo.pyd'", "", True),
        (1, "", "PermissionError: [WinError 32] The process cannot access the file", True),
        (0, "Access Is Denied while replacing DLL", "", True),
        (1, "File is being used by another process", "", True),
        (0, "ERROR: No matching distribution found for foo", "", False),
    ],
)
def test_update_apply_reports_windows_file_lock_guidance(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    step_fail_index: int,
    stderr: str,
    stdout: str,
    expect_lock: bool,
) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(install_update, "__version__", "1.0.0")
    monkeypatch.setattr(install_update, "is_developer_checkout", lambda: False)
    archive_bytes = _sdist_bytes(tmp_path)
    digest = hashlib.sha256(archive_bytes).hexdigest()

    def _download(_url: str, dest: Path) -> None:
        if dest.name == "SHA256SUMS":
            dest.write_text(f"{digest}  essay_writer-9.9.9.tar.gz\n", encoding="utf-8")
        else:
            dest.write_bytes(archive_bytes)

    calls = 0

    def _run_pip(_cmd: list[str], _cwd: Path) -> dict[str, Any]:
        nonlocal calls
        idx = calls
        calls += 1
        if idx == step_fail_index:
            return {"returncode": 1, "stdout": stdout, "stderr": stderr}
        return {"returncode": 0, "stdout": "", "stderr": ""}

    body = install_update.apply_update(
        fetcher=lambda _url: _fake_release(),
        downloader=_download,
        pip_runner=_run_pip,
    )
    assert body["ok"] is False
    assert body["updated"] is False
    if step_fail_index > 0:
        assert body["environment_changed"] is True
        assert body["rolled_back"] is False
        assert "not rolled back" in body["reason"]
    else:
        assert "environment_changed" not in body
    if expect_lock:
        assert body["windows_file_lock"] is True
        assert "quit and reopen Antigravity" in body["reason"]
    else:
        assert "windows_file_lock" not in body
        assert "windows_file_lock" not in body["reason"]

    # On POSIX, the same stderr must not trigger windows_file_lock.
    if expect_lock:
        calls = 0
        monkeypatch.setattr(sys, "platform", "darwin")
        monkeypatch.setattr(install_update, "_update_lock", contextlib.nullcontext)
        posix_body = install_update.apply_update(
            fetcher=lambda _url: _fake_release(),
            downloader=_download,
            pip_runner=_run_pip,
        )
        assert posix_body.get("ok") is False
        assert "the release install did not finish" in posix_body.get("reason", "")
        assert "windows_file_lock" not in posix_body
        assert "quit and reopen Antigravity" not in posix_body["reason"]


def test_antigravity_skill_includes_windows_paths_and_keeps_macos_strings() -> None:
    skill = antigravity_plugin.render_plugin_skill()
    for expected in (
        # Windows additions
        r"%LOCALAPPDATA%\EssayWriter\app",
        r"%LOCALAPPDATA%\EssayWriter\KB1",
        r"%LOCALAPPDATA%\EssayWriter\install\.venv\Scripts\python.exe -P -m essay_writer",
        "Start-Process",
        "explorer.exe /select",
        "single-quoted paths",
        "Show in Explorer",
        # Preserved macOS strings
        "~/Library/Application Support/EssayWriter/app",
        "~/Library/Application Support/EssayWriter/KB1",
        "~/Documents/Essay Bot",
        "Show in Finder",
    ):
        assert expected in skill, expected
    assert "(Recommended) Open the Word file now" not in skill


def test_check_repo_hygiene_env_var_prefix_allowlist(tmp_path: Path) -> None:
    hygiene_path = Path(__file__).resolve().parents[1] / "tools" / "check_repo_hygiene.py"
    spec = importlib.util.spec_from_file_location("_test_win_ux_hygiene", hygiene_path)
    assert spec is not None and spec.loader is not None
    hygiene = importlib.util.module_from_spec(spec)
    sys.modules["_test_win_ux_hygiene"] = hygiene
    spec.loader.exec_module(hygiene)

    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)

    allowed = repo / "allowed.json"
    allowed.write_text(
        json.dumps({"p": r"%LOCALAPPDATA%\EssayWriter\app"}) + "\n", encoding="utf-8"
    )
    subprocess.run(["git", "add", "allowed.json"], cwd=repo, check=True)
    assert hygiene.scan_repo(repo) == []

    # Construct a non-allowlisted server name dynamically so this test file stays clean.
    host = "real" + "server"
    bs2 = "\\\\"
    for bad in (
        f"{bs2}{host}\\share",
        f"%{bs2}{host}\\share",
        f"foo%1%{bs2}{host}\\share",
        f"%foo%{bs2}{host}\\share",
        f"%LOCALAPPDATA%{bs2}?\\UNC\\{host}\\share",
    ):
        bad_file = repo / "bad.txt"
        bad_file.write_text(bad + "\n", encoding="utf-8")
        subprocess.run(["git", "add", "bad.txt"], cwd=repo, check=True)
        violations = hygiene.scan_repo(repo)
        assert violations, f"expected hygiene violation for {bad!r}"
