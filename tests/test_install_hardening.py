"""Install hardening: consent only authorises the download, not execution.

The reviewed behavior piped the downloaded installer script straight into
bash from setup with no consent. These tests pin the replacement: no consent
changes nothing, consent downloads and reports SHA-256 without running, and
execution needs a matching expected SHA-256 with a fixed argv. The same file
pins that secret files are created 0600 before any content exists.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
import sys
import zipfile
from pathlib import Path
from typing import Any

import pytest
from helpers import ESSAY, open_sequence

from essay_writer.install import (
    first_run,
    first_run_install,
    quarantine,
)
from essay_writer.install import mac_handoff as first_run_mac
from essay_writer.install.first_run import (
    GROK_INSTALL_HASH_MISMATCH,
    GROK_INSTALL_NEEDS_CONSENT,
    GROK_INSTALL_NEEDS_HASH,
    GROK_INSTALL_SHA256_ENV,
    GROK_INSTALL_URL,
    GROK_MANUAL_INSTALL,
    GROK_VERSION_NOT_UNIFIED,
    ensure_grok,
    grok_install_consent,
    package_root,
)
from essay_writer.server import first_run_request
from essay_writer.workspace.durable import repo_root

INSTALLER_PAYLOAD = b"#!/bin/sh\necho fake-grok-install\n"
INSTALLER_SHA = hashlib.sha256(INSTALLER_PAYLOAD).hexdigest()

CURL = "/usr/bin/curl"
BASH = "/usr/bin/bash"


def _missing_grok(monkeypatch) -> None:
    """No grok on disk and not the Mac, so the consent branch is reachable."""
    monkeypatch.setattr("essay_writer.install.host_env.on_mac", lambda: False)
    monkeypatch.setattr("essay_writer.install.setup.grokbuild_binary", lambda: None)
    monkeypatch.delenv("ESSAY_WRITER_ALLOW_GROK_INSTALL", raising=False)
    monkeypatch.delenv(GROK_INSTALL_SHA256_ENV, raising=False)


def _fixed_which(monkeypatch) -> None:
    """Deterministic curl and bash paths, so these tests do not depend on the host."""
    monkeypatch.setattr(
        "essay_writer.install.first_run_install.shutil.which", lambda name: f"/usr/bin/{name}"
    )


def _downloader(monkeypatch, state: dict, ran: list[dict]) -> None:
    """Fake subprocess.run: curl writes the payload; bash records and installs."""

    def fake_run(argv, **kwargs):
        ran.append({"argv": list(argv), "kwargs": kwargs})
        if Path(str(argv[0])).name == "curl":
            Path(str(argv[argv.index("-o") + 1])).write_bytes(INSTALLER_PAYLOAD)
        else:
            state["binary"] = "/opt/grok"

        class Completed:
            returncode = 0
            stdout = "installed"
            stderr = ""

        return Completed()

    monkeypatch.setattr("essay_writer.install.first_run_install.subprocess.run", fake_run)


def _working_grok(monkeypatch, state: dict) -> None:
    monkeypatch.setattr("essay_writer.install.setup.grokbuild_binary", lambda: state["binary"])
    monkeypatch.setattr(
        "essay_writer.install.setup.grokbuild_version", lambda _path: "grok 2.0.0 [unified]"
    )


def test_no_consent_downloads_nothing_and_changes_nothing(monkeypatch, tmp_path):
    """No consent: no download, no exec, no temp file, and manual install guidance."""
    _missing_grok(monkeypatch)
    monkeypatch.setattr(
        "essay_writer.install.first_run_install.subprocess.run",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("no exec without consent")),
    )
    monkeypatch.setattr(
        "essay_writer.install.first_run_install.tempfile.mkdtemp",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("no temp file without consent")
        ),
    )
    monkeypatch.setenv("TMPDIR", str(tmp_path))

    result = ensure_grok()

    assert result["reason"] == GROK_INSTALL_NEEDS_CONSENT
    assert result["consent_required"] is True
    assert result["ran_install"] is False
    assert result["downloaded"] is False
    assert result["manual_install"] == GROK_MANUAL_INSTALL
    assert "curl -fsS " in result["manual_install"]
    assert "| bash" not in result["manual_install"]
    assert "a grok build install was not attempted" in result["residual"].casefold()
    assert "--install-grok" in result["residual"]
    assert "--grok-sha256" in result["residual"]
    assert list(tmp_path.iterdir()) == []


def test_consent_flag_env_and_hash_flag_are_parsed(monkeypatch):
    """--install-grok, the env consent, and --grok-sha256 are the documented switches."""
    monkeypatch.delenv("ESSAY_WRITER_ALLOW_GROK_INSTALL", raising=False)
    assert grok_install_consent() is False
    assert first_run._parse(["--install-grok"])["allow_grok_install"] is True
    assert first_run._parse(["--no-install-grok"])["allow_grok_install"] is False
    assert first_run_request(["--install-grok"]) is True
    assert first_run_request(["--no-install-grok"]) is True
    assert first_run_request(["--grok-sha256", "a" * 64]) is True

    parsed = first_run._parse(["--install-grok", "--grok-sha256", "A" * 64])
    assert parsed["grok_sha256"] == "a" * 64
    assert parsed["allow_grok_install"] is True

    for bad in ("not-a-hash", "a" * 63, "g" * 64):
        with pytest.raises(ValueError):
            first_run._parse(["--grok-sha256", bad])
    with pytest.raises(ValueError):
        first_run._parse(["--grok-sha256"])

    for value in ("1", "true", "TRUE", "yes", "on"):
        monkeypatch.setenv("ESSAY_WRITER_ALLOW_GROK_INSTALL", value)
        assert grok_install_consent() is True
    for value in ("", "0", "false", "no"):
        monkeypatch.setenv("ESSAY_WRITER_ALLOW_GROK_INSTALL", value)
        assert grok_install_consent() is False


def test_env_consent_runs_the_injected_installer_without_shell(monkeypatch):
    """Env consent is enough for the test seam; the fake installer records that it ran."""
    _missing_grok(monkeypatch)
    monkeypatch.setenv("ESSAY_WRITER_ALLOW_GROK_INSTALL", "1")
    monkeypatch.setattr(
        "essay_writer.install.first_run_install._run_grok_installer", _forbidden("no real download")
    )
    ran: list[str] = []
    state = {"binary": None}

    def fake():
        ran.append("installer")
        state["binary"] = "/opt/grok"
        return {"returncode": 0}

    _working_grok(monkeypatch, state)

    result = ensure_grok(installer=fake)
    assert ran == ["installer"]
    assert result["ok"] is True
    assert result["ran_install"] is True


def test_consent_without_expected_hash_downloads_but_never_executes(monkeypatch):
    """Consent downloads and reports the hash; without a pin it stops needs-hash."""
    _missing_grok(monkeypatch)
    _fixed_which(monkeypatch)
    state = {"binary": None}
    ran: list[dict] = []
    _downloader(monkeypatch, state, ran)
    monkeypatch.setattr("essay_writer.install.setup.grokbuild_binary", lambda: None)

    result = ensure_grok(allow_install=True)

    assert result["ok"] is False
    assert result["reason"] == GROK_INSTALL_NEEDS_HASH
    installer = result["installer"]
    assert installer["reason"] == GROK_INSTALL_NEEDS_HASH
    assert installer["executed"] is False
    assert installer["sha256"] == INSTALLER_SHA
    assert installer["bytes"] == len(INSTALLER_PAYLOAD)
    assert INSTALLER_SHA in installer["instruction"]
    assert "--grok-sha256" in installer["instruction"]
    script = Path(str(installer["path"]))
    assert script.name == "grok-install.sh"
    assert script.is_file()
    assert script.read_bytes() == INSTALLER_PAYLOAD
    assert [run["argv"][0] for run in ran] == [CURL]
    assert all(run["kwargs"]["shell"] is False for run in ran)


def test_matching_expected_hash_runs_the_downloaded_file_with_fixed_argv(monkeypatch):
    """A matching --grok-sha256 runs the downloaded file with no shell."""
    _missing_grok(monkeypatch)
    _fixed_which(monkeypatch)
    state = {"binary": None}
    ran: list[dict] = []
    _downloader(monkeypatch, state, ran)
    _working_grok(monkeypatch, state)

    result = ensure_grok(allow_install=True, expected_sha256=INSTALLER_SHA)

    assert result["ok"] is True
    assert result["ran_install"] is True
    assert result["version"] == "grok 2.0.0 [unified]"
    installer = result["installer"]
    assert installer["sha256"] == INSTALLER_SHA
    assert installer["expected_sha256"] == INSTALLER_SHA
    assert installer["executed"] is True
    assert installer["url"] == GROK_INSTALL_URL
    assert installer["returncode"] == 0
    script = Path(str(installer["path"]))
    assert script.name == "grok-install.sh"
    assert script.read_bytes() == INSTALLER_PAYLOAD

    assert [run["argv"][0] for run in ran] == [CURL, BASH]
    download_argv = ran[0]["argv"]
    assert download_argv == [
        CURL,
        "-q",
        "-fsS",
        "--proto",
        "=https",
        "--proto-redir",
        "=https",
        "--tlsv1.2",
        "--connect-timeout",
        "15",
        "--max-time",
        "60",
        "--max-filesize",
        str(5 * 1024 * 1024),
        GROK_INSTALL_URL,
        "-o",
        str(script),
    ]
    exec_argv = ran[1]["argv"]
    assert exec_argv == [BASH, str(script)]
    for run in ran:
        assert run["kwargs"]["shell"] is False
        assert not any("|" in str(part) for part in run["argv"])
    assert "-lc" not in exec_argv


def test_env_hash_pin_also_authorises_execution(monkeypatch):
    """ESSAY_WRITER_GROK_INSTALL_SHA256 is the documented env form of the pin."""
    _missing_grok(monkeypatch)
    monkeypatch.setenv(GROK_INSTALL_SHA256_ENV, INSTALLER_SHA)
    _fixed_which(monkeypatch)
    state = {"binary": None}
    ran: list[dict] = []
    _downloader(monkeypatch, state, ran)
    _working_grok(monkeypatch, state)

    result = ensure_grok(allow_install=True)

    assert result["ok"] is True
    assert result["installer"]["executed"] is True
    assert [run["argv"][0] for run in ran] == [CURL, BASH]


def test_mismatched_expected_hash_does_not_execute(monkeypatch):
    """A wrong expected SHA-256 reports the mismatch and runs nothing."""
    _missing_grok(monkeypatch)
    _fixed_which(monkeypatch)

    def fake_run(argv, **_kwargs):
        if Path(str(argv[0])).name == "curl":
            Path(str(argv[argv.index("-o") + 1])).write_bytes(INSTALLER_PAYLOAD)

            class Downloaded:
                returncode = 0
                stdout = ""
                stderr = ""

            return Downloaded()
        raise AssertionError("a hash mismatch must not run")

    monkeypatch.setattr("essay_writer.install.first_run_install.subprocess.run", fake_run)
    monkeypatch.setattr("essay_writer.install.setup.grokbuild_binary", lambda: None)

    result = ensure_grok(allow_install=True, expected_sha256="0" * 64)

    assert result["ok"] is False
    assert result["reason"] == GROK_INSTALL_HASH_MISMATCH
    assert result["installer"]["reason"] == GROK_INSTALL_HASH_MISMATCH
    assert result["installer"]["executed"] is False
    assert result["installer"]["expected_sha256"] == "0" * 64
    assert result["installer"]["sha256"] == INSTALLER_SHA
    assert result["installer"]["bytes"] == len(INSTALLER_PAYLOAD)


def test_an_invalid_expected_hash_is_not_a_pin(monkeypatch):
    """A malformed pin is ignored, so execution still waits for a real hash."""
    _missing_grok(monkeypatch)
    _fixed_which(monkeypatch)
    state = {"binary": None}
    ran: list[dict] = []
    _downloader(monkeypatch, state, ran)
    monkeypatch.setattr("essay_writer.install.setup.grokbuild_binary", lambda: None)

    result = ensure_grok(allow_install=True, expected_sha256="not-a-sha")

    assert result["reason"] == GROK_INSTALL_NEEDS_HASH
    assert [run["argv"][0] for run in ran] == [CURL]


def test_missing_curl_refuses_without_running_anything(monkeypatch):
    """No curl means no download, no exec, and a named reason."""
    _missing_grok(monkeypatch)
    monkeypatch.setattr("essay_writer.install.first_run_install.shutil.which", lambda _name: None)
    monkeypatch.setattr(
        "essay_writer.install.first_run_install.subprocess.run",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("must not run")),
    )
    result = ensure_grok(allow_install=True)
    assert result["ok"] is False
    assert result["installer"]["reason"] == "grok-install-curl-missing"
    assert result["ran_install"] is True


def test_mac_is_refused_even_with_consent_and_hash(monkeypatch):
    """Consent and a hash never install Grok Build on the Mac."""
    _missing_grok(monkeypatch)
    monkeypatch.setenv("ESSAY_WRITER_ALLOW_GROK_INSTALL", "1")
    monkeypatch.setattr("essay_writer.install.host_env.on_mac", lambda: True)
    monkeypatch.setattr(
        "essay_writer.install.first_run_install._run_grok_installer",
        _forbidden("never install on the Mac"),
    )
    result = ensure_grok(expected_sha256=INSTALLER_SHA)
    assert result["reason"] == "mac-no-install"
    assert result["ran_install"] is False


@pytest.mark.parametrize(
    "version_line",
    ["grok 1.9.0 [unified]", "grok 2.0.15", "cursor-agent 0.9.0"],
)
def test_non_unified_or_pre_2_grok_version_is_refused(monkeypatch, version_line):
    """Setup requires a version line containing both `grok 2.` and `[unified]`."""
    monkeypatch.setattr("essay_writer.install.host_env.on_mac", lambda: False)
    monkeypatch.setattr("essay_writer.install.setup.grokbuild_binary", lambda: "/opt/grok")
    monkeypatch.setattr("essay_writer.install.setup.grokbuild_version", lambda _path: version_line)

    existing = ensure_grok()
    assert existing["ok"] is False
    assert existing["installed"] is True
    assert existing["ran_install"] is False
    assert existing["reason"] == GROK_VERSION_NOT_UNIFIED
    assert existing["version"] == version_line

    state = {"binary": None}
    monkeypatch.setattr("essay_writer.install.setup.grokbuild_binary", lambda: state["binary"])

    def fake_installer():
        state["binary"] = "/opt/grok"
        return {"returncode": 0}

    installed = ensure_grok(installer=fake_installer, allow_install=True)
    assert installed["ok"] is False
    assert installed["ran_install"] is True
    assert installed["reason"] == GROK_VERSION_NOT_UNIFIED


def test_install_uploaded_copy_plumbs_the_expected_hash(monkeypatch, tmp_path):
    """The first-run install path hands --grok-sha256 to the installer."""
    seen: dict[str, object] = {}

    def fake_ensure(installer=None, *, allow_install=None, expected_sha256=None):
        seen["allow_install"] = allow_install
        seen["expected_sha256"] = expected_sha256
        return {"ok": False, "reason": GROK_INSTALL_NEEDS_HASH}

    monkeypatch.setattr("essay_writer.install.first_run_install.ensure_grok", fake_ensure)
    monkeypatch.setattr("essay_writer.install.first_run_host.expose_writer_on_path", lambda: None)
    monkeypatch.setattr(
        "essay_writer.install.first_run_install.install_self_check",
        lambda: {"ok": True, "tool": "essay_health"},
    )
    monkeypatch.setattr(
        "essay_writer.install.mac_handoff.attach_friend_upgrade_fo_card",
        lambda payload, **_kwargs: payload,
    )
    source = tmp_path / "tree"
    source.mkdir()
    (source / "pyproject.toml").write_text(
        '[project]\nname = "essay-writer"\nversion = "0.1.0"\n', encoding="utf-8"
    )
    (source / "FIRST-RUN.txt").write_text("prompt", encoding="utf-8")
    (source / "requirements-build.txt").write_text(
        "setuptools==84.2.1 --hash=sha256:" + "0" * 64 + "\n", encoding="utf-8"
    )
    (source / "requirements-runtime.txt").write_text(
        "mcp==2.3.0 --hash=sha256:" + "0" * 64 + "\n", encoding="utf-8"
    )

    result = first_run.install_uploaded_copy(
        source,
        pip_runner=lambda _command, _cwd: {"returncode": 0, "stdout": "", "stderr": ""},
        attach=False,
        grok_installer=lambda: {"returncode": 0},
        allow_grok_install=True,
        grok_sha256=INSTALLER_SHA,
    )

    assert result["ok"] is True
    assert seen == {"allow_install": True, "expected_sha256": INSTALLER_SHA}


def test_pip_install_report_keeps_the_needs_consent_reason(monkeypatch, tmp_path):
    """The install report carries the structured reason instead of installing silently."""
    _missing_grok(monkeypatch)
    monkeypatch.setattr(
        "essay_writer.install.subprocess_helpers.run_pip", lambda _cmd, _cwd: {"returncode": 0}
    )
    monkeypatch.setattr("essay_writer.install.first_run_host.expose_writer_on_path", lambda: None)
    monkeypatch.setattr(
        "essay_writer.install.first_run_host.attach_build_mcp", lambda *a, **k: None
    )
    monkeypatch.setattr(
        "essay_writer.install.first_run_install.install_self_check",
        lambda: {"ok": True, "tool": "essay_health"},
    )
    monkeypatch.setattr(
        "essay_writer.install.mac_handoff.attach_friend_upgrade_fo_card",
        lambda payload, **_kwargs: payload,
    )
    source = tmp_path / "tree"
    source.mkdir()
    (source / "pyproject.toml").write_text(
        '[project]\nname = "essay-writer"\nversion = "0.1.0"\n', encoding="utf-8"
    )
    (source / "FIRST-RUN.txt").write_text("prompt", encoding="utf-8")
    (source / "requirements-build.txt").write_text(
        "setuptools==84.2.1 --hash=sha256:" + "0" * 64 + "\n", encoding="utf-8"
    )
    (source / "requirements-runtime.txt").write_text(
        "mcp==2.3.0 --hash=sha256:" + "0" * 64 + "\n", encoding="utf-8"
    )

    result = first_run.install_uploaded_copy(
        source,
        pip_runner=lambda _command, _cwd: {"returncode": 0, "stdout": "", "stderr": ""},
        attach=False,
    )

    assert result["ok"] is True
    assert result["grok_cli"]["reason"] == GROK_INSTALL_NEEDS_CONSENT
    assert result["grok_cli"]["ran_install"] is False
    assert result["grok_cli"]["manual_install"] == GROK_MANUAL_INSTALL


def test_secret_file_helper_creates_0600_before_writing(tmp_path, monkeypatch):
    """The secret helper passes 0600 / private NTFS ACL at creation and tightens an existing file."""
    from essay_writer.workspace import durable
    from essay_writer.workspace.setup_store import write_secret_text

    target = tmp_path / "setup.secrets.json"
    if sys.platform != "win32":
        modes: list[int] = []
        real_open = os.open

        def spy_open(path, flags, mode=0o777):
            if flags & os.O_CREAT:
                modes.append(mode)
            return real_open(path, flags, mode)

        monkeypatch.setattr("essay_writer.install.setup.os.open", spy_open)

        write_secret_text(target, '{"a": "b"}\n')

        assert modes == [0o600]
        assert stat.S_IMODE(target.stat().st_mode) == 0o600
        assert target.read_text(encoding="utf-8") == '{"a": "b"}\n'

        target.chmod(0o644)
        write_secret_text(target, '{"c": "d"}\n')

        assert stat.S_IMODE(target.stat().st_mode) == 0o600
        assert target.read_text(encoding="utf-8") == '{"c": "d"}\n'
    else:
        win32_calls = 0
        real_win32_create = durable.create_secret_temp_file_win32

        def spy_win32_create(directory, prefix, suffix):
            nonlocal win32_calls
            win32_calls += 1
            return real_win32_create(directory, prefix, suffix)

        monkeypatch.setattr(durable, "create_secret_temp_file_win32", spy_win32_create)

        write_secret_text(target, '{"a": "b"}\n')

        assert win32_calls == 1
        assert target.read_text(encoding="utf-8") == '{"a": "b"}\n'

        target.chmod(0o644)
        write_secret_text(target, '{"c": "d"}\n')

        assert win32_calls == 2
        assert target.read_text(encoding="utf-8") == '{"c": "d"}\n'


def test_optional_secrets_are_created_0600(tmp_path, monkeypatch):
    """essay_setup writes setup.secrets.json at 0600 through the helper."""
    from essay_writer.install.setup import essay_setup

    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(tmp_path / "ledger"))
    monkeypatch.setattr("essay_writer.workspace.paths.CLOUD_WORKSPACE", tmp_path / "missing-cloud")
    arguments = {
        "app_path": str(tmp_path / "app"),
        "kb1_path": str(tmp_path / "KB1"),
        "consensus_api_key": "consensus-value",
        "unpaywall_email": "reader@example.com",
        "openalex_api_key": "openalex-value",
        "consensus_plan": "pro",
    }
    draft = essay_setup(step="preview", **arguments)
    assert draft["ok"] is True
    result = essay_setup(step="save", **arguments)

    assert result["wrote"] is True
    secret = tmp_path / "setup.secrets.json"
    if sys.platform != "win32":
        assert stat.S_IMODE(secret.stat().st_mode) == 0o600
    stored = json.loads(secret.read_text(encoding="utf-8"))
    assert stored["CONSENSUS_API_KEY"] == "consensus-value"
    assert stored["OPENALEX_API_KEY"] == "openalex-value"
    assert "openalex-value" not in json.dumps(result)


def test_mac_handoff_store_is_created_0600(tmp_path, monkeypatch):
    """The remembered Mac folder store is a secret file at 0600."""
    monkeypatch.delenv("ESSAY_WRITER_ROOT", raising=False)
    cloud = tmp_path / "workspace"
    cloud.mkdir()
    monkeypatch.setattr("essay_writer.workspace.paths.CLOUD_WORKSPACE", cloud)
    monkeypatch.setattr("essay_writer.workspace.paths.has_cloud_workspace", cloud.is_dir)
    monkeypatch.delenv("ESSAY_WRITER_MAC_DIR", raising=False)
    folder = tmp_path / "Documents" / "Essay Bot"

    remembered = first_run.remember_mac_handoff_dir(folder)

    assert remembered["ok"] is True
    secret = cloud / "Essay-writer" / "setup.secrets.json"
    assert secret.is_file()
    if sys.platform != "win32":
        assert stat.S_IMODE(secret.stat().st_mode) == 0o600
    assert json.loads(secret.read_text(encoding="utf-8"))["ESSAY_WRITER_MAC_DIR"] == str(
        folder.resolve()
    )


def test_no_pipe_to_shell_anywhere_in_shipped_source():
    """No shipped src file pipes a remote script into a shell, and the prompt is not an exception."""
    offenders = []
    for path in (package_root() / "src").rglob("*"):
        if not path.is_file() or "__pycache__" in path.parts:
            continue
        if path.suffix not in {".py", ".txt", ".md", ".toml", ".json"}:
            continue
        body = path.read_text(encoding="utf-8", errors="replace")
        if "| bash" in body or "| sh" in body:
            offenders.append(str(path))
    assert offenders == []


def _forbidden(message: str):
    def refused(*_args, **_kwargs):
        raise AssertionError(message)

    return refused


def _upload_zip(tmp_path: Path) -> Path:
    upload = tmp_path / "essay-writer.zip"
    with zipfile.ZipFile(upload, "w") as archive:
        archive.writestr("essay-writer-main/pyproject.toml", '[project]\nname = "essay-writer"\n')
        archive.writestr(
            "essay-writer-main/requirements-build.txt",
            "setuptools==84.2.1 --hash=sha256:" + "0" * 64 + "\n",
        )
        archive.writestr(
            "essay-writer-main/requirements-runtime.txt",
            "mcp==2.3.0 --hash=sha256:" + "0" * 64 + "\n",
        )
    return upload


def test_upload_zip_checks_a_sha256_when_present_and_reports_when_absent(tmp_path, monkeypatch):
    """A checksum is optional: verify when available, report unverified when not."""
    monkeypatch.setattr("essay_writer.install.first_run_host.expose_writer_on_path", lambda: None)
    upload = _upload_zip(tmp_path)
    digest = hashlib.sha256(upload.read_bytes()).hexdigest()
    calls: list[list[str]] = []

    unverified = first_run.install_uploaded_copy(
        upload,
        dest=tmp_path / "dest-none",
        pip_runner=lambda command, _cwd: calls.append(command) or {"returncode": 0},
        attach=False,
        allow_grok_install=False,
    )
    assert unverified["ok"] is True, unverified
    assert unverified["upload_verified"] is False
    assert unverified["upload_checksum"] is None
    assert unverified["upload_sha256"] == digest
    assert "not checksum-verified" in unverified["upload_note"]
    assert len(calls) == 2

    mismatch = first_run.install_uploaded_copy(
        upload,
        dest=tmp_path / "dest-wrong",
        pip_runner=lambda command, _cwd: calls.append(command) or {"returncode": 0},
        attach=False,
        upload_sha256="0" * 64,
    )
    assert mismatch["ok"] is False
    assert mismatch["expected_sha256"] == "0" * 64
    assert mismatch["actual_sha256"] == digest
    assert not (tmp_path / "dest-wrong").exists()

    verified = first_run.install_uploaded_copy(
        upload,
        dest=tmp_path / "dest-pin",
        pip_runner=lambda command, _cwd: calls.append(command) or {"returncode": 0},
        attach=False,
        upload_sha256=digest,
        allow_grok_install=False,
    )
    assert verified["ok"] is True
    assert verified["upload_verified"] is True
    assert verified["upload_checksum"] == "--upload-sha256"
    assert verified["unpacked"] is True


def test_upload_zip_rejects_a_broken_sidecar(tmp_path, monkeypatch):
    """A checksum file that is present but unusable is loud, not skipped."""
    monkeypatch.setattr("essay_writer.install.first_run_host.expose_writer_on_path", lambda: None)
    upload = _upload_zip(tmp_path)
    sidecar = upload.with_name(upload.name + ".sha256")
    sidecar.write_text("not-a-checksum\n", encoding="utf-8")
    broken = first_run.install_uploaded_copy(
        upload,
        dest=tmp_path / "dest-broken",
        pip_runner=lambda command, _cwd: {"returncode": 0},
        attach=False,
        allow_grok_install=False,
    )
    assert broken["ok"] is False
    assert "not a usable SHA-256 file" in broken["reason"]
    assert not (tmp_path / "dest-broken").exists()

    sidecar.write_text("0" * 64 + "\n", encoding="utf-8")
    wrong = first_run.install_uploaded_copy(
        upload,
        dest=tmp_path / "dest-wrong",
        pip_runner=lambda command, _cwd: {"returncode": 0},
        attach=False,
        allow_grok_install=False,
    )
    assert wrong["ok"] is False
    assert wrong["expected_sha256"] == "0" * 64
    assert not (tmp_path / "dest-wrong").exists()


def test_upload_zip_sibling_checksum_verifies_without_a_flag(tmp_path, monkeypatch):
    monkeypatch.setattr("essay_writer.install.first_run_host.expose_writer_on_path", lambda: None)
    upload = _upload_zip(tmp_path)
    digest = hashlib.sha256(upload.read_bytes()).hexdigest()
    upload.with_name(upload.name + ".sha256").write_text(
        f"{digest}  {upload.name}\n", encoding="utf-8"
    )
    verified = first_run.install_uploaded_copy(
        upload,
        dest=tmp_path / "dest",
        pip_runner=lambda command, _cwd: {"returncode": 0},
        attach=False,
        allow_grok_install=False,
    )
    assert verified["ok"] is True, verified
    assert verified["upload_verified"] is True
    assert verified["upload_checksum"] == upload.name + ".sha256"


def test_upload_zip_reports_a_checksum_file_that_omits_the_zip(tmp_path, monkeypatch):
    """A SHA256SUMS beside the zip that does not list it is reported, not ignored."""
    monkeypatch.setattr("essay_writer.install.first_run_host.expose_writer_on_path", lambda: None)
    upload = _upload_zip(tmp_path)
    (tmp_path / "SHA256SUMS").write_text(f"{'0' * 64}  another.zip\n", encoding="utf-8")
    result = first_run.install_uploaded_copy(
        upload,
        dest=tmp_path / "dest",
        pip_runner=lambda command, _cwd: {"returncode": 0},
        attach=False,
        allow_grok_install=False,
    )
    assert result["ok"] is True, result
    assert result["upload_verified"] is False
    assert result["upload_checksum"] == first_run_install.UPLOAD_CHECKSUM_OMITTED
    assert "does not list this zip" in result["upload_note"]


def test_the_checksum_omit_notice_is_one_constant_used_at_every_site(tmp_path, monkeypatch):
    """AC2. One module-level constant names the case and drives the note."""
    omitted = first_run_install.UPLOAD_CHECKSUM_OMITTED
    assert isinstance(omitted, str) and omitted

    # The message is written once in the module: the constant assignment. Every
    # other site compares against or returns the name, never the text.
    source = Path(first_run_install.__file__).read_text(encoding="utf-8")
    assert source.count(f'"{omitted}"') == 1, "the message is written more than once"
    assert f'UPLOAD_CHECKSUM_OMITTED = "{omitted}"' in source

    # Change the constant and both behaviour sites follow it: the reported
    # checksum source and the note that explains it stay in step.
    sentinel = "checksum-source-sentinel"
    monkeypatch.setattr(first_run_install, "UPLOAD_CHECKSUM_OMITTED", sentinel)
    monkeypatch.setattr("essay_writer.install.first_run_host.expose_writer_on_path", lambda: None)
    upload = _upload_zip(tmp_path)
    (tmp_path / "SHA256SUMS").write_text(f"{'0' * 64}  another.zip\n", encoding="utf-8")
    result = first_run.install_uploaded_copy(
        upload,
        dest=tmp_path / "dest",
        pip_runner=lambda command, _cwd: {"returncode": 0},
        attach=False,
        allow_grok_install=False,
    )
    assert result["upload_verified"] is False
    assert result["upload_checksum"] == sentinel
    assert "does not list this zip" in result["upload_note"]


def test_python_bootstrap_refuses_a_missing_requirements_file(tmp_path, capsys):
    """The bootstrap has no unpinned fallback: a missing requirements file stops the install."""
    from essay_writer.install import python_bootstrap as boot

    commands: list[list[str]] = []
    code = boot.bootstrap(
        ["--install-python"],
        tmp_path,
        exec_fn=lambda *_a: 0,
        run=lambda cmd, *_a: (
            commands.append(list(cmd)) or {"returncode": 0, "stdout": "", "stderr": ""}
        ),
        uv="/fake/uv",
        current=(3, 11, 13),
        probe=lambda _exe: (3, 15, 2),
    )
    report = json.loads(capsys.readouterr().out)
    assert code == 5
    assert report["ok"] is False
    assert report["reason"] == "build_requirements_failed"
    assert commands == []
    assert boot._SPEC.build_requirements == (boot.BUILD_REQUIREMENTS_FILE,)
    assert boot._SPEC.requirements == (boot.REQUIREMENTS_FILE,)


def test_grok_installer_public_names_and_no_old_aliases():
    """Public names use Grok Build; old Cursor installer names and flags are gone."""
    for module in (first_run, first_run_install):
        names = dir(module)
        assert not any(name.startswith(("CURSOR_AGENT_", "CURSOR_INSTALL_")) for name in names), (
            module.__name__
        )
    assert hasattr(first_run, "grok_install_consent")
    assert hasattr(first_run, "ensure_grok")
    assert not hasattr(first_run, "cursor_install_consent")
    assert not hasattr(first_run, "ensure_cursor_agent")
    assert first_run_request(["--install-grok"]) is True
    assert first_run_request(["--no-install-grok"]) is True
    assert first_run_request(["--grok-sha256", "a" * 64]) is True
    assert first_run_request(["--install-cursor"]) is False
    assert first_run_request(["--no-install-cursor"]) is False
    assert first_run_request(["--cursor-sha256", "a" * 64]) is False
    with pytest.raises(ValueError):
        first_run._parse(["--install-cursor"])
    with pytest.raises(ValueError):
        first_run._parse(["--no-install-cursor"])
    with pytest.raises(ValueError):
        first_run._parse(["--cursor-sha256", "a" * 64])


def test_install_uploaded_copy_uses_isolated_staged_zip_and_rejects_bad_hash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cloud = tmp_path / "workspace"
    cloud.mkdir()
    monkeypatch.setattr("essay_writer.workspace.paths.CLOUD_WORKSPACE", cloud)
    monkeypatch.setattr("essay_writer.workspace.paths.has_cloud_workspace", cloud.is_dir)
    upload = tmp_path / "copy.zip"
    with zipfile.ZipFile(upload, "w") as zf:
        zf.writestr(
            "essay-writer-main/pyproject.toml",
            '[project]\nname = "essay-writer"\nversion = "1.0.0"\n',
        )
        zf.writestr("essay-writer-main/requirements-build.txt", "setuptools==84.2.1\n")
        zf.writestr("essay-writer-main/requirements-runtime.txt", "mcp==2.3.0\n")
        zf.writestr("essay-writer-main/src/essay_writer/__init__.py", "")

    real_archive_root = first_run_install._archive_project_root
    seen_sources: list[Path] = []

    def spy_archive_root(src: Path, dest: Path) -> Path | None:
        seen_sources.append(Path(src))
        # Mutate the original source path mid-flight; extraction must use the staged copy.
        upload.write_bytes(b"corrupted-after-hash")
        return real_archive_root(src, dest)

    monkeypatch.setattr(first_run_install, "_archive_project_root", spy_archive_root)
    digest = hashlib.sha256(upload.read_bytes()).hexdigest()
    calls: list[tuple[list[str], Path]] = []
    res = first_run_install.install_uploaded_copy(
        upload,
        pip_runner=lambda cmd, cwd: (
            calls.append((cmd, Path(cwd))),
            {"returncode": 0, "stdout": "", "stderr": ""},
        )[1],
        attach=False,
        upload_sha256=digest,
        path_exposer=lambda: "essay-writer",
        allow_grok_install=False,
    )
    assert res["ok"] is True, res
    assert seen_sources and seen_sources[0] != upload
    assert seen_sources[0].name == "upload.zip"


def test_deliverable_quarantine_scope_rejects_outside_and_symlinks(
    workspace: Path, tmp_path: Path
) -> None:
    outside = tmp_path / "elsewhere" / "MOD1004AA" / "versions" / "1" / "output" / "MOD1004AA.docx"
    outside.parent.mkdir(parents=True)
    outside.write_bytes(b"doc")
    assert first_run_mac.essay_id_from_deliverable_path(outside) is None

    valid = (
        workspace / "Essay-writer" / "MOD1004AA" / "versions" / "1" / "output" / "MOD1004AA.docx"
    )
    valid.parent.mkdir(parents=True)
    valid.write_bytes(b"doc")
    assert first_run_mac.essay_id_from_deliverable_path(valid) == "MOD1004AA-1"

    link = workspace / "Essay-writer" / "MOD1004AA" / "versions" / "1" / "output" / "link.docx"
    link.symlink_to(valid)
    assert first_run_mac.essay_id_from_deliverable_path(link) is None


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


def test_sequence_mac_candidates_filters_unsafe_paths(workspace: Path, tmp_path: Path) -> None:
    seq = open_sequence()
    seq_dir = workspace / "Essay-writer" / ESSAY / "versions" / "1"
    (seq_dir / "tracking").mkdir(parents=True, exist_ok=True)
    (seq_dir / "tracking" / "mac-deliverables.json").write_text(
        json.dumps(
            {
                "paths": [
                    f"{tmp_path}/a/../escape.docx",
                    str(repo_root() / "src" / "evil.docx"),
                    str(workspace / "Essay-writer" / ESSAY / "state.json"),
                ]
            }
        ),
        encoding="utf-8",
    )
    candidates = first_run_mac.sequence_mac_candidates(seq)
    assert candidates == []


def test_write_secret_text_atomic_failure_preserves_existing_and_no_double_close(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.install import setup

    target = tmp_path / "setup.secrets.json"
    original = '{"CONSENSUS_API_KEY": "kept-original"}\n'
    target.write_text(original, encoding="utf-8")
    target.chmod(0o600)

    closed_fds: list[int] = []
    real_close = os.close

    def spy_close(fd: int) -> None:
        closed_fds.append(fd)
        real_close(fd)

    def fail_fsync(_fd: int) -> None:
        raise OSError("simulated fsync failure")

    monkeypatch.setattr(setup.os, "close", spy_close)
    monkeypatch.setattr(setup.os, "fsync", fail_fsync)

    with pytest.raises(OSError, match="simulated fsync failure"):
        setup.write_secret_text(target, '{"CONSENSUS_API_KEY": "new-value"}\n')

    # Existing secret bytes stay intact (no O_TRUNC wipe).
    assert target.read_text(encoding="utf-8") == original
    # No leftover temp files in directory.
    assert [p.name for p in tmp_path.iterdir()] == ["setup.secrets.json"]
    # No FD double-close: once fd is handed to fdopen, setup.py must not call os.close(fd) again.
    assert closed_fds == []


@pytest.mark.parametrize(
    "bad_key",
    [
        "key with space",
        "key\twith-tab",
        "key\nX-Evil: 1",
        "key\r\nX-Evil: 1",
        "key\x00null",
        "key\x7fdel",
        "key-non-ascii-é",
    ],
)
def test_setup_rejects_invalid_api_keys_without_echo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad_key: str
) -> None:
    from essay_writer.install.setup import essay_setup

    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(tmp_path / "ledger"))
    monkeypatch.setattr("essay_writer.workspace.paths.CLOUD_WORKSPACE", tmp_path / "no-cloud")
    for field in ("consensus_api_key", "openalex_api_key"):
        reply = essay_setup(
            step="preview",
            app_path=str(tmp_path / "app"),
            kb1_path=str(tmp_path / "KB1"),
            **{field: bad_key},
        )
        assert reply["ok"] is False
        assert reply["refused"] == "setup"
        assert reply["wrote"] is False
        assert bad_key not in json.dumps(reply)
        assert "X-Evil" not in json.dumps(reply)


def test_setup_chmods_new_dot_essay_writer_0700_and_handles_mirror_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.install import setup

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.delenv("ESSAY_WRITER_ROOT", raising=False)
    monkeypatch.setattr("essay_writer.workspace.paths.CLOUD_WORKSPACE", tmp_path / "no-cloud")

    app_parent = tmp_path / "EssayWriter"
    args = {
        "app_path": str(app_parent / "app"),
        "kb1_path": str(app_parent / "KB1"),
        "consensus_api_key": "valid-con-key",
        "unpaywall_email": "reader@example.com",
        "openalex_api_key": "valid-oa-key",
        "consensus_plan": "free",
    }
    preview = setup.essay_setup(step="preview", **args)
    assert preview["ok"] is True
    saved = setup.essay_setup(step="save", **args)
    assert saved["ok"] is True
    dot_dir = home / ".essay-writer"
    if sys.platform != "win32":
        assert stat.S_IMODE(dot_dir.stat().st_mode) == 0o700

    # Mirror write failure returns a clean refusal instead of raising OSError.
    app_parent2 = tmp_path / "EssayWriter2"
    args2 = {
        **args,
        "app_path": str(app_parent2 / "app"),
        "kb1_path": str(app_parent2 / "KB1"),
    }
    preview2 = setup.essay_setup(step="preview", **args2)
    assert preview2["ok"] is True
    beside_secret = app_parent2 / "setup.secrets.json"
    real_write = setup.write_secret_text

    def fail_mirror(path: Path, text: str) -> None:
        if path.resolve() == beside_secret.resolve():
            raise OSError("mirror write failed")
        real_write(path, text)

    monkeypatch.setattr(setup, "write_secret_text", fail_mirror)
    refused = setup.essay_setup(step="save", **args2)
    assert refused["ok"] is False
    assert refused["refused"] == "setup"
    assert refused["wrote"] is False


def test_quarantine_darwin_ctypes_xattr_copy_clear_and_fail_closed(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import ctypes
    import sys

    assert quarantine.XATTR_NOFOLLOW == 0x0001

    # 1. Verify darwin ctypes path with fake libSystem when os.*xattr are absent.
    store: dict[tuple[bytes, bytes], bytes] = {}
    seen_options: list[tuple[str, int]] = []

    class _FakeLib:
        def getxattr(
            self, path: bytes, name: bytes, buf: Any, size: int, position: int, options: int
        ) -> int:
            assert position == 0
            seen_options.append(("get", options))
            val = store.get((path, name))
            if val is None:
                ctypes.set_errno(93)  # ENOATTR
                return -1
            if buf is None or size == 0:
                return len(val)
            buf.raw = val.ljust(size, b"\x00")
            return len(val)

        def setxattr(
            self, path: bytes, name: bytes, val: bytes, size: int, position: int, options: int
        ) -> int:
            assert position == 0
            seen_options.append(("set", options))
            store[(path, name)] = bytes(val[:size])
            return 0

        def removexattr(self, path: bytes, name: bytes, options: int) -> int:
            seen_options.append(("remove", options))
            if (path, name) not in store:
                ctypes.set_errno(93)
                return -1
            del store[(path, name)]
            return 0

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.delattr(os, "getxattr", raising=False)
    monkeypatch.delattr(os, "setxattr", raising=False)
    monkeypatch.delattr(os, "removexattr", raising=False)
    monkeypatch.setattr(quarantine, "_darwin_libsystem", lambda: _FakeLib())

    # App-generated .zip preserves quarantine via copy_deliverable_to_mac.
    out = workspace / "Essay-writer" / "MOD1011AA" / "versions" / "1" / "output"
    out.mkdir(parents=True)
    gen_zip = out / "papers.zip"
    gen_zip.write_bytes(b"PK\x05\x06" + b"\x00" * 18)
    mac = tmp_path / "mac"
    mac.mkdir()
    store[(os.fsencode(gen_zip), b"com.apple.quarantine")] = b"0083;00000000;Safari"

    zip_reply = first_run_mac.copy_deliverable_to_mac(gen_zip, mac_dir=mac)
    assert zip_reply["ok"] is True
    assert zip_reply["copied"] is True
    copied_zip = mac / "papers.zip"
    assert store.get((os.fsencode(copied_zip), b"com.apple.quarantine")) == b"0083;00000000;Safari"
    assert seen_options
    assert all(opt == quarantine.XATTR_NOFOLLOW for _op, opt in seen_options)

    # clear_mac_quarantine clears via ctypes removexattr with XATTR_NOFOLLOW.
    cleared = quarantine.clear_mac_quarantine(copied_zip)
    assert cleared["ok"] is True
    assert "com.apple.quarantine" in cleared["cleared"]
    assert (os.fsencode(copied_zip), b"com.apple.quarantine") not in store

    # 2. Fail-closed: if source has quarantine mark and setxattr fails, target is unlinked.
    class _FailingSetLib(_FakeLib):
        def setxattr(
            self, path: bytes, name: bytes, val: bytes, size: int, position: int, options: int
        ) -> int:
            ctypes.set_errno(13)  # EACCES
            return -1

    monkeypatch.setattr(quarantine, "_darwin_libsystem", lambda: _FailingSetLib())
    bad_src = tmp_path / "Downloads" / "tainted.docx"
    bad_src.parent.mkdir(exist_ok=True)
    bad_src.write_bytes(b"tainted")
    store[(os.fsencode(bad_src), b"com.apple.quarantine")] = b"0083;00000000;Mail"

    failed_copy = first_run_mac.copy_deliverable_to_mac(bad_src, mac_dir=mac)
    assert failed_copy["ok"] is False
    assert failed_copy["copied"] is False
    assert not (mac / "tainted.docx").exists()

    # 3. Real macOS libSystem round-trip when running on darwin.
    monkeypatch.undo()
    if sys.platform == "darwin":
        real_src = tmp_path / "real-src.docx"
        real_dst = tmp_path / "real-dst.docx"
        real_src.write_bytes(b"real-src")
        real_dst.write_bytes(b"real-dst")
        quarantine._setxattr(real_src, "com.apple.quarantine", b"0081;00000000;Safari")
        quarantine.copy_mac_quarantine(real_src, real_dst)
        assert quarantine._getxattr(real_dst, "com.apple.quarantine") == b"0081;00000000;Safari"
        res = quarantine.clear_mac_quarantine(real_dst)
        assert "com.apple.quarantine" in res["cleared"]
        with pytest.raises(OSError):
            quarantine._getxattr(real_dst, "com.apple.quarantine")


def test_refuse_internal_volume_checks_both_unresolved_and_resolved_symlink(
    tmp_path: Path,
) -> None:
    from essay_writer.workspace import paths as essay_paths

    real_drive = tmp_path / "ResearchDrive" / "sub"
    real_drive.mkdir(parents=True)
    alias = tmp_path / "friendly-alias"
    alias.symlink_to(real_drive)

    assert essay_paths.refuse_internal_volume(real_drive) is True
    assert essay_paths.refuse_internal_volume(alias) is True
    assert essay_paths.refuse_internal_volume(alias / "nested") is True
    assert essay_paths.refuse_internal_volume(tmp_path / "plain") is False


def test_remember_mac_handoff_dir_rejects_traversal_repo_symlinks_roam_and_roots(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("essay_writer.install.host_env.on_mac", lambda: True)
    real_target = tmp_path / "real-target"
    real_target.mkdir()
    leaf_link = tmp_path / "leaf-link"
    leaf_link.symlink_to(real_target)
    anc_link = tmp_path / "anc-link"
    anc_link.symlink_to(real_target)

    repo_target = repo_root() / "src" / "nonexistent_handoff_dir"
    assert not repo_target.exists()

    bad_paths: list[Path | str] = [
        f"{tmp_path}/bad\x00dir",
        f"{tmp_path}/a/../escape",
        leaf_link,
        anc_link / "child-never-created",
        repo_target,
        Path.home(),
        Path.home() / "Documents",
        Path("/etc/essay-bot-never"),
        workspace,
        workspace / "uploads",
    ]
    for candidate in bad_paths:
        res = first_run_mac.remember_mac_handoff_dir(candidate)
        assert res["ok"] is False, candidate

    assert not repo_target.exists()
    assert not (real_target / "child-never-created").exists()
    assert not (tmp_path / "escape").exists()


def test_copy_deliverable_to_mac_rejects_unsafe_dir_before_mkdir_and_bounds_read(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = tmp_path / "essay.docx"
    src.write_bytes(b"0123456789abcdef0123456789abcdef")

    real_target = tmp_path / "real-dir"
    real_target.mkdir()
    anc_link = tmp_path / "anc-dir-link"
    anc_link.symlink_to(real_target)
    repo_target = repo_root() / "src" / "never_created_copy_dir"

    for bad_dir in (
        Path(f"{tmp_path}/bad\x00dir"),
        Path(f"{tmp_path}/a/../escape-copy"),
        anc_link / "nested",
        repo_target,
        Path.home(),
        Path.home() / "Documents",
        Path("/etc/essay-bot-never"),
        workspace,
        workspace / "Essay-writer",
    ):
        res = first_run_mac.copy_deliverable_to_mac(src, mac_dir=bad_dir)
        assert res["ok"] is False, bad_dir
        assert res["copied"] is False, bad_dir

    assert not repo_target.exists()
    assert not (real_target / "nested").exists()
    assert not (tmp_path / "escape-copy").exists()

    # Bounded O_NOFOLLOW read enforces MAX_DELIVERABLE_BYTES and passes O_NOFOLLOW.
    mac_ok = tmp_path / "valid-mac"
    mac_ok.mkdir()
    seen_flags: list[int] = []
    real_open = os.open

    def spy_open(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
        if Path(path) == src:
            seen_flags.append(flags)
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(first_run_mac.os, "open", spy_open)
    ok_res = first_run_mac.copy_deliverable_to_mac(src, mac_dir=mac_ok)
    assert ok_res["ok"] is True
    assert ok_res["copied"] is True
    assert seen_flags
    if hasattr(os, "O_NOFOLLOW"):
        assert seen_flags[0] & os.O_NOFOLLOW

    monkeypatch.setattr(first_run_mac, "MAX_DELIVERABLE_BYTES", 16)
    too_big = first_run_mac.copy_deliverable_to_mac(src, mac_dir=mac_ok)
    assert too_big["ok"] is False
    assert too_big["copied"] is False


def test_first_run_host_rejects_symlinked_grok_dir_encodes_toml_and_blocks_bad_argv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import tomllib

    from essay_writer.install import first_run_host

    # 1. Symlinked project .grok dir is rejected without writing through it.
    outside = tmp_path / "outside-grok"
    outside.mkdir()
    project = tmp_path / "project"
    project.mkdir()
    (project / ".grok").symlink_to(outside)

    res_proj = first_run_host.attach_build_mcp(
        project,
        reviewer=True,
        include_user=False,
        enable=lambda ident: {"identifier": ident, "enabled": True},
    )
    assert res_proj["ok"] is False
    assert list(outside.iterdir()) == []

    # 2. Symlinked user GROK_HOME is rejected without writing through it.
    project2 = tmp_path / "project2"
    project2.mkdir()
    outside_user = tmp_path / "outside-user-grok"
    outside_user.mkdir()
    sym_user = tmp_path / "sym-user-grok"
    sym_user.symlink_to(outside_user)
    monkeypatch.setenv("GROK_HOME", str(sym_user))

    res_user = first_run_host.attach_build_mcp(
        project2,
        reviewer=True,
        include_user=True,
        enable=lambda ident: {"identifier": ident, "enabled": True},
    )
    assert res_user["ok"] is False
    assert list(outside_user.iterdir()) == []
    assert not (project2 / ".grok" / "config.toml").exists()

    # 3. _toml_string encodes special chars via json.dumps so TOML stays valid.
    sample = 'a\\b"c\td\ne\rf'
    encoded = first_run_host._toml_string(sample)
    assert tomllib.loads(f"v = {encoded}\n")["v"] == sample

    # 4. Launch argv rejects \r, \n, and \x00 in command or args.
    for bad in ("/bin/python\n[evil]", "/bin/python\r", "/bin/python\x00"):
        with pytest.raises(ValueError):
            first_run_host.render_server_table("essay-writer", {"command": bad, "args": []})
        with pytest.raises(ValueError):
            first_run_host.render_server_table(
                "essay-writer", {"command": "essay-writer", "args": [bad]}
            )
        with pytest.raises(ValueError):
            first_run_host._launch_entry("essay-writer", {"command": bad, "args": []})


def test_first_run_host_rejects_symlinked_cursor_desktop_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.install import first_run_host

    monkeypatch.delenv("GROK_HOME", raising=False)

    # 1. Symlinked ~/.cursor dir is rejected before writing project config.
    outside_dir = tmp_path / "outside-cursor"
    outside_dir.mkdir()
    home1 = tmp_path / "home1"
    home1.mkdir()
    (home1 / ".cursor").symlink_to(outside_dir)
    monkeypatch.setattr(Path, "home", lambda: home1)

    project1 = tmp_path / "project1"
    project1.mkdir()
    res_dir = first_run_host.attach_build_mcp(
        project1,
        reviewer=True,
        include_user=True,
        enable=lambda ident: {"identifier": ident, "enabled": True},
    )
    assert res_dir["ok"] is False
    assert list(outside_dir.iterdir()) == []
    assert not (project1 / ".grok" / "config.toml").exists()

    # 2. Symlinked ~/.cursor/mcp.json file is rejected before writing project config.
    outside_file = tmp_path / "outside-mcp.json"
    outside_file.write_text('{"mcpServers": {}}\n', encoding="utf-8")
    home2 = tmp_path / "home2"
    cursor2 = home2 / ".cursor"
    cursor2.mkdir(parents=True)
    (cursor2 / "mcp.json").symlink_to(outside_file)
    monkeypatch.setattr(Path, "home", lambda: home2)

    project2 = tmp_path / "project2"
    project2.mkdir()
    res_file = first_run_host.attach_build_mcp(
        project2,
        reviewer=True,
        include_user=True,
        enable=lambda ident: {"identifier": ident, "enabled": True},
    )
    assert res_file["ok"] is False
    assert outside_file.read_text(encoding="utf-8") == '{"mcpServers": {}}\n'
    assert not (project2 / ".grok" / "config.toml").exists()


def test_upload_zip_safe_extract_enforces_member_and_byte_caps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    many_zip = tmp_path / "many.zip"
    with zipfile.ZipFile(many_zip, "w") as zf:
        for i in range(6):
            zf.writestr(f"pkg/file-{i}.txt", "ok")

    monkeypatch.setattr(first_run_install, "MAX_UPLOAD_MEMBERS", 5)
    dest_many = tmp_path / "dest-many"
    dest_many.mkdir()
    with pytest.raises(ValueError, match="too many"):
        with zipfile.ZipFile(many_zip) as zf:
            first_run_install._safe_extract(zf, dest_many)
    assert list(dest_many.iterdir()) == []

    big_zip = tmp_path / "big.zip"
    with zipfile.ZipFile(big_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("pkg/a.txt", "x" * 20)
        zf.writestr("pkg/b.txt", "y" * 20)

    monkeypatch.setattr(first_run_install, "MAX_UPLOAD_MEMBERS", 100)
    monkeypatch.setattr(first_run_install, "MAX_UPLOAD_BYTES", 32)
    dest_big = tmp_path / "dest-big"
    dest_big.mkdir()
    with pytest.raises(ValueError, match="size"):
        with zipfile.ZipFile(big_zip) as zf:
            first_run_install._safe_extract(zf, dest_big)


@pytest.mark.parametrize(
    ("label", "orig_name", "spoofed_unicode", "raw_name", "sep"),
    [
        ("up7075_pyproject", "pkg/benign.txt", "pkg/pyproject.toml", None, "/"),
        ("up7075_zip_slip", "pkg/benign.txt", "../evil.txt", None, "/"),
        ("raw_backslash", None, None, "pkg\\extra.txt", "\\"),
        ("raw_nul", None, None, "pkg/extra.txt\x00.py", "/"),
    ],
)
def test_upload_zip_refuses_mismatched_orig_filename_in_all_readers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    label: str,
    orig_name: str | None,
    spoofed_unicode: str | None,
    raw_name: str | None,
    sep: str,
) -> None:
    import os
    import struct
    import zlib

    archive_path = tmp_path / f"{label}.zip"
    with zipfile.ZipFile(archive_path, "w") as zf:
        zf.writestr("pkg/ok.txt", "ok")
        if spoofed_unicode is not None and orig_name is not None:
            bad = zipfile.ZipInfo(orig_name)
            u_bytes = spoofed_unicode.encode("utf-8")
            crc = zlib.crc32(orig_name.encode("utf-8")) & 0xFFFFFFFF
            bad.extra = struct.pack("<HHBL", 0x7075, 5 + len(u_bytes), 1, crc) + u_bytes
        else:
            bad = zipfile.ZipInfo("placeholder")
            bad.filename = str(raw_name)
        zf.writestr(bad, "x")

    monkeypatch.setattr(os, "sep", sep)
    with zipfile.ZipFile(archive_path, "r") as zf:
        entry = zf.infolist()[-1]
        assert entry.orig_filename != entry.filename

    dest = tmp_path / f"dest-{label}"
    dest.mkdir()
    with pytest.raises(ValueError, match="mismatched entry name"):
        with zipfile.ZipFile(archive_path, "r") as zf:
            first_run_install._safe_extract(zf, dest)
    assert list(dest.iterdir()) == []

    with pytest.raises(ValueError, match="mismatched entry name"):
        first_run_install._archive_project_root(archive_path, dest)

    with pytest.raises(ValueError, match="mismatched entry name"):
        first_run_install._zip_has_requirement(archive_path, "requirements-runtime.txt")


def _patch_zip_cd_compress_size(raw: bytes, *, target_name: bytes, new_size: int) -> bytes:
    import struct

    buf = bytearray(raw)
    pos = 0
    patched = False
    while True:
        idx = buf.find(b"PK\x01\x02", pos)
        if idx == -1:
            break
        name_len = struct.unpack_from("<H", buf, idx + 28)[0]
        extra_len = struct.unpack_from("<H", buf, idx + 30)[0]
        comment_len = struct.unpack_from("<H", buf, idx + 32)[0]
        name = bytes(buf[idx + 46 : idx + 46 + name_len])
        if name == target_name:
            struct.pack_into("<I", buf, idx + 20, new_size)
            patched = True
        pos = idx + 46 + name_len + extra_len + comment_len
    assert patched, f"Central directory entry {target_name!r} not found"
    return bytes(buf)


def test_upload_zip_rejects_symlink_and_junction_paths_across_all_entry_points(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """All first_run_install ZIP entry points reject leaf symlinks, symlink ancestors, and junctions."""
    real_dir = tmp_path / "real-uploads"
    real_dir.mkdir()
    real_zip = _upload_zip(real_dir)

    leaf_link = tmp_path / "link-upload.zip"
    leaf_link.symlink_to(real_zip)

    anc_link = tmp_path / "anc-link"
    anc_link.symlink_to(real_dir, target_is_directory=True)
    via_anc = anc_link / real_zip.name

    dest = tmp_path / "dest-sym"

    for bad_path in (leaf_link, via_anc):
        with pytest.raises(ValueError, match=r"symlink|link"):
            first_run_install._archive_project_root(bad_path, dest)
        with pytest.raises(ValueError, match=r"symlink|link"):
            first_run_install._zip_has_requirement(bad_path, "requirements-runtime.txt")
        with pytest.raises(ValueError, match=r"symlink|link"):
            first_run_install._copy_and_sha256(bad_path, tmp_path / "staged.zip")
        res = first_run_install.install_uploaded_copy(
            bad_path,
            dest=dest,
            pip_runner=lambda _cmd, _cwd: {"returncode": 0},
            attach=False,
            path_exposer=lambda: None,
            allow_grok_install=False,
        )
        assert res["ok"] is False, bad_path
        assert not dest.exists()

    # Mocked Windows directory junction on archive parent directory is also rejected.
    jdir = tmp_path / "junction-dir"
    jdir.mkdir()
    jzip = _upload_zip(jdir)
    real_is_junction = getattr(Path, "is_junction", None)
    jdir_norm = os.path.normcase(os.path.normpath(str(jdir)))

    def _fake_is_junction(self: Path) -> bool:
        if os.path.normcase(os.path.normpath(str(self))) == jdir_norm:
            return True
        return bool(real_is_junction(self)) if callable(real_is_junction) else False

    monkeypatch.setattr(Path, "is_junction", _fake_is_junction, raising=False)
    with pytest.raises(ValueError, match=r"symlink|link"):
        first_run_install._archive_project_root(jzip, dest)
    with pytest.raises(ValueError, match=r"symlink|link"):
        first_run_install._zip_has_requirement(jzip, "requirements-runtime.txt")
    res_j = first_run_install.install_uploaded_copy(
        jzip,
        dest=dest,
        pip_runner=lambda _cmd, _cwd: {"returncode": 0},
        attach=False,
        path_exposer=lambda: None,
        allow_grok_install=False,
    )
    assert res_j["ok"] is False
    assert not dest.exists()


def test_upload_zip_rejects_compression_ratio_bombs_across_all_entry_points(
    tmp_path: Path,
) -> None:
    """Single-member, split-member, and spoofed-header ZIP bombs are refused by every reader."""
    # 1. Single-member high-compression ratio bomb (> 1 MiB uncompressed, > 100x ratio)
    bomb = tmp_path / "ratio-bomb.zip"
    with zipfile.ZipFile(bomb, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("essay-writer-main/pyproject.toml", '[project]\nname = "essay-writer"\n')
        zf.writestr(
            "essay-writer-main/requirements-build.txt",
            "setuptools==84.2.1 --hash=sha256:" + "0" * 64 + "\n",
        )
        zf.writestr(
            "essay-writer-main/requirements-runtime.txt",
            "mcp==2.3.0 --hash=sha256:" + "0" * 64 + "\n",
        )
        zf.writestr("essay-writer-main/bomb.txt", b"A" * (2 * 1024 * 1024))

    # 2. Split-member bomb (10 x 400 KiB = 4 MiB total, each member < 1 MiB)
    split_bomb = tmp_path / "split-bomb.zip"
    with zipfile.ZipFile(split_bomb, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("essay-writer-main/pyproject.toml", '[project]\nname = "essay-writer"\n')
        zf.writestr(
            "essay-writer-main/requirements-build.txt",
            "setuptools==84.2.1 --hash=sha256:" + "0" * 64 + "\n",
        )
        zf.writestr(
            "essay-writer-main/requirements-runtime.txt",
            "mcp==2.3.0 --hash=sha256:" + "0" * 64 + "\n",
        )
        for idx in range(10):
            zf.writestr(f"essay-writer-main/part-{idx}.txt", b"A" * 400_000)

    # 3. Spoofed central-directory compress_size exceeding archive byte length
    base = _upload_zip(tmp_path)
    spoof_over = tmp_path / "spoof-over.zip"
    spoof_over.write_bytes(
        _patch_zip_cd_compress_size(
            base.read_bytes(),
            target_name=b"essay-writer-main/pyproject.toml",
            new_size=base.stat().st_size + 10_000,
        )
    )

    for candidate in (bomb, split_bomb, spoof_over):
        dest = tmp_path / f"dest-{candidate.stem}"
        with pytest.raises(ValueError, match=r"compress"):
            first_run_install._zip_has_requirement(candidate, "requirements-runtime.txt")
        with pytest.raises(ValueError, match=r"compress"):
            first_run_install._archive_project_root(candidate, dest)
        with zipfile.ZipFile(candidate, "r") as zf, pytest.raises(ValueError, match=r"compress"):
            first_run_install._safe_extract(zf, dest)
        res = first_run_install.install_uploaded_copy(
            candidate,
            dest=dest,
            pip_runner=lambda _cmd, _cwd: {"returncode": 0},
            attach=False,
            path_exposer=lambda: None,
            allow_grok_install=False,
        )
        assert res["ok"] is False, candidate.name
        assert not dest.exists()


@pytest.mark.skipif(os.name == "nt" or sys.platform == "win32", reason="POSIX mode bits")
def test_safe_beside_mirror_dir_rejects_world_writable_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.workspace import setup_store

    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    candidate = tmp_path / "app-parent"
    candidate.mkdir()
    os.chmod(candidate, 0o777)  # noqa: S103
    try:
        assert setup_store.safe_beside_mirror_dir(candidate) is False
    finally:
        os.chmod(candidate, 0o700)


def test_is_world_writable_dir_returns_false_on_nt_with_linux_sys_platform(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.workspace.system_paths import is_world_writable_dir

    candidate = tmp_path / "nt-dir"
    candidate.mkdir()
    was_nt = os.name == "nt"
    if not was_nt:
        os.chmod(candidate, 0o777)  # noqa: S103
    try:
        monkeypatch.setattr(os, "name", "nt")
        monkeypatch.setattr(sys, "platform", "linux")
        assert is_world_writable_dir(candidate) is False
    finally:
        if not was_nt:
            os.chmod(candidate, 0o700)
