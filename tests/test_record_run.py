"""Behaviour of tools/record_run.py on repository files.

The two briefs are the assignment files. A downloaded paper is a repository
file passed through the saver. A stopped stage 10 line is the refusal sample.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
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
    home = "/home/student"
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


_SESSION = "Session ID 6f1c2a40-9b7e-4d55-8c1a-0e5d4b3a2910 is already in use."


def _quiet(monkeypatch, run, prepare=None) -> None:
    monkeypatch.setattr(record_run, "_run", run)
    monkeypatch.setattr(record_run, "_prepare", prepare or (lambda *_a, **_k: None))
    monkeypatch.setattr(record_run, "_copy_tree", lambda *_a, **_k: None)
    monkeypatch.setattr(record_run, "write_log", lambda *_a, **_k: Path("run-log.txt"))


def _go(tmp_path: Path, brief_name: str) -> tuple[object, Path]:
    dest = tmp_path / Path(brief_name).stem
    code = record_run._record_brief(Path("grok"), tmp_path, FIXTURES / brief_name, dest, {}, {})
    return code, dest


@pytest.mark.parametrize("brief_name", BRIEFS)
def test_each_stage_has_its_own_session(monkeypatch, tmp_path, brief_name):
    """One grok session cannot be reused for the next stage."""
    seen: list[str] = []

    def run(args, _env, _timeout):
        seen.append(args[args.index("--session-id") + 1])
        return 0, ""

    _quiet(monkeypatch, run)
    code, _dest = _go(tmp_path, brief_name)
    assert len(seen) == len(set(seen)) == len(record_run.STAGE_ORDER) and code == 0


@pytest.mark.parametrize("brief_name", BRIEFS)
@pytest.mark.parametrize("crash", (False, True))
def test_a_session_error_is_not_saved_as_a_refusal(monkeypatch, tmp_path, brief_name, crash):
    """A grok or script failure is an error file and a non-zero exit."""

    def run(args, _env, _timeout):
        return (1, _SESSION) if "--session-id" in args else (0, "")

    def prepare(*_args, **_kwargs):
        if crash:
            raise RuntimeError(_SESSION)
        return None

    _quiet(monkeypatch, run, prepare)
    code, dest = _go(tmp_path, brief_name)
    assert code == 1 and not (dest / "refusal.txt").exists()
    assert _SESSION in (dest / "error.txt").read_text(encoding="utf-8")
    assert record_run.gate_refusal(_SESSION) is None


@pytest.mark.parametrize("brief_name", BRIEFS)
def test_a_gate_stop_stays_a_refusal(monkeypatch, tmp_path, brief_name):
    """The stage 10 sample is the tool's own stop, not a host error."""
    sample = STOPPED.read_text(encoding="utf-8")

    def run(args, _env, _timeout):
        return (1, sample) if "--session-id" in args else (0, "")

    _quiet(monkeypatch, run)
    code, dest = _go(tmp_path, brief_name)
    assert code == 0 and not (dest / "error.txt").exists()
    assert (dest / "refusal.txt").read_text(encoding="utf-8") == sample
    assert record_run.gate_refusal(sample) == sample


def test_memory_v2_counts_when_it_holds_a_file(tmp_path):
    empty = tmp_path / "empty"
    (empty / "memory-v2").mkdir(parents=True)
    assert record_run.has_saved_memory(empty) is False
    kept = tmp_path / "kept" / "memory-v2"
    kept.mkdir(parents=True)
    (kept / "kept.json").write_text("{}\n", encoding="utf-8")
    assert record_run.has_saved_memory(kept.parent)


@pytest.mark.parametrize("brief_name", BRIEFS)
def test_a_temp_student_path_is_replaced_on_copy(tmp_path, brief_name):
    """The random record-run folder must not change the saved setup file."""
    copied = [
        _copied_setup(tmp_path / side, token, brief_name)
        for side, token in (
            ("one", "record-run-aaaa"),
            ("two", "record-run-bbbb"),
        )
    ]
    assert copied[0] == copied[1] and "/student" in copied[0]
    assert "record-run-aaaa" not in copied[0] and "record-run-bbbb" not in copied[1]


def _copied_setup(root: Path, token: str, brief_name: str) -> str:
    student = root / token / "student"
    folder = student / "Essay-writer" / "setup" / ".drafts" / "essay.setup"
    folder.mkdir(parents=True)
    (folder / "draft.json").write_text(
        json.dumps({"app_path": str(student), "brief": brief_name}),
        encoding="utf-8",
    )
    dest = root / "out"
    record_run._copy_tree(student, dest, {})
    return (dest / "Essay-writer" / "setup" / ".drafts" / "essay.setup" / "draft.json").read_text(
        encoding="utf-8"
    )


@pytest.mark.parametrize("brief_name", BRIEFS)
def test_each_stage_line_is_flushed(monkeypatch, tmp_path, brief_name):
    """Progress is written and flushed while the stages run."""
    flushes = 0
    chunks: list[str] = []

    class _Out:
        def write(self, data: str) -> int:
            chunks.append(data)
            return len(data)

        def flush(self) -> None:
            nonlocal flushes
            flushes += 1

    monkeypatch.setattr(sys, "stdout", _Out())
    _quiet(monkeypatch, lambda *_args: (0, ""))
    code, _dest = _go(tmp_path, brief_name)
    assert "stage 2" in "".join(chunks) and flushes >= len(record_run.STAGE_ORDER)
    assert code == 0
