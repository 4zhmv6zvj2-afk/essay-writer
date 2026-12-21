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
PUBLISH_DSH_NPM = WORKFLOWS / "publish-dsh-npm.yml"
MANIFEST = ROOT / "MANIFEST.in"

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
SETUP_NODE_ACTION = "actions/setup-node@8fccf151e3ba8038c300f83b40c8fd1e94f9c5ce"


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


def test_release_wheel_smoke_checks_dsh_launcher() -> None:
    job = _job(_read(RELEASE), "release")
    smoke = _step(job, "Test the wheel and run the full suite from the sdist")
    assert '"install/dsh_plugin/assets/launcher.mjs"' in smoke


def test_publish_dsh_npm_workflow_is_shipped_in_manifest() -> None:
    assert PUBLISH_DSH_NPM.is_file(), "publish-dsh-npm.yml workflow is missing"
    manifest_lines = [line.strip() for line in _read(MANIFEST).splitlines()]
    assert "include .github/workflows/publish-dsh-npm.yml" in manifest_lines


def test_publish_dsh_npm_workflow_permissions_gate_and_pins() -> None:
    workflow = _read(PUBLISH_DSH_NPM)
    assert re.search(r"(?m)^on:\s*$", workflow)
    assert re.search(r"(?m)^  release:\s*\n    types: \[published\]\s*$", workflow)
    assert "workflow_dispatch:" in workflow
    assert re.search(r"(?m)^permissions:\n  contents: read$", workflow)
    assert re.search(
        r"(?m)^concurrency:\n  group: publish-dsh-npm\n  cancel-in-progress: false$",
        workflow,
    )

    job = _job(workflow, "publish-dsh-npm")
    assert "if: ${{ vars.ENABLE_DSH_NPM_PUBLISH == 'true' }}" in job
    assert f"runs-on: {PINNED_RUNNER}" in job
    assert "ubuntu-latest" not in _pinned_runner_lines(workflow)
    assert re.search(
        r"(?m)^    permissions:\n(?:      .+\n)*      contents: write(?:\s+#.*)?$", job
    )
    assert re.search(
        r"(?m)^    permissions:\n(?:      .+\n)*      id-token: write(?:\s+#.*)?$", job
    )
    assert re.search(
        r"(?m)^    permissions:\n(?:      .+\n)*      attestations: read(?:\s+#.*)?$", job
    )
    # GH_TOKEN must be step-scoped, never workflow- or job-level.
    job_header = job.split("    steps:", 1)[0]
    assert "GH_TOKEN:" not in workflow.split("jobs:", 1)[0]
    assert "GH_TOKEN:" not in job_header
    token_steps = {
        "Verify the tag and published immutable release",
        "Download published release assets",
        "Verify release asset signatures, provenance, and checksum",
        "Fetch existing DSH Discover index",
        "Publish DSH Discover index to dsh-discover branch",
    }
    for step_name, step_text in _steps(job):
        if step_name in token_steps:
            assert "GH_TOKEN: ${{ github.token }}" in step_text, step_name
        else:
            assert "GH_TOKEN" not in step_text, f"unexpected GH_TOKEN in {step_name}"

    uses_lines = re.findall(r"(?m)^\s*uses:\s*(\S+)", workflow)
    assert uses_lines, "expected pinned actions in publish-dsh-npm.yml"
    for action_ref in uses_lines:
        assert re.search(r"@[0-9a-f]{40}\b", action_ref), f"unpinned action: {action_ref}"

    checkout = _step(job, "Check out the tagged tree")
    assert CHECKOUT_ACTION in checkout
    assert "persist-credentials: false" in checkout

    setup_python = _step(job, "Set up Python 3.12.13")
    assert SETUP_PYTHON_ACTION in setup_python
    assert 'python-version: "3.12.13"' in setup_python

    setup_node = _step(job, "Set up Node 24")
    assert SETUP_NODE_ACTION in setup_node
    assert 'node-version: "24"' in setup_node
    # npm OIDC Trusted Publishing must not configure a dummy registry-url token.
    assert "registry-url:" not in setup_node

    cosign_step = _step(job, "Install cosign")
    assert COSIGN_INSTALLER_ACTION in cosign_step
    assert f'cosign-release: "{COSIGN_RELEASE}"' in cosign_step


def test_publish_dsh_npm_workflow_verifies_release_before_publish_and_updates_discover_last() -> (
    None
):
    job = _job(_read(PUBLISH_DSH_NPM), "publish-dsh-npm")

    verify_tag = _step(job, "Verify the tag and published immutable release")
    assert "git merge-base --is-ancestor" in verify_tag
    assert "isDraft" in verify_tag
    assert "isPrerelease" in verify_tag
    assert "publishedAt" in verify_tag
    assert "PUBLISH_TIMESTAMP" in verify_tag

    verify_version = _step(job, "Verify release version against pyproject.toml")
    assert 'tools/check_release_version.py --tag "${TAG}"' in verify_version
    assert "RELEASE_VERSION" in verify_version

    npm_check = _step(job, "Verify npm CLI version and OIDC environment")
    assert "11.5.1" in npm_check
    assert "NODE_AUTH_TOKEN" in npm_check

    verify_assets = _step(job, "Verify release asset signatures, provenance, and checksum")
    assert "cosign verify-blob" in verify_assets
    assert f'--certificate-identity "{CERTIFICATE_IDENTITY}"' in verify_assets
    assert f'--certificate-oidc-issuer "{CERTIFICATE_OIDC_ISSUER}"' in verify_assets
    assert "gh attestation verify" in verify_assets
    assert f"--repo {REPOSITORY}" in verify_assets
    assert f"--signer-workflow {REPOSITORY}/.github/workflows/release.yml" in verify_assets
    assert "--source-ref refs/heads/main" in verify_assets
    assert "sha256sum -c" in verify_assets

    fetch_discover = _step(job, "Fetch existing DSH Discover index")
    assert "DISCOVER_BASE_SHA" in fetch_discover
    assert "git ls-remote --exit-code origin refs/heads/dsh-discover" in fetch_discover
    assert '"${discover_base_sha}:dsh-market-index.json"' in fetch_discover
    assert '"dsh-essay-writer"' in fetch_discover
    assert '"gh"' in fetch_discover and '"release"' in fetch_discover and '"view"' in fetch_discover

    stage_step = _step(job, "Stage npm package and DSH Discover index")
    assert "tools/build_dsh_npm_package.py" in stage_step
    assert "$RUNNER_TEMP/dsh-npm" in stage_step
    assert "$RUNNER_TEMP/dsh-market-index.json" in stage_step

    pack_check = _step(job, "Run DSH Node tests and verify npm pack contents")
    assert "node --test tests/dsh_bridge.test.mjs tests/dsh_launcher.test.mjs" in pack_check
    assert "npm pack --dry-run --json" in pack_check

    publish_npm = _step(job, "Publish dsh-essay-writer to npm via OIDC")
    assert "npm publish --provenance --access public" in publish_npm
    assert "unset NODE_AUTH_TOKEN" in publish_npm
    # Rerun skip branch must verify tarball file parity and npm provenance before promoting.
    assert 'npm pack --ignore-scripts "${pkg_spec}"' in publish_npm
    assert "tarfile" in publish_npm
    assert "if rel in published_hashes:" in publish_npm
    assert "VERIFIED_WHEEL_SHA256" in publish_npm
    assert "https://slsa.dev/provenance/v1" in publish_npm
    assert ".github/workflows/publish-dsh-npm.yml" in publish_npm
    assert "--package-lock-only" not in publish_npm
    assert "npm audit signatures --json --include-attestations" in publish_npm
    assert "urlopen" not in _read(PUBLISH_DSH_NPM)
    assert "publish-dsh-npm.yml@refs/" in publish_npm
    assert "1.3.6.1.4.1.57264.1.1" in publish_npm
    assert "1.3.6.1.4.1.57264.1.8" in publish_npm
    assert CERTIFICATE_OIDC_ISSUER in publish_npm

    publish_discover = _step(job, "Publish DSH Discover index to dsh-discover branch")
    assert "dsh-discover" in publish_discover
    assert "dsh-market-index.json" in publish_discover
    assert "refs/heads/dsh-discover" in publish_discover
    assert "ls-remote --exit-code origin refs/heads/dsh-discover" in publish_discover
    assert "DISCOVER_BASE_SHA" in publish_discover
    assert "FETCH_HEAD" in publish_discover
    assert "rm -f dsh-market-index.json" in publish_discover

    ordered_steps = [
        "Verify the tag and published immutable release",
        "Verify release version against pyproject.toml",
        "Verify npm CLI version and OIDC environment",
        "Download published release assets",
        "Verify release asset signatures, provenance, and checksum",
        "Fetch existing DSH Discover index",
        "Stage npm package and DSH Discover index",
        "Run DSH Node tests and verify npm pack contents",
        "Publish dsh-essay-writer to npm via OIDC",
        "Publish DSH Discover index to dsh-discover branch",
    ]
    indices = [_step_index(job, name) for name in ordered_steps]
    assert indices == sorted(indices), (
        f"unexpected step order: {list(zip(ordered_steps, indices, strict=True))}"
    )

    # Prevent template injection: no raw inputs/event expressions in shell run blocks.
    for step_name, step_text in _steps(job):
        if "run:" not in step_text:
            continue
        run_block = step_text.split("run:", 1)[1]
        assert "${{ inputs." not in run_block, f"unsafe inputs interpolation in {step_name}"
        assert "${{ github.event." not in run_block, f"unsafe event interpolation in {step_name}"
