"""Guards for PyPI, Official MCP Registry, and Glama publishing configuration.

These contract checks verify that the publishing manifests (``server.json``,
``glama.json``), the README ownership marker, ``MANIFEST.in``, and both
post-release OIDC workflows stay aligned, SHA-pinned, gated off by default via
repository variables, and free of stored tokens or unnecessary write scopes.
"""

from __future__ import annotations

import io
import json
import re
import subprocess
import sys
import tarfile
import textwrap
import tomllib
import warnings
import zipfile
from pathlib import Path

import pytest

from essay_writer import __version__

pytestmark = pytest.mark.contract

ROOT = Path(__file__).resolve().parents[1]
SERVER_JSON = ROOT / "server.json"
GLAMA_JSON = ROOT / "glama.json"
README = ROOT / "README.md"
MANIFEST = ROOT / "MANIFEST.in"
PYPROJECT = ROOT / "pyproject.toml"
WORKFLOWS = ROOT / ".github" / "workflows"
PUBLISH_PYPI = WORKFLOWS / "publish-pypi.yml"
PUBLISH_MCP_REGISTRY = WORKFLOWS / "publish-mcp-registry.yml"

MCP_NAME = "io.github.4zhmv6zvj2-afk/essay-writer"
MCP_MARKER = f"<!-- mcp-name: {MCP_NAME} -->"
PYPI_PACKAGE = "essay-writer-mcp"
CONSOLE_SCRIPT_TARGET = "essay_writer.server:main"
EXPECTED_CONSOLE_SCRIPTS = {
    "essay-writer": CONSOLE_SCRIPT_TARGET,
    PYPI_PACKAGE: CONSOLE_SCRIPT_TARGET,
}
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


def _extract_heredoc_script(step_text: str, marker: str) -> str:
    match = re.search(
        rf"python - [^\n]*<<'{re.escape(marker)}'\n(?P<code>.*?)\n          {re.escape(marker)}",
        step_text,
        re.DOTALL,
    )
    assert match is not None, f"could not locate {marker} script"
    return textwrap.dedent(match.group("code"))


def _extract_rewrite_script(workflow_text: str) -> str:
    job = _job(workflow_text, "publish-pypi")
    stage = _step(job, "Stage sdist and build essay-writer-mcp distribution")
    return _extract_heredoc_script(stage, "PY_REWRITE")


def _extract_sdist_extract_script(workflow_text: str) -> str:
    job = _job(workflow_text, "publish-pypi")
    stage = _step(job, "Stage sdist and build essay-writer-mcp distribution")
    return _extract_heredoc_script(stage, "PY_EXTRACT")


def _extract_verify_script(workflow_text: str) -> str:
    job = _job(workflow_text, "publish-pypi")
    stage = _step(job, "Stage sdist and build essay-writer-mcp distribution")
    return _extract_heredoc_script(stage, "PY_VERIFY")


def _extract_pub_extract_script(workflow_text: str) -> str:
    job = _job(workflow_text, "publish-mcp-registry")
    install_pub = _step(job, f"Download and verify mcp-publisher {MCP_PUBLISHER_VERSION}")
    return _extract_heredoc_script(install_pub, "PY_EXTRACT_PUB")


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
    assert "write-all" not in workflow, "unexpected write-all permission"
    for line in workflow.splitlines():
        if re.search(r":\s*[\"']?write\b", line):
            assert re.fullmatch(r"id-token:\s*write(?:\s+#.*)?", line.strip()), (
                f"unexpected write permission: {line.strip()}"
            )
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
    assert not re.search(r"(?m)^\s*-\s+run:", job), "nameless '- run:' step bypasses step checks"
    for step_name, step_text in _steps(job):
        if step_name in token_steps:
            assert "GH_TOKEN: ${{ github.token }}" in step_text, step_name
        else:
            assert "GH_TOKEN" not in step_text, f"unexpected GH_TOKEN in {step_name}"

    uses_lines = re.findall(r"(?m)^\s*(?:-\s+)?uses:\s*(\S+)", workflow)
    assert uses_lines, f"expected pinned actions in {job_name}"
    for action_ref in uses_lines:
        assert re.search(r"@[0-9a-f]{40}$", action_ref), f"unpinned action: {action_ref}"

    checkout = _step(job, "Check out the tagged tree")
    assert CHECKOUT_ACTION in checkout
    assert "persist-credentials: false" in checkout

    setup_python = _step(job, "Set up Python 3.12.13")
    assert SETUP_PYTHON_ACTION in setup_python
    assert 'python-version: "3.12.13"' in setup_python

    # Prevent template injection: no workflow expressions inside shell run blocks.
    for step_name, step_text in _steps(job):
        if "run:" not in step_text:
            continue
        run_block = step_text.split("run:", 1)[1]
        assert "${{" not in run_block, f"unsafe expression interpolation in {step_name}"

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


def test_pyproject_and_server_json_console_scripts() -> None:
    pyproject = tomllib.loads(_read(PYPROJECT))
    scripts = pyproject["project"]["scripts"]
    assert isinstance(scripts, dict)
    for name, target in EXPECTED_CONSOLE_SCRIPTS.items():
        assert scripts.get(name) == target, f"pyproject.toml [project.scripts] missing {name!r}"

    server_data = json.loads(_read(SERVER_JSON))
    identifier = server_data["packages"][0]["identifier"]
    assert identifier in scripts, f"server.json identifier {identifier!r} not in [project.scripts]"
    assert scripts[identifier] == CONSOLE_SCRIPT_TARGET


def test_readme_contains_mcp_name_ownership_marker() -> None:
    readme = _read(README)
    lines = readme.splitlines()
    assert lines[0] == "# Essay Writer"
    assert lines[1] == MCP_MARKER
    assert "**Not on PyPI.**" not in readme
    assert "essay-writer-mcp" in readme
    assert "uvx --from essay-writer-mcp essay-writer" in readme
    assert "uvx --from essay-writer-mcp essay-writer --reviewer" in readme
    assert "`uvx essay-writer-mcp`" not in readme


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
    matched_grep = re.search(
        r'matched_line="\$\(grep -E .*\$\{sums_path\}" \|\| true\)"',
        verify_assets,
    )
    assert matched_grep is not None
    after_grep = verify_assets[matched_grep.end() :]
    assert '[ -z "${matched_line}" ]' in after_grep
    assert 'wc -l)" -ne 1' in after_grep

    build_tools = _step(job, "Install hash-pinned build tooling")
    assert "--require-hashes -r requirements-build.txt" in build_tools

    stage = _step(job, "Stage sdist and build essay-writer-mcp distribution")
    assert "member.isfile() or member.isdir()" in stage
    assert "members=members" in stage
    assert 'filter="data"' in stage
    assert "python -m build --no-isolation" in stage
    assert "essay_writer_mcp-${RELEASE_VERSION}-py3-none-any.whl" in stage
    assert "essay_writer_mcp-${RELEASE_VERSION}.tar.gz" in stage
    assert f"mcp-name: {MCP_NAME}" in stage

    py_verify = _extract_verify_script(workflow)
    assert "entry_points.txt" in py_verify
    assert "console_scripts" in py_verify
    assert PYPI_PACKAGE in py_verify
    assert CONSOLE_SCRIPT_TARGET in py_verify
    assert "pyproject.toml" in py_verify
    assert "optionxform" in py_verify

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
    assert "len(packages) != 1" in verify_version
    assert 'data.get("repository")' in verify_version
    assert f"https://github.com/{REPOSITORY}" in verify_version

    wait_pypi = _step(job, "Wait for essay-writer-mcp on PyPI")
    assert f"https://pypi.org/pypi/{PYPI_PACKAGE}/${{RELEASE_VERSION}}/json" in wait_pypi
    assert "--max-filesize 5242880" in wait_pypi
    assert not re.search(
        r"(?:^|\s)(?:-[A-Za-z]*L[A-Za-z]*|--location(?:-trusted)?)(?:\s|$)",
        wait_pypi,
    )
    assert "seq 1 30" in wait_pypi
    assert "sleep 10" in wait_pypi
    assert "exit 1" in wait_pypi

    install_pub = _step(job, "Download and verify mcp-publisher v1.8.41")
    assert "--proto-redir '=https'" in install_pub
    assert (
        f"https://github.com/modelcontextprotocol/registry/releases/download/"
        f"{MCP_PUBLISHER_VERSION}/mcp-publisher_linux_amd64.tar.gz"
    ) in install_pub
    assert MCP_PUBLISHER_SHA256 in install_pub
    assert "sha256sum -c -" in install_pub
    assert "PY_EXTRACT_PUB" in install_pub
    assert "member.isfile()" in install_pub
    assert 'filter="data"' in install_pub
    assert "tar -xzf" not in install_pub
    assert install_pub.index("sha256sum -c -") < install_pub.index("PY_EXTRACT_PUB")
    assert '[ -L "${bin_dir}/mcp-publisher" ]' in install_pub
    assert "GITHUB_PATH" not in workflow

    publish = _step(job, "Login via GitHub OIDC and publish to MCP Registry")
    expected_bin = '"$RUNNER_TEMP/mcp-publisher-bin/mcp-publisher"'
    assert f"pub_bin={expected_bin}" in publish
    assert '"${pub_bin}" login github-oidc' in publish
    assert '"${pub_bin}" publish' in publish
    assert publish.index('"${pub_bin}" login github-oidc') < publish.index('"${pub_bin}" publish')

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

[project.scripts]
essay-writer = "{CONSOLE_SCRIPT_TARGET}"
{PYPI_PACKAGE} = "{CONSOLE_SCRIPT_TARGET}"

[tool.example]
name = "essay-writer"
'''
    readme = f"# Essay Writer\n{MCP_MARKER}\n"
    proc = _run_rewrite(tmp_path, pyproject, readme)
    assert proc.returncode == 0, proc.stderr
    rewritten = (tmp_path / "src" / "pyproject.toml").read_text(encoding="utf-8")
    assert f'[project]\nname = "{PYPI_PACKAGE}"\nversion = "{__version__}"' in rewritten
    assert '[tool.example]\nname = "essay-writer"' in rewritten
    parsed = tomllib.loads(rewritten)
    assert parsed["project"]["scripts"] == EXPECTED_CONSOLE_SCRIPTS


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


def _write_tar_gz(archive_path: Path, entries: list[tuple[str, bytes | str, bytes]]) -> None:
    """Create a synthetic .tar.gz archive from (name, kind_or_payload, linkname_bytes) entries.

    When ``kind_or_payload`` is ``bytes``, a regular file is written.
    Otherwise it must be one of ``"dir"``, ``"sym"``, ``"lnk"``, ``"fifo"``.
    """
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive_path, "w:gz") as tf:
        for name, kind_or_payload, target in entries:
            info = tarfile.TarInfo(name=name)
            if isinstance(kind_or_payload, bytes):
                info.type = tarfile.REGTYPE
                info.size = len(kind_or_payload)
                tf.addfile(info, io.BytesIO(kind_or_payload))
            elif kind_or_payload == "dir":
                info.type = tarfile.DIRTYPE
                tf.addfile(info)
            elif kind_or_payload == "sym":
                info.type = tarfile.SYMTYPE
                info.linkname = target.decode("utf-8")
                tf.addfile(info)
            elif kind_or_payload == "lnk":
                info.type = tarfile.LNKTYPE
                info.linkname = target.decode("utf-8")
                tf.addfile(info)
            elif kind_or_payload == "fifo":
                info.type = tarfile.FIFOTYPE
                tf.addfile(info)
            else:
                raise ValueError(f"unsupported tar entry kind: {kind_or_payload!r}")


def _run_sdist_extract(
    tmp_path: Path, entries: list[tuple[str, bytes | str, bytes]]
) -> subprocess.CompletedProcess[str]:
    script = _extract_sdist_extract_script(_read(PUBLISH_PYPI))
    archive = tmp_path / f"essay_writer-{__version__}.tar.gz"
    dest = tmp_path / "dest"
    dest.mkdir(parents=True, exist_ok=True)
    _write_tar_gz(archive, entries)
    return subprocess.run(
        [sys.executable, "-c", script, str(archive), str(dest), __version__],
        check=False,
        capture_output=True,
        text=True,
    )


def test_pypi_extract_script_accepts_valid_sdist(tmp_path: Path) -> None:
    root = f"essay_writer-{__version__}"
    proc = _run_sdist_extract(
        tmp_path,
        [
            (root, "dir", b""),
            (f"{root}/pyproject.toml", b"[project]\nname = 'essay-writer'\n", b""),
        ],
    )
    assert proc.returncode == 0, proc.stderr
    assert (tmp_path / "dest" / root / "pyproject.toml").is_file()


@pytest.mark.parametrize(
    ("label", "entries"),
    [
        ("empty", []),
        ("abs-path", [("/etc/passwd", b"x", b"")]),
        ("file-root", [(f"essay_writer-{__version__}", b"x", b"")]),
        ("path-traversal", [("../evil", b"x", b"")]),
        ("nested-traversal", [(f"essay_writer-{__version__}/../evil", b"x", b"")]),
        ("wrong-root", [("other-1.0.0/pyproject.toml", b"x", b"")]),
        (
            "symlink",
            [
                (f"essay_writer-{__version__}", "dir", b""),
                (f"essay_writer-{__version__}/link", "sym", b"/etc/passwd"),
            ],
        ),
        (
            "hardlink",
            [
                (f"essay_writer-{__version__}/a", b"ok", b""),
                (f"essay_writer-{__version__}/b", "lnk", f"essay_writer-{__version__}/a".encode()),
            ],
        ),
        (
            "fifo",
            [
                (f"essay_writer-{__version__}", "dir", b""),
                (f"essay_writer-{__version__}/pipe", "fifo", b""),
            ],
        ),
    ],
)
def test_pypi_extract_script_rejects_unsafe_sdists(
    tmp_path: Path,
    label: str,
    entries: list[tuple[str, bytes | str, bytes]],
) -> None:
    proc = _run_sdist_extract(tmp_path / label, entries)
    assert proc.returncode != 0, f"expected failure for {label}"
    assert "::error::" in proc.stderr, proc.stderr


def _run_pub_extract(
    tmp_path: Path, entries: list[tuple[str, bytes | str, bytes]]
) -> subprocess.CompletedProcess[str]:
    script = _extract_pub_extract_script(_read(PUBLISH_MCP_REGISTRY))
    archive = tmp_path / "mcp-publisher.tar.gz"
    dest = tmp_path / "bin"
    dest.mkdir(parents=True, exist_ok=True)
    _write_tar_gz(archive, entries)
    return subprocess.run(
        [sys.executable, "-c", script, str(archive), str(dest)],
        check=False,
        capture_output=True,
        text=True,
    )


@pytest.mark.parametrize("member_name", ["mcp-publisher", "./mcp-publisher"])
def test_mcp_publisher_extract_script_accepts_regular_binary(
    tmp_path: Path, member_name: str
) -> None:
    proc = _run_pub_extract(
        tmp_path,
        [
            ("README.md", b"docs", b""),
            (member_name, b"#!/bin/sh\necho ok\n", b""),
        ],
    )
    assert proc.returncode == 0, proc.stderr
    extracted = tmp_path / "bin" / "mcp-publisher"
    assert extracted.is_file() and not extracted.is_symlink()
    assert not (tmp_path / "bin" / "README.md").exists()


@pytest.mark.parametrize(
    ("label", "entries"),
    [
        ("empty", []),
        ("missing", [("README.md", b"docs", b"")]),
        ("subdir-only", [("sub/mcp-publisher", b"bin", b"")]),
        ("abs-path", [("/mcp-publisher", b"bin", b"")]),
        ("traversal", [("../mcp-publisher", b"bin", b"")]),
        ("symlink", [("mcp-publisher", "sym", b"/bin/sh")]),
        (
            "hardlink",
            [
                ("other", b"bin", b""),
                ("mcp-publisher", "lnk", b"other"),
            ],
        ),
        ("directory", [("mcp-publisher", "dir", b"")]),
        ("fifo", [("mcp-publisher", "fifo", b"")]),
        (
            "duplicate-exact",
            [
                ("mcp-publisher", b"one", b""),
                ("mcp-publisher", b"two", b""),
            ],
        ),
        (
            "duplicate-normalized",
            [
                ("mcp-publisher", b"one", b""),
                ("./mcp-publisher", b"two", b""),
            ],
        ),
    ],
)
def test_mcp_publisher_extract_script_rejects_unsafe_archives(
    tmp_path: Path,
    label: str,
    entries: list[tuple[str, bytes | str, bytes]],
) -> None:
    proc = _run_pub_extract(tmp_path / label, entries)
    assert proc.returncode != 0, f"expected failure for {label}"
    assert "::error::" in proc.stderr, proc.stderr


def _valid_metadata() -> str:
    return f"Metadata-Version: 2.1\nName: {PYPI_PACKAGE}\nVersion: {__version__}\n\n{MCP_MARKER}\n"


def _valid_entry_points() -> str:
    return (
        "[console_scripts]\n"
        f"essay-writer = {CONSOLE_SCRIPT_TARGET}\n"
        f"{PYPI_PACKAGE} = {CONSOLE_SCRIPT_TARGET}\n"
    )


def _valid_sdist_pyproject() -> str:
    return (
        "[project]\n"
        f'name = "{PYPI_PACKAGE}"\n'
        f'version = "{__version__}"\n\n'
        "[project.scripts]\n"
        f'essay-writer = "{CONSOLE_SCRIPT_TARGET}"\n'
        f'{PYPI_PACKAGE} = "{CONSOLE_SCRIPT_TARGET}"\n'
    )


def _write_wheel(
    path: Path,
    entries: list[tuple[str, str | bytes] | tuple[str, str | bytes, int]],
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message="Duplicate name:", category=UserWarning)
        with zipfile.ZipFile(path, "w") as zf:
            for entry in entries:
                if len(entry) == 3:
                    name, content, mode = entry
                    zinfo = zipfile.ZipInfo(name)
                    zinfo.filename = name
                    zinfo.external_attr = mode << 16
                else:
                    name, content = entry
                    zinfo = zipfile.ZipInfo(name)
                    zinfo.filename = name
                zf.writestr(zinfo, content)


def _run_verify(
    tmp_path: Path,
    *,
    wheel_entries: list[tuple[str, str | bytes] | tuple[str, str | bytes, int]],
    sdist_entries: list[tuple[str, bytes | str, bytes]],
) -> subprocess.CompletedProcess[str]:
    script = _extract_verify_script(_read(PUBLISH_PYPI))
    wheel_path = tmp_path / f"essay_writer_mcp-{__version__}-py3-none-any.whl"
    sdist_path = tmp_path / f"essay_writer_mcp-{__version__}.tar.gz"
    _write_wheel(wheel_path, wheel_entries)
    _write_tar_gz(sdist_path, sdist_entries)
    return subprocess.run(
        [sys.executable, "-c", script, str(wheel_path), str(sdist_path), __version__],
        check=False,
        capture_output=True,
        text=True,
    )


def test_pypi_verify_script_accepts_valid_wheel_and_sdist(tmp_path: Path) -> None:
    dist_info = f"essay_writer_mcp-{__version__}.dist-info"
    sdist_root = f"essay_writer_mcp-{__version__}"
    proc = _run_verify(
        tmp_path,
        wheel_entries=[
            (f"{dist_info}/METADATA", _valid_metadata()),
            (f"{dist_info}/entry_points.txt", _valid_entry_points()),
        ],
        sdist_entries=[
            (f"{sdist_root}/PKG-INFO", _valid_metadata().encode("utf-8"), b""),
            (f"{sdist_root}/pyproject.toml", _valid_sdist_pyproject().encode("utf-8"), b""),
        ],
    )
    assert proc.returncode == 0, proc.stderr


def test_pypi_verify_script_accepts_crlf_entry_points(tmp_path: Path) -> None:
    dist_info = f"essay_writer_mcp-{__version__}.dist-info"
    sdist_root = f"essay_writer_mcp-{__version__}"
    proc = _run_verify(
        tmp_path,
        wheel_entries=[
            (f"{dist_info}/METADATA", _valid_metadata()),
            (f"{dist_info}/entry_points.txt", _valid_entry_points().replace("\n", "\r\n")),
        ],
        sdist_entries=[
            (f"{sdist_root}/PKG-INFO", _valid_metadata().encode("utf-8"), b""),
            (f"{sdist_root}/pyproject.toml", _valid_sdist_pyproject().encode("utf-8"), b""),
        ],
    )
    assert proc.returncode == 0, proc.stderr


@pytest.mark.parametrize(
    ("label", "wheel_entries", "sdist_entries"),
    [
        (
            "missing-entry-points",
            [(f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata())],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
            ],
        ),
        (
            "duplicate-entry-points",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points(),
                ),
                ("other-0.0.1.dist-info/entry_points.txt", _valid_entry_points()),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
            ],
        ),
        (
            "duplicate-entry-points-same-name",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points(),
                ),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points(),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
            ],
        ),
        (
            "missing-console-scripts-section",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    "[gui_scripts]\nfoo = bar:main\n",
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
            ],
        ),
        (
            "missing-mcp-script-in-wheel",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    f"[console_scripts]\nessay-writer = {CONSOLE_SCRIPT_TARGET}\n",
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
            ],
        ),
        (
            "missing-essay-writer-script-in-wheel",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    f"[console_scripts]\n{PYPI_PACKAGE} = {CONSOLE_SCRIPT_TARGET}\n",
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
            ],
        ),
        (
            "wrong-script-target-in-wheel",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    (
                        "[console_scripts]\n"
                        f"essay-writer = {CONSOLE_SCRIPT_TARGET}\n"
                        f"{PYPI_PACKAGE} = essay_writer.other:main\n"
                    ),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
            ],
        ),
        (
            "wrong-case-script-in-wheel",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    (
                        "[console_scripts]\n"
                        f"essay-writer = {CONSOLE_SCRIPT_TARGET}\n"
                        f"Essay-Writer-MCP = {CONSOLE_SCRIPT_TARGET}\n"
                    ),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
            ],
        ),
        (
            "malformed-ini-entry-points",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    "[console_scripts\nbroken line without equals\n",
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
            ],
        ),
        (
            "duplicate-section-in-entry-points",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points() + "\n" + _valid_entry_points(),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
            ],
        ),
        (
            "missing-sdist-pyproject",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points(),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
            ],
        ),
        (
            "symlinked-sdist-pyproject",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points(),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (f"essay_writer_mcp-{__version__}/pyproject.toml", "sym", b"/etc/passwd"),
            ],
        ),
        (
            "missing-sdist-scripts-table",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points(),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    f'[project]\nname = "{PYPI_PACKAGE}"\nversion = "{__version__}"\n'.encode(),
                    b"",
                ),
            ],
        ),
        (
            "missing-sdist-mcp-script",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points(),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    (
                        f'[project]\nname = "{PYPI_PACKAGE}"\nversion = "{__version__}"\n'
                        f'[project.scripts]\nessay-writer = "{CONSOLE_SCRIPT_TARGET}"\n'
                    ).encode(),
                    b"",
                ),
            ],
        ),
        (
            "missing-sdist-essay-writer-script",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points(),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    (
                        f'[project]\nname = "{PYPI_PACKAGE}"\nversion = "{__version__}"\n'
                        f'[project.scripts]\n{PYPI_PACKAGE} = "{CONSOLE_SCRIPT_TARGET}"\n'
                    ).encode(),
                    b"",
                ),
            ],
        ),
        (
            "wrong-sdist-script-target",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points(),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    (
                        f'[project]\nname = "{PYPI_PACKAGE}"\nversion = "{__version__}"\n'
                        "[project.scripts]\n"
                        f'essay-writer = "{CONSOLE_SCRIPT_TARGET}"\n'
                        f'{PYPI_PACKAGE} = "essay_writer.wrong:main"\n'
                    ).encode(),
                    b"",
                ),
            ],
        ),
        (
            "malformed-sdist-toml",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points(),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    b"[project\nname = bad toml",
                    b"",
                ),
            ],
        ),
        (
            "duplicate-sdist-pyproject-with-symlink",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points(),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (f"essay_writer_mcp-{__version__}/pyproject.toml", "sym", b"/etc/passwd"),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
            ],
        ),
        (
            "wheel-mismatched-dist-info",
            [
                (f"other_pkg-{__version__}.dist-info/METADATA", _valid_metadata()),
                (f"other_pkg-{__version__}.dist-info/entry_points.txt", _valid_entry_points()),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
            ],
        ),
        (
            "wheel-case-variant-duplicate-entry-points",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points(),
                ),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/ENTRY_POINTS.TXT",
                    _valid_entry_points(),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
            ],
        ),
        (
            "wheel-case-variant-dist-info-duplicate",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points(),
                ),
                (
                    f"essay_writer_mcp-{__version__}.DIST-INFO/entry_points.txt",
                    _valid_entry_points(),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
            ],
        ),
        (
            "wheel-normalized-dotslash-duplicate",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points(),
                ),
                (
                    f"./essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points(),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
            ],
        ),
        (
            "wheel-normalized-double-slash-duplicate",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points(),
                ),
                (
                    f"essay_writer_mcp-{__version__}.dist-info//entry_points.txt",
                    _valid_entry_points(),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
            ],
        ),
        (
            "wheel-traversal-path",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/sub/../entry_points.txt",
                    _valid_entry_points(),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
            ],
        ),
        (
            "wheel-backslash-path",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info\\entry_points.txt",
                    _valid_entry_points(),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
            ],
        ),
        (
            "wheel-symlink-entry-points",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points(),
                    0o120777,
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
            ],
        ),
        (
            "wheel-default-section-shadowing",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    (
                        "[DEFAULT]\n"
                        f"{PYPI_PACKAGE} = {CONSOLE_SCRIPT_TARGET}\n"
                        "[console_scripts]\n"
                        f"essay-writer = {CONSOLE_SCRIPT_TARGET}\n"
                    ),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
            ],
        ),
        (
            "wheel-colon-delimiter",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    (
                        "[console_scripts]\n"
                        f"essay-writer: {CONSOLE_SCRIPT_TARGET}\n"
                        f"{PYPI_PACKAGE}: {CONSOLE_SCRIPT_TARGET}\n"
                    ),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
            ],
        ),
        (
            "wheel-semicolon-comment",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    "; comment\n" + _valid_entry_points(),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
            ],
        ),
        (
            "wheel-multiline-continuation",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points() + "    continued\n",
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
            ],
        ),
        (
            "wheel-unexpected-gui-scripts-section",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points() + "\n[gui_scripts]\nextra = pkg:main\n",
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
            ],
        ),
        (
            "wheel-extra-console-script",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points() + "extra-cmd = pkg:main\n",
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
            ],
        ),
        (
            "wheel-duplicate-option-key",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points() + f"{PYPI_PACKAGE} = {CONSOLE_SCRIPT_TARGET}\n",
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
            ],
        ),
        (
            "wheel-invalid-utf8-entry-points",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    b"\xff\xfe[console_scripts]\n",
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
            ],
        ),
        (
            "wheel-oversized-entry-points",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points() + "#" + ("x" * (1024 * 1024)),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
            ],
        ),
        (
            "sdist-hardlink-pyproject",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points(),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    "lnk",
                    f"essay_writer_mcp-{__version__}/PKG-INFO".encode(),
                ),
            ],
        ),
        (
            "sdist-fifo-pyproject",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points(),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (f"essay_writer_mcp-{__version__}/pyproject.toml", "fifo", b""),
            ],
        ),
        (
            "sdist-dir-pyproject",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points(),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (f"essay_writer_mcp-{__version__}/pyproject.toml", "dir", b""),
            ],
        ),
        (
            "sdist-duplicate-regular-pyproject",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points(),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
            ],
        ),
        (
            "sdist-normalized-dotslash-duplicate",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points(),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
                (
                    f"./essay_writer_mcp-{__version__}/pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
            ],
        ),
        (
            "sdist-normalized-double-slash-duplicate",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points(),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
                (
                    f"essay_writer_mcp-{__version__}//pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
            ],
        ),
        (
            "sdist-normalized-dot-middle-duplicate",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points(),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
                (
                    f"essay_writer_mcp-{__version__}/./pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
            ],
        ),
        (
            "sdist-traversal-path",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points(),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/sub/../pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
            ],
        ),
        (
            "sdist-backslash-path",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points(),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}\\pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
            ],
        ),
        (
            "sdist-case-variant-duplicate-pyproject",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points(),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
                (
                    f"essay_writer_mcp-{__version__}/PYPROJECT.TOML",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
            ],
        ),
        (
            "sdist-mismatched-pkg-info-root",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points(),
                ),
            ],
            [
                (f"other_pkg-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
            ],
        ),
        (
            "sdist-extra-script",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points(),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    (_valid_sdist_pyproject() + 'extra = "pkg:main"\n').encode(),
                    b"",
                ),
            ],
        ),
        (
            "sdist-case-variant-script",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points(),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    (
                        "[project]\n"
                        f'name = "{PYPI_PACKAGE}"\n'
                        f'version = "{__version__}"\n'
                        "[project.scripts]\n"
                        f'essay-writer = "{CONSOLE_SCRIPT_TARGET}"\n'
                        f'Essay-Writer-MCP = "{CONSOLE_SCRIPT_TARGET}"\n'
                    ).encode(),
                    b"",
                ),
            ],
        ),
        (
            "sdist-dynamic-scripts",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points(),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    (
                        "[project]\n"
                        f'name = "{PYPI_PACKAGE}"\n'
                        f'version = "{__version__}"\n'
                        'dynamic = ["scripts"]\n'
                        "[project.scripts]\n"
                        f'essay-writer = "{CONSOLE_SCRIPT_TARGET}"\n'
                        f'{PYPI_PACKAGE} = "{CONSOLE_SCRIPT_TARGET}"\n'
                    ).encode(),
                    b"",
                ),
            ],
        ),
        (
            "sdist-non-dict-scripts",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points(),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    (
                        "[project]\n"
                        f'name = "{PYPI_PACKAGE}"\n'
                        f'version = "{__version__}"\n'
                        'scripts = ["not-a-dict"]\n'
                    ).encode(),
                    b"",
                ),
            ],
        ),
        (
            "sdist-invalid-utf8-pyproject",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points(),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (f"essay_writer_mcp-{__version__}/pyproject.toml", b"\xff\xfe[project]\n", b""),
            ],
        ),
        (
            "sdist-oversized-pyproject",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points(),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    (_valid_sdist_pyproject() + "#" + ("x" * (1024 * 1024))).encode(),
                    b"",
                ),
            ],
        ),
        (
            "wheel-bare-cr-in-comment",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points() + "# benign\r[console_scripts]\revil = evil:main\n",
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
            ],
        ),
        (
            "wheel-vt-separator-in-comment",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    "# comment\x0bevil = evil:main\n" + _valid_entry_points(),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
            ],
        ),
        (
            "wheel-nel-separator-in-comment",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    "# comment\x85evil = evil:main\n" + _valid_entry_points(),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
            ],
        ),
        (
            "wheel-ls-separator-in-comment",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    "# comment\u2028evil = evil:main\n" + _valid_entry_points(),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
            ],
        ),
        (
            "wheel-ps-separator-in-comment",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    "# comment\u2029evil = evil:main\n" + _valid_entry_points(),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
            ],
        ),
        (
            "wheel-header-inline-comment",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    (
                        "[console_scripts] # comment\n"
                        f"essay-writer = {CONSOLE_SCRIPT_TARGET}\n"
                        f"{PYPI_PACKAGE} = {CONSOLE_SCRIPT_TARGET}\n"
                    ),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
            ],
        ),
        (
            "wheel-header-trailing-junk",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    (
                        "[console_scripts] junk\n"
                        f"essay-writer = {CONSOLE_SCRIPT_TARGET}\n"
                        f"{PYPI_PACKAGE} = {CONSOLE_SCRIPT_TARGET}\n"
                    ),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
            ],
        ),
        (
            "wheel-empty-default-section",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    "[DEFAULT]\n" + _valid_entry_points(),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
            ],
        ),
        (
            "wheel-file-prefix-collision",
            [
                (f"essay_writer_mcp-{__version__}.dist-info", b"not-a-dir"),
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points(),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
            ],
        ),
        (
            "sdist-file-prefix-collision",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points(),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}", b"not-a-dir", b""),
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    _valid_sdist_pyproject().encode(),
                    b"",
                ),
            ],
        ),
        (
            "sdist-gui-scripts-empty",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points(),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    (_valid_sdist_pyproject() + "\n[project.gui-scripts]\n").encode(),
                    b"",
                ),
            ],
        ),
        (
            "sdist-entry-points-empty",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points(),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    (_valid_sdist_pyproject() + "\n[project.entry-points]\n").encode(),
                    b"",
                ),
            ],
        ),
        (
            "sdist-dynamic-scripts-uppercase",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points(),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    (
                        "[project]\n"
                        f'name = "{PYPI_PACKAGE}"\n'
                        f'version = "{__version__}"\n'
                        'dynamic = ["SCRIPTS"]\n'
                        "[project.scripts]\n"
                        f'essay-writer = "{CONSOLE_SCRIPT_TARGET}"\n'
                        f'{PYPI_PACKAGE} = "{CONSOLE_SCRIPT_TARGET}"\n'
                    ).encode(),
                    b"",
                ),
            ],
        ),
        (
            "sdist-dynamic-gui-scripts",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points(),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    (
                        "[project]\n"
                        f'name = "{PYPI_PACKAGE}"\n'
                        f'version = "{__version__}"\n'
                        'dynamic = ["gui-scripts"]\n'
                        "[project.scripts]\n"
                        f'essay-writer = "{CONSOLE_SCRIPT_TARGET}"\n'
                        f'{PYPI_PACKAGE} = "{CONSOLE_SCRIPT_TARGET}"\n'
                    ).encode(),
                    b"",
                ),
            ],
        ),
        (
            "sdist-dynamic-entry-points",
            [
                (f"essay_writer_mcp-{__version__}.dist-info/METADATA", _valid_metadata()),
                (
                    f"essay_writer_mcp-{__version__}.dist-info/entry_points.txt",
                    _valid_entry_points(),
                ),
            ],
            [
                (f"essay_writer_mcp-{__version__}/PKG-INFO", _valid_metadata().encode(), b""),
                (
                    f"essay_writer_mcp-{__version__}/pyproject.toml",
                    (
                        "[project]\n"
                        f'name = "{PYPI_PACKAGE}"\n'
                        f'version = "{__version__}"\n'
                        'dynamic = ["entry-points"]\n'
                        "[project.scripts]\n"
                        f'essay-writer = "{CONSOLE_SCRIPT_TARGET}"\n'
                        f'{PYPI_PACKAGE} = "{CONSOLE_SCRIPT_TARGET}"\n'
                    ).encode(),
                    b"",
                ),
            ],
        ),
    ],
)
def test_pypi_verify_script_rejects_bad_scripts_and_metadata(
    tmp_path: Path,
    label: str,
    wheel_entries: list[tuple[str, str | bytes] | tuple[str, str | bytes, int]],
    sdist_entries: list[tuple[str, bytes | str, bytes]],
) -> None:
    proc = _run_verify(
        tmp_path / label,
        wheel_entries=wheel_entries,
        sdist_entries=sdist_entries,
    )
    assert proc.returncode != 0, f"expected failure for {label}"
    assert "::error::" in proc.stderr, proc.stderr


def test_pypi_verify_script_rejects_nul_byte_in_sdist_pax_path(tmp_path: Path) -> None:
    script = _extract_verify_script(_read(PUBLISH_PYPI))
    wheel_path = tmp_path / f"essay_writer_mcp-{__version__}-py3-none-any.whl"
    sdist_path = tmp_path / f"essay_writer_mcp-{__version__}.tar.gz"
    dist_info = f"essay_writer_mcp-{__version__}.dist-info"
    sdist_root = f"essay_writer_mcp-{__version__}"
    _write_wheel(
        wheel_path,
        [
            (f"{dist_info}/METADATA", _valid_metadata()),
            (f"{dist_info}/entry_points.txt", _valid_entry_points()),
        ],
    )
    with tarfile.open(sdist_path, "w:gz", format=tarfile.PAX_FORMAT) as tf:
        for name, payload in (
            (f"{sdist_root}/PKG-INFO", _valid_metadata().encode("utf-8")),
            (f"{sdist_root}/pyproject.toml", _valid_sdist_pyproject().encode("utf-8")),
        ):
            info = tarfile.TarInfo(name=name)
            info.size = len(payload)
            tf.addfile(info, io.BytesIO(payload))
        kv = f"path={sdist_root}/bad\x00name\n".encode()
        length = len(kv) + len(str(len(kv) + 2)) + 1
        while len(f"{length} ".encode() + kv) != length:
            length = len(f"{length} ".encode() + kv)
        pax_body = f"{length} ".encode() + kv
        pax_hdr = tarfile.TarInfo("PaxHeaders.0/bad")
        pax_hdr.type = tarfile.XHDTYPE
        pax_hdr.size = len(pax_body)
        tf.addfile(pax_hdr, io.BytesIO(pax_body))
        placeholder = tarfile.TarInfo(f"{sdist_root}/placeholder")
        placeholder.size = 1
        tf.addfile(placeholder, io.BytesIO(b"x"))

    proc = subprocess.run(
        [sys.executable, "-c", script, str(wheel_path), str(sdist_path), __version__],
        check=False,
        capture_output=True,
        text=True,
    )
    assert proc.returncode != 0
    assert "::error::" in proc.stderr, proc.stderr
    assert "\\x00" in proc.stderr, proc.stderr
