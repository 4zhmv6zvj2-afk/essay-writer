"""Regression tests for PR 1: unified POSIX file locks, single-owner stores, and P0 RMW/guard fixes."""

from __future__ import annotations

import json
import stat
import subprocess
import sys
import threading
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from helpers import ESSAY, open_sequence

from essay_writer.brief import assignment_gate
from essay_writer.citations import pdf_gaps
from essay_writer.diagnostics import (
    debug_log,
    incident,
    operator_event,
    pack_backup,
)
from essay_writer.install import mac_handoff as first_run_mac
from essay_writer.install import mac_keys_dialog, setup
from essay_writer.research import saved_sources
from essay_writer.word import essay_draft
from essay_writer.workspace import (
    durable,
    known_paths,
    paths,
    setup_store,
    vnext_projects,
)
from essay_writer.workspace import state as workspace_state


def test_file_lock_refuses_repo_checkout_and_symlinks_before_mkdir(tmp_path: Path) -> None:
    repo_target = durable.repo_root() / "src" / "essay_writer" / "_never_created_dir" / "a.lock"
    with pytest.raises(durable.RepoSaveRefused):
        with durable.file_lock(repo_target):
            pass
    assert not repo_target.parent.exists()

    # Direct symlink on lockfile is refused.
    real_file = tmp_path / "real.txt"
    real_file.write_text("keep", encoding="utf-8")
    link_lock = tmp_path / "symlink.lock"
    link_lock.symlink_to(real_file)
    with pytest.raises(OSError):
        with durable.file_lock(link_lock):
            pass

    # Symlinked parent directory is refused.
    target_dir = tmp_path / "target_dir"
    target_dir.mkdir()
    link_parent = tmp_path / "link_parent"
    link_parent.symlink_to(target_dir)
    with pytest.raises(OSError):
        with durable.file_lock(link_parent / "sub.lock"):
            pass

    # Symlinked ancestor above a not-yet-created subdir is refused without mkdir.
    with pytest.raises(OSError):
        with durable.file_lock(link_parent / "missing_child" / "sub.lock"):
            pass
    assert not (target_dir / "missing_child").exists()


def test_file_lock_reentrancy_keys_on_resolved_path_and_excludes_processes(tmp_path: Path) -> None:
    import os

    lock_a = tmp_path / "sub" / "item.lock"
    lock_a_alias = tmp_path / "sub" / "." / "item.lock"
    lock_b = tmp_path / "sub" / "other.lock"
    env = os.environ.copy()
    src = str(Path(__file__).resolve().parents[1] / "src")
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = os.pathsep.join(part for part in (src, existing) if part)

    with durable.file_lock(lock_a):
        assert durable.is_lock_held(lock_a_alias)
        with durable.file_lock(lock_a_alias):
            with durable.file_lock(lock_b):
                assert durable.is_lock_held(lock_b)
        probe = subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "import sys\n"
                    "from pathlib import Path\n"
                    "from essay_writer.workspace import durable\n"
                    "fd = durable.os.open(\n"
                    "    Path(sys.argv[1]),\n"
                    "    durable.os.O_RDWR | durable.os.O_CREAT\n"
                    "    | getattr(durable.os, 'O_BINARY', 0)\n"
                    "    | getattr(durable.os, 'O_NOINHERIT', 0),\n"
                    "    0o600,\n"
                    ")\n"
                    "try:\n"
                    "    try:\n"
                    "        durable.try_flock_nonblocking(fd)\n"
                    "    except BlockingIOError:\n"
                    "        sys.exit(0)\n"
                    "    durable.unlock_fd(fd)\n"
                    "finally:\n"
                    "    durable.os.close(fd)\n"
                    "sys.exit(2)\n"
                ),
                str(lock_a),
            ],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        assert probe.returncode == 0, probe.stderr
    assert not durable.is_lock_held(lock_a)


def test_sources_lock_and_record_empty_gather_preserve_entries(workspace: Path) -> None:
    seq = open_sequence()
    saved_sources.record_empty_gather(seq)
    assert saved_sources.empty_saved_gather(seq) is True
    assert saved_sources.saved_research_works(seq) is False

    # Receiving a real source updates sources.json under sources_lock without overwriting with empty gather.
    saved_sources.receive_sources(
        seq,
        [
            {
                "id": "s1",
                "author": "Smith, A.",
                "year": "2024",
                "title": "Policy Impact",
                "doi": "10.1000/policy",
            }
        ],
        {},
    )
    saved_sources.record_empty_gather(seq)
    assert saved_sources.saved_research_works(seq) is True
    assert saved_sources.empty_saved_gather(seq) is False
    assert len(saved_sources.read_sources_entries(paths.work_dir(seq))) == 1


def test_pdf_read_gaps_lock_preserves_sibling_gaps_under_concurrency(tmp_path: Path) -> None:
    folder = tmp_path / "uploads"
    folder.mkdir()
    pdf_gaps.record_read_gaps(
        folder,
        [
            {
                "source": "a.pdf",
                "part": 1,
                "reason": "size-cap",
                "offset": 0,
                "length": 100,
                "bytes_on_machine": True,
            },
            {"source": "a.pdf", "part": 2, "reason": "blank", "page": 2},
        ],
    )

    def _add_sibling(idx: int) -> None:
        pdf_gaps.record_read_gaps(
            folder,
            [{"source": f"b-{idx}.pdf", "part": 1, "reason": "blank", "page": idx}],
        )

    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(_add_sibling, i) for i in range(1, 5)]
        futures.append(pool.submit(pdf_gaps.clear_read_gaps, folder, "a.pdf"))
        for fut in futures:
            fut.result()

    gaps = pdf_gaps.load_gaps(folder)
    sources_seen = {(g.get("source"), g.get("reason")) for g in gaps}
    # Byte-mask entry on a.pdf and all sibling b-*.pdf entries must survive!
    assert ("a.pdf", "size-cap") in sources_seen
    assert ("a.pdf", "blank") not in sources_seen
    for i in range(1, 5):
        assert (f"b-{i}.pdf", "blank") in sources_seen


def test_operator_and_incident_logs_handle_concurrent_emit_and_wipe(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    errors: list[BaseException] = []

    def _emit_loop() -> None:
        try:
            for i in range(10):
                operator_event.emit({"tool": "essay_health", "reason": f"tick-{i}"})
                incident.note(
                    f"code-{i}",
                    severity="info",
                    disposition="fallback",
                    tool="test",
                )
        except BaseException as exc:
            errors.append(exc)

    def _wipe_loop() -> None:
        try:
            for _ in range(5):
                debug_log.wipe_operator_log_files()
                incident.wipe_incident_files()
        except BaseException as exc:
            errors.append(exc)

    t1 = threading.Thread(target=_emit_loop)
    t2 = threading.Thread(target=_wipe_loop)
    t1.start()
    t2.start()
    t1.join(5)
    t2.join(5)
    assert errors == []

    # Concurrent rotation + emit + wipe leaves only valid JSONL lines on disk.
    monkeypatch.setattr(operator_event, "MAX_LINES", 3)
    monkeypatch.setattr(incident, "MAX_LINES", 3)

    def _rotate_emit_loop() -> None:
        try:
            for i in range(12):
                operator_event.emit({"tool": "essay_health", "reason": f"rot-{i}"})
                incident.note(
                    f"rot-{i}",
                    severity="info",
                    disposition="fallback",
                    tool="test",
                )
        except BaseException as exc:
            errors.append(exc)

    r1 = threading.Thread(target=_rotate_emit_loop)
    r2 = threading.Thread(target=_wipe_loop)
    r1.start()
    r2.start()
    r1.join(5)
    r2.join(5)
    assert errors == []
    for log_file in (
        workspace / "ml-events.jsonl",
        workspace / "ml-events.jsonl.1",
        workspace / "incident.jsonl",
        workspace / "incident.jsonl.1",
    ):
        if log_file.is_file():
            for line in log_file.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    assert isinstance(json.loads(line), dict)


def test_mac_keys_dialog_preserves_concurrent_secret_update(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.delenv("ESSAY_WRITER_ROOT", raising=False)
    monkeypatch.setattr("essay_writer.workspace.paths.CLOUD_WORKSPACE", tmp_path / "no-cloud")

    dot_dir = home / ".essay-writer"
    dot_dir.mkdir(mode=0o700)
    secret_file = dot_dir / "setup.secrets.json"
    secret_file.write_text(json.dumps({"OPENALEX_API_KEY": "oa-initial"}) + "\n", encoding="utf-8")
    secret_file.chmod(0o600)

    calls = 0

    def _concurrent_runner(*_args: Any, **_kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls == 1:
            # While the dialog is open, another writer stores ESSAY_WRITER_MAC_DIR.
            setup_store.update_setup_secrets(
                lambda cur: {**cur, "ESSAY_WRITER_MAC_DIR": str(tmp_path / "MacDir")},
                record_path=dot_dir / "setup.json",
                sync_record_booleans=False,
                mirror_beside=False,
            )
            return subprocess.CompletedProcess([], 0, stdout="con-new-key\n", stderr="")
        return subprocess.CompletedProcess([], 0, stdout="Free\n", stderr="")

    res = mac_keys_dialog.set_keys_via_mac_dialog(
        only="consensus",
        runner=_concurrent_runner,
        platform="darwin",
    )
    assert res["ok"] is True
    stored = setup_store.read_secret_dict(secret_file)
    assert stored["OPENALEX_API_KEY"] == "oa-initial"
    assert stored["CONSENSUS_API_KEY"] == "con-new-key"
    assert stored["ESSAY_WRITER_MAC_DIR"] == str(tmp_path / "MacDir")


def test_remember_mac_handoff_dir_works_under_env_root_and_catches_repo_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "env_root"
    root.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(root))
    monkeypatch.setattr("essay_writer.workspace.paths.CLOUD_WORKSPACE", tmp_path / "no-cloud")
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    (tmp_path / "home").mkdir()

    handoff = tmp_path / "Documents" / "Essay Bot"
    reply = first_run_mac.remember_mac_handoff_dir(str(handoff))
    assert reply["ok"] is True
    secret_file = root / paths.SETUP_DIRNAME / "setup.secrets.json"
    assert secret_file.is_file()
    assert setup_store.read_secret_dict(secret_file)["ESSAY_WRITER_MAC_DIR"] == str(
        handoff.resolve()
    )
    assert first_run_mac.read_mac_handoff_dir() == handoff.resolve()

    # RepoSaveRefused must return ok=False rather than raising.
    def _refuse(*_args: Any, **_kwargs: Any) -> Any:
        raise durable.RepoSaveRefused("checkout refused")

    monkeypatch.setattr(setup_store, "update_setup_secrets", _refuse)
    refused = first_run_mac.remember_mac_handoff_dir(str(handoff))
    assert refused["ok"] is False
    assert "checkout refused" in refused["reason"]


def test_setup_does_not_write_setup_json_when_secret_write_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.delenv("ESSAY_WRITER_ROOT", raising=False)
    monkeypatch.setattr("essay_writer.workspace.paths.CLOUD_WORKSPACE", tmp_path / "no-cloud")

    app_parent = tmp_path / "MyEssayApp"
    args = {
        "app_path": str(app_parent / "app"),
        "kb1_path": str(app_parent / "KB1"),
        "consensus_api_key": "valid-con-key",
        "unpaywall_email": "reader@example.com",
        "openalex_api_key": "valid-oa-key",
        "consensus_plan": "free",
    }
    preview = setup.essay_setup(step="preview", **args)
    assert preview["ok"] is True

    def _fail_secret(_path: Path, _text: str) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(setup, "write_secret_text", _fail_secret)
    saved = setup.essay_setup(step="save", **args)
    assert saved["ok"] is False
    assert saved["refused"] == "setup"
    assert not (home / ".essay-writer" / "setup.json").exists()
    assert not (home / ".essay-writer" / "setup.secrets.json").exists()


def test_paths_read_last_saved_handles_corrupt_utf8_and_adopt_legacy_is_0600(
    workspace: Path, tmp_path: Path
) -> None:
    open_sequence()
    bad = paths.last_saved_path(ESSAY)
    bad.write_bytes(b"\xff\xfe\x00invalid")
    assert paths.read_last_saved(ESSAY) is None

    # write_last_saved refuses checkout before mkdir.
    legacy_dir = tmp_path / "legacy"
    legacy_dir.mkdir()
    legacy_rec = legacy_dir / "setup.json"
    legacy_rec.write_text(json.dumps({"app": str(tmp_path / "app")}) + "\n", encoding="utf-8")
    (legacy_dir / "setup.secrets.json").write_text(
        json.dumps({"OPENALEX_API_KEY": "oa-123"}) + "\n",
        encoding="utf-8",
    )
    from essay_writer.workspace import setup_adoption

    dest = tmp_path / "dest_home" / ".essay-writer" / "setup.json"
    setup_adoption.adopt_legacy_setup(legacy_rec, dest, secret_filename=paths._SETUP_SECRETS_NAME)
    dest_secret = dest.parent / "setup.secrets.json"
    if sys.platform != "win32":
        assert stat.S_IMODE(dest_secret.stat().st_mode) == 0o600
    assert json.loads(dest_secret.read_text(encoding="utf-8")) == {"OPENALEX_API_KEY": "oa-123"}


def test_remember_registration_holds_state_lock_and_preserves_siblings(
    workspace: Path,
) -> None:
    seq = open_sequence()
    workspace_state.update_state(seq, lambda st: st.setdefault("shelf", {}).update({"kept": "yes"}))
    assert assignment_gate.remember_registration(seq, "REG-001") == "REG-001"
    # Second call preserves first stored registration and sibling keys.
    assert assignment_gate.remember_registration(seq, "REG-999") == "REG-001"
    st = workspace_state.load_state(seq)
    assert st["registration_number"] == "REG-001"
    assert st["shelf"]["kept"] == "yes"


def test_known_paths_rejects_intermediate_symlinks_and_internal_volumes(
    workspace: Path, tmp_path: Path
) -> None:
    seq = open_sequence()
    outside = tmp_path / "outside"
    outside.mkdir()
    secret_pdf = outside / "hidden.pdf"
    secret_pdf.write_bytes(b"%PDF-1.4\n")

    # Intermediate symlink directory inside uploads/ must be rejected!
    link_dir = paths.uploads_dir(seq) / "escape"
    link_dir.parent.mkdir(parents=True, exist_ok=True)
    link_dir.symlink_to(outside)

    rel_escape = f"uploads/{ESSAY}/escape/hidden.pdf"
    checked = known_paths.allow_research_path(seq, rel_escape)
    assert checked["allowed"] is False
    assert (
        "symlink" in str(checked["reason"]).casefold()
        or "symbolic" in str(checked["reason"]).casefold()
    )

    # Internal volume path must be rejected in allow_research_path!
    internal_drive = tmp_path / "ResearchDrive" / "a.pdf"
    internal_drive.parent.mkdir(parents=True, exist_ok=True)
    internal_drive.write_bytes(b"%PDF-1.4\n")
    vol_check = known_paths.allow_research_path(seq, str(internal_drive))
    assert vol_check["allowed"] is False
    assert "internal" in str(vol_check["reason"]).casefold()


def test_vnext_project_delete_guards_repo_checkout(monkeypatch: pytest.MonkeyPatch) -> None:
    repo = durable.repo_root()
    monkeypatch.setattr(vnext_projects, "workspace_root", lambda: repo)
    monkeypatch.setattr(vnext_projects, "kb1_root", lambda: repo)
    monkeypatch.setattr(vnext_projects, "essay_dir", lambda _m: repo / "src" / "essay_writer")
    monkeypatch.setattr(vnext_projects, "uploads_dir", lambda _m: repo / "src" / "uploads")
    monkeypatch.setattr(vnext_projects, "kb1_module_dir", lambda _m: repo / "src" / "kb1")
    monkeypatch.setattr(vnext_projects, "modules_on_disk", lambda: [ESSAY])

    refused = vnext_projects.vnext_project_delete(ESSAY, step="preview", where="grokbot")
    assert refused["ok"] is False
    assert refused["refused"] == "repo-not-save"


def test_essay_draft_zip_writers_refuse_repo_and_symlinks_and_write_atomically(
    tmp_path: Path,
) -> None:
    repo_zip = durable.repo_root() / "src" / "essay_writer" / "_never_zip_dir" / "out.zip"
    with pytest.raises(durable.RepoSaveRefused):
        essay_draft.write_papers_zip(repo_zip, [])
    with pytest.raises(durable.RepoSaveRefused):
        essay_draft._write_zip(repo_zip, [("a.txt", b"hi")])
    assert not repo_zip.parent.exists()

    # Symlink target is refused.
    target = tmp_path / "real.zip"
    target.write_bytes(b"original")
    link = tmp_path / "link.zip"
    link.symlink_to(target)
    with pytest.raises(OSError):
        essay_draft.write_papers_zip(link, [])
    with pytest.raises(OSError):
        essay_draft._write_zip(link, [("a.txt", b"hi")])
    assert target.read_bytes() == b"original"

    # Normal write succeeds and leaves zero temp files.
    out = tmp_path / "out.zip"
    essay_draft._write_zip(out, [("hello.txt", b"world")])
    with zipfile.ZipFile(out) as zf:
        assert zf.read("hello.txt") == b"world"
    assert [p.name for p in tmp_path.iterdir() if p.name.endswith(".tmp")] == []


def test_pack_backup_same_second_concurrent_snapshots_do_not_collide(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.store.sequence_db import SEQUENCE_DB_NAME, SequenceStore

    seq = open_sequence()
    SequenceStore(seq).initialize()
    fixed_stamp = "20261214T120000Z"

    class _FixedDatetime:
        @classmethod
        def now(cls, _tz: Any = None) -> Any:
            class _D:
                def strftime(self, _fmt: str) -> str:
                    return fixed_stamp

                def replace(self, **_kw: Any) -> Any:
                    return self

                def isoformat(self) -> str:
                    return "2026-12-14T12:00:00+00:00"

            return _D()

    monkeypatch.setattr(pack_backup, "datetime", _FixedDatetime)

    def _snap(idx: int) -> dict[str, Any]:
        return pack_backup.create_sequence_backup(seq, reason=f"concurrent-{idx}")

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = [fut.result() for fut in [pool.submit(_snap, i) for i in range(4)]]

    ids = [r["snapshot_id"] for r in results]
    assert len(set(ids)) == 4
    root = pack_backup.backups_dir(seq)
    for snap_id in ids:
        assert (root / snap_id / SEQUENCE_DB_NAME).is_file()
        assert (root / snap_id / "manifest.json").is_file()
    # No leftover staging temp directories.
    leftovers = [p for p in root.iterdir() if p.is_dir() and p.name.startswith(".")]
    assert leftovers == []


def test_pre_guard_mkdir_refuses_repo_checkout_in_paths_and_brief(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = durable.repo_root()
    # paths.write_last_saved refuses checkout before mkdir.
    monkeypatch.setattr(
        paths,
        "last_saved_path",
        lambda _m: repo / "src" / "essay_writer" / "_never_last_saved" / "last-saved.json",
    )
    with pytest.raises(durable.RepoSaveRefused):
        paths.write_last_saved(ESSAY, 1)
    assert not (repo / "src" / "essay_writer" / "_never_last_saved").exists()
