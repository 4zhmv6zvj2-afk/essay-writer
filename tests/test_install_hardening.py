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
import zipfile
from pathlib import Path

import pytest

from essay_writer import first_run, first_run_install
from essay_writer.first_run import (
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

INSTALLER_PAYLOAD = b"#!/bin/sh\necho fake-grok-install\n"
INSTALLER_SHA = hashlib.sha256(INSTALLER_PAYLOAD).hexdigest()

CURL = "/usr/bin/curl"
BASH = "/usr/bin/bash"


def _missing_grok(monkeypatch) -> None:
    """No grok on disk and not the Mac, so the consent branch is reachable."""
    monkeypatch.setattr("essay_writer.host_env.on_mac", lambda: False)
    monkeypatch.setattr("essay_writer.setup.grokbuild_binary", lambda: None)
    monkeypatch.delenv("ESSAY_WRITER_ALLOW_GROK_INSTALL", raising=False)
    monkeypatch.delenv(GROK_INSTALL_SHA256_ENV, raising=False)


def _fixed_which(monkeypatch) -> None:
    """Deterministic curl and bash paths, so these tests do not depend on the host."""
    monkeypatch.setattr(
        "essay_writer.first_run_install.shutil.which", lambda name: f"/usr/bin/{name}"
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

    monkeypatch.setattr("essay_writer.first_run_install.subprocess.run", fake_run)


def _working_grok(monkeypatch, state: dict) -> None:
    monkeypatch.setattr("essay_writer.setup.grokbuild_binary", lambda: state["binary"])
    monkeypatch.setattr(
        "essay_writer.setup.grokbuild_version", lambda _path: "grok 2.0.0 [unified]"
    )


def test_no_consent_downloads_nothing_and_changes_nothing(monkeypatch, tmp_path):
    """No consent: no download, no exec, no temp file, and manual install guidance."""
    _missing_grok(monkeypatch)
    monkeypatch.setattr(
        "essay_writer.first_run_install.subprocess.run",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("no exec without consent")),
    )
    monkeypatch.setattr(
        "essay_writer.first_run_install.tempfile.mkdtemp",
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
        "essay_writer.first_run_install._run_grok_installer", _forbidden("no real download")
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
    monkeypatch.setattr("essay_writer.setup.grokbuild_binary", lambda: None)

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
        "-fsS",
        "-q",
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

    monkeypatch.setattr("essay_writer.first_run_install.subprocess.run", fake_run)
    monkeypatch.setattr("essay_writer.setup.grokbuild_binary", lambda: None)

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
    monkeypatch.setattr("essay_writer.setup.grokbuild_binary", lambda: None)

    result = ensure_grok(allow_install=True, expected_sha256="not-a-sha")

    assert result["reason"] == GROK_INSTALL_NEEDS_HASH
    assert [run["argv"][0] for run in ran] == [CURL]


def test_missing_curl_refuses_without_running_anything(monkeypatch):
    """No curl means no download, no exec, and a named reason."""
    _missing_grok(monkeypatch)
    monkeypatch.setattr("essay_writer.first_run_install.shutil.which", lambda _name: None)
    monkeypatch.setattr(
        "essay_writer.first_run_install.subprocess.run",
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
    monkeypatch.setattr("essay_writer.host_env.on_mac", lambda: True)
    monkeypatch.setattr(
        "essay_writer.first_run_install._run_grok_installer",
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
    monkeypatch.setattr("essay_writer.host_env.on_mac", lambda: False)
    monkeypatch.setattr("essay_writer.setup.grokbuild_binary", lambda: "/opt/grok")
    monkeypatch.setattr("essay_writer.setup.grokbuild_version", lambda _path: version_line)

    existing = ensure_grok()
    assert existing["ok"] is False
    assert existing["installed"] is True
    assert existing["ran_install"] is False
    assert existing["reason"] == GROK_VERSION_NOT_UNIFIED
    assert existing["version"] == version_line

    state = {"binary": None}
    monkeypatch.setattr("essay_writer.setup.grokbuild_binary", lambda: state["binary"])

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

    monkeypatch.setattr("essay_writer.first_run_install.ensure_grok", fake_ensure)
    monkeypatch.setattr("essay_writer.first_run_host.expose_writer_on_path", lambda: None)
    monkeypatch.setattr(
        "essay_writer.first_run_install.install_self_check",
        lambda: {"ok": True, "tool": "essay_health"},
    )
    monkeypatch.setattr(
        "essay_writer.first_run_mac.attach_friend_upgrade_fo_card",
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
        "essay_writer.first_run_install._run_pip", lambda _cmd, _cwd: {"returncode": 0}
    )
    monkeypatch.setattr("essay_writer.first_run_host.expose_writer_on_path", lambda: None)
    monkeypatch.setattr("essay_writer.first_run_host.attach_build_mcp", lambda *a, **k: None)
    monkeypatch.setattr(
        "essay_writer.first_run_install.install_self_check",
        lambda: {"ok": True, "tool": "essay_health"},
    )
    monkeypatch.setattr(
        "essay_writer.first_run_mac.attach_friend_upgrade_fo_card",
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
    """The secret helper passes 0600 at creation and tightens an existing file."""
    from essay_writer.setup import write_secret_text

    target = tmp_path / "setup.secrets.json"
    modes: list[int] = []
    real_open = os.open

    def spy_open(path, flags, mode=0o777):
        modes.append(mode)
        return real_open(path, flags, mode)

    monkeypatch.setattr("essay_writer.setup.os.open", spy_open)

    write_secret_text(target, '{"a": "b"}\n')

    assert modes == [0o600]
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert target.read_text(encoding="utf-8") == '{"a": "b"}\n'

    target.chmod(0o644)
    write_secret_text(target, '{"c": "d"}\n')

    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert target.read_text(encoding="utf-8") == '{"c": "d"}\n'


def test_optional_secrets_are_created_0600(tmp_path, monkeypatch):
    """essay_setup writes setup.secrets.json at 0600 through the helper."""
    from essay_writer.setup import essay_setup

    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(tmp_path / "ledger"))
    monkeypatch.setattr("essay_writer.paths.CLOUD_WORKSPACE", tmp_path / "missing-cloud")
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
    assert stat.S_IMODE(secret.stat().st_mode) == 0o600
    stored = json.loads(secret.read_text(encoding="utf-8"))
    assert stored["CONSENSUS_API_KEY"] == "consensus-value"
    assert stored["OPENALEX_API_KEY"] == "openalex-value"
    assert "openalex-value" not in json.dumps(result)


def test_mac_handoff_store_is_created_0600(tmp_path, monkeypatch):
    """The remembered Mac folder store is a secret file at 0600."""
    cloud = tmp_path / "workspace"
    cloud.mkdir()
    monkeypatch.setattr("essay_writer.paths.CLOUD_WORKSPACE", cloud)
    monkeypatch.delenv("ESSAY_WRITER_MAC_DIR", raising=False)
    folder = tmp_path / "Documents" / "Essay Bot"

    remembered = first_run.remember_mac_handoff_dir(folder)

    assert remembered["ok"] is True
    secret = cloud / "Essay-writer" / "setup.secrets.json"
    assert secret.is_file()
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
    monkeypatch.setattr("essay_writer.first_run_host.expose_writer_on_path", lambda: None)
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
    monkeypatch.setattr("essay_writer.first_run_host.expose_writer_on_path", lambda: None)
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
    monkeypatch.setattr("essay_writer.first_run_host.expose_writer_on_path", lambda: None)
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
    monkeypatch.setattr("essay_writer.first_run_host.expose_writer_on_path", lambda: None)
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
    monkeypatch.setattr("essay_writer.first_run_host.expose_writer_on_path", lambda: None)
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


def test_python_bootstrap_refuses_a_missing_requirements_file(tmp_path):
    """The bootstrap has no unpinned fallback: a missing requirements file stops the install."""
    from essay_writer import python_bootstrap as boot

    report = boot.provision(tmp_path, run=lambda *a, **k: {"returncode": 0})
    assert report["ok"] is False
    assert report["reason"] == "requirements_missing"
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
