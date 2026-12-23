"""Targeted regression tests for PR 5 (install, redaction, TOML merge, locking, tooling)."""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
import os
import stat
import subprocess
import sys
import tarfile
import tomllib
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from essay_writer.diagnostics import redaction
from essay_writer.install import first_run_host, first_run_install, host_env, update
from essay_writer.workspace import durable

REPO = Path(__file__).resolve().parents[1]


def _load_tool(name: str, filename: str) -> Any:
    path = REPO / "tools" / filename
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _make_release_zip(path: Path, files: dict[str, bytes]) -> str:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _valid_zip_files(version: str = "9.9.9") -> dict[str, bytes]:
    return {
        "essay-writer-main/pyproject.toml": (
            f'[project]\nname = "essay-writer"\nversion = "{version}"\n'
        ).encode(),
        "essay-writer-main/FIRST-RUN.txt": b"pip install -e .\n",
        "essay-writer-main/requirements-build.txt": (
            b"setuptools==84.2.1 --hash=sha256:" + b"0" * 64 + b"\n"
        ),
        "essay-writer-main/requirements-runtime.txt": (
            b"mcp==2.3.0 --hash=sha256:" + b"0" * 64 + b"\n"
        ),
        "essay-writer-main/src/essay_writer/__init__.py": b"",
    }


def _sdist_bytes(tmp_path: Path, version: str = "9.9.9") -> bytes:
    root = tmp_path / f"essay_writer-{version}"
    root.mkdir(exist_ok=True)
    (root / "pyproject.toml").write_text(
        f'[project]\nname = "essay-writer"\nversion = "{version}"\n',
        encoding="utf-8",
    )
    (root / "requirements-build.txt").write_text("", encoding="utf-8")
    (root / "requirements-runtime.txt").write_text("", encoding="utf-8")
    archive = tmp_path / f"essay_writer-{version}.tar.gz"
    with tarfile.open(archive, "w:gz") as bundle:
        bundle.add(root, arcname=root.name)
    return archive.read_bytes()


def _release(version: str = "9.9.9") -> dict[str, Any]:
    return {
        "tag_name": f"v{version}",
        "html_url": "https://example.org/release",
        "assets": [
            {
                "name": f"essay_writer-{version}.tar.gz",
                "browser_download_url": f"https://example.org/essay_writer-{version}.tar.gz",
            },
            {
                "name": "SHA256SUMS",
                "browser_download_url": "https://example.org/SHA256SUMS",
            },
        ],
    }


def _health_payload(version: str) -> dict[str, Any]:
    return {
        "ok": True,
        "alive": True,
        "version": version,
        "doors": [{"id": "essay_health", "tool": "essay_health"}],
    }


# ---------------------------------------------------------------------------
# 1. Unseeded uv .venv installer fallback
# ---------------------------------------------------------------------------


def test_pip_install_command_uses_pip_uv_fallback_and_needs_uv(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(host_env, "has_pip", lambda _py=None: True)
    cmd_pip = host_env.pip_install_command(
        ["--disable-pip-version-check", "--no-deps", "-e", "."],
        python="/opt/py/bin/python",
    )
    assert cmd_pip == [
        "/opt/py/bin/python",
        "-m",
        "pip",
        "install",
        "--disable-pip-version-check",
        "--no-deps",
        "-e",
        ".",
    ]

    monkeypatch.setattr(host_env, "has_pip", lambda _py=None: False)
    monkeypatch.setattr(host_env, "find_uv", lambda: "/opt/bin/uv")
    cmd_uv = host_env.pip_install_command(
        ["--disable-pip-version-check", "--no-deps", "--no-build-isolation", "-e", "."],
        python="/opt/py/bin/python",
    )
    assert cmd_uv == [
        "/opt/bin/uv",
        "pip",
        "install",
        "--python",
        "/opt/py/bin/python",
        "--no-deps",
        "--no-build-isolation",
        "-e",
        ".",
    ]

    monkeypatch.setattr(host_env, "find_uv", lambda: None)
    with pytest.raises(host_env.InstallerUnavailableError) as exc_info:
        host_env.pip_install_command(["-e", "."])
    assert exc_info.value.reason == "needs_uv"


def test_install_uploaded_copy_uses_uv_fallback_and_reports_needs_uv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    upload = tmp_path / "release.zip"
    digest = _make_release_zip(upload, _valid_zip_files())
    dest = tmp_path / "install-uv"
    calls: list[list[str]] = []

    monkeypatch.setattr(host_env, "has_pip", lambda _py=None: False)
    monkeypatch.setattr(host_env, "find_uv", lambda: "/fake/uv")
    result = first_run_install.install_uploaded_copy(
        upload,
        dest=dest,
        pip_runner=lambda cmd, _cwd: (
            calls.append(cmd) or {"returncode": 0, "stdout": "", "stderr": ""}
        ),
        attach=False,
        upload_sha256=digest,
        path_exposer=lambda: None,
        allow_grok_install=False,
    )
    assert result["ok"] is True
    assert len(calls) == 2
    assert calls[0][:5] == ["/fake/uv", "pip", "install", "--python", sys.executable]
    assert "--require-hashes" in calls[0]
    assert calls[1] == [
        "/fake/uv",
        "pip",
        "install",
        "--python",
        sys.executable,
        "--no-deps",
        "--no-build-isolation",
        "-e",
        ".",
    ]

    monkeypatch.setattr(host_env, "find_uv", lambda: None)
    missing = first_run_install.install_uploaded_copy(
        upload,
        dest=tmp_path / "install-missing",
        pip_runner=lambda _cmd, _cwd: {"returncode": 0, "stdout": "", "stderr": ""},
        attach=False,
        upload_sha256=digest,
        path_exposer=lambda: None,
        allow_grok_install=False,
    )
    assert missing["ok"] is False
    assert missing["reason"] == "needs_uv"
    assert "uv" in missing["detail"]


def test_apply_update_uses_uv_fallback_and_reports_needs_uv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(update, "__version__", "1.2.4")
    monkeypatch.setattr(update, "is_developer_checkout", lambda: False)
    archive_bytes = _sdist_bytes(tmp_path)
    digest = hashlib.sha256(archive_bytes).hexdigest()

    def download(_url: str, path: Path) -> None:
        if path.name == "SHA256SUMS":
            path.write_text(f"{digest}  essay_writer-9.9.9.tar.gz\n", encoding="utf-8")
        else:
            path.write_bytes(archive_bytes)

    calls: list[list[str]] = []
    monkeypatch.setattr(host_env, "has_pip", lambda _py=None: False)
    monkeypatch.setattr(host_env, "find_uv", lambda: "/fake/uv")
    ok_res = update.apply_update(
        fetcher=lambda _url: _release(),
        downloader=download,
        pip_runner=lambda cmd, _cwd: (
            calls.append(cmd) or {"returncode": 0, "stdout": "", "stderr": ""}
        ),
        health_runner=lambda: _health_payload("9.9.9"),
        antigravity_refresher=lambda: None,
        dsh_refresher=lambda: None,
    )
    assert ok_res["ok"] is True
    assert calls[0][:5] == ["/fake/uv", "pip", "install", "--python", sys.executable]
    assert "--upgrade" in calls[1]

    monkeypatch.setattr(host_env, "find_uv", lambda: None)
    missing_res = update.apply_update(
        fetcher=lambda _url: _release(),
        downloader=download,
        pip_runner=lambda _cmd, _cwd: {"returncode": 0, "stdout": "", "stderr": ""},
        health_runner=lambda: _health_payload("9.9.9"),
        antigravity_refresher=lambda: None,
        dsh_refresher=lambda: None,
    )
    assert missing_res["ok"] is False
    assert missing_res["reason"] == "needs_uv"


# ---------------------------------------------------------------------------
# 2. Atomic staged zip extraction & symlink/repo guards
# ---------------------------------------------------------------------------


def test_blocked_dest_rejects_symlinks_ancestors_and_repo_checkout(tmp_path: Path) -> None:
    real_dir = tmp_path / "real"
    real_dir.mkdir()
    sym_dir = tmp_path / "sym-dest"
    sym_dir.symlink_to(real_dir)

    assert first_run_install._blocked_dest(sym_dir) is not None
    assert first_run_install._blocked_dest(sym_dir / "nested" / "install") is not None
    assert first_run_install._blocked_dest(durable.repo_root()) is not None
    assert first_run_install._blocked_dest(durable.repo_root() / "src" / "essay_writer") is not None
    assert first_run_install._blocked_dest(tmp_path / "clean-dest") is None


def test_safe_extract_mid_failure_leaves_existing_dest_untouched_and_cleans_stage(
    tmp_path: Path,
) -> None:
    dest = tmp_path / "existing-dest"
    (dest / "pkg").mkdir(parents=True)
    sentinel = dest / "pkg" / "a.txt"
    sentinel.write_text("original-content", encoding="utf-8")

    # Entry 1 extracts cleanly into the sibling staging dir, then entry 2 fails CRC check.
    bad_zip = tmp_path / "corrupt-second.zip"
    with zipfile.ZipFile(bad_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("pkg/a.txt", b"replacement-a")
        zf.writestr("pkg/b.txt", b"x" * 128)

    with zipfile.ZipFile(bad_zip) as zf:
        zf.infolist()[1].CRC ^= 1
        with pytest.raises(zipfile.BadZipFile):
            first_run_install._safe_extract(zf, dest)

    assert sentinel.read_text(encoding="utf-8") == "original-content"
    assert not (dest / "pkg" / "b.txt").exists()
    leftover_stages = [p for p in tmp_path.iterdir() if ".stage-" in p.name]
    assert leftover_stages == []


def test_safe_extract_rejects_preexisting_symlink_in_dest(tmp_path: Path) -> None:
    outside = tmp_path / "outside.txt"
    dest = tmp_path / "dest"
    (dest / "pkg").mkdir(parents=True)
    (dest / "pkg" / "a.txt").symlink_to(outside)

    archive_path = tmp_path / "ok.zip"
    with zipfile.ZipFile(archive_path, "w") as zf:
        zf.writestr("pkg/a.txt", b"pwned")

    with zipfile.ZipFile(archive_path) as zf:
        with pytest.raises(ValueError):
            first_run_install._safe_extract(zf, dest)
    assert not outside.exists()

    # An in-tree symlink is also rejected by the staged-publish pre-flight check.
    victim = dest / "pkg" / "victim.txt"
    victim.write_text("intact", encoding="utf-8")
    (dest / "pkg" / "a.txt").unlink()
    (dest / "pkg" / "a.txt").symlink_to(victim)
    with zipfile.ZipFile(archive_path) as zf:
        with pytest.raises(ValueError, match="symbolic link"):
            first_run_install._safe_extract(zf, dest)
    assert victim.read_text(encoding="utf-8") == "intact"


def test_ensure_prompt_refuses_dangling_symlink_and_writes_atomically(tmp_path: Path) -> None:
    outside = tmp_path / "escaped-prompt.txt"
    root = tmp_path / "project"
    root.mkdir()
    (root / "FIRST-RUN.txt").symlink_to(outside)

    with pytest.raises(ValueError, match="symbolic link"):
        first_run_install._ensure_prompt(root)
    assert not outside.exists()

    clean_root = tmp_path / "clean-project"
    clean_root.mkdir()
    assert first_run_install._ensure_prompt(clean_root) is True
    assert (clean_root / "FIRST-RUN.txt").is_file()
    assert not (clean_root / "FIRST-RUN.txt").is_symlink()


# ---------------------------------------------------------------------------
# 3. Redaction bypasses, JSON-safe path regex & pip output scrubbing
# ---------------------------------------------------------------------------


def test_redaction_url_credentials_midline_headers_and_json_safe_paths() -> None:
    at = "@"
    cred_line = (
        f"proxy https://alice:SuperSecret99{at}10.0.0.1:8080/api "
        f"and http://bob:OtherPass42{at}proxy.example.com:3128/simple"
    )
    red_url = redaction.redact_text(cred_line)
    assert "SuperSecret99" not in red_url
    assert "OtherPass42" not in red_url
    assert "alice:" not in red_url
    assert "bob:" not in red_url
    assert f"https://[redacted]{at}10.0.0.1:8080/api" in red_url
    assert f"http://[redacted]{at}proxy.example.com:3128/simple" in red_url
    assert redaction.redact_text(red_url) == red_url

    headers = (
        "req Cookie: theme=dark; sessionid=CookieSecret999; csrftoken=CsrfSecret111\n"
        "resp Set-Cookie: sid=SetCookieSecret222; Path=/; HttpOnly\n"
        'req Authorization: Digest username="alice", realm="api", nonce="n1", response="DigestSecret333"\n'
        'req Proxy-Authorization: Digest username="bob", response="ProxyDigestSecret444"\n'
    )
    red_headers = redaction.redact_text(headers)
    for leaked in (
        "CookieSecret999",
        "CsrfSecret111",
        "SetCookieSecret222",
        "DigestSecret333",
        "ProxyDigestSecret444",
    ):
        assert leaked not in red_headers

    # Negative-context prose without header colons stays intact.
    benign = "The cookie policy and authorization guide describe digest handling at https://example.org/docs"
    assert redaction.redact_text(benign) == benign

    # JSON-safe path redaction preserves valid JSON structure.
    raw_json = json.dumps({"path": "/Users/alice", "vol": "/Volumes/Data", "ok": True})
    red_json = redaction.redact_text(raw_json)
    parsed = json.loads(red_json)
    assert parsed == {"path": "<home>", "vol": "<volume>", "ok": True}


def test_pip_runners_scrub_proxy_credentials_from_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.install import subprocess_helpers

    at = "@"
    secret_url = f"https://alice:ProxySecret77{at}10.0.0.1:8080/simple"

    class _Completed:
        returncode = 1
        stdout = f"Looking in indexes: {secret_url}\n"
        stderr = f"ERROR connecting via {secret_url} Cookie: a=1; sessionid=PipCookie88\n"

    seen_timeouts: list[int | None] = []

    def fake_run(*_a: object, **kw: object) -> _Completed:
        seen_timeouts.append(kw.get("timeout") if isinstance(kw.get("timeout"), int) else None)
        return _Completed()

    monkeypatch.setattr(subprocess_helpers.subprocess, "run", fake_run)

    for report in (
        subprocess_helpers.run_pip(["pip", "install"], tmp_path),
        subprocess_helpers.run_pip(["pip", "install"], tmp_path, timeout=update.PIP_TIMEOUT),
    ):
        assert "ProxySecret77" not in report["stdout"]
        assert "ProxySecret77" not in report["stderr"]
        assert "PipCookie88" not in report["stderr"]
        assert "[redacted]" in report["stdout"]
        assert "[redacted]" in report["stderr"]
    assert seen_timeouts == [180, update.PIP_TIMEOUT]


def test_installed_health_report_scrubs_secrets_from_oserror(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from essay_writer.install import subprocess_helpers

    fake_key = "sk-or-" + "v1-" + ("9" * 20)

    def raise_secret(*_args: object, **_kwargs: object) -> None:
        raise OSError(f"health probe failed with {fake_key} for student@example.org")

    monkeypatch.setattr(subprocess_helpers.subprocess, "run", raise_secret)
    report = subprocess_helpers.installed_health_report()
    assert report["ok"] is False
    assert "sk-or-v1-" not in report["reason"]
    assert "student@example.org" not in report["reason"]


# ---------------------------------------------------------------------------
# 4. TOML merging fixes (first_run_host.py)
# ---------------------------------------------------------------------------


def test_merge_build_toml_preserves_array_of_tables_strips_comments_and_removes_reviewer(
    tmp_path: Path,
) -> None:
    cfg = tmp_path / ".grok" / "config.toml"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(
        "[mcp_servers.essay-writer] # managed comment\n"
        'command = "old-writer"\n'
        "args = []\n"
        "enabled = true\n\n"
        "[[custom_rules]] # user array of tables\n"
        'name = "keep-me"\n'
        'pattern = "foo#bar"\n\n'
        '[mcp_servers."essay-reviewer"]\n'
        'command = "old-reviewer"\n'
        'args = ["--reviewer"]\n'
        "enabled = true\n\n"
        "[other_section]\n"
        'kept = "yes"\n',
        encoding="utf-8",
    )

    first_run_host._merge_build_toml(cfg, reviewer=False)
    merged = cfg.read_text(encoding="utf-8")
    parsed = tomllib.loads(merged)
    assert parsed["custom_rules"] == [{"name": "keep-me", "pattern": "foo#bar"}]
    assert parsed["other_section"] == {"kept": "yes"}
    assert "essay-writer" in parsed["mcp_servers"]
    assert "essay-reviewer" not in parsed["mcp_servers"]
    assert "old-writer" not in merged
    assert "old-reviewer" not in merged


def test_merge_build_toml_refuses_invalid_toml_without_corrupting_file(tmp_path: Path) -> None:
    cfg = tmp_path / ".grok" / "config.toml"
    cfg.parent.mkdir(parents=True)
    broken = "[broken\nkey = = =\n"
    cfg.write_text(broken, encoding="utf-8")

    with pytest.raises(ValueError, match="not valid TOML"):
        first_run_host._merge_build_toml(cfg, reviewer=True)
    assert cfg.read_text(encoding="utf-8") == broken


# ---------------------------------------------------------------------------
# 5. update.py lock scope & lock-dir hardening
# ---------------------------------------------------------------------------

_PROBE_LOCK_CODE = """
import sys
from pathlib import Path
from essay_writer.workspace import durable

lock_path = Path(sys.argv[1])
fd = durable.os.open(
    lock_path,
    durable.os.O_RDWR
    | durable.os.O_CREAT
    | getattr(durable.os, "O_BINARY", 0)
    | getattr(durable.os, "O_NOINHERIT", 0),
    0o600,
)
try:
    try:
        durable.try_flock_nonblocking(fd)
    except OSError:
        print("busy")
    else:
        print("acquired")
        durable.unlock_fd(fd)
finally:
    durable.os.close(fd)
"""


def _probe_lock_state(path: Path) -> str:
    env = os.environ.copy()
    src = str(Path(__file__).resolve().parents[1] / "src")
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = os.pathsep.join(part for part in (src, existing) if part)
    proc = subprocess.run(
        [sys.executable, "-c", _PROBE_LOCK_CODE, str(path)],
        env=env,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return proc.stdout.strip()


def test_apply_update_keeps_lock_held_across_health_and_antigravity_refresh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lock_dir = tmp_path / "locks"
    lock_dir.mkdir(mode=0o700)
    lock_path = lock_dir / "update.lock"
    monkeypatch.setenv("ESSAY_WRITER_UPDATE_LOCK", str(lock_path))
    monkeypatch.setattr(update, "__version__", "1.2.4")
    monkeypatch.setattr(update, "is_developer_checkout", lambda: False)

    archive_bytes = _sdist_bytes(tmp_path)
    digest = hashlib.sha256(archive_bytes).hexdigest()

    def download(_url: str, path: Path) -> None:
        if path.name == "SHA256SUMS":
            path.write_text(f"{digest}  essay_writer-9.9.9.tar.gz\n", encoding="utf-8")
        else:
            path.write_bytes(archive_bytes)

    observed: dict[str, str] = {}

    def pip_runner(_cmd: list[str], _cwd: Path) -> dict[str, Any]:
        observed["pip"] = _probe_lock_state(lock_path)
        return {"returncode": 0, "stdout": "", "stderr": ""}

    def health_runner() -> dict[str, Any]:
        observed["health"] = _probe_lock_state(lock_path)
        return _health_payload("9.9.9")

    def antigravity_refresher() -> dict[str, Any]:
        observed["antigravity"] = _probe_lock_state(lock_path)
        return {"ok": True, "host": "antigravity"}

    def dsh_refresher() -> dict[str, Any]:
        observed["dsh"] = _probe_lock_state(lock_path)
        return {"ok": True, "host": "dsh"}

    res = update.apply_update(
        fetcher=lambda _url: _release(),
        downloader=download,
        pip_runner=pip_runner,
        health_runner=health_runner,
        antigravity_refresher=antigravity_refresher,
        dsh_refresher=dsh_refresher,
    )
    assert res["ok"] is True
    assert observed == {"pip": "busy", "health": "busy", "antigravity": "busy", "dsh": "busy"}
    assert _probe_lock_state(lock_path) == "acquired"


def test_update_lock_hardens_dir_permissions_and_rejects_unsafe_lock_dirs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Default lock dir created with 0o700 and pre-existing 0o755 tightened to 0o700 (POSIX).
    monkeypatch.delenv("ESSAY_WRITER_UPDATE_LOCK", raising=False)
    default_dir = update._lock_path().parent
    with update._update_lock():
        if sys.platform != "win32":
            assert stat.S_IMODE(default_dir.lstat().st_mode) == 0o700

    if sys.platform != "win32":
        os.chmod(default_dir, 0o755)  # noqa: S103 - intentionally test tightening permissive mode
        with update._update_lock():
            assert stat.S_IMODE(default_dir.lstat().st_mode) == 0o700

        # Group/world-writable lock dir is refused.
        os.chmod(default_dir, 0o777)  # noqa: S103 - intentionally test refusing world-writable dir
        with pytest.raises(update.UpdateError, match="unsafe permissions"):
            with update._update_lock():
                pass

    # Non-directory lock parent is refused.
    file_parent = tmp_path / "not-a-dir"
    file_parent.write_text("file", encoding="utf-8")
    monkeypatch.setenv("ESSAY_WRITER_UPDATE_LOCK", str(file_parent / "update.lock"))
    with pytest.raises(update.UpdateError):
        with update._update_lock():
            pass


# ---------------------------------------------------------------------------
# 6. Tooling hardening & hygiene improvements
# ---------------------------------------------------------------------------


def test_release_acceptance_verify_sha256sums_hardening(tmp_path: Path) -> None:
    acceptance = _load_tool("_pr5_release_acceptance", "release_acceptance.py")
    wheel = tmp_path / "essay_writer-1.0.0-py3-none-any.whl"
    sdist = tmp_path / "essay_writer-1.0.0.tar.gz"
    wheel.write_bytes(b"wheel-bytes")
    sdist.write_bytes(b"sdist-bytes")
    wh = hashlib.sha256(b"wheel-bytes").hexdigest()
    sh = hashlib.sha256(b"sdist-bytes").hexdigest()

    sums = tmp_path / "SHA256SUMS"
    sums.write_text(f"{wh}  {wheel.name}\n{sh}  {sdist.name}\n", encoding="utf-8")
    verified = acceptance.verify_sha256sums(tmp_path, sums, expected_names=(wheel.name, sdist.name))
    assert verified == {wheel.name: wh, sdist.name: sh}

    # Missing expected asset fails.
    sums.write_text(f"{wh}  {wheel.name}\n", encoding="utf-8")
    with pytest.raises(SystemExit):
        acceptance.verify_sha256sums(tmp_path, sums, expected_names=(wheel.name, sdist.name))

    # Duplicate/conflicting entry fails.
    sums.write_text(f"{wh}  {wheel.name}\n{wh}  {wheel.name}\n", encoding="utf-8")
    with pytest.raises(SystemExit):
        acceptance.verify_sha256sums(tmp_path, sums)

    # Path traversal entry fails.
    outside = tmp_path.parent / "outside-probe.txt"
    sums.write_text(f"{wh}  ../{outside.name}\n", encoding="utf-8")
    with pytest.raises(SystemExit):
        acceptance.verify_sha256sums(tmp_path, sums)

    sums.write_text(f"{wh}  sub/{wheel.name}\n", encoding="utf-8")
    with pytest.raises(SystemExit):
        acceptance.verify_sha256sums(tmp_path, sums)


def test_check_repo_hygiene_extended_secrets_and_include_untracked(tmp_path: Path) -> None:
    hygiene = _load_tool("_pr5_check_repo_hygiene", "check_repo_hygiene.py")
    repo = tmp_path / "repo"
    repo.mkdir()
    for args in (
        ["git", "init", "-q", "."],
        ["git", "config", "user.name", "Test"],
        ["git", "config", "user.email", "test@example.invalid"],
    ):
        subprocess.run(args, cwd=repo, check=True)
    (repo / ".gitignore").write_text("ignored.py\n", encoding="utf-8")
    subprocess.run(["git", "add", ".gitignore"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=repo, check=True)

    # Extended secret prefixes (constructed dynamically so this test stays clean).
    secrets = [
        "x" + "ai-" + "A1b2C3d4E5f6G7h8I9j0",
        "AI" + "za" + "SyD1234567890abcdef",
        "gh" + "o_" + "A" * 20,
        "gh" + "u_" + "B" * 20,
        "gh" + "s_" + "C" * 20,
        "gh" + "r_" + "D" * 20,
        "AS" + "IA" + "0123456789ABCDEF",
    ]
    for idx, token in enumerate(secrets):
        target = repo / f"secret_{idx}.py"
        target.write_text(f"VAL = {token!r}\n", encoding="utf-8")
        # Untracked file is ignored without --include-untracked and caught with it.
        assert hygiene.scan_repo(repo, include_untracked=False) == []
        found = hygiene.scan_repo(repo, include_untracked=True)
        assert any("secret material" in line for line in found), token
        target.unlink()

    # Untracked non-ignored file with real home path is caught with --include-untracked.
    bad_path = "/" + "Users/jdoe/private"
    (repo / "new_test.py").write_text(f"P = {bad_path!r}\n", encoding="utf-8")
    (repo / "ignored.py").write_text(f"P = {bad_path!r}\n", encoding="utf-8")
    (repo / "notes.local.md").write_text("my local scratch\n", encoding="utf-8")

    untracked_violations = hygiene.scan_repo(repo, include_untracked=True)
    assert any(
        "new_test.py" in line and "real home or volume path" in line
        for line in untracked_violations
    )
    assert not any("ignored.py" in line for line in untracked_violations)
    assert not any("local notes must stay untracked" in line for line in untracked_violations)


def test_run_gates_passes_include_untracked_on_allow_dirty_and_tag_release_uses_public_helpers_and_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tag_release = _load_tool("_pr5_tag_release", "tag_release.py")
    run_gates = tag_release.run_gates

    # Verify tag_release has zero private run_gates._* calls in its AST.
    tree = ast.parse((REPO / "tools" / "tag_release.py").read_text(encoding="utf-8"))
    private_refs = [
        node.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "run_gates"
        and node.attr.startswith("_")
    ]
    assert private_refs == []

    # Verify run_gates --allow-dirty passes --include-untracked to check_repo_hygiene.py
    # and tag_release passes cwd=root to every git command.
    git_dir = tmp_path / "gitdir"
    repo = tmp_path / "repo"
    git_dir.mkdir()
    repo.mkdir()
    recorded: list[tuple[list[str], Path | None]] = []
    now = datetime(2026, 12, 14, 12, 0, tzinfo=timezone(timedelta(hours=0)))
    versions = {"python": "3.15.2", "ruff": "0.17.4", "mypy": "2.4.1"}
    head_sha = "a" * 40

    def fake_command(
        args: list[str], cwd: Path | None = None, env: dict[str, str] | None = None
    ) -> tuple[int, str]:
        recorded.append((list(args), cwd))
        if args == ["git", "rev-parse", "--show-toplevel"]:
            return 0, f"{repo}\n"
        if args == ["git", "rev-parse", "--git-dir"]:
            return 0, f"{git_dir}\n"
        if args == ["git", "status", "--porcelain"]:
            return 0, ""
        if args == ["git", "rev-parse", "HEAD"]:
            return 0, f"{head_sha}\n"
        if args == ["git", "rev-parse", "--abbrev-ref", "HEAD"]:
            return 0, "main\n"
        if args[:3] == ["git", "rev-parse", "--verify"]:
            return 1, ""
        if args[:3] == ["git", "ls-remote", "--tags"]:
            return 0, ""
        if args[:3] == ["git", "tag", "-a"]:
            return 0, ""
        return 0, "ok\n"

    monkeypatch.setattr(run_gates, "command", fake_command)
    monkeypatch.setattr(run_gates, "now", lambda: now)
    monkeypatch.setattr(run_gates, "current_versions", lambda: dict(versions))
    monkeypatch.setattr(tag_release, "version_check", lambda _tag, _root: (0, ""))

    assert run_gates.main(["--allow-dirty"]) == 0
    hygiene_cmds = [
        args for args, _cwd in recorded if any("check_repo_hygiene.py" in a for a in args)
    ]
    assert hygiene_cmds and "--include-untracked" in hygiene_cmds[0]

    recorded.clear()
    stamp = {
        "head_sha": head_sha,
        "branch": "main",
        "mode": "full",
        "clean": True,
        "when": now.isoformat(),
        **versions,
        "steps": {step: "pass" for step in run_gates.FULL_STEPS},
    }
    (git_dir / run_gates.STAMP_NAME).write_text(json.dumps(stamp), encoding="utf-8")
    assert tag_release.main(["v1.2.3"]) == 0
    git_calls = [(args, cwd) for args, cwd in recorded if args and args[0] == "git"]
    # Every git call after repo_root() must pass cwd=repo.
    for args, cwd in git_calls:
        if args != ["git", "rev-parse", "--show-toplevel"]:
            assert cwd == repo, (args, cwd)


def test_citation_report_uses_only_public_essay_writer_imports() -> None:
    tree = ast.parse((REPO / "tools" / "citation_report.py").read_text(encoding="utf-8"))
    private_imports: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("essay_writer"):
            parts = (node.module or "").split(".")
            if any(part.startswith("_") for part in parts):
                private_imports.append(node.module or "")
            for alias in node.names:
                if alias.name.startswith("_"):
                    private_imports.append(f"{node.module}.{alias.name}")
    assert private_imports == []
