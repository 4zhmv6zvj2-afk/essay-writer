"""A crash before replace leaves the previous state file, and a retry converges.

The public seams are replace_bytes, save_state, and update_state. A failed
fsync or replace is injected. The expected bytes are literals, not a second
copy of the writer.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from helpers import ESSAY, open_sequence

from essay_writer.workspace.durable import replace_bytes
from essay_writer.workspace.paths import work_dir
from essay_writer.workspace.state import load_state, save_state

OLD = b'{"kept": 1}\n'
NEW = b'{"kept": 2}\n'


def test_a_failed_replace_keeps_the_previous_bytes(tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    path.write_bytes(OLD)

    def boom(src, dst):
        raise OSError("replace failed")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError, match="replace failed"):
        replace_bytes(path, NEW)
    assert path.read_bytes() == OLD
    assert list(tmp_path.glob(".state.json.*.tmp")) == []


def test_a_failed_fsync_keeps_the_previous_bytes(tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    path.write_bytes(OLD)
    real = os.fsync
    calls = {"n": 0}

    def flaky(fd):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("fsync failed")
        return real(fd)

    monkeypatch.setattr(os, "fsync", flaky)
    with pytest.raises(OSError, match="fsync failed"):
        replace_bytes(path, NEW)
    assert path.read_bytes() == OLD


def test_a_second_write_of_the_same_bytes_leaves_one_file(tmp_path):
    path = tmp_path / "state.json"
    replace_bytes(path, NEW)
    replace_bytes(path, NEW)
    assert path.read_bytes() == NEW
    names = sorted(item.name for item in tmp_path.iterdir())
    assert names == ["state.json"]


def test_killing_the_writer_before_replace_keeps_the_previous_bytes(tmp_path):
    path = tmp_path / "state.json"
    path.write_bytes(OLD)
    ready = tmp_path / "ready"
    script = """
import os, sys, time
from pathlib import Path
path = Path(sys.argv[1])
ready = Path(sys.argv[2])
real = os.replace
def pause(src, dst):
    ready.write_text("ready", encoding="utf-8")
    time.sleep(30)
    real(src, dst)
os.replace = pause
from essay_writer.workspace.durable import replace_bytes
replace_bytes(path, b'{"kept": 2}\\n')
"""
    root = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    src = str(root / "src")
    previous = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = src if not previous else src + os.pathsep + previous
    proc = subprocess.Popen(
        [sys.executable, "-c", script, str(path), str(ready)],
        cwd=root,
        env=env,
    )
    deadline = time.monotonic() + 10
    while not ready.exists():
        if proc.poll() is not None or time.monotonic() > deadline:
            proc.kill()
            raise AssertionError(f"writer exited {proc.returncode} before replace")
        time.sleep(0.05)
    proc.kill()
    proc.wait(timeout=5)
    assert path.read_bytes() == OLD


def test_a_failed_replace_keeps_the_saved_sequence_state(workspace, monkeypatch):
    seq = open_sequence(ESSAY)
    save_state(seq, load_state(seq))
    state_path = work_dir(seq) / "state.json"
    before = state_path.read_text(encoding="utf-8")
    assert "p91-sentinel" not in before

    def boom(src, dst):
        raise OSError("replace failed")

    monkeypatch.setattr(os, "replace", boom)
    state = load_state(seq)
    state["p91"] = "sentinel"
    with pytest.raises(OSError, match="replace failed"):
        save_state(seq, state)
    assert state_path.read_text(encoding="utf-8") == before
    loaded = load_state(seq)
    assert loaded.get("p91") != "sentinel"


def test_a_new_file_is_mode_644(tmp_path):
    path = tmp_path / "state.json"
    replace_bytes(path, b'{"kept": 1}\n')
    assert path.read_bytes() == b'{"kept": 1}\n'
    if sys.platform != "win32":
        assert path.stat().st_mode & 0o777 == 0o644


def test_a_replace_keeps_the_previous_mode(tmp_path):
    path = tmp_path / "state.json"
    path.write_bytes(OLD)
    path.chmod(0o640)
    replace_bytes(path, NEW)
    assert path.read_bytes() == NEW
    if sys.platform != "win32":
        assert path.stat().st_mode & 0o777 == 0o640


def test_a_refused_text_write_does_not_create_the_directory(tmp_path, monkeypatch):
    from essay_writer.workspace.durable import RepoSaveRefused, replace_text

    install = tmp_path / "install"
    (install / "src" / "essay_writer").mkdir(parents=True)
    (install / "pyproject.toml").write_text("[project]\nname = 'x'\n", encoding="utf-8")
    monkeypatch.setattr("essay_writer.workspace.durable.repo_root", lambda: install)
    target = install / "src" / "p92-probe-dir" / "note.json"
    with pytest.raises(RepoSaveRefused):
        replace_text(target, "{}\n", mkdir=True)
    assert not target.parent.exists()


def test_replace_bytes_refuses_a_checkout_path(tmp_path, monkeypatch):
    from essay_writer.workspace.durable import RepoSaveRefused

    install = tmp_path / "install"
    (install / "src" / "essay_writer").mkdir(parents=True)
    (install / "pyproject.toml").write_text("[project]\nname = 'x'\n", encoding="utf-8")
    monkeypatch.setattr("essay_writer.workspace.durable.repo_root", lambda: install)
    target = install / "src" / "essay_writer" / "probe.json"
    with pytest.raises(RepoSaveRefused):
        replace_bytes(target, b"{}\n")
    assert not target.exists()


def test_host_config_inside_the_install_is_written(tmp_path, monkeypatch):
    from essay_writer.install.first_run_host import _write_json

    install = tmp_path / "install"
    (install / "src" / "essay_writer").mkdir(parents=True)
    (install / "pyproject.toml").write_text("[project]\nname = 'x'\n", encoding="utf-8")
    monkeypatch.setattr("essay_writer.workspace.durable.repo_root", lambda: install)
    path = install / ".cursor" / "mcp.json"
    _write_json(path, {"mcpServers": {}})
    assert path.read_text(encoding="utf-8").startswith("{")
    assert "mcpServers" in path.read_text(encoding="utf-8")


def test_a_failed_mac_copy_keeps_the_previous_deliverable(tmp_path, monkeypatch):
    from essay_writer.install.mac_handoff import copy_deliverable_to_mac

    mac = tmp_path / "mac"
    mac.mkdir()
    source = tmp_path / "essay.docx"
    source.write_bytes(b"NEW-DELIVERABLE")
    previous = mac / "essay.docx"
    previous.write_bytes(b"PREVIOUS-DELIVERABLE")

    def boom(src, dst):
        raise OSError("replace failed")

    monkeypatch.setattr(os, "replace", boom)
    reply = copy_deliverable_to_mac(source, mac_dir=mac)
    assert reply["ok"] is False
    assert previous.read_bytes() == b"PREVIOUS-DELIVERABLE"
    assert list(mac.glob(".essay.docx.*.tmp")) == []


def test_update_state_holds_state_lock_and_preserves_sibling_keys(workspace, monkeypatch):
    from contextlib import contextmanager

    from essay_writer.workspace import state as workspace_state

    seq = open_sequence(ESSAY)
    initial = load_state(seq)
    initial["approved_look"] = "keep-me"
    save_state(seq, initial)

    events: list[str] = []
    real_lock = workspace_state.state_lock
    real_load = workspace_state.load_state
    real_save = workspace_state.save_state

    @contextmanager
    def tracked_lock(essay_id: str):
        events.append(f"lock:enter:{essay_id}")
        with real_lock(essay_id):
            yield
        events.append(f"lock:exit:{essay_id}")

    def tracked_load(essay_id: str, *, path=None):
        events.append(f"load:{essay_id}")
        return real_load(essay_id, path=path)

    def tracked_save(essay_id: str, record):
        events.append(f"save:{essay_id}")
        return real_save(essay_id, record)

    monkeypatch.setattr(workspace_state, "state_lock", tracked_lock)
    monkeypatch.setattr(workspace_state, "load_state", tracked_load)
    monkeypatch.setattr(workspace_state, "save_state", tracked_save)

    def _mutate(record: dict) -> None:
        events.append("mutate")
        record["shelf"]["copy-1"] = {"title": "Saved"}

    updated = workspace_state.update_state(seq, _mutate)
    assert updated["shelf"]["copy-1"]["title"] == "Saved"
    assert updated["approved_look"] == "keep-me"
    assert events == [
        f"lock:enter:{seq}",
        f"load:{seq}",
        "mutate",
        f"save:{seq}",
        f"lock:enter:{seq}",
        f"lock:exit:{seq}",
        f"lock:exit:{seq}",
    ]

    # Returning False from mutator skips writing state.json.
    events.clear()
    workspace_state.update_state(seq, lambda _record: False)
    assert events == [
        f"lock:enter:{seq}",
        f"load:{seq}",
        f"lock:exit:{seq}",
    ]
    persisted = real_load(seq)
    assert persisted["approved_look"] == "keep-me"
    assert persisted["shelf"]["copy-1"]["title"] == "Saved"


def test_file_lock_walks_full_ancestor_chain_for_symlinks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.workspace.durable import file_lock

    real_root = tmp_path / "real_root"
    existing_sub = real_root / "existing_sub"
    existing_sub.mkdir(parents=True)
    sym_root = tmp_path / "sym_root"
    sym_root.symlink_to(real_root, target_is_directory=True)

    with pytest.raises(OSError, match="symlink"):
        with file_lock(sym_root / "existing_sub" / ".backups.lock"):
            pass

    (tmp_path / "tmp").symlink_to(real_root, target_is_directory=True)
    monkeypatch.chdir(tmp_path)
    with pytest.raises(OSError, match="symlink"):
        with file_lock(Path("tmp/existing_sub/.lock")):
            pass


def test_sequence_db_hot_journal_recovery_sidecar_cleanup_and_validation(
    workspace: Path,
) -> None:
    import sqlite3

    from essay_writer.store.sequence_db import SEQUENCE_DB_NAME, SequenceStore

    seq = open_sequence(ESSAY)
    store = SequenceStore(seq)
    store.initialize()
    store.set_meta("marker", "committed_v1")

    # Capture a real hot rollback journal mid-transaction with spilled dirty pages
    journal_path = store.db_path.with_name(f"{SEQUENCE_DB_NAME}-journal")
    raw_conn = sqlite3.connect(str(store.db_path), isolation_level=None)
    try:
        raw_conn.execute("PRAGMA journal_mode = DELETE")
        raw_conn.execute("PRAGMA cache_size = 1")
        raw_conn.execute("BEGIN IMMEDIATE")
        raw_conn.execute(
            "INSERT OR REPLACE INTO meta (key, value) VALUES ('marker', 'v2_uncommitted')"
        )
        for i in range(40):
            raw_conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                (f"pad_{i}", "x" * 2048),
            )
        saved_journal = journal_path.read_bytes()
        saved_dirty_db = store.db_path.read_bytes()
        raw_conn.execute("ROLLBACK")
    finally:
        raw_conn.close()

    # Restore the crashed dirty DB + hot journal pair on disk; reads recover committed_v1 cleanly
    store.db_path.write_bytes(saved_dirty_db)
    journal_path.write_bytes(saved_journal)
    ro_store = SequenceStore.open_readonly(seq)
    assert ro_store.get_meta("marker") == "committed_v1"
    # Read-only store must not mutate disk
    assert journal_path.exists()

    # Writable read recovers hot journal cleanly and leaves zero sidecars
    assert store.get_meta("marker") == "committed_v1"
    assert not journal_path.exists()

    # restore_db_bytes unlinks stale sidecars and refuses WAL blobs / corrupt pages
    store.set_meta("marker", "v3_clean")
    clean_bytes = store.read_db_bytes()
    assert clean_bytes is not None
    journal_path.write_bytes(saved_journal)
    store.restore_db_bytes(clean_bytes)
    sidecars = [
        p.name for p in store.db_path.parent.iterdir() if p.name.startswith(f"{SEQUENCE_DB_NAME}-")
    ]
    assert sidecars == []
    assert store.get_meta("marker") == "v3_clean"

    wal_blob = bytearray(clean_bytes)
    wal_blob[18] = 2
    wal_blob[19] = 2
    with pytest.raises(ValueError, match="WAL"):
        store.restore_db_bytes(bytes(wal_blob))

    corrupt_tail = bytearray(clean_bytes)
    corrupt_tail[-4096:] = b"\xff" * 4096
    with pytest.raises((ValueError, sqlite3.DatabaseError)):
        store.restore_db_bytes(bytes(corrupt_tail))

    # Truncated DB past 100-byte header returns None from read_db_bytes
    store.db_path.write_bytes(clean_bytes[:512])
    assert store.read_db_bytes() is None


def test_open_readonly_recovered_connection_retries_vanishing_sidecar(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sqlite3

    from essay_writer.store import sequence_db as seq_db_mod
    from essay_writer.store import sequence_db_recovery as recovery
    from essay_writer.store.sequence_db import SEQUENCE_DB_NAME, SequenceStore

    seq = open_sequence(ESSAY)
    store = SequenceStore(seq)
    store.initialize()
    store.set_meta("marker", "committed_v1")

    journal_path = store.db_path.with_name(f"{SEQUENCE_DB_NAME}-journal")
    journal_path.write_bytes(b"transient-journal")

    real_read_bytes = Path.read_bytes
    real_has_sidecars = recovery.has_sqlite_sidecars
    sidecar_reads = 0
    sidecar_checks = 0

    def counting_has_sidecars(db_path: Path) -> bool:
        nonlocal sidecar_checks
        if db_path == store.db_path:
            sidecar_checks += 1
        return real_has_sidecars(db_path)

    def vanishing_read_bytes(self: Path) -> bytes:
        nonlocal sidecar_reads
        if self == journal_path and sidecar_reads == 0:
            sidecar_reads += 1
            self.unlink(missing_ok=True)
            raise FileNotFoundError(self)
        return real_read_bytes(self)

    monkeypatch.setattr(recovery, "has_sqlite_sidecars", counting_has_sidecars)
    monkeypatch.setattr(Path, "read_bytes", vanishing_read_bytes)

    with recovery.open_readonly_recovered_connection(
        store.db_path,
        sqlite_mod=sqlite3,
        configure_readonly=seq_db_mod._configure_readonly_pragmas,
        configure_write=seq_db_mod._configure_write_pragmas,
    ) as conn:
        row = conn.execute("SELECT value FROM meta WHERE key = 'marker'").fetchone()

    assert row == ("committed_v1",)
    assert sidecar_reads == 1
    assert sidecar_checks == 2

    # Vanishing sidecar causing a transient DatabaseError during recovery also retries cleanly.
    journal_path.write_bytes(b"transient-journal-2")
    real_recover = recovery.recover_hot_journal
    recover_attempts = 0

    def transient_recover(db_path: Path, **kwargs) -> None:
        nonlocal recover_attempts
        if recover_attempts == 0:
            recover_attempts += 1
            journal_path.unlink(missing_ok=True)
            raise sqlite3.DatabaseError("database disk image is malformed")
        real_recover(db_path, **kwargs)

    monkeypatch.setattr(Path, "read_bytes", real_read_bytes)
    monkeypatch.setattr(recovery, "recover_hot_journal", transient_recover)
    sidecar_checks = 0

    with recovery.open_readonly_recovered_connection(
        store.db_path,
        sqlite_mod=sqlite3,
        configure_readonly=seq_db_mod._configure_readonly_pragmas,
        configure_write=seq_db_mod._configure_write_pragmas,
    ) as conn:
        row = conn.execute("SELECT value FROM meta WHERE key = 'marker'").fetchone()

    assert row == ("committed_v1",)
    assert recover_attempts == 1
    assert sidecar_checks == 2

    # Retries remain bounded at _READONLY_SIDECAR_RACE_ATTEMPTS.
    journal_path.write_bytes(b"always-vanishing")
    monkeypatch.setattr(recovery, "recover_hot_journal", real_recover)
    always_vanish_reads = 0

    def always_vanish(self: Path) -> bytes:
        nonlocal always_vanish_reads
        if self == journal_path:
            always_vanish_reads += 1
            raise FileNotFoundError(self)
        return real_read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", always_vanish)
    with pytest.raises(FileNotFoundError):
        with recovery.open_readonly_recovered_connection(
            store.db_path,
            sqlite_mod=sqlite3,
            configure_readonly=seq_db_mod._configure_readonly_pragmas,
            configure_write=seq_db_mod._configure_write_pragmas,
        ):
            pass
    assert always_vanish_reads == recovery._READONLY_SIDECAR_RACE_ATTEMPTS


def test_open_readonly_recovered_connection_sidecar_and_error_guards(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sqlite3

    from essay_writer.store import sequence_db as seq_db_mod
    from essay_writer.store import sequence_db_recovery as recovery
    from essay_writer.store.sequence_db import SEQUENCE_DB_NAME, SequenceStore

    seq = open_sequence(ESSAY)
    store = SequenceStore(seq)
    store.initialize()
    store.set_meta("marker", "committed_v1")
    journal_path = store.db_path.with_name(f"{SEQUENCE_DB_NAME}-journal")
    missing_db = store.db_path.parent / "missing.db"
    corrupt_db = store.db_path.parent / "corrupt.db"
    watched_dbs = {store.db_path, missing_db, corrupt_db}

    real_has_sidecars = recovery.has_sqlite_sidecars
    sidecar_checks = 0

    def counting_has_sidecars(db_path: Path) -> bool:
        nonlocal sidecar_checks
        if db_path in watched_dbs:
            sidecar_checks += 1
        return real_has_sidecars(db_path)

    monkeypatch.setattr(recovery, "has_sqlite_sidecars", counting_has_sidecars)

    # 1. Symlink sidecar is refused immediately without retrying.
    target = store.db_path.parent / "target.bin"
    target.write_bytes(b"secret")
    journal_path.symlink_to(target)
    sidecar_checks = 0
    with pytest.raises(OSError, match="symlink"):
        with recovery.open_readonly_recovered_connection(
            store.db_path,
            sqlite_mod=sqlite3,
            configure_readonly=seq_db_mod._configure_readonly_pragmas,
            configure_write=seq_db_mod._configure_write_pragmas,
        ):
            pass
    assert sidecar_checks == 1
    journal_path.unlink()

    # 2. refuse_symlink_sidecars ignores a sidecar that disappears between exists() and lstat().
    journal_path.write_bytes(b"short-lived")
    real_lstat = Path.lstat
    lstat_vanished = False

    def vanishing_lstat(self: Path):
        nonlocal lstat_vanished
        if self == journal_path and not lstat_vanished:
            lstat_vanished = True
            raise FileNotFoundError(self)
        return real_lstat(self)

    monkeypatch.setattr(Path, "lstat", vanishing_lstat)
    recovery.refuse_symlink_sidecars(store.db_path)
    assert lstat_vanished is True
    monkeypatch.setattr(Path, "lstat", real_lstat)
    journal_path.unlink()

    # 3. Missing db_path itself still raises FileNotFoundError immediately (no retry masking).
    missing_journal = missing_db.with_name(f"{missing_db.name}-journal")
    missing_journal.write_bytes(b"orphan-journal")
    real_read_bytes = Path.read_bytes
    missing_db_reads = 0

    def counting_missing_read(self: Path) -> bytes:
        nonlocal missing_db_reads
        if self == missing_db:
            missing_db_reads += 1
        return real_read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", counting_missing_read)
    sidecar_checks = 0
    with pytest.raises(FileNotFoundError):
        with recovery.open_readonly_recovered_connection(
            missing_db,
            sqlite_mod=sqlite3,
            configure_readonly=seq_db_mod._configure_readonly_pragmas,
            configure_write=seq_db_mod._configure_write_pragmas,
        ):
            pass
    assert missing_db_reads == 1
    assert sidecar_checks == 1
    monkeypatch.setattr(Path, "read_bytes", real_read_bytes)
    missing_journal.unlink()

    # 4. Corrupt DB without a vanishing sidecar still raises sqlite3.DatabaseError immediately.
    corrupt_db.write_bytes(b"not a sqlite database" * 32)
    sidecar_checks = 0
    with pytest.raises(sqlite3.DatabaseError):
        with recovery.open_readonly_recovered_connection(
            corrupt_db,
            sqlite_mod=sqlite3,
            configure_readonly=seq_db_mod._configure_readonly_pragmas,
            configure_write=seq_db_mod._configure_write_pragmas,
        ):
            pass
    assert sidecar_checks == 1

    # Corrupt sidecar that stays present on disk also fails immediately without retrying.
    corrupt_journal = corrupt_db.with_name(f"{corrupt_db.name}-journal")
    corrupt_journal.write_bytes(b"static-corrupt-journal")
    sidecar_checks = 0
    with pytest.raises(sqlite3.DatabaseError):
        with recovery.open_readonly_recovered_connection(
            corrupt_db,
            sqlite_mod=sqlite3,
            configure_readonly=seq_db_mod._configure_readonly_pragmas,
            configure_write=seq_db_mod._configure_write_pragmas,
        ):
            pass
    assert sidecar_checks == 1
    corrupt_journal.unlink()

    # 5. Caller-body exceptions are never caught or retried (both direct and temp-copy paths).
    for use_journal in (False, True):
        if use_journal:
            journal_path.write_bytes(b"")
        for exc_cls in (FileNotFoundError, sqlite3.DatabaseError, RuntimeError):
            sidecar_checks = 0
            body_runs = 0
            with pytest.raises(exc_cls, match="caller boom"):
                with recovery.open_readonly_recovered_connection(
                    store.db_path,
                    sqlite_mod=sqlite3,
                    configure_readonly=seq_db_mod._configure_readonly_pragmas,
                    configure_write=seq_db_mod._configure_write_pragmas,
                ):
                    body_runs += 1
                    raise exc_cls("caller boom")
            assert body_runs == 1
            assert sidecar_checks == 1
        journal_path.unlink(missing_ok=True)


def test_sidecar_checks_tolerate_file_not_found_from_is_link(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sqlite3
    import tempfile

    from essay_writer.store import sequence_db as seq_db_mod
    from essay_writer.store import sequence_db_recovery as recovery
    from essay_writer.store.sequence_db import SEQUENCE_DB_NAME, SequenceStore

    seq = open_sequence(ESSAY)
    store = SequenceStore(seq)
    store.initialize()
    store.set_meta("marker", "committed_v1")
    journal_path = store.db_path.with_name(f"{SEQUENCE_DB_NAME}-journal")
    real_is_link = recovery.is_link

    def vanishing_is_link(path: Path) -> bool:
        if Path(path) == journal_path:
            raise FileNotFoundError(path)
        return real_is_link(path)

    # 1. has_sqlite_sidecars treats FileNotFoundError from is_link as absent.
    monkeypatch.setattr(recovery, "is_link", vanishing_is_link)
    assert recovery.has_sqlite_sidecars(store.db_path) is False

    # 2. _copy_db_and_sidecars_to_temp treats FileNotFoundError from is_link as absent (not raw FileNotFoundError).
    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_db = recovery._copy_db_and_sidecars_to_temp(store.db_path, Path(tmp_dir))
        assert tmp_db.is_file()
        assert not (Path(tmp_dir) / journal_path.name).exists()

    # 3. open_readonly_recovered_connection tolerates FileNotFoundError from is_link in present_sidecars.
    real_has_sidecars = recovery.has_sqlite_sidecars
    journal_path.unlink(missing_ok=True)
    present_calls = 0

    def vanishing_on_present_check(path: Path) -> bool:
        nonlocal present_calls
        if Path(path) == journal_path:
            present_calls += 1
            if present_calls == 1:
                raise FileNotFoundError(path)
        return real_is_link(path)

    monkeypatch.setattr(recovery, "has_sqlite_sidecars", lambda p: present_calls == 0)
    monkeypatch.setattr(recovery, "is_link", vanishing_on_present_check)
    with recovery.open_readonly_recovered_connection(
        store.db_path,
        sqlite_mod=sqlite3,
        configure_readonly=seq_db_mod._configure_readonly_pragmas,
        configure_write=seq_db_mod._configure_write_pragmas,
    ) as conn:
        assert conn.execute("SELECT value FROM meta WHERE key = 'marker'").fetchone() == (
            "committed_v1",
        )
    assert present_calls >= 1
    monkeypatch.setattr(recovery, "has_sqlite_sidecars", real_has_sidecars)

    # 4. _copy_db_and_sidecars_to_temp raises _SidecarVanishedError if a present sidecar raises FileNotFoundError from is_link in the copy loop.
    journal_path.write_bytes(b"present-then-gone")
    copy_calls = 0

    def vanishing_during_copy(path: Path) -> bool:
        nonlocal copy_calls
        if Path(path) == journal_path:
            copy_calls += 1
            if copy_calls == 2:
                raise FileNotFoundError(path)
        return real_is_link(path)

    monkeypatch.setattr(recovery, "is_link", vanishing_during_copy)
    with tempfile.TemporaryDirectory() as tmp_dir:
        with pytest.raises(recovery._SidecarVanishedError):
            recovery._copy_db_and_sidecars_to_temp(store.db_path, Path(tmp_dir))
    assert copy_calls == 2
    journal_path.unlink(missing_ok=True)

    # 5. Non-FileNotFoundError OSError (PermissionError) from is_link still propagates.
    def denied_is_link(path: Path) -> bool:
        if Path(path) == journal_path:
            raise PermissionError("permission denied")
        return real_is_link(path)

    monkeypatch.setattr(recovery, "is_link", denied_is_link)
    with pytest.raises(PermissionError, match="permission denied"):
        recovery.has_sqlite_sidecars(store.db_path)
    with pytest.raises(PermissionError, match="permission denied"):
        recovery.refuse_symlink_sidecars(store.db_path)
    with tempfile.TemporaryDirectory() as tmp_dir:
        with pytest.raises(PermissionError, match="permission denied"):
            recovery._copy_db_and_sidecars_to_temp(store.db_path, Path(tmp_dir))
    with pytest.raises(PermissionError, match="permission denied"):
        with recovery.open_readonly_recovered_connection(
            store.db_path,
            sqlite_mod=sqlite3,
            configure_readonly=seq_db_mod._configure_readonly_pragmas,
            configure_write=seq_db_mod._configure_write_pragmas,
        ):
            pass


def test_save_claim_graph_clears_compiled_markers_and_preserves_siblings(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.domain.ir import (
        AssignmentContract,
        ClaimGraph,
        ClaimNode,
        CoverSpec,
        EvidenceSpanRef,
        ManuscriptIR,
        RubricRow,
        SectionIR,
        SentenceUnit,
        StylometricProfile,
        WordBand,
    )
    from essay_writer.store.sequence_db import SequenceStore

    seq = open_sequence(ESSAY)
    store = SequenceStore(seq)
    store.initialize()
    c_sha = store.save_contract(
        AssignmentContract(
            brief_sha256="a" * 64,
            rubric_sha256=None,
            genre="essay",
            question="Discuss transit.",
            word_band=WordBand(min_words=1000, max_words=2000, target_words=1500),
            cover_spec=CoverSpec(required_fields=("title",)),
            required_headings=("Introduction",),
            rubric_criteria=(
                RubricRow(criterion="Arg", weight_percent=100.0, top_band_description="Ok"),
            ),
            gather_floor=1,
        )
    )
    graph = ClaimGraph(
        thesis_or_purpose="Transit matters.",
        nodes=(
            ClaimNode(
                claim_id="C1",
                section_id="sec-1",
                claim_text="Transit matters.",
                rhetorical_move="argument",
                evidence_refs=(EvidenceSpanRef(source_id="S1", page="1", quote_or_fact="Fact."),),
            ),
        ),
    )
    store.save_claim_graph(graph)
    store.approve_plan()
    store.save_profile(
        StylometricProfile(
            mode="student_samples",
            sample_hashes=("a" * 64,),
            sentence_len_mean=18.5,
            sentence_len_std=4.2,
            clause_depth_mean=1.4,
            nominalization_rate=0.12,
            discourse_marker_rate=0.05,
            passive_voice_ratio=0.15,
            integral_citation_ratio=0.4,
            long_word_rate=0.22,
        )
    )
    store.set_writing_sheet_status("skipped")
    store.save_tutor_comments([{"comment_text": "Tighten intro."}])
    ms = store.save_manuscript(
        ManuscriptIR(
            sequence_id=seq,
            revision=1,
            contract_sha256=c_sha,
            evidence_sha256="b" * 64,
            title="Transit",
            sections=(
                SectionIR(
                    section_id="sec-1",
                    heading="Introduction",
                    heading_locked_by_outline=True,
                    paragraphs=(
                        (SentenceUnit(sentence_id="s1", text="Text.", origin="assistant"),),
                    ),
                ),
            ),
        )
    )
    store.approve_draft_for_compile(ms.ir_sha256)
    store.record_compiled(ms.ir_sha256, deliverables={"docx_path": "output/essay.docx"})
    assert store.is_compiled_for(ms.ir_sha256) is True
    assert store.load_compiled_deliverables(ms.ir_sha256)

    # Updating ClaimGraph invalidates approvals AND compiled markers while preserving sibling records
    store.save_claim_graph(
        ClaimGraph(
            thesis_or_purpose="Updated transit thesis.",
            nodes=graph.nodes,
        )
    )
    assert store.is_plan_approved() is False
    assert store.is_draft_approved_for_compile(ms.ir_sha256) is False
    assert store.is_compiled_for(ms.ir_sha256) is False
    assert store.load_compiled_deliverables(ms.ir_sha256) == {}
    # Sibling active records survive intact
    prof = store.load_profile()
    assert prof is not None and prof.sentence_len_mean == 18.5
    assert store.get_writing_sheet_status() == "skipped"
    assert len(store.load_tutor_comments()) == 1

    # reset_for_roll_forward keeps store.essay_id unchanged when commit fails (on a cloned child DB)
    child_db = store.db_path.parent.parent / ".2.partial" / store.db_path.name
    child_db.parent.mkdir(parents=True, exist_ok=True)
    child_db.write_bytes(store.db_path.read_bytes())
    child_store = SequenceStore(seq, db_path=child_db)

    def boom(*_args, **_kwargs):
        raise RuntimeError("tx abort")

    monkeypatch.setattr(child_store, "_insert_provenance", boom)
    with pytest.raises(RuntimeError, match="tx abort"):
        child_store.reset_for_roll_forward("MOD1004AA-2", target_stage=2, parent_id=seq)
    assert child_store.essay_id == seq


def test_read_snapshot_reentrant_guards_and_missing_db(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sqlite3

    from essay_writer.engine.fsm import compute_phase, resume_status
    from essay_writer.engine.sequence_eval import evaluate_sequence
    from essay_writer.store.sequence_db import SequenceStore

    db_path = tmp_path / "seq" / "sequence.db"
    store = SequenceStore("MOD1005AA-1", db_path=db_path)

    # Missing DB file yields None cleanly and observes newly created DB after exit.
    with store.read_snapshot():
        assert store.get_meta("marker") is None
        with store.read_snapshot():
            assert store.get_meta("marker") is None
        assert store._snapshot_active is True
        writer = SequenceStore("MOD1005AA-1", db_path=db_path)
        writer.set_meta("marker", "created_during_snapshot")
        assert store.get_meta("marker") is None
    assert store._snapshot_active is False
    assert store._pinned_read_conn is None
    assert store.get_meta("marker") == "created_during_snapshot"

    # Re-entrant snapshot reuses one connection and blocks writes on read-write store.
    connect_calls = 0
    real_connect = sqlite3.connect

    def counting_connect(*args, **kwargs):
        nonlocal connect_calls
        connect_calls += 1
        return real_connect(*args, **kwargs)

    monkeypatch.setattr("essay_writer.store.sequence_db.sqlite3.connect", counting_connect)

    store.set_meta("k2", "v2")
    connect_calls = 0
    with store.read_snapshot():
        assert store.get_meta("marker") == "created_during_snapshot"
        with store.read_snapshot():
            assert store.get_meta("k2") == "v2"
            with pytest.raises(RuntimeError, match="read_snapshot"):
                with store.open_connection():
                    pass
            with pytest.raises(RuntimeError, match="read_snapshot"):
                with store._write_tx():
                    pass
        assert store._snapshot_active is True
        assert store.get_meta("k2") == "v2"
    assert connect_calls == 1
    assert store._snapshot_active is False
    assert store._pinned_read_conn is None

    # Exception inside snapshot releases state cleanly.
    with pytest.raises(ValueError, match="boom"):
        with store.read_snapshot():
            assert store._snapshot_active is True
            raise ValueError("boom")
    assert store._snapshot_active is False
    assert store._pinned_read_conn is None
    # Writes succeed again after snapshot exits.
    store.set_meta("k3", "v3")
    assert store.get_meta("k3") == "v3"

    # readonly_snapshot enforces read_only=True on read-write store and works on read-only store.
    assert not hasattr(SequenceStore, "_readonly_snapshot")
    with pytest.raises(ValueError, match="read-only"):
        with store.readonly_snapshot():
            pass

    ro_store = SequenceStore.open_readonly("MOD1005AA-1", db_path=db_path)
    connect_calls = 0
    with ro_store.readonly_snapshot():
        assert ro_store.get_meta("marker") == "created_during_snapshot"
        assert ro_store.get_meta("k3") == "v3"
        with ro_store.open_connection() as conn:
            row = conn.execute("SELECT value FROM meta WHERE key = 'k2'").fetchone()
            assert row == ("v2",)
    assert connect_calls == 2

    # Pure-read entry points use at most one SQLite read connection per call.
    for fn, expected in (
        (evaluate_sequence, 1),
        (compute_phase, 1),
        (resume_status, 1),
    ):
        connect_calls = 0
        fn(store)
        assert connect_calls == expected, (
            f"{fn.__name__} opened {connect_calls} connections (expected {expected})"
        )


def test_read_snapshot_released_before_disk_and_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sqlite3

    from essay_writer.domain.ir import (
        AssignmentContract,
        ClaimGraph,
        ClaimNode,
        CoverSpec,
        EvidenceCatalog,
        EvidenceSpanRef,
        ManuscriptIR,
        ReviewVerdict,
        RubricRow,
        SectionIR,
        SentenceUnit,
        StylometricProfile,
        WordBand,
    )
    from essay_writer.engine import compiler, fsm, reviewer, sequence_eval
    from essay_writer.engine.evidence_verify import LoadedEvidenceTexts
    from essay_writer.engine.evidence_verify import evidence_files_fingerprint as real_fp
    from essay_writer.engine.evidence_verify import load_verified_source_texts as real_load_texts
    from essay_writer.engine.gates import run_unified_gates as real_gates
    from essay_writer.store.sequence_db import SequenceStore

    db_path = tmp_path / "seq" / "sequence.db"
    seq = "MOD1006AA-1"
    store = SequenceStore(seq, db_path=db_path)
    store.initialize()
    c_sha = store.save_contract(
        AssignmentContract(
            brief_sha256="a" * 64,
            rubric_sha256=None,
            genre="essay",
            question="Discuss transit.",
            word_band=WordBand(min_words=1000, max_words=2000, target_words=1500),
            cover_spec=CoverSpec(required_fields=("title",)),
            required_headings=("Introduction",),
            rubric_criteria=(
                RubricRow(criterion="Arg", weight_percent=100.0, top_band_description="Ok"),
            ),
            gather_floor=1,
        )
    )
    evidence = EvidenceCatalog(records=())
    store.save_evidence(evidence)
    store.save_claim_graph(
        ClaimGraph(
            thesis_or_purpose="Transit matters.",
            nodes=(
                ClaimNode(
                    claim_id="C1",
                    section_id="sec-1",
                    claim_text="Transit matters.",
                    rhetorical_move="argument",
                    evidence_refs=(
                        EvidenceSpanRef(source_id="S1", page="1", quote_or_fact="Fact."),
                    ),
                ),
            ),
        )
    )
    store.approve_plan()
    store.save_profile(
        StylometricProfile(
            mode="student_samples",
            sample_hashes=("a" * 64,),
            sentence_len_mean=18.5,
            sentence_len_std=4.2,
            clause_depth_mean=1.4,
            nominalization_rate=0.12,
            discourse_marker_rate=0.05,
            passive_voice_ratio=0.15,
            integral_citation_ratio=0.4,
            long_word_rate=0.22,
        )
    )
    store.set_writing_sheet_status("skipped")
    saved_ms = store.save_manuscript(
        ManuscriptIR(
            sequence_id=seq,
            revision=1,
            contract_sha256=c_sha,
            evidence_sha256=evidence.catalog_sha256,
            title="Transit",
            sections=(
                SectionIR(
                    section_id="sec-1",
                    heading="Introduction",
                    heading_locked_by_outline=True,
                    paragraphs=(
                        (SentenceUnit(sentence_id="s1", text="Text.", origin="assistant"),),
                    ),
                ),
            ),
        )
    )
    store.save_review_verdict(
        ReviewVerdict(
            ir_sha256=saved_ms.ir_sha256,
            passed=True,
            rubric_rows=(),
            craft_findings=(),
            revision_tickets=(),
        )
    )

    watched_stores: list[SequenceStore] = [store]
    real_open_readonly = SequenceStore.open_readonly

    @classmethod  # type: ignore[misc]
    def tracking_open_readonly(cls, *args, **kwargs):
        ro = real_open_readonly.__func__(cls, *args, **kwargs)
        watched_stores.append(ro)
        return ro

    monkeypatch.setattr(SequenceStore, "open_readonly", tracking_open_readonly)

    events: list[str] = []

    def assert_no_active_snapshot(stage: str) -> None:
        events.append(stage)
        for s in watched_stores:
            assert s._snapshot_active is False, f"_snapshot_active was True during {stage}"

    def wrapped_fp(*args, **kwargs):
        assert_no_active_snapshot("evidence_files_fingerprint")
        return real_fp(*args, **kwargs)

    def wrapped_load_texts(*args, **kwargs) -> LoadedEvidenceTexts:
        assert_no_active_snapshot("load_verified_source_texts")
        return real_load_texts(*args, **kwargs)

    def wrapped_gates(*args, **kwargs):
        assert_no_active_snapshot("run_unified_gates")
        return real_gates(*args, **kwargs)

    monkeypatch.setattr(sequence_eval, "evidence_files_fingerprint", wrapped_fp)
    monkeypatch.setattr(sequence_eval, "load_verified_source_texts", wrapped_load_texts)
    monkeypatch.setattr(sequence_eval, "run_unified_gates", wrapped_gates)

    connect_calls = 0
    real_connect = sqlite3.connect

    def counting_connect(*args, **kwargs):
        nonlocal connect_calls
        connect_calls += 1
        return real_connect(*args, **kwargs)

    monkeypatch.setattr("essay_writer.store.sequence_db.sqlite3.connect", counting_connect)

    def _run_verify_ready() -> None:
        try:
            compiler.verify_ready_for_compile(store, require_student_approval=False)
        except compiler.CompileError as exc:
            assert exc.code == "gate-blockers"

    cases = (
        ("evaluate_sequence", lambda: sequence_eval.evaluate_sequence(store), 1),
        ("compute_phase", lambda: fsm.compute_phase(store), 1),
        ("resume_status", lambda: fsm.resume_status(store), 1),
        (
            "inspect_for_review",
            lambda: reviewer.inspect_for_review(seq, db_path=db_path),
            1,
        ),
        ("verify_ready_for_compile", _run_verify_ready, 1),
    )
    for name, call, max_connects in cases:
        events.clear()
        connect_calls = 0
        call()
        assert "load_verified_source_texts" in events, (
            f"{name} did not run load_verified_source_texts"
        )
        assert "run_unified_gates" in events, f"{name} did not run run_unified_gates"
        assert connect_calls <= max_connects, (
            f"{name} opened {connect_calls} connections (expected <= {max_connects})"
        )
        for s in watched_stores:
            assert s._snapshot_active is False


def _sample_manuscript_for_store(sequence_id: str, revision: int):
    from essay_writer.domain.ir import ManuscriptIR, SectionIR, SentenceUnit

    return ManuscriptIR(
        sequence_id=sequence_id,
        revision=revision,
        contract_sha256="a" * 64,
        evidence_sha256="b" * 64,
        title="Transit",
        sections=(
            SectionIR(
                section_id="sec-1",
                heading="Introduction",
                heading_locked_by_outline=True,
                paragraphs=(
                    (SentenceUnit(sentence_id="s1", text=f"Text {revision}.", origin="assistant"),),
                ),
            ),
        ),
    )


@pytest.mark.parametrize("suffix", ["-journal", "-wal", "-shm"])
def test_write_tx_and_open_connection_refuse_symlink_sidecar(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, suffix: str
) -> None:
    from essay_writer.store.sequence_db import SequenceStore

    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(ws))
    db_path = ws / "MOD1001" / "versions" / "1" / "sequence.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    store = SequenceStore("MOD1001-1", db_path=db_path)
    store.initialize()

    decoy = tmp_path / f"outside{suffix}"
    decoy.write_bytes(b"decoy")
    sidecar = db_path.with_name(f"{db_path.name}{suffix}")
    sidecar.symlink_to(decoy)

    with pytest.raises(OSError, match="symlink"):
        with store._write_tx():
            pass
    with pytest.raises(OSError, match="symlink"):
        with store.open_connection():
            pass


def test_is_recorded_compiled_deliverable_rejects_sidecar_oversized_and_stale_ir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import hashlib
    import json

    from essay_writer.store import sequence_db as seq_db_mod
    from essay_writer.store.sequence_db import SequenceStore

    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(ws))
    seq_dir = ws / "MOD1002" / "versions" / "1"
    seq_dir.mkdir(parents=True, exist_ok=True)
    store = SequenceStore("MOD1002-1", db_path=seq_dir / "sequence.db")
    ms = _sample_manuscript_for_store("MOD1002-1", 1)
    store.save_manuscript(ms)

    docx_path = seq_dir / "final.docx"
    payload = b"PK\x03\x04valid-deliverable-bytes"
    docx_path.write_bytes(payload)
    digest = hashlib.sha256(payload).hexdigest()
    store.record_compiled(
        ms.ir_sha256,
        deliverables={"docx_path": docx_path.name},
        deliverable_hashes={docx_path.name: digest},
    )
    assert seq_db_mod.is_recorded_compiled_deliverable(seq_dir, docx_path.name, docx_path) is True

    # 1. Symlinked sidecar on sequence.db fails closed
    decoy = tmp_path / "sidecar.wal"
    decoy.write_bytes(b"x")
    wal = seq_dir / "sequence.db-wal"
    wal.symlink_to(decoy)
    assert seq_db_mod.is_recorded_compiled_deliverable(seq_dir, docx_path.name, docx_path) is False
    wal.unlink()

    # 2. Deliverable exceeding MAX_DELIVERABLE_BYTES fails closed
    monkeypatch.setattr(seq_db_mod, "MAX_DELIVERABLE_BYTES", len(payload) - 1, raising=False)
    assert seq_db_mod.is_recorded_compiled_deliverable(seq_dir, docx_path.name, docx_path) is False
    monkeypatch.setattr(seq_db_mod, "MAX_DELIVERABLE_BYTES", 200 * 1024 * 1024, raising=False)

    # 3. Symlinked deliverable file fails closed
    sym_docx = seq_dir / "sym.docx"
    sym_docx.symlink_to(docx_path)
    assert seq_db_mod.is_recorded_compiled_deliverable(seq_dir, docx_path.name, sym_docx) is False

    # 4. Stale compiled_ir_sha256 (newer manuscript revision) fails closed
    ms2 = _sample_manuscript_for_store("MOD1002-1", 2)
    store.save_manuscript(ms2)
    assert seq_db_mod.is_recorded_compiled_deliverable(seq_dir, docx_path.name, docx_path) is False

    # 5. Fallback provenance event with mismatched ir_sha256 fails closed
    with store._write_tx() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
            ("compiled_ir_sha256", ms2.ir_sha256),
        )
        conn.execute(
            "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
            ("compiled_deliverables_json", json.dumps({"docx_path": docx_path.name})),
        )
        conn.execute(
            "INSERT INTO provenance_events (event_type, actor, summary, details_json, created_at) "
            "VALUES ('compiled', 'system', 'stale', ?, '2026-01-01T00:00:00+00:00')",
            (
                json.dumps(
                    {
                        "ir_sha256": ms.ir_sha256,
                        "docx_file": docx_path.name,
                        "docx_sha256": digest,
                    }
                ),
            ),
        )
    assert seq_db_mod.is_recorded_compiled_deliverable(seq_dir, docx_path.name, docx_path) is False

    # 6. Empty ir_sha256 row in manuscript_revisions fails closed
    with store._write_tx() as conn:
        conn.execute(
            "INSERT INTO manuscript_revisions (revision, ir_sha256, payload_json, created_at) "
            "VALUES (3, '', '{}', '2026-01-01T00:00:00+00:00')"
        )
    assert seq_db_mod.is_recorded_compiled_deliverable(seq_dir, docx_path.name, docx_path) is False


def test_load_compiled_deliverables_rejects_traversal_hidden_and_escape(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.store.sequence_db import SequenceStore

    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(ws))
    seq_dir = ws / "MOD1003" / "versions" / "1"
    seq_dir.mkdir(parents=True, exist_ok=True)
    store = SequenceStore("MOD1003-1", db_path=seq_dir / "sequence.db")
    ms = _sample_manuscript_for_store("MOD1003-1", 1)
    store.save_manuscript(ms)

    outside = tmp_path / "outside.docx"
    outside.write_bytes(b"outside")
    escaped_link = seq_dir / "escape.docx"
    escaped_link.symlink_to(outside)

    valid_bare = seq_dir / "ok.docx"
    valid_bare.write_bytes(b"ok")
    valid_rel = ws / "output" / "essay.docx"
    valid_rel.parent.mkdir(parents=True, exist_ok=True)
    valid_rel.write_bytes(b"rel")

    store.record_compiled(
        ms.ir_sha256,
        deliverables={
            "docx_path": "ok.docx",
            "findings_path": "output/essay.docx",
            "traversal_path": "../../outside.docx",
            "hidden_path": ".hidden/secret.docx",
            "abs_outside_path": str(outside),
            "symlink_escape_path": "escape.docx",
        },
    )
    loaded = store.load_compiled_deliverables(ms.ir_sha256)
    assert loaded == {
        "docx_path": str(valid_bare),
        "findings_path": str(valid_rel),
    }


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX fd hardening check")
def test_harden_private_dir_rejects_links_and_uses_nofollow_fchmod(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.workspace import durable

    real_dir = tmp_path / "real"
    real_dir.mkdir(mode=0o755)
    sym_dir = tmp_path / "sym"
    sym_dir.symlink_to(real_dir, target_is_directory=True)
    with pytest.raises(OSError):
        durable.harden_private_dir(sym_dir, 0o700)
    assert (real_dir.stat().st_mode & 0o777) == 0o755

    junc_dir = tmp_path / "junc"
    junc_dir.mkdir(mode=0o755)
    real_is_junction = getattr(Path, "is_junction", None)
    monkeypatch.setattr(
        Path,
        "is_junction",
        lambda self: (
            True
            if self == junc_dir
            else (bool(real_is_junction(self)) if callable(real_is_junction) else False)
        ),
        raising=False,
    )
    with pytest.raises(OSError):
        durable.harden_private_dir(junc_dir, 0o700)

    monkeypatch.setattr(durable, "_win32_locking_available", lambda: False)
    seen_flags: list[int] = []
    real_open = os.open

    def _spy_open(path: os.PathLike[str] | str, flags: int, *args: int) -> int:
        if Path(path) == real_dir:
            seen_flags.append(flags)
        return real_open(path, flags, *args)

    monkeypatch.setattr(os, "open", _spy_open)
    durable.harden_private_dir(real_dir, 0o700)
    expected_flags = (
        os.O_RDONLY
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    assert seen_flags == [expected_flags]
    assert (real_dir.stat().st_mode & 0o777) == 0o700

    # Fail closed on OSError from fchmod rather than silently swallowing it.
    def _boom_fchmod(_fd: int, _mode: int) -> None:
        raise OSError("fchmod failed")

    monkeypatch.setattr(os, "fchmod", _boom_fchmod)
    with pytest.raises(OSError, match="fchmod failed"):
        durable.harden_private_dir(real_dir, 0o700)


def test_win32_set_dir_dacl_opens_reparse_point_and_fails_closed(tmp_path: Path) -> None:
    from types import SimpleNamespace

    from essay_writer.workspace import windows_acl

    target = tmp_path / "private"
    target.mkdir()
    calls: dict[str, object] = {"closed": 0, "set_calls": []}

    class _FakeK32:
        def CreateFileW(self, name, access, share, sa, disp, flags, template):
            calls["create"] = (name, access, share, disp, flags)
            return 42

        def GetFileInformationByHandle(self, handle, info_ptr):
            calls["info_handle"] = handle
            return 1

        def CloseHandle(self, handle):
            calls["closed"] = int(calls["closed"]) + 1  # type: ignore[arg-type]
            return 1

    class _FakeA32:
        def SetSecurityInfo(self, handle, obj_type, sec_info, owner, group, dacl, sacl):
            calls["set_calls"].append((handle, obj_type, sec_info, dacl))  # type: ignore[attr-defined]
            return 0

    k32 = _FakeK32()
    a32 = _FakeA32()
    info = SimpleNamespace(dwFileAttributes=windows_acl._FILE_ATTRIBUTE_DIRECTORY)
    windows_acl.win32_set_dir_dacl(
        k32,
        a32,
        target,
        dacl_ptr=object(),
        dacl_ptr_value=123,
        invalid_handle=-1,
        get_last_error=lambda: 0,
        get_file_attributes=lambda _k32, _h: info.dwFileAttributes,
    )
    assert calls["closed"] == 1
    assert len(calls["set_calls"]) == 1  # type: ignore[arg-type]
    create_flags = calls["create"][4]  # type: ignore[index]
    assert create_flags & windows_acl._FILE_FLAG_BACKUP_SEMANTICS
    assert create_flags & windows_acl._FILE_FLAG_OPEN_REPARSE_POINT

    # Reparse point fails closed without calling SetSecurityInfo.
    calls["set_calls"] = []
    calls["closed"] = 0
    with pytest.raises(OSError):
        windows_acl.win32_set_dir_dacl(
            k32,
            a32,
            target,
            dacl_ptr=object(),
            dacl_ptr_value=123,
            invalid_handle=-1,
            get_last_error=lambda: 0,
            get_file_attributes=lambda _k32, _h: (
                windows_acl._FILE_ATTRIBUTE_DIRECTORY | windows_acl._FILE_ATTRIBUTE_REPARSE_POINT
            ),
        )
    assert calls["set_calls"] == []
    assert calls["closed"] == 1

    # Non-directory fails closed without calling SetSecurityInfo.
    calls["closed"] = 0
    with pytest.raises(OSError):
        windows_acl.win32_set_dir_dacl(
            k32,
            a32,
            target,
            dacl_ptr=object(),
            dacl_ptr_value=123,
            invalid_handle=-1,
            get_last_error=lambda: 0,
            get_file_attributes=lambda _k32, _h: 0,
        )
    assert calls["set_calls"] == []
    assert calls["closed"] == 1


def _seed_hot_rollback_journal(db_path: Path) -> None:
    import sqlite3

    conn = sqlite3.connect(str(db_path), isolation_level=None)
    try:
        conn.execute("PRAGMA journal_mode = DELETE")
        conn.execute("PRAGMA synchronous = FULL")
        conn.execute("BEGIN")
        for i in range(80):
            conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                (f"durability_key_{i}", "COMMITTED_" + "A" * 4096),
            )
        conn.execute("COMMIT")
    finally:
        conn.close()

    conn = sqlite3.connect(str(db_path), isolation_level=None)
    try:
        conn.execute("PRAGMA journal_mode = DELETE")
        conn.execute("PRAGMA synchronous = FULL")
        conn.execute("PRAGMA cache_size = 10")
        conn.execute("BEGIN EXCLUSIVE")
        for i in range(80):
            conn.execute(
                "UPDATE meta SET value = ? WHERE key = ?",
                ("UNCOMMITTED_" + "B" * 4096, f"durability_key_{i}"),
            )
        journal_path = db_path.with_name(f"{db_path.name}-journal")
        assert journal_path.is_file() and journal_path.stat().st_size > 0
        dirty_db = db_path.read_bytes()
        hot_journal = journal_path.read_bytes()
        conn.execute("ROLLBACK")
    finally:
        conn.close()
    db_path.write_bytes(dirty_db)
    db_path.with_name(f"{db_path.name}-journal").write_bytes(hot_journal)


def test_restore_db_bytes_preserves_hot_journal_on_replace_failure_and_refuses_symlink_sidecars(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import errno

    from essay_writer.store.sequence_db import SequenceStore

    seq = open_sequence(ESSAY)
    store = SequenceStore(seq)
    store.initialize()
    store.set_meta("baseline", "ok")
    backup = store.read_db_bytes()
    assert backup is not None

    _seed_hot_rollback_journal(store.db_path)
    real_replace = os.replace

    for exc_factory in (
        lambda dst: PermissionError(errno.EACCES, "locked", str(dst)),
        lambda dst: OSError(errno.ENOSPC, "no space left on device", str(dst)),
    ):

        def _fail_replace(src, dst, _make_exc=exc_factory):
            if Path(dst).resolve() == store.db_path.resolve():
                raise _make_exc(dst)
            real_replace(src, dst)

        monkeypatch.setattr(os, "replace", _fail_replace)
        with pytest.raises(OSError):
            store.restore_db_bytes(backup)
        monkeypatch.setattr(os, "replace", real_replace)
        assert store.db_path.with_name("sequence.db-journal").is_file()

    # Hot rollback journal stayed intact and rolls back cleanly to committed rows.
    assert (store.get_meta("durability_key_0") or "").startswith("COMMITTED_")
    with store.open_connection() as conn:
        assert conn.execute("PRAGMA quick_check").fetchall() == [("ok",)]

    # Symlink sidecar is refused before replace_bytes_fn ever runs.
    decoy = workspace / "decoy.journal"
    decoy.write_bytes(b"decoy")
    sym_journal = store.db_path.with_name("sequence.db-journal")
    sym_journal.symlink_to(decoy)
    replace_called = False

    def _spy_replace(src, dst):
        nonlocal replace_called
        if Path(dst).resolve() == store.db_path.resolve():
            replace_called = True
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", _spy_replace)
    with pytest.raises(OSError, match="symlink"):
        store.restore_db_bytes(backup)
    assert replace_called is False
    sym_journal.unlink()


def test_compile_deliverables_seals_atomically_after_all_files_written(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json

    from essay_writer.domain.ir import (
        AssignmentContract,
        ClaimGraph,
        ClaimNode,
        CoverSpec,
        EvidenceCatalog,
        EvidenceRecord,
        EvidenceSpanRef,
        ReviewVerdict,
        RubricRow,
        WordBand,
    )
    from essay_writer.engine import compiler as compiler_mod
    from essay_writer.store.sequence_db import SequenceStore
    from essay_writer.workspace.paths import module_code, uploads_dir

    seq = open_sequence(ESSAY)
    mod = module_code(seq)
    src_dir = uploads_dir(mod)
    src_dir.mkdir(parents=True, exist_ok=True)
    src_file = src_dir / "smith-2023.txt"
    src_file.write_text("Page 12: Congestion pricing cut peak traffic by 18%.", encoding="utf-8")

    store = SequenceStore(seq)
    c_sha = store.save_contract(
        AssignmentContract(
            brief_sha256="a" * 64,
            rubric_sha256=None,
            genre="essay",
            question="Evaluate urban transit pricing.",
            word_band=WordBand(min_words=10, max_words=500, target_words=100),
            cover_spec=CoverSpec(required_fields=(), title_required=True),
            required_headings=("Introduction",),
            rubric_criteria=(
                RubricRow(criterion="Analysis", weight_percent=100.0, top_band_description="Clear"),
            ),
            gather_floor=1,
        )
    )
    ev = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Transit Pricing",
                authors=("Smith, J.",),
                year="2023",
                doi="10.1000/s1",
                locator=f"uploads/{mod}/smith-2023.txt",
                printed_pages=("12",),
                quotes=("Congestion pricing cut peak traffic by 18%.",),
                key_findings=("Congestion pricing cut peak traffic by 18%.",),
            ),
        )
    )
    store.save_evidence(ev)
    store.save_claim_graph(
        ClaimGraph(
            thesis_or_purpose="Transit pricing works.",
            nodes=(
                ClaimNode(
                    claim_id="C1",
                    section_id="sec-1",
                    claim_text="Pricing cuts traffic.",
                    rhetorical_move="argument",
                    evidence_refs=(EvidenceSpanRef(source_id="S1", page="12"),),
                ),
            ),
        )
    )
    store.approve_plan(actor="student")
    store.set_writing_sheet_status("skipped", actor="student")
    from essay_writer.domain.ir import ManuscriptIR
    from essay_writer.domain.manuscript_codec import parse_section_markdown

    ms = store.save_manuscript(
        ManuscriptIR(
            sequence_id=seq,
            revision=1,
            contract_sha256=c_sha,
            evidence_sha256=ev.catalog_sha256,
            title="Urban Transit Pricing",
            sections=(
                parse_section_markdown(
                    "sec-1",
                    "Introduction",
                    "Urban transport planners evaluate congestion pricing because peak road demand "
                    "creates delays. Congestion pricing cut peak traffic by eighteen percent "
                    "[@S1, p. 12].",
                ),
            ),
        )
    )
    store.save_review_verdict(
        ReviewVerdict(
            ir_sha256=ms.ir_sha256,
            passed=True,
            rubric_rows=(),
            craft_findings=(),
            revision_tickets=(),
        )
    )
    store.approve_draft_for_compile(ms.ir_sha256, actor="student")

    real_replace_text = compiler_mod.replace_text
    for failing_suffix in ("-evidence-map.html", "-provenance.json"):

        def _crash_on_suffix(path: Path, text: str, _suf=failing_suffix, **kwargs) -> None:
            if Path(path).name.endswith(_suf):
                raise OSError(f"simulated crash on {_suf}")
            real_replace_text(path, text, **kwargs)

        monkeypatch.setattr(compiler_mod, "replace_text", _crash_on_suffix)
        with pytest.raises(OSError, match="simulated crash"):
            compiler_mod.compile_deliverables(seq, store=store)
        assert store.is_version_archived() is False
        assert store.is_compiled_for(ms.ir_sha256) is False
        monkeypatch.setattr(compiler_mod, "replace_text", real_replace_text)

    # Clean retry succeeds and provenance.json matches sequence.db events verbatim.
    result = compiler_mod.compile_deliverables(seq, store=store)
    assert store.is_version_archived() is True
    assert store.is_compiled_for(ms.ir_sha256) is True
    assert result.provenance_path.is_file()
    assert result.evidence_map_path is not None and result.evidence_map_path.is_file()
    prov = json.loads(result.provenance_path.read_text(encoding="utf-8"))
    public_events = [e for e in store.list_provenance() if e["event_type"] != "gate_blockers"]
    assert prov["provenance_events"] == public_events
    assert prov["provenance_events"][-1]["event_type"] == "compiled"


def test_revise_verdict_contract_resave_pre_draft_pruning_and_fallback_cleanup(
    workspace: Path,
) -> None:
    from essay_writer.domain.ir import (
        AssignmentContract,
        ClaimGraph,
        ClaimNode,
        CoverSpec,
        EvidenceCatalog,
        EvidenceSpanRef,
        PendingAction,
        ReviewVerdict,
        RubricRow,
        WordBand,
    )
    from essay_writer.store.sequence_db import SequenceStore
    from essay_writer.workspace import chat_fallback

    seq = open_sequence(ESSAY)
    store = SequenceStore(seq)
    contract = AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256=None,
        genre="essay",
        question="Evaluate transit.",
        word_band=WordBand(min_words=10, max_words=500, target_words=100),
        cover_spec=CoverSpec(required_fields=("title",)),
        required_headings=("Introduction",),
        rubric_criteria=(
            RubricRow(criterion="Arg", weight_percent=100.0, top_band_description="Ok"),
        ),
        gather_floor=1,
    )
    evidence = EvidenceCatalog(records=())
    graph = ClaimGraph(
        thesis_or_purpose="Transit matters.",
        nodes=(
            ClaimNode(
                claim_id="C1",
                section_id="sec-1",
                claim_text="Transit matters.",
                rhetorical_move="argument",
                evidence_refs=(EvidenceSpanRef(source_id="S1", page="1"),),
            ),
        ),
    )
    store.save_contract(contract)
    store.save_evidence(evidence)
    store.save_claim_graph(graph)
    store.approve_plan()

    fallback_dir = workspace / ".pending-chat-fallback"

    def _stage(tx_id: str, action: str, base_ir: str) -> Path:
        store.save_pending_tx(
            PendingAction(
                tx_id=tx_id,
                action=action,
                summary=action,
                diff_preview="diff",
                base_ir_sha256=base_ir,
                payload={"k": "v"},
                created_at="2026-01-01T00:00:00+00:00",
            )
        )
        fallback_dir.mkdir(parents=True, exist_ok=True)
        marker = fallback_dir / f"{tx_id}.json"
        marker.write_text(f'{{"tx_id": "{tx_id}"}}\n', encoding="utf-8")
        return marker

    # Pre-draft IR-bound pending_tx rows (base_ir == "") are pruned on rev 1 save
    # along with their fallback markers, while non-protocol unbound rows survive.
    m_commit = _stage("tx-0000000000000001", "commit_section", "")
    m_sheet = _stage("tx-0000000000000002", "writing_sheet_import", "")
    m_custom = _stage("tx-0000000000000003", "intake_note", "")

    from dataclasses import replace

    ms_seed = replace(
        _sample_manuscript_for_store(seq, 1),
        contract_sha256=contract.content_sha256(),
        evidence_sha256=evidence.catalog_sha256,
        ir_sha256="",
    )
    ms1 = store.save_manuscript(ms_seed)
    assert store.load_pending_tx("tx-0000000000000001") is None
    assert store.load_pending_tx("tx-0000000000000002") is None
    assert not m_commit.exists() and not m_sheet.exists()
    assert store.load_pending_tx("tx-0000000000000003") is not None
    assert m_custom.is_file()
    store.discard_pending_tx("tx-0000000000000003")
    m_custom.unlink()

    # Recording a REVISE verdict clears draft approval, compile seal, approve_draft tx, and marker.
    store.save_review_verdict(
        ReviewVerdict(
            ir_sha256=ms1.ir_sha256,
            passed=True,
            rubric_rows=(),
            craft_findings=(),
            revision_tickets=(),
        )
    )
    store.approve_draft_for_compile(ms1.ir_sha256)
    store.record_compiled(ms1.ir_sha256, deliverables={"docx_path": "final.docx"})
    m_approve = _stage("tx-0000000000000004", "approve_draft", ms1.ir_sha256)
    store.save_review_verdict(
        ReviewVerdict(
            ir_sha256=ms1.ir_sha256,
            passed=False,
            rubric_rows=(),
            craft_findings=(),
            revision_tickets=(),
        )
    )
    assert store.is_draft_approved_for_compile(ms1.ir_sha256) is False
    assert store.is_compiled_for(ms1.ir_sha256) is False
    assert store.load_compiled_deliverables(ms1.ir_sha256) == {}
    assert store.load_pending_tx("tx-0000000000000004") is None
    assert not m_approve.exists() and not fallback_dir.exists()

    # Re-saving unchanged contract or unchanged evidence clears compiled seal even when
    # _sync_latest_manuscript_binding is a no-op (ir_sha256 stays unchanged).
    store.approve_plan()
    store.approve_draft_for_compile(ms1.ir_sha256)
    store.record_compiled(ms1.ir_sha256, deliverables={"docx_path": "final.docx"})
    store.save_contract(contract)
    latest_after_contract = store.load_latest_manuscript()
    assert latest_after_contract is not None and latest_after_contract.ir_sha256 == ms1.ir_sha256
    assert store.is_compiled_for(ms1.ir_sha256) is False
    assert store.load_compiled_deliverables(ms1.ir_sha256) == {}

    store.approve_plan()
    store.approve_draft_for_compile(ms1.ir_sha256)
    store.record_compiled(ms1.ir_sha256, deliverables={"docx_path": "final.docx"})
    store.save_evidence(evidence)
    latest_after_evidence = store.load_latest_manuscript()
    assert latest_after_evidence is not None and latest_after_evidence.ir_sha256 == ms1.ir_sha256
    assert store.is_compiled_for(ms1.ir_sha256) is False
    assert store.load_compiled_deliverables(ms1.ir_sha256) == {}

    # Security guards on clear_chat_fallback_markers: traversal, symlink dir, symlink leaf.
    outside = workspace.parent / "keep-outside.json"
    outside.write_text("do-not-delete\n", encoding="utf-8")
    fallback_dir.mkdir(parents=True, exist_ok=True)
    sym_marker = fallback_dir / "tx-0000000000000005.json"
    sym_marker.symlink_to(outside)
    chat_fallback.clear_chat_fallback_markers(
        workspace, ["../keep-outside", "tx-0000000000000005", "bad-id"]
    )
    assert outside.is_file()
    assert sym_marker.is_symlink()
    sym_marker.unlink()
    fallback_dir.rmdir()

    real_dir = workspace.parent / "real-fb"
    real_dir.mkdir()
    real_marker = real_dir / "tx-0000000000000006.json"
    real_marker.write_text("{}\n", encoding="utf-8")
    fallback_dir.symlink_to(real_dir, target_is_directory=True)
    chat_fallback.clear_chat_fallback_markers(workspace, ["tx-0000000000000006"])
    assert real_marker.is_file()
    fallback_dir.unlink()


def test_sidecar_cleanup_readonly_snapshot_retry_and_secret_dir_fsync(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.store import sequence_db_recovery as recovery
    from essay_writer.store.sequence_db import SEQUENCE_DB_NAME, SequenceStore
    from essay_writer.workspace import durable

    seq = open_sequence(ESSAY)
    store = SequenceStore(seq)
    store.initialize()
    store.set_meta("marker", "ok")

    # Stray 0-byte -wal/-journal and non-empty orphan -shm are removed on writable recovery.
    journal_path = store.db_path.with_name(f"{SEQUENCE_DB_NAME}-journal")
    wal_path = store.db_path.with_name(f"{SEQUENCE_DB_NAME}-wal")
    shm_path = store.db_path.with_name(f"{SEQUENCE_DB_NAME}-shm")
    journal_path.write_bytes(b"")
    wal_path.write_bytes(b"")
    shm_path.write_bytes(b"\x00" * 4096)
    assert store.get_meta("marker") == "ok"
    assert not journal_path.exists() and not wal_path.exists() and not shm_path.exists()

    # _cleanup_lingering_sidecars never deletes non-empty -journal/-wal or -shm paired with live -wal.
    journal_path.write_bytes(b"active-hot-journal-bytes")
    wal_path.write_bytes(b"nonempty-wal")
    shm_path.write_bytes(b"\x00" * 32)
    recovery._cleanup_lingering_sidecars(store.db_path)
    assert journal_path.is_file() and wal_path.is_file() and shm_path.is_file()
    journal_path.unlink()
    wal_path.unlink()
    shm_path.unlink()

    # Read-only snapshot retries cleanly when a concurrent sidecar vanishes.
    journal_path.write_bytes(b"transient-journal")
    real_read_bytes = Path.read_bytes
    vanished = 0

    def _vanish_once(self: Path) -> bytes:
        nonlocal vanished
        if self == journal_path and vanished == 0:
            vanished += 1
            self.unlink(missing_ok=True)
            raise FileNotFoundError(self)
        return real_read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", _vanish_once)
    ro = SequenceStore.open_readonly(seq)
    raw = ro.read_db_bytes()
    assert raw is not None and len(raw) >= 512 and vanished == 1

    # Always-vanishing sidecar stays bounded at _READONLY_SIDECAR_RACE_ATTEMPTS.
    journal_path.write_bytes(b"always-vanish")
    attempts = 0

    def _always_vanish(self: Path) -> bytes:
        nonlocal attempts
        if self == journal_path:
            attempts += 1
            raise FileNotFoundError(self)
        return real_read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", _always_vanish)
    with pytest.raises(FileNotFoundError):
        ro.read_db_bytes()
    assert attempts == recovery._READONLY_SIDECAR_RACE_ATTEMPTS
    monkeypatch.setattr(Path, "read_bytes", real_read_bytes)
    journal_path.unlink(missing_ok=True)

    # Secret writes fsync the parent directory after atomic_replace.
    secret_path = workspace / "setup.secrets.json"
    fsynced: list[Path] = []
    real_fsync_dir = durable._fsync_dir
    monkeypatch.setattr(durable, "_fsync_dir", lambda d: (fsynced.append(d), real_fsync_dir(d))[1])
    durable.replace_secret_bytes(secret_path, b'{"k": "v"}\n')
    assert secret_path.parent in fsynced
    assert secret_path.read_bytes() == b'{"k": "v"}\n'
