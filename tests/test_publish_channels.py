"""Guards for PyPI, Official MCP Registry, and Glama publishing configuration.

These contract checks verify that the publishing manifests (``server.json``,
``glama.json``), the README ownership marker, ``MANIFEST.in``, and both
post-release OIDC workflows stay aligned, SHA-pinned, gated off by default via
repository variables, and free of stored tokens or unnecessary write scopes.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from essay_writer import __version__

pytestmark = pytest.mark.contract

ROOT = Path(__file__).resolve().parents[1]
SERVER_JSON = ROOT / "server.json"
GLAMA_JSON = ROOT / "glama.json"
README = ROOT / "README.md"
MANIFEST = ROOT / "MANIFEST.in"
WORKFLOWS = ROOT / ".github" / "workflows"
PUBLISH_PYPI = WORKFLOWS / "publish-pypi.yml"
PUBLISH_MCP_REGISTRY = WORKFLOWS / "publish-mcp-registry.yml"

MCP_NAME = "io.github.4zhmv6zvj2-afk/essay-writer"
MCP_MARKER = f"<!-- mcp-name: {MCP_NAME} -->"
PYPI_PACKAGE = "essay-writer-mcp"
PINNED_RUNNER = "ubuntu-24.04"
CHECKOUT_ACTION = "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1"
SETUP_PYTHON_ACTION = "actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0"
COSIGN_INSTALLER_ACTION = "sigstore/cosign-installer@881c63bd87e38389154debd8331404ce7ca8a3ab"
PYPI_PUBLISH_ACTION = "pypa/gh-action-pypi-publish@7245906fb61fa33a13554f9d5fb856fe61758086"
COSIGN_RELEASE = "v3.1.5"
CERTIFICATE_IDENTITY = (
    "https://github.com/4zhmv6zvj2-afk/essay-writer/.github/workflows/release.yml@refs/heads/main"
)
CERTIFICATE_OIDC_ISSUER = "https://token.actions.githubusercontent.com"
REPOSITORY = "4zhmv6zvj2-afk/essay-writer"
MCP_PUBLISHER_VERSION = "v1.8.41"
MCP_PUBLISHER_SHA256 = "19c312e8ca959461cdcd66dd64439a0cbfba0ba0ad546faf9ab2b69d66955821"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _job(workflow: str, name: str) -> str:
    match = re.search(rf"(?m)^  {re.escape(name)}:\s*$", workflow)
    assert match, f"no {name} job"
    following = re.compile(r"(?m)^  [A-Za-z0-9_-]+:\s*$").search(workflow, match.end())
    end = following.start() if following else len(workflow)
    return workflow[match.start() : end]


def _steps(job: str) -> list[tuple[str, str]]:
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
    return re.findall(r"(?m)^\s*runs-on:\s*(\S+)\s*$", workflow)


def _extract_rewrite_script(workflow_text: str) -> str:
    job = _job(workflow_text, "publish-pypi")
    stage = _step(job, "Stage sdist and build essay-writer-mcp distribution")
    match = re.search(
        r"python - [^\n]*<<'PY_REWRITE'\n(?P<code>.*?)\n          PY_REWRITE",
        stage,
        re.DOTALL,
    )
    assert match is not None, "could not locate PY_REWRITE script in publish-pypi.yml"
    return textwrap.dedent(match.group("code"))


def _assert_common_workflow_hardening(
    workflow: str,
    *,
    job_name: str,
    concurrency_group: str,
    gate_var: str,
    token_steps: set[str],
) -> str:
    assert re.search(r"(?m)^on:\s*$", workflow)
    assert re.search(r"(?m)^  release:\s*\n    types: \[published\]\s*$", workflow)
    assert "workflow_dispatch:" in workflow
    assert re.search(r"(?m)^permissions:\n  contents: read$", workflow)
    assert re.search(
        rf"(?m)^concurrency:\n  group: {re.escape(concurrency_group)}\n  cancel-in-progress: false$",
        workflow,
    )
    assert "contents: write" not in workflow
    assert "ubuntu-latest" not in _pinned_runner_lines(workflow)
    assert "password:" not in workflow
    assert "user:" not in workflow
    assert "PYPI_API_TOKEN" not in workflow
    assert "TWINE_PASSWORD" not in workflow
    assert "secrets." not in workflow

    job = _job(workflow, job_name)
    assert f"if: ${{{{ vars.{gate_var} == 'true' }}}}" in job
    assert f"runs-on: {PINNED_RUNNER}" in job
    assert re.search(
        r"(?m)^    permissions:\n(?:      .+\n)*      contents: read(?:\s+#.*)?$",
        job,
    )
    assert re.search(
        r"(?m)^    permissions:\n(?:      .+\n)*      id-token: write(?:\s+#.*)?$",
        job,
    )

    # GH_TOKEN must be step-scoped, never workflow- or job-level.
    job_header = job.split("    steps:", 1)[0]
    assert "GH_TOKEN:" not in workflow.split("jobs:", 1)[0]
    assert "GH_TOKEN:" not in job_header
    for step_name, step_text in _steps(job):
        if step_name in token_steps:
            assert "GH_TOKEN: ${{ github.token }}" in step_text, step_name
        else:
            assert "GH_TOKEN" not in step_text, f"unexpected GH_TOKEN in {step_name}"

    uses_lines = re.findall(r"(?m)^\s*uses:\s*(\S+)", workflow)
    assert uses_lines, f"expected pinned actions in {job_name}"
    for action_ref in uses_lines:
        assert re.search(r"@[0-9a-f]{40}\b", action_ref), f"unpinned action: {action_ref}"

    checkout = _step(job, "Check out the tagged tree")
    assert CHECKOUT_ACTION in checkout
    assert "persist-credentials: false" in checkout

    setup_python = _step(job, "Set up Python 3.12.13")
    assert SETUP_PYTHON_ACTION in setup_python
    assert 'python-version: "3.12.13"' in setup_python

    # Prevent template injection: no raw inputs/event expressions in shell run blocks.
    for step_name, step_text in _steps(job):
        if "run:" not in step_text:
            continue
        run_block = step_text.split("run:", 1)[1]
        assert "${{ inputs." not in run_block, f"unsafe inputs interpolation in {step_name}"
        assert "${{ github.event." not in run_block, f"unsafe event interpolation in {step_name}"

    return job


def test_server_json_matches_mcp_registry_schema_and_version() -> None:
    assert SERVER_JSON.is_file(), "server.json is missing"
    data = json.loads(_read(SERVER_JSON))
    assert (
        data["$schema"]
        == "https://static.modelcontextprotocol.io/schemas/2025-12-11/server.schema.json"
    )
    assert data["name"] == MCP_NAME
    assert data["title"] == "Essay Writer"
    description = data["description"]
    assert isinstance(description, str) and 1 <= len(description) <= 100
    assert data["version"] == __version__
    assert data["repository"] == {
        "url": f"https://github.com/{REPOSITORY}",
        "source": "github",
    }
    assert data["websiteUrl"] == f"https://github.com/{REPOSITORY}"
    packages = data["packages"]
    assert isinstance(packages, list) and len(packages) == 1
    assert packages[0] == {
        "registryType": "pypi",
        "identifier": PYPI_PACKAGE,
        "version": __version__,
        "runtimeHint": "uvx",
        "transport": {"type": "stdio"},
    }


def test_glama_json_declares_schema_and_maintainer() -> None:
    assert GLAMA_JSON.is_file(), "glama.json is missing"
    data = json.loads(_read(GLAMA_JSON))
    assert data["$schema"] == "https://glama.ai/mcp/schemas/server.json"
    assert data["maintainers"] == ["4zhmv6zvj2-afk"]


def test_readme_contains_mcp_name_ownership_marker() -> None:
    readme = _read(README)
    lines = readme.splitlines()
    assert lines[0] == "# Essay Writer"
    assert lines[1] == MCP_MARKER
    assert "**Not on PyPI.**" in readme


def test_manifest_ships_publishing_files() -> None:
    manifest_lines = [line.strip() for line in _read(MANIFEST).splitlines()]
    expected = (
        "include server.json",
        "include glama.json",
        "include .github/workflows/publish-pypi.yml",
        "include .github/workflows/publish-mcp-registry.yml",
    )
    for line in expected:
        assert line in manifest_lines, f"MANIFEST.in missing: {line}"


def test_publish_pypi_workflow_hardening_and_verification() -> None:
    assert PUBLISH_PYPI.is_file(), "publish-pypi.yml is missing"
    workflow = _read(PUBLISH_PYPI)
    job = _assert_common_workflow_hardening(
        workflow,
        job_name="publish-pypi",
        concurrency_group="publish-pypi",
        gate_var="ENABLE_PYPI_PUBLISH",
        token_steps={
            "Verify the tag and published immutable release",
            "Download published release assets",
            "Verify release asset signatures, provenance, and checksum",
        },
    )
    assert "environment: pypi" in job
    assert re.search(
        r"(?m)^    permissions:\n(?:      .+\n)*      attestations: read(?:\s+#.*)?$",
        job,
    )

    cosign_step = _step(job, "Install cosign")
    assert COSIGN_INSTALLER_ACTION in cosign_step
    assert f'cosign-release: "{COSIGN_RELEASE}"' in cosign_step

    verify_tag = _step(job, "Verify the tag and published immutable release")
    assert "git merge-base --is-ancestor" in verify_tag
    assert "isDraft" in verify_tag
    assert "isPrerelease" in verify_tag
    assert "publishedAt" in verify_tag

    verify_assets = _step(job, "Verify release asset signatures, provenance, and checksum")
    assert "cosign verify-blob" in verify_assets
    assert f'--certificate-identity "{CERTIFICATE_IDENTITY}"' in verify_assets
    assert f'--certificate-oidc-issuer "{CERTIFICATE_OIDC_ISSUER}"' in verify_assets
    assert "gh attestation verify" in verify_assets
    assert f"--repo {REPOSITORY}" in verify_assets
    assert f"--signer-workflow {REPOSITORY}/.github/workflows/release.yml" in verify_assets
    assert "--source-ref refs/heads/main" in verify_assets
    assert "sha256sum -c" in verify_assets

    build_tools = _step(job, "Install hash-pinned build tooling")
    assert "--require-hashes -r requirements-build.txt" in build_tools

    stage = _step(job, "Stage sdist and build essay-writer-mcp distribution")
    assert 'filter="data"' in stage
    assert "python -m build --no-isolation" in stage
    assert "essay_writer_mcp-${RELEASE_VERSION}-py3-none-any.whl" in stage
    assert "essay_writer_mcp-${RELEASE_VERSION}.tar.gz" in stage
    assert f"mcp-name: {MCP_NAME}" in stage

    publish = _step(job, "Publish essay-writer-mcp to PyPI via OIDC Trusted Publishing")
    assert PYPI_PUBLISH_ACTION in publish
    assert "packages-dir: ${{ runner.temp }}/pypi-dist" in publish
    assert "attestations: true" in publish
    assert "skip-existing: false" in publish

    ordered = [
        "Verify the tag and published immutable release",
        "Verify release version against pyproject.toml",
        "Install cosign",
        "Download published release assets",
        "Verify release asset signatures, provenance, and checksum",
        "Install hash-pinned build tooling",
        "Stage sdist and build essay-writer-mcp distribution",
        "Publish essay-writer-mcp to PyPI via OIDC Trusted Publishing",
    ]
    indices = [_step_index(job, name) for name in ordered]
    assert indices == sorted(indices)


def test_publish_mcp_registry_workflow_hardening_and_verification() -> None:
    assert PUBLISH_MCP_REGISTRY.is_file(), "publish-mcp-registry.yml is missing"
    workflow = _read(PUBLISH_MCP_REGISTRY)
    job = _assert_common_workflow_hardening(
        workflow,
        job_name="publish-mcp-registry",
        concurrency_group="publish-mcp-registry",
        gate_var="ENABLE_MCP_REGISTRY_PUBLISH",
        token_steps={"Verify the tag and published immutable release"},
    )

    verify_tag = _step(job, "Verify the tag and published immutable release")
    assert "git merge-base --is-ancestor" in verify_tag
    assert "isDraft" in verify_tag
    assert "isPrerelease" in verify_tag
    assert "publishedAt" in verify_tag

    verify_version = _step(job, "Verify release version against pyproject.toml and server.json")
    assert 'tools/check_release_version.py --tag "${TAG}"' in verify_version
    assert "server.json" in verify_version
    assert MCP_NAME in verify_version
    assert PYPI_PACKAGE in verify_version
    assert f"mcp-name: {MCP_NAME}" in verify_version

    wait_pypi = _step(job, "Wait for essay-writer-mcp on PyPI")
    assert f"https://pypi.org/pypi/{PYPI_PACKAGE}/${{RELEASE_VERSION}}/json" in wait_pypi
    assert "seq 1 30" in wait_pypi
    assert "sleep 10" in wait_pypi
    assert "exit 1" in wait_pypi

    install_pub = _step(job, "Download and verify mcp-publisher v1.8.41")
    assert (
        f"https://github.com/modelcontextprotocol/registry/releases/download/"
        f"{MCP_PUBLISHER_VERSION}/mcp-publisher_linux_amd64.tar.gz"
    ) in install_pub
    assert MCP_PUBLISHER_SHA256 in install_pub
    assert "sha256sum -c -" in install_pub
    assert install_pub.index("sha256sum -c -") < install_pub.index("tar -xzf")

    publish = _step(job, "Login via GitHub OIDC and publish to MCP Registry")
    assert "mcp-publisher login github-oidc" in publish
    assert "mcp-publisher publish" in publish
    assert publish.index("mcp-publisher login github-oidc") < publish.index("mcp-publisher publish")

    ordered = [
        "Verify the tag and published immutable release",
        "Verify release version against pyproject.toml and server.json",
        "Wait for essay-writer-mcp on PyPI",
        "Download and verify mcp-publisher v1.8.41",
        "Login via GitHub OIDC and publish to MCP Registry",
    ]
    indices = [_step_index(job, name) for name in ordered]
    assert indices == sorted(indices)


def _run_rewrite(
    tmp_path: Path, pyproject_text: str, readme_text: str
) -> subprocess.CompletedProcess[str]:
    script = _extract_rewrite_script(_read(PUBLISH_PYPI))
    src_dir = tmp_path / "src"
    src_dir.mkdir(parents=True, exist_ok=True)
    (src_dir / "pyproject.toml").write_text(pyproject_text, encoding="utf-8")
    (src_dir / "README.md").write_text(readme_text, encoding="utf-8")
    return subprocess.run(
        [sys.executable, "-c", script, str(src_dir), __version__],
        check=False,
        capture_output=True,
        text=True,
    )


def test_pypi_rewrite_script_rewrites_only_project_name(tmp_path: Path) -> None:
    pyproject = f'''\
[project]
name = "essay-writer"
version = "{__version__}"
description = "Demo"

[tool.example]
name = "essay-writer"
'''
    readme = f"# Essay Writer\n{MCP_MARKER}\n"
    proc = _run_rewrite(tmp_path, pyproject, readme)
    assert proc.returncode == 0, proc.stderr
    rewritten = (tmp_path / "src" / "pyproject.toml").read_text(encoding="utf-8")
    assert f'[project]\nname = "{PYPI_PACKAGE}"\nversion = "{__version__}"' in rewritten
    assert '[tool.example]\nname = "essay-writer"' in rewritten


@pytest.mark.parametrize(
    ("label", "pyproject", "readme"),
    [
        (
            "missing-project-table",
            f'[tool.example]\nname = "essay-writer"\nversion = "{__version__}"\n',
            MCP_MARKER,
        ),
        (
            "duplicate-project-table",
            f'[project]\nname = "essay-writer"\nversion = "{__version__}"\n[project]\n',
            MCP_MARKER,
        ),
        (
            "missing-name",
            f'[project]\nversion = "{__version__}"\n',
            MCP_MARKER,
        ),
        (
            "wrong-name",
            f'[project]\nname = "other-pkg"\nversion = "{__version__}"\n',
            MCP_MARKER,
        ),
        (
            "duplicate-name",
            f'[project]\nname = "essay-writer"\nname = "essay-writer"\nversion = "{__version__}"\n',
            MCP_MARKER,
        ),
        (
            "wrong-version",
            '[project]\nname = "essay-writer"\nversion = "0.0.1"\n',
            MCP_MARKER,
        ),
        (
            "missing-readme-marker",
            f'[project]\nname = "essay-writer"\nversion = "{__version__}"\n',
            "# Essay Writer\n",
        ),
    ],
)
def test_pypi_rewrite_script_rejects_malformed_inputs(
    tmp_path: Path,
    label: str,
    pyproject: str,
    readme: str,
) -> None:
    proc = _run_rewrite(tmp_path / label, pyproject, readme)
    assert proc.returncode != 0, f"expected failure for {label}"
