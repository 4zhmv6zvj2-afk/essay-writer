"""Isolated consent, validation, and syntax tests for the Windows bootstrap script."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[1]
_BOOTSTRAP_PS1 = _REPO / "bootstrap.ps1"


def _powershell_exe() -> str:
    exe = shutil.which("powershell") or shutil.which("pwsh")
    if not exe:
        pytest.skip("PowerShell is not available on PATH")
    return exe


def _ps_env(
    extra: dict[str, str] | None = None,
    *,
    minimal_path: bool = False,
    home_dir: Path | None = None,
) -> dict[str, str]:
    def _drop_ambient(key: str) -> bool:
        folded = key.casefold()
        if folded == "psmodulepath":
            return True
        if minimal_path and (
            folded in {"pythonpath", "virtual_env"} or folded.startswith(("mcp_bootstrap_", "uv_"))
        ):
            return True
        return False

    base = {k: v for k, v in os.environ.items() if not _drop_ambient(k)}
    if minimal_path:
        sys_root = base.get("SYSTEMROOT") or base.get("WINDIR") or r"C:\Windows"
        sys32 = str(Path(sys_root) / "System32")
        ps_dir = str(Path(sys_root) / "System32" / "WindowsPowerShell" / "v1.0")
        base["PATH"] = os.pathsep.join((ps_dir, sys32))
        if home_dir is not None:
            roaming = home_dir / "AppData" / "Roaming"
            local = home_dir / "AppData" / "Local"
            roaming.mkdir(parents=True, exist_ok=True)
            local.mkdir(parents=True, exist_ok=True)
            base["USERPROFILE"] = str(home_dir)
            base["APPDATA"] = str(roaming)
            base["LOCALAPPDATA"] = str(local)
    if extra:
        base.update(extra)
    return base


def _run_bootstrap(
    tmp_root: Path,
    *args: str,
    env_extra: dict[str, str] | None = None,
    minimal_path: bool = False,
    home_dir: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    ps = _powershell_exe()
    env = _ps_env(
        {
            "MCP_BOOTSTRAP_ROOT": str(tmp_root),
            "MCP_BOOTSTRAP_NO_UV_DOWNLOAD": "1",
            **(env_extra or {}),
        },
        minimal_path=minimal_path,
        home_dir=home_dir,
    )
    try:
        return subprocess.run(
            [
                ps,
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(_BOOTSTRAP_PS1),
                *args,
            ],
            cwd=tmp_root,
            env=env,
            stdin=subprocess.DEVNULL,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
    except subprocess.TimeoutExpired as exc:
        out = (
            exc.stdout.decode("utf-8", errors="replace")
            if isinstance(exc.stdout, bytes)
            else (exc.stdout or "")
        )
        err = (
            exc.stderr.decode("utf-8", errors="replace")
            if isinstance(exc.stderr, bytes)
            else (exc.stderr or "")
        )
        pytest.fail(f"bootstrap.ps1 timed out after {exc.timeout}s: stdout={out!r} stderr={err!r}")


def test_bootstrap_ps1_exists_uses_lf_and_has_consent_and_redaction_guards() -> None:
    assert _BOOTSTRAP_PS1.is_file()
    raw = _BOOTSTRAP_PS1.read_bytes()
    assert b"\r\n" not in raw, "bootstrap.ps1 must use LF line endings (no CRLF)"
    text = raw.decode("utf-8")
    for marker in (
        "function Redact-Text",
        "function Test-ProjectRelPath",
        "function Emit-ConsentReport",
        "function Emit-FlagMissing",
        "needs_consent = $true",
        "SHA-256 mismatch",
        "unsafe path in uv archive",
    ):
        assert marker in text, f"bootstrap.ps1 is missing expected guard: {marker}"


@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell runtime check runs on Windows")
def test_bootstrap_ps1_parses_without_syntax_errors() -> None:
    ps = _powershell_exe()
    parse_cmd = (
        "$tokens = $null; $errors = $null; "
        "[void][System.Management.Automation.Language.Parser]::ParseFile("
        "$env:BOOTSTRAP_PS1_PATH, [ref]$tokens, [ref]$errors); "
        "if ($errors -and $errors.Count -gt 0) { "
        "  $errors | ForEach-Object { [Console]::Error.WriteLine($_.ToString()) }; "
        "  exit 1 "
        "}; "
        "Write-Output 'ok'"
    )
    env = _ps_env({"BOOTSTRAP_PS1_PATH": str(_BOOTSTRAP_PS1)})
    proc = subprocess.run(
        [ps, "-NoProfile", "-NonInteractive", "-Command", parse_cmd],
        env=env,
        stdin=subprocess.DEVNULL,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )
    assert proc.returncode == 0, f"stderr={proc.stderr!r} stdout={proc.stdout!r}"
    assert proc.stdout.strip() == "ok"


@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell runtime check runs on Windows")
def test_bootstrap_ps1_rejects_nonexistent_python_override(tmp_path: Path) -> None:
    root = tmp_path / "proj"
    root.mkdir()
    missing_py = root / "no-such-python.exe"
    proc = _run_bootstrap(root, "--python", str(missing_py))
    assert proc.returncode == 3, f"stdout={proc.stdout!r} stderr={proc.stderr!r}"
    payload = json.loads(proc.stdout)
    assert payload["ok"] is False
    assert payload["installed"] is False
    assert payload["reason"] == "python_too_old"
    assert payload["override"] is True
    assert list(root.iterdir()) == []


@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell runtime check runs on Windows")
@pytest.mark.parametrize(
    "argv",
    [
        ("--python",),
        ("--python", "--install-python"),
        ("--python=",),
    ],
)
def test_bootstrap_ps1_rejects_missing_python_flag_value(
    tmp_path: Path, argv: tuple[str, ...]
) -> None:
    root = tmp_path / "proj"
    root.mkdir()
    proc = _run_bootstrap(root, *argv)
    assert proc.returncode == 2, f"stdout={proc.stdout!r} stderr={proc.stderr!r}"
    payload = json.loads(proc.stdout)
    assert payload["ok"] is False
    assert payload["installed"] is False
    assert payload["reason"] == "python_flag_missing"


@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell runtime check runs on Windows")
@pytest.mark.parametrize(
    "bad_venv",
    [
        r"..\escape",
        r"a\..\..\escape",
        r"C:\escape",
    ],
)
def test_bootstrap_ps1_rejects_escaping_venv_dir(tmp_path: Path, bad_venv: str) -> None:
    root = tmp_path / "proj"
    root.mkdir()
    proc = _run_bootstrap(root, env_extra={"MCP_BOOTSTRAP_VENV_DIR": bad_venv})
    assert proc.returncode == 5, f"stdout={proc.stdout!r} stderr={proc.stderr!r}"
    payload = json.loads(proc.stdout)
    assert payload["ok"] is False
    assert payload["installed"] is False
    assert payload["reason"] == "provision_failed"


@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell runtime check runs on Windows")
def test_bootstrap_ps1_cold_start_emits_consent_card_without_downloading(tmp_path: Path) -> None:
    root = tmp_path / "cold"
    root.mkdir()
    fake_home = tmp_path / "fake-home"
    fake_home.mkdir()
    proc = _run_bootstrap(root, minimal_path=True, home_dir=fake_home)
    assert proc.returncode == 3, f"stdout={proc.stdout!r} stderr={proc.stderr!r}"
    payload = json.loads(proc.stdout)
    assert payload["ok"] is False
    assert payload["installed"] is False
    assert payload["reason"] == "python_missing"
    assert payload["needs_consent"] is True
    assert isinstance(payload["card"], str) and payload["card"].strip()
    assert "--install-python" in payload.get("next", "")
    assert list(root.iterdir()) == []
