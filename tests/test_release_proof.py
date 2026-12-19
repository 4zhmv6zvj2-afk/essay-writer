"""Guards for the release-proof chain: pins, verify-after-sign, and reproduce.

The review of v0.6.3 found the "reproducible build" claim proved only inside one
floating CI run: ``runs-on: ubuntu-latest``, cosign installed at whatever the
installer defaulted to, and signing never followed by verification. These
checks pin the workflow strings that close those gaps, so weakening the proof
is a visible test failure rather than a silent regression. The values are
deliberately literal: a runner image, cosign pin, or identity change must be
reviewed and re-pinned here.
"""

from __future__ import annotations

import importlib.util
import re
import sys
import tomllib
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"
CI = WORKFLOWS / "ci.yml"
RELEASE = WORKFLOWS / "release.yml"
REPRODUCE = WORKFLOWS / "reproduce.yml"

PINNED_RUNNER = "ubuntu-24.04"
COSIGN_RELEASE = "v3.1.5"
COSIGN_INSTALLER_ACTION = "sigstore/cosign-installer@881c63bd87e38389154debd8331404ce7ca8a3ab"
CERTIFICATE_IDENTITY = (
    "https://github.com/4zhmv6zvj2-afk/essay-writer/.github/workflows/release.yml@refs/heads/main"
)
CERTIFICATE_OIDC_ISSUER = "https://token.actions.githubusercontent.com"
REPOSITORY = "4zhmv6zvj2-afk/essay-writer"
CHECKOUT_ACTION = "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1"
SETUP_PYTHON_ACTION = "actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _job(workflow: str, name: str) -> str:
    """Text of one top-level job block in a GitHub workflow file."""
    match = re.search(rf"(?m)^  {re.escape(name)}:\s*$", workflow)
    assert match, f"no {name} job"
    following = re.compile(r"(?m)^  [A-Za-z0-9_-]+:\s*$").search(workflow, match.end())
    end = following.start() if following else len(workflow)
    return workflow[match.start() : end]


def _steps(job: str) -> list[tuple[str, str]]:
    """(name, text) for every named step in a job block, in file order."""
    starts = list(re.finditer(r"(?m)^      - name: (.+)$", job))
    steps = []
    for index, match in enumerate(starts):
        end = starts[index + 1].start() if index + 1 < len(starts) else len(job)
        steps.append((match.group(1).strip(), job[match.start() : end]))
    return steps


def _step(job: str, name: str) -> str:
    for step_name, text in _steps(job):
        if step_name == name:
            return text
    raise AssertionError(f"no {name!r} step in the job")


def _step_index(job: str, name: str) -> int:
    names = [step_name for step_name, _ in _steps(job)]
    assert name in names, f"no {name!r} step in the job"
    return names.index(name)


def _pinned_runner_lines(workflow: str) -> list[str]:
    """Every ``runs-on:`` value in a workflow, comments excluded."""
    return re.findall(r"(?m)^\s*runs-on:\s*(\S+)\s*$", workflow)


def test_release_job_runs_on_the_pinned_runner_image() -> None:
    release = _read(RELEASE)
    job = _job(release, "release")
    assert f"runs-on: {PINNED_RUNNER}" in job
    # ubuntu-latest floats to a new image without a review.
    assert "ubuntu-latest" not in _pinned_runner_lines(release)


def test_ci_ubuntu_jobs_use_the_same_pinned_image() -> None:
    ci = _read(CI)
    for name in ("test", "artifacts"):
        assert f"runs-on: {PINNED_RUNNER}" in _job(ci, name), name
    # macOS may stay on the floating label; Ubuntu may not.
    assert "ubuntu-latest" not in _pinned_runner_lines(ci)


def test_cosign_is_pinned_by_action_sha_and_explicit_release() -> None:
    job = _job(_read(RELEASE), "release")
    install = _step(job, "Install cosign")
    assert COSIGN_INSTALLER_ACTION in install
    assert re.search(r"@[0-9a-f]{40}\b", install), "cosign-installer is not commit-pinned"
    assert f'cosign-release: "{COSIGN_RELEASE}"' in install
    assert re.fullmatch(r"v\d+\.\d+\.\d+", COSIGN_RELEASE), "pin a concrete cosign tag"
    assert not re.search(r"cosign-release:\s*[\"']?(latest|main)\b", install)


def test_signing_is_followed_by_cosign_verification() -> None:
    job = _job(_read(RELEASE), "release")
    verify = _step(job, "Verify the Sigstore signatures with cosign")
    # Fail on any mismatch: set -e and an explicit non-zero exit.
    assert "set -euo pipefail" in verify
    assert "exit 1" in verify
    assert "cosign verify-blob" in verify
    assert "--bundle" in verify
    assert f'--certificate-identity "{CERTIFICATE_IDENTITY}"' in verify
    assert f'--certificate-oidc-issuer "{CERTIFICATE_OIDC_ISSUER}"' in verify
    # The wheel, the sdist, and the checksum file are all verified.
    for artifact in ('"dist/*.whl"', '"dist/*.tar.gz"', '"dist/SHA256SUMS"'):
        assert artifact in verify
    # The verification runs before the bundles are uploaded, so nothing that
    # does not verify can ship.
    assert _step_index(job, "Sign the build artifacts with Sigstore") < _step_index(
        job, "Verify the Sigstore signatures with cosign"
    )
    assert _step_index(job, "Verify the Sigstore signatures with cosign") < _step_index(
        job, "Upload the signature bundles to the release"
    )


def test_build_provenance_is_verified_with_gh_attestation_verify() -> None:
    job = _job(_read(RELEASE), "release")
    verify = _step(job, "Verify the build provenance with gh attestation verify")
    assert "gh attestation verify" in verify
    assert f"--repo {REPOSITORY}" in verify
    assert "dist/*.whl" in verify
    assert "dist/*.tar.gz" in verify
    # The provenance must exist before it can be verified; run after attestation.
    assert _step_index(job, "Attest build provenance") < _step_index(
        job, "Verify the build provenance with gh attestation verify"
    )


def test_reproduce_workflow_has_dispatch_and_weekly_schedule() -> None:
    reproduce = _read(REPRODUCE)
    assert re.search(r"(?m)^on:\s*$", reproduce)
    assert "workflow_dispatch:" in reproduce
    assert "tag:" in reproduce
    assert re.search(r"(?m)^  schedule:\s*$", reproduce)
    assert re.search(r'(?m)^\s*- cron: "0 6 \* \* 1"$', reproduce), "not the weekly cron"
    # The input may be empty; the workflow resolves the latest release itself.
    assert "REQUESTED_TAG: ${{ inputs.tag }}" in reproduce
    assert "releases/latest" in reproduce
    assert "--jq '.tag_name'" in reproduce


def test_reproduce_workflow_is_read_only_and_pinned() -> None:
    reproduce = _read(REPRODUCE)
    job = _job(reproduce, "reproduce")
    assert re.search(r"(?m)^permissions:\n  contents: read$", reproduce)
    assert "contents: write" not in reproduce
    assert "id-token: write" not in reproduce
    assert f"runs-on: {PINNED_RUNNER}" in job
    assert "ubuntu-latest" not in _pinned_runner_lines(reproduce)
    assert CHECKOUT_ACTION in job
    assert SETUP_PYTHON_ACTION in job
    assert 'python-version: "3.12.13"' in job


def test_reproduce_workflow_downloads_the_published_assets() -> None:
    job = _job(_read(REPRODUCE), "reproduce")
    download = _step(job, "Download the published release assets")
    assert "gh release download" in download
    assert "sha256sum -c SHA256SUMS" in download
    checkout = _step(job, "Check out the tagged tree")
    assert "ref: ${{ steps.release.outputs.tag }}" in checkout


def test_reproduce_workflow_rebuilds_and_compares_against_sha256sums() -> None:
    job = _job(_read(REPRODUCE), "reproduce")
    assert "--require-hashes -r requirements-build.txt" in job
    assert "SOURCE_DATE_EPOCH=$(git log -1 --format=%ct)" in job
    rebuild = _step(job, "Rebuild the artifacts from the tag")
    assert "python tools/reproducible_build.py --outdir rebuilt" in rebuild
    compare = _step(job, "Compare the rebuilt hashes with the published SHA256SUMS")
    assert "SHA256SUMS" in compare
    assert "published" in compare
    assert "rebuilt" in compare
    # A hash mismatch must fail the run, not just print a table.
    assert "MISMATCH" in compare
    assert "sys.exit(1)" in compare


def test_pyproject_pins_exact_setuptools_and_docs_use_no_project() -> None:
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert pyproject["build-system"]["requires"] == ["setuptools==84.2.1"]
    doc = (ROOT / "docs" / "antigravity-setup.md").read_text(encoding="utf-8")
    assert (
        "uv run --no-project --python 3.15 first_run.py --install-python --attach-antigravity"
        in doc
    )


def _capture_coverage_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[int, list[str | None], list[list[str]]]:
    spec = importlib.util.spec_from_file_location(
        "_release_proof_run_gates", ROOT / "tools" / "run_gates.py"
    )
    assert spec is not None and spec.loader is not None
    run_gates = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = run_gates
    spec.loader.exec_module(run_gates)

    prefixes: list[str | None] = []
    commands: list[list[str]] = []

    class _FakeTempDir:
        def __init__(self, prefix: str | None = None, **_kwargs: object) -> None:
            prefixes.append(prefix)
            self._path = tmp_path / "gate-venv"
            self._path.mkdir(parents=True, exist_ok=True)

        def __enter__(self) -> str:
            return str(self._path)

        def __exit__(self, *_exc: object) -> bool:
            return False

    def _fake_run(args: list[str], **_kwargs: object) -> types.SimpleNamespace:
        commands.append(list(args))
        return types.SimpleNamespace(returncode=0, stdout="")

    monkeypatch.setattr(run_gates.tempfile, "TemporaryDirectory", _FakeTempDir)
    monkeypatch.setattr(run_gates.subprocess, "run", _fake_run)
    code, _output = run_gates._run_coverage(tmp_path)
    return code, prefixes, commands


def test_release_workflow_and_readme_enforce_ancestor_and_signer_constraints(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workflow = RELEASE.read_text(encoding="utf-8")
    assert "git merge-base --is-ancestor" in workflow
    assert workflow.index("Verify the tag exists and was checked out") < workflow.index(
        "Build twice and require identical hashes"
    )
    assert "--signer-workflow 4zhmv6zvj2-afk/essay-writer/.github/workflows/release.yml" in workflow
    assert "--source-ref refs/heads/main" in workflow

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "--signer-workflow 4zhmv6zvj2-afk/essay-writer/.github/workflows/release.yml" in readme
    assert "--source-ref refs/heads/main" in readme

    code, prefixes, _commands = _capture_coverage_gate(tmp_path, monkeypatch)
    assert code == 0
    assert prefixes == ["essay-writer-gate-py312-"]


def test_ci_and_reproduce_workflows_harden_grep_wheel_and_ref_checks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ci = CI.read_text(encoding="utf-8")
    assert "git ls-files -z" in ci
    assert "xargs -0 -r grep -noE --" in ci
    assert "xargs -0 -r grep -nE --" in ci
    assert "pip install --require-hashes -r requirements-runtime.txt" in ci
    assert "pip install --no-deps dist/*.whl" in ci

    reproduce = REPRODUCE.read_text(encoding="utf-8")
    assert "\nenv:\n  GH_TOKEN:" not in reproduce
    assert "Verify the checked-out tag sits on main" in reproduce
    assert "git merge-base --is-ancestor" in reproduce
    assert "'--jq' '.draft'" not in reproduce  # uses --jq '.draft'
    assert "--jq '.draft'" in reproduce

    code, _prefixes, commands = _capture_coverage_gate(tmp_path, monkeypatch)
    assert code == 0
    install_commands = [cmd for cmd in commands if cmd[:3] == ["uv", "pip", "install"]]
    assert any("--no-build-isolation" in cmd for cmd in install_commands)
    assert not any(cmd[:2] == ["uv", "sync"] for cmd in commands)
