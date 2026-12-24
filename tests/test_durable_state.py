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
