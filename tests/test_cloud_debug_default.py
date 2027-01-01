"""Cloud-computer where does not turn operator debug on.

AC1: where=grokbot-cloud-computer, ESSAY_WRITER_DEBUG unset, no debug:true
     leaves debug.log and ml-events.jsonl unwritten.
AC2: ESSAY_WRITER_DEBUG or setup debug:true still writes both files.
AC3: Grok Bot and Grok Build share that default.
"""

from __future__ import annotations

import json
from pathlib import Path

from helpers import open_sequence

from essay_writer.diagnostics.debug_log import essay_debug_export
from essay_writer.diagnostics.operator_event import emit, events_enabled
from essay_writer.diagnostics.redaction import (
    LOG_FILENAME,
    ML_EVENTS_FILENAME,
    debug_enabled,
    debug_log_path,
    ml_events_path,
    operator_debug_default,
)
from essay_writer.diagnostics.vnext_health import vnext_essay_health as vnext_health
from essay_writer.install.first_run import main as first_run_main
from essay_writer.workspace.paths import load_saved_setup

REPO = Path(__file__).resolve().parents[1]


def _health_logged() -> dict:
    report = vnext_health()
    emit({"t": "", "tool": "essay_system", "phase": "read", "ok": bool(report.get("alive"))})
    return report


def _load_cloud_setup(workspace: Path, monkeypatch, **extra) -> Path:
    """Friend-cloud setup.json. ESSAY_WRITER_ROOT stays unset so the record is read."""
    record = {
        "where": "grokbot-cloud-computer",
        "app_path": str(workspace),
        "app": str(workspace),
        "kb1": str(workspace / "KB1"),
        "mid_office_shell": extra.pop("mid_office_shell", "grok_build"),
    }
    record.update(extra)
    path = workspace / "setup.json"
    path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    monkeypatch.delenv("ESSAY_WRITER_ROOT", raising=False)
    monkeypatch.delenv("ESSAY_WRITER_DEBUG", raising=False)
    monkeypatch.delenv("ESSAY_WRITER_OPERATOR_E2E", raising=False)
    monkeypatch.setattr("essay_writer.workspace.paths.saved_setup_path", lambda: path)
    return path


def _assert_operator_logs_absent(workspace: Path) -> None:
    assert debug_log_path() == workspace / LOG_FILENAME
    assert ml_events_path() == workspace / ML_EVENTS_FILENAME
    assert not debug_log_path().exists()
    assert not ml_events_path().exists()


def test_cloud_where_leaves_debug_log_and_ml_events_off(workspace, monkeypatch):
    """AC1. Cloud where alone does not write debug.log or ml-events.jsonl."""
    path = _load_cloud_setup(workspace, monkeypatch)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["where"] == "grokbot-cloud-computer"
    assert saved.get("debug") is not True
    loaded = load_saved_setup()
    assert loaded is not None
    assert loaded["where"] == "grokbot-cloud-computer"
    assert loaded.get("debug") is not True
    assert operator_debug_default() is False
    assert debug_enabled() is False
    assert events_enabled() is False

    report = _health_logged()
    assert report["alive"] is True
    _assert_operator_logs_absent(workspace)

    note = (REPO / "docs" / "operator-log.md").read_text(encoding="utf-8")
    assert "grokbot-cloud-computer" in note
    assert "does not turn it on by itself" in note


def test_env_or_setup_debug_turns_operator_logs_on(workspace, monkeypatch):
    """AC2. ESSAY_WRITER_DEBUG or setup debug:true still writes both operator files."""
    _load_cloud_setup(workspace, monkeypatch)
    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    assert operator_debug_default() is False
    assert debug_enabled() is True
    assert events_enabled() is True
    _health_logged()
    debug_text = debug_log_path().read_text(encoding="utf-8")
    ml_text = ml_events_path().read_text(encoding="utf-8")
    assert "essay_system" in debug_text
    assert '"tool":"essay_system"' in ml_text

    debug_log_path().unlink()
    ml_events_path().unlink()
    monkeypatch.delenv("ESSAY_WRITER_DEBUG", raising=False)
    path = _load_cloud_setup(workspace, monkeypatch, debug=True)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["where"] == "grokbot-cloud-computer"
    assert saved["debug"] is True
    assert operator_debug_default() is False
    assert debug_enabled() is True
    assert events_enabled() is True
    _health_logged()
    assert "essay_system" in debug_log_path().read_text(encoding="utf-8")
    assert '"tool":"essay_system"' in ml_events_path().read_text(encoding="utf-8")


def test_ac7_cloud_where_keeps_logs_off_for_copy_and_export(workspace, monkeypatch, capsys):
    """AC7. Cloud where alone stays off for copy and export. Env and setup debug still turn logs on."""
    _load_cloud_setup(workspace, monkeypatch)
    assert operator_debug_default() is False
    assert debug_enabled() is False
    assert events_enabled() is False
    seq = open_sequence()
    out = workspace / "Essay-writer" / "MOD1004AA" / "versions" / "1" / "output"
    out.mkdir(parents=True)
    (out / "annotation.docx").write_bytes(b"ann")
    mac = workspace / "mac-off"
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(mac))
    first_run_main(["--copy-to-mac", str(out)])
    capsys.readouterr()
    monkeypatch.setattr("essay_writer.diagnostics.redaction.land_sha", lambda: "unknown")
    refused = essay_debug_export()
    assert refused["ok"] is False
    _assert_operator_logs_absent(workspace)

    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    assert debug_enabled() is True
    assert events_enabled() is True
    _health_logged()
    assert debug_log_path().is_file()
    assert ml_events_path().is_file()

    debug_log_path().unlink()
    ml_events_path().unlink()
    monkeypatch.delenv("ESSAY_WRITER_DEBUG", raising=False)
    _load_cloud_setup(workspace, monkeypatch, debug=True)
    assert operator_debug_default() is False
    assert debug_enabled() is True
    assert events_enabled() is True
    _health_logged()
    assert "essay_system" in debug_log_path().read_text(encoding="utf-8")
    assert '"tool":"essay_system"' in ml_events_path().read_text(encoding="utf-8")
    assert seq.startswith("MOD1004AA-")


def test_ac3_build_covered_cursor_and_grok_build_share_debug_default(workspace, monkeypatch):
    """AC3. Grok Bot and Grok Build share debug_enabled. Cloud where stays off."""
    _load_cloud_setup(workspace, monkeypatch, mid_office_shell="cursor")
    assert debug_enabled() is False
    assert events_enabled() is debug_enabled()
    sequence = open_sequence()
    emit(
        {
            "t": "",
            "tool": "mid-office",
            "essay_id": sequence,
            "phase": "read",
            "ok": True,
            "wrote": False,
            "shell": "Build",
            "shell_event": "start",
        }
    )
    _assert_operator_logs_absent(workspace)

    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    assert debug_enabled() is True
    assert events_enabled() is True
    emit(
        {
            "t": "",
            "tool": "mid-office",
            "essay_id": sequence,
            "phase": "read",
            "ok": True,
            "wrote": False,
            "shell": "Build",
            "shell_event": "start",
        }
    )
    text = debug_log_path(sequence).read_text(encoding="utf-8")
    assert "shell=Build" in text and "shell_event=start" in text
    shells = []
    for line in ml_events_path(sequence).read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if row.get("shell_event") == "start":
            shells.append((row.get("shell"), row.get("shell_event")))
    assert ("Build", "start") in shells

    debug_log_path(sequence).unlink()
    ml_events_path(sequence).unlink()

    for disabled_value in (None, "0"):
        if disabled_value is None:
            monkeypatch.delenv("ESSAY_WRITER_DEBUG", raising=False)
        else:
            monkeypatch.setenv("ESSAY_WRITER_DEBUG", disabled_value)
        assert debug_enabled() is False
        assert events_enabled() is debug_enabled()
        emit({"t": "", "tool": "essay_system", "phase": "read", "ok": True})
        emit(
            {
                "t": "",
                "tool": "mid-office",
                "essay_id": sequence,
                "phase": "read",
                "ok": True,
                "wrote": False,
                "shell": "Build",
                "shell_event": "done",
            }
        )
        _assert_operator_logs_absent(workspace)
        assert not debug_log_path(sequence).exists()
        assert not ml_events_path(sequence).exists()

    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    assert debug_enabled() is True
    assert events_enabled() is debug_enabled()
    emit({"t": "", "tool": "essay_system", "phase": "read", "ok": True})
    assert "essay_system" in debug_log_path().read_text(encoding="utf-8")
    assert '"tool":"essay_system"' in ml_events_path().read_text(encoding="utf-8")
