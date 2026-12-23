"""First-run glue: unpack and install, prompt text, MCP attach, copy to the Mac."""

import hashlib
import json
import os
import runpy
import stat
import sys
import zipfile
from pathlib import Path

import pytest

from essay_writer.install.first_run import (
    _parse,
    attach_build_mcp,
    copy_deliverable_to_mac,
    expose_writer_on_path,
    first_run_prompt,
    friend_mac_home,
    install_uploaded_copy,
    mac_deliverables_dir,
    mcp_launch_command,
    mcp_template,
    package_root,
    resolve_build_config,
    resolve_cursor_mcp_config,
)
from essay_writer.install.first_run import main as first_run_main
from essay_writer.server import first_run_request
from essay_writer.server import main as server_main


def _pyproject() -> str:
    return '[project]\nname = "essay-writer"\nversion = "0.1.0"\n'


def _requirements() -> bytes:
    return b"mcp==2.3.0 --hash=sha256:" + b"0" * 64 + b"\n"


def _zip(path: Path, files: dict[str, bytes]) -> None:
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _no_path_expose() -> None:
    return None


def _runner(calls: list[tuple[list[str], Path]]):
    def run(command: list[str], cwd: Path) -> dict:
        calls.append((command, Path(cwd)))
        return {"returncode": 0, "stdout": "", "stderr": ""}

    return run


def test_prompt_text_ships_with_the_copy(monkeypatch):
    root = package_root() / "FIRST-RUN.txt"
    packaged = package_root() / "src" / "essay_writer" / "FIRST-RUN.txt"
    assert not root.exists()
    assert packaged.is_file()
    text = first_run_prompt()
    assert text == packaged.read_text(encoding="utf-8")
    assert "pip install -e ." in text
    assert "Custom MCP" in text
    assert "essay-writer" in text
    assert "--reviewer" in text
    assert "/workspace/essay-writer-install" in text
    assert "a normal git clone of the public repo is for developers" in text.casefold()
    assert "a friend install downloads the github release" in text.casefold()
    assert "releases/latest" in text
    cited = ("https://github.com/4zhmv6zvj2-afk/essay-writer/releases/latest",)
    assert "rate-limits-and-authentication.md" not in text
    assert "OpenAlex ignores mailto" in text
    leftover = text
    for url in cited:
        assert url in text
        leftover = leftover.replace(url, "")
    assert "github.com" not in leftover.casefold()
    assert "Grok Build" in text
    assert "grok --version" in text
    assert "defaults to Cursor" not in text
    assert "mid_office_shell" not in text
    seen: list[tuple[list[str], Path]] = []

    def fake_bootstrap(argv: list[str], root: Path) -> int:
        seen.append((list(argv), Path(root)))
        return 0

    monkeypatch.setattr("essay_writer.install.python_bootstrap.bootstrap", fake_bootstrap)
    monkeypatch.setattr(sys, "argv", ["first_run.py", "--attach-mcp"])
    monkeypatch.setattr(sys, "path", list(sys.path))
    with pytest.raises(SystemExit) as exited:
        runpy.run_path(str(package_root() / "first_run.py"), run_name="__main__")
    assert exited.value.code == 0
    assert seen == [(["--attach-mcp"], package_root().resolve())]


def test_project_mcp_attaches_essay_writer_without_the_reviewer(monkeypatch):
    from importlib.resources import files

    assert not (package_root() / "placeholders" / "mcp.config.json").exists()
    assert not (package_root() / "placeholders").exists()
    packaged_path = package_root() / "src" / "essay_writer" / "runtime" / "mcp.config.json"
    assert packaged_path.is_file()
    raw = files("essay_writer.runtime").joinpath("mcp.config.json").read_text(encoding="utf-8")
    assert json.loads(raw)["mcpServers"] == mcp_template()

    template = mcp_template()
    assert template["essay-writer"]["command"] == "essay-writer"
    assert template["essay-writer"]["args"] == []
    assert template["essay-reviewer"]["args"] == ["--reviewer"]

    class _BadResource:
        def joinpath(self, _name: str) -> "_BadResource":
            return self

        def read_text(self, encoding: str = "utf-8") -> str:
            del encoding
            return json.dumps({"mcpServers": {}})

    monkeypatch.setattr("essay_writer.install.host_env.files", lambda _pkg: _BadResource())
    with pytest.raises(ValueError, match=r"runtime/mcp\.config\.json"):
        mcp_template()


def test_unpack_then_pip_install_on_the_cloud_computer(tmp_path, monkeypatch):
    cloud = tmp_path / "workspace"
    cloud.mkdir()
    monkeypatch.setattr("essay_writer.workspace.paths.CLOUD_WORKSPACE", cloud)
    monkeypatch.setattr("essay_writer.workspace.paths.has_cloud_workspace", cloud.is_dir)
    upload = tmp_path / "essay-writer.zip"
    _zip(
        upload,
        {
            "essay-writer-main/pyproject.toml": _pyproject().encode(),
            "essay-writer-main/FIRST-RUN.txt": b"pip install -e .\n",
            "essay-writer-main/requirements-build.txt": b"setuptools==84.2.1 --hash=sha256:"
            + b"0" * 64
            + b"\n",
            "essay-writer-main/requirements-runtime.txt": _requirements(),
            "essay-writer-main/src/essay_writer/__init__.py": b"",
        },
    )
    calls: list[tuple[list[str], Path]] = []
    exposed: list[str] = []

    def fake_expose() -> str:
        exposed.append("essay-writer")
        return "essay-writer"

    result = install_uploaded_copy(
        upload,
        pip_runner=_runner(calls),
        attach=False,
        upload_sha256=_sha(upload),
        path_exposer=fake_expose,
        allow_grok_install=False,
    )
    assert exposed == ["essay-writer"]
    assert result["ok"] is True
    assert result["installed"] is True
    assert result["unpacked"] is True
    assert result["prompt_present"] is True
    assert result["requirements_verified"] is True
    root = Path(result["root"])
    assert root == cloud / "essay-writer-install" / "essay-writer-main"
    assert (root / "pyproject.toml").is_file()
    assert (root / "FIRST-RUN.txt").read_text(encoding="utf-8").startswith("pip install -e .")
    assert "Essay-writer" not in root.parts
    from essay_writer.install import host_env

    assert [command for command, _cwd in calls] == [
        host_env.pip_install_command(
            [
                "--require-hashes",
                "-r",
                "requirements-build.txt",
                "-r",
                "requirements-runtime.txt",
            ]
        ),
        host_env.pip_install_command(["--no-deps", "--no-build-isolation", "-e", "."]),
    ]
    assert all(".[dev]" not in command for command, _cwd in calls)
    assert all(cwd == root for _command, cwd in calls)


def test_upload_into_a_folder_with_an_older_copy_installs_the_new_tree(tmp_path, monkeypatch):
    """An older copy already in the install folder is not the install target."""
    cloud = tmp_path / "workspace"
    cloud.mkdir()
    monkeypatch.setattr("essay_writer.workspace.paths.CLOUD_WORKSPACE", cloud)
    monkeypatch.setattr("essay_writer.workspace.paths.has_cloud_workspace", cloud.is_dir)
    install = cloud / "essay-writer-install"
    older = install / "grokbot-essay-writer-1.2.4"
    older.mkdir(parents=True)
    (older / "pyproject.toml").write_text(
        '[project]\nname = "essay-writer"\nversion = "1.2.4"\n', encoding="utf-8"
    )
    (older / "requirements-runtime.txt").write_text("mcp==2.3.0 --hash=sha256:" + "0" * 64 + "\n")
    upload = tmp_path / "essay-writer-1.2.6.zip"
    _zip(
        upload,
        {
            "grokbot-essay-writer-1.2.6/pyproject.toml": _pyproject().encode(),
            "grokbot-essay-writer-1.2.6/FIRST-RUN.txt": b"pip install -e .\n",
            "grokbot-essay-writer-1.2.6/requirements-build.txt": b"setuptools==84.2.1\n",
            "grokbot-essay-writer-1.2.6/requirements-runtime.txt": _requirements(),
            "grokbot-essay-writer-1.2.6/src/essay_writer/__init__.py": b"",
        },
    )
    calls: list[tuple[list[str], Path]] = []

    result = install_uploaded_copy(
        upload,
        pip_runner=_runner(calls),
        attach=False,
        upload_sha256=_sha(upload),
        path_exposer=_no_path_expose,
        allow_grok_install=False,
    )

    assert result["ok"] is True, result
    newest = install / "grokbot-essay-writer-1.2.6"
    assert Path(result["root"]) == newest
    assert Path(result["code_install_folder"]) == newest
    assert calls and all(cwd == newest for _command, cwd in calls)
    assert "1.2.4" in (older / "pyproject.toml").read_text(encoding="utf-8")


def test_upload_reports_when_health_still_names_the_old_version(tmp_path, monkeypatch):
    """A real install fails loudly when a fresh interpreter still runs the old copy."""
    cloud = tmp_path / "workspace"
    cloud.mkdir()
    monkeypatch.setattr("essay_writer.workspace.paths.CLOUD_WORKSPACE", cloud)
    monkeypatch.setattr("essay_writer.workspace.paths.has_cloud_workspace", cloud.is_dir)
    upload = tmp_path / "essay-writer.zip"
    _zip(
        upload,
        {
            "essay-writer-main/pyproject.toml": b'[project]\nname = "essay-writer"\nversion = "1.2.6"\n',
            "essay-writer-main/FIRST-RUN.txt": b"pip install -e .\n",
            "essay-writer-main/requirements-build.txt": b"setuptools==84.2.1\n",
            "essay-writer-main/requirements-runtime.txt": _requirements(),
            "essay-writer-main/src/essay_writer/__init__.py": b"",
        },
    )
    health: dict[str, object] = {
        "ok": True,
        "alive": True,
        "version": "1.2.4",
        "doors": [{"name": "essay_health"}],
    }
    monkeypatch.setattr(
        "essay_writer.install.subprocess_helpers.run_pip",
        lambda _command, _cwd: {"returncode": 0, "stdout": "", "stderr": ""},
    )
    monkeypatch.setattr(
        "essay_writer.install.subprocess_helpers.installed_health_report", lambda: dict(health)
    )
    monkeypatch.setattr("essay_writer.install.first_run_host.expose_writer_on_path", lambda: None)

    result = install_uploaded_copy(
        upload,
        attach=False,
        upload_sha256=_sha(upload),
        path_exposer=_no_path_expose,
        allow_grok_install=False,
    )
    assert result["ok"] is False
    assert result["installed"] is False
    assert result["environment_changed"] is True
    assert result["rolled_back"] is False
    assert "1.2.4" in result["reason"]
    assert "1.2.6" in result["reason"]
    assert "on disk but unverified" in result["reason"]
    assert result["expected_version"] == "1.2.6"

    health["version"] = "1.2.6"
    accepted = install_uploaded_copy(
        upload,
        attach=False,
        upload_sha256=_sha(upload),
        path_exposer=_no_path_expose,
        allow_grok_install=False,
    )
    assert accepted["ok"] is True, accepted
    assert accepted["health_check"]["version"] == "1.2.6"


def test_zip_slip_and_clone_urls_do_not_install(tmp_path, monkeypatch):
    cloud = tmp_path / "workspace"
    cloud.mkdir()
    monkeypatch.setattr("essay_writer.workspace.paths.CLOUD_WORKSPACE", cloud)
    monkeypatch.setattr("essay_writer.workspace.paths.has_cloud_workspace", cloud.is_dir)
    calls: list[tuple[list[str], Path]] = []
    slipped = tmp_path / "slip.zip"
    _zip(
        slipped,
        {
            "../outside.txt": b"nope",
            "nested/../../outside.txt": b"nope",
            "essay-writer-main/requirements-build.txt": b"setuptools==84.2.1\n",
            "essay-writer-main/requirements-runtime.txt": _requirements(),
        },
    )
    refused = install_uploaded_copy(
        slipped,
        pip_runner=_runner(calls),
        attach=False,
        upload_sha256=_sha(slipped),
        path_exposer=_no_path_expose,
    )
    assert refused["ok"] is False
    assert refused["reason"].startswith("The upload was not unpacked")
    assert not (tmp_path / "outside.txt").exists()
    assert calls == []

    linked = tmp_path / "link.zip"
    with zipfile.ZipFile(linked, "w") as archive:
        info = zipfile.ZipInfo("escape")
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive.writestr(info, b"/tmp/elsewhere")
        archive.writestr("essay-writer-main/requirements-build.txt", b"setuptools==84.2.1\n")
        archive.writestr("essay-writer-main/requirements-runtime.txt", _requirements())
    refused_link = install_uploaded_copy(
        linked,
        pip_runner=_runner(calls),
        attach=False,
        upload_sha256=_sha(linked),
        path_exposer=_no_path_expose,
    )
    assert refused_link["ok"] is False
    assert calls == []

    cloned = install_uploaded_copy(
        "https://github.com/example/essay-writer.git",
        pip_runner=_runner(calls),
        attach=False,
    )
    assert cloned["ok"] is False
    assert "clone" in cloned["reason"].casefold()
    assert calls == []


def test_missing_cloud_does_not_fall_back_to_documents(tmp_path, monkeypatch):
    monkeypatch.setattr("essay_writer.workspace.paths.CLOUD_WORKSPACE", tmp_path / "missing")
    upload = tmp_path / "copy.zip"
    _zip(upload, {"pyproject.toml": _pyproject().encode()})
    calls: list[tuple[list[str], Path]] = []
    result = install_uploaded_copy(
        upload, pip_runner=_runner(calls), attach=False, upload_sha256=_sha(upload)
    )
    assert result["ok"] is False
    assert "Documents" in result["reason"]
    assert calls == []


def test_internal_volume_and_the_save_tree_are_refused(tmp_path):
    upload = tmp_path / "copy.zip"
    _zip(upload, {"pyproject.toml": _pyproject().encode()})
    digest = _sha(upload)
    calls: list[tuple[list[str], Path]] = []
    volume = tmp_path / "ResearchDrive" / "essay-writer-install"
    refused = install_uploaded_copy(
        upload, dest=volume, pip_runner=_runner(calls), attach=False, upload_sha256=digest
    )
    assert refused["ok"] is False
    assert "not an install path on this computer" in refused["reason"]
    assert calls == []

    door = tmp_path / "save"
    (door / "app").mkdir(parents=True)
    (door / "setup.json").write_text("{}", encoding="utf-8")
    refused_door = install_uploaded_copy(
        upload, dest=door, pip_runner=_runner(calls), attach=False, upload_sha256=digest
    )
    assert refused_door["ok"] is False
    assert calls == []


def test_upload_zip_verifies_a_checksum_only_when_one_is_available(tmp_path):
    cloud = tmp_path / "workspace"
    cloud.mkdir()
    upload = tmp_path / "copy.zip"
    _zip(
        upload,
        {
            "essay-writer-main/pyproject.toml": _pyproject().encode(),
            "essay-writer-main/requirements-build.txt": b"setuptools==84.2.1\n",
            "essay-writer-main/requirements-runtime.txt": _requirements(),
        },
    )
    calls: list[tuple[list[str], Path]] = []

    # No checksum is supplied: the zip is trusted operator input and installs,
    # but the result says it was not verified.
    no_pin = install_uploaded_copy(
        upload,
        dest=tmp_path / "dest-none",
        pip_runner=_runner(calls),
        attach=False,
        path_exposer=_no_path_expose,
        allow_grok_install=False,
    )
    assert no_pin["ok"] is True, no_pin
    assert no_pin["upload_verified"] is False
    assert no_pin["upload_checksum"] is None
    assert no_pin["upload_sha256"] == _sha(upload)
    assert "not checksum-verified" in no_pin["upload_note"]

    # An explicit pin that does not match refuses before unpacking.
    wrong = install_uploaded_copy(
        upload,
        dest=tmp_path / "dest-wrong",
        pip_runner=_runner(calls),
        attach=False,
        upload_sha256="0" * 64,
        path_exposer=_no_path_expose,
        allow_grok_install=False,
    )
    assert wrong["ok"] is False
    assert "did not match" in wrong["reason"]
    assert wrong["expected_sha256"] == "0" * 64
    assert wrong["actual_sha256"] == _sha(upload)
    assert not (tmp_path / "dest-wrong").exists()

    # An explicit matching pin verifies.
    accepted = install_uploaded_copy(
        upload,
        dest=tmp_path / "dest-pin",
        pip_runner=_runner(calls),
        attach=False,
        upload_sha256=_sha(upload),
        path_exposer=_no_path_expose,
        allow_grok_install=False,
    )
    assert accepted["ok"] is True
    assert accepted["upload_verified"] is True
    assert accepted["upload_checksum"] == "--upload-sha256"
    assert accepted["unpacked"] is True
    assert (tmp_path / "dest-pin").is_dir()


def test_upload_zip_reads_a_sidecar_checksum(tmp_path):
    cloud = tmp_path / "workspace"
    cloud.mkdir()
    upload = tmp_path / "copy.zip"
    _zip(
        upload,
        {
            "essay-writer-main/pyproject.toml": _pyproject().encode(),
            "essay-writer-main/requirements-build.txt": b"setuptools==84.2.1\n",
            "essay-writer-main/requirements-runtime.txt": _requirements(),
        },
    )
    digest = _sha(upload)
    calls: list[tuple[list[str], Path]] = []

    upload.with_name(upload.name + ".sha256").write_text(f"{digest}\n", encoding="utf-8")
    verified = install_uploaded_copy(
        upload,
        dest=tmp_path / "dest-sidecar",
        pip_runner=_runner(calls),
        attach=False,
        path_exposer=_no_path_expose,
        allow_grok_install=False,
    )
    assert verified["ok"] is True, verified
    assert verified["upload_verified"] is True
    assert verified["upload_checksum"] == upload.name + ".sha256"

    other = tmp_path / "second.zip"
    _zip(
        other,
        {
            "essay-writer-main/pyproject.toml": _pyproject().encode(),
            "essay-writer-main/requirements-build.txt": b"setuptools==84.2.1\n",
            "essay-writer-main/requirements-runtime.txt": _requirements(),
        },
    )
    (tmp_path / "SHA256SUMS").write_text(f"{_sha(other)}  {other.name}\n", encoding="utf-8")
    verified_sums = install_uploaded_copy(
        other,
        dest=tmp_path / "dest-sums",
        pip_runner=_runner(calls),
        attach=False,
        path_exposer=_no_path_expose,
        allow_grok_install=False,
    )
    assert verified_sums["ok"] is True, verified_sums
    assert verified_sums["upload_verified"] is True
    assert verified_sums["upload_checksum"] == f"SHA256SUMS ({other.name})"


def test_install_refuses_a_copy_without_runtime_requirements(tmp_path):
    source = tmp_path / "tree"
    source.mkdir()
    (source / "pyproject.toml").write_text(_pyproject(), encoding="utf-8")
    calls: list[tuple[list[str], Path]] = []
    result = install_uploaded_copy(
        source,
        pip_runner=_runner(calls),
        attach=False,
        path_exposer=_no_path_expose,
        allow_grok_install=False,
    )
    assert result["ok"] is False
    assert "requirements-runtime.txt" in result["reason"]
    assert "unpinned" in result["reason"]
    assert result["requirements_verified"] is False
    assert calls == []


def test_zip_without_runtime_requirements_fails_closed_before_unpacking(tmp_path):
    upload = tmp_path / "copy.zip"
    _zip(
        upload,
        {
            "essay-writer-main/pyproject.toml": _pyproject().encode(),
            "essay-writer-main/src/essay_writer/__init__.py": b"",
        },
    )
    calls: list[tuple[list[str], Path]] = []
    dest = tmp_path / "dest"
    result = install_uploaded_copy(
        upload,
        dest=dest,
        pip_runner=_runner(calls),
        attach=False,
        upload_sha256=_sha(upload),
        path_exposer=_no_path_expose,
    )
    assert result["ok"] is False
    assert "requirements-runtime.txt" in result["reason"]
    assert result["requirements_verified"] is False
    assert not dest.exists()
    assert calls == []


def test_failed_pip_does_not_attach(tmp_path):
    source = tmp_path / "tree"
    source.mkdir()
    (source / "pyproject.toml").write_text(_pyproject(), encoding="utf-8")
    (source / "requirements-build.txt").write_bytes(b"setuptools==84.2.1\n")
    (source / "requirements-runtime.txt").write_bytes(_requirements())
    enabled: list[str] = []

    def fail(command: list[str], cwd: Path) -> dict:
        return {"returncode": 1, "stdout": "", "stderr": "pip failed"}

    def enable(name: str) -> dict:
        enabled.append(name)
        return {"identifier": name, "enabled": True}

    result = install_uploaded_copy(
        source,
        pip_runner=fail,
        enable=enable,
        path_exposer=_no_path_expose,
        allow_grok_install=False,
    )
    assert result["ok"] is False
    assert result["installed"] is False
    assert result["unpacked"] is False
    assert enabled == []


def test_attach_merges_essay_writer_and_optional_reviewer(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    user = tmp_path / "config.toml"
    user.write_text(
        '[mcp_servers.other]\ncommand = "other"\nargs = []\n',
        encoding="utf-8",
    )
    enabled: list[str] = []

    def enable(name: str) -> dict:
        enabled.append(name)
        return {"identifier": name, "enabled": True}

    writer = attach_build_mcp(project, reviewer=False, enable=enable, user_config=user)
    assert writer["ok"] is True
    assert writer["servers"] == ["essay-writer"]
    assert enabled == ["essay-writer"]
    assert writer["residual"]
    assert not (project / ".cursor" / "mcp.json").exists()
    project_config = (project / ".grok" / "config.toml").read_text(encoding="utf-8")
    assert "[mcp_servers.essay-writer]" in project_config
    assert 'args = ["-P", "-m", "essay_writer"]' in project_config
    if sys.platform != "win32":
        expected_cmd = json.dumps(os.path.abspath(sys.executable))
        assert f"command = {expected_cmd}" in project_config
    assert "essay-reviewer" not in project_config

    enabled.clear()
    both = attach_build_mcp(project, reviewer=True, enable=enable, user_config=user)
    assert both["servers"] == ["essay-writer", "essay-reviewer"]
    assert enabled == ["essay-writer", "essay-reviewer"]
    loaded = user.read_text(encoding="utf-8")
    assert "[mcp_servers.other]" in loaded
    assert 'command = "other"' in loaded
    expected_cmd = (
        json.dumps(str(Path(sys.executable).resolve()))
        if sys.platform == "win32"
        else json.dumps(os.path.abspath(sys.executable))
    )
    assert 'args = ["-P", "-m", "essay_writer", "--reviewer"]' in loaded
    assert f"command = {expected_cmd}" in loaded


def test_copy_to_mac_takes_word_and_zip_only(tmp_path, monkeypatch):
    monkeypatch.delenv("ESSAY_WRITER_MAC_DIR", raising=False)
    # The unmounted branch is explicit: a test never discovers the real home.
    monkeypatch.setattr(
        "essay_writer.install.mac_handoff.mac_deliverables_dir", lambda **_kwargs: None
    )
    mac = tmp_path / "mac"
    folder = tmp_path / "output"
    folder.mkdir()
    (folder / "essay.docx").write_bytes(b"word-bytes")
    (folder / "papers.zip").write_bytes(b"zip-bytes")
    (folder / "notes.pdf").write_bytes(b"%PDF-1.4")
    (folder / "plain.txt").write_text("leave me", encoding="utf-8")

    copied = copy_deliverable_to_mac(folder, mac_dir=mac)
    assert copied["copied"] is True
    assert (mac / "essay.docx").read_bytes() == b"word-bytes"
    assert (mac / "papers.zip").read_bytes() == b"zip-bytes"
    assert not (mac / "notes.pdf").exists()
    assert not (mac / "plain.txt").exists()
    assert (folder / "notes.pdf").is_file()
    assert (folder / "essay.docx").read_bytes() == b"word-bytes"

    refused = copy_deliverable_to_mac(folder / "notes.pdf", mac_dir=mac)
    assert refused["ok"] is False
    assert refused["copied"] is False

    # The folder holds operator-named files, not sequence output, so the
    # quarantine/provenance marks stay and the report says the clear was skipped.
    assert copied["files"][0]["quarantine"]["skipped"] is True
    assert copied["files"][0]["quarantine"]["cleared"] == []

    missing = copy_deliverable_to_mac(folder / "essay.docx")
    assert missing["copied"] is False
    assert missing["reason"] == "mac-not-mounted"
    assert "residual" in missing

    volume = copy_deliverable_to_mac(
        folder / "essay.docx", mac_dir=tmp_path / "ResearchDrive" / "out"
    )
    assert volume["ok"] is False
    assert "not a copy path on this computer" in volume["reason"]


def test_reviewer_flag_alone_is_the_review_server():
    assert first_run_request(["--reviewer"]) is False
    assert first_run_request(["--install-upload", "copy.zip"]) is True
    assert first_run_request(["--install-upload", "copy.zip", "--reviewer"]) is True
    assert first_run_request(["--install-upload", "copy.zip", "--upload-sha256", "a" * 64]) is True
    assert first_run_request(["--attach-mcp", "--reviewer"]) is True
    assert first_run_request(["--copy-to-mac", "essay.docx"]) is True


def test_server_routes_install_and_copy(monkeypatch, capsys, tmp_path):
    seen: dict = {}

    def fake(upload=None, dest=None, reviewer=False, **kwargs):
        seen["upload"] = upload
        seen["reviewer"] = reviewer
        return {"ok": True, "installed": True}

    monkeypatch.setattr("essay_writer.install.first_run_install.install_uploaded_copy", fake)
    with pytest.raises(SystemExit) as caught:
        server_main(["--install-upload", str(tmp_path / "copy.zip"), "--reviewer"])
    assert caught.value.code == 0
    assert seen["reviewer"] is True
    assert seen["upload"] == tmp_path / "copy.zip"

    source = tmp_path / "essay.docx"
    source.write_bytes(b"word-bytes")
    mac = tmp_path / "mac"
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(mac))
    capsys.readouterr()
    code = first_run_main(["--copy-to-mac", str(source)])
    assert code == 0
    assert (mac / "essay.docx").read_bytes() == b"word-bytes"
    payload = json.loads(capsys.readouterr().out)
    assert payload["copied"] is True


def test_unknown_flag_does_not_install(monkeypatch):
    def fake(*args, **kwargs):
        raise AssertionError("install should not run")

    monkeypatch.setattr("essay_writer.install.first_run_install.install_uploaded_copy", fake)
    with pytest.raises(SystemExit) as caught:
        server_main(["--not-a-flag"])
    assert caught.value.code != 0


def _upload_with_requirements(tmp_path: Path) -> Path:
    upload = tmp_path / "essay-writer.zip"
    _zip(
        upload,
        {
            "essay-writer-main/pyproject.toml": _pyproject().encode(),
            "essay-writer-main/FIRST-RUN.txt": b"pip install -e .\n",
            "essay-writer-main/requirements-build.txt": b"setuptools==84.2.1 --hash=sha256:"
            + b"0" * 64
            + b"\n",
            "essay-writer-main/requirements-runtime.txt": b"mcp==2.3.0 --hash=sha256:"
            + b"0" * 64
            + b"\n",
            "essay-writer-main/src/essay_writer/__init__.py": b"",
        },
    )
    return upload


def test_upload_with_runtime_requirements_installs_hashes_first(tmp_path, monkeypatch):
    """A zip carrying requirements-runtime.txt installs hashes, then --no-deps."""
    cloud = tmp_path / "workspace"
    cloud.mkdir()
    monkeypatch.setattr("essay_writer.workspace.paths.CLOUD_WORKSPACE", cloud)
    monkeypatch.setattr("essay_writer.workspace.paths.has_cloud_workspace", cloud.is_dir)
    upload = _upload_with_requirements(tmp_path)
    calls: list[tuple[list[str], Path]] = []
    result = install_uploaded_copy(
        upload,
        pip_runner=_runner(calls),
        attach=False,
        upload_sha256=_sha(upload),
        path_exposer=_no_path_expose,
        allow_grok_install=False,
    )
    assert result["ok"] is True
    assert result["requirements_verified"] is True
    from essay_writer.install import host_env

    assert [command for command, _cwd in calls] == [
        host_env.pip_install_command(
            [
                "--require-hashes",
                "-r",
                "requirements-build.txt",
                "-r",
                "requirements-runtime.txt",
            ]
        ),
        host_env.pip_install_command(["--no-deps", "--no-build-isolation", "-e", "."]),
    ]
    assert [step["command"] for step in result["pip_steps"]] == [command for command, _cwd in calls]


def test_upload_stops_when_the_hash_pinned_install_fails(tmp_path, monkeypatch):
    """A failed hash install stops before the project install and says so."""
    cloud = tmp_path / "workspace"
    cloud.mkdir()
    monkeypatch.setattr("essay_writer.workspace.paths.CLOUD_WORKSPACE", cloud)
    monkeypatch.setattr("essay_writer.workspace.paths.has_cloud_workspace", cloud.is_dir)
    upload = _upload_with_requirements(tmp_path)
    calls: list[tuple[list[str], Path]] = []

    def failing_runner(command: list[str], cwd: Path) -> dict:
        calls.append((command, Path(cwd)))
        return {"returncode": 1, "stdout": "", "stderr": "hash mismatch"}

    result = install_uploaded_copy(
        upload,
        pip_runner=failing_runner,
        attach=False,
        upload_sha256=_sha(upload),
        path_exposer=_no_path_expose,
        allow_grok_install=False,
    )
    assert result["ok"] is False
    assert "hash-pinned" in result["reason"]
    assert len(calls) == 1
    assert result["pip_steps"][0]["returncode"] == 1
    assert result["requirements_verified"] is False


def test_upload_says_when_the_package_install_fails_after_requirements(tmp_path, monkeypatch):
    cloud = tmp_path / "workspace"
    cloud.mkdir()
    monkeypatch.setattr("essay_writer.workspace.paths.CLOUD_WORKSPACE", cloud)
    monkeypatch.setattr("essay_writer.workspace.paths.has_cloud_workspace", cloud.is_dir)
    upload = _upload_with_requirements(tmp_path)

    def pip_runner(command: list[str], cwd: Path) -> dict:
        if "--require-hashes" in command:
            return {"returncode": 0, "stdout": "", "stderr": ""}
        return {"returncode": 1, "stdout": "", "stderr": "package install failed"}

    result = install_uploaded_copy(
        upload,
        pip_runner=pip_runner,
        attach=False,
        upload_sha256=_sha(upload),
        path_exposer=_no_path_expose,
        allow_grok_install=False,
    )
    assert result["ok"] is False
    assert result["installed"] is False
    assert result["requirements_verified"] is True
    assert result["environment_changed"] is True
    assert result["rolled_back"] is False
    assert "not rolled back" in result["reason"]
    assert len(result["pip_steps"]) == 2


def test_expose_writer_on_path_links_an_explicit_script_into_a_temp_dir(tmp_path):
    script = tmp_path / "install" / "essay-writer"
    script.parent.mkdir()
    script.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    search = tmp_path / "bin"
    search.mkdir()

    exposed = expose_writer_on_path(
        script=script, search_dirs=[str(search)], which=lambda _name: None
    )
    if sys.platform == "win32":
        assert exposed is None
        assert not (search / "essay-writer").exists()
        return
    assert exposed == "essay-writer"
    link = search / "essay-writer"
    assert link.is_symlink()
    assert link.resolve() == script.resolve()


def test_expose_writer_on_path_handles_the_already_on_path_and_missing_script_cases(
    tmp_path, monkeypatch
):
    already = expose_writer_on_path(
        search_dirs=[], which=lambda _name: "/usr/local/bin/essay-writer"
    )
    assert already == "essay-writer"

    monkeypatch.setattr("essay_writer.install.first_run_host.writer_script", lambda: None)
    search = tmp_path / "bin"
    search.mkdir()
    assert expose_writer_on_path(search_dirs=[str(search)], which=lambda _name: None) is None


def test_resolve_user_and_build_config_take_an_explicit_include_user_policy(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".cursor").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.delenv("GROK_HOME", raising=False)

    assert resolve_build_config() is None
    (home / ".grok").mkdir()
    assert resolve_build_config() == home / ".grok" / "config.toml"
    assert resolve_build_config(include_user=False) is None
    explicit = tmp_path / "explicit.toml"
    assert resolve_build_config(explicit, include_user=False) == explicit

    grok_home = tmp_path / "grok-home"
    grok_home.mkdir()
    monkeypatch.setenv("GROK_HOME", str(grok_home))
    assert resolve_build_config() == grok_home / "config.toml"


def test_resolve_cursor_mcp_config_policy(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)

    assert resolve_cursor_mcp_config() is None
    (home / ".cursor").mkdir()
    assert resolve_cursor_mcp_config() == home / ".cursor" / "mcp.json"
    assert resolve_cursor_mcp_config(include_user=False) is None
    explicit = tmp_path / "custom-mcp.json"
    assert resolve_cursor_mcp_config(explicit, include_user=False) == explicit


def test_launch_entry_preserves_venv_symlink_on_posix(tmp_path, monkeypatch):
    from essay_writer.install import first_run_host

    if sys.platform == "win32":
        pytest.skip("POSIX venv symlink test")

    base_py = tmp_path / "base" / "python3"
    base_py.parent.mkdir(parents=True)
    base_py.write_text("#!/bin/sh\n", encoding="utf-8")
    venv_py = tmp_path / ".venv" / "bin" / "python"
    venv_py.parent.mkdir(parents=True)
    venv_py.symlink_to(base_py)

    monkeypatch.delenv("ESSAY_WRITER_INTERPRETER", raising=False)
    monkeypatch.setattr(sys, "executable", str(venv_py))

    writer = first_run_host._launch_entry("essay-writer", {"command": "essay-writer", "args": []})
    reviewer = first_run_host._launch_entry(
        "essay-reviewer", {"command": "essay-writer", "args": ["--vnext", "--reviewer"]}
    )
    assert writer == {
        "command": os.path.abspath(str(venv_py)),
        "args": ["-P", "-m", "essay_writer"],
    }
    assert writer["command"] != str(base_py.resolve())
    assert writer["command"] != "essay-writer"
    assert reviewer == {
        "command": os.path.abspath(str(venv_py)),
        "args": ["-P", "-m", "essay_writer", "--reviewer"],
    }


def test_mcp_launch_command_always_returns_absolute_path(tmp_path, monkeypatch):
    from essay_writer.install import first_run_host

    script_on_path = tmp_path / "bin" / "essay-writer"
    script_on_path.parent.mkdir(parents=True)
    script_on_path.write_text("#!/bin/sh\n", encoding="utf-8")

    monkeypatch.setattr(first_run_host.shutil, "which", lambda _name: str(script_on_path))
    found = mcp_launch_command()
    assert found == os.path.abspath(str(script_on_path))
    assert found != "essay-writer"

    fallback_script = tmp_path / "local" / "essay-writer"
    fallback_script.parent.mkdir(parents=True)
    fallback_script.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setattr(first_run_host.shutil, "which", lambda _name: None)
    monkeypatch.setattr(first_run_host, "writer_script", lambda: fallback_script)
    assert mcp_launch_command() == str(fallback_script)

    monkeypatch.setattr(first_run_host, "writer_script", lambda: None)
    fallback = mcp_launch_command()
    assert fallback == os.path.abspath(sys.executable)
    assert fallback != "essay-writer"


def test_attach_build_mcp_merges_cursor_user_config_and_refuses_corrupt_json(tmp_path, monkeypatch):
    home = tmp_path / "home"
    cursor_dir = home / ".cursor"
    cursor_dir.mkdir(parents=True)
    cursor_mcp = cursor_dir / "mcp.json"
    cursor_mcp.write_text(
        json.dumps(
            {
                "theme": "dark",
                "mcpServers": {"other": {"command": "other", "args": []}},
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.delenv("GROK_HOME", raising=False)

    project = tmp_path / "project"
    project.mkdir()

    def enable(name: str) -> dict:
        return {"identifier": name, "enabled": True}

    both = attach_build_mcp(project, reviewer=True, enable=enable)
    assert both["ok"] is True
    assert both["cursor_config"] == str(cursor_mcp)
    assert str(cursor_mcp) in both["wrote"]
    assert not (project / ".cursor" / "mcp.json").exists()

    payload = json.loads(cursor_mcp.read_text(encoding="utf-8"))
    assert payload["theme"] == "dark"
    assert payload["mcpServers"]["other"] == {"command": "other", "args": []}
    assert "essay-writer" in payload["mcpServers"]
    assert "essay-reviewer" in payload["mcpServers"]
    expected_cmd = (
        str(Path(sys.executable).resolve())
        if sys.platform == "win32"
        else os.path.abspath(sys.executable)
    )
    assert payload["mcpServers"]["essay-writer"]["command"] == expected_cmd

    writer_only = attach_build_mcp(project, reviewer=False, enable=enable)
    assert writer_only["ok"] is True
    payload_only = json.loads(cursor_mcp.read_text(encoding="utf-8"))
    assert payload_only["theme"] == "dark"
    assert payload_only["mcpServers"]["other"] == {"command": "other", "args": []}
    assert "essay-writer" in payload_only["mcpServers"]
    assert "essay-reviewer" not in payload_only["mcpServers"]

    # Corrupt JSON is refused without overwriting cursor config or writing project config.
    corrupt_project = tmp_path / "corrupt-project"
    corrupt_project.mkdir()
    corrupt_text = "{not valid json"
    cursor_mcp.write_text(corrupt_text, encoding="utf-8")
    corrupt_res = attach_build_mcp(corrupt_project, reviewer=True, enable=enable)
    assert corrupt_res["ok"] is False
    assert cursor_mcp.read_text(encoding="utf-8") == corrupt_text
    assert not (corrupt_project / ".grok" / "config.toml").exists()

    # Non-dict top-level payload is refused without overwriting or writing project config.
    array_project = tmp_path / "array-project"
    array_project.mkdir()
    array_text = json.dumps(["not", "an", "object"])
    cursor_mcp.write_text(array_text, encoding="utf-8")
    array_res = attach_build_mcp(array_project, reviewer=True, enable=enable)
    assert array_res["ok"] is False
    assert cursor_mcp.read_text(encoding="utf-8") == array_text
    assert not (array_project / ".grok" / "config.toml").exists()

    # Non-dict mcpServers is refused without overwriting or writing project config.
    bad_servers_project = tmp_path / "bad-servers-project"
    bad_servers_project.mkdir()
    bad_servers_text = json.dumps({"keep": True, "mcpServers": ["nope"]})
    cursor_mcp.write_text(bad_servers_text, encoding="utf-8")
    bad_servers_res = attach_build_mcp(bad_servers_project, reviewer=True, enable=enable)
    assert bad_servers_res["ok"] is False
    assert cursor_mcp.read_text(encoding="utf-8") == bad_servers_text
    assert not (bad_servers_project / ".grok" / "config.toml").exists()


def test_friend_mac_home_takes_an_explicit_mounted_discovery_policy(tmp_path, monkeypatch):
    monkeypatch.delenv("ESSAY_WRITER_MAC_HOME", raising=False)
    mounted = tmp_path / "Users" / "friend"
    mounted.mkdir(parents=True)
    monkeypatch.setattr("essay_writer.install.host_env.on_mac", lambda: False)
    monkeypatch.setattr("essay_writer.install.host_env.on_windows", lambda: False)
    monkeypatch.setattr("essay_writer.install.mac_handoff._one_mounted_mac_home", lambda: mounted)

    assert friend_mac_home() == mounted
    assert friend_mac_home(discover_mounted=False) is None

    monkeypatch.setattr("essay_writer.install.host_env.on_mac", lambda: True)
    monkeypatch.setattr("essay_writer.install.mac_handoff._process_home", lambda: tmp_path)
    assert friend_mac_home() == tmp_path


def test_mac_deliverables_dir_takes_an_explicit_remembered_read_policy(tmp_path, monkeypatch):
    monkeypatch.delenv("ESSAY_WRITER_MAC_DIR", raising=False)
    monkeypatch.delenv("ESSAY_WRITER_ROOT", raising=False)
    remembered = tmp_path / "remembered"
    remembered.mkdir()
    canonical = tmp_path / "canonical"
    canonical.mkdir()
    monkeypatch.setattr("essay_writer.install.mac_handoff.read_mac_handoff_dir", lambda: remembered)
    monkeypatch.setattr(
        "essay_writer.install.mac_handoff.visible_canonical_mac_handoff_dir", lambda: canonical
    )

    assert mac_deliverables_dir() == remembered
    assert mac_deliverables_dir(read_remembered=False) == canonical

    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(canonical))
    assert mac_deliverables_dir(read_remembered=True) == canonical


def test_quarantine_clearing_is_scoped_to_app_generated_deliverables(tmp_path, monkeypatch):
    from essay_writer.install import quarantine

    calls: list[Path] = []

    def fake_clear(path):
        calls.append(Path(path))
        return {
            "ok": True,
            "cleared": [],
            "absent": list(quarantine.QUARANTINE_ATTRS),
            "noop": True,
        }

    monkeypatch.setattr(quarantine, "clear_mac_quarantine", fake_clear)
    monkeypatch.setattr(
        "essay_writer.install.mac_handoff.remember_mac_deliverable", lambda *_a, **_k: None
    )
    mac = tmp_path / "mac"
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(tmp_path))

    import hashlib

    from essay_writer.store.sequence_db import SequenceStore

    seq_dir = tmp_path / "Essay-writer" / "MOD1011AA" / "versions" / "1"
    seq_dir.mkdir(parents=True)
    generated = seq_dir / "MOD1011AA-final.docx"
    generated_bytes = b"generated-compiled-docx"
    generated.write_bytes(generated_bytes)
    store = SequenceStore("MOD1011AA-1")
    store.initialize()
    store.record_compiled(
        "a" * 64,
        deliverables={"docx_path": generated.name},
        deliverable_hashes={generated.name: hashlib.sha256(generated_bytes).hexdigest()},
    )
    result = copy_deliverable_to_mac(generated, mac_dir=mac)
    assert result["copied"] is True
    assert calls == [mac / "MOD1011AA-final.docx"]
    assert result["quarantine"]["skipped"] is False

    # Unrecorded files placed in versions/1/output/ or Downloads/ never clear quarantine.
    calls.clear()
    unrecorded_out = seq_dir / "output" / "annotation.docx"
    unrecorded_out.parent.mkdir(parents=True)
    unrecorded_out.write_bytes(b"untrusted-upload")
    out_result = copy_deliverable_to_mac(unrecorded_out, mac_dir=mac)
    assert out_result["copied"] is True
    assert calls == []
    assert out_result["quarantine"]["skipped"] is True
    assert out_result["quarantine"]["reason"] == "not-an-app-deliverable"

    calls.clear()
    loose = tmp_path / "Downloads" / "MyEssay.docx"
    loose.parent.mkdir()
    loose.write_bytes(b"loose")
    result = copy_deliverable_to_mac(loose, mac_dir=mac)
    assert result["copied"] is True
    assert calls == []
    assert result["quarantine"]["skipped"] is True
    assert result["quarantine"]["reason"] == "not-an-app-deliverable"


def test_parse_accepts_upload_sha256_and_refuses_a_bad_pin():
    parsed = _parse(["--install-upload", "copy.zip", "--upload-sha256", "A" * 64])
    assert parsed["upload_sha256"] == "a" * 64
    assert parsed["upload"] == "copy.zip"

    for bad in ("not-a-hash", "a" * 63, "g" * 64):
        with pytest.raises(ValueError):
            _parse(["--upload-sha256", bad])
    with pytest.raises(ValueError):
        _parse(["--upload-sha256"])
    with pytest.raises(ValueError):
        _parse(["--upload-sha256", "a" * 64])
    with pytest.raises(ValueError):
        _parse(["--copy-to-mac", "essay.docx", "--upload-sha256", "a" * 64])


def test_usage_names_the_upload_sha256_flag(capsys):
    code = first_run_main(["--not-a-flag"])
    assert code == 2
    stderr = capsys.readouterr().err
    assert "--upload-sha256 SHA256" in stderr
    assert "--upload ZIP" in stderr
