"""Opt-in shell log. Off unless asked. Secrets stay out. Students are not shown it."""

import asyncio
import inspect
import json
import os
import stat
from pathlib import Path

import pytest
from helpers import open_sequence, store_confirmed_question

from essay_writer.diagnostics import debug_log, operator_event
from essay_writer.diagnostics.debug_log import (
    LOG_FILENAME,
    ML_EVENTS_FILENAME,
    REDACTED,
    debug_enabled,
    debug_log_path,
    redact_text,
    traced,
)
from essay_writer.install.setup import essay_setup
from essay_writer.research import min_sources, search
from essay_writer.server import INSTRUCTIONS, build_review_server, build_server
from essay_writer.shells import front_office_call
from essay_writer.tools import DOORS
from essay_writer.word.word import essay_pack_render_word
from essay_writer.workspace import paths
from essay_writer.workspace.paths import workspace_root

REPO = Path(__file__).resolve().parents[1]
KEY = "consensus-secret-value"
EMAIL = "reader@example.com"
TOKEN = "sk-live-secret-token-value"


def _log(workspace: Path) -> Path:
    return workspace / LOG_FILENAME


def test_debug_log_is_off_by_default(workspace, monkeypatch):
    monkeypatch.delenv("ESSAY_WRITER_DEBUG", raising=False)
    assert debug_enabled() is False
    report = front_office_call("essay_health", {})
    assert report["alive"] is True
    assert not _log(workspace).exists()
    assert debug_log_path() == workspace_root() / LOG_FILENAME


def test_explicit_off_beats_the_setup_record(workspace, monkeypatch):
    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "0")
    monkeypatch.setattr("essay_writer.workspace.paths.load_saved_setup", lambda: {"debug": True})
    assert debug_enabled() is False
    front_office_call("essay_health", {})
    assert not _log(workspace).exists()
    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "no")
    assert debug_enabled() is False


def test_setup_record_turns_the_log_on_when_the_env_is_unset(workspace, monkeypatch):
    monkeypatch.delenv("ESSAY_WRITER_DEBUG", raising=False)
    monkeypatch.setattr("essay_writer.workspace.paths.load_saved_setup", lambda: {"debug": True})
    assert debug_enabled() is True
    front_office_call("essay_health", {})
    text = _log(workspace).read_text(encoding="utf-8")
    assert "essay_health" in text
    assert "read" in text


def test_debug_log_on_writes_lines_for_delete_dig_and_setup(workspace, monkeypatch):
    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    sequence = open_sequence()
    deleted = front_office_call(
        "essay_project_delete",
        {"module": "MOD1004AA", "step": "preview"},
    )
    assert deleted["ok"] is True
    assert deleted["wrote"] is False
    store_confirmed_question(sequence, "chokepoints")
    dug = front_office_call(
        "essay_search",
        {"essay_id": sequence, "query": "chokepoints", "step": "preview"},
    )
    assert dug["ok"] is True
    assert dug["wrote"] is False
    prepared = front_office_call(
        "essay_setup",
        {
            "step": "preview",
            "app_path": str(workspace / "app"),
            "kb1_path": str(workspace / "KB1"),
            "consensus_api_key": KEY,
            "unpaywall_email": EMAIL,
        },
    )
    assert prepared["wrote"] is False
    from essay_writer.diagnostics.debug_log import debug_log_path

    global_text = debug_log_path().read_text(encoding="utf-8") if debug_log_path().is_file() else ""
    seq_text = (
        debug_log_path(sequence).read_text(encoding="utf-8")
        if debug_log_path(sequence).is_file()
        else ""
    )
    text = f"{global_text}\n{seq_text}"
    assert "essay_project_delete" in text
    assert "phase=preview" in text
    assert "MOD1004AA" in text
    assert "wrote=false" in text
    assert "essay_search" in text
    assert sequence in text
    assert "query=chokepoints" in text
    assert "essay_setup" in text
    assert KEY not in text
    assert EMAIL not in text
    assert "debug.log" not in json.dumps(deleted)
    assert "debug.log" not in json.dumps(dug)
    assert "debug.log" not in json.dumps(prepared)


def test_secrets_are_redacted(workspace, monkeypatch):
    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    monkeypatch.setenv("CONSENSUS_API_KEY", KEY)
    from essay_writer.diagnostics.debug_log import note_call

    note_call(
        "essay_setup",
        {
            "step": "save",
            "consensus_api_key": KEY,
            "unpaywall_email": EMAIL,
            "authorization": f"Bearer {TOKEN}",
        },
        result={
            "ok": False,
            "refused": "setup",
            "reason": f"echo {KEY} and {EMAIL} and Bearer {TOKEN}",
            "wrote": False,
        },
    )

    def boom() -> None:
        raise RuntimeError(f"saw {KEY} and {TOKEN}")

    wrapped = traced("essay_health", boom)
    try:
        wrapped()
    except RuntimeError:
        pass
    else:
        raise AssertionError("the door error should still surface")
    text = _log(workspace).read_text(encoding="utf-8")
    assert KEY not in text
    assert EMAIL not in text
    assert TOKEN not in text
    assert "[redacted]" in text
    assert "refused=setup" in text
    assert "error=RuntimeError" in text


def _no_consecutive_duplicate_lines(text: str) -> None:
    lines = [line for line in text.splitlines() if line.strip()]
    for left, right in zip(lines, lines[1:], strict=False):
        assert left != right


def test_mounted_door_logs_once_without_consecutive_duplicate(workspace, monkeypatch):
    """AC1. One MCP door call appends one prose line and one ML outcome, with no dupes."""
    import asyncio

    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    server = build_server()

    async def run():
        await server.call_tool("essay_health", {})

    asyncio.run(run())
    debug_text = _log(workspace).read_text(encoding="utf-8")
    prose = [
        line for line in debug_text.splitlines() if line.startswith("20") and " essay_" in line
    ]
    assert len(prose) == 1
    _no_consecutive_duplicate_lines(debug_text)

    ml_path = workspace / ML_EVENTS_FILENAME
    assert ml_path.is_file()
    ml_text = ml_path.read_text(encoding="utf-8")
    _no_consecutive_duplicate_lines(ml_text)
    outcomes = []
    for line in ml_text.splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if row.get("tool") == "essay_health":
            outcomes.append(row)
    assert len(outcomes) == 1


def test_mounted_call_writes_a_line_and_keeps_the_door_arguments(workspace, monkeypatch):
    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    server = build_server()
    reviewer = build_review_server()

    async def run():
        tools = await server.list_tools()
        health = await server.call_tool("essay_health", {})
        review = await reviewer.call_tool(
            "essay_review",
            {"essay_id": "MOD1004AA", "stage": "6", "verdict": "PASS", "step": "preview"},
        )
        return tools, health, review

    tools, health, review = asyncio.run(run())
    setup = next(tool for tool in tools if tool.name == "essay_setup")
    assert "consensus_api_key" in setup.input_schema["properties"]
    assert "openalex_api_key" in setup.input_schema["properties"]
    assert "step" in setup.input_schema["properties"]
    assert "consensus_api_key" in inspect.signature(essay_setup).parameters
    assert "openalex_api_key" in inspect.signature(essay_setup).parameters
    from essay_writer.workspace.paths import work_dir

    global_text = _log(workspace).read_text(encoding="utf-8") if _log(workspace).is_file() else ""
    review_log = work_dir("MOD1004AA") / LOG_FILENAME
    review_text = review_log.read_text(encoding="utf-8") if review_log.is_file() else ""
    text = f"{global_text}\n{review_text}"
    assert "essay_health" in text
    assert "phase=read" in text
    assert "essay_review" in text
    health_text = health.content[0].text
    review_text = review.content[0].text
    assert "debug.log" not in health_text
    assert "debug.log" not in review_text
    assert "ESSAY_WRITER_DEBUG" not in health_text


def test_setup_keeps_an_operator_flag_out_of_the_reply(workspace, monkeypatch):
    monkeypatch.delenv("ESSAY_WRITER_DEBUG", raising=False)
    monkeypatch.setattr("essay_writer.workspace.paths.CLOUD_WORKSPACE", workspace / "missing-cloud")
    app = workspace / "app"
    kb1 = workspace / "KB1"
    draft = essay_setup(
        app_path=str(app),
        kb1_path=str(kb1),
        step="preview",
        acknowledge_skipped_searches=True,
    )
    assert draft["ok"] is True
    confirmed = essay_setup(
        app_path=str(app),
        kb1_path=str(kb1),
        step="save",
        acknowledge_skipped_searches=True,
    )
    assert confirmed["wrote"] is True
    record_path = workspace / "setup.json"
    record = json.loads(record_path.read_text(encoding="utf-8"))
    record["debug"] = True
    record_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    again = essay_setup(
        app_path=str(app),
        kb1_path=str(kb1),
        step="preview",
        acknowledge_skipped_searches=True,
    )
    saved = essay_setup(
        app_path=str(app),
        kb1_path=str(kb1),
        step="save",
        acknowledge_skipped_searches=True,
    )
    assert saved["wrote"] is True
    kept = json.loads(record_path.read_text(encoding="utf-8"))
    assert kept["debug"] is True
    reply = json.dumps(again) + json.dumps(saved)
    assert "debug" not in reply.casefold()
    assert "debug.log" not in reply
    assert not _log(workspace).exists()


def test_path_is_documented_for_operators_and_shells():
    note = (REPO / "docs" / "operator-log.md").read_text(encoding="utf-8")
    assert "debug.log" in note
    assert "ESSAY_WRITER_DEBUG" in note
    assert "Operators and shells use these files." in note
    assert "End users do not." in note
    assert "Students do not use them." in note
    assert "Grok Bot, and Grok Build" in note and "Essay Bot" in note
    assert "not shown in chat" in note
    assert "not written into Word" in note
    word = (REPO / "src" / "essay_writer" / "word" / "word.py").read_text(encoding="utf-8")
    assert "debug.log" not in word
    assert "debug_log" not in word
    assert "debug.log" not in INSTRUCTIONS
    assert all("debug.log" not in door["description"] for door in DOORS)
    assert "debug.log" not in inspect.getsource(essay_pack_render_word)
    assert LOG_FILENAME in (REPO / ".gitignore").read_text(encoding="utf-8")
    assert "Student installs leave it off." in note
    assert "grokbot-cloud-computer" in note
    assert "ESSAY_WRITER_OPERATOR_E2E" not in note
    assert "private-name-marker" not in note
    assert "operator e2e" in note.casefold()


def test_student_install_stays_off_and_cloud_where_does_not_turn_the_log_on(workspace, monkeypatch):
    """Student where stays off. Cloud-computer where alone stays off. The operator flag still turns the log on."""
    monkeypatch.delenv("ESSAY_WRITER_DEBUG", raising=False)
    monkeypatch.delenv("ESSAY_WRITER_OPERATOR_E2E", raising=False)
    monkeypatch.setattr(
        "essay_writer.workspace.paths.load_saved_setup", lambda: {"where": "user-local"}
    )
    assert debug_enabled() is False
    front_office_call("essay_health", {})
    assert not _log(workspace).exists()

    monkeypatch.setattr(
        "essay_writer.workspace.paths.load_saved_setup",
        lambda: {"where": "grokbot-cloud-computer"},
    )
    assert debug_enabled() is False
    front_office_call("essay_health", {})
    assert not _log(workspace).exists()
    monkeypatch.setattr(
        "essay_writer.workspace.paths.load_saved_setup", lambda: {"operator_e2e": True}
    )
    assert debug_enabled() is True
    monkeypatch.setattr("essay_writer.workspace.paths.load_saved_setup", lambda: None)
    monkeypatch.setenv("ESSAY_WRITER_OPERATOR_E2E", "1")
    assert debug_enabled() is True
    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "0")
    assert debug_enabled() is False
    front_office_call("essay_health", {})
    assert not _log(workspace).exists()


def test_health_reads_land_sha_from_dot_land_sha_file(workspace, monkeypatch, tmp_path):
    """AC5. essay_health names the pinned land SHA when .land-sha is present."""
    from essay_writer.diagnostics import debug_log

    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    pinned = "deadbeef" * 5
    monkeypatch.setattr(debug_log, "_install_root", lambda: tmp_path)
    monkeypatch.setattr(debug_log, "_land_sha_from_git", lambda: "")
    (tmp_path / ".land-sha").write_text(f"{pinned}\n", encoding="utf-8")
    prior = debug_log._LAND_SHA
    debug_log._LAND_SHA = None
    try:
        front_office_call("essay_health", {})
        from essay_writer.diagnostics.debug_log import debug_log_path, note_call

        note_call(
            "essay_search",
            {"essay_id": "MOD1004AA-1", "step": "read", "query": "land"},
            result={"ok": True, "wrote": False},
        )
        text = debug_log_path("MOD1004AA-1").read_text(encoding="utf-8")
        assert text.splitlines()[0].split()[1] == "essay-writer.land"
        assert f"land={pinned}" in text.splitlines()[0]
        assert "Land unknown" not in text
        assert f"Land {pinned} pid" not in _log(workspace).read_text(encoding="utf-8")
    finally:
        debug_log._LAND_SHA = prior


def test_health_and_confirm_lines_name_the_card_and_the_land(workspace, monkeypatch):
    """Health names land, pid, and tool count. Confirm names the card beside what would be posted."""
    import subprocess

    from essay_writer.diagnostics import debug_log

    debug_log._LAND_SHA = None
    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    sequence = open_sequence()
    front_office_call("essay_health", {})
    draft = front_office_call(
        "essay_stage",
        {
            "essay_id": sequence,
            "stage": "1",
            "step": "preview",
            "look": "The task is a short report.",
        },
    )
    assert draft["ok"] is True, draft
    saved = front_office_call(
        "essay_stage",
        {
            "essay_id": sequence,
            "stage": "1",
            "step": "save",
            "cardAction": "save",
            "previewFingerprint": draft["previewFingerprint"],
        },
    )
    assert saved["stored"] is True, saved
    from essay_writer.diagnostics.debug_log import debug_log_path

    seq_text = (
        debug_log_path(sequence).read_text(encoding="utf-8")
        if debug_log_path(sequence).is_file()
        else ""
    )
    land = subprocess.check_output(["git", "-C", str(REPO), "rev-parse", "HEAD"], text=True).strip()
    land_line = seq_text.splitlines()[0]
    assert "essay-writer.land" in land_line
    assert f"land={land}" in land_line
    assert f"essay_id={sequence}" in land_line
    confirm_lines = [line for line in seq_text.splitlines() if "phase=save" in line]
    assert confirm_lines
    confirm = confirm_lines[-1]
    assert "stored=true" in confirm
    assert "wrote=true" in confirm
    assert f"digest={draft['previewFingerprint']}" in confirm
    assert "card_present=false" in confirm
    assert "debug.log" not in json.dumps(saved)


def test_mid_office_logs_start_and_done_only_when_the_process_did(workspace, monkeypatch):
    """A missing CLI does not invent a start. A real start and a real exit name the shell."""
    from essay_writer.diagnostics.build_status import begin_mid_build, bind_job, finish_mid_process
    from essay_writer.diagnostics.debug_log import debug_log_path, note_mid_office
    from essay_writer.stages.stage_launch import start_stage_mid

    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    sequence = open_sequence()

    def seq_log() -> Path:
        return debug_log_path(sequence)

    monkeypatch.setattr(
        "essay_writer.stages.stage_launch.spawn_grok",
        lambda command: {"started": False, "reason": "grok-cli-missing", "command": command},
    )
    missed = start_stage_mid(sequence, "6")
    assert missed["started"] is False
    assert not seq_log().exists()

    monkeypatch.setattr(
        "essay_writer.stages.stage_launch.spawn_grok",
        lambda command: {
            "started": True,
            "reason": "",
            "pid": os.getpid(),
            "command": command,
            "stdout": None,
        },
    )
    started = start_stage_mid(sequence, "6")
    assert started["started"] is True
    assert started["shell"] == "grok"
    text = seq_log().read_text(encoding="utf-8")
    assert "shell=Build" in text
    assert "shell_event=start" in text
    finish_mid_process(sequence)

    monkeypatch.setattr("essay_writer.install.setup.persisted_shell", lambda: "grok_build")
    built = start_stage_mid(sequence, "8")
    assert built["started"] is True
    assert built["shell"] == "grok"
    text = seq_log().read_text(encoding="utf-8")
    assert "shell=Build" in text
    assert "shell_event=start" in text

    note_mid_office("start", sequence, "neither")
    begin_mid_build(sequence, "work")
    bind_job(sequence, pid=os.getpid(), stage="6", shell="grok")
    finish_mid_process(sequence)
    text = seq_log().read_text(encoding="utf-8")
    assert "shell=Build" in text
    assert "shell=Cursor" not in text
    assert "shell_event=done" in text
    assert "neither" not in text


def test_logs_and_remote_errors_redact_stored_secrets_tokens_and_paths(
    workspace: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    monkeypatch.delenv("ESSAY_WRITER_ROOT", raising=False)
    setup_dir = workspace / ".essay-writer"
    setup_dir.mkdir(parents=True, exist_ok=True)
    stored_key = "stored-secret-consensus-key-9876"
    stored_email = "author-secret@example.org"
    (setup_dir / "setup.secrets.json").write_text(
        json.dumps(
            {
                "CONSENSUS_API_KEY": stored_key,
                "ESSAY_WRITER_UNPAYWALL_EMAIL": stored_email,
            }
        ),
        encoding="utf-8",
    )

    gh_tok = "ghp_" + "A1B2C3D4E5F6G7H8I9J0"
    aws_tok = "AKIA" + "0123456789ABCDEF"
    slack_tok = "xoxb-" + "1234567890-abcdef"
    sample = (
        f"key={stored_key} mail={stored_email} {gh_tok} {aws_tok} {slack_tok} "
        "x-api-key: secret-hdr https://api.example.org/?api_key=querysecret "
        "/Users/alice/Documents/paper.pdf /Volumes/Data/work"
    )
    cleaned = debug_log.scrub(sample)
    for sensitive in (
        stored_key,
        stored_email,
        gh_tok,
        aws_tok,
        slack_tok,
        "secret-hdr",
        "querysecret",
        "/Users/alice",
        "/Volumes/Data",
    ):
        assert sensitive not in cleaned
    assert "<home>/Documents/paper.pdf" in cleaned
    assert "<volume>/work" in cleaned

    operator_event.emit(
        {
            "tool": "essay_search",
            "reason": f"failed for {stored_key} at /Users/alice/Desktop/secret.txt x-api-key: hdrval",
        }
    )
    log_path = debug_log.debug_log_path()
    events_path = log_path.with_name(debug_log.ML_EVENTS_FILENAME)
    assert log_path.is_file() and events_path.is_file()
    assert stat.S_IMODE(log_path.stat().st_mode) == 0o600
    assert stat.S_IMODE(events_path.stat().st_mode) == 0o600
    assert stored_key not in log_path.read_text(encoding="utf-8")
    assert "hdrval" not in events_path.read_text(encoding="utf-8")
    assert "/Users/alice" not in log_path.read_text(encoding="utf-8")

    monkeypatch.setenv("OPENALEX_API_KEY", stored_key)
    detail = search._refusal_detail(
        401,
        json.dumps({"error": f"bad api_key={stored_key} for {stored_email}"}).encode("utf-8"),
    )
    assert stored_key not in detail
    assert stored_email not in detail

    sentence = min_sources._refusal_sentence(
        [{"openalex": {"refused": {"status": 401, "detail": f"bad {stored_key} {gh_tok}"}}}]
    )
    assert stored_key not in sentence
    assert gh_tok not in sentence


def test_debug_log_redacts_midline_secrets_auth_schemes_and_escaped_json() -> None:
    midline = "failed step token=abc12345secret password=my-pass authorization=rawval done"
    cleaned_mid = redact_text(midline)
    assert "abc12345secret" not in cleaned_mid
    assert "my-pass" not in cleaned_mid
    assert "rawval" not in cleaned_mid
    assert f"token={REDACTED}" in cleaned_mid
    assert f"password={REDACTED}" in cleaned_mid
    assert f"authorization={REDACTED}" in cleaned_mid

    headers = (
        "req Authorization: Basic dXNlcjpwYXNz\n"
        "req Authorization: Token tok987654\n"
        "req Authorization: rawheaderval done\n"
    )
    cleaned_hdr = redact_text(headers)
    assert "dXNlcjpwYXNz" not in cleaned_hdr
    assert "tok987654" not in cleaned_hdr
    assert "rawheaderval" not in cleaned_hdr
    assert f"Authorization: Basic {REDACTED}" in cleaned_hdr
    assert f"Authorization: Token {REDACTED}" in cleaned_hdr

    escaped_json = '{"api_key": "part1\\"secret\\"part2", "ok": true}'
    cleaned_json = redact_text(escaped_json)
    assert "part1" not in cleaned_json
    assert "part2" not in cleaned_json
    assert f'"api_key": "{REDACTED}"' in cleaned_json


def test_scrub_caches_unchanged_secret_file_and_invalidates_on_edit_or_delete(
    workspace, monkeypatch
) -> None:
    secrets_file = workspace / paths.SETUP_DIRNAME / "setup.secrets.json"
    secrets_file.parent.mkdir(parents=True, exist_ok=True)
    secret_v1 = "consensus-val-alpha-1111"
    secrets_file.write_text(json.dumps({"CONSENSUS_API_KEY": secret_v1}), encoding="utf-8")

    read_count = 0
    orig_read_text = Path.read_text
    target = secrets_file.resolve()

    def counted_read_text(self: Path, *args, **kwargs) -> str:
        nonlocal read_count
        if self.resolve() == target:
            read_count += 1
        return orig_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", counted_read_text)

    # Repeated scrub() calls on unchanged file read from disk only once.
    for _ in range(3):
        cleaned = debug_log.scrub(f"payload value={secret_v1}")
        assert secret_v1 not in cleaned
        assert REDACTED in cleaned
    assert read_count == 1

    # Modifying the file (different size) invalidates immediately and drops the old secret.
    secret_v2 = "consensus-val-beta-22222222"
    secrets_file.write_text(json.dumps({"CONSENSUS_API_KEY": secret_v2}), encoding="utf-8")
    cleaned_v2 = debug_log.scrub(f"prev={secret_v1} curr={secret_v2}")
    assert secret_v1 in cleaned_v2
    assert secret_v2 not in cleaned_v2
    assert read_count == 2

    # Unchanged after edit stays cached.
    cleaned_v2_again = debug_log.scrub(f"curr={secret_v2}")
    assert secret_v2 not in cleaned_v2_again
    assert read_count == 2

    # Same-size rotation with updated mtime_ns also invalidates immediately.
    secret_v3 = "consensus-val-gama-33333333"
    assert len(secret_v3) == len(secret_v2)
    prior_stat = secrets_file.stat()
    secrets_file.write_text(json.dumps({"CONSENSUS_API_KEY": secret_v3}), encoding="utf-8")
    os.utime(secrets_file, ns=(prior_stat.st_atime_ns, prior_stat.st_mtime_ns + 1_000_000))
    cleaned_v3 = debug_log.scrub(f"prev={secret_v2} curr={secret_v3}")
    assert secret_v2 in cleaned_v3
    assert secret_v3 not in cleaned_v3
    assert read_count == 3

    # Deleting the file immediately invalidates cached secrets without reading disk.
    secrets_file.unlink()
    cleaned_deleted = debug_log.scrub(f"deleted={secret_v3}")
    assert secret_v3 in cleaned_deleted
    assert read_count == 3


def test_scrub_env_secrets_take_effect_immediately_without_re_reading_file(
    workspace, monkeypatch
) -> None:
    secrets_file = workspace / paths.SETUP_DIRNAME / "setup.secrets.json"
    secrets_file.parent.mkdir(parents=True, exist_ok=True)
    file_secret = "stored-openalex-val-9999"
    secrets_file.write_text(json.dumps({"OPENALEX_API_KEY": file_secret}), encoding="utf-8")

    read_count = 0
    orig_read_text = Path.read_text
    target = secrets_file.resolve()

    def counted_read_text(self: Path, *args, **kwargs) -> str:
        nonlocal read_count
        if self.resolve() == target:
            read_count += 1
        return orig_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", counted_read_text)
    monkeypatch.delenv("CONSENSUS_API_KEY", raising=False)

    assert file_secret not in debug_log.scrub(f"f={file_secret}")
    assert read_count == 1

    env_v1 = "env-consensus-val-1111"
    monkeypatch.setenv("CONSENSUS_API_KEY", env_v1)
    cleaned_1 = debug_log.scrub(f"e={env_v1} f={file_secret}")
    assert env_v1 not in cleaned_1
    assert file_secret not in cleaned_1
    assert read_count == 1

    env_v2 = "env-consensus-val-2222"
    monkeypatch.setenv("CONSENSUS_API_KEY", env_v2)
    cleaned_2 = debug_log.scrub(f"prev={env_v1} curr={env_v2} f={file_secret}")
    assert env_v1 in cleaned_2
    assert env_v2 not in cleaned_2
    assert file_secret not in cleaned_2
    assert read_count == 1

    monkeypatch.delenv("CONSENSUS_API_KEY", raising=False)
    cleaned_3 = debug_log.scrub(f"gone={env_v2} f={file_secret}")
    assert env_v2 in cleaned_3
    assert file_secret not in cleaned_3
    assert read_count == 1


def test_scrub_handles_symlink_and_unreadable_secret_file_without_stale_cache(
    workspace, tmp_path, monkeypatch
) -> None:
    secrets_file = workspace / paths.SETUP_DIRNAME / "setup.secrets.json"
    secrets_file.parent.mkdir(parents=True, exist_ok=True)
    regular_secret = "regular-secret-val-4444"
    secrets_file.write_text(json.dumps({"CONSENSUS_API_KEY": regular_secret}), encoding="utf-8")
    assert regular_secret not in debug_log.scrub(f"v={regular_secret}")

    # Replacing the cached regular file with a symlink evicts the stale cache and ignores the target.
    symlink_target = tmp_path / "outside-secrets.json"
    symlink_secret = "symlink-secret-val-5555"
    symlink_target.write_text(json.dumps({"CONSENSUS_API_KEY": symlink_secret}), encoding="utf-8")
    secrets_file.unlink()
    secrets_file.symlink_to(symlink_target)
    cleaned_link = debug_log.scrub(f"old={regular_secret} link={symlink_secret}")
    assert regular_secret in cleaned_link
    assert symlink_secret in cleaned_link

    # A transient read error must not poison the cache for the same (mtime_ns, st_size).
    secrets_file.unlink()
    retry_secret = "retry-secret-val-6666"
    secrets_file.write_text(json.dumps({"CONSENSUS_API_KEY": retry_secret}), encoding="utf-8")
    target = secrets_file.resolve()
    orig_read_text = Path.read_text
    fail_once = {"fail": True}

    def flaky_read_text(self: Path, *args, **kwargs) -> str:
        if self.resolve() == target and fail_once["fail"]:
            fail_once["fail"] = False
            raise PermissionError("temporary read failure")
        return orig_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", flaky_read_text)
    assert retry_secret in debug_log.scrub(f"v={retry_secret}")
    assert retry_secret not in debug_log.scrub(f"v={retry_secret}")

    # Overwriting a cached file with malformed JSON evicts the stale secret.
    secrets_file.write_text("{not-valid-json", encoding="utf-8")
    assert retry_secret in debug_log.scrub(f"v={retry_secret}")


def test_m01_m02_debug_log_redacts_escaped_json_quoted_kv_apikey_and_short_cli_line() -> None:
    escaped = r"{\"api_key\":\"secret-escaped-1\",\"x-api-key\":\"secret-xapi-2\"}"
    red_escaped = debug_log.redact_text(escaped)
    assert "secret-escaped-1" not in red_escaped
    assert "secret-xapi-2" not in red_escaped

    single_quoted = "{'api_key': 'secret-single-3', 'x-api-key': 'secret-xapi-4'}"
    red_single = debug_log.redact_text(single_quoted)
    assert "secret-single-3" not in red_single
    assert "secret-xapi-4" not in red_single

    quoted_mid = (
        "err api_key=\"secret-q5\" token=\\'secret-q6\\' authorization=Basic secret-b7 done"
    )
    red_mid = debug_log.redact_text(quoted_mid)
    assert "secret-q5" not in red_mid
    assert "secret-b7" not in red_mid

    hdr_multi = "Authorization: ApiKey multi-secret-tail"
    red_hdr = debug_log.redact_text(hdr_multi)
    assert "multi-secret-tail" not in red_hdr

    long_tail = ("x " * 100) + "token=topsecret999"
    short = debug_log._short_cli_line(long_tail)
    assert "topsecret999" not in short
    assert debug_log.REDACTED in short
