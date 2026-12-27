from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools" / "release_acceptance.py"
CI_WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
RELEASE_WORKFLOW = ROOT / ".github" / "workflows" / "release.yml"


def _load_release_acceptance() -> Any:
    spec = importlib.util.spec_from_file_location("release_acceptance_probe_mod", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _job_block(workflow: str, name: str) -> str:
    match = re.search(rf"(?m)^  {re.escape(name)}:\s*$", workflow)
    assert match, f"missing job {name}"
    following = re.compile(r"(?m)^  [A-Za-z0-9_-]+:\s*$").search(workflow, match.end())
    return workflow[match.start() : following.start() if following else len(workflow)]


def _step_block(job: str, name: str) -> str:
    starts = list(re.finditer(r"(?m)^      - name: (.+)$", job))
    for index, match in enumerate(starts):
        if match.group(1).strip() == name:
            end = starts[index + 1].start() if index + 1 < len(starts) else len(job)
            return job[match.start() : end]
    raise AssertionError(f"missing step {name!r}")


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


def test_probe_main_runs_live_stdio_under_stripped_path_with_clean_eof_and_reopen(
    workspace: Path,
) -> None:
    acceptance = _load_release_acceptance()
    command, args = acceptance.resolve_console_command()
    if Path(sys.executable).parent.joinpath("essay-writer").is_file():
        assert Path(command).name.startswith("essay-writer")
        assert args == []

    fixtures = ROOT / "tests" / "fixtures" / "state" / "0.9.19"
    probe_ws = workspace / "probe"
    rc = acceptance.probe_main("1.2.3", fixtures, probe_ws)
    assert rc == 0

    seq_dir = probe_ws / "Essay-writer" / "MOD1004AA" / "versions" / "1"
    assert (seq_dir / "sequence.db").is_file()
    assert list(seq_dir.glob("sequence.db-*")) == []


def test_workflows_wire_stripped_path_wheel_smoke_and_auto_release_acceptance() -> None:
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
    assert 'smoke_env["PATH"] = "/usr/bin:/bin"' in linux_smoke
    assert "VIRTUAL_ENV" not in linux_smoke
    assert '"SMK1001"' in linux_smoke
    assert '"action": "resume"' in linux_smoke
    assert "sequence.db-*" in linux_smoke
    assert "subprocess.Popen" in linux_smoke
    assert "ProcessLookupError" in linux_smoke

    windows_job = _job_block(ci_text, "test-windows")
    win_smoke = _step_block(windows_job, "Build and smoke-test Windows wheel (live stdio MCP)")
    assert "essay-writer.exe" in win_smoke
    assert "System32" in win_smoke
    assert "VIRTUAL_ENV" not in win_smoke
    assert '"SMK1001"' in win_smoke
    assert '"action": "resume"' in win_smoke
    assert "sequence.db-*" in win_smoke
    assert "subprocess.Popen" in win_smoke

    release_text = RELEASE_WORKFLOW.read_text(encoding="utf-8")
    release_job = _job_block(release_text, "release")
    accept_step_name = "Run release acceptance on built wheel, sdist, and desktop-compat.json"
    accept_step = _step_block(release_job, accept_step_name)
    assert 'python tools/release_acceptance.py --assets-dir dist --tag "${TAG}"' in accept_step
    assert _step_index(release_job, accept_step_name) < _step_index(
        release_job, "Upload the build artifacts to the release"
    )
    assert _step_index(release_job, accept_step_name) < _step_index(
        release_job, "Sign the build artifacts with Sigstore"
    )
    ui_browser_step_name = "Run Companion UI browser checks"
    ui_browser_step = _step_block(release_job, ui_browser_step_name)
    assert 'ESSAY_WRITER_REQUIRE_UI_BROWSER: "1"' in ui_browser_step
    assert "google-chrome" in ui_browser_step
    assert "node ui/sources/browser_test.mjs" in ui_browser_step
    assert _step_index(release_job, ui_browser_step_name) < _step_index(
        release_job, "Upload the build artifacts to the release"
    )
    assert _step_index(release_job, ui_browser_step_name) < _step_index(
        release_job, "Sign the build artifacts with Sigstore"
    )
