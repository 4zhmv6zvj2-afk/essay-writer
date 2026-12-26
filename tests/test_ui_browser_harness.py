"""Runner wrapper for the Node 22 + CDP Companion UI browser harness."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
HARNESS = REPO / "ui" / "sources" / "browser_test.mjs"


def _require_node() -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed on PATH")
    return node


def test_browser_harness_syntax_check() -> None:
    node = _require_node()
    proc = subprocess.run(
        [node, "--check", str(HARNESS)],
        cwd=REPO,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, f"{proc.stdout}\n{proc.stderr}"


def test_browser_harness_require_browser_fails_closed(tmp_path: Path) -> None:
    node = _require_node()
    missing_browser = tmp_path / "missing-browser"
    env: dict[str, str] = {"PATH": "", "UI_BROWSER_BIN": str(missing_browser)}
    for key in ("SystemRoot", "WINDIR", "COMSPEC", "TEMP", "TMP"):
        val = os.environ.get(key)
        if val:
            env[key] = val
    proc = subprocess.run(
        [node, str(HARNESS), "--require-browser"],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode != 0
    combined = f"{proc.stdout}\n{proc.stderr}"
    assert "No Chrome/Chromium binary found" in combined


def test_browser_harness_runs_real_browser_or_skips() -> None:
    require_browser = os.environ.get("ESSAY_WRITER_REQUIRE_UI_BROWSER") == "1"
    run_browser = os.environ.get("ESSAY_WRITER_RUN_UI_BROWSER") == "1"
    if not require_browser and not run_browser:
        pytest.skip(
            "Skipping live browser run; set ESSAY_WRITER_RUN_UI_BROWSER=1 or "
            "ESSAY_WRITER_REQUIRE_UI_BROWSER=1 (runs automatically in the ui-browser CI job)."
        )
    node = _require_node()
    env = dict(os.environ)
    proc = subprocess.run(
        [node, str(HARNESS)],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )
    combined = f"{proc.stdout}\n{proc.stderr}"
    if require_browser:
        assert proc.returncode == 0, combined
        assert "SKIP:" not in combined, combined
        assert "PASS:" in combined, combined
        return
    assert proc.returncode == 0, combined
    if "SKIP:" in combined:
        skip_line = next(
            (line.strip() for line in combined.splitlines() if "SKIP:" in line),
            "Chrome/Chromium is not installed locally",
        )
        pytest.skip(skip_line)
    assert "PASS:" in combined, combined
