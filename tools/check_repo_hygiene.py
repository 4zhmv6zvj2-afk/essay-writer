"""Check tracked files for local notes, machine-specific paths, and secrets.

Mirrors the ``Repository checks`` step in ``.github/workflows/ci.yml`` so local
gates catch the same failures before pushing.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

ALLOWED_PATH_SEGMENTS = frozenset(
    {
        "student",
        "example",
        "alice",
        "bob",
        "user",
        "you",
        "ResearchDrive",
        "ArchiveDrive",
        "workspace",
        "Data",
    }
)

_LOCAL_NOTE_EXACT = frozenset({"NOTES.local", "LOCAL-NOTES.md"})
_BUCKET_TEST_FILENAME_PATTERN = re.compile(
    r"^test_(?:pr\d+|wave\d+|tier\d+|leftovers)(?:_|\.py$)|(?:_polish|_fixes|_overnight)\.py$"
)
_PATH_PATTERN = re.compile(r"/(Users|Volumes|home)/([A-Za-z0-9][A-Za-z0-9._-]*)")
_WIN_HOME_PATH_PATTERN = re.compile(
    r"(?<![A-Za-z0-9._-])[A-Za-z]:(?:\\+|/)Users(?:\\+|/)([A-Za-z0-9][A-Za-z0-9._-]*)",
    re.IGNORECASE,
)
_WIN_UNC_PATH_PATTERN = re.compile(
    r"(?<![A-Za-z0-9._:}-])(?:(?:\\\\|\\{4})\?(?:\\+|/)UNC(?:\\+|/)([A-Za-z0-9][A-Za-z0-9._-]*)|(?:\\\\|\\{4})([A-Za-z0-9][A-Za-z0-9._-]{1,}))(?:\\+|/)([A-Za-z0-9][A-Za-z0-9._-]*)",
    re.IGNORECASE,
)
_WIN_ENV_PREFIX_PATTERN = re.compile(
    r"(?<![A-Za-z0-9_%])%(?:LOCALAPPDATA|APPDATA|USERPROFILE|PROGRAMDATA|PROGRAMFILES|SYSTEMROOT|WINDIR|TEMP|TMP)%$",
    re.IGNORECASE,
)
_ALLOWED_LIST_TEXT = ", ".join(sorted(ALLOWED_PATH_SEGMENTS))
_SECRET_PATTERN = re.compile(
    r"BEGIN ([A-Z]+ )?PRIVATE KEY"
    r"|(^|[^A-Za-z0-9_-])("
    + "(?:gh"
    + "p|gho|ghu|ghs|ghr)"
    + r"_[A-Za-z0-9]{16,}|"
    + "github_pat"
    + r"_[A-Za-z0-9_]{16,}|"
    + "sk"
    + "-or-v1-"
    + r"[A-Za-z0-9_-]{12,}|"
    + "sk"
    + "-(?:ant|proj|svcacct)-"
    + r"[A-Za-z0-9_-]{20,}|"
    + "sk"
    + r"-[A-Za-z0-9]{20,}|"
    + "x"
    + "ai"
    + r"-[A-Za-z0-9_-]{16,}|"
    + "AI"
    + "za"
    + r"[0-9A-Za-z_-]{16,}|"
    + "(?:AK"
    + "IA|ASIA)"
    + r"[0-9A-Z]{16}|"
    + "xox"
    + r"[abposr]-[A-Za-z0-9-]{10,})"
)


def _git_ls_files(root: Path, *extra_args: str) -> list[str]:
    completed = subprocess.run(
        ["git", "ls-files", *extra_args, "-z"],
        cwd=root,
        check=False,
        capture_output=True,
    )
    if completed.returncode != 0:
        err = completed.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(err or "git ls-files failed")
    return [
        raw.decode("utf-8", errors="surrogateescape")
        for raw in completed.stdout.split(b"\0")
        if raw
    ]


def _tracked_files(root: Path) -> list[str]:
    return _git_ls_files(root)


def _untracked_files(root: Path) -> list[str]:
    return _git_ls_files(root, "--others", "--exclude-standard")


def _is_local_note(rel_path: str) -> bool:
    name = Path(rel_path).name
    return rel_path.endswith(".local.md") or name in _LOCAL_NOTE_EXACT


def _is_bucket_test_filename(rel_path: str) -> bool:
    parts = Path(rel_path).parts
    if len(parts) < 2 or parts[0] != "tests":
        return False
    name = parts[-1]
    return name.endswith(".py") and bool(_BUCKET_TEST_FILENAME_PATTERN.search(name))


def scan_repo(root: Path, *, include_untracked: bool = False) -> list[str]:
    """Return human-readable hygiene violation lines for files under ``root``."""
    violations: list[str] = []
    tracked = _tracked_files(root)
    tracked_set = set(tracked)
    candidates = (
        list(dict.fromkeys([*tracked, *_untracked_files(root)])) if include_untracked else tracked
    )
    for rel_path in candidates:
        if rel_path in tracked_set and _is_local_note(rel_path):
            violations.append(
                f"{rel_path}: local notes must stay untracked "
                f"(remove with: git rm --cached {rel_path})"
            )
            continue
        if rel_path in tracked_set and _is_bucket_test_filename(rel_path):
            violations.append(
                f"{rel_path}: chronological/bucket test filename — "
                "rename or fold into a feature-aligned test module (CODING_STANDARDS.md §6)"
            )
        if rel_path.startswith(".github/"):
            continue
        file_path = root / rel_path
        if not file_path.is_file():
            continue
        raw = file_path.read_bytes()
        if b"\x00" in raw:
            continue
        text = raw.decode("utf-8", errors="ignore")
        for lineno, line in enumerate(text.splitlines(), start=1):
            for match in _PATH_PATTERN.finditer(line):
                segment = match.group(2)
                if segment not in ALLOWED_PATH_SEGMENTS:
                    violations.append(
                        f"{rel_path}:{lineno}: real home or volume path ({match.group(0)}) — "
                        f"replace with a canonical placeholder ({_ALLOWED_LIST_TEXT})"
                    )
            for match in _WIN_HOME_PATH_PATTERN.finditer(line):
                segment = match.group(1)
                if segment not in ALLOWED_PATH_SEGMENTS:
                    violations.append(
                        f"{rel_path}:{lineno}: real Windows home path ({match.group(0)}) — "
                        f"replace with a canonical placeholder ({_ALLOWED_LIST_TEXT})"
                    )
            for match in _WIN_UNC_PATH_PATTERN.finditer(line):
                prefix = line[max(0, match.start() - 5) : match.start()]
                if prefix.endswith("#58;") or (
                    match.group(1) is None and _WIN_ENV_PREFIX_PATTERN.search(line[: match.start()])
                ):
                    continue
                server = match.group(1) or match.group(2)
                if server not in ALLOWED_PATH_SEGMENTS:
                    violations.append(
                        f"{rel_path}:{lineno}: real Windows UNC path ({match.group(0)}) — "
                        f"replace with a canonical placeholder server ({_ALLOWED_LIST_TEXT})"
                    )
            if _SECRET_PATTERN.search(line):
                violations.append(
                    f"{rel_path}:{lineno}: secret material in a tracked file — "
                    "remove it and rotate the credential if real"
                )
    return violations


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("root", nargs="?", help="repository root (defaults to git toplevel)")
    parser.add_argument(
        "--include-untracked",
        action="store_true",
        help="also scan untracked non-ignored files for machine paths and secrets",
    )
    parsed = parser.parse_args(argv)
    if parsed.root:
        root = Path(parsed.root).resolve()
    else:
        completed = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            check=False,
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
        )
        if completed.returncode != 0:
            sys.stderr.write(completed.stderr or "not inside a git repository\n")
            return 2
        root = Path(completed.stdout.strip())
    try:
        violations = scan_repo(root, include_untracked=parsed.include_untracked)
    except RuntimeError as exc:
        sys.stderr.write(f"{exc}\n")
        return 2
    if violations:
        for line in violations:
            sys.stderr.write(f"{line}\n")
        return 1
    sys.stdout.write("repository hygiene ok\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
