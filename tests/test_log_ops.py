"""Operator log export and off-door handoff rows. Stable ids: AC5, AC6, AC8."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest
from helpers import mac_handoff_sequence_dir, open_sequence

from essay_writer.diagnostics.debug_log import (
    EXPORT_FILENAME,
    FERRY_FILENAME,
    SNAPSHOT_FILENAME,
    essay_debug_export,
    note_call,
)
from essay_writer.diagnostics.operator_event import handoff_outcome
from essay_writer.diagnostics.redaction import (
    LOG_FILENAME,
    ML_EVENTS_FILENAME,
    debug_log_path,
    ml_events_path,
)
from essay_writer.install.first_run import main as first_run_main
from essay_writer.mcp.server_vnext import WRITER_TOOL_NAMES
from essay_writer.server import main as server_main

LAND = "abc123land"


def _output(workspace: Path) -> Path:
    return workspace / "Essay-writer" / "MOD1004AA" / "versions" / "1" / "output"


def _rows(essay_id: str | None = None) -> list[dict]:
    path = ml_events_path(essay_id)
    if not path.is_file():
        return []
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def test_ac5_debug_export_zips_present_logs(workspace, monkeypatch, capsys):
    """AC5. With debug on, one export packs debug.log, ml-events.jsonl, and the land snapshot."""
    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    monkeypatch.setattr("essay_writer.diagnostics.redaction.land_sha", lambda: LAND)
    note_call("essay_system", {"action": "health"}, result={"ok": True, "alive": True})
    assert debug_log_path().is_file()
    assert ml_events_path().is_file()

    exported = essay_debug_export()
    assert exported["ok"] is True
    assert exported["name"] == EXPORT_FILENAME
    assert exported["entries"] == [
        LOG_FILENAME,
        ML_EVENTS_FILENAME,
        SNAPSHOT_FILENAME,
        FERRY_FILENAME,
    ]
    assert "debug.log" not in (exported.get("next") or "")
    archive_path = workspace / EXPORT_FILENAME
    with zipfile.ZipFile(archive_path) as archive:
        assert archive.namelist() == [
            LOG_FILENAME,
            ML_EVENTS_FILENAME,
            SNAPSHOT_FILENAME,
            FERRY_FILENAME,
        ]
        assert b"essay_system" in archive.read(LOG_FILENAME)
        assert b"essay_system" in archive.read(ML_EVENTS_FILENAME)
        snapshot = json.loads(archive.read(SNAPSHOT_FILENAME))
    assert snapshot == {"alive": True, "land": LAND, "tools": snapshot["tools"]}
    assert snapshot["tools"] >= 1

    ml_events_path().unlink()
    capsys.readouterr()
    server_main(["--debug-export"])
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    with zipfile.ZipFile(archive_path) as archive:
        assert ML_EVENTS_FILENAME not in archive.namelist()
        assert LOG_FILENAME in archive.namelist()
        assert SNAPSHOT_FILENAME in archive.namelist()
        assert FERRY_FILENAME in archive.namelist()
    assert not ml_events_path().exists()

    debug_log_path().unlink()
    archive_path.unlink()
    monkeypatch.setattr("essay_writer.diagnostics.redaction.land_sha", lambda: "unknown")
    with pytest.raises(SystemExit) as caught:
        server_main(["--debug-export"])
    assert caught.value.code == 1
    refused = json.loads(capsys.readouterr().out)
    assert refused["ok"] is False
    assert refused["refused"] == "debug-export"
    assert "not on disk" in refused["reason"]
    assert not archive_path.exists()
    assert not debug_log_path().exists()
    assert not ml_events_path().exists()


def test_ac6_copy_to_mac_writes_one_ml_events_row(workspace, tmp_path, monkeypatch, capsys):
    """AC6. --copy-to-mac writes one ml-events row. It is not a tool door."""
    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    mac = tmp_path / "mac"
    mac.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(mac))
    seq = open_sequence()
    out = _output(workspace)
    out.mkdir(parents=True)
    (out / "annotation.docx").write_bytes(b"ann-bytes")

    code = first_run_main(["--copy-to-mac", str(out)])
    assert code == 0
    capsys.readouterr()
    copied = [row for row in _rows(seq) if row.get("flag") == "--copy-to-mac"]
    assert len(copied) == 1
    assert copied[0]["handoff"] == "copy_only"
    assert copied[0]["tool"] == "essay-writer"
    assert copied[0]["essay_id"] == seq
    assert "outcome" not in copied[0]
    assert (mac_handoff_sequence_dir(mac, seq) / "annotation.docx").read_bytes() == b"ann-bytes"
    assert "--copy-to-mac" not in WRITER_TOOL_NAMES

    monkeypatch.delenv("ESSAY_WRITER_MAC_DIR", raising=False)
    first_run_main(["--copy-to-mac", str(out)])
    refused = [
        row
        for row in _rows(seq)
        if row.get("flag") == "--copy-to-mac" and row.get("handoff") == "refused"
    ]
    assert len(refused) == 1
    assert refused[0]["essay_id"] == seq
    assert handoff_outcome({"ok": True, "copied": True, "rebuilt": True}) == "rebuilt"
    assert handoff_outcome({"ok": True, "copied": True}) == "copy_only"
    assert handoff_outcome({"ok": False, "copied": False}) == "refused"


def test_ac8_handoff_outcomes():
    """AC8. Handoff outcome tags distinguish rebuilt, copy_only, and refused."""
    assert handoff_outcome({"ok": True, "copied": True, "rebuilt": True}) == "rebuilt"
    assert handoff_outcome({"ok": True, "copied": True}) == "copy_only"
    assert handoff_outcome({"ok": False, "copied": False}) == "refused"
