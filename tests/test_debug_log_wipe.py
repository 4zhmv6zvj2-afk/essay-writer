"""Wipe for the app-folder run logs. Speech only; no settings toggle."""

import json

from helpers import open_sequence

from essay_writer.diagnostics.debug_log import (
    debug_log_wipe_speech,
    essay_debug_wipe,
    wipe_operator_log_files,
)
from essay_writer.diagnostics.operator_event import emit
from essay_writer.diagnostics.redaction import LOG_FILENAME, ML_EVENTS_FILENAME
from essay_writer.install.setup import SETUP_PROMPT, essay_setup
from essay_writer.mcp.server_vnext import WRITER_TOOL_SPECS, dispatch_writer_tool

PHRASES = (
    "delete the logs",
    "clear debug log",
    "Clear the debug log.",
    "wipe the run log",
    "please delete debug log",
)


def test_debug_log_wipe_speech_matches_clear_synonyms():
    for phrase in PHRASES:
        assert debug_log_wipe_speech(phrase) is True
    assert debug_log_wipe_speech("delete this module") is False
    assert debug_log_wipe_speech("") is False


def test_debug_wipe_clears_both_operator_logs_in_one_phrase(workspace, monkeypatch):
    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    open_sequence()
    emit({"t": "", "tool": "essay_system", "phase": "read", "ok": True})
    log_path = workspace / LOG_FILENAME
    ml_path = workspace / ML_EVENTS_FILENAME
    assert log_path.is_file()
    assert log_path.stat().st_size > 0
    assert ml_path.is_file()

    wiped = essay_debug_wipe("clear debug log")
    assert wiped["ok"] is True
    assert wiped["cleared"] is True
    assert wiped["wrote"] is True
    assert wiped["cleared_debug"] is True
    assert wiped["cleared_ml_events"] is True
    assert not log_path.exists()
    assert not ml_path.exists()

    again = essay_debug_wipe("delete the logs")
    assert again["ok"] is True
    assert again["cleared"] is False
    assert again["wrote"] is False
    assert "debug.log" not in json.dumps(wiped)
    assert "ml-events" not in json.dumps(wiped)
    assert "debug.log" not in json.dumps(again)
    assert "debug.log" not in wiped["next"]
    assert wiped["next"] == "Cleared the run logs."


def test_wipe_operator_log_files_is_idempotent_when_ml_jsonl_is_missing(workspace):
    log_path = workspace / LOG_FILENAME
    log_path.write_text("line\n", encoding="utf-8")
    removed = wipe_operator_log_files()
    assert removed == {LOG_FILENAME: True, ML_EVENTS_FILENAME: False}
    assert not log_path.exists()
    assert wipe_operator_log_files() == {LOG_FILENAME: False, ML_EVENTS_FILENAME: False}


def test_refused_speech_does_not_touch_the_logs(workspace, monkeypatch):
    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    emit({"t": "", "tool": "essay_system", "phase": "read", "ok": True})
    log_path = workspace / LOG_FILENAME
    ml_path = workspace / ML_EVENTS_FILENAME
    assert log_path.is_file()
    assert ml_path.is_file()

    refused = essay_debug_wipe("archive the module")
    assert refused["ok"] is False
    assert refused["refused"] == "debug-wipe"
    assert log_path.is_file()
    assert ml_path.is_file()


def test_no_wipe_button_or_settings_toggle(workspace):
    preview = essay_setup(
        app_path=str(workspace / "app"),
        kb1_path=str(workspace / "kb1"),
        step="preview",
    )
    assert preview["ok"] is True
    assert "wipe" not in json.dumps(preview).casefold()
    assert "wipe" not in SETUP_PROMPT.casefold()

    system_spec = next(spec for spec in WRITER_TOOL_SPECS if spec.name == "essay_system")
    assert "wipe" not in (system_spec.description or "").casefold()
    assert "wipe" not in json.dumps(system_spec.input_schema).casefold()

    dispatched = dispatch_writer_tool(
        "essay_system",
        {
            "action": "setup",
            "app_path": str(workspace / "app"),
            "kb1_path": str(workspace / "kb1"),
            "step": "preview",
        },
    )
    assert dispatched.is_error is False
    assert "wipe" not in json.dumps(dispatched.structured_content).casefold()
