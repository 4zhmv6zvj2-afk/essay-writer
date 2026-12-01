"""Behaviour of tools/record_run.py on repository files.

The two briefs are the assignment files. A downloaded paper is a repository
file passed through the saver. A stopped stage 10 line is the refusal sample.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
SRC = ROOT / "src"
BRIEFS = ("okavango-brief-v1.md", "synth-mark-brief-v1.md")
PAPER = FIXTURES / "first-draft-broken-v1.md"
STOPPED = FIXTURES / "stage10_fail_log_sample.txt"

_SPEC = importlib.util.spec_from_file_location("record_run", ROOT / "tools" / "record_run.py")
assert _SPEC is not None and _SPEC.loader is not None
record_run = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(record_run)


def _question(brief_name: str) -> str:
    text = (FIXTURES / brief_name).read_text(encoding="utf-8")
    for line in text.splitlines():
        if line.startswith("Question:"):
            question = line.split(":", 1)[1].strip()
            if question:
                return question
    raise AssertionError(brief_name)


@pytest.mark.parametrize("brief_name", BRIEFS)
def test_downloaded_paper_is_replaced_by_fingerprint(tmp_path, capsys, brief_name):
    """The paper bytes stay out of the recording. The note keeps the hash and pages."""
    brief = FIXTURES / brief_name
    assert brief.is_file()
    dest = tmp_path / brief.stem
    note = record_run.save_paper(PAPER, dest)
    captured = capsys.readouterr()
    saved = note.read_text(encoding="utf-8")
    payload = json.loads(saved)
    paper_bytes = PAPER.read_bytes()
    assert payload["sha256"] == hashlib.sha256(paper_bytes).hexdigest()
    assert payload["printed_pages"] == list(record_run.printed_pages(PAPER))
    assert isinstance(payload["printed_pages"], list)
    assert str(note) in captured.out
    for path in dest.rglob("*"):
        if path.is_file():
            assert path.read_bytes() != paper_bytes


@pytest.mark.parametrize("brief_name", BRIEFS)
def test_run_log_keeps_the_key_name_and_drops_the_value(tmp_path, brief_name):
    """A fake key and an email in the environment must not be written out."""
    secret = "not-a-token-just-a-key-9f3c2b"
    email = "recorder@example.com"
    home = "/home/recorder"
    env = {
        "XAI_API_KEY": secret,
        "ESSAY_WRITER_UNPAYWALL_EMAIL": email,
        "HOME": home,
    }
    facts = {
        "version": f"grok 2.0.0 {secret} {email} {home}",
        "mcp_sources": ["essay-writer", "essay-reviewer"],
        "effort_accepted": True,
        "high_accepted": False,
        "sign_in": "api key",
        "key_variables": ["XAI_API_KEY"],
        "memory": False,
        "brief": Path(brief_name).stem,
    }
    text = record_run.render_run_log(facts, env)
    assert secret not in text
    assert email not in text
    assert home not in text
    assert "XAI_API_KEY" in text
    assert "grok --version:" in text
    assert "cross-session memory: off" in text
    path = tmp_path / Path(brief_name).stem / "run-log.txt"
    written = record_run.write_log(path.parent, facts, env)
    assert written.read_text(encoding="utf-8") == text
    assert secret not in written.read_text(encoding="utf-8")


@pytest.mark.parametrize("brief_name", BRIEFS)
def test_stopped_gate_refusal_is_saved(tmp_path, capsys, brief_name):
    """The stage 10 stop line is stored unchanged."""
    sample = STOPPED.read_text(encoding="utf-8")
    dest = tmp_path / Path(brief_name).stem
    path = record_run.save_refusal(dest, sample)
    captured = capsys.readouterr()
    assert path.is_file()
    assert path.read_text(encoding="utf-8") == sample
    assert str(path) in captured.out
    assert path.name == "refusal.txt"


@pytest.mark.parametrize(
    "line",
    ["grok 1.9.0", "1.9.0", "grok 3.0.0", "agent 2.0.0", "cursor 2.1.0", ""],
)
def test_non_2_version_line_is_refused(line):
    with pytest.raises(SystemExit):
        record_run.require_grok_2(line)


@pytest.mark.parametrize("line", ["grok 2.0.0", "grok 2.4.1 (unified)", "2.3.0"])
def test_grok_2_version_line_is_accepted(line):
    record_run.require_grok_2(line)


@pytest.mark.parametrize("brief_name", BRIEFS)
def test_src_has_no_text_from_the_brief(brief_name):
    question = _question(brief_name)
    hits: list[str] = []
    for path in SRC.rglob("*"):
        if not path.is_file():
            continue
        if path.suffix.lower() not in {".py", ".md", ".json", ".txt", ".toml"}:
            continue
        body = path.read_text(encoding="utf-8", errors="ignore")
        if question in body:
            hits.append(path.relative_to(ROOT).as_posix())
    assert hits == []
