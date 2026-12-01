"""Search keys reach the essay-writer process and stay off disk."""

from __future__ import annotations

import importlib.util
import json
import os
import socket
import zipfile
from pathlib import Path

from docx import Document

ROOT = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location("record_run", ROOT / "tools" / "record_run.py")
assert _SPEC is not None and _SPEC.loader is not None
record_run = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(record_run)

_VALUE = "consensus-value-9f3c"


def test_the_wrapper_fetches_the_key_and_does_not_store_it(tmp_path, monkeypatch):
    relay = record_run.SearchKeySocket({"CONSENSUS_API_KEY": _VALUE})
    try:
        body = record_run.write_key_wrapper(tmp_path, relay).read_text(encoding="utf-8")
        assert _VALUE not in body and _VALUE[-4:] not in body
        with socket.create_connection(("127.0.0.1", relay.port), 1) as conn:
            conn.sendall(relay.token.encode())
            fetched = json.loads(conn.recv(65536).decode() or "{}")
        assert fetched["CONSENSUS_API_KEY"] == _VALUE
        monkeypatch.setattr(record_run, "essay_setup", lambda **_kwargs: {"ok": True})
        monkeypatch.setattr(record_run, "attach_build_mcp", lambda *_args, **_kwargs: None)
        student = tmp_path / "student"
        home = tmp_path / "home"
        student.mkdir()
        home.mkdir()
        brief = tmp_path / "brief.md"
        brief.write_text("Question: ponds\n", encoding="utf-8")
        before_root = os.environ.get("ESSAY_WRITER_ROOT")
        assert record_run._prepare(student, brief, home, {}, Path("grok"), relay) is None
        assert os.environ.get("ESSAY_WRITER_ROOT") == before_root
        config = (home / "config.toml").read_text(encoding="utf-8")
        project = (student / ".grok" / "config.toml").read_text(encoding="utf-8")
        wrapper = (student / ".bin" / "essay-writer").read_text(encoding="utf-8")
        assert str(student / ".bin" / "essay-writer") in config
        assert _VALUE not in config and _VALUE[-4:] not in config
        assert _VALUE not in project and _VALUE not in wrapper
        child = record_run.child_env({"CONSENSUS_API_KEY": _VALUE, "PATH": "/usr/bin"}, home)
        assert "CONSENSUS_API_KEY" not in child and "9f3c" not in "".join(child.values())
    finally:
        relay.close()


def test_a_leaked_key_names_itself_for_rotation():
    assert record_run.rotation_line("CONSENSUS_API_KEY") == "CONSENSUS_API_KEY must be rotated"
    keys = {"CONSENSUS_API_KEY": _VALUE, "OPENALEX_API_KEY": "openalex-value-77ab"}
    assert record_run.key_leak(f"seen {_VALUE[-4:]}", keys) == "CONSENSUS_API_KEY"
    assert record_run.key_leak("openalex-value-77ab", keys) == "OPENALEX_API_KEY"
    assert record_run.key_leak("no key here", keys) is None


def _probe_text() -> str:
    return json.dumps(
        {
            "groups": [
                {"name": "essay-writer", "tools": sorted(record_run.writer_tools())},
                {"name": "essay-reviewer", "tools": sorted(record_run.reviewer_tools())},
            ],
            "prompt": "",
        }
    )


def _docx_text(path: Path) -> str:
    with zipfile.ZipFile(path) as archive:
        return "\n".join(
            archive.read(name).decode("utf-8", errors="replace")
            for name in archive.namelist()
            if name.endswith((".xml", ".rels"))
        )


def test_a_stage_message_does_not_keep_a_search_key(tmp_path, monkeypatch):
    calls = {"n": 0}

    def launch(_binary, _env, _args, _timeout):
        calls["n"] += 1
        if calls["n"] == 1:
            return 0, _probe_text()
        return 0, json.dumps({"stopReason": "end_turn", "num_turns": 1, "text": f"used {_VALUE}"})

    monkeypatch.setattr(record_run, "_prepare", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(record_run, "_launch", launch)
    dest = tmp_path / "out"
    home = tmp_path / "home"
    home.mkdir()
    brief = tmp_path / "okavango-brief-v1.md"
    brief.write_text("Question: water\n", encoding="utf-8")
    env = {"CONSENSUS_API_KEY": _VALUE, "PATH": "/usr/bin", "HOME": str(home)}
    code = record_run._record_brief(Path("grok"), home, brief, dest, env, {})
    saved = (dest / "stages" / "1.json").read_text(encoding="utf-8")
    assert _VALUE not in saved and _VALUE[-4:] not in saved
    assert code == 1
    assert "CONSENSUS_API_KEY must be rotated" in (dest / "error.txt").read_text(encoding="utf-8")


def test_a_copied_word_file_does_not_keep_a_search_key(tmp_path):
    student = tmp_path / "student"
    folder = student / "Essay-writer" / "course" / "output"
    folder.mkdir(parents=True)
    source = folder / "draft.docx"
    document = Document()
    document.add_paragraph(f"note {_VALUE} end")
    document.save(source)
    dest = tmp_path / "out"
    leaks: list[str] = []
    record_run._copy_tree(student, dest, {"CONSENSUS_API_KEY": _VALUE}, leaks)
    saved = dest / "Essay-writer" / "course" / "output" / "draft.docx"
    assert saved.is_file()
    text = _docx_text(saved)
    assert _VALUE not in text and _VALUE[-4:] not in text
    assert leaks == ["CONSENSUS_API_KEY"]
