"""Guards for the shared Python version policy.

The policy lives in the public python-mcp-bootstrap repository
(``docs/version-policy.md``): the floor is the 3.12 line, CI runs the lines
3.12-3.15, resolves the latest patch in each line, and prints it; the committed
``.python-version`` names the 3.15 line, and the release build keeps its exact
3.12.13 pin. These checks pin the policy files and the vendored release on
purpose: a change to any of them is a policy change and should be reviewed.
"""

from __future__ import annotations

import hashlib
import json
import re
import tomllib
from pathlib import Path

import pytest
from packaging.utils import canonicalize_name

ROOT = Path(__file__).resolve().parents[1]
CI = ROOT / ".github" / "workflows" / "ci.yml"
OSV_SCANNER = ROOT / ".github" / "workflows" / "osv-scanner.yml"
RELEASE = ROOT / ".github" / "workflows" / "release.yml"
VENDOR = ROOT / "src" / "essay_writer" / "_vendor"


def _job(workflow: str, name: str) -> str:
    """Text of one top-level job block in a GitHub workflow file."""
    match = re.search(rf"(?m)^  {re.escape(name)}:\s*$", workflow)
    assert match, f"no {name} job"
    following = re.compile(r"(?m)^  [A-Za-z0-9_-]+:\s*$").search(workflow, match.end())
    end = following.start() if following else len(workflow)
    return workflow[match.start() : end]


def _matrix_versions(job: str) -> list[str]:
    match = re.search(r"(?m)^\s*matrix:\s*$\n(?:\s*#.*\n)*\s*python-version:\s*\[(.*?)\]", job)
    assert match, "no Python matrix"
    return [item.strip().strip("\"'") for item in match.group(1).split(",")]


def test_ci_matrix_uses_version_lines() -> None:
    workflow = CI.read_text(encoding="utf-8")
    job = _job(workflow, "test")
    assert _matrix_versions(job) == ["3.12", "3.13", "3.14", "3.15"]
    # check-latest resolves the newest patch in each line; python -VV prints it.
    assert "check-latest: true" in job
    assert "python -VV" in job
    # Patch pins belong in neither the matrix nor the workflow.
    assert "3.12.13" not in workflow


def test_coverage_is_measured_on_the_3_15_line() -> None:
    job = _job(CI.read_text(encoding="utf-8"), "test")
    assert "if: matrix.python-version == '3.15'" in job
    assert "if: matrix.python-version != '3.15'" in job
    assert "--cov-fail-under=83" in job


def test_lint_job_runs_static_checks_in_parallel_on_3_12() -> None:
    lint = _job(CI.read_text(encoding="utf-8"), "lint")
    assert "name: Static checks" in lint
    assert "runs-on: ubuntu-24.04" in lint
    assert "needs:" not in lint
    assert 'python-version: "3.12"' in lint
    assert "check-latest: true" in lint
    for expected in (
        "python -m ruff check src tests tools",
        "python -m ruff format --check --force-exclude src tests tools",
        "python -m mypy src",
        "python tools/check_compartments.py",
        "python tools/check_file_sizes.py",
        "python tools/check_duplicates.py",
        "python tools/check_dead_code.py",
        "python tools/check_complexity.py",
        "python tools/pin_audit.py --max-pins 18",
        "python tools/check_tautological_tests.py",
    ):
        assert expected in lint, expected


def test_macos_job_runs_the_3_15_line() -> None:
    job = _job(CI.read_text(encoding="utf-8"), "test-macos")
    assert 'python-version: "3.15"' in job
    assert "check-latest: true" in job


def test_windows_job_runs_the_3_15_line_on_non_docs_prs() -> None:
    workflow = CI.read_text(encoding="utf-8")
    changes = _job(workflow, "changes")
    windows = _job(workflow, "test-windows")
    assert "runs-on: windows-latest" in windows
    assert 'python-version: "3.15"' in windows
    assert "check-latest: true" in windows
    assert "needs: changes" in windows
    assert "github.event_name != 'pull_request'" in windows
    assert "needs.changes.outputs.windows == 'true'" in windows
    assert "needs.changes.result != 'success'" in windows
    assert "windows=true" in changes
    assert "windows=false" in changes
    assert "python -m pytest" in windows
    assert "PYTHONUTF8" in windows
    assert "shard: [1, 2, 3, 4]" in windows
    assert 'SHARD_TOTAL: "4"' in windows
    assert "if: matrix.shard == 1" in windows
    assert "if: matrix.shard == 4" in windows
    standalone_match = re.search(
        r"(?ms)^      - name: Pytest \(standalone packages\)\n(.*?)(?=^      - name: )",
        windows,
    )
    assert standalone_match is not None
    standalone_step = standalone_match.group(1)
    assert "-n 4" in standalone_step
    assert "--dist=worksteal" in standalone_step


def test_pull_requests_run_macos_only_for_a_sensitive_path() -> None:
    workflow = CI.read_text(encoding="utf-8")
    changes = _job(workflow, "changes")
    macos = _job(workflow, "test-macos")
    artifacts = _job(workflow, "artifacts")
    assert "runs-on: ubuntu-24.04" in changes
    assert "github.event_name" in changes
    assert "macos=true" in changes
    # The path decision and the job guard name the same sensitive files.
    for path in (
        "src/essay_writer/install/mac_handoff.py",
        "src/essay_writer/mcp/server_vnext.py",
        "src/essay_writer/word/render.py",
        "src/essay_writer/workspace/paths.py",
        "src/essay_writer/workspace/durable.py",
        "src/essay_writer/install/setup.py",
        "src/essay_writer/server.py",
        "pyproject.toml",
        "MANIFEST.in",
        "requirements*.txt",
        ".github/workflows/*",
        "tests/test_*mac*.py",
        "tests/test_*first_run*.py",
        "tests/test_*word*.py",
        "tests/test_*path*.py",
    ):
        assert path in changes, path
    assert "needs: changes" in macos
    assert "github.event_name != 'pull_request'" not in macos
    assert "github.event_name == 'workflow_dispatch'" in macos
    assert "github.event_name == 'pull_request'" in macos
    assert "needs.changes.outputs.macos == 'true'" in macos
    assert "needs.changes.result != 'success'" in macos
    assert "artifacts=true" in changes
    for path in (
        "tools/normalize_sdist.py",
        "tools/reproducible_build.py",
        "docs/*",
        "src/essay_writer/prompts/*",
    ):
        assert path in changes, path
    assert "needs: changes" in artifacts
    assert "needs.changes.outputs.artifacts == 'true'" in artifacts
    assert "needs.changes.result != 'success'" in artifacts
    test = _job(workflow, "test")
    assert "needs: changes" in test
    assert "docs_only=false" in changes
    assert "README.md" in changes
    assert "HISTORY.md" in changes
    assert "python -m pytest -q -m contract" in test
    assert "needs.changes.outputs.docs_only != 'true'" in test
    assert "needs.changes.outputs.docs_only == 'true'" in test


def _pinned_requirements(path: Path) -> list[tuple[str, str]]:
    pinned: list[tuple[str, str]] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", "--")):
            continue
        match = re.match(r"^([A-Za-z0-9_.-]+)==([^\s;\\]+)", line)
        if match:
            pinned.append((canonicalize_name(match.group(1)), match.group(2)))
    return pinned


@pytest.mark.contract
def test_requirements_lockfiles_match_uv_lock() -> None:
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    resolved = {canonicalize_name(pkg["name"]): pkg["version"] for pkg in lock["package"]}
    for filename in ("requirements-runtime.txt", "requirements-ci.txt"):
        mismatches = [
            (name, version, resolved.get(name))
            for name, version in _pinned_requirements(ROOT / filename)
            if resolved.get(name) != version
        ]
        assert not mismatches, f"{filename} drifted from uv.lock: {mismatches}"


@pytest.mark.contract
def test_osv_scanner_splits_blocking_runtime_and_advisory_dev_ui() -> None:
    workflow = OSV_SCANNER.read_text(encoding="utf-8")
    push_block = workflow.split("  pull_request:", maxsplit=1)[0]
    pr_block = workflow.split("  pull_request:", maxsplit=1)[1].split("  schedule:", maxsplit=1)[0]
    assert '"ui/sources/package-lock.json"' in push_block
    assert "paths:" not in pr_block

    runtime_job = _job(workflow, "scan-runtime")
    assert "security-events: write" in runtime_job
    assert "--lockfile=requirements-runtime.txt" in runtime_job
    assert "fail-on-vuln: true" in runtime_job
    assert "upload-sarif: false" in runtime_job

    advisory_job = _job(workflow, "scan-dev-and-ui")
    assert "security-events: write" in advisory_job
    for lockfile in (
        "--lockfile=uv.lock",
        "--lockfile=requirements-ci.txt",
        "--lockfile=requirements-build.txt",
        "--lockfile=ui/sources/package-lock.json",
    ):
        assert lockfile in advisory_job, lockfile
    assert "fail-on-vuln: false" in advisory_job
    assert "upload-sarif: true" in advisory_job


def test_artifact_job_builds_on_the_3_12_line() -> None:
    job = _job(CI.read_text(encoding="utf-8"), "artifacts")
    assert 'python-version: "3.12"' in job
    assert "check-latest: true" in job


def test_release_build_keeps_the_exact_3_12_13_pin() -> None:
    release = RELEASE.read_text(encoding="utf-8")
    assert 'python-version: "3.12.13"' in release


def test_committed_python_version_names_the_3_15_line() -> None:
    assert (ROOT / ".python-version").read_text(encoding="utf-8").strip() == "3.15"


def test_package_floor_is_3_12() -> None:
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    requires_python = pyproject["project"]["requires-python"]
    assert requires_python == ">=3.12"

    from essay_writer._vendor import python_mcp_bootstrap as core
    from essay_writer.install import python_bootstrap as boot

    assert boot.REQUIRED == (3, 12, 0)
    assert boot.REQUIRED >= (3, 12, 0)
    # The vendored core carries the same floor as the package.
    assert core.REQUIRED == boot.REQUIRED


def test_vendored_core_is_the_released_0_5_1() -> None:
    manifest = json.loads((VENDOR / "VENDOR.json").read_text(encoding="utf-8"))
    digest = hashlib.sha256((VENDOR / "python_mcp_bootstrap.py").read_bytes()).hexdigest()
    assert manifest["name"] == "python-mcp-bootstrap"
    assert manifest["version"] == "0.5.1"
    assert manifest["tag"] == "v0.5.1"
    assert manifest["commit"].startswith("bbde0b9")
    assert manifest["sha256"] == digest
    assert "local_patch" not in manifest
    expected_files = {
        "bootstrap.sh",
        "bootstrap.ps1",
        "src/essay_writer/_vendor/python_mcp_bootstrap.py",
    }
    assert set(manifest["files"]) == expected_files
    for rel, recorded_sha in manifest["files"].items():
        path = ROOT / rel
        assert path.is_file(), rel
        assert hashlib.sha256(path.read_bytes()).hexdigest() == recorded_sha, rel
