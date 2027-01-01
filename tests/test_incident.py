"""The always-on incident record, its rotation, and the support bundle."""

from __future__ import annotations

import hashlib
import json
import stat
import sys
import threading
import zipfile
from pathlib import Path

import pytest

from essay_writer.diagnostics import incident
from essay_writer.diagnostics.debug_log import essay_debug_wipe, support_bundle
from essay_writer.diagnostics.incident import (
    ALLOWED_MESSAGES,
    FILENAME,
    call_frame,
    incident_path,
    note,
    note_exception,
    rotated_path,
)
from essay_writer.server import main
from essay_writer.workspace.confirm import refuse
from essay_writer.workspace.paths import workspace_root

ROOT = Path(__file__).resolve().parents[1]
ESSAY = "The fisheries opening stayed on the page."
SECRET = "consensus-value-aaa"
EMAIL = "reader@example.com"


def _rows() -> list[dict]:
    path = incident_path()
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def _plant(code: str, *, step: str = "title") -> None:
    note(code, severity="info", disposition="fallback", tool="word", step=step)


def test_the_record_lives_in_the_app_folder_at_mode_0600(workspace) -> None:
    _plant("word-title-spare")
    path = incident_path()
    assert path == workspace_root() / FILENAME
    assert path.parent == workspace
    if sys.platform != "win32":
        assert path.stat().st_mode & 0o777 == 0o600


def test_an_existing_record_is_tightened_to_0600(workspace) -> None:
    path = incident_path()
    path.write_text("", encoding="utf-8")
    path.chmod(0o644)
    _plant("word-title-spare")
    assert path.is_file()
    if sys.platform != "win32":
        assert path.stat().st_mode & 0o777 == 0o600


def test_a_refusal_is_recorded_with_debug_off(workspace, monkeypatch) -> None:
    monkeypatch.delenv("ESSAY_WRITER_DEBUG", raising=False)
    reason = "Say what you want cleared, such as delete the logs or clear debug log."
    body = refuse("debug-wipe", reason, next="Ask again with delete the logs, or clear debug log.")
    assert body["ok"] is False
    assert body["reason"] == reason
    row = _rows()[-1]
    assert row["code"] == "debug-wipe"
    assert row["severity"] == "error"
    assert row["disposition"] == "refuse"
    assert row["message"] == ""
    assert reason not in incident_path().read_text(encoding="utf-8")


def test_an_exception_keeps_the_class_and_drops_the_message(workspace, monkeypatch) -> None:
    monkeypatch.delenv("ESSAY_WRITER_DEBUG", raising=False)
    monkeypatch.setenv("ESSAY_WRITER_BUILD", "build-p910")
    from essay_writer.diagnostics import incident

    incident._CACHE.pop("build", None)
    try:

        def handler(essay_id: str, stage: str) -> None:
            raise RuntimeError(f"{ESSAY} {EMAIL} {SECRET}")

        with pytest.raises(RuntimeError, match="fisheries"):
            with call_frame("essay_health", {"essay_id": "MOD1004AA-1", "stage": "3"}):
                try:
                    handler("MOD1004AA-1", "3")
                except RuntimeError as exc:
                    note_exception(exc)
                    raise
        row = _rows()[-1]
        text = incident_path().read_text(encoding="utf-8")
        assert row["code"] == "unhandled"
        assert row["exc"] == "RuntimeError"
        assert row["message"] == ""
        assert row["tool"] == "essay_health"
        assert row["stage"] == "3"
        assert row["sequence"] == "MOD1004AA-1"
        assert row["build"] == "build-p910"
        assert ESSAY not in text
        assert EMAIL not in text
        assert SECRET not in text
    finally:
        incident._CACHE.clear()


def test_an_allowlisted_exception_message_is_kept(workspace) -> None:
    message = next(iter(ALLOWED_MESSAGES))

    def handler() -> None:
        raise RuntimeError(message)

    with pytest.raises(RuntimeError, match="Windows"):
        with call_frame("essay_health", {}):
            try:
                handler()
            except RuntimeError as exc:
                note_exception(exc)
                raise
    row = _rows()[-1]
    assert row["exc"] == "RuntimeError"
    assert row["code"] == "unhandled"
    assert row["message"] == message


def test_the_same_code_is_one_line_per_call(workspace) -> None:
    def handler() -> dict:
        note(
            "page-cursor-repeat",
            severity="warn",
            disposition="fallback",
            tool="read",
            step="page",
        )
        note(
            "page-cursor-repeat",
            severity="warn",
            disposition="fallback",
            tool="read",
            step="page",
        )
        return {"ok": True, "kept": "answer"}

    with call_frame("essay_search", {}):
        assert handler()["kept"] == "answer"
    assert len(_rows()) == 1
    with call_frame("essay_search", {}):
        handler()
    assert len(_rows()) == 2


def test_the_two_hundredth_line_rotates(workspace) -> None:
    for index in range(200):
        _plant(f"row-{index}")
    assert rotated_path().is_file() is False
    _plant("row-200")
    assert len(rotated_path().read_text(encoding="utf-8").splitlines()) == 200
    assert [row["code"] for row in _rows()] == ["row-200"]
    if sys.platform != "win32":
        assert rotated_path().stat().st_mode & 0o777 == 0o600


def test_a_byte_cap_rotates(workspace, monkeypatch) -> None:
    from essay_writer.diagnostics import incident

    monkeypatch.setattr(incident, "MAX_BYTES", 80)
    monkeypatch.setattr(incident, "MAX_LINES", 1000)
    _plant("byte-one")
    _plant("byte-two")
    assert "byte-one" in rotated_path().read_text(encoding="utf-8")
    assert [row["code"] for row in _rows()] == ["byte-two"]


def test_concurrent_appends_do_not_drop_a_line(workspace, monkeypatch) -> None:
    from essay_writer.diagnostics import incident

    monkeypatch.setattr(incident, "MAX_LINES", 15)
    for index in range(15):
        _plant(f"old-{index}")
    errors: list[BaseException] = []

    def worker(index: int) -> None:
        try:
            note(
                f"new-{index}",
                severity="warn",
                disposition="retry",
                tool="read",
                step="fetch",
            )
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(index,)) for index in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    kept = {
        json.loads(line)["code"]
        for path in (incident_path(), rotated_path())
        if path.is_file()
        for line in path.read_text(encoding="utf-8").splitlines()
    }
    assert kept == {f"old-{index}" for index in range(15)} | {f"new-{index}" for index in range(8)}


def test_wipe_removes_the_record_and_the_rotated_file(workspace, monkeypatch) -> None:
    from essay_writer.diagnostics import incident

    monkeypatch.setattr(incident, "MAX_LINES", 1)
    _plant("row-0")
    _plant("row-1")
    assert incident_path().is_file()
    assert rotated_path().is_file()
    wiped = essay_debug_wipe("delete the logs")
    assert wiped["ok"] is True
    assert wiped["cleared_incident"] is True
    assert incident_path().is_file() is False
    assert rotated_path().is_file() is False


def test_a_logging_failure_does_not_stop_the_student(workspace, monkeypatch) -> None:
    from essay_writer.diagnostics import log_io
    from essay_writer.word.docx_primitives import WORD_TITLE_SPARE, document_title

    def boom(*_args, **_kwargs):
        raise OSError("full")

    monkeypatch.setattr(log_io, "append_private_bytes", boom)
    assert document_title("x" * 300) == WORD_TITLE_SPARE


def test_the_bundle_names_the_failure_and_hides_the_essay(workspace, monkeypatch) -> None:
    monkeypatch.setenv("ESSAY_WRITER_BUILD", "build-p910")
    from essay_writer.diagnostics import incident

    incident._CACHE.pop("build", None)
    try:
        note(
            "read-bad-json",
            severity="warn",
            disposition="fallback",
            tool="read",
            step="json",
        )

        def handler(essay_id: str, stage: str) -> None:
            raise RuntimeError(f"{ESSAY} {EMAIL} token={SECRET} /Users/student/essay.txt")

        with pytest.raises(RuntimeError):
            with call_frame("essay_draft_render_word", {"essay_id": "MOD1004AA-1", "stage": "4"}):
                try:
                    handler("MOD1004AA-1", "4")
                except RuntimeError as exc:
                    note_exception(exc)
                    raise
        state = workspace / "Essay-writer" / "MOD1004AA" / "versions" / "1" / "state.json"
        state.parent.mkdir(parents=True)
        body = f'{{"look": "{ESSAY}"}}\n'.encode()
        state.write_bytes(body)
        pointer = state.parent / "tracking" / "stage.json"
        pointer.parent.mkdir()
        pointer.write_text("{}\n", encoding="utf-8")
        exported = support_bundle()
        assert exported["ok"] is True
        assert exported["name"] == "support.zip"
        archive = workspace / "support.zip"
        with zipfile.ZipFile(archive) as zip_file:
            names = set(zip_file.namelist())
            blob = b"\n".join(zip_file.read(name) for name in zip_file.namelist())
            manifest = json.loads(zip_file.read("manifest.json"))
            files = json.loads(zip_file.read("files.json"))
            health = json.loads(zip_file.read("health.json"))
            record = zip_file.read("incident.jsonl").decode("utf-8")
        assert {"incident.jsonl", "health.json", "files.json", "manifest.json"} <= names
        assert "debug.log" not in names
        assert manifest["soft"]["read-bad-json"] == 1
        assert health["build"] == "build-p910"
        assert "essay_system" in health["doors"]
        assert ESSAY not in blob.decode("utf-8")
        assert EMAIL not in blob.decode("utf-8")
        assert SECRET not in blob.decode("utf-8")
        assert "/Users/" not in blob.decode("utf-8")
        assert str(workspace) not in blob.decode("utf-8")
        assert body.decode() not in blob.decode("utf-8")
        assert any(row["sequence"] == "MOD1004AA-1" for row in files)
        assert files[0]["state_sha256"] == hashlib.sha256(body).hexdigest()
        assert "pointer_sha256" in files[0]
        assert '"tool": "essay_draft_render_word"' in record
        assert '"stage": "4"' in record
        assert '"code": "unhandled"' in record
        assert '"build": "build-p910"' in record
    finally:
        incident._CACHE.clear()


def test_a_debug_log_stays_out_of_the_bundle(workspace, monkeypatch) -> None:
    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    planted = f"Query {ESSAY} see /private/tmp/student-work.docx.\n"
    (workspace / "debug.log").write_text(planted, encoding="utf-8")
    (workspace / "debug.log.1").write_text(planted, encoding="utf-8")
    (workspace / "ml-events.jsonl").write_text(planted, encoding="utf-8")
    (workspace / "ml-events.jsonl.1").write_text(planted, encoding="utf-8")
    exported = support_bundle()
    assert exported["ok"] is True
    with zipfile.ZipFile(workspace / "support.zip") as archive:
        names = set(archive.namelist())
        blob = b"\n".join(archive.read(name) for name in archive.namelist())
    assert "debug.log" not in names
    assert "debug.log.1" not in names
    assert "ml-events.jsonl" not in names
    assert "ml-events.jsonl.1" not in names
    text = blob.decode("utf-8")
    assert ESSAY not in text
    assert "/private/tmp" not in text


def test_the_cli_writes_the_bundle(workspace, capsys) -> None:
    _plant("word-title-spare")
    main(["--support-bundle"])
    captured = capsys.readouterr()
    assert "support.zip" in captured.out
    assert (workspace / "support.zip").is_file()


def test_the_build_and_the_prompt_hash_are_read_once(workspace, monkeypatch) -> None:
    from essay_writer.diagnostics import incident

    incident._CACHE.clear()
    calls = {"build": 0, "prompt": 0}

    def build() -> str:
        calls["build"] += 1
        return "build-once"

    def prompt() -> str:
        calls["prompt"] += 1
        return "abc123def456"

    monkeypatch.setattr(incident, "_read_build", build)
    monkeypatch.setattr(incident, "_prompt_digest", prompt)
    try:
        _plant("cache-one")
        note("cache-two", severity="warn", disposition="fallback", tool="read", step="fetch")
        assert calls == {"build": 1, "prompt": 1}
        assert _rows()[0]["build"] == "build-once"
        assert _rows()[1]["prompt"] == "abc123def456"
    finally:
        incident._CACHE.clear()


def test_a_torn_line_does_not_swallow_the_next(workspace) -> None:
    path = incident_path()
    path.write_bytes(b'{"code":"torn-line"')
    note("fresh-line", severity="info", disposition="fallback", tool="word", step="title")
    parsed = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            parsed.append(json.loads(line)["code"])
        except json.JSONDecodeError:
            parsed.append("UNPARSABLE")
    assert parsed[-1] == "fresh-line"


def test_an_underscore_refusal_code_is_kept(workspace) -> None:
    refuse(
        "host_voice",
        "That extra field is not stored evidence. Leave it off this save.",
        next="Leave out that extra field and try saving again.",
    )
    assert _rows()[-1]["code"] == "host_voice"


def test_concurrent_notes_read_the_prompt_once(workspace, monkeypatch) -> None:
    from essay_writer.diagnostics import incident

    incident._CACHE.clear()
    calls = {"n": 0}

    def digest() -> str:
        calls["n"] += 1
        return "abc123def456"

    monkeypatch.setattr(incident, "_prompt_digest", digest)
    try:
        threads = [
            threading.Thread(
                target=note,
                args=(f"row-{index}",),
                kwargs={
                    "severity": "info",
                    "disposition": "fallback",
                    "tool": "word",
                    "step": "title",
                },
            )
            for index in range(8)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert calls["n"] == 1
    finally:
        incident._CACHE.clear()


def test_a_stuck_record_is_not_called_empty(workspace, monkeypatch) -> None:
    note("word-title-spare", severity="info", disposition="fallback", tool="word", step="title")

    def boom(self, missing_ok: bool = False) -> None:
        raise OSError("busy")

    monkeypatch.setattr(Path, "unlink", boom)
    wiped = essay_debug_wipe("delete the logs")
    assert "already empty" not in wiped["next"]
    assert incident_path().is_file()


def test_the_operator_doc_names_the_mode_and_the_dev_fallback() -> None:
    text = (ROOT / "docs" / "operator-log.md").read_text(encoding="utf-8")
    assert "mode 0600" in text
    assert "dev-only degradation" in text
    assert "incident.jsonl" in text
    assert "are not members" in text
    assert ".incident.jsonl.lock" in text
    assert "fcntl" in text
    ignored = (ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "incident.jsonl" in ignored
    assert "incident.jsonl.1" in ignored
    assert "support.zip" in ignored


def test_incident_support_zip_mode_0600_and_sequence_length_cap(tmp_path: Path) -> None:
    dest = tmp_path / "support.zip"
    incident._write_zip(dest, [("a.txt", b"hello")])
    assert dest.is_file()
    if sys.platform != "win32":
        assert stat.S_IMODE(dest.stat().st_mode) == 0o600

    long_seq = "MOD1004AA-" + ("9" * 200)
    assert incident._sequence({"essay_id": long_seq}) == ""
    assert incident._kept_sequence(long_seq) == ""
    assert incident._kept_sequence("MOD1004AA-1") == "MOD1004AA-1"


def test_incident_cache_isolation_plants_sentinel() -> None:
    incident._CACHE["build"] = "leaked-build-sentinel"
    incident._CACHE["prompt"] = "leaked-prompt-sentinel"
    assert incident._build() == "leaked-build-sentinel"
    assert incident._prompt() == "leaked-prompt-sentinel"


def test_incident_cache_does_not_leak_across_tests() -> None:
    assert "build" not in incident._CACHE
    assert "prompt" not in incident._CACHE
    assert incident._build() not in {"leaked-build-sentinel", "build-p910"}
    assert incident._prompt() not in {"leaked-prompt-sentinel", "abc123def456"}


def test_without_workspace_incident_path_stays_in_temp_dir(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    base_temp = tmp_path_factory.getbasetemp().resolve()
    repo = ROOT.resolve()

    path = incident_path().resolve()
    assert path.is_relative_to(base_temp)
    assert not path.is_relative_to(repo)
    assert Path.home().resolve().is_relative_to(base_temp)

    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    monkeypatch.undo()
    after_undo = incident_path().resolve()
    assert after_undo.is_relative_to(base_temp)
    assert not after_undo.is_relative_to(repo)
    assert Path.home().resolve().is_relative_to(base_temp)

    monkeypatch.delenv("ESSAY_WRITER_ROOT", raising=False)
    monkeypatch.setattr("essay_writer.workspace.paths.CLOUD_WORKSPACE", base_temp / "missing-cloud")
    after_delenv = incident_path().resolve()
    assert after_delenv.is_relative_to(base_temp)
    assert not after_delenv.is_relative_to(repo)

    custom = tmp_path_factory.mktemp("custom-root")
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(custom))
    assert incident_path().resolve() == (custom / FILENAME).resolve()


def test_incident_rejects_symlinks_and_enforces_repo_write_guard(
    workspace: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from essay_writer.diagnostics import log_io
    from essay_writer.workspace.durable import RepoSaveRefused, repo_root

    outside = tmp_path / "outside-target.txt"
    outside.write_text("ORIGINAL-OUTSIDE-DATA\n", encoding="utf-8")

    # append_private_bytes refuses symlink destinations and leaves the target intact.
    link_path = workspace / "incident.jsonl"
    link_path.symlink_to(outside)
    with pytest.raises(OSError):
        log_io.append_private_bytes(link_path, b'{"code":"bad"}\n')
    assert outside.read_text(encoding="utf-8") == "ORIGINAL-OUTSIDE-DATA\n"

    # read_log_pair / locked_incident_files skip symlinked live and rotated incident files.
    rot_link = workspace / "incident.jsonl.1"
    rot_link.symlink_to(outside)
    assert log_io.read_log_pair(log_io.LogTarget(live=link_path, rotated=rot_link)) == []
    assert incident.locked_incident_files() == []

    # read_bytes_nofollow refuses symlinks directly as well.
    with pytest.raises(OSError):
        log_io.read_bytes_nofollow(link_path)

    # _commit refuses symlinked incident file and refuses writing into the code checkout.
    with pytest.raises(OSError):
        incident._commit('{"code":"bad"}\n', "bad", "word", "", dedupe_file=False)
    assert outside.read_text(encoding="utf-8") == "ORIGINAL-OUTSIDE-DATA\n"

    link_path.unlink()
    rot_link.unlink()
    probe = repo_root() / "_probe_incident.jsonl"
    monkeypatch.setattr(incident, "incident_path", lambda: probe)
    with pytest.raises(RepoSaveRefused):
        incident._commit('{"code":"repo"}\n', "repo", "word", "", dedupe_file=False)
    assert not probe.exists()


def test_incident_append_sets_cloexec_and_refuses_symlink_ancestor_and_fifo(
    workspace: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import os
    import signal

    real_open = os.open
    opened_flags: list[int] = []

    def _spy_open(path: object, flags: int, *args: object, **kwargs: object) -> int:
        if Path(str(path)).name == FILENAME:
            opened_flags.append(flags)
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", _spy_open)
    _plant("cloexec-check")
    assert opened_flags, "expected os.open on incident.jsonl"
    if hasattr(os, "O_CLOEXEC"):
        assert all(flags & os.O_CLOEXEC for flags in opened_flags)
    if hasattr(os, "O_NOFOLLOW"):
        assert all(flags & os.O_NOFOLLOW for flags in opened_flags)
    monkeypatch.setattr(os, "open", real_open)

    # Symlinked ancestor directory is refused before writing to the target.
    outside_dir = tmp_path / "outside-inc-dir"
    outside_dir.mkdir()
    sym_dir = workspace / "sym-inc-dir"
    sym_dir.symlink_to(outside_dir)
    monkeypatch.setattr(incident, "incident_path", lambda: sym_dir / FILENAME)
    with pytest.raises(OSError):
        incident._commit('{"code":"sym-dir"}\n', "sym-dir", "word", "", dedupe_file=False)
    assert not (outside_dir / FILENAME).exists()

    # Mocked Windows junction ancestor is refused before writing to the target.
    junc_dir = workspace / "junc-inc-dir"
    junc_dir.mkdir()
    monkeypatch.setattr(Path, "is_junction", lambda self: self == junc_dir, raising=False)
    monkeypatch.setattr(incident, "incident_path", lambda: junc_dir / FILENAME)
    with pytest.raises(OSError):
        incident._commit('{"code":"junc-dir"}\n', "junc-dir", "word", "", dedupe_file=False)
    assert not (junc_dir / FILENAME).exists()

    # FIFO destination is refused without blocking.
    if sys.platform != "win32" and hasattr(os, "mkfifo"):
        fifo_dir = tmp_path / "fifo-inc-dir"
        fifo_dir.mkdir()
        fifo = fifo_dir / FILENAME
        os.mkfifo(fifo)
        monkeypatch.setattr(incident, "incident_path", lambda: fifo)

        def _timeout(_signum: int, _frame: object) -> None:
            raise TimeoutError("incident append blocked on FIFO")

        old_handler = signal.signal(signal.SIGALRM, _timeout)
        signal.alarm(2)
        try:
            with pytest.raises(OSError):
                incident._commit('{"code":"fifo"}\n', "fifo", "word", "", dedupe_file=False)
        finally:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, old_handler)
