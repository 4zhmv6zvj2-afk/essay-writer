from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools" / "release_acceptance.py"
CI_WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
RELEASE_WORKFLOW = ROOT / ".github" / "workflows" / "release.yml"
THREAT_MODEL = ROOT / "THREAT-MODEL.md"


def _load_release_acceptance() -> Any:
    spec = importlib.util.spec_from_file_location("release_acceptance_probe_mod", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _workflow_section(text: str, pattern: str, boundary: str, label: str) -> str:
    match = re.search(pattern, text)
    assert match, f"missing {label}"
    following = re.search(boundary, text[match.end() :])
    end = match.end() + following.start() if following else len(text)
    return text[match.start() : end]


def _job_block(workflow: str, name: str) -> str:
    return _workflow_section(
        workflow,
        rf"(?m)^  {re.escape(name)}:\s*$",
        r"(?m)^  [A-Za-z0-9_-]+:\s*$",
        f"job {name}",
    )


def _step_block(job: str, name: str) -> str:
    return _workflow_section(
        job,
        rf"(?m)^      - name: {re.escape(name)}\s*$",
        r"(?m)^      - name: .+$",
        f"step {name!r}",
    )


def _step_index(job: str, name: str) -> int:
    names = [m.group(1).strip() for m in re.finditer(r"(?m)^      - name: (.+)$", job)]
    assert name in names, f"missing step {name!r} in {names}"
    return names.index(name)


def _write_compat_fixture(
    folder: Path,
    *,
    version: str = "1.2.3",
    manifest_override: dict[str, Any] | None = None,
) -> tuple[Path, dict[str, str]]:
    wheel = folder / f"essay_writer-{version}-py3-none-any.whl"
    wheel.write_bytes(b"wheel-fixture-bytes")
    wheel_sha = hashlib.sha256(wheel.read_bytes()).hexdigest()
    digest = "a" * 64
    manifest: dict[str, Any] = {
        "schema_version": 1,
        "core_version": version,
        "wheel_filename": wheel.name,
        "wheel_sha256": wheel_sha,
        "inputs": {
            "mcp_schemas_sha256": digest,
            "ui_tokens_sha256": digest,
            "openrouter_policy_sha256": digest,
            "i18n_shared_sha256": digest,
            "security_vectors_sha256": digest,
            "runtime_launcher_sha256": digest,
            "runtime_requirements_sha256": digest,
        },
    }
    if manifest_override is not None:
        manifest.update(manifest_override)
    compat_path = folder / "desktop-compat.json"
    compat_bytes = (json.dumps(manifest, indent=2) + "\n").encode("utf-8")
    compat_path.write_bytes(compat_bytes)
    hashes = {
        wheel.name: wheel_sha,
        "desktop-compat.json": hashlib.sha256(compat_bytes).hexdigest(),
    }
    return wheel, hashes


def _stage_console_wrapper(tmp_path: Path) -> Path:
    tmp_path.mkdir(parents=True, exist_ok=True)
    src_dir = str(ROOT / "src")
    py_exe = sys.executable
    py_body = (
        "import sys\n"
        f"sys.path.insert(0, {src_dir!r})\n"
        "from essay_writer.server import main\n"
        "raise SystemExit(main())\n"
    )
    if os.name == "nt":
        entry_py = tmp_path / "essay_writer_entry.py"
        entry_py.write_text(py_body, encoding="utf-8")
        wrapper = tmp_path / "essay-writer.cmd"
        wrapper.write_text(
            f'@echo off\r\n"{py_exe}" "{entry_py}" %*\r\n',
            encoding="utf-8",
        )
        return wrapper
    wrapper = tmp_path / "essay-writer"
    quoted_py = "'" + py_exe.replace("'", "'\"'\"'") + "'"
    wrapper.write_text(
        f"#!/bin/sh\n'''exec' {quoted_py} \"$0\" \"$@\"\n' '''\n{py_body}",
        encoding="utf-8",
    )
    wrapper.chmod(stat.S_IRWXU | stat.S_IRGRP | stat.S_IXGRP | stat.S_IROTH | stat.S_IXOTH)
    return wrapper


def test_stripped_stdio_env_excludes_dev_paths_and_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    acceptance = _load_release_acceptance()
    home = tmp_path / "home"
    ws = tmp_path / "workspace"
    dev_path = os.pathsep.join(
        [
            str(ROOT / ".venv" / "bin"),
            str(tmp_path / "uv" / "bin"),
            str(tmp_path / "node" / "bin"),
            str(ROOT),
            "/usr/bin",
            "/bin",
        ]
    )
    monkeypatch.setenv("PATH", dev_path)
    monkeypatch.setenv("PYTHONPATH", str(ROOT / "src"))
    monkeypatch.setenv("VIRTUAL_ENV", str(ROOT / ".venv"))
    secret_vars = (
        "OPENALEX_API_KEY",
        "CONSENSUS_API_KEY",
        "XAI_API_KEY",
        "GEMINI_API_KEY",
        "OPENROUTER_API_KEY",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "TYPESAFE_API_KEY",
        "ESSAY_WRITER_UNPAYWALL_EMAIL",
        "GOOGLE_CLOUD_PROJECT",
        "CLOUDSDK_CONFIG",
        "ESSAY_WRITER_DECISION_MODEL",
        "ESSAY_WRITER_DECISION_PROVIDER",
        "GH_TOKEN",
        "GITHUB_TOKEN",
        "ACTIONS_ID_TOKEN_REQUEST_TOKEN",
        "ACTIONS_ID_TOKEN_REQUEST_URL",
        "ACTIONS_RUNTIME_TOKEN",
        "ACTIONS_RUNTIME_URL",
    )
    for key in secret_vars:
        monkeypatch.setenv(key, "sentinel-value")

    env = acceptance.stripped_stdio_env(home, ws)
    assert env["HOME"] == str(home)
    assert env["ESSAY_WRITER_ROOT"] == str(ws)
    assert env["ESSAY_WRITER_RESOLVERS"] == "off"
    assert env["PYTHONUTF8"] == "1"
    for forbidden in ("PYTHONPATH", "VIRTUAL_ENV", *secret_vars):
        assert forbidden not in env
    if os.name == "nt":
        assert ".venv" not in env["PATH"]
        assert "uv" not in env["PATH"].lower()
        assert "node" not in env["PATH"].lower()
        assert env["USERPROFILE"] == str(home)
        assert env["APPDATA"] == str(home / "AppData" / "Roaming")
        assert env["LOCALAPPDATA"] == str(home / "AppData" / "Local")
    else:
        assert env["PATH"] == "/usr/bin:/bin"

    monkeypatch.setattr(acceptance.os, "name", "nt")
    monkeypatch.setenv("SystemRoot", r"C:\Windows")
    win_env = acceptance.stripped_stdio_env(home, ws)
    assert win_env["PATH"] == r"C:\Windows\System32;C:\Windows"
    assert win_env["SYSTEMROOT"] == r"C:\Windows"
    assert win_env["WINDIR"] == r"C:\Windows"
    assert win_env["USERPROFILE"] == str(home)
    assert "PYTHONPATH" not in win_env
    assert "VIRTUAL_ENV" not in win_env
    assert "OPENROUTER_API_KEY" not in win_env
    assert "GH_TOKEN" not in win_env


def test_resolve_console_command_fails_closed_when_missing_and_resolves_when_present(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    acceptance = _load_release_acceptance()
    bin_dir = tmp_path / "venv" / ("Scripts" if os.name == "nt" else "bin")
    bin_dir.mkdir(parents=True)
    fake_python = bin_dir / ("python.exe" if os.name == "nt" else "python")
    fake_python.write_text("", encoding="utf-8")
    monkeypatch.setattr(acceptance.sys, "executable", str(fake_python))

    with pytest.raises(SystemExit) as missing_exc:
        acceptance.resolve_console_command()
    assert missing_exc.value.code == 1

    script_name = "essay-writer.exe" if os.name == "nt" else "essay-writer"
    console_script = bin_dir / script_name
    console_script.write_text("#!/bin/sh\n", encoding="utf-8")
    if os.name != "nt":
        console_script.chmod(0o755)

    assert acceptance.resolve_console_command() == (str(console_script), [])
    assert acceptance.resolve_console_command(reviewer=True) == (
        str(console_script),
        ["--reviewer"],
    )


def test_pip_install_uses_hashed_lockfiles_no_upgrade_and_strips_ci_credentials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    acceptance = _load_release_acceptance()
    fake_repo = tmp_path / "repo"
    fake_repo.mkdir()
    req_build = fake_repo / "requirements-build.txt"
    req_runtime = fake_repo / "requirements-runtime.txt"
    req_build.write_text("setuptools==84.2.1\n", encoding="utf-8")
    req_runtime.write_text("mcp==2.3.0\n", encoding="utf-8")
    artifact = tmp_path / "essay_writer-1.2.3-py3-none-any.whl"
    artifact.write_bytes(b"wheel")
    fake_py = tmp_path / "venv" / "python"

    ci_creds = (
        "GH_TOKEN",
        "GITHUB_TOKEN",
        "ACTIONS_ID_TOKEN_REQUEST_TOKEN",
        "ACTIONS_ID_TOKEN_REQUEST_URL",
        "ACTIONS_RUNTIME_TOKEN",
        "ACTIONS_RUNTIME_URL",
    )
    for key in ci_creds:
        monkeypatch.setenv(key, f"secret-{key}")

    calls: list[tuple[list[str], dict[str, str]]] = []

    def fake_run(
        argv: list[str], *, env: dict[str, str] | None = None, **kwargs: Any
    ) -> subprocess.CompletedProcess[str]:
        assert env is not None
        calls.append((list(argv), dict(env)))
        if "--health" in argv:
            return subprocess.CompletedProcess(argv, 0, stdout='{"version": "1.2.3"}\n', stderr="")
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    monkeypatch.setattr(acceptance.subprocess, "run", fake_run)
    acceptance.pip_install(fake_py, artifact, root=fake_repo)
    assert len(calls) == 2
    assert calls[0][0] == [
        str(fake_py),
        "-m",
        "pip",
        "install",
        "--require-hashes",
        "-r",
        str(req_build),
        "-r",
        str(req_runtime),
    ]
    assert calls[1][0] == [
        str(fake_py),
        "-m",
        "pip",
        "install",
        "--no-deps",
        "--no-build-isolation",
        str(artifact),
    ]
    for argv, call_env in calls:
        assert "--upgrade" not in argv
        for cred in ci_creds:
            assert cred not in call_env

    calls.clear()
    assert acceptance.health_version(fake_py, "1.2.3") == "1.2.3"
    acceptance.run_probe(fake_py, version="1.2.3", fixtures=tmp_path / "fx", work=tmp_path / "work")
    assert len(calls) == 2
    for _argv, call_env in calls:
        for cred in ci_creds:
            assert cred not in call_env

    req_runtime.unlink()
    with pytest.raises(SystemExit) as missing_lock_exc:
        acceptance.pip_install(fake_py, artifact, root=fake_repo)
    assert missing_lock_exc.value.code == 1


def test_verify_desktop_compat_accepts_valid_manifest_and_fails_closed(tmp_path: Path) -> None:
    acceptance = _load_release_acceptance()

    valid_dir = tmp_path / "valid"
    valid_dir.mkdir()
    wheel, hashes = _write_compat_fixture(valid_dir, version="1.2.3")
    verified = acceptance.verify_desktop_compat(valid_dir, wheel, "1.2.3", hashes)
    assert verified is not None
    assert verified["core_version"] == "1.2.3"
    assert verified["wheel_filename"] == wheel.name
    assert verified["wheel_sha256"] == hashes[wheel.name]

    assert (
        acceptance.verify_desktop_compat(
            valid_dir, wheel, "1.2.3", {wheel.name: hashes[wheel.name]}
        )
        is None
    )

    bad_cases: list[tuple[str, dict[str, Any]]] = [
        ("bad-sha", {"wheel_sha256": "0" * 64}),
        ("bad-wheel-name", {"wheel_filename": "essay_writer-9.9.9-py3-none-any.whl"}),
        ("bad-version", {"core_version": "1.2.2"}),
        ("bad-schema-int", {"schema_version": 2}),
        ("bad-schema-bool", {"schema_version": True}),
        ("bad-schema-float", {"schema_version": 1.0}),
        ("bad-inputs", {"inputs": {"mcp_schemas_sha256": "not-a-sha"}}),
    ]
    for label, override in bad_cases:
        case_dir = tmp_path / label
        case_dir.mkdir()
        case_wheel, case_hashes = _write_compat_fixture(
            case_dir, version="1.2.3", manifest_override=override
        )
        with pytest.raises(SystemExit) as exc_info:
            acceptance.verify_desktop_compat(case_dir, case_wheel, "1.2.3", case_hashes)
        assert exc_info.value.code == 1, label

    tampered_dir = tmp_path / "tampered"
    tampered_dir.mkdir()
    t_wheel, t_hashes = _write_compat_fixture(tampered_dir, version="1.2.3")
    t_hashes["desktop-compat.json"] = "f" * 64
    with pytest.raises(SystemExit) as tamper_exc:
        acceptance.verify_desktop_compat(tampered_dir, t_wheel, "1.2.3", t_hashes)
    assert tamper_exc.value.code == 1

    missing_wheel_hash_dir = tmp_path / "missing-wheel-hash"
    missing_wheel_hash_dir.mkdir()
    mw_wheel, mw_hashes = _write_compat_fixture(missing_wheel_hash_dir, version="1.2.3")
    del mw_hashes[mw_wheel.name]
    with pytest.raises(SystemExit) as missing_wheel_exc:
        acceptance.verify_desktop_compat(missing_wheel_hash_dir, mw_wheel, "1.2.3", mw_hashes)
    assert missing_wheel_exc.value.code == 1

    malformed_dir = tmp_path / "malformed"
    malformed_dir.mkdir()
    mal_wheel, mal_hashes = _write_compat_fixture(malformed_dir, version="1.2.3")
    bad_json = b"{not valid json\n"
    (malformed_dir / "desktop-compat.json").write_bytes(bad_json)
    mal_hashes["desktop-compat.json"] = hashlib.sha256(bad_json).hexdigest()
    with pytest.raises(SystemExit) as mal_exc:
        acceptance.verify_desktop_compat(malformed_dir, mal_wheel, "1.2.3", mal_hashes)
    assert mal_exc.value.code == 1

    if os.name != "nt":
        sym_dir = tmp_path / "symlink-case"
        sym_dir.mkdir()
        s_wheel, s_hashes = _write_compat_fixture(sym_dir, version="1.2.3")
        outside = tmp_path / "outside-compat.json"
        outside.write_bytes((sym_dir / "desktop-compat.json").read_bytes())
        (sym_dir / "desktop-compat.json").unlink()
        (sym_dir / "desktop-compat.json").symlink_to(outside)
        with pytest.raises(SystemExit) as sym_exc:
            acceptance.verify_desktop_compat(sym_dir, s_wheel, "1.2.3", s_hashes)
        assert sym_exc.value.code == 1

        sym_assets = tmp_path / "symlink-assets-dir"
        sym_assets.symlink_to(valid_dir)
        with pytest.raises(SystemExit) as sym_dir_exc:
            acceptance.verify_desktop_compat(sym_assets, wheel, "1.2.3", hashes)
        assert sym_dir_exc.value.code == 1


def test_probe_main_runs_live_stdio_under_stripped_path_with_clean_eof_and_reopen(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    acceptance = _load_release_acceptance()
    scripts_dir = Path(sys.executable).parent
    installed_names = ("essay-writer.exe", "essay-writer") if os.name == "nt" else ("essay-writer",)
    has_installed_script = any((scripts_dir / name).is_file() for name in installed_names)
    if not has_installed_script:
        wrapper = _stage_console_wrapper(tmp_path / "bin-wrapper")
        monkeypatch.setattr(
            acceptance,
            "resolve_console_command",
            lambda *, reviewer=False: (str(wrapper), ["--reviewer"] if reviewer else []),
        )
    else:
        command, args = acceptance.resolve_console_command()
        assert Path(command).name.startswith("essay-writer")
        assert args == []

    src = str(ROOT / "src")
    existing = os.environ.get("PYTHONPATH", "")
    monkeypatch.setenv("PYTHONPATH", f"{src}{os.pathsep}{existing}" if existing else src)

    fixtures = ROOT / "tests" / "fixtures" / "state" / "0.9.19"
    probe_ws = workspace / "probe"
    rc = acceptance.probe_main("1.2.3", fixtures, probe_ws)
    assert rc == 0

    seq_dir = probe_ws / "Essay-writer" / "MOD1004AA" / "versions" / "1"
    assert (seq_dir / "sequence.db").is_file()
    assert list(seq_dir.glob("sequence.db-*")) == []


def test_wheel_smoke_main_runs_package_eof_and_restart_checks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    acceptance = _load_release_acceptance()
    scripts_dir = Path(sys.executable).parent
    installed_names = ("essay-writer.exe", "essay-writer") if os.name == "nt" else ("essay-writer",)
    if not any((scripts_dir / name).is_file() for name in installed_names):
        wrapper = _stage_console_wrapper(tmp_path / "wheel-smoke-wrapper")
        monkeypatch.setattr(
            acceptance,
            "resolve_console_command",
            lambda *, reviewer=False: (str(wrapper), ["--reviewer"] if reviewer else []),
        )
    assert acceptance.wheel_smoke_main(allow_editable_checkout=True) == 0


def test_workflows_and_threat_model_wire_shared_wheel_smoke_and_hardened_release_gates() -> None:
    ci_text = CI_WORKFLOW.read_text(encoding="utf-8")
    changes_job = _job_block(ci_text, "changes")
    for trigger_path in (
        "tools/release_acceptance.py",
        "tests/test_vnext_stdio_e2e.py",
        ".github/workflows/ci.yml",
    ):
        assert trigger_path in changes_job

    artifacts_job = _job_block(ci_text, "artifacts")
    linux_smoke = _step_block(artifacts_job, "Install the wheel into a clean virtualenv")
    assert "tools/release_acceptance.py" in linux_smoke
    assert "--wheel-smoke" in linux_smoke
    assert "continue-on-error: true" not in linux_smoke

    windows_job = _job_block(ci_text, "test-windows")
    win_smoke = _step_block(windows_job, "Build and smoke-test Windows wheel (live stdio MCP)")
    assert "release_acceptance.py" in win_smoke
    assert "--wheel-smoke" in win_smoke
    assert "continue-on-error: true" not in win_smoke

    release_text = RELEASE_WORKFLOW.read_text(encoding="utf-8")
    release_job = _job_block(release_text, "release")
    prep_step = _step_block(
        release_job, "Prepare packaging files for tags cut before this workflow"
    )
    assert "fetch_from_default requirements-runtime.txt" in prep_step

    accept_step_name = "Run release acceptance on built wheel, sdist, and desktop-compat.json"
    accept_step = _step_block(release_job, accept_step_name)
    assert 'python tools/release_acceptance.py --assets-dir dist --tag "${TAG}"' in accept_step
    assert 'GH_TOKEN: ""' in accept_step
    assert "continue-on-error: true" not in accept_step
    assert _step_index(release_job, accept_step_name) < _step_index(
        release_job, "Upload the build artifacts to the release"
    )
    assert _step_index(release_job, accept_step_name) < _step_index(
        release_job, "Sign the build artifacts with Sigstore"
    )

    ui_browser_step_name = "Run Companion UI browser checks"
    ui_browser_step = _step_block(release_job, ui_browser_step_name)
    assert 'ESSAY_WRITER_REQUIRE_UI_BROWSER: "1"' in ui_browser_step
    assert 'GH_TOKEN: ""' in ui_browser_step
    assert "google-chrome" in ui_browser_step
    assert "node ui/sources/browser_test.mjs" in ui_browser_step
    assert "continue-on-error: true" not in ui_browser_step
    assert _step_index(release_job, ui_browser_step_name) < _step_index(
        release_job, "Upload the build artifacts to the release"
    )
    assert _step_index(release_job, ui_browser_step_name) < _step_index(
        release_job, "Sign the build artifacts with Sigstore"
    )

    threat_text = THREAT_MODEL.read_text(encoding="utf-8")
    s8_block = threat_text.split("### S8 ", 1)[1].split("## Global invariants", 1)[0]
    assert "`tools/release_acceptance.py`" in s8_block
    assert "`ui/sources/browser_test.mjs`" in s8_block
