"""Check that the release tag, core version files, and present extra version files agree.

The release workflow runs this before it builds, signs, or uploads anything:

    python tools/check_release_version.py --tag v0.8.0

Run it from the root of the tree being released. The tag is optional: without
it, the file versions are still compared. The CHANGELOG version is the version
in its newest release heading, so an "## Unreleased" section on top does not
count. When present under the root, ``src/essay_writer/__init__.py``,
``package.json``, ``server.json``, ``ui/sources/package.json``,
``ui/sources/package-lock.json``, and ``ui/sources/src/main.ts`` must also
parse cleanly and agree with ``pyproject.toml``. Exit status is 0 when the
versions agree and 1 when they do
not; each disagreement is printed as a GitHub error annotation.
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
import tomllib
from collections.abc import Callable
from pathlib import Path

RELEASE_HEADING = re.compile(r"^##\s+v?(\d+\.\d+\.\d+)\b")
APP_VERSION = re.compile(r'new App\(\s*\{[^}]*\bversion:\s*["\']([^"\']+)["\']')

INIT_PY = "src/essay_writer/__init__.py"
ROOT_PACKAGE_JSON = "package.json"
SERVER_JSON = "server.json"
UI_PACKAGE_JSON = "ui/sources/package.json"
UI_PACKAGE_LOCK = "ui/sources/package-lock.json"
UI_MAIN_TS = "ui/sources/src/main.ts"


def pyproject_version(text: str) -> str:
    """The ``[project] version`` in a pyproject.toml document."""
    return str(tomllib.loads(text)["project"]["version"])


def lock_version(text: str) -> str | None:
    """The project version in a uv.lock document, or None when it has no entry."""
    data = tomllib.loads(text)
    for package in data.get("package", []):
        if isinstance(package, dict) and package.get("name") == "essay-writer":
            return str(package.get("version", ""))
    return None


def changelog_version(text: str) -> str | None:
    """The version in the newest release heading, or None if there is none."""
    for line in text.splitlines():
        match = RELEASE_HEADING.match(line)
        if match is not None:
            return match.group(1)
    return None


def compare(project: str, lock: str | None, changelog: str | None, tag: str | None) -> list[str]:
    """Every disagreement between the four sources, in a stable order."""
    problems: list[str] = []
    if lock is None:
        problems.append(
            "uv.lock has no essay-writer package entry, so its version cannot be checked."
        )
    elif lock != project:
        problems.append(
            f"uv.lock project version {lock} does not match pyproject.toml version {project}."
        )
    if changelog is None:
        problems.append("CHANGELOG.md has no release heading, so its version cannot be checked.")
    elif changelog != project:
        problems.append(
            f"CHANGELOG.md version {changelog} does not match pyproject.toml version {project}."
        )
    if tag is not None and tag.removeprefix("v") != project:
        problems.append(f"Tag {tag} does not match pyproject.toml version {project}.")
    return problems


def _load_json_object(
    path: Path, relpath: str, project: str
) -> tuple[dict[str, object] | None, str | None]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return (
            None,
            f"{relpath} could not be parsed as JSON ({exc}); "
            f"fix the JSON syntax and set version to {project}.",
        )
    if not isinstance(raw, dict):
        return (
            None,
            f'{relpath} root must be a JSON object with "version": "{project}".',
        )
    return raw, None


def _check_init_py(path: Path, project: str) -> list[str]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=INIT_PY)
    except (OSError, SyntaxError) as exc:
        return [
            f"{INIT_PY} could not be parsed ({exc}); "
            f'fix the syntax and set __version__ = "{project}".'
        ]
    found = False
    value: object = None
    is_string_literal = False
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign):
            targets = [t for t in stmt.targets if isinstance(t, ast.Name) and t.id == "__version__"]
            if targets:
                found = True
                is_string_literal = isinstance(stmt.value, ast.Constant) and isinstance(
                    stmt.value.value, str
                )
                value = stmt.value.value if is_string_literal else None  # type: ignore[attr-defined]
        elif (
            isinstance(stmt, ast.AnnAssign)
            and isinstance(stmt.target, ast.Name)
            and stmt.target.id == "__version__"
            and stmt.value is not None
        ):
            found = True
            is_string_literal = isinstance(stmt.value, ast.Constant) and isinstance(
                stmt.value.value, str
            )
            value = stmt.value.value if is_string_literal else None  # type: ignore[attr-defined]
    if not found:
        return [f'{INIT_PY} is missing __version__; set __version__ = "{project}".']
    if not is_string_literal or not value:
        return [f'{INIT_PY} __version__ must be a non-empty string literal "{project}".']
    if value != project:
        return [
            f"{INIT_PY} __version__ {value} does not match pyproject.toml version {project}; "
            f'set __version__ = "{project}".'
        ]
    return []


def _check_top_level_version(data: dict[str, object], relpath: str, project: str) -> list[str]:
    version = data.get("version")
    if not isinstance(version, str) or not version:
        return [f'{relpath} is missing a string top-level "version"; set it to "{project}".']
    if version != project:
        return [
            f"{relpath} version {version} does not match pyproject.toml version {project}; "
            f'update {relpath} to "{project}".'
        ]
    return []


def _check_server_json(path: Path, project: str) -> list[str]:
    data, err = _load_json_object(path, SERVER_JSON, project)
    if err is not None or data is None:
        return [err] if err is not None else []
    problems = _check_top_level_version(data, SERVER_JSON, project)
    packages = data.get("packages")
    if not isinstance(packages, list) or not packages:
        problems.append(
            f'{SERVER_JSON} "packages" must be a non-empty list; '
            f'set each package version to "{project}".'
        )
        return problems
    for idx, entry in enumerate(packages):
        if not isinstance(entry, dict):
            problems.append(
                f'{SERVER_JSON} packages[{idx}] must be a JSON object with "version": "{project}".'
            )
            continue
        if "version" not in entry:
            problems.append(
                f'{SERVER_JSON} packages[{idx}].version is missing; set it to "{project}".'
            )
            continue
        pkg_ver = entry["version"]
        if not isinstance(pkg_ver, str) or pkg_ver != project:
            problems.append(
                f"{SERVER_JSON} packages[{idx}].version {pkg_ver!r} does not match "
                f'pyproject.toml version {project}; update {SERVER_JSON} to "{project}".'
            )
    return problems


def _check_root_package_json(path: Path, project: str) -> list[str]:
    data, err = _load_json_object(path, ROOT_PACKAGE_JSON, project)
    if err is not None or data is None:
        return [err] if err is not None else []
    return _check_top_level_version(data, ROOT_PACKAGE_JSON, project)


def _check_ui_package_json(path: Path, project: str) -> list[str]:
    data, err = _load_json_object(path, UI_PACKAGE_JSON, project)
    if err is not None or data is None:
        return [err] if err is not None else []
    return _check_top_level_version(data, UI_PACKAGE_JSON, project)


def _check_ui_package_lock(path: Path, project: str) -> list[str]:
    data, err = _load_json_object(path, UI_PACKAGE_LOCK, project)
    if err is not None or data is None:
        return [err] if err is not None else []
    problems = _check_top_level_version(data, UI_PACKAGE_LOCK, project)
    packages = data.get("packages")
    if not isinstance(packages, dict):
        problems.append(
            f'{UI_PACKAGE_LOCK} "packages" must be a JSON object containing "" with '
            f'"version": "{project}".'
        )
        return problems
    if "" not in packages:
        problems.append(
            f'{UI_PACKAGE_LOCK} packages[""] is missing; set packages[""].version to "{project}".'
        )
        return problems
    root_pkg = packages[""]
    if not isinstance(root_pkg, dict):
        problems.append(
            f'{UI_PACKAGE_LOCK} packages[""] must be a JSON object with "version": "{project}".'
        )
        return problems
    root_ver = root_pkg.get("version")
    if not isinstance(root_ver, str) or not root_ver:
        problems.append(
            f'{UI_PACKAGE_LOCK} packages[""].version is missing; set it to "{project}".'
        )
    elif root_ver != project:
        problems.append(
            f'{UI_PACKAGE_LOCK} packages[""].version {root_ver} does not match '
            f'pyproject.toml version {project}; update {UI_PACKAGE_LOCK} to "{project}".'
        )
    return problems


def _check_ui_main_ts(path: Path, project: str) -> list[str]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        return [f"{UI_MAIN_TS} could not be read ({exc}); ensure version is set to {project}."]
    match = APP_VERSION.search(text)
    if match is None:
        return [
            f"{UI_MAIN_TS} is missing `new App({{ ... version: ... }})`; "
            f'set the App version to "{project}".'
        ]
    version = match.group(1)
    if version != project:
        return [
            f"{UI_MAIN_TS} App version {version} does not match pyproject.toml version {project}; "
            f'update {UI_MAIN_TS} to "{project}".'
        ]
    return []


_EXTRA_CHECKS: tuple[tuple[str, Callable[[Path, str], list[str]]], ...] = (
    (INIT_PY, _check_init_py),
    (ROOT_PACKAGE_JSON, _check_root_package_json),
    (SERVER_JSON, _check_server_json),
    (UI_PACKAGE_JSON, _check_ui_package_json),
    (UI_PACKAGE_LOCK, _check_ui_package_lock),
    (UI_MAIN_TS, _check_ui_main_ts),
)


def check_extra_files(root: Path, project: str) -> tuple[list[str], list[str]]:
    """Validate optional-if-present version-bearing files under ``root``."""
    checked: list[str] = []
    problems: list[str] = []
    for relpath, checker in _EXTRA_CHECKS:
        path = root / relpath
        if path.exists():
            checked.append(relpath)
            problems.extend(checker(path, project))
    return checked, problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--tag",
        default=None,
        help="release tag of the tree, for example v0.8.0; omit to skip the tag check",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=Path.cwd(),
        help="root of the tree to check (default: the current directory)",
    )
    args = parser.parse_args(argv)
    root: Path = args.root
    try:
        project = pyproject_version((root / "pyproject.toml").read_text(encoding="utf-8"))
        lock = lock_version((root / "uv.lock").read_text(encoding="utf-8"))
        changelog = changelog_version((root / "CHANGELOG.md").read_text(encoding="utf-8"))
    except (OSError, KeyError, TypeError, tomllib.TOMLDecodeError) as exc:
        print(f"::error::the version files were not read: {exc}", file=sys.stderr)
        return 1

    problems = compare(project, lock, changelog, args.tag)
    extra_checked, extra_problems = check_extra_files(root, project)
    problems.extend(extra_problems)
    if problems:
        for problem in problems:
            print(f"::error::{problem}", file=sys.stderr)
        return 1

    checked = ["pyproject.toml", "uv.lock", "CHANGELOG.md", *extra_checked]
    if args.tag is not None:
        checked.insert(0, f"Tag {args.tag}")
    print(f"{', '.join(checked[:-1])}, and {checked[-1]} agree on {project}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
