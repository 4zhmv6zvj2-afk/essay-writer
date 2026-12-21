"""Repository hygiene checks mirror CI's tracked-file guards."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "check_repo_hygiene.py"


def _init_repo(repo: Path) -> None:
    for args in (
        ["git", "init", "-q", "."],
        ["git", "config", "user.name", "Test"],
        ["git", "config", "user.email", "test@example.invalid"],
    ):
        subprocess.run(args, cwd=repo, check=True)


def _commit_file(repo: Path, rel: str, content: str) -> None:
    target = repo / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    subprocess.run(["git", "add", rel], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", f"add {rel}"], cwd=repo, check=True)


def _run(repo: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(TOOL), str(repo)],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def test_clean_repo_passes_with_allowed_placeholder_paths(tmp_path: Path) -> None:
    """Placeholder paths and clean files pass repository hygiene."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo(repo)
    placeholder = "/" + "Users/student/Documents/Essay Bot"
    _commit_file(repo, "docs/example.md", f"Example path: {placeholder}\n")
    result = _run(repo)
    assert result.returncode == 0
    assert "repository hygiene ok" in result.stdout


def test_tracked_local_note_fails(tmp_path: Path) -> None:
    """Tracked *.local.md files fail repository hygiene."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo(repo)
    _commit_file(repo, "notes.local.md", "scratch\n")
    result = _run(repo)
    assert result.returncode == 1
    assert "local notes must stay untracked" in result.stderr


def test_real_home_path_fails(tmp_path: Path) -> None:
    """Non-placeholder home paths in tracked files fail repository hygiene."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo(repo)
    bad_path = "/" + "Users/jdoe/private"
    _commit_file(repo, "src/example.py", f"PATH = {bad_path!r}\n")
    result = _run(repo)
    assert result.returncode == 1
    assert "real home or volume path" in result.stderr


def test_secret_prefix_fails(tmp_path: Path) -> None:
    """Known token prefixes in tracked files fail repository hygiene."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo(repo)
    fake_token = "ghp_" + "A" * 24
    _commit_file(repo, "src/leak.py", f"TOKEN = {fake_token!r}\n")
    result = _run(repo)
    assert result.returncode == 1
    assert "secret material" in result.stderr
