"""Repository hygiene checks mirror CI's tracked-file guards."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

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


@pytest.mark.parametrize(
    ("provider", "parts"),
    [
        pytest.param(
            "anthropic_api03",
            ("sk", "-ant-", "api03-", "AbCd_Ef12-3456_7890-XyZ1"),
            id="anthropic_api03",
        ),
        pytest.param(
            "anthropic_admin",
            ("sk", "-ant-", "admin01-", "AbCd_Ef12-3456_7890-XyZ1"),
            id="anthropic_admin",
        ),
        pytest.param(
            "openai_project",
            ("sk", "-proj-", "AbCd_Ef12-3456_7890-XyZ1"),
            id="openai_project",
        ),
        pytest.param(
            "openai_svcacct",
            ("sk", "-svcacct-", "AbCd_Ef12-3456_7890-XyZ1"),
            id="openai_svcacct",
        ),
        pytest.param(
            "openai_standard",
            ("sk", "-", "AbCdEf123456789012345678"),
            id="openai_standard",
        ),
        pytest.param(
            "openrouter",
            ("sk", "-or-v1-", "AbCdEf1234567890"),
            id="openrouter",
        ),
        pytest.param("github_pat", ("gh", "p_", "A" * 24), id="github_pat"),
        pytest.param(
            "google_ai",
            ("AI", "za", "SyAbCdEf1234567890_xyz"),
            id="google_ai",
        ),
    ],
)
def test_provider_api_keys_fail(tmp_path: Path, provider: str, parts: tuple[str, ...]) -> None:
    """Major provider API key prefixes fail repository hygiene."""
    repo = tmp_path / provider
    repo.mkdir()
    _init_repo(repo)
    fake_key = "".join(parts)
    _commit_file(repo, "src/leak.py", f"API_KEY = {fake_key!r}\n")
    result = _run(repo)
    assert result.returncode == 1, f"{provider} unexpectedly passed: {result.stdout}"
    assert "src/leak.py:1:" in result.stderr
    assert "secret material" in result.stderr


def test_non_secret_prose_with_key_like_prefixes_passes(tmp_path: Path) -> None:
    """Documentation placeholders and compound identifiers do not trip secret checks."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo(repo)
    _commit_file(
        repo,
        "docs/config.md",
        (
            "Set ANTHROPIC_API_KEY (starts with sk-ant-...) or OPENAI_API_KEY "
            "(starts with sk-proj-... or sk-...).\n"
            "Short examples like sk-ant-placeholder and sk-proj-1234567890abcdef "
            "are documentation placeholders.\n"
            "Compound identifiers like task-ant-verification-12345678901234567890 "
            "and disk-proj-backup-12345678901234567890 are not secrets.\n"
        ),
    )
    result = _run(repo)
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    assert "repository hygiene ok" in result.stdout


@pytest.mark.parametrize(
    "rel_path",
    [
        pytest.param("tests/test_pr7_misc.py", id="pr_prefix"),
        pytest.param("tests/test_pr7.py", id="pr_bare"),
        pytest.param("tests/test_wave3_stuff.py", id="wave_prefix"),
        pytest.param("tests/test_wave1.py", id="wave_bare"),
        pytest.param("tests/test_tier2_feature.py", id="tier_prefix"),
        pytest.param("tests/test_tier1.py", id="tier_bare"),
        pytest.param("tests/test_leftovers_misc.py", id="leftovers_prefix"),
        pytest.param("tests/test_leftovers.py", id="leftovers_bare"),
        pytest.param("tests/test_ux_polish.py", id="polish_suffix"),
        pytest.param("tests/test_bug_fixes.py", id="fixes_suffix"),
        pytest.param("tests/test_overnight.py", id="overnight_suffix"),
        pytest.param("tests/test_vnext_overnight.py", id="vnext_overnight_suffix"),
    ],
)
def test_bucket_test_filenames_fail(tmp_path: Path, rel_path: str) -> None:
    """Chronological or bucket test filenames fail repository hygiene."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo(repo)
    _commit_file(repo, rel_path, "def test_placeholder() -> None:\n    assert True\n")
    result = _run(repo)
    assert result.returncode == 1, f"{rel_path} unexpectedly passed: {result.stdout}"
    assert f"{rel_path}: chronological/bucket test filename" in result.stderr
    assert "CODING_STANDARDS.md §6" in result.stderr


def test_bucket_test_filename_still_scans_file_contents(tmp_path: Path) -> None:
    """Bucket-named test files still report path and secret violations in their contents."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo(repo)
    bad_path = "/" + "Users/jdoe/private"
    fake_token = "ghp_" + "A" * 24
    _commit_file(
        repo,
        "tests/test_pr7_leak.py",
        f"PATH = {bad_path!r}\nTOKEN = {fake_token!r}\n",
    )
    result = _run(repo)
    assert result.returncode == 1
    assert "tests/test_pr7_leak.py: chronological/bucket test filename" in result.stderr
    assert "tests/test_pr7_leak.py:1: real home or volume path" in result.stderr
    assert "tests/test_pr7_leak.py:2: secret material" in result.stderr


def test_feature_aligned_test_filenames_pass(tmp_path: Path) -> None:
    """Feature-aligned test filenames pass repository hygiene."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo(repo)
    for rel_path in (
        "tests/test_cover_fields.py",
        "tests/test_word_pipeline.py",
        "tests/test_polish_locale.py",
    ):
        _commit_file(repo, rel_path, "def test_placeholder() -> None:\n    assert True\n")
    result = _run(repo)
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    assert "repository hygiene ok" in result.stdout
