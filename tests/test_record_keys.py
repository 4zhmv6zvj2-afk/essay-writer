"""Search keys reach the essay-writer process and stay off disk."""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location("record_run", ROOT / "tools" / "record_run.py")
assert _SPEC is not None and _SPEC.loader is not None
record_run = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(record_run)

_VALUE = "consensus-value-9f3c"


def test_the_wrapper_fetches_the_key_and_does_not_store_it(tmp_path, monkeypatch):
    door = record_run.KeyDoor({"CONSENSUS_API_KEY": _VALUE})
    try:
        body = record_run.write_key_wrapper(tmp_path, door).read_text(encoding="utf-8")
        assert _VALUE not in body and _VALUE[-4:] not in body
        assert door.fetch()["CONSENSUS_API_KEY"] == _VALUE
        monkeypatch.setattr(record_run, "essay_setup", lambda **_kwargs: {"ok": True})
        monkeypatch.setattr(record_run, "attach_build_mcp", lambda *_args, **_kwargs: None)
        student = tmp_path / "student"
        home = tmp_path / "home"
        student.mkdir()
        home.mkdir()
        brief = tmp_path / "brief.md"
        brief.write_text("Question: ponds\n", encoding="utf-8")
        assert record_run._prepare(student, brief, home, {}, Path("grok"), door) is None
        config = (home / "config.toml").read_text(encoding="utf-8")
        project = (student / ".grok" / "config.toml").read_text(encoding="utf-8")
        wrapper = (student / ".bin" / "essay-writer").read_text(encoding="utf-8")
        assert str(student / ".bin" / "essay-writer") in config
        assert _VALUE not in config and _VALUE[-4:] not in config
        assert _VALUE not in project and _VALUE not in wrapper
        assert "consensus-value" not in record_run.mcp_toml(tmp_path)
        child = record_run.child_env({"CONSENSUS_API_KEY": _VALUE, "PATH": "/usr/bin"}, home)
        assert "CONSENSUS_API_KEY" not in child and "9f3c" not in "".join(child.values())
    finally:
        door.close()


def test_a_leaked_key_names_itself_for_rotation():
    assert record_run.rotation_line("CONSENSUS_API_KEY") == "CONSENSUS_API_KEY must be rotated"
    keys = {"CONSENSUS_API_KEY": _VALUE, "OPENALEX_API_KEY": "openalex-value-77ab"}
    assert record_run.key_leak(f"seen {_VALUE[-4:]}", keys) == "CONSENSUS_API_KEY"
    assert record_run.key_leak("openalex-value-77ab", keys) == "OPENALEX_API_KEY"
    assert record_run.key_leak("no key here", keys) is None
