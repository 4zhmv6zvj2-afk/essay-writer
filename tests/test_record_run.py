"""Behaviour of tools/record_run.py on repository files.

The two briefs are the assignment files. A downloaded paper is a repository
file passed through the saver. A stopped stage 10 line is the refusal sample.
"""

from __future__ import annotations

import fnmatch
import hashlib
import importlib.util
import json
import subprocess
import sys
import threading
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
    """A search-key value, an email address, and a home path are not written out."""
    secret = "consensus-value-9f3c"
    email = "recorder@example.com"
    home = "/home/student"
    env = {
        "CONSENSUS_API_KEY": secret,
        "ESSAY_WRITER_UNPAYWALL_EMAIL": email,
        "GIT_CONFIG_KEY_0": "config-Path",
        "HOME": home,
    }
    facts = {
        "version": f"grok 2.0.0 {secret} {email} {home} Path notes.example.com",
        "mcp_sources": ["essay-writer", "essay-reviewer"],
        "effort_accepted": True,
        "high_accepted": False,
        "sign_in": "api key",
        "key_variables": ["CONSENSUS_API_KEY"],
        "memory": False,
        "brief": Path(brief_name).stem,
    }
    text = record_run.render_run_log(facts, env)
    assert secret not in text
    assert email not in text
    assert home not in text
    assert "Path" in text and ".com" in text
    assert "CONSENSUS_API_KEY" in text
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


def _go(
    tmp_path: Path, brief_name: str, facts: dict[str, object] | None = None
) -> tuple[object, Path]:
    dest = tmp_path / Path(brief_name).stem
    brief_facts: dict[str, object] = (
        {"mcp_sources": ["essay-writer"]} if facts is None else dict(facts)
    )
    code = record_run._record_brief(
        Path("grok"), tmp_path, FIXTURES / brief_name, dest, {}, brief_facts
    )
    return code, dest


def _advance(student: Path, stage: str) -> None:
    order = list(record_run.STAGE_ORDER)
    folder = student / "Essay-writer" / "tracking"
    folder.mkdir(parents=True, exist_ok=True)
    index = order.index(stage)
    nxt = order[index + 1] if index + 1 < len(order) else stage
    (folder / "stage.json").write_text(
        json.dumps({"current": nxt, "saved": order[: index + 1]}),
        encoding="utf-8",
    )


def _live(box: dict[str, object]):
    """One advancing call per stage."""
    cursor = {"n": 0}

    def run(args, _env, _timeout):
        stage = record_run.STAGE_ORDER[cursor["n"]]
        cursor["n"] += 1
        _advance(box["student"], stage)  # type: ignore[arg-type]
        box.setdefault("ids", []).append(args[args.index("--session-id") + 1])  # type: ignore[union-attr]
        return 0, _essay_call()

    def prepare(student, *_args, **_kwargs):
        box["student"] = student
        return None

    return run, prepare


@pytest.mark.parametrize("brief_name", BRIEFS)
def test_each_stage_has_its_own_session(monkeypatch, tmp_path, brief_name):
    """One grok session cannot be reused for the next stage."""
    box: dict[str, object] = {}
    run, prepare = _live(box)
    _quiet(monkeypatch, run, prepare)
    code, _dest = _go(tmp_path, brief_name)
    ids = box["ids"]
    assert isinstance(ids, list)
    assert len(ids) == len(set(ids)) == len(record_run.STAGE_ORDER) and code == 0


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
    run, prepare = _live({})
    _quiet(monkeypatch, run, prepare)
    code, _dest = _go(tmp_path, brief_name)
    assert "stage 2" in "".join(chunks) and flushes >= len(record_run.STAGE_ORDER)
    assert code == 0


_PARENT = {
    "HOME": "/home/student",
    "PATH": "/usr/bin",
    "LANG": "C.UTF-8",
    "https_proxy": "http://proxy.example:8080",
    "ESSAY_WRITER_TRUSTED_EGRESS": "1",
    "ESSAY_WRITER_UNPAYWALL_EMAIL": "ops@example.com",
    "CONSENSUS_API_KEY": "consensus-value-9f3c",
    "OPENALEX_API_KEY": "openalex-value-77ab",
    "XAI_API_KEY": "drop-me",
    "CURSOR_SESSION": "cursor",
    "GROK_BOT_ID": "bot",
    "SAND_AGENT_ID": "sand",
    "CLOUD_AGENT_ID": "cloud",
    "AGENT_TRANSCRIPTS": "/tmp/transcripts",
}
_DROPPED = (
    "CONSENSUS_API_KEY",
    "OPENALEX_API_KEY",
    "XAI_API_KEY",
    "CURSOR_SESSION",
    "GROK_BOT_ID",
    "SAND_AGENT_ID",
    "CLOUD_AGENT_ID",
    "AGENT_TRANSCRIPTS",
)
_HOST_SESSION = FIXTURES / "sessions" / "host-session.jsonl"


def test_the_grok_child_environment_is_an_allowlist(tmp_path):
    """Agent variables and search-key values stay out of every grok process."""
    child = record_run.child_env(_PARENT, tmp_path)
    assert child["HOME"] == child["GROK_HOME"] == str(tmp_path)
    assert child["PATH"] == "/usr/bin" and child["LANG"] == "C.UTF-8"
    assert child["https_proxy"] == _PARENT["https_proxy"]
    assert child["ESSAY_WRITER_TRUSTED_EGRESS"] == "1"
    assert child["ESSAY_WRITER_UNPAYWALL_EMAIL"] == _PARENT["ESSAY_WRITER_UNPAYWALL_EMAIL"]
    assert all(name not in child for name in _DROPPED)
    assert "9f3c" not in json.dumps(child) and "77ab" not in json.dumps(child)


def _probe_payload(writer: list[str] | None = None, prompt: str = "") -> dict[str, object]:
    names = sorted(record_run.writer_tools()) if writer is None else writer
    return {
        "groups": [
            {"name": "inline:essay-writer", "tools": names},
            {"name": "inline:essay-reviewer", "tools": sorted(record_run.reviewer_tools())},
            {"name": "builtin", "tools": ["bash", "read_file"]},
        ],
        "prompt": prompt,
    }


def test_the_probe_parses_groups_and_requires_every_essay_tool():
    """A catalog, a foreign group, or a missing dotted tool refuses the run."""
    assert record_run.probe_problem(_probe_payload()) is None
    assert record_run.probe_problem({"text": "essay-writer essay.health"})
    short = sorted(record_run.writer_tools())[:-1]
    missing = record_run.probe_problem(_probe_payload(short))
    assert missing and "may skip a dotted tool name" in missing
    catalog = _probe_payload(prompt="Connector catalog: Composio, Vercel")
    assert record_run.probe_problem(catalog)
    foreign = _probe_payload()
    groups = foreign["groups"]
    assert isinstance(groups, list)
    groups.append({"name": "user-essay-writer", "tools": ["essay.health"]})
    assert record_run.probe_problem(foreign)


def test_opening_check_uses_recorded_inspect_sources(monkeypatch, tmp_path):
    """The opening check validates recorded grok inspect sources without a tool-group prompt."""
    expected_stages = tuple(record_run.STAGE_ORDER)
    for inspect_text in (
        "MCP servers:\n  essay-writer\n",
        json.dumps({"mcp_servers": {"essay-writer": {"enabled": True}}}),
    ):
        prompts: list[str] = []

        def run(_binary, _env, args, _timeout, *, _prompts=prompts):
            _prompts.append(args[-1])
            return 0, _quoted("1")

        monkeypatch.setattr(record_run, "_launch", run)
        stopped, failed = record_run._run_stages(
            Path("grok"),
            tmp_path,
            {},
            tmp_path / "out",
            tmp_path / "home",
            sources=record_run.mcp_sources(inspect_text),
        )
        assert failed is None and stopped is not None
        assert len(prompts) == 1
        assert "tool groups" not in prompts[0].casefold()
        assert prompts[0].startswith("Use the essay-writer tools for stage 1 only.")
        assert tuple(record_run.STAGE_ORDER) == expected_stages

    for bad_inspect in ("", "MCP servers:\n  Composio\n  Vercel\n"):
        called: list[object] = []

        def no_launch(*args, _called=called, **_kwargs):
            _called.append(args)
            return 0, ""

        monkeypatch.setattr(record_run, "_launch", no_launch)
        monkeypatch.setattr(record_run, "_run", no_launch)
        monkeypatch.setattr(record_run, "_prepare", lambda *_a, **_k: None)
        monkeypatch.setattr(record_run, "_copy_tree", lambda *_a, **_k: None)
        monkeypatch.setattr(record_run, "write_log", lambda *_a, **_k: Path("run-log.txt"))
        dest = tmp_path / f"missing-{len(bad_inspect)}"
        code = record_run._record_brief(
            Path("grok"),
            tmp_path,
            FIXTURES / BRIEFS[0],
            dest,
            {},
            {"mcp_sources": record_run.mcp_sources(bad_inspect)},
        )
        assert code == 1
        assert called == []
        assert "essay-writer" in (dest / "error.txt").read_text(encoding="utf-8")
        assert not (dest / "refusal.txt").exists()
        assert not (dest / "stages" / "1.json").exists()

    brief_prompts: list[str] = []

    def run_stage1(_binary, _env, args, _timeout):
        brief_prompts.append(args[-1])
        return 0, _quoted("1")

    monkeypatch.setattr(record_run, "_launch", run_stage1)
    monkeypatch.setattr(record_run, "_prepare", lambda *_a, **_k: None)
    monkeypatch.setattr(record_run, "_copy_tree", lambda *_a, **_k: None)
    monkeypatch.setattr(record_run, "write_log", lambda *_a, **_k: Path("run-log.txt"))
    only_writer_dest = tmp_path / "only-writer"
    code = record_run._record_brief(
        Path("grok"),
        tmp_path,
        FIXTURES / BRIEFS[0],
        only_writer_dest,
        {},
        {"mcp_sources": record_run.mcp_sources("MCP servers:\n  essay-writer\n")},
    )
    assert code == 1
    assert len(brief_prompts) == 1
    assert "tool groups" not in brief_prompts[0].casefold()
    assert brief_prompts[0].startswith("Use the essay-writer tools for stage 1 only.")

    groups_only = {"groups": _probe_payload()["groups"]}
    assert record_run.probe_problem(groups_only) is None
    without_reviewer = {
        "groups": [
            group
            for group in _probe_payload()["groups"]
            if group["name"] != "inline:essay-reviewer"
        ]
    }
    assert record_run.probe_problem(without_reviewer) == "The probe did not report essay-reviewer."


def test_session_calls_ignore_catalog_text():
    """host-session.jsonl is a shortened copy of the host session.

    The one change is the system line: it names Composio, Vercel, and Clerk.
    The CallDynamicTool line is the host call, namespace essay-writer,
    toolName essay.health, and the daemon line is the host's mcp record.
    """
    text = _HOST_SESSION.read_text(encoding="utf-8")
    assert record_run.scan_calls(text) == (None, None)
    assert record_run.saw_essay_call(text)
    foreign = text + json.dumps(
        {"name": "CallDynamicTool", "input": {"namespace": "Composio", "toolName": "run"}}
    )
    assert record_run.scan_calls(foreign)[0]
    sent = text + json.dumps({"name": "SendToAgent", "input": {}})
    assert record_run.scan_calls(sent)[0] == "SendToAgent"
    auth = text + json.dumps(
        {"name": "CallDynamicTool", "input": {"namespace": "connect", "toolName": "auth"}}
    )
    assert record_run.scan_calls(auth)[0]
    warned = text + json.dumps({"name": "GetDynamicTools", "input": {"namespace": "Composio"}})
    void, warning = record_run.scan_calls(warned)
    assert void is None and warning == "GetDynamicTools"


def test_a_recorded_stage_command_carries_no_memory_once(tmp_path):
    """Every stage launch carries --no-memory once, and recorded argv keeps it once."""
    home = tmp_path.resolve()
    args = record_run.stage_args("annotated-bibliography", "stay on the brief", home=home)
    older_launch = record_run.stage_launch("annotated-bibliography", version_line="grok 2.0.0")[
        "command"
    ]
    unified_launch = record_run.stage_launch(
        "annotated-bibliography", version_line="grok 2.4.1 [unified]"
    )["command"]
    older = record_run.recorded_stage_argv(
        "annotated-bibliography", args, version_line="grok 2.0.0"
    )
    unified = record_run.recorded_stage_argv(
        "annotated-bibliography", args, version_line="grok 2.4.1 [unified]"
    )
    assert older_launch[-1] == "--no-memory"
    assert older_launch.count("--no-memory") == 1
    assert older_launch == unified_launch
    assert older == [*older_launch[1:-1], *args]
    assert older.count("--no-memory") == 1
    assert unified_launch[-1] == "--no-memory"
    assert unified_launch.count("--no-memory") == 1
    assert unified.count("--no-memory") == 1
    assert unified == older


def _mcp_matches(rules: list[str], tool_name: str) -> bool:
    return any(
        fnmatch.fnmatchcase(tool_name, rule[len("MCPTool(") : -1])
        for rule in rules
        if rule.startswith("MCPTool(") and rule.endswith(")")
    )


def test_source_stages_use_the_operator_rules(tmp_path):
    """The probe and every stage share one rule list. File tools stay denied."""
    home = tmp_path.resolve()
    source = record_run.stage_args("annotated-bibliography", "stay on the brief", home=home)
    draft = record_run.stage_args("5", "stay on the brief", home=home)
    short = record_run.stage_args("2", "stay on the brief", home=home)
    opening = record_run.stage_args("1", "stay on the brief", home=home)
    probe = record_run.stage_args("probe", "List the groups", home=home, turns="2")
    recorded = record_run.recorded_stage_argv(
        "1", record_run.stage_args("1", "stay on the brief", home=home)
    )
    rules = record_run.session_rules(home)
    assert (
        source[: len(rules)]
        == draft[: len(rules)]
        == short[: len(rules)]
        == opening[: len(rules)]
        == probe[: len(rules)]
        == rules
    )
    assert source[source.index("--max-turns") + 1] == "120"
    assert draft[draft.index("--max-turns") + 1] == "60"
    assert short[short.index("--max-turns") + 1] == "20"
    assert opening[opening.index("--max-turns") + 1] == "20"
    for stage in ("1", "2", "3", "8", "9", "10"):
        assert record_run.stage_timeout(stage) == 300
    for stage in ("annotated-bibliography", "critical-review", "5", "6", "7"):
        assert record_run.stage_timeout(stage) == 1800
    for cmd in (source, recorded):
        allows = [cmd[i + 1] for i, flag in enumerate(cmd) if flag == "--allow"]
        denies = [cmd[i + 1] for i, flag in enumerate(cmd) if flag == "--deny"]
        assert allows == [
            "MCPTool(essay-writer__*)",
            "MCPTool(essay-reviewer__*)",
            "MCPTool(user-essay-writer-*)",
            "MCPTool(user-essay-reviewer-*)",
        ]
        assert "MCPTool(user-*)" not in allows
        assert "MCPTool(user-*)" not in denies
        for live_name in (
            "user-essay-writer-essay.stage",
            "user-essay-writer-essay.health",
            "user-essay-reviewer-essay.review",
            "essay-writer__essay.stage",
            "essay-reviewer__essay.review",
        ):
            assert _mcp_matches(allows, live_name)
            assert not _mcp_matches(denies, live_name)
        assert not _mcp_matches(allows, "user-other-tool")
        for rule in (
            "MCPTool(cursor__*)",
            "Bash",
            "WebFetch",
            "WebSearch",
            "Write",
            "Edit",
        ):
            assert rule in denies
        assert f"Read({home}/**)" in denies
        assert f"Read({ROOT.resolve()}/**)" in denies
        assert f"Read({Path.home().resolve()}/**)" in denies
        assert "Read(/cursor/**)" in denies
    assert all(name not in " ".join(rules) for name in record_run.CONNECTORS)
    assert "--always-approve" not in source
    assert "--permission-mode" in source and "dontAsk" in source
    assert "--no-subagents" in source and "--no-memory" in source
    assert "Execute" in " ".join(source) and "SendFeedback" in " ".join(source)
    assert "Never set or export" in source[-1]


def _quoted(stage: str = "annotated-bibliography") -> str:
    reason = (
        f"The current stage is {stage}. Finish that step in this chat before stage critical-review."
    )
    return json.dumps(
        {
            "stopReason": "end_turn",
            "num_turns": 4,
            "reasoning": "a long private trace that must not be stored",
            "text": json.dumps({"ok": False, "refused": "stage", "reason": reason}),
        }
    )


def _essay_call(text: str = "saved the note") -> str:
    return json.dumps(
        {
            "stopReason": "end_turn",
            "num_turns": 3,
            "reasoning": "do not keep",
            "text": text,
            "name": "CallDynamicTool",
            "input": {"namespace": "essay-writer", "toolName": "essay.stage"},
        }
    )


def test_a_quoted_stage_refusal_is_parsed_from_grok_json():
    before = {"current": "annotated-bibliography", "saved": ["1", "2", "3"]}
    judged = record_run.judge(_quoted(), before, before, "annotated-bibliography")
    assert judged["kind"] == "refusal" and judged["text"].startswith(
        "The current stage is annotated-bibliography."
    )
    assert judged["stop_reason"] == "end_turn" and judged["turns"] == 4
    assert "reasoning" not in judged and "private trace" not in judged["message"]


def test_a_stage_without_an_essay_call_is_an_error():
    before = {"current": "1", "saved": []}
    after = {"current": "2", "saved": ["1"]}
    shell = json.dumps(
        {
            "stopReason": "end_turn",
            "text": "ran it",
            "num_turns": 2,
            "commands": ["python -m essay_writer"],
        }
    )
    assert record_run.judge(shell, before, after, "1")["kind"] == "error"
    missing = json.dumps({"stopReason": "end_turn", "text": "saved", "num_turns": 1})
    assert record_run.judge(missing, before, after, "1")["kind"] == "error"
    exported = json.dumps(
        {
            "stopReason": "end_turn",
            "text": "export ESSAY_WRITER_TRUSTED_EGRESS=1",
            "num_turns": 1,
            "name": "CallDynamicTool",
            "input": {"namespace": "essay-writer", "toolName": "essay.stage"},
        }
    )
    assert record_run.judge(exported, before, after, "1")["kind"] == "error"
    edited_tool = json.dumps(
        {
            "stopReason": "end_turn",
            "text": "edited src/essay_writer/stage.py",
            "num_turns": 1,
            "name": "CallDynamicTool",
            "input": {"namespace": "essay-writer", "toolName": "essay.stage"},
        }
    )
    edited_judged = record_run.judge(edited_tool, before, after, "1")
    assert edited_judged["kind"] == "error"
    assert edited_judged["text"] == "The session changed the tool or ran it from the shell.\n"
    turned = json.dumps({"stopReason": "max_turn_requests", "text": "stopped", "num_turns": 60})
    named = record_run.judge(turned, before, before, "annotated-bibliography")
    assert named["kind"] == "error" and named["text"].startswith("stop: max_turn_requests")


def test_a_saved_stage_records_a_trimmed_result():
    before = {"current": "1", "saved": []}
    after = {"current": "2", "saved": ["1"]}
    judged = record_run.judge(_essay_call(), before, after, "1")
    assert judged["kind"] == "ok" and judged["exit_code"] == 0
    assert judged["message"] == "saved the note" and "do not keep" not in json.dumps(judged)


def test_a_host_path_is_scrubbed_from_an_error(tmp_path):
    student = tmp_path / "record-run-cccc" / "student"
    assert record_run.scrub(f"failed in {student / 'Essay-writer'}", student) == (
        "failed in /student/Essay-writer"
    )


@pytest.mark.parametrize("brief_name", BRIEFS)
def test_a_stage_that_does_not_advance_stops_the_brief(monkeypatch, tmp_path, brief_name):
    launched: list[str] = []

    def run(args, env, _timeout):
        assert "CURSOR_SESSION" not in env and "CONSENSUS_API_KEY" not in env
        prompt = args[-1]
        launched.append(prompt)
        return 0, _quoted()

    _quiet(monkeypatch, run)
    dest = tmp_path / Path(brief_name).stem
    code = record_run._record_brief(
        Path("grok"),
        tmp_path,
        FIXTURES / brief_name,
        dest,
        dict(_PARENT),
        {"mcp_sources": ["essay-writer"]},
    )
    saved = (dest / "refusal.txt").read_text(encoding="utf-8")
    assert (
        code == 1
        and len(launched) == 1
        and saved.startswith("The current stage is annotated-bibliography.")
    )
    assert "9f3c" not in saved and "record-run" not in saved


def test_run_closes_child_stdin(monkeypatch):
    captured: dict[str, object] = {}

    def fake_run(args, **kwargs):
        captured["args"] = args
        captured.update(kwargs)
        return subprocess.CompletedProcess(args, 0, stdout="ok\n", stderr="")

    monkeypatch.setattr(record_run.subprocess, "run", fake_run)
    code, output = record_run._run(["echo", "ok"], {}, 5)
    assert code == 0 and output == "ok\n"
    assert captured["stdin"] is subprocess.DEVNULL


def test_isolated_home_copies_only_auth_files(tmp_path):
    src = tmp_path / "src-home"
    src.mkdir()
    (src / "auth.json").write_text('{"token": "ok"}\n', encoding="utf-8")
    (src / "auth.json").chmod(0o600)
    (src / "agent_id").write_text("agent-1\n", encoding="utf-8")
    (src / "sign-in-page.json").write_text("{}\n", encoding="utf-8")
    (src / "config.toml").write_text("stale = true\n", encoding="utf-8")
    for stale in (
        "sessions/old.jsonl",
        "logs/unified.jsonl",
        "agent-host/data.sqlite",
        "memory/m.md",
    ):
        path = src / stale
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("stale\n", encoding="utf-8")

    dst = tmp_path / "dst-home"
    returned = record_run._isolated_home(src, dst)
    assert returned == dst
    assert (dst / "auth.json").read_text(encoding="utf-8") == '{"token": "ok"}\n'
    assert (dst / "agent_id").read_text(encoding="utf-8") == "agent-1\n"
    assert (dst / "sign-in-page.json").read_text(encoding="utf-8") == "{}\n"
    assert (dst / "config.toml").read_text(encoding="utf-8") == record_run._ISOLATION
    for stale_dir in ("sessions", "logs", "agent-host", "memory"):
        assert not (dst / stale_dir).exists()


def test_record_briefs_runs_in_parallel_with_isolated_homes(monkeypatch, tmp_path):
    src_home = tmp_path / "source-home"
    src_home.mkdir()
    (src_home / "auth.json").write_text('{"token": "ok"}\n', encoding="utf-8")
    briefs = [FIXTURES / name for name in BRIEFS]

    for return_codes, expected_status in (([0, 0], 0), ([0, 1], 1)):
        barrier = threading.Barrier(2, timeout=5)
        seen: list[tuple[Path, Path, bool]] = []
        lock = threading.Lock()

        def fake_record(
            _binary,
            home,
            brief,
            dest,
            _env,
            _facts,
            *,
            _barrier=barrier,
            _seen=seen,
            _lock=lock,
            _codes=return_codes,
        ):
            _barrier.wait()
            with _lock:
                _seen.append((home, dest, (home / "auth.json").is_file()))
            return _codes[0] if brief == briefs[0] else _codes[1]

        monkeypatch.setattr(record_run, "_record_brief", fake_record)
        out = tmp_path / f"out-{expected_status}"
        status = record_run._record_briefs(Path("grok"), src_home, briefs, out, {}, {})
        assert status == expected_status
        assert len(seen) == 2
        homes = [item[0] for item in seen]
        assert len(set(homes)) == 2
        assert all(item != src_home for item in homes)
        assert all(item[2] for item in seen)
        assert {item[1] for item in seen} == {out / brief.stem for brief in briefs}
