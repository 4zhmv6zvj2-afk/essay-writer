from __future__ import annotations

import json
import zipfile

import pytest

from essay_writer.diagnostics.debug_log import essay_debug_export, support_bundle
from essay_writer.diagnostics.incident import incident_path, note, rotated_path
from essay_writer.diagnostics.operator_event import MAX_BYTES, MAX_LINES, debug_tail, emit
from essay_writer.diagnostics.redaction import debug_enabled, debug_log_path, ml_events_path
from essay_writer.server import main
from essay_writer.workspace.confirm import refuse

SENTINEL = "ZEBRASENTINEL"
SECRET = "github_pat_" + ("a" * 22)
HOME = "/Users/student/Documents/essay"
SEQUENCE = "MOD1004AA-1"


def _lines(path) -> list[str]:
    if not path.is_file():
        return []
    return [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _rows(path) -> list[dict]:
    return [json.loads(line) for line in _lines(path)]


def test_debug_on_writes_one_row_and_one_line(workspace, monkeypatch) -> None:
    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    emit(
        {
            "t": "",
            "tool": "essay_search",
            "phase": "read",
            "query": "chokepoints " + ("Q" * 100),
            "ok": False,
            "wrote": False,
            "title": "T" * 200,
            "reason": "R" * 200,
            "refused": "setup",
            "shell": "Cursor",
            "shell_event": "exit",
            "stderr": "E" * 200,
        }
    )
    rows = _rows(ml_events_path())
    assert len(rows) == 1
    row = rows[0]
    assert row["tool"] == "essay_search"
    assert row["query"] == ("chokepoints " + ("Q" * 100))[:80]
    assert row["title"] == "T" * 120
    assert row["reason"] == "R" * 160
    assert row["stderr"] == "E" * 160
    assert len(_lines(debug_log_path())) == 1
    line = _lines(debug_log_path())[0]
    assert "essay_search" in line
    assert f"query={row['query']}" in line
    assert f"title={row['title']}" in line
    assert f"reason={row['reason']}" in line
    assert f"stderr={row['stderr']}" in line
    assert _rows(ml_events_path()).count(row) == 1


def test_debug_off_creates_neither_file(workspace, monkeypatch) -> None:
    monkeypatch.delenv("ESSAY_WRITER_DEBUG", raising=False)
    assert debug_enabled() is False
    emit({"t": "", "tool": "essay_health", "phase": "read", "query": SENTINEL})
    emit({"t": "", "tool": "essay_search", "phase": "read", "query": SENTINEL, "title": SENTINEL})
    assert debug_enabled() is False
    assert not debug_log_path().exists()
    assert not ml_events_path().exists()
    assert not debug_log_path().with_name("debug.log.1").exists()
    assert not ml_events_path().with_name("ml-events.jsonl.1").exists()


def test_debug_tail_prints_views_without_enabling_debug(workspace, monkeypatch, capsys) -> None:
    monkeypatch.delenv("ESSAY_WRITER_DEBUG", raising=False)
    main(["--debug-tail"])
    assert capsys.readouterr().out == ""
    assert debug_enabled() is False
    assert not ml_events_path().exists()
    assert not debug_log_path().exists()
    assert not incident_path().exists()

    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    emit(
        {
            "t": "",
            "tool": "essay_health",
            "phase": "read",
            "query": HOME,
            "reason": SECRET,
        }
    )
    emit(
        {
            "t": "",
            "tool": "essay_search",
            "phase": "read",
            "essay_id": SEQUENCE,
            "query": "sequence-mark",
        }
    )
    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "0")
    assert debug_enabled() is False
    main(["--debug-tail"])
    printed = capsys.readouterr().out
    assert "essay_health" in printed
    assert "<home>" in printed
    assert "/Users/student" not in printed
    assert SECRET not in printed
    assert "[redacted]" in printed
    assert "sequence-mark" not in printed
    assert debug_enabled() is False
    assert not incident_path().exists()

    main(["--debug-tail", SEQUENCE])
    sequenced = capsys.readouterr().out
    assert "sequence-mark" in sequenced
    assert "essay-writer.land" in sequenced
    assert "essay_health" not in sequenced
    assert debug_enabled() is False

    main(["--debug-tail", "not a sequence"])
    assert "essay_health" in capsys.readouterr().out


def test_debug_tail_missing_live_ignores_the_rotated_file(workspace, monkeypatch, capsys) -> None:
    monkeypatch.delenv("ESSAY_WRITER_DEBUG", raising=False)
    folder = debug_log_path().parent
    folder.mkdir(parents=True, exist_ok=True)
    rotated = folder / "ml-events.jsonl.1"
    rotated.write_text(
        json.dumps(
            {"t": "2026-01-01T00:00:00+00:00", "tool": "essay_health", "query": "rotated-only"}
        )
        + "\n",
        encoding="utf-8",
    )
    main(["--debug-tail"])
    assert capsys.readouterr().out == ""
    assert not ml_events_path().exists()
    assert rotated.is_file()
    assert debug_enabled() is False
    assert not incident_path().exists()


def test_debug_tail_missing_is_quiet_and_unreadable_exits(workspace, monkeypatch) -> None:
    monkeypatch.delenv("ESSAY_WRITER_DEBUG", raising=False)
    assert debug_tail(None) == 0
    assert not ml_events_path().exists()
    live = ml_events_path()
    live.parent.mkdir(parents=True, exist_ok=True)
    live.mkdir()
    with pytest.raises(SystemExit) as caught:
        main(["--debug-tail"])
    assert caught.value.code == 1
    assert debug_enabled() is False
    assert not incident_path().exists()


def test_tail_reads_rotated_then_live(workspace, monkeypatch, capsys) -> None:
    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    folder = debug_log_path().parent
    folder.mkdir(parents=True, exist_ok=True)
    older = [
        {"t": "2026-01-01T00:00:00+00:00", "tool": "essay_health", "query": "older-a"},
        {"t": "2026-01-01T00:00:01+00:00", "tool": "essay_health", "query": "older-b"},
    ]
    live = {"t": "2026-01-01T00:00:02+00:00", "tool": "essay_search", "query": "live-c"}
    (folder / "ml-events.jsonl.1").write_text(
        "".join(json.dumps(row, sort_keys=True) + "\n" for row in older),
        encoding="utf-8",
    )
    (folder / "ml-events.jsonl").write_text(
        json.dumps(live, sort_keys=True) + "\n", encoding="utf-8"
    )
    assert debug_tail(None, limit=2) == 0
    printed = capsys.readouterr().out.splitlines()
    assert len(printed) == 2
    assert "query=older-b" in printed[0]
    assert "query=live-c" in printed[1]
    assert "query=older-a" not in "\n".join(printed)


def test_rotation_renames_both_files_at_the_line_cap(workspace, monkeypatch) -> None:
    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    for index in range(MAX_LINES):
        emit(
            {"t": "", "tool": "essay_health", "phase": "read", "ok": True, "query": f"row-{index}"}
        )
    assert len(_lines(ml_events_path())) == MAX_LINES
    assert not ml_events_path().with_name("ml-events.jsonl.1").exists()
    emit({"t": "", "tool": "essay_search", "phase": "read", "query": "after-cap"})
    assert len(_lines(ml_events_path().with_name("ml-events.jsonl.1"))) == MAX_LINES
    assert len(_lines(debug_log_path().with_name("debug.log.1"))) == MAX_LINES
    live = _rows(ml_events_path())
    assert len(live) == 1
    assert live[0]["query"] == "after-cap"
    assert len(_lines(debug_log_path())) == 1
    assert "after-cap" in _lines(debug_log_path())[0]
    assert "row-0" in _lines(debug_log_path().with_name("debug.log.1"))[0]


def test_rotation_renames_both_files_at_the_byte_cap(workspace, monkeypatch) -> None:
    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    debug_log_path().parent.mkdir(parents=True, exist_ok=True)
    debug_log_path().write_bytes(b"x" * MAX_BYTES)
    ml_events_path().write_text(
        '{"t":"2026-01-01T00:00:00+00:00","tool":"essay_health"}\n',
        encoding="utf-8",
    )
    emit({"t": "", "tool": "essay_search", "phase": "read", "query": "byte-cap"})
    assert debug_log_path().with_name("debug.log.1").read_bytes() == b"x" * MAX_BYTES
    rotated = ml_events_path().with_name("ml-events.jsonl.1").read_text(encoding="utf-8")
    assert "essay_health" in rotated
    assert "byte-cap" not in rotated
    assert _rows(ml_events_path())[0]["query"] == "byte-cap"
    assert "byte-cap" in debug_log_path().read_text(encoding="utf-8")


def test_a_failed_rename_skips_the_append(workspace, monkeypatch) -> None:
    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    debug_log_path().parent.mkdir(parents=True, exist_ok=True)
    debug_log_path().write_bytes(b"x" * MAX_BYTES)
    ml_events_path().write_text('{"tool":"essay_health"}\n', encoding="utf-8")

    def _fail(*_args: object, **_kwargs: object) -> None:
        raise OSError("rename failed")

    monkeypatch.setattr("os.replace", _fail)
    emit({"t": "", "tool": "essay_search", "phase": "read", "query": "skipped"})
    assert debug_log_path().read_bytes() == b"x" * MAX_BYTES
    assert ml_events_path().read_text(encoding="utf-8") == '{"tool":"essay_health"}\n'
    assert not debug_log_path().with_name("debug.log.1").exists()


def test_one_emit_does_not_write_a_second_row(workspace, monkeypatch) -> None:
    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    emit({"t": "", "tool": "essay_health", "phase": "read", "query": "once"})
    assert len(_rows(ml_events_path())) == 1
    assert len(_lines(debug_log_path())) == 1
    emit(
        {
            "t": "",
            "tool": "essay_search",
            "phase": "draft",
            "essay_id": SEQUENCE,
            "query": "door-once",
        }
    )
    tools = [row["tool"] for row in _rows(ml_events_path(SEQUENCE))]
    assert tools == ["essay-writer.land", "essay_search"]
    assert tools.count("essay_search") == 1
    assert len(_lines(debug_log_path(SEQUENCE))) == 2


def test_export_redacts_a_home_path_and_a_secret(workspace, monkeypatch) -> None:
    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    emit(
        {
            "t": "",
            "tool": "essay_health",
            "phase": "read",
            "query": HOME,
            "reason": SECRET,
        }
    )
    debug_log_path().with_name("debug.log.1").write_text(f"title={HOME}\n", encoding="utf-8")
    exported = essay_debug_export()
    assert exported["ok"] is True
    archive = workspace / "debug.zip"
    with zipfile.ZipFile(archive) as zipped:
        names = zipped.namelist()
        assert "debug.log" in names
        assert "debug.log.1" in names
        assert "ml-events.jsonl" in names
        blob = b"\n".join(zipped.read(name) for name in names).decode("utf-8")
    assert "/Users/student" not in blob
    assert "<home>" in blob
    assert SECRET not in blob
    assert "[redacted]" in blob


def test_sentinel_stays_on_the_opt_in_record(workspace, monkeypatch) -> None:
    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    emit(
        {
            "t": "",
            "tool": "essay_search",
            "phase": "read",
            "query": SENTINEL,
            "ok": False,
            "wrote": False,
            "title": SENTINEL,
            "reason": SENTINEL,
            "refused": "setup",
            "shell": "Build",
            "shell_event": "done",
            "stderr": SENTINEL,
        }
    )
    refuse("sentinel-check", SENTINEL, next="Try this step again in plain text.")
    for index in range(MAX_LINES):
        note(f"n-{index}", severity="info", disposition="fallback")
    assert incident_path().is_file()
    assert rotated_path().is_file()
    bundled = support_bundle()
    assert bundled["ok"] is True
    opt_in = "\n".join(
        path.read_text(encoding="utf-8")
        for path in (debug_log_path(), ml_events_path())
        if path.is_file()
    )
    assert opt_in.count(SENTINEL) >= 4
    row = _rows(ml_events_path())[0]
    for key in ("query", "title", "reason", "stderr"):
        assert row[key] == SENTINEL
    incident_text = incident_path().read_text(encoding="utf-8")
    rotated_text = rotated_path().read_text(encoding="utf-8")
    assert SENTINEL not in incident_text
    assert SENTINEL not in rotated_text
    with zipfile.ZipFile(workspace / "support.zip") as zipped:
        names = zipped.namelist()
        assert "debug.log" not in names
        assert "debug.log.1" not in names
        assert "ml-events.jsonl" not in names
        assert "ml-events.jsonl.1" not in names
        blob = b"\n".join(zipped.read(name) for name in names)
    assert SENTINEL.encode() not in blob


def test_bare_refuse_records_incident_with_empty_tool_and_stage(workspace) -> None:
    bare = refuse("bare-frame", "Ask again.", next="Ask me to run this step again.")
    assert bare["refused"] == "bare-frame"
    framed = [row for row in _rows(incident_path()) if row.get("code") == "bare-frame"]
    assert len(framed) == 1
    assert framed[0]["tool"] == ""
    assert framed[0]["stage"] == ""


def test_operator_event_strips_ansi_and_control_chars_and_debug_tail_refuses_symlinks(
    workspace,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    emit(
        {
            "tool": "essay_health",
            "reason": "ok\x1b[31mRED\x1b[0m\x07\x1b]0;spoof\x07done",
            "stderr": "sk-or-v1-\x1b[32mAbCdEfGh12345678\x1b[0m",
        }
    )
    row = _rows(ml_events_path())[0]
    assert "\x1b" not in row["reason"]
    assert "\x07" not in row["reason"]
    assert "spoof" not in row["reason"]
    assert "RED" in row["reason"]
    assert "sk-or-v1" not in row["stderr"]
    assert "[redacted]" in row["stderr"]

    # Pre-existing raw ANSI/control chars in ml-events.jsonl are stripped on tail stdout.
    live = ml_events_path()
    live.write_text(
        json.dumps(
            {
                "t": "2026-01-01T00:00:00+00:00",
                "tool": "essay_health",
                "reason": "hi\x1b[31mX\x1b[0m\x07\x1b]0;title\x07!",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    assert debug_tail() == 0
    out = capsys.readouterr().out
    assert "\x1b" not in out
    assert "\x07" not in out
    assert "title" not in out

    # Symlink live file is refused (exit 1, nothing printed).
    secret = workspace / "outside.jsonl"
    secret.write_text(live.read_text(encoding="utf-8"), encoding="utf-8")
    live.unlink()
    live.symlink_to(secret)
    assert debug_tail() == 1
    assert capsys.readouterr().out == ""

    # Broken symlink live file is refused (exit 1).
    live.unlink()
    live.symlink_to(workspace / "does-not-exist.jsonl")
    assert debug_tail() == 1
    assert capsys.readouterr().out == ""

    # Symlink rotated file is refused (exit 1).
    live.unlink()
    live.write_text(secret.read_text(encoding="utf-8"), encoding="utf-8")
    rotated = live.with_name("ml-events.jsonl.1")
    rotated.symlink_to(secret)
    assert debug_tail() == 1
    assert capsys.readouterr().out == ""


def test_read_bytes_nofollow_refuses_fifo_nonblocking_and_windows_symlink(
    workspace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import os
    import signal
    import sys

    from essay_writer.diagnostics import operator_event
    from essay_writer.diagnostics.log_io import read_bytes_nofollow

    secret = workspace / "target.jsonl"
    secret.write_text('{"tool":"essay_health"}\n', encoding="utf-8")
    link = workspace / "link.jsonl"
    link.symlink_to(secret)

    with monkeypatch.context() as mp:
        mp.setattr(os, "O_NOFOLLOW", 0, raising=False)
        with pytest.raises(OSError, match="symlink"):
            read_bytes_nofollow(link)

    if sys.platform != "win32" and hasattr(os, "mkfifo"):
        fifo = workspace / "pipe.jsonl"
        os.mkfifo(fifo)

        def _timeout(_signum: int, _frame: object) -> None:
            raise TimeoutError("read_bytes_nofollow blocked on FIFO")

        old_handler = signal.signal(signal.SIGALRM, _timeout)
        signal.alarm(2)
        try:
            with pytest.raises(OSError):
                read_bytes_nofollow(fifo)
            assert operator_event.debug_tail() == 0
        finally:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, old_handler)


def test_operator_log_append_enforces_repo_guard_isreg_fifo_cloexec_and_symlink_ancestors(
    workspace,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import os
    import signal
    import sys
    from pathlib import Path

    from essay_writer.diagnostics import operator_event
    from essay_writer.workspace import durable

    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    sample_record: dict[str, object] = {
        "t": "2026-01-01T00:00:00+00:00",
        "tool": "essay_health",
        "phase": "read",
    }

    # 1. Repo-write guard refuses writing operator logs inside a code checkout before mkdir.
    fake_repo = tmp_path / "fake-repo"
    (fake_repo / "src" / "essay_writer").mkdir(parents=True)
    (fake_repo / "pyproject.toml").write_text("[project]\nname='essay-writer'\n", encoding="utf-8")
    monkeypatch.setattr(durable, "repo_root", lambda: fake_repo)
    repo_target = fake_repo / "src" / "_never_operator_logs"
    with pytest.raises(durable.RepoSaveRefused):
        operator_event._append(repo_target, sample_record, None)
    assert not repo_target.exists()
    monkeypatch.undo()
    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")

    # 2. Symlinked ancestor directory is refused without creating files in target.
    outside_dir = tmp_path / "outside-op-dir"
    outside_dir.mkdir()
    sym_dir = workspace / "sym-op-dir"
    sym_dir.symlink_to(outside_dir)
    with pytest.raises(OSError):
        operator_event._append(sym_dir, sample_record, None)
    assert not (outside_dir / "debug.log").exists()
    assert not (outside_dir / "ml-events.jsonl").exists()

    # 3. Mocked Windows junction ancestor is refused.
    junc_dir = workspace / "junc-op-dir"
    junc_dir.mkdir()
    with monkeypatch.context() as mp:
        mp.setattr(type(junc_dir), "is_junction", lambda self: self == junc_dir, raising=False)
        with pytest.raises(OSError):
            operator_event._append(junc_dir, sample_record, None)
    assert not (junc_dir / "debug.log").exists()
    assert not (junc_dir / "ml-events.jsonl").exists()

    # 4. Symlinked rotated sibling aborts rotation atomically (neither live file rotated).
    rot_dir = tmp_path / "rot-symlink-dir"
    rot_dir.mkdir()
    outside_rot = tmp_path / "outside-rotated.txt"
    outside_rot.write_text("KEEP\n", encoding="utf-8")
    (rot_dir / "debug.log").write_bytes(b"x" * MAX_BYTES)
    (rot_dir / "ml-events.jsonl").write_text(
        '{"t":"2026-01-01T00:00:00+00:00","tool":"essay_health"}\n',
        encoding="utf-8",
    )
    (rot_dir / "ml-events.jsonl.1").symlink_to(outside_rot)
    with pytest.raises(OSError):
        operator_event._append(rot_dir, sample_record, None)
    assert (rot_dir / "debug.log").is_file()
    assert not (rot_dir / "debug.log.1").exists()
    assert outside_rot.read_text(encoding="utf-8") == "KEEP\n"

    # 5. Non-regular FIFO target is refused even when a reader is attached (S_ISREG guard).
    if sys.platform != "win32" and hasattr(os, "mkfifo"):
        fifo_dir = tmp_path / "fifo-op-dir"
        fifo_dir.mkdir()
        fifo = fifo_dir / "ml-events.jsonl"
        os.mkfifo(fifo)

        def _timeout(_signum: int, _frame: object) -> None:
            raise TimeoutError("operator log append blocked on FIFO")

        old_handler = signal.signal(signal.SIGALRM, _timeout)
        signal.alarm(2)
        reader_fd = os.open(fifo, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
        try:
            from essay_writer.diagnostics import log_io

            with pytest.raises(OSError):
                log_io.append_private_bytes(fifo, b'{"tool":"fifo"}\n')
            with pytest.raises(OSError):
                operator_event._append(fifo_dir, sample_record, None)
            assert os.read(reader_fd, 64) == b""
        finally:
            os.close(reader_fd)
            signal.alarm(0)
            signal.signal(signal.SIGALRM, old_handler)

        # Also refused cleanly without a reader (non-blocking).
        old_handler = signal.signal(signal.SIGALRM, _timeout)
        signal.alarm(2)
        try:
            with pytest.raises(OSError):
                log_io.append_private_bytes(fifo, b'{"tool":"fifo"}\n')
            with pytest.raises(OSError):
                operator_event._append(fifo_dir, sample_record, None)
        finally:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, old_handler)

    # 6. Pre-existing loose-mode 0644 operator logs are tightened to 0600 on append,
    #    and os.open receives O_CLOEXEC + O_NOFOLLOW.
    upgrade_dir = tmp_path / "upgrade-op-dir"
    upgrade_dir.mkdir()
    live_events = upgrade_dir / "ml-events.jsonl"
    live_debug = upgrade_dir / "debug.log"
    live_events.write_text(
        '{"t":"2026-01-01T00:00:00+00:00","tool":"essay_health"}\n', encoding="utf-8"
    )
    live_debug.write_text("2026-01-01T00:00:00+00:00 essay_health\n", encoding="utf-8")
    if sys.platform != "win32":
        live_events.chmod(0o644)
        live_debug.chmod(0o644)

    real_open = os.open
    opened_flags: list[int] = []

    def _spy_open(path: object, flags: int, *args: object, **kwargs: object) -> int:
        if Path(str(path)).name in {"ml-events.jsonl", "debug.log"}:
            opened_flags.append(flags)
        return real_open(path, flags, *args, **kwargs)

    with monkeypatch.context() as mp:
        mp.setattr(os, "open", _spy_open)
        operator_event._append(upgrade_dir, sample_record, None)
    assert opened_flags
    if hasattr(os, "O_CLOEXEC"):
        assert all(flags & os.O_CLOEXEC for flags in opened_flags)
    if hasattr(os, "O_NOFOLLOW"):
        assert all(flags & os.O_NOFOLLOW for flags in opened_flags)
    if sys.platform != "win32":
        import stat

        assert stat.S_IMODE(live_events.stat().st_mode) == 0o600
        assert stat.S_IMODE(live_debug.stat().st_mode) == 0o600

    # 7. debug_tail refuses a symlinked ancestor directory (exit 1).
    (outside_dir / "ml-events.jsonl").write_text(
        '{"t":"2026-01-01T00:00:00+00:00","tool":"essay_health"}\n',
        encoding="utf-8",
    )
    with monkeypatch.context() as mp:
        mp.setattr(
            operator_event.redaction,
            "debug_log_path",
            lambda _eid=None: sym_dir / "debug.log",
        )
        assert debug_tail() == 1
