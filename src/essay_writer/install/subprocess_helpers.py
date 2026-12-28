"""Shared subprocess helpers for pip installation and post-install health probes."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from essay_writer.diagnostics import redaction


def run_pip(command: list[str], cwd: Path, *, timeout: int = 180) -> dict[str, Any]:
    """Run a pip/uv command and return redacted, tail-truncated output."""
    try:
        completed = subprocess.run(
            command,
            cwd=cwd,
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"returncode": 1, "stdout": "", "stderr": redaction.scrub(str(exc))}
    return {
        "returncode": completed.returncode,
        "stdout": redaction.scrub(completed.stdout or "")[-2000:],
        "stderr": redaction.scrub(completed.stderr or "")[-2000:],
    }


def installed_health_report(*, timeout: int = 120) -> dict[str, Any]:
    """Run ``essay_writer --health`` in a fresh interpreter with redacted error output."""
    try:
        completed = subprocess.run(
            [sys.executable, "-m", "essay_writer", "--health"],
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "reason": redaction.scrub(str(exc))}
    try:
        payload = json.loads(completed.stdout)
    except json.JSONDecodeError:
        return {"ok": False, "reason": "essay_health did not return JSON"}
    if not isinstance(payload, dict):
        return {"ok": False, "reason": "essay_health did not return an object"}
    return payload


def windows_file_lock_in_pip_report(report: dict[str, Any]) -> bool:
    """Return True when pip output on Windows indicates an open-file sharing lock."""
    platform_name: str = sys.platform
    if platform_name != "win32":
        return False
    combined = "\n".join(str(report.get(key) or "") for key in ("stderr", "stdout")).casefold()
    return any(
        marker in combined
        for marker in (
            "winerror 5",
            "winerror 32",
            "access is denied",
            "being used by another process",
        )
    )
