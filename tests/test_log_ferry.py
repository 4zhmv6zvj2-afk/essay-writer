"""Zip ferry for catch-runs. Stable ids: AC1, AC2, AC3, AC4, AC5.

AC1: export zip holds the full debug.log and ml-events.jsonl for a fixture run.
AC2: those members are the whole files, not a 32KB stub, and a clipped write is refused.
AC3: default debug stays off unless setup or ESSAY_WRITER_DEBUG turns it on.
AC4: FO, docs, and health name zip-for-ferry and say not to paste.
AC5: a mid-office run with debug on exports a zip Grok Build can open.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import os
import zipfile
from pathlib import Path

from helpers import open_sequence

from essay_writer.diagnostics import debug_log
from essay_writer.diagnostics.debug_log import (
    CHAT_PASTE_CEILING,
    EXPORT_FILENAME,
    FERRY_FILENAME,
    INCOMPLETE_EXPORT_REASON,
    essay_debug_export,
    log_word_step,
    note_call,
)
from essay_writer.diagnostics.health import essay_health
from essay_writer.diagnostics.redaction import (
    FERRY_ZIP_TIP,
    LOG_FILENAME,
    ML_EVENTS_FILENAME,
    debug_enabled,
    debug_log_path,
    ferry_tip_sha,
    ml_events_path,
    operator_debug_default,
)
from essay_writer.server import HANDLERS, INSTRUCTIONS
from essay_writer.shells import front_office, front_office_call
from essay_writer.stages.stage_launch import start_stage_mid
from essay_writer.tools import DOORS

REPO = Path(__file__).resolve().parents[1]
PACK = "Essay-writer/MOD1004AA/versions/1/pack.json"
TAIL = b"FERRY-TAIL-PAST-32KB\n"
HEAD = b"FERRY-HEAD\n"
CURSOR_LAUNCH = {"command": ["agent", "--print", "stage"], "settings": None}
GROK_LAUNCH = {
    "command": [
        "grok",
        "--model",
        "grok-4.7",
        "--effort",
        "high",
        "--rules",
        "Apply.",
        "--no-memory",
    ],
    "settings": None,
}


def _started(command):
    return {
        "started": True,
        "reason": "",
        "pid": os.getpid(),
        "command": list(command),
        "stdout": None,
    }


def _cloud_setup(workspace: Path, monkeypatch, **extra) -> None:
    record = {
        "where": "grokbot-cloud-computer",
        "app_path": str(workspace),
        "app": str(workspace),
        "kb1": str(workspace / "KB1"),
        "mid_office_shell": "cursor",
    }
    record.update(extra)
    path = workspace / "setup.json"
    path.write_text(json.dumps(record) + "\n", encoding="utf-8")
    monkeypatch.delenv("ESSAY_WRITER_ROOT", raising=False)
    monkeypatch.delenv("ESSAY_WRITER_DEBUG", raising=False)
    monkeypatch.delenv("ESSAY_WRITER_OPERATOR_E2E", raising=False)
    monkeypatch.setattr("essay_writer.workspace.paths.saved_setup_path", lambda: path)


def _log_members(archive: zipfile.ZipFile) -> list[str]:
    return [
        name
        for name in archive.namelist()
        if name == LOG_FILENAME
        or name.endswith("/" + LOG_FILENAME)
        or name == ML_EVENTS_FILENAME
        or name.endswith("/" + ML_EVENTS_FILENAME)
    ]


def _assert_log_members_match_disk(archive: zipfile.ZipFile, workspace: Path) -> None:
    """The member is the whole on-disk log, redacted from session text."""
    names = _log_members(archive)
    assert any(name.endswith(LOG_FILENAME) for name in names)
    assert any(name.endswith(ML_EVENTS_FILENAME) for name in names)
    for name in names:
        disk = workspace / name
        payload = archive.read(name)
        assert disk.is_file()
        expected = debug_log.redact_bytes(disk.read_bytes())
        assert payload == expected
        assert payload
        info = archive.getinfo(name)
        assert info.file_size == len(payload)


def test_export_zip_contains_full_debug_log_and_ml_events(workspace, monkeypatch):
    """AC1. One export packs the full debug.log and ml-events.jsonl for a fixture run."""
    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    sequence = open_sequence()
    pack = workspace / PACK
    pack.parent.mkdir(parents=True, exist_ok=True)
    pack.write_text("{}\n", encoding="utf-8")
    front_office_call("essay_health", {})
    note_call(
        "essay_stage",
        {"essay_id": sequence, "stage": "critical-review", "step": "read"},
        result={"ok": True, "essay_id": sequence, "wrote": False, "pack_path": PACK},
    )
    log_word_step("render", sequence, stage="critical-review")
    exported = essay_debug_export()
    assert exported["ok"] is True
    assert exported["complete"] is True
    assert exported["ferry"] == "zip"
    assert exported["paste"] is False
    assert exported["sliced"] is False
    assert sequence in exported["essay_ids"]
    assert PACK in exported["pack_paths"]
    assert exported["ferry_tip"] == FERRY_ZIP_TIP
    archive_path = workspace / EXPORT_FILENAME
    with zipfile.ZipFile(archive_path) as archive:
        _assert_log_members_match_disk(archive, workspace)
        manifest = json.loads(archive.read(FERRY_FILENAME))
        assert manifest["complete"] is True
        assert manifest["paste"] is False
        assert manifest["sliced"] is False
        assert manifest["ferry"] == "zip"
        assert sequence in manifest["essay_ids"]
        assert PACK in manifest["pack_paths"]
        sequence_log = archive.read(f"Essay-writer/MOD1004AA/versions/1/{LOG_FILENAME}")
        sequence_events = archive.read(f"Essay-writer/MOD1004AA/versions/1/{ML_EVENTS_FILENAME}")
    assert sequence.encode() in sequence_log
    assert PACK.encode() not in sequence_log
    assert sequence.encode() in sequence_events
    assert PACK.encode() not in sequence_events
    assert b"FERRY-TAIL" not in json.dumps(exported).encode()


def test_zip_contents_are_complete_not_a_truncated_stub(workspace, monkeypatch):
    """AC2. Zip members are the whole logs. A write clipped at the paste ceiling is refused."""
    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    line = b"ferry-pad essay_id=MOD1004AA-1 pack_path=Essay-writer/MOD1004AA/versions/1/pack.json\n"
    blob = HEAD + (line * 800) + TAIL
    assert len(blob) > CHAT_PASTE_CEILING
    assert TAIL in blob[CHAT_PASTE_CEILING:]
    debug_log_path().write_bytes(blob)
    ml_events_path().write_bytes(blob)
    exported = essay_debug_export()
    assert exported["ok"] is True
    assert exported["sliced"] is False
    assert "MOD1004AA-1" in exported["essay_ids"]
    assert PACK in exported["pack_paths"]
    archive_path = workspace / EXPORT_FILENAME
    with zipfile.ZipFile(archive_path) as archive:
        for name in (LOG_FILENAME, ML_EVENTS_FILENAME):
            info = archive.getinfo(name)
            payload = archive.read(name)
            assert payload == blob
            assert payload.startswith(HEAD)
            assert payload.endswith(TAIL)
            assert info.file_size == len(blob)
            assert info.file_size > CHAT_PASTE_CEILING
            assert info.compress_size < info.file_size
        manifest = json.loads(archive.read(FERRY_FILENAME))
    assert manifest["chat_paste_ceiling"] == CHAT_PASTE_CEILING
    assert manifest["sliced"] is False
    logged = {item["name"]: item for item in manifest["members"]}
    assert logged[LOG_FILENAME]["bytes"] == len(blob)
    assert logged[LOG_FILENAME]["sha256"] == hashlib.sha256(blob).hexdigest()
    assert logged[ML_EVENTS_FILENAME]["bytes"] == len(blob)
    export_src = inspect.getsource(essay_debug_export)
    write_src = inspect.getsource(debug_log._write_debug_zip)
    assert "read_bytes" in export_src
    assert "CHAT_PASTE_CEILING" not in export_src
    assert "ZIP_DEFLATED" in write_src
    assert "[:CHAT_PASTE_CEILING]" not in write_src

    real_write = debug_log._write_debug_zip

    def _clip(path, members):
        real_write(path, [(name, payload[:CHAT_PASTE_CEILING]) for name, payload in members])

    monkeypatch.setattr(debug_log, "_write_debug_zip", _clip)
    refused = essay_debug_export()
    assert refused["ok"] is False
    assert refused["refused"] == "debug-export"
    assert refused["reason"] == INCOMPLETE_EXPORT_REASON
    assert not archive_path.exists()
    assert debug_log_path().read_bytes() == blob
    assert ml_events_path().read_bytes() == blob


def test_ac3_default_debug_stays_off_unless_setup_or_env(workspace, monkeypatch):
    """AC3. Cloud where stays off. ESSAY_WRITER_DEBUG or setup debug turns logs on. Explicit off wins."""
    _cloud_setup(workspace, monkeypatch)
    assert operator_debug_default() is False
    assert debug_enabled() is False
    report = front_office_call("essay_health", {})
    assert report["alive"] is True
    assert report["ferry_tip"] == FERRY_ZIP_TIP
    assert not debug_log_path().exists()
    assert not ml_events_path().exists()
    monkeypatch.setattr("essay_writer.diagnostics.redaction.land_sha", lambda: "unknown")
    refused = essay_debug_export()
    assert refused["ok"] is False
    assert refused["refused"] == "debug-export"
    assert not (workspace / EXPORT_FILENAME).exists()

    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    assert debug_enabled() is True
    front_office_call("essay_health", {})
    assert "essay_health" in debug_log_path().read_text(encoding="utf-8")
    assert "essay_health" in ml_events_path().read_text(encoding="utf-8")

    debug_log_path().unlink()
    ml_events_path().unlink()
    monkeypatch.delenv("ESSAY_WRITER_DEBUG", raising=False)
    _cloud_setup(workspace, monkeypatch, debug=True)
    assert operator_debug_default() is False
    assert debug_enabled() is True
    front_office_call("essay_health", {})
    assert debug_log_path().is_file()
    assert ml_events_path().is_file()

    debug_log_path().unlink()
    ml_events_path().unlink()
    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "0")
    assert debug_enabled() is False
    front_office_call("essay_health", {})
    note_call("essay_health", {}, result={"ok": True, "alive": True, "wrote": False})
    assert not debug_log_path().exists()
    assert not ml_events_path().exists()

    monkeypatch.delenv("ESSAY_WRITER_DEBUG", raising=False)
    _cloud_setup(workspace, monkeypatch, operator_e2e=True)
    assert operator_debug_default() is True
    assert debug_enabled() is True
    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "0")
    assert debug_enabled() is False
    front_office_call("essay_health", {})
    assert not debug_log_path().exists()
    assert not ml_events_path().exists()


def test_ac4_fo_docs_health_tip_names_zip_for_ferry(workspace, monkeypatch):
    sha = ferry_tip_sha()
    assert sha == hashlib.sha256(FERRY_ZIP_TIP.encode("utf-8")).hexdigest()[:12]
    assert "zip-for-ferry" in FERRY_ZIP_TIP
    assert "Do not paste a truncated run log into chat." in FERRY_ZIP_TIP
    assert "essay_debug_export" in FERRY_ZIP_TIP
    assert "debug.log" not in FERRY_ZIP_TIP
    assert "private-name-marker" not in FERRY_ZIP_TIP
    assert FERRY_ZIP_TIP in INSTRUCTIONS
    assert "debug.log" not in INSTRUCTIONS
    assert "ferry_tip on essay_health is only for the person installing the tool" in INSTRUCTIONS
    assert "Do not say it in student chat." in INSTRUCTIONS
    bot = (REPO / "docs" / "templates" / "bot.md").read_text(encoding="utf-8")
    assert FERRY_ZIP_TIP in bot
    assert "ml-events.jsonl" not in bot
    door = next(item for item in DOORS if item["tool"] == "essay_debug_export")
    assert "zip-for-ferry" in door["description"]
    assert "Do not paste a truncated run log into chat." in door["description"]
    assert "Cursor" not in door["description"]
    assert "debug.log" not in door["description"]
    monkeypatch.delenv("ESSAY_WRITER_DEBUG", raising=False)
    report = essay_health()
    assert report["ferry_tip"] == FERRY_ZIP_TIP
    assert report["ferry_tip_sha"] == sha
    assert "debug.log" not in json.dumps(report)
    assert debug_enabled() is False
    assert not debug_log_path().exists()
    assert not ml_events_path().exists()


def test_ac5_mid_office_export_zip_opens_both_logs(workspace, monkeypatch):
    """AC5. Mid-office with debug on exports a zip. Grok Build opens both logs. No paste."""
    from essay_writer.diagnostics.build_status import finish_mid_process, reset_status

    reset_status()
    try:
        _cloud_setup(workspace, monkeypatch)
        monkeypatch.setattr("essay_writer.stages.stage_launch.spawn_grok", _started)
        sequence = open_sequence()
        assert debug_enabled() is False
        cursor_off = start_stage_mid(sequence, "critical-review", launch=CURSOR_LAUNCH)
        build_off = start_stage_mid(sequence, "6", launch=GROK_LAUNCH)
        finish_mid_process(sequence)
        assert cursor_off["ok"] is False and cursor_off["started"] is False
        assert cursor_off["reason"] == "not-grok-build"
        assert build_off["started"] is True and build_off["shell"] == "grok"
        assert not debug_log_path(sequence).exists()
        assert not ml_events_path(sequence).exists()

        monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
        assert debug_enabled() is True
        cursor_on = start_stage_mid(sequence, "critical-review", launch=CURSOR_LAUNCH)
        build_on = start_stage_mid(sequence, "6", launch=GROK_LAUNCH)
        finish_mid_process(sequence)
        assert cursor_on["ok"] is False and cursor_on["started"] is False
        assert cursor_on["reason"] == "not-grok-build"
        assert build_on["started"] is True and build_on["shell"] == "grok"
        log_word_step("render", sequence, stage="critical-review")
        pack = workspace / PACK
        pack.parent.mkdir(parents=True, exist_ok=True)
        pack.write_text("{}\n", encoding="utf-8")
        for path in (debug_log_path(sequence), ml_events_path(sequence)):
            original = path.read_bytes()
            blob = original + (b"ferry-pad\n" * 5000) + TAIL
            assert len(blob) > CHAT_PASTE_CEILING
            path.write_bytes(blob)

        exported = front_office_call("essay_debug_export", {})
        assert exported["ok"] is True
        assert exported["complete"] is True
        assert exported["ferry"] == "zip"
        assert exported["paste"] is False
        assert sequence in exported["essay_ids"]
        assert PACK in exported["pack_paths"]
        reply = json.dumps(exported).encode()
        assert TAIL not in reply
        assert b"ferry-pad" not in reply

        archive_path = workspace / EXPORT_FILENAME
        sequence_debug = f"Essay-writer/MOD1004AA/versions/1/{LOG_FILENAME}"
        sequence_events = f"Essay-writer/MOD1004AA/versions/1/{ML_EVENTS_FILENAME}"
        with zipfile.ZipFile(archive_path) as archive:
            _assert_log_members_match_disk(archive, workspace)
            debug_bytes = archive.read(sequence_debug)
            event_bytes = archive.read(sequence_events)
            assert archive.getinfo(sequence_debug).file_size > CHAT_PASTE_CEILING
            assert archive.getinfo(sequence_events).file_size > CHAT_PASTE_CEILING
            manifest = json.loads(archive.read(FERRY_FILENAME))
        assert b"shell=Build" in debug_bytes
        assert b"shell_event=start" in debug_bytes
        assert PACK.encode() not in debug_bytes
        assert debug_bytes.endswith(TAIL)
        assert event_bytes.endswith(TAIL)
        assert sequence.encode() in event_bytes
        assert manifest["paste"] is False
        assert manifest["sliced"] is False
        assert sequence in manifest["essay_ids"]
        assert PACK in manifest["pack_paths"]
        logged = {item["name"]: item["bytes"] for item in manifest["members"]}
        assert logged[sequence_debug] == len(debug_bytes)
        assert logged[sequence_events] == len(event_bytes)

        assert HANDLERS["essay_debug_export"] is essay_debug_export
        assert front_office()["handlers"]["essay_debug_export"] is essay_debug_export
        launch_src = (REPO / "src" / "essay_writer" / "stages" / "stage_launch.py").read_text(
            encoding="utf-8"
        )
        assert "def essay_debug_export" not in launch_src
    finally:
        reset_status()


TOKENS = (
    "sk-" + "a" * 24,
    "ghp_" + "A" * 24,
    "github_pat_" + "B" * 30,
    "AKIA" + "C" * 16,
    "xoxb-" + "1" * 20,
)


def _sensitive_log_lines() -> str:
    lines = [
        "open /Users/alice/Documents/Essay-writer/MOD1004AA/brief.md",
        "pack /Volumes/Data/work/pack.json",
        "contact reader@example.com",
        "CONSENSUS_API_KEY=plain-consensus-value",
        "x-api-key: raw-header-value",
        "auth Bearer raw-bearer-value",
        *[f"token {token}" for token in TOKENS],
    ]
    return "\n".join(lines) + "\n"


def test_ac6_export_redacts_paths_emails_and_tokens(workspace, monkeypatch):
    """AC6. Every zip member is redacted: home paths, emails, and secret tokens."""
    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    sensitive = _sensitive_log_lines()
    debug_log_path().write_text(sensitive, encoding="utf-8")
    ml_events_path().write_text(
        '{"tool":"essay_search","note":"mail reader@example.com from /home/bob/paper.md"}\n',
        encoding="utf-8",
    )

    exported = essay_debug_export()

    assert exported["ok"] is True
    archive_path = workspace / EXPORT_FILENAME
    with zipfile.ZipFile(archive_path) as archive:
        for name in (LOG_FILENAME, ML_EVENTS_FILENAME):
            body = archive.read(name).decode("utf-8")
            for token in TOKENS:
                assert token not in body
            assert "reader@example.com" not in body
            assert "plain-consensus-value" not in body
            assert "raw-header-value" not in body
            assert "raw-bearer-value" not in body
            assert "/Users/alice" not in body
            assert "/home/bob" not in body
            assert "/Volumes/Data" not in body
            assert "<home>" in body
            assert "[redacted]" in body
        log_body = archive.read(LOG_FILENAME).decode("utf-8")
        assert "<volume>" in log_body
        assert "CONSENSUS_API_KEY" in log_body
        assert "x-api-key" in log_body
        assert "<home>/Documents/Essay-writer/MOD1004AA/brief.md" in log_body
        assert "<volume>/work/pack.json" in log_body
        manifest = json.loads(archive.read(FERRY_FILENAME))
        for record in manifest["members"]:
            payload = archive.read(record["name"])
            assert record["bytes"] == len(payload)
            assert record["sha256"] == hashlib.sha256(payload).hexdigest()
        for payload in (archive.read(name) for name in archive.namelist()):
            assert b"/Users/alice" not in payload
            assert b"reader@example.com" not in payload


def test_redact_text_handles_each_source_kind():
    """Source kinds are redacted one by one, and redaction is idempotent."""
    text = (
        "open /Users/alice/x and /home/bob/y and /Volumes/Data/z\n"
        "mail reader@example.com\n"
        "CONSENSUS_API_KEY=arbitrary-value\n"
        '  "ESSAY_WRITER_UNPAYWALL_EMAIL": "second@example.com"\n'
        "Authorization: Bearer opaque-token\n"
        "x-api-key: header-token\n"
        "https://api.openalex.org/works?search=x&api_key=url-key-value\n"
        "OPENALEX_API_KEY=env-openalex-value\n"
    )
    from essay_writer.diagnostics import redaction

    cleaned = redaction.redact_text(text)
    assert "/Users/alice" not in cleaned
    assert "/home/bob" not in cleaned
    assert "/Volumes/Data" not in cleaned
    assert "reader@example.com" not in cleaned
    assert "second@example.com" not in cleaned
    assert "arbitrary-value" not in cleaned
    assert "opaque-token" not in cleaned
    assert "header-token" not in cleaned
    assert "url-key-value" not in cleaned
    assert "env-openalex-value" not in cleaned
    assert "api_key=[redacted]" in cleaned
    assert "OPENALEX_API_KEY=[redacted]" in cleaned
    assert "CONSENSUS_API_KEY=[redacted]" in cleaned
    assert '"ESSAY_WRITER_UNPAYWALL_EMAIL": "[redacted]"' in cleaned
    assert "Bearer [redacted]" in cleaned
    assert "<home>/x" in cleaned
    assert redaction.redact_text(cleaned) == cleaned
