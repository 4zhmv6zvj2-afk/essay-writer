"""The project licence is the Apache License, Version 2.0 (Apache-2.0), and nothing else.

Licence and metadata only: the package version, product code, prompts,
templates, and student fixtures stay as they are on the tip, and no NOTICE file
is added.

Each hyphen id is seated once, in the docstring of the test that proves it.
"""

from __future__ import annotations

import os
import re
import sys
import tomllib
from pathlib import Path

import pytest

from essay_writer import __version__ as VERSION

REPO = Path(__file__).resolve().parents[1]
HOLDER = "Copyright 2026 4zhmv6zvj2-afk"
README_HOLDER = "© 2026 `4zhmv6zvj2-afk`"
AUTHOR_RECORD = {"name": "Ron", "email": "4zhmv6zvj2-afk@users.noreply.github.com"}
OLD_HOLDER = "Copyright (c) 2026"
APACHE_CLASSIFIER = "License :: OSI Approved :: Apache Software License"
OLD_LICENSE_MARKS = (
    "GNU AFFERO",
    "GNU Affero",
    "AGPL-3.0-only",
    "license-AGPL",
    "license-MIT",
    "[MIT]",
)
OKAVANGO = REPO / "tests" / "fixtures" / "okavango-strong-v1.md"


def _lines(text: str) -> list[str]:
    return text.splitlines()


def _license_problems(root: Path) -> list[str]:
    """Problems with the licence and metadata under root. Reads only; writes nothing."""
    problems: list[str] = []

    license_path = root / "LICENSE"
    try:
        license_text = license_path.read_text(encoding="utf-8")
    except OSError as exc:
        problems.append(f"LICENSE is missing or unreadable: {exc.__class__.__name__}")
        license_text = None
    if license_text is not None:
        lines = _lines(license_text)
        first_non_empty = next((line.strip() for line in lines if line.strip()), "")
        if first_non_empty in {"MIT License", "GNU AFFERO GENERAL PUBLIC LICENSE"}:
            problems.append(f"LICENSE still starts with {first_non_empty}")
        header = [line.strip() for line in lines[:4]]
        if header != [
            "",
            "Apache License",
            "Version 2.0, January 2004",
            "http://www.apache.org/licenses/",
        ]:
            problems.append("LICENSE does not open with the Apache License 2.0 header")
        if "TERMS AND CONDITIONS FOR USE, REPRODUCTION, AND DISTRIBUTION" not in license_text:
            problems.append("LICENSE is not the body of the Apache License 2.0")
        if "END OF TERMS AND CONDITIONS" not in license_text:
            problems.append("LICENSE stops before the end of the terms")
        if "APPENDIX: How to apply the Apache License to your work." not in license_text:
            problems.append("LICENSE is missing the Apache appendix")
        if "[yyyy] [name of copyright owner]" in license_text:
            problems.append("LICENSE still carries the copyright placeholder")
        if f"   {HOLDER}" not in lines:
            problems.append("LICENSE does not carry the copyright holder line")
        if OLD_HOLDER in license_text:
            problems.append("LICENSE still carries the old copyright form")
        if "Licensed under the Apache License, Version 2.0" not in license_text:
            problems.append("LICENSE does not carry the Apache 2.0 boilerplate notice")
        for mark in (*OLD_LICENSE_MARKS, "MIT License"):
            if mark in license_text:
                problems.append(f"LICENSE still claims an old license ({mark})")

    project: dict = {}
    pyproject_path = root / "pyproject.toml"
    try:
        project_text = pyproject_path.read_text(encoding="utf-8")
        project = tomllib.loads(project_text)["project"]
    except OSError as exc:
        problems.append(f"pyproject.toml is missing or unreadable: {exc.__class__.__name__}")
        project_text = ""
    except (tomllib.TOMLDecodeError, UnicodeDecodeError, KeyError) as exc:
        problems.append(f"pyproject.toml is malformed: {exc.__class__.__name__}")
        project_text = ""
    if project:
        if project.get("license") != "Apache-2.0":
            problems.append(f"pyproject license is {project.get('license')!r}, not Apache-2.0")
        if project.get("license-files") != ["LICENSE", "THIRD_PARTY.md", "LICENSES/*"]:
            problems.append(
                "pyproject license-files does not name LICENSE, THIRD_PARTY.md, and LICENSES/*"
            )
        if any(c.startswith("License ::") for c in project.get("classifiers", [])):
            problems.append(
                "pyproject classifiers still carry a licence classifier setuptools 84 rejects"
            )
        if project.get("version") != VERSION:
            problems.append(f"pyproject version is {project.get('version')!r}, not {VERSION}")
        for field in ("authors", "maintainers"):
            if project.get(field) != [AUTHOR_RECORD]:
                problems.append(f"pyproject {field} is not the one author record")
        for mark in (*OLD_LICENSE_MARKS, "MIT License"):
            if mark in project_text:
                problems.append(f"pyproject.toml still claims an old license ({mark})")

    readme_path = root / "README.md"
    try:
        readme = readme_path.read_text(encoding="utf-8")
    except OSError as exc:
        problems.append(f"README.md is missing or unreadable: {exc.__class__.__name__}")
        readme = None
    if readme is not None:
        badge = next(
            (line for line in _lines(readme) if "shields.io/badge/license-" in line),
            "",
        )
        if not badge:
            problems.append("README.md has no licence badge")
        elif (
            "apache" not in badge.casefold()
            or "2.0" not in badge
            or "agpl" in badge.casefold()
            or "mit" in badge.casefold()
        ):
            problems.append("README licence badge does not name Apache-2.0")
        section = _license_section(readme)
        if section is None:
            problems.append("README.md has no License section")
        else:
            first_line = next((line.strip() for line in _lines(section) if line.strip()), "")
            expected_line = f"[Apache License 2.0](LICENSE) (`Apache-2.0`) {README_HOLDER}"
            if first_line != expected_line:
                problems.append("README License section is not the Apache-2.0 link with the holder")
        for mark in OLD_LICENSE_MARKS:
            if mark in readme:
                problems.append(f"README.md still claims an old license ({mark})")

    if not (root / "MANIFEST.in").is_file():
        problems.append("MANIFEST.in is missing")
    elif "include LICENSE" not in (root / "MANIFEST.in").read_text(encoding="utf-8"):
        problems.append("MANIFEST.in no longer includes LICENSE")
    if (root / "NOTICE").exists():
        problems.append("a NOTICE file was added")
    return problems


def _license_section(readme: str) -> str | None:
    """The body under the README ``## License`` heading, or None when it is absent."""
    match = re.search(r"(?m)^## License\s*$", readme)
    if match is None:
        return None
    rest = readme[match.end() :]
    following = re.search(r"(?m)^## ", rest)
    return rest[: following.start()] if following else rest


def _snapshot(root: Path) -> dict[str, object]:
    """Every file under root and what it holds. An unreadable file is recorded by its stat."""
    snapshot: dict[str, object] = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        stat = path.stat()
        try:
            snapshot[str(path.relative_to(root))] = path.read_bytes()
        except OSError:
            snapshot[str(path.relative_to(root))] = ("unreadable", stat.st_size, stat.st_mtime_ns)
    return snapshot


def _valid_tree(root: Path) -> Path:
    """A copy of the four licence files from this checkout, for the failure cases."""
    root.mkdir(parents=True, exist_ok=True)
    for name in ("LICENSE", "pyproject.toml", "README.md", "MANIFEST.in"):
        (root / name).write_bytes((REPO / name).read_bytes())
    return root


@pytest.mark.parametrize("case_id", [pytest.param("essay-license-a1", id="essay-license-a1")])
def test_license_is_the_apache_2(case_id):
    """essay-license-a1: LICENSE is the verbatim Apache License 2.0 text."""
    assert case_id == "essay-license-a1"
    text = (REPO / "LICENSE").read_text(encoding="utf-8")
    lines = _lines(text)
    assert not text.startswith(("MIT License", "GNU AFFERO GENERAL PUBLIC LICENSE"))
    assert lines[0] == ""
    assert lines[1].strip() == "Apache License"
    assert lines[2].strip() == "Version 2.0, January 2004"
    assert lines[3].strip() == "http://www.apache.org/licenses/"
    assert "TERMS AND CONDITIONS FOR USE, REPRODUCTION, AND DISTRIBUTION" in text
    assert "END OF TERMS AND CONDITIONS" in text
    assert "APPENDIX: How to apply the Apache License to your work." in text
    assert lines[189] == f"   {HOLDER}"
    assert "[yyyy] [name of copyright owner]" not in text
    assert OLD_HOLDER not in text
    assert "MIT License" not in text
    for mark in OLD_LICENSE_MARKS:
        assert mark not in text
    assert _license_problems(REPO) == []


@pytest.mark.parametrize("case_id", [pytest.param("essay-license-a2", id="essay-license-a2")])
def test_metadata_and_docs_name_the_apache_license(case_id):
    """essay-license-a2: pyproject and README name Apache-2.0, keeping MIT bootstrap note."""
    assert case_id == "essay-license-a2"
    pyproject_text = (REPO / "pyproject.toml").read_text(encoding="utf-8")
    project = tomllib.loads(pyproject_text)["project"]
    assert project["license"] == "Apache-2.0"
    assert project["license-files"] == ["LICENSE", "THIRD_PARTY.md", "LICENSES/*"]
    assert APACHE_CLASSIFIER not in project["classifiers"]
    assert not any(c.startswith("License ::") for c in project["classifiers"])
    assert project["version"] == VERSION
    assert project["authors"] == [AUTHOR_RECORD]
    assert project["maintainers"] == [AUTHOR_RECORD]

    readme = (REPO / "README.md").read_text(encoding="utf-8")
    badge = next(line for line in _lines(readme) if "shields.io/badge/license-" in line)
    assert "license-MIT" not in badge
    assert "agpl" not in badge.casefold()
    assert "apache" in badge.casefold()
    assert "2.0" in badge
    assert "license-Apache--2.0" in badge
    section = _license_section(readme)
    assert section is not None
    first_line = next(line.strip() for line in _lines(section) if line.strip())
    assert first_line == f"[Apache License 2.0](LICENSE) (`Apache-2.0`) {README_HOLDER}"
    assert "python-mcp-bootstrap" in section
    assert "MIT License" in section
    assert "MIT License" not in pyproject_text
    assert "MIT License" not in (REPO / "LICENSE").read_text(encoding="utf-8")
    for mark in OLD_LICENSE_MARKS:
        assert mark not in readme
        assert mark not in pyproject_text
        assert mark not in (REPO / "LICENSE").read_text(encoding="utf-8")
    assert _license_problems(REPO) == []


@pytest.mark.parametrize("case_id", [pytest.param("essay-license-b1", id="essay-license-b1")])
def test_neighbouring_names_stay_put(case_id):
    """essay-license-b1: The licence change leaves the neighbouring names alone."""
    assert case_id == "essay-license-b1"
    project = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert project["authors"] == [AUTHOR_RECORD]
    assert project["maintainers"] == [AUTHOR_RECORD]
    assert project["name"] == "essay-writer"
    assert project["version"] == VERSION
    assert "include LICENSE" in (REPO / "MANIFEST.in").read_text(encoding="utf-8")
    assert not (REPO / "NOTICE").exists()
    assert not (REPO / "NOTICE.txt").exists()
    assert "irrigation licence" in OKAVANGO.read_text(encoding="utf-8")

    changelog = (REPO / "CHANGELOG.md").read_text(encoding="utf-8")
    section = re.split(r"^## 0\.9\.1\b", changelog, maxsplit=1, flags=re.MULTILINE)[0]
    assert "## 0.9.4" in section
    assert "## 0.9.3" in section
    assert "## 0.9.2" in section
    bullets = [line for line in _lines(section) if line.startswith("- ")]
    assert any("Apache License" in bullet for bullet in bullets)
    assert "Setup defaults, damaged-record handling" in section
    assert "The chat sounds like a helpful friend." in section
    assert "The Word cover prints a programme row only when the brief asks for it." in section
    assert "## 0.9.1" in changelog


@pytest.mark.parametrize("case_id", [pytest.param("essay-license-c1", id="essay-license-c1")])
def test_a_broken_licence_input_reports_and_writes_nothing(case_id, tmp_path):
    """essay-license-c1: A missing, malformed, or unreadable input reports and writes nothing."""
    assert case_id == "essay-license-c1"

    missing = _valid_tree(tmp_path / "missing")
    (missing / "LICENSE").unlink()
    before = _snapshot(missing)
    problems = _license_problems(missing)
    assert problems
    assert any("LICENSE" in problem for problem in problems)
    assert _snapshot(missing) == before
    assert not (missing / "LICENSE").exists()

    malformed = _valid_tree(tmp_path / "malformed")
    text = (malformed / "pyproject.toml").read_text(encoding="utf-8")
    (malformed / "pyproject.toml").write_text(
        text.replace("[project]", "[project"), encoding="utf-8"
    )
    before = _snapshot(malformed)
    problems = _license_problems(malformed)
    assert problems
    assert any("pyproject.toml" in problem for problem in problems)
    assert _snapshot(malformed) == before

    mit = _valid_tree(tmp_path / "mit")
    (mit / "LICENSE").write_text("MIT License\n\nCopyright (c) 2026 4zhmv6zvj2-afk\n", "utf-8")
    before = _snapshot(mit)
    problems = _license_problems(mit)
    assert any("MIT License" in problem for problem in problems)
    assert _snapshot(mit) == before

    agpl = _valid_tree(tmp_path / "agpl")
    (agpl / "LICENSE").write_text(
        "GNU AFFERO GENERAL PUBLIC LICENSE\nVersion 3, 19 November 2007\n", "utf-8"
    )
    before = _snapshot(agpl)
    problems = _license_problems(agpl)
    assert any("GNU AFFERO GENERAL PUBLIC LICENSE" in problem for problem in problems)
    assert _snapshot(agpl) == before

    wrong_pyproject = _valid_tree(tmp_path / "wrong-pyproject")
    text = (wrong_pyproject / "pyproject.toml").read_text(encoding="utf-8")
    replaced = text.replace('license = "Apache-2.0"', 'license = "AGPL-3.0-only"')
    assert replaced != text
    (wrong_pyproject / "pyproject.toml").write_text(replaced, encoding="utf-8")
    before = _snapshot(wrong_pyproject)
    problems = _license_problems(wrong_pyproject)
    assert any("AGPL-3.0-only" in problem for problem in problems)
    assert _snapshot(wrong_pyproject) == before

    mit_readme = _valid_tree(tmp_path / "mit-readme")
    readme_text = (mit_readme / "README.md").read_text(encoding="utf-8")
    replaced_readme = readme_text.replace(
        f"[Apache License 2.0](LICENSE) (`Apache-2.0`) {README_HOLDER}",
        f"[MIT License](LICENSE) (`MIT`) {README_HOLDER}",
    )
    assert replaced_readme != readme_text
    (mit_readme / "README.md").write_text(replaced_readme, encoding="utf-8")
    before = _snapshot(mit_readme)
    problems = _license_problems(mit_readme)
    assert any("README License section" in problem for problem in problems)
    assert _snapshot(mit_readme) == before

    if sys.platform != "win32":
        if os.geteuid() == 0:
            pytest.skip("an unreadable file cannot be planted as root")
        unreadable = _valid_tree(tmp_path / "unreadable")
        license_path = unreadable / "LICENSE"
        project_path = unreadable / "pyproject.toml"
        license_path.chmod(0o000)
        try:
            before = _snapshot(unreadable)
            problems = _license_problems(unreadable)
            assert problems
            assert any("LICENSE" in problem for problem in problems)
            assert _snapshot(unreadable) == before
            assert not (unreadable / "NOTICE").exists()
            assert not (unreadable / "LICENSE.txt").exists()
        finally:
            license_path.chmod(0o644)
        project_path.chmod(0o000)
        try:
            before = _snapshot(unreadable)
            problems = _license_problems(unreadable)
            assert any("pyproject.toml" in problem for problem in problems)
            assert _snapshot(unreadable) == before
            invented = []
            for path in unreadable.rglob("*"):
                if not path.is_file():
                    continue
                try:
                    text_written = path.read_text(encoding="utf-8")
                except OSError:
                    continue
                if "TERMS AND CONDITIONS FOR USE, REPRODUCTION, AND DISTRIBUTION" in text_written:
                    invented.append(path.name)
            assert invented == ["LICENSE"]
        finally:
            project_path.chmod(0o644)
