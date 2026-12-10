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
_PATH_PATTERN = re.compile(r"/(Users|Volumes|home)/([A-Za-z0-9][A-Za-z0-9._-]*)")
_SECRET_PATTERN = re.compile(
    r"BEGIN ([A-Z]+ )?PRIVATE KEY"
    r"|(^|[^A-Za-z0-9])("
    + "ghp"
    + r"_[A-Za-z0-9]{20,}|"
    + "github_pat"
    + r"_[A-Za-z0-9_]{20,}|"
    + "sk"
    + r"-[A-Za-z0-9]{20,}|"
    + "AKIA"
    + r"[0-9A-Z]{16}|"
    + "xox"
    + r"[baprs]-[A-Za-z0-9-]{10,})"
)


def _tracked_files(root: Path) -> list[str]:
    completed = subprocess.run(
        ["git", "ls-files", "-z"],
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


def _is_local_note(rel_path: str) -> bool:
    name = Path(rel_path).name
    return rel_path.endswith(".local.md") or name in _LOCAL_NOTE_EXACT


def scan_repo(root: Path) -> list[str]:
    """Return human-readable hygiene violation lines for tracked files under ``root``."""
    violations: list[str] = []
    for rel_path in _tracked_files(root):
        if _is_local_note(rel_path):
            violations.append(f"{rel_path}: local notes must stay untracked")
            continue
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
                        f"{rel_path}:{lineno}: real home or volume path ({match.group(0)})"
                    )
            if _SECRET_PATTERN.search(line):
                violations.append(f"{rel_path}:{lineno}: secret material in a tracked file")
    return violations


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("root", nargs="?", help="repository root (defaults to git toplevel)")
    parsed = parser.parse_args(argv)
    if parsed.root:
        root = Path(parsed.root).resolve()
    else:
        completed = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            check=False,
            text=True,
            capture_output=True,
        )
        if completed.returncode != 0:
            sys.stderr.write(completed.stderr or "not inside a git repository\n")
            return 2
        root = Path(completed.stdout.strip())
    try:
        violations = scan_repo(root)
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
