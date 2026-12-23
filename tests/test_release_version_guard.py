"""Guards that the release fails when the changelog and the package disagree.

The release workflow compared the tag with ``pyproject.toml`` only, so a tag cut
from a tree whose ``CHANGELOG.md`` still described the previous release passed
every check and shipped. A stale ``uv.lock`` then rode along inside the sdist,
naming an older project version. These fixtures pin the replacement: one checker
that compares the tag, the package version, the lock version, and the changelog
version, and a release workflow that runs it before it builds, signs, or uploads
anything.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
RELEASE = ROOT / ".github" / "workflows" / "release.yml"
CHECKER = ROOT / "tools" / "check_release_version.py"

PYPROJECT = """\
[project]
name = "essay-writer"
version = "{version}"
"""

CHANGELOG = """\
# Changelog

{headings}
"""

LOCK = """\
version = 1
revision = 1

[[package]]
name = "essay-writer"
version = "{version}"
"""


def _tree(
    root: Path,
    *,
    project: str,
    changelog_version: str | None,
    lock_version: str | None = None,
) -> Path:
    """A minimal tree with the three version files, and nothing else."""
    headings = (
        "## Unreleased\n\n- Nothing yet.\n"
        if changelog_version is None
        else f"## {changelog_version} — 2026-11-11\n\n- A change.\n"
    )
    (root / "pyproject.toml").write_text(PYPROJECT.format(version=project), encoding="utf-8")
    (root / "uv.lock").write_text(
        LOCK.format(version=lock_version if lock_version is not None else project),
        encoding="utf-8",
    )
    (root / "CHANGELOG.md").write_text(CHANGELOG.format(headings=headings), encoding="utf-8")
    return root


def _run(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(CHECKER), *arguments],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


@pytest.mark.parametrize(
    ("project", "changelog_version", "tag", "lock"),
    [
        pytest.param("0.8.0", "0.7.0", "v0.8.0", None, id="case-1"),
        pytest.param("0.8.0", "0.8.1", "v0.8.0", None, id="case-2"),
        pytest.param("0.8.0", None, "v0.8.0", None, id="case-3"),
        pytest.param("0.8.0", "0.8.0", "v0.7.0", None, id="case-4"),
        pytest.param("0.8.0", "0.8.0", "v0.8.0", "0.7.0", id="case-5-stale-lock"),
        pytest.param("0.8.0", None, "v0.8.0", "0.7.0", id="case-6-stale-lock-and-no-changelog"),
    ],
)
def test_a_disagreement_fails_the_check(
    tmp_path: Path,
    project: str,
    changelog_version: str | None,
    tag: str,
    lock: str | None,
) -> None:
    """AC1. Any disagreement between the sources exits non-zero."""
    root = _tree(
        tmp_path,
        project=project,
        changelog_version=changelog_version,
        lock_version=lock,
    )
    result = _run("--tag", tag, "--root", str(root))
    assert result.returncode == 1, result.stdout + result.stderr
    assert "::error::" in result.stderr


@pytest.mark.parametrize(
    ("project", "changelog_version", "tag"),
    [
        pytest.param("0.8.0", "0.8.0", "v0.8.0", id="case-1"),
        pytest.param("0.8.0", "0.8.0", "0.8.0", id="case-2"),
    ],
)
def test_agreement_passes_the_check(
    tmp_path: Path, project: str, changelog_version: str | None, tag: str
) -> None:
    """AC1. Matching versions exit zero, with or without the leading ``v``."""
    root = _tree(tmp_path, project=project, changelog_version=changelog_version)
    result = _run("--tag", tag, "--root", str(root))
    assert result.returncode == 0, result.stdout + result.stderr


def test_an_unreleased_section_does_not_hide_the_release_version(tmp_path: Path) -> None:
    """AC1. A changelog awaiting its release still reports the newest release."""
    root = _tree(tmp_path, project="0.8.0", changelog_version="0.8.0")
    changelog = (root / "CHANGELOG.md").read_text(encoding="utf-8")
    (root / "CHANGELOG.md").write_text(
        changelog.replace("# Changelog\n", "# Changelog\n\n## Unreleased\n\n- Pending.\n"),
        encoding="utf-8",
    )
    result = _run("--tag", "v0.8.0", "--root", str(root))
    assert result.returncode == 0, result.stdout + result.stderr


def test_the_readme_names_the_release_being_cut() -> None:
    """AC1. The README verify snippets carry the version the tree ships."""
    from essay_writer import __version__

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert f"essay_writer-{__version__}-" in readme
    assert f"v{__version__}" in readme


def test_the_checked_in_tree_agrees_with_its_version() -> None:
    """AC1. The repository's own files pass the check the release runs."""
    result = _run("--root", str(ROOT))
    assert result.returncode == 0, result.stdout + result.stderr
    assert "agree on" in result.stdout


def test_the_release_workflow_runs_the_check_before_building() -> None:
    """AC1. The release job guards the version before it builds or signs."""
    workflow = RELEASE.read_text(encoding="utf-8")
    guard = workflow.find('python tools/check_release_version.py --tag "${TAG}"')
    assert guard >= 0, "the release workflow does not check the changelog version"
    for later in (
        "python tools/reproducible_build.py --outdir dist",
        "Sign the build artifacts with Sigstore",
        "Upload the build artifacts to the release",
    ):
        assert workflow.find(later) > guard, f"{later} runs before the version guard"


def _write_extra_files(root: Path, version: str = "0.8.0") -> None:
    """Write all six optional-if-present version-bearing files matching ``version``."""
    files: dict[str, str] = {
        "src/essay_writer/__init__.py": f'"""Pkg."""\n\n__version__ = "{version}"\n',
        "package.json": json.dumps({"name": "dsh-essay-writer", "version": version}),
        "server.json": json.dumps(
            {
                "name": "io.github.example/essay-writer",
                "version": version,
                "packages": [
                    {
                        "registryType": "pypi",
                        "identifier": "essay-writer-mcp",
                        "version": version,
                    }
                ],
            }
        ),
        "ui/sources/package.json": json.dumps(
            {"name": "essay-writer-ui-sources", "version": version}
        ),
        "ui/sources/package-lock.json": json.dumps(
            {
                "name": "essay-writer-ui-sources",
                "version": version,
                "lockfileVersion": 3,
                "packages": {"": {"name": "essay-writer-ui-sources", "version": version}},
            }
        ),
        "ui/sources/src/main.ts": (
            f'const app = new App({{ name: "Essay Writer Sources", version: "{version}" }}, {{}});\n'
        ),
    }
    for relpath, content in files.items():
        path = root / relpath
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


def test_full_tree_with_all_extra_files_passes(tmp_path: Path) -> None:
    """A full tree where all six extra version files match pyproject.toml passes."""
    root = _tree(tmp_path, project="0.8.0", changelog_version="0.8.0")
    _write_extra_files(root, "0.8.0")
    result = _run("--tag", "v0.8.0", "--root", str(root))
    assert result.returncode == 0, result.stdout + result.stderr
    assert "agree on 0.8.0." in result.stdout


def test_legacy_minimal_tree_still_passes(tmp_path: Path) -> None:
    """A legacy tree with only pyproject.toml, uv.lock, and CHANGELOG.md still passes."""
    root = _tree(tmp_path, project="0.2.1", changelog_version="0.2.1")
    result = _run("--tag", "v0.2.1", "--root", str(root))
    assert result.returncode == 0, result.stdout + result.stderr
    assert "agree on 0.2.1." in result.stdout


@pytest.mark.parametrize(
    ("relpath", "content", "expected_fragment"),
    [
        pytest.param(
            "src/essay_writer/__init__.py",
            '"""Pkg."""\n\n__version__ = "0.7.0"\n',
            "src/essay_writer/__init__.py",
            id="init-stale",
        ),
        pytest.param(
            "src/essay_writer/__init__.py",
            '"""Pkg without version."""\n',
            "src/essay_writer/__init__.py",
            id="init-missing-version",
        ),
        pytest.param(
            "src/essay_writer/__init__.py",
            "__version__ =\n",
            "src/essay_writer/__init__.py",
            id="init-malformed",
        ),
        pytest.param(
            "server.json",
            json.dumps({"version": "0.7.0", "packages": [{"version": "0.8.0"}]}),
            "server.json",
            id="server-json-stale-top-level",
        ),
        pytest.param(
            "server.json",
            json.dumps({"version": "0.8.0", "packages": [{"version": "0.7.0"}]}),
            "packages[0].version",
            id="server-json-stale-package-0",
        ),
        pytest.param(
            "server.json",
            json.dumps(
                {
                    "version": "0.8.0",
                    "packages": [{"version": "0.8.0"}, {"version": "0.6.0"}],
                }
            ),
            "packages[1].version",
            id="server-json-stale-package-1",
        ),
        pytest.param(
            "server.json",
            json.dumps({"packages": [{"version": "0.8.0"}]}),
            "server.json",
            id="server-json-missing-top-level-version",
        ),
        pytest.param(
            "server.json",
            json.dumps({"version": "0.8.0"}),
            "server.json",
            id="server-json-missing-packages",
        ),
        pytest.param(
            "server.json",
            json.dumps({"version": "0.8.0", "packages": [{"identifier": "essay-writer-mcp"}]}),
            "packages[0].version",
            id="server-json-missing-package-0-version",
        ),
        pytest.param(
            "server.json",
            json.dumps(
                {
                    "version": "0.8.0",
                    "packages": [{"version": "0.8.0"}, {"identifier": "other-mcp"}],
                }
            ),
            "packages[1].version",
            id="server-json-missing-package-1-version",
        ),
        pytest.param(
            "server.json",
            json.dumps({"version": "0.8.0", "packages": []}),
            "server.json",
            id="server-json-empty-packages",
        ),
        pytest.param(
            "server.json",
            "{not json",
            "server.json",
            id="server-json-malformed",
        ),
        pytest.param(
            "package.json",
            json.dumps({"name": "dsh-essay-writer", "version": "0.7.0"}),
            "package.json",
            id="root-package-json-stale",
        ),
        pytest.param(
            "package.json",
            json.dumps({"name": "dsh-essay-writer"}),
            "package.json",
            id="root-package-json-missing-version",
        ),
        pytest.param(
            "package.json",
            "{bad json",
            "package.json",
            id="root-package-json-malformed",
        ),
        pytest.param(
            "ui/sources/package.json",
            json.dumps({"name": "essay-writer-ui-sources", "version": "0.7.0"}),
            "ui/sources/package.json",
            id="package-json-stale",
        ),
        pytest.param(
            "ui/sources/package.json",
            json.dumps({"name": "essay-writer-ui-sources"}),
            "ui/sources/package.json",
            id="package-json-missing-version",
        ),
        pytest.param(
            "ui/sources/package.json",
            "{bad json",
            "ui/sources/package.json",
            id="package-json-malformed",
        ),
        pytest.param(
            "ui/sources/package-lock.json",
            json.dumps(
                {
                    "name": "essay-writer-ui-sources",
                    "version": "0.7.0",
                    "packages": {"": {"version": "0.8.0"}},
                }
            ),
            "ui/sources/package-lock.json",
            id="package-lock-stale-top-level",
        ),
        pytest.param(
            "ui/sources/package-lock.json",
            json.dumps(
                {
                    "name": "essay-writer-ui-sources",
                    "version": "0.8.0",
                    "packages": {"": {"version": "0.7.0"}},
                }
            ),
            "ui/sources/package-lock.json",
            id="package-lock-stale-root-package",
        ),
        pytest.param(
            "ui/sources/package-lock.json",
            json.dumps({"name": "essay-writer-ui-sources", "version": "0.8.0"}),
            "ui/sources/package-lock.json",
            id="package-lock-missing-packages",
        ),
        pytest.param(
            "ui/sources/package-lock.json",
            json.dumps({"name": "essay-writer-ui-sources", "version": "0.8.0", "packages": []}),
            "ui/sources/package-lock.json",
            id="package-lock-non-dict-packages",
        ),
        pytest.param(
            "ui/sources/package-lock.json",
            json.dumps(
                {
                    "name": "essay-writer-ui-sources",
                    "version": "0.8.0",
                    "packages": {"node_modules/zod": {"version": "4.2.0"}},
                }
            ),
            "ui/sources/package-lock.json",
            id="package-lock-missing-root-package-entry",
        ),
        pytest.param(
            "ui/sources/package-lock.json",
            json.dumps(
                {
                    "name": "essay-writer-ui-sources",
                    "version": "0.8.0",
                    "packages": {"": {"name": "essay-writer-ui-sources"}},
                }
            ),
            "ui/sources/package-lock.json",
            id="package-lock-missing-root-package-version",
        ),
        pytest.param(
            "ui/sources/package-lock.json",
            "{bad json",
            "ui/sources/package-lock.json",
            id="package-lock-malformed",
        ),
        pytest.param(
            "ui/sources/src/main.ts",
            'const app = new App({ name: "Essay Writer Sources", version: "0.7.0" }, {});\n',
            "ui/sources/src/main.ts",
            id="main-ts-stale",
        ),
        pytest.param(
            "ui/sources/src/main.ts",
            'const helper = new OtherApp({ name: "Essay Writer Sources", version: "0.8.0" }, {});\n',
            "ui/sources/src/main.ts",
            id="main-ts-missing-app-constructor",
        ),
    ],
)
def test_bad_extra_version_file_fails_with_error(
    tmp_path: Path, relpath: str, content: str, expected_fragment: str
) -> None:
    """Any present extra file that is stale, missing a field, or malformed fails loudly."""
    root = _tree(tmp_path, project="0.8.0", changelog_version="0.8.0")
    _write_extra_files(root, "0.8.0")
    (root / relpath).write_text(content, encoding="utf-8")
    result = _run("--tag", "v0.8.0", "--root", str(root))
    assert result.returncode == 1, result.stdout + result.stderr
    assert "::error::" in result.stderr
    assert relpath in result.stderr
    assert expected_fragment in result.stderr
