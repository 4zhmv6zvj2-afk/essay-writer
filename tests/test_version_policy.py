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
from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.utils import canonicalize_name
from packaging.version import Version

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


def _parse_declared_specs(
    entries: list[str], *, source: str
) -> tuple[dict[tuple[str, str], SpecifierSet], list[str]]:
    specs: dict[tuple[str, str], SpecifierSet] = {}
    errors: list[str] = []
    for raw in entries:
        req = Requirement(raw)
        key = (canonicalize_name(req.name), str(req.marker) if req.marker else "")
        if key in specs:
            errors.append(f"{source} declares {req.name} more than once")
        specs[key] = req.specifier
    return specs, errors


def _parse_requirements_in(
    path: Path,
) -> tuple[dict[tuple[str, str], SpecifierSet], list[str]]:
    entries: list[str] = []
    errors: list[str] = []
    for lineno, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith("-"):
            errors.append(f"{path.name}:{lineno} has unexpected option line: {line}")
            continue
        entries.append(line)
    specs, dup_errors = _parse_declared_specs(entries, source=path.name)
    return specs, [*errors, *dup_errors]


def _check_spec_map(
    label: str,
    expected: dict[tuple[str, str], SpecifierSet],
    actual: dict[tuple[str, str], SpecifierSet],
) -> list[str]:
    errors: list[str] = []
    for key, spec in sorted(expected.items()):
        if key not in actual:
            errors.append(f"{label} is missing {key[0]}{spec}")
        elif actual[key] != spec:
            errors.append(f"{label} has {key[0]}{actual[key]}, expected {key[0]}{spec}")
    for key, spec in sorted(actual.items()):
        if key not in expected:
            errors.append(f"{label} has unexpected {key[0]}{spec}")
    return errors


def _check_lockfile_pins(
    filename: str,
    pinned: list[tuple[str, str]],
    resolved: dict[str, str],
    required_specs: dict[tuple[str, str], SpecifierSet],
) -> list[str]:
    errors: list[str] = []
    pinned_map = dict(pinned)
    mismatches = [
        (name, version, resolved.get(name))
        for name, version in pinned
        if resolved.get(name) != version
    ]
    if mismatches:
        errors.append(f"{filename} drifted from uv.lock: {mismatches}")
    for (name, _marker), spec in sorted(required_specs.items()):
        version = pinned_map.get(name)
        if version is None:
            errors.append(f"{filename} is missing declared dependency {name}{spec}")
        elif Version(version) not in spec:
            errors.append(f"{filename} pins {name}=={version}, which does not satisfy {spec}")
    return errors


def _project_lock_specs(
    lock: dict[str, object], project_name: str
) -> tuple[
    dict[str, dict[tuple[str, str], SpecifierSet]] | None,
    list[str],
]:
    packages = lock.get("package")
    if not isinstance(packages, list):
        return None, ["uv.lock is missing [[package]] entries"]
    project_entry = next(
        (
            pkg
            for pkg in packages
            if isinstance(pkg, dict) and canonicalize_name(str(pkg.get("name", ""))) == project_name
        ),
        None,
    )
    if project_entry is None:
        return None, [f"uv.lock has no {project_name} package entry"]
    metadata = project_entry.get("metadata")
    requires_dist = metadata.get("requires-dist") if isinstance(metadata, dict) else None
    if not isinstance(requires_dist, list):
        return None, [f"uv.lock {project_name} entry is missing metadata.requires-dist"]

    by_group: dict[str, dict[tuple[str, str], SpecifierSet]] = {"": {}}
    errors: list[str] = []
    for item in requires_dist:
        if not isinstance(item, dict) or "name" not in item:
            errors.append(f"uv.lock {project_name} has invalid requires-dist entry: {item!r}")
            continue
        name = canonicalize_name(str(item["name"]))
        spec = SpecifierSet(str(item.get("specifier", "")))
        marker = str(item.get("marker", "")).strip()
        extra_match = re.fullmatch(r"extra\s*==\s*['\"]([^'\"]+)['\"]", marker)
        if extra_match:
            group = extra_match.group(1)
            key = (name, "")
        else:
            group = ""
            key = (name, marker)
        bucket = by_group.setdefault(group, {})
        if key in bucket:
            errors.append(f"uv.lock {project_name} declares {name} more than once in {group!r}")
        bucket[key] = spec
    return by_group, errors


def lockfile_sync_errors(root: Path) -> list[str]:
    """Check pyproject.toml, requirements-runtime.in, uv.lock, and requirements*.txt agree."""
    errors: list[str] = []
    pyproject = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    project = pyproject["project"]
    project_name = canonicalize_name(project["name"])

    runtime_specs, rt_err = _parse_declared_specs(
        project.get("dependencies", []), source="pyproject.toml [project].dependencies"
    )
    errors.extend(rt_err)

    in_specs, in_err = _parse_requirements_in(root / "requirements-runtime.in")
    errors.extend(in_err)
    errors.extend(
        _check_spec_map(
            "requirements-runtime.in vs pyproject.toml [project].dependencies",
            runtime_specs,
            in_specs,
        )
    )

    extras_specs: dict[str, dict[tuple[str, str], SpecifierSet]] = {}
    for extra_name, entries in project.get("optional-dependencies", {}).items():
        parsed, extra_err = _parse_declared_specs(
            entries, source=f"pyproject.toml [project.optional-dependencies].{extra_name}"
        )
        errors.extend(extra_err)
        extras_specs[extra_name] = parsed

    lock = tomllib.loads((root / "uv.lock").read_text(encoding="utf-8"))
    lock_groups, lock_err = _project_lock_specs(lock, project_name)
    errors.extend(lock_err)
    packages = lock.get("package", [])
    resolved = (
        {
            canonicalize_name(pkg["name"]): pkg["version"]
            for pkg in packages
            if isinstance(pkg, dict)
        }
        if isinstance(packages, list)
        else {}
    )

    if lock_groups is not None:
        errors.extend(
            _check_spec_map(
                "uv.lock metadata.requires-dist (runtime) vs pyproject.toml",
                runtime_specs,
                lock_groups.get("", {}),
            )
        )
        all_extras = sorted(set(extras_specs) | (set(lock_groups) - {""}))
        for extra_name in all_extras:
            errors.extend(
                _check_spec_map(
                    f"uv.lock metadata.requires-dist ({extra_name}) vs pyproject.toml",
                    extras_specs.get(extra_name, {}),
                    lock_groups.get(extra_name, {}),
                )
            )

    all_declared = dict(runtime_specs)
    for extra_name, extra_map in extras_specs.items():
        for (name, marker), spec in extra_map.items():
            all_declared[(name, marker or f"extra == '{extra_name}'")] = spec

    for (name, _marker), spec in sorted(all_declared.items()):
        version = resolved.get(name)
        if version is None:
            errors.append(f"uv.lock is missing resolved package for {name}{spec}")
        elif Version(version) not in spec:
            errors.append(f"uv.lock resolves {name}=={version}, which does not satisfy {spec}")

    runtime_pinned = _pinned_requirements(root / "requirements-runtime.txt")
    errors.extend(
        _check_lockfile_pins("requirements-runtime.txt", runtime_pinned, resolved, runtime_specs)
    )

    ci_required = dict(runtime_specs)
    for (name, marker), spec in extras_specs.get("dev", {}).items():
        ci_required[(name, marker or "extra == 'dev'")] = spec
    ci_pinned = _pinned_requirements(root / "requirements-ci.txt")
    errors.extend(_check_lockfile_pins("requirements-ci.txt", ci_pinned, resolved, ci_required))

    build_specs, build_err = _parse_declared_specs(
        pyproject.get("build-system", {}).get("requires", []),
        source="pyproject.toml [build-system].requires",
    )
    errors.extend(build_err)
    build_pinned = dict(_pinned_requirements(root / "requirements-build.txt"))
    for (name, _marker), spec in sorted(build_specs.items()):
        version = build_pinned.get(name)
        if version is None:
            errors.append(f"requirements-build.txt is missing {name}{spec}")
        elif Version(version) not in spec:
            errors.append(
                f"requirements-build.txt pins {name}=={version}, which does not satisfy {spec}"
            )
    return errors


_LOCKFILE_FIX_HINT = (
    "Regenerate lockfiles after editing pyproject.toml or requirements-runtime.in:\n"
    "  uv lock\n"
    "  uv pip compile --universal --generate-hashes --python-version 3.12 "
    "requirements-runtime.in -o requirements-runtime.txt\n"
    "  uv export --frozen --extra dev --no-emit-project --output-file requirements-ci.txt"
)


@pytest.mark.contract
def test_requirements_lockfiles_match_uv_lock() -> None:
    errors = lockfile_sync_errors(ROOT)
    assert not errors, (
        "Lockfile sync check failed:\n- " + "\n- ".join(errors) + "\n\n" + (_LOCKFILE_FIX_HINT)
    )


def _write_minimal_lockfile_repo(
    root: Path,
    *,
    mcp_declared: str = "2.3.0",
    mcp_in: str = "2.3.0",
    mcp_locked: str = "2.3.0",
    pytest_declared: str = ">=9.2.0",
    pytest_locked_spec: str = ">=9.2.0",
    pytest_resolved: str = "9.2.0",
    setuptools_declared: str = "84.2.1",
    setuptools_build: str = "84.2.1",
    runtime_txt: str | None = None,
    ci_txt: str | None = None,
    include_project_entry: bool = True,
) -> None:
    (root / "pyproject.toml").write_text(
        f"""
[project]
name = "essay-writer"
version = "0.1.0"
dependencies = ["mcp=={mcp_declared}"]

[project.optional-dependencies]
dev = ["pytest{pytest_declared}"]

[build-system]
requires = ["setuptools=={setuptools_declared}"]
""".lstrip(),
        encoding="utf-8",
    )
    (root / "requirements-runtime.in").write_text(f"mcp=={mcp_in}\n", encoding="utf-8")
    project_block = (
        f"""
[[package]]
name = "essay-writer"
version = "0.1.0"

[package.metadata]
requires-dist = [
  {{ name = "mcp", specifier = "=={mcp_locked}" }},
  {{ name = "pytest", marker = "extra == 'dev'", specifier = "{pytest_locked_spec}" }},
]
"""
        if include_project_entry
        else ""
    )
    (root / "uv.lock").write_text(
        f"""{project_block}
[[package]]
name = "mcp"
version = "{mcp_locked}"

[[package]]
name = "pytest"
version = "{pytest_resolved}"
""".lstrip(),
        encoding="utf-8",
    )
    (root / "requirements-runtime.txt").write_text(
        f"mcp=={mcp_locked}\n" if runtime_txt is None else runtime_txt, encoding="utf-8"
    )
    (root / "requirements-ci.txt").write_text(
        f"mcp=={mcp_locked}\npytest=={pytest_resolved}\n" if ci_txt is None else ci_txt,
        encoding="utf-8",
    )
    (root / "requirements-build.txt").write_text(
        f"setuptools=={setuptools_build}\n", encoding="utf-8"
    )


@pytest.mark.contract
def test_lockfile_sync_errors_catches_manifest_and_lockfile_drift(tmp_path: Path) -> None:
    _write_minimal_lockfile_repo(tmp_path)
    assert lockfile_sync_errors(tmp_path) == []

    # Reproduces Dependabot PR #908: pyproject.toml + .in bumped, lockfiles untouched.
    _write_minimal_lockfile_repo(tmp_path, mcp_declared="2.4.1", mcp_in="2.4.1", mcp_locked="2.3.0")
    errors = lockfile_sync_errors(tmp_path)
    assert any(
        "uv.lock metadata.requires-dist (runtime)" in e and "mcp==2.4.1" in e for e in errors
    )
    assert any("requirements-runtime.txt pins mcp==2.3.0" in e for e in errors)
    assert any("requirements-ci.txt pins mcp==2.3.0" in e for e in errors)

    # requirements-runtime.in diverges from pyproject.toml [project].dependencies.
    _write_minimal_lockfile_repo(tmp_path, mcp_declared="2.4.1", mcp_in="2.3.0")
    errors = lockfile_sync_errors(tmp_path)
    assert any(
        "requirements-runtime.in vs pyproject.toml" in e and "mcp==2.4.1" in e for e in errors
    )

    # Dev extra floor bumped in pyproject.toml without updating uv.lock / requirements-ci.txt.
    _write_minimal_lockfile_repo(tmp_path, pytest_declared=">=9.5.0", pytest_locked_spec=">=9.2.0")
    errors = lockfile_sync_errors(tmp_path)
    assert any("uv.lock metadata.requires-dist (dev)" in e and ">=9.5.0" in e for e in errors)
    assert any("requirements-ci.txt pins pytest==9.2.0" in e for e in errors)

    # Missing direct dependency in requirements-runtime.txt and requirements-ci.txt.
    _write_minimal_lockfile_repo(tmp_path, runtime_txt="", ci_txt="mcp==2.3.0\n")
    errors = lockfile_sync_errors(tmp_path)
    assert any(
        "requirements-runtime.txt is missing declared dependency mcp==2.3.0" in e for e in errors
    )
    assert any(
        "requirements-ci.txt is missing declared dependency pytest>=9.2.0" in e for e in errors
    )

    # Build-system requirement drifted from requirements-build.txt.
    _write_minimal_lockfile_repo(tmp_path, setuptools_declared="85.0.0", setuptools_build="84.2.1")
    errors = lockfile_sync_errors(tmp_path)
    assert any("requirements-build.txt pins setuptools==84.2.1" in e for e in errors)

    # Missing essay-writer entry in uv.lock.
    _write_minimal_lockfile_repo(tmp_path, include_project_entry=False)
    errors = lockfile_sync_errors(tmp_path)
    assert any("uv.lock has no essay-writer package entry" in e for e in errors)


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
