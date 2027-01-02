"""Tests for non-dir_fd fallbacks, junctions, win32 gating, filename/root guards, and redaction."""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path
from typing import Any

import pytest

from decision_model.cache import HardenedFileCacheStore
from essay_ui import resources as ui_resources
from essay_writer.decisions import adapter as decisions_adapter
from essay_writer.decisions import audit_cache, provenance_store, provenance_summary
from essay_writer.diagnostics import incident, redaction
from essay_writer.engine import ui_sources
from essay_writer.install import (
    dsh_plugin,
    first_run_install,
    mac_handoff,
)
from essay_writer.install import (
    setup as install_setup,
)
from essay_writer.install import (
    update as install_update,
)
from essay_writer.student_voice import scrub_paths_in_text
from essay_writer.workspace import durable, paths, sequence_handoff, setup_store, system_paths

REPO = Path(__file__).resolve().parents[1]


def _load_hygiene() -> Any:
    path = REPO / "tools" / "check_repo_hygiene.py"
    spec = importlib.util.spec_from_file_location("_test_pr2_repo_hygiene", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["_test_pr2_repo_hygiene"] = module
    spec.loader.exec_module(module)
    return module


def _make_junction(link: Path, target: Path) -> None:
    proc = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(target)],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert proc.returncode == 0, f"mklink /J failed: {proc.stdout!r} {proc.stderr!r}"


def _remove_junction(link: Path) -> None:
    if link.exists() or paths.is_link(link):
        os.rmdir(link)


def _mock_win32_junction(monkeypatch: pytest.MonkeyPatch, target_path: Path) -> None:
    real_is_junction = getattr(Path, "is_junction", None)
    target_norm = os.path.normcase(os.path.normpath(str(target_path)))

    def _fake_is_junction(self: Path) -> bool:
        if os.path.normcase(os.path.normpath(str(self))) == target_norm:
            return True
        if callable(real_is_junction):
            return bool(real_is_junction(self))
        return False

    monkeypatch.setattr(Path, "is_junction", _fake_is_junction, raising=False)


def test_essay_ui_resources_non_dirfd_fallback_happy_and_links(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delattr(ui_resources.os, "O_DIRECTORY", raising=False)
    html_file = tmp_path / "sources.html"
    html_file.write_text("<html><body>ok</body></html>", encoding="utf-8")

    loaded = ui_resources.load_sources_html(env={ui_resources.UI_SOURCES_ENV_VAR: str(html_file)})
    assert "<body>ok</body>" in loaded

    # Leaf symlink refused
    leaf_link = tmp_path / "leaf.html"
    if sys.platform != "win32":
        leaf_link.symlink_to(html_file)
        with pytest.raises(ValueError, match="symlink"):
            ui_resources.load_sources_html(env={ui_resources.UI_SOURCES_ENV_VAR: str(leaf_link)})

    # Mocked junction on parent refused
    jdir = tmp_path / "jdir"
    jdir.mkdir()
    nested = jdir / "sources.html"
    nested.write_text("<html><body>bad</body></html>", encoding="utf-8")
    _mock_win32_junction(monkeypatch, jdir)
    with pytest.raises(ValueError, match="symlink"):
        ui_resources.load_sources_html(env={ui_resources.UI_SOURCES_ENV_VAR: str(nested)})

    # Non-regular directory refused even if ending in .html
    dir_html = tmp_path / "fake.html"
    dir_html.mkdir()
    with pytest.raises(ValueError, match="regular file"):
        ui_resources._open_override_fd(dir_html)


@pytest.mark.parametrize(
    "bad_override",
    [
        "/tmp/sources\\",
        "/tmp/sources/",
        "/tmp/file.html:$DATA",
        "/tmp/foo:bar.html",
        "/tmp/CON.html",
        "/tmp/nul.html",
        "/tmp/index.html.",
        "/tmp/index.html ",
        "/tmp/bad?.html",
        "/tmp/bad<name>.html",
        r"\\example\share\sources.html",
        "//example/share/sources.html",
    ],
)
def test_resolve_sources_html_override_rejects_windows_unsafe_paths(bad_override: str) -> None:
    with pytest.raises(ValueError):
        ui_resources.resolve_sources_html_override(bad_override)


def test_ui_sources_non_dirfd_fallback_happy_and_refusals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delattr(ui_sources.os, "O_DIRECTORY", raising=False)
    seq_dir = tmp_path / "seq"
    out_dir = seq_dir / "output"
    out_dir.mkdir(parents=True)
    docx_bytes = b"PK\x03\x04test-ooxml-payload"
    docx_file = out_dir / "MOD1001AA-final.docx"
    docx_file.write_bytes(docx_bytes)
    expected_sha = hashlib.sha256(docx_bytes).hexdigest()

    fd = ui_sources._open_confined_regular_fd(seq_dir, ("output", "MOD1001AA-final.docx"))
    assert fd is not None
    try:
        assert ui_sources._hash_and_check_zip_fd(fd, expected_sha) is True
    finally:
        os.close(fd)

    # Rejects ADS / DOS device / traversal segments
    assert ui_sources._open_confined_regular_fd(seq_dir, ("output", "CON.docx")) is None
    assert ui_sources._open_confined_regular_fd(seq_dir, ("output", "a.docx:$DATA")) is None
    assert ui_sources._open_confined_regular_fd(seq_dir, ("..", "escape.docx")) is None

    # Mocked junction on intermediate directory refused
    _mock_win32_junction(monkeypatch, out_dir)
    assert ui_sources._open_confined_regular_fd(seq_dir, ("output", "MOD1001AA-final.docx")) is None


def test_provenance_store_non_dirfd_fallback_and_audit_cache_junction_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delattr(provenance_summary.os, "O_DIRECTORY", raising=False)
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    prov_file = cache_dir / provenance_store.PROVENANCE_RUNS_FILENAME
    prov_payload = {
        "schema_version": provenance_store.PROVENANCE_RUNS_SCHEMA_VERSION,
        "provenance_runs": [
            {
                "stage": "discovery_rerank",
                "providers_used": [{"provider": "gemini", "model": "gemini-test"}],
                "items_checked": 7,
            }
        ],
    }
    prov_file.write_text(json.dumps(prov_payload), encoding="utf-8")

    summary = provenance_summary.summarize_decision_check_details(cache_dir)
    assert summary is not None
    assert summary["papers_ranked"] == 7

    # Junction on child file rejected by both provenance_store and audit_cache
    _mock_win32_junction(monkeypatch, prov_file)
    assert (
        audit_cache.read_bounded_json_dict(
            prov_file, max_bytes=provenance_store.MAX_PROVENANCE_BYTES, dir_fd=None
        )
        is None
    )
    assert provenance_summary.summarize_decision_check_details(cache_dir) is None

    # Junction on cache_dir itself rejected
    _mock_win32_junction(monkeypatch, cache_dir)
    assert provenance_summary.summarize_decision_check_details(cache_dir) is None
    assert audit_cache.is_safe_regular_dir(cache_dir) is False


def test_is_allowed_os_link_windows_profile_and_known_folders(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_home = Path("C:/Users/student")
    monkeypatch.setattr(durable.sys, "platform", "win32")
    monkeypatch.setattr(Path, "home", lambda: fake_home)

    assert durable.is_allowed_os_link(Path("C:/Users")) is True
    assert durable.is_allowed_os_link(fake_home) is True
    assert durable.is_allowed_os_link(fake_home / "Documents") is True
    assert durable.is_allowed_os_link(fake_home / "Desktop") is True
    assert durable.is_allowed_os_link(fake_home / "Downloads") is True
    assert durable.is_allowed_os_link(fake_home / "AppData") is True
    assert durable.is_allowed_os_link(fake_home / "OneDrive - University") is True

    # Leaf folders inside workspace/install/cache must NEVER be allowlisted.
    assert durable.is_allowed_os_link(fake_home / "Documents" / "Essay-writer") is False
    assert durable.is_allowed_os_link(fake_home / ".essay-writer") is False
    assert durable.is_allowed_os_link(Path("C:/Temp/evil")) is False


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="POSIX root links use PosixPath semantics; checked on macOS/Linux",
)
def test_is_allowed_os_link_posix_only_allows_macos_root_links(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(durable.sys, "platform", "darwin")
    assert durable.is_allowed_os_link(Path("/var")) is True
    assert durable.is_allowed_os_link(Path("/tmp")) is True
    assert durable.is_allowed_os_link(Path("/etc")) is True
    assert durable.is_allowed_os_link(Path("/Users")) is False
    assert durable.is_allowed_os_link(Path("/Users/student/Documents")) is False


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="POSIX root links use PosixPath semantics; checked on macOS/Linux",
)
@pytest.mark.parametrize(
    ("raw_path", "expected"),
    [
        ("/var", True),
        ("/tmp", True),
        ("/etc", True),
        ("/Users/student", False),
        ("var", False),
    ],
)
def test_standalone_is_allowed_os_link_posix_parity(
    monkeypatch: pytest.MonkeyPatch, raw_path: str, expected: bool
) -> None:
    from decision_model import cache as dm_cache

    monkeypatch.setattr(sys, "platform", "darwin")
    candidate = Path(raw_path)
    dm_allowed = dm_cache._is_allowed_os_link(candidate)
    ui_allowed = ui_resources._is_allowed_os_link(candidate)
    assert dm_allowed is expected
    assert ui_allowed is expected
    assert dm_allowed == ui_allowed


@pytest.mark.parametrize(
    ("raw_path", "expected"),
    [
        ("C:/Users", True),
        ("C:/Users/student", True),
        ("C:/Users/student/Documents", True),
        ("C:/Users/student/OneDrive", True),
        ("C:/Users/student/OneDrive - Uni", True),
        ("C:/Users/student/OneDriveEvil", False),
        ("D:/Users", False),
        ("D:/CorpOneDrive", True),
        ("Users/student", False),
    ],
)
def test_standalone_is_allowed_os_link_windows_parity(
    monkeypatch: pytest.MonkeyPatch, raw_path: str, expected: bool
) -> None:
    from decision_model import cache as dm_cache

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(Path, "home", lambda: Path("C:/Users/student"))
    monkeypatch.setenv("SystemDrive", "C:")
    monkeypatch.delenv("OneDrive", raising=False)
    monkeypatch.setenv("OneDriveCommercial", r"D:\CorpOneDrive")
    monkeypatch.delenv("OneDriveConsumer", raising=False)
    candidate = Path(raw_path)
    dm_allowed = dm_cache._is_allowed_os_link(candidate)
    ui_allowed = ui_resources._is_allowed_os_link(candidate)
    assert dm_allowed is expected
    assert ui_allowed is expected
    assert dm_allowed == ui_allowed


@pytest.mark.skipif(sys.platform != "win32", reason="Real mklink /J test runs on Windows")
def test_real_windows_junctions_refused_and_profile_ancestor_allowed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_target = tmp_path / "real-target"
    real_target.mkdir()
    (real_target / "sources.html").write_text("<html><body>hi</body></html>", encoding="utf-8")
    (real_target / "MOD1001AA-final.docx").write_bytes(b"PK\x03\x04hello")
    (real_target / provenance_store.PROVENANCE_RUNS_FILENAME).write_text(
        json.dumps(
            {
                "schema_version": provenance_store.PROVENANCE_RUNS_SCHEMA_VERSION,
                "provenance_runs": [
                    {
                        "stage": "discovery_rerank",
                        "providers_used": [{"provider": "gemini", "model": "gemini-test"}],
                        "items_checked": 3,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    evil_junction = tmp_path / "evil-junction"
    _make_junction(evil_junction, real_target)
    try:
        assert paths.is_link(evil_junction) is True
        with pytest.raises(OSError):
            paths.refuse_absolute_symlink_chain(evil_junction / "file.txt")
        with (
            pytest.raises(OSError),
            durable.file_lock(evil_junction / "app.lock", allow_host_config=True),
        ):
            pass
        with pytest.raises(OSError):
            incident.write_private_zip(evil_junction / "support.zip", [("a.txt", b"x")])
        with pytest.raises(ValueError, match="symlink"):
            ui_resources.load_sources_html(
                env={ui_resources.UI_SOURCES_ENV_VAR: str(evil_junction / "sources.html")}
            )
        assert (
            ui_sources._open_confined_regular_fd(
                tmp_path, ("evil-junction", "MOD1001AA-final.docx")
            )
            is None
        )
        assert provenance_summary.summarize_decision_check_details(evil_junction) is None
        dm_cache = HardenedFileCacheStore(evil_junction)
        assert dm_cache._read_doc_unlocked() is None
        assert setup_store.safe_beside_mirror_dir(evil_junction) is False
    finally:
        _remove_junction(evil_junction)

    # Legitimate Windows Documents ancestor junction allowed for descendant paths.
    fake_home = tmp_path / "fake-home"
    fake_home.mkdir()
    real_docs = tmp_path / "onedrive-docs"
    real_docs.mkdir()
    docs_junction = fake_home / "Documents"
    _make_junction(docs_junction, real_docs)
    try:
        monkeypatch.setattr(Path, "home", lambda: fake_home)
        descendant = docs_junction / "Essay-writer" / "app" / "state.json"
        paths.refuse_absolute_symlink_chain(descendant)
    finally:
        _remove_junction(docs_junction)


def test_cloud_workspace_disabled_on_win32(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_cloud = tmp_path / "workspace"
    fake_cloud.mkdir()
    monkeypatch.setattr(paths, "CLOUD_WORKSPACE", fake_cloud)
    monkeypatch.setattr(paths.sys, "platform", "win32")
    monkeypatch.delenv("ESSAY_WRITER_ROOT", raising=False)

    assert paths.has_cloud_workspace() is False
    assert paths.recommended_base() is None
    assert install_first_run_install_folder_none() is None
    assert install_setup._save_where(tmp_path / "app", tmp_path / "kb1") == "user-local"
    assert paths.saved_setup_path() == paths.local_setup_record()


def install_first_run_install_folder_none() -> Path | None:
    return first_run_install.install_folder()


def test_one_mounted_mac_home_returns_none_on_win32(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mac_handoff.sys, "platform", "win32")
    assert mac_handoff._one_mounted_mac_home() is None


def test_setup_store_safe_beside_mirror_dir_win32_rules(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(setup_store.sys, "platform", "win32")
    monkeypatch.setattr(paths.sys, "platform", "win32")
    monkeypatch.setenv("SystemRoot", str(tmp_path / "Windows"))
    monkeypatch.setenv("OneDrive", str(tmp_path / "OneDrive"))
    fake_home = tmp_path / "home"
    per_user_temp = fake_home / "AppData" / "Local" / "Temp"
    per_user_temp.mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: fake_home)
    monkeypatch.setattr(setup_store.tempfile, "gettempdir", lambda: str(per_user_temp))

    # Legitimate private folder under per-user %USERPROFILE%\AppData\Local\Temp succeeds.
    good_dir = per_user_temp / "pytest-run" / "local-app-parent"
    good_dir.mkdir(parents=True)
    assert setup_store.safe_beside_mirror_dir(good_dir) is True

    # tempfile.gettempdir() root rejected
    assert setup_store.safe_beside_mirror_dir(per_user_temp) is False

    # Windows\Temp rejected
    win_temp = tmp_path / "Windows" / "Temp"
    win_temp.mkdir(parents=True)
    assert setup_store.safe_beside_mirror_dir(win_temp) is False
    assert setup_store.safe_beside_mirror_dir(win_temp / "sub") is False

    # OneDrive root and child rejected
    od = tmp_path / "OneDrive"
    od.mkdir()
    assert setup_store.safe_beside_mirror_dir(od) is False
    assert setup_store.safe_beside_mirror_dir(od / "Essay") is False


def test_dsh_plugin_win32_stop_walk_and_cmd_exe_lookup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.install.dsh_plugin import cli as dsh_plugin_cli

    monkeypatch.setattr(dsh_plugin_cli.sys, "platform", "win32")
    normal_dir = tmp_path / "world-writable-on-win"
    normal_dir.mkdir()
    if sys.platform != "win32":
        normal_dir.chmod(0o777)
    # Must NOT treat 0o002 as a stop-walk root on win32.
    assert dsh_plugin_cli.is_stop_walk_root(normal_dir) is False
    # Temp root MUST still stop upward walk.
    assert dsh_plugin_cli.is_stop_walk_root(Path(tempfile.gettempdir())) is True

    # find_dsh_cli locates dsh.cmd / dsh.exe on win32.
    dsh_cmd = tmp_path / "dsh.cmd"
    dsh_cmd.write_text("@echo off\n", encoding="utf-8")
    dsh_cmd.chmod(0o755)

    def _fake_which(name: str) -> str | None:
        return str(dsh_cmd) if name == "dsh.cmd" else None

    assert dsh_plugin.find_dsh_cli(which=_fake_which) == dsh_cmd


def test_adc_credentials_path_win32_and_posix(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_home = Path("C:/Users/student")
    monkeypatch.setattr(Path, "home", lambda: fake_home)
    monkeypatch.delenv("CLOUDSDK_CONFIG", raising=False)

    monkeypatch.setattr(decisions_adapter.sys, "platform", "win32")
    monkeypatch.setenv("APPDATA", r"C:\Users\student\AppData\Roaming")
    assert decisions_adapter._adc_credentials_path() == (
        Path(r"C:\Users\student\AppData\Roaming")
        / "gcloud"
        / "application_default_credentials.json"
    )

    monkeypatch.delenv("APPDATA", raising=False)
    assert decisions_adapter._adc_credentials_path() == (
        fake_home / "AppData" / "Roaming" / "gcloud" / "application_default_credentials.json"
    )

    monkeypatch.setenv("CLOUDSDK_CONFIG", "/custom/gcloud")
    assert decisions_adapter._adc_credentials_path() == (
        Path("/custom/gcloud") / "application_default_credentials.json"
    )

    monkeypatch.delenv("CLOUDSDK_CONFIG", raising=False)
    monkeypatch.setattr(decisions_adapter.sys, "platform", "darwin")
    assert decisions_adapter._adc_credentials_path() == (
        fake_home / ".config" / "gcloud" / "application_default_credentials.json"
    )


@pytest.mark.parametrize(
    "bad_rel",
    [
        "C:foo.txt",
        "D:bar/baz.docx",
        r"C:\foo\bar.txt",
        "C:/foo/bar.txt",
        r"\\example\share\file.txt",
        "//example/share/file.txt",
        "file.txt:$DATA",
        "foo:bar.md",
        "bad<name>.txt",
        "bad>name.txt",
        'bad"name.txt',
        "bad|name.txt",
        "bad?name.txt",
        "bad*name.txt",
        "bad\x07name.txt",
        "setup.secrets.json.",
        "brief.docx ",
        "CON",
        "prn",
        "AUX",
        "nul.tar.gz",
        "COM1.txt",
        "lpt9.docx",
        "sub/CON.txt",
    ],
)
def test_windows_safe_relative_path_rejects_bypass_vectors(tmp_path: Path, bad_rel: str) -> None:
    with pytest.raises(ValueError):
        paths.validate_windows_safe_relative_path(bad_rel)
    with pytest.raises(ValueError):
        paths.confine(tmp_path, bad_rel)
    with pytest.raises(ValueError):
        paths._relative_upload_parts(bad_rel, error_message="bad")
    assert sequence_handoff._validate_arcname(f"sequence/{bad_rel}", is_dir=False) is not None


def test_archive_extractors_reject_casefold_duplicates_and_windows_unsafe_names(
    tmp_path: Path,
) -> None:
    # first_run_install._safe_extract: case-fold duplicate
    dup_zip = tmp_path / "dup.zip"
    with zipfile.ZipFile(dup_zip, "w") as zf:
        zf.writestr("pkg/File.txt", b"one")
        zf.writestr("pkg/file.txt", b"two")
    with zipfile.ZipFile(dup_zip) as zf, pytest.raises(ValueError, match="duplicate"):
        first_run_install._safe_extract(zf, tmp_path / "out-dup")

    # first_run_install._safe_extract: DOS reserved name
    dos_zip = tmp_path / "dos.zip"
    with zipfile.ZipFile(dos_zip, "w") as zf:
        zf.writestr("pkg/CON.txt", b"bad")
    with zipfile.ZipFile(dos_zip) as zf, pytest.raises(ValueError):
        first_run_install._safe_extract(zf, tmp_path / "out-dos")

    # install.update._safe_extract: case-fold duplicate + ADS name
    tar_buf = io.BytesIO()
    with tarfile.open(fileobj=tar_buf, mode="w:gz") as tf:
        for name in ("pkg/Readme.md", "pkg/readme.md"):
            info = tarfile.TarInfo(name)
            info.size = 2
            tf.addfile(info, io.BytesIO(b"hi"))
    tar_buf.seek(0)
    with (
        tarfile.open(fileobj=tar_buf, mode="r:gz") as tf,
        pytest.raises(install_update.UpdateError, match="duplicate"),
    ):
        install_update._safe_extract(tf, tmp_path / "tar-dup")

    ads_buf = io.BytesIO()
    with tarfile.open(fileobj=ads_buf, mode="w:gz") as tf:
        info = tarfile.TarInfo("pkg/file.txt:$DATA")
        info.size = 2
        tf.addfile(info, io.BytesIO(b"hi"))
    ads_buf.seek(0)
    with (
        tarfile.open(fileobj=ads_buf, mode="r:gz") as tf,
        pytest.raises(install_update.UpdateError, match="Windows-unsafe"),
    ):
        install_update._safe_extract(tf, tmp_path / "tar-ads")


@pytest.mark.parametrize(
    "roam_candidate",
    [
        "C:\\",
        "D:\\",
        r"C:\Users",
        r"C:\Windows",
        r"C:\Program Files",
        r"C:\Program Files (x86)",
        r"C:\ProgramData",
        r"\\example\share",
    ],
)
def test_is_roam_root_rejects_windows_roots(roam_candidate: str) -> None:
    assert paths.is_roam_root(Path(roam_candidate)) is True


def test_is_roam_root_rejects_onedrive_env_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    od = tmp_path / "CustomOneDrive"
    od.mkdir()
    monkeypatch.setenv("OneDriveCommercial", str(od))
    assert paths.is_roam_root(od) is True


@pytest.mark.parametrize(
    "sys_candidate",
    [
        r"C:\Windows\System32\cmd.exe",
        r"C:\Program Files\App\data.pdf",
        r"C:\Program Files (x86)\App\data.pdf",
        r"C:\ProgramData\secret.json",
        r"C:\System Volume Information\x",
        r"C:\$Recycle.Bin\x",
        r"C:\Recovery\x",
        "C:\\",
        r"\\example\share\file.pdf",
    ],
)
def test_tool_intake_refuses_windows_system_roots(sys_candidate: str) -> None:
    with pytest.raises(ValueError):
        system_paths.refuse_system_source_path(Path(sys_candidate))


def test_redaction_and_student_voice_scrub_windows_and_unc_paths() -> None:
    win_home = r"C:\Users\alice\Documents\Essay Bot\essay.docx"
    win_home_slash = "C:/Users/bob/Downloads/draft.pdf"
    win_onedrive = r"D:\OneDrive - University\notes.md"
    win_drive = r"D:\ResearchDrive\papers\s1.pdf"
    win_unc = r"\\example\share\secret\file.txt"

    raw = (
        f"home={win_home} slash={win_home_slash} od={win_onedrive} "
        f"drv={win_drive} unc={win_unc} time=12:30 url=https://example.com/path"
    )
    redacted = redaction.redact_text(raw)
    assert "alice" not in redacted
    assert "bob" not in redacted
    assert "ResearchDrive" not in redacted
    assert "OneDrive" not in redacted
    assert r"\\example\share" not in redacted
    assert "12:30" in redacted
    assert "https://example.com/path" in redacted
    assert redaction.redact_text(redacted) == redacted

    assert paths.student_chat_path(win_home) == "Documents/Essay Bot/essay.docx"
    assert paths.student_chat_path(win_home_slash) == "a folder you named on this computer"
    assert paths.student_chat_path(win_drive) == "a folder you named on this computer"
    assert paths.student_chat_path(win_unc) == "a folder you named on this computer"

    prose = (
        f"Saved to {win_home}. "
        f"Also saw {win_home_slash}, {win_drive}, and {win_unc}. "
        "Meeting at 12:30 via https://example.com/path."
    )
    scrubbed = scrub_paths_in_text(prose)
    assert "Documents/Essay Bot/essay.docx" in scrubbed
    assert "alice" not in scrubbed
    assert "bob" not in scrubbed
    assert "ResearchDrive" not in scrubbed
    assert r"\\example\share" not in scrubbed
    assert "12:30" in scrubbed
    assert "https://example.com/path" in scrubbed


def test_repo_hygiene_flags_windows_home_and_unc_paths(tmp_path: Path) -> None:
    hygiene = _load_hygiene()
    repo = tmp_path / "repo"
    repo.mkdir()
    for cmd in (
        ["git", "init", "-q", "."],
        ["git", "config", "user.name", "Test"],
        ["git", "config", "user.email", "test@example.invalid"],
    ):
        subprocess.run(cmd, cwd=repo, check=True)

    # Placeholders pass
    bad_owner = "j" + "doe"
    bad_server = "corp" + "fs01"
    (repo / "ok.md").write_text(
        "C:\\Users\\student\\Documents\n\\\\example\\share\\file\n", encoding="utf-8"
    )
    subprocess.run(["git", "add", "ok.md"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "ok"], cwd=repo, check=True)
    assert hygiene.scan_repo(repo) == []

    # Real Windows home and UNC paths fail with actionable guidance
    bs = "\\"
    home_bad = f"C:{bs}Users{bs}{bad_owner}{bs}docs"
    unc_bad = f"{bs}{bs}{bad_server}{bs}team{bs}x"
    (repo / "bad.py").write_text(
        f'A = r"{home_bad}"\nB = r"{unc_bad}"\n',
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "bad.py"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "bad"], cwd=repo, check=True)
    violations = hygiene.scan_repo(repo)
    assert any("Windows home path" in v and "placeholder" in v for v in violations)
    assert any("Windows UNC path" in v and "placeholder" in v for v in violations)


def test_rematch_security_hardening_vectors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Covers device prefixes, space-padded DOS stems, C0 controls, Public/OneDriveEvil, samestat, and camp_cite."""
    from camp_cite import _docx_security

    # 1. setup_store.safe_beside_mirror_dir rejects PUBLIC and shared tempdir subdirs on win32
    monkeypatch.setattr(setup_store.sys, "platform", "win32")
    monkeypatch.setattr(paths.sys, "platform", "win32")
    fake_home = tmp_path / "user-home"
    fake_home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: fake_home)
    public_dir = tmp_path / "UsersPublic"
    public_dir.mkdir()
    monkeypatch.setenv("PUBLIC", str(public_dir))
    assert setup_store.safe_beside_mirror_dir(public_dir) is False
    assert setup_store.safe_beside_mirror_dir(public_dir / "nested") is False

    shared_tmp = tmp_path / "shared-system-temp"
    shared_tmp.mkdir()
    (shared_tmp / "sub").mkdir()
    monkeypatch.setattr(setup_store.tempfile, "gettempdir", lambda: str(shared_tmp))
    assert setup_store.safe_beside_mirror_dir(shared_tmp / "sub") is False

    # 2. is_allowed_os_link rejects OneDriveEvil and \Users on non-system drives
    monkeypatch.setattr(durable.sys, "platform", "win32")
    monkeypatch.setattr(ui_resources.sys, "platform", "win32")
    monkeypatch.setattr(Path, "home", lambda: Path("C:/Users/student"))
    monkeypatch.setenv("SystemDrive", "C:")
    monkeypatch.delenv("OneDrive", raising=False)
    monkeypatch.delenv("OneDriveCommercial", raising=False)
    monkeypatch.delenv("OneDriveConsumer", raising=False)
    assert durable.is_allowed_os_link(Path("C:/Users/student/OneDriveEvil")) is False
    assert durable.is_allowed_os_link(Path("C:/Users/student/onedrive_link")) is False
    assert durable.is_allowed_os_link(Path("D:/Users")) is False
    assert durable.is_allowed_os_link(Path("C:/Users/student/OneDrive")) is True
    assert durable.is_allowed_os_link(Path("C:/Users/student/OneDrive - Contoso")) is True
    assert ui_resources._is_allowed_os_link(Path("C:/Users/student/OneDriveEvil")) is False
    assert ui_resources._is_allowed_os_link(Path("D:/Users")) is False

    # 3. decision_model/cache.py verifies samestat on non-dir_fd reads
    from decision_model import cache as dm_cache

    monkeypatch.delattr(dm_cache.os, "O_DIRECTORY", raising=False)
    dm_store = HardenedFileCacheStore(tmp_path / "dm")
    dm_store.root_dir.mkdir(parents=True)
    dm_store.put_many([("plan", "k1", {"verdict": "supported"})], tenant="t1")
    assert dm_store.get("plan", "k1", tenant="t1") == {"verdict": "supported"}
    monkeypatch.setattr(dm_cache.os.path, "samestat", lambda _a, _b: False)
    assert dm_store._read_doc_unlocked() is None

    # 4. Device prefixes, forward-slash UNC, drive-relative, and URL preservation
    bs = "\\"
    bad_host = "corp" + "fs01"
    dev_drive = f"{bs}{bs}?{bs}C:{bs}Users{bs}alice{bs}secret.txt"
    dev_unc = f"{bs}{bs}?{bs}UNC{bs}{bad_host}{bs}share{bs}file.txt"
    fwd_unc = f"//{bad_host}/share/file.txt"
    drive_rel = f"C:Users{bs}alice{bs}secret.txt"
    url_with_drive = "https://example.com/C:/foo"

    assert paths.student_chat_path(dev_drive) == "a folder you named on this computer"
    assert paths.student_chat_path(dev_unc) == "a folder you named on this computer"
    assert paths.student_chat_path(fwd_unc) == "a folder you named on this computer"
    assert paths.student_chat_path(drive_rel) == "a folder you named on this computer"

    scrubbed = scrub_paths_in_text(f"a={dev_drive}. b={dev_unc}. c={fwd_unc}. u={url_with_drive}.")
    assert "alice" not in scrubbed
    assert "secret.txt" not in scrubbed
    assert bad_host not in scrubbed
    assert url_with_drive in scrubbed

    redacted = redaction.redact_text(f"a={dev_drive} b={dev_unc} c={fwd_unc} u={url_with_drive}")
    assert "alice" not in redacted
    assert bad_host not in redacted
    assert url_with_drive in redacted

    # 5. \\?\C:\Windows and \\?\UNC\example\share roam roots refused
    assert paths.is_roam_root(Path(f"{bs}{bs}?{bs}C:{bs}Windows")) is True
    assert paths.is_roam_root(Path(f"{bs}{bs}?{bs}C:{bs}ProgramData")) is True
    assert paths.is_roam_root(Path(f"{bs}{bs}?{bs}UNC{bs}example{bs}share")) is True

    # 6. Space-padded DOS stems and leading C0 controls refused before strip
    with pytest.raises(ValueError):
        paths.validate_windows_safe_segment("CON .txt")
    with pytest.raises(ValueError):
        paths.confine(tmp_path, "\tbrief.docx")
    with pytest.raises(ValueError):
        ui_resources.resolve_sources_html_override("CON .html")
    with pytest.raises(ValueError):
        ui_resources.resolve_sources_html_override("\t/tmp/sources.html")

    # 7. dsh_plugin stops upward walk at PUBLIC on win32
    from essay_writer.install.dsh_plugin import cli as dsh_plugin_cli

    monkeypatch.setattr(dsh_plugin_cli.sys, "platform", "win32")
    assert dsh_plugin_cli.is_stop_walk_root(public_dir) is True

    # 8. camp_cite rejects Windows junctions
    class _Refusal(Exception):
        pass

    j_path = tmp_path / "cc-junction"
    j_path.mkdir()
    _mock_win32_junction(monkeypatch, j_path)
    with pytest.raises(_Refusal):
        _docx_security.reject_symlink_chain(j_path / "paper.docx", _Refusal)


def test_drive_relative_redaction_and_windows_documents_internal_volume() -> None:
    """Drive-relative Windows paths redact/scrub cleanly and internal volumes under Documents stay hidden."""
    bs = "\\"
    drv_rel_bs = f"C:Users{bs}alice{bs}secret.txt"
    drv_rel_slash = "C:Users/alice/secret.txt"
    drv_rel_od = f"D:OneDrive - Contoso{bs}notes.docx"
    drv_rel_dir = f"C:folder{bs}secret.txt"
    json_dev = f"{bs}{bs}{bs}{bs}?{bs}{bs}C:{bs}{bs}Users{bs}{bs}alice{bs}{bs}secret.txt"
    benign = "Meeting at 12:30. Note: hello from https://example.com/C:/foo"

    for sample in (drv_rel_bs, drv_rel_slash, drv_rel_od, drv_rel_dir, json_dev):
        scrubbed = scrub_paths_in_text(f"pre {sample} post")
        assert "alice" not in scrubbed, f"leaked in scrub({sample!r}): {scrubbed!r}"
        assert "C:Users" not in scrubbed, f"leaked in scrub({sample!r}): {scrubbed!r}"
        assert "Contoso" not in scrubbed, f"leaked in scrub({sample!r}): {scrubbed!r}"
        assert "secret.txt" not in scrubbed, f"leaked in scrub({sample!r}): {scrubbed!r}"
        assert scrubbed.startswith("pre ") and scrubbed.endswith(" post")

        redacted = redaction.redact_text(f"pre {sample} post")
        assert "alice" not in redacted, f"leaked in redact({sample!r}): {redacted!r}"
        assert "C:Users" not in redacted, f"leaked in redact({sample!r}): {redacted!r}"
        assert "Contoso" not in redacted, f"leaked in redact({sample!r}): {redacted!r}"
        assert redaction.redact_text(redacted) == redacted

    assert scrub_paths_in_text(benign) == benign
    assert redaction.redact_text(benign) == benign

    docs_internal = f"C:{bs}Users{bs}alice{bs}Documents{bs}ResearchDrive{bs}file.pdf"
    dev_docs_internal = f"{bs}{bs}?{bs}{docs_internal}"
    assert paths.student_chat_path(docs_internal) == "a folder you named on this computer"
    assert paths.student_chat_path(dev_docs_internal) == "a folder you named on this computer"


def test_posix_style_paths_scrubbed_and_refused_cross_platform() -> None:
    """POSIX-style paths scrub, block system dirs, and mark roam roots on every platform."""
    for private_path in (
        "/Users/alice/private/notes.txt",
        "/users/alice/brief.pdf",
        "/home/bob/notes.md",
        "/Volumes/Data storage/student/doc.pdf",
        "/private/Users/alice/secret.pdf",
        "/System/Volumes/Data/Users/alice/brief.pdf",
    ):
        assert paths.student_chat_path(private_path) == "a folder you named on this computer"
        scrubbed = scrub_paths_in_text(f'See "{private_path}" for context.')
        assert "alice" not in scrubbed.casefold()
        assert "bob" not in scrubbed.casefold()
        assert "data storage" not in scrubbed.casefold()

    assert paths.student_chat_path("/Users/alice/Documents/draft.docx") == "Documents/draft.docx"

    for sys_path in (
        Path("/private/ETC/hosts"),
        Path("/system/Library/foo"),
        Path("/USR/bin/env"),
        Path(r"\\?\/etc/hosts"),
    ):
        with pytest.raises(ValueError):
            system_paths.refuse_system_source_path(sys_path)

    for roam_path in (Path("/"), Path("/Volumes"), Path("/Volumes/ResearchDrive")):
        assert paths.is_roam_root(roam_path) is True


def test_student_chat_path_cloud_workspace_does_not_leak_windows_drive_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When cwd sits under CLOUD_WORKSPACE on POSIX, Windows drive paths never leak."""
    cloud = tmp_path / "cloud"
    app_dir = cloud / "Essay-writer" / "app"
    app_dir.mkdir(parents=True)
    monkeypatch.setattr(paths, "CLOUD_WORKSPACE", cloud)
    monkeypatch.setattr(paths, "has_cloud_workspace", lambda: True)
    monkeypatch.chdir(app_dir)

    for private_win in (
        "C:/Users/alice/secret.docx",
        "C:Users/alice/secret.txt",
        r"\\?\C:\Users\alice\secret.docx",
    ):
        spoken = paths.student_chat_path(private_win)
        assert spoken == "a folder you named on this computer", (private_win, spoken)
        assert "alice" not in spoken.casefold()
        assert "C:" not in spoken

    docs_win = paths.student_chat_path(r"C:\Users\alice\Documents\draft.docx")
    assert "alice" not in docs_win.casefold()
    assert "C:" not in docs_win
    assert docs_win == "Documents/draft.docx"


def test_workspace_files_refuses_windows_junction_component(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """workspace/files.py refuses Windows NTFS junctions identically to known_paths/paths."""
    from essay_writer.workspace import files

    essay_id = "MOD1011AA-1"
    paths.work_dir(essay_id).mkdir(parents=True, exist_ok=True)
    upload_base = paths.uploads_dir(essay_id)
    junc_dir = upload_base / "junc"
    junc_dir.mkdir(parents=True, exist_ok=True)
    note = junc_dir / "paper.txt"
    note.write_text("content", encoding="utf-8")
    pdf_file = junc_dir / "paper.pdf"
    pdf_file.write_bytes(b"%PDF-1.4\n")

    monkeypatch.setattr(Path, "is_symlink", lambda _self: False)
    monkeypatch.setattr(Path, "is_junction", lambda self: self == junc_dir, raising=False)

    res = files.essay_originals(essay_id, action="read", name="junc/paper.txt", kind="upload")
    assert res.get("ok") is False
    assert res.get("refused") == "files"
    target, _stem, err = files._resolve_page_image_locator(essay_id, "junc/paper.pdf")
    assert target is None
    assert err is not None and err.get("refused") == "files"
    assert paths.path_has_symlink_from(note, upload_base) is True


def test_files_cite_open_and_debug_log_refuse_windows_junctions(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Remaining migrated is_link() checks refuse NTFS junctions even when is_symlink() is False."""
    from essay_writer.citations import cite_open
    from essay_writer.diagnostics import debug_log
    from essay_writer.workspace import files

    essay_id = "MOD1012AA-1"
    seq_work = paths.work_dir(essay_id)
    seq_work.mkdir(parents=True, exist_ok=True)
    upload_base = paths.uploads_dir(essay_id)
    upload_base.mkdir(parents=True, exist_ok=True)

    # files._files(), files._resolve_page_image_locator(), and files._sequence_files()
    junc_pdf = upload_base / "linked.pdf"
    junc_pdf.write_bytes(b"%PDF-1.4\n")
    junc_txt = upload_base / "linked.txt"
    junc_txt.write_text("hello", encoding="utf-8")
    junc_sources = seq_work / "sources.json"
    junc_sources.write_text("{}", encoding="utf-8")
    regular_draft = seq_work / "first-draft.md"
    regular_draft.write_text("# draft\n", encoding="utf-8")

    # debug_log targets: global log, per-sequence ancestor (distinct module), and root
    global_log = debug_log.debug_log_path()
    global_log.write_text("entry\n", encoding="utf-8")
    seq_log_dir = workspace / paths.SETUP_DIRNAME / "MOD1013AA" / "versions" / "1"
    seq_log_dir.mkdir(parents=True, exist_ok=True)
    seq_log = seq_log_dir / debug_log.LOG_FILENAME
    seq_log.write_text("seq-entry\n", encoding="utf-8")

    junction_targets = {junc_pdf, junc_txt, junc_sources, global_log, seq_log_dir}
    monkeypatch.setattr(Path, "is_symlink", lambda _self: False)
    monkeypatch.setattr(Path, "is_junction", lambda self: self in junction_targets, raising=False)

    assert [item["name"] for item in files._files(upload_base)] == []
    target, _stem, err = files._resolve_page_image_locator(essay_id, "linked.pdf")
    assert target is None
    assert err is not None and err.get("refused") == "files"
    assert [item["name"] for item in files._sequence_files(essay_id)] == ["first-draft.md"]

    # cite_open.open_for_citation() and cite_open.read_gathered_text()
    opened = cite_open.open_for_citation(junc_pdf, essay_id=None)
    assert opened.unquoted is True
    assert opened.text == ""
    with pytest.raises(ValueError, match="symlink"):
        cite_open.read_gathered_text(junc_txt, essay_id=None)

    # debug_log: path_has_symlink_from(), _sequence_operator_log_paths(), operator_log_paths(), export
    assert paths.path_has_symlink_from(seq_log, workspace / paths.SETUP_DIRNAME) is True
    assert seq_log not in debug_log._sequence_operator_log_paths()
    assert global_log not in debug_log.operator_log_paths()

    monkeypatch.setattr(debug_log, "operator_log_paths", lambda: (global_log,))
    monkeypatch.setattr(redaction, "land_sha", lambda: "unknown")
    refused = debug_log.essay_debug_export()
    assert refused["ok"] is False
    assert refused["refused"] == "debug-export"

    # Junctioned essay_root itself returns [] from _sequence_operator_log_paths()
    junction_targets.add(workspace / paths.SETUP_DIRNAME)
    assert debug_log._sequence_operator_log_paths() == []


def test_migrated_directory_guards_refuse_os_path_isjunction(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Migrated directory guards refuse simulated NTFS junctions via os.path.isjunction."""
    from essay_writer.engine import roll_forward
    from essay_writer.store.sequence_db import SequenceStore
    from essay_writer.workspace import delete_ledger, vnext_projects

    module = "MOD1014AA"
    essay_id = f"{module}-1"
    mod_dir = paths.essay_dir(module)
    versions_dir = mod_dir / "versions"
    seq_dir = paths.sequence_dir(module, 1)
    seq_dir.mkdir(parents=True, exist_ok=True)
    store = SequenceStore(essay_id)
    store.initialize()

    nested_dir = seq_dir / "sub"
    nested_dir.mkdir()
    nested_file = nested_dir / "notes.txt"
    nested_file.write_text("note", encoding="utf-8")

    junction_norms: set[str] = set()

    def _norm(value: os.PathLike[str] | str) -> str:
        return os.path.normcase(os.path.normpath(os.fspath(value)))

    monkeypatch.setattr(Path, "is_symlink", lambda _self: False)
    monkeypatch.setattr(
        os.path,
        "isjunction",
        lambda p: _norm(p) in junction_norms,
        raising=False,
    )

    junction_norms.add(_norm(nested_dir))
    assert delete_ledger.chain_has_symlink(nested_file, mod_dir) is True
    assert delete_ledger.owned_tree(nested_file, mod_dir) is None

    junction_norms.clear()
    junction_norms.add(_norm(versions_dir))
    with pytest.raises(OSError, match="symbolic link"):
        roll_forward.prepare_roll_forward_plan(
            module=module,
            parent_num=1,
            parent_id=essay_id,
            child_num=2,
            child_id=f"{module}-2",
            args={},
            require_docx=False,
        )

    junction_norms.clear()
    junction_norms.add(_norm(mod_dir))
    with pytest.raises(OSError, match="symlink"):
        vnext_projects.archive_module_direct(module)
    del_res = vnext_projects.vnext_project_delete(module, step="preview", where="grokbot")
    assert del_res.get("ok") is False
    assert del_res.get("refused") == "delete"
