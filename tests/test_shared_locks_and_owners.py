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
from essay_writer.citations import cite_open
from essay_writer.diagnostics import (
    build_status,
    debug_log,
    health,
    incident,
    operator_event,
    pack_backup,
)
from essay_writer.install import first_run_mac, mac_keys_dialog, setup
from essay_writer.research import download_state, saved_sources
from essay_writer.stages import stage7, stage_state
from essay_writer.word import essay_draft, review, saved_draft
from essay_writer.workspace import (
    durable,
    known_paths,
    new_version,
    paths,
    projects,
    roll_forward,
    sequence_handoff,
    setup_store,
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
    pytest.importorskip("fcntl")
    lock_a = tmp_path / "sub" / "item.lock"
    lock_a_alias = tmp_path / "sub" / "." / "item.lock"
    lock_b = tmp_path / "sub" / "other.lock"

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
                    "import fcntl, sys\n"
                    "fh = open(sys.argv[1], 'a+')\n"
                    "try:\n"
                    "    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
                    "except BlockingIOError:\n"
                    "    sys.exit(0)\n"
                    "sys.exit(2)\n"
                ),
                str(lock_a),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert probe.returncode == 0, probe.stderr
    assert not durable.is_lock_held(lock_a)


def test_stage_lock_rejects_symlinked_tracking_dir(workspace: Path, tmp_path: Path) -> None:
    seq = open_sequence()
    outside = tmp_path / "outside"
    outside.mkdir()
    tracking = paths.work_dir(seq) / "tracking"
    tracking.symlink_to(outside)
    with pytest.raises(OSError):
        with stage_state.stage_lock(seq):
            pass


def test_roll_forward_lock_preserves_joint_state_across_resolve_and_choose_paper(
    workspace: Path,
) -> None:
    seq = open_sequence()
    pdf = paths.uploads_dir(seq) / "smith2024.pdf"
    pdf.parent.mkdir(parents=True, exist_ok=True)
    pdf.write_bytes(b"%PDF-1.4\n%test\n")
    roll_forward.save_roll_record(
        seq,
        {
            "essay_id": seq,
            "parent_essay_id": f"{ESSAY}-0",
            "papers": [
                {
                    "id": "p1",
                    "title": "Urban Resilience",
                    "doi": "10.1000/resilience",
                    "path": paths.relative(pdf),
                }
            ],
            "inherited_locks": [
                {"stage": "2", "title": "Thesis", "essay_id": f"{ESSAY}-0", "look": "Thesis text"}
            ],
        },
    )

    def _resolve() -> None:
        stage_state.resolve_inherited_lock(seq, "2")

    def _choose() -> dict[str, Any]:
        return new_version.choose_paper(seq, {"paper": "p1", "choice": "keep"})

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_resolve)
        f2 = pool.submit(_choose)
        f1.result()
        reply = f2.result()

    assert reply["ok"] is True
    final = roll_forward.load_roll_record(seq)
    assert isinstance(final, dict)
    assert final["inherited_locks"][0]["resolved"] is True
    assert final["papers"][0]["choice"] == "keep"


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
    cite_open.record_read_gaps(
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
        cite_open.record_read_gaps(
            folder,
            [{"source": f"b-{idx}.pdf", "part": 1, "reason": "blank", "page": idx}],
        )

    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(_add_sibling, i) for i in range(1, 5)]
        futures.append(pool.submit(cite_open.clear_read_gaps, folder, "a.pdf"))
        for fut in futures:
            fut.result()

    gaps = cite_open.load_gaps(folder)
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


def test_build_status_prunes_exited_readers_and_bounds_delivered(workspace: Path) -> None:
    build_status.reset_status()
    try:
        seq = open_sequence()
        proc = subprocess.Popen(
            [sys.executable, "-c", "print('mid-phase: sources')"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        build_status.follow_mid_process(
            seq,
            proc,
            shell="Build",
            report=lambda _eid, _kind: ["Found papers."],
        )
        build_status.join_mid_readers(5.0)
        assert build_status._readers == []

        # Bound _delivered across > _MAX_DELIVERED_SEQUENCES closed sequences while preserving recent inbox.
        total = build_status._MAX_DELIVERED_SEQUENCES + 15
        for idx in range(total):
            sid = f"MOD9999AA-{idx + 1}"
            build_status.deliver_student(sid, [f"Line {idx}"])
            build_status._mark_closed(sid)
        assert len(build_status._delivered) <= build_status._MAX_DELIVERED_SEQUENCES
        last_id = f"MOD9999AA-{total}"
        assert build_status.student_inbox(last_id) == [f"Line {total - 1}"]
    finally:
        build_status.reset_status()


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
    dest = tmp_path / "dest_home" / ".essay-writer" / "setup.json"
    paths._adopt_legacy_setup(legacy_rec, dest)
    dest_secret = dest.parent / "setup.secrets.json"
    assert stat.S_IMODE(dest_secret.stat().st_mode) == 0o600
    assert json.loads(dest_secret.read_text(encoding="utf-8")) == {"OPENALEX_API_KEY": "oa-123"}


def test_health_and_handoff_replay_pending_stage_commit(workspace: Path) -> None:
    seq = open_sequence()
    tracking = paths.work_dir(seq) / "tracking"
    tracking.mkdir(parents=True, exist_ok=True)
    # Write ONLY .stage.commit (no tracking/stage.json yet) simulating a crash right before apply.
    commit = {
        "pointer": {"current": "2", "saved": ["1"], "files": {}, "closed": False, "revision": 1},
        "note": None,
        "note_text": None,
    }
    (tracking / ".stage.commit").write_text(json.dumps(commit), encoding="utf-8")

    h = health.essay_health()
    pack = next(
        item for item in h["packs"] if item.get("essay_id") == seq or item.get("version_id") == seq
    )
    assert pack["writing_stage"] == "2"
    assert sequence_handoff._sequence_stage(seq, ESSAY, 1) == "2"


def test_stage7_reads_stage6_note_via_review_state_eqr_record(workspace: Path) -> None:
    seq = open_sequence()
    # Non-reviewer forged eqr record is ignored by eqr_record.
    workspace_state.update_state(
        seq,
        lambda st: st.update(
            {
                "eqr": {
                    "6": {
                        "seat": "writer",
                        "findings": "- Tighten the main empirical claim in section two.",
                    }
                }
            }
        ),
    )
    assert stage7._stage6_note(seq) == ""
    workspace_state.update_state(
        seq,
        lambda st: st.update(
            {
                "eqr": {
                    "6": {
                        "seat": "reviewer",
                        "findings": "- Tighten the main empirical claim in section two.",
                    }
                }
            }
        ),
    )
    assert "Tighten the main empirical claim" in stage7._stage6_note(seq)


def test_remember_registration_and_unlist_and_place_findings_hold_locks(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seq = open_sequence()
    workspace_state.update_state(seq, lambda st: st.setdefault("shelf", {}).update({"kept": "yes"}))
    assert assignment_gate.remember_registration(seq, "REG-001") == "REG-001"
    # Second call preserves first stored registration and sibling keys.
    assert assignment_gate.remember_registration(seq, "REG-999") == "REG-001"
    st = workspace_state.load_state(seq)
    assert st["registration_number"] == "REG-001"
    assert st["shelf"]["kept"] == "yes"

    # _unlist acquires download_state_lock.
    lock_entered: list[str] = []
    real_dl_lock = new_version.download_state_lock

    def _spy_dl_lock(eid: str):
        lock_entered.append(eid)
        return real_dl_lock(eid)

    monkeypatch.setattr(new_version, "download_state_lock", _spy_dl_lock)
    download_state.save_download_state(
        seq,
        {
            **download_state.empty_download_state(),
            "papers": [
                {"url": "https://example.org/p1.pdf", "path": "uploads/p1.pdf", "title": "P1"}
            ],
        },
    )
    new_version._unlist(seq, {"url": "https://example.org/p1.pdf", "title": "P1"})
    assert lock_entered == [seq]

    # place_findings_note holds state_lock across RMW.
    state_lock_hits: list[str] = []
    real_state_lock = review.state_lock

    def _spy_state_lock(eid: str):
        state_lock_hits.append(eid)
        return real_state_lock(eid)

    monkeypatch.setattr(review, "state_lock", _spy_state_lock)
    valid_findings = (
        f"Findings for {seq}\n"
        "- Overall judgement: PASS.\n"
        "- Evidence is well grounded across the reviewed sections and sources.\n"
    )
    workspace_state.update_state(
        seq,
        lambda s: s.update(
            {"eqr": {"9": {"seat": "reviewer", "verdict": "PASS", "findings": valid_findings}}}
        ),
    )
    monkeypatch.setattr(review, "findings_note_clears", lambda _f, _eid: True)
    monkeypatch.setattr(
        review,
        "open_finished_word",
        lambda _eid, documents=None: {"places": ["Documents/MOD1004AA/MOD1004AA-1.docx"]},
    )
    monkeypatch.setattr(
        review,
        "with_opened_places",
        lambda text, _opened: text + "\nOpened: Documents/MOD1004AA/MOD1004AA-1.docx",
    )
    monkeypatch.setattr(
        review,
        "write_findings_note",
        lambda _eid, _text, documents=None: {
            "ok": True,
            "wrote": True,
            "place": "Documents/note.md",
        },
    )
    res = review.place_findings_note(seq)
    assert res["wrote"] is True
    assert seq in state_lock_hits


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


def test_essay_project_delete_guards_repo_checkout(monkeypatch: pytest.MonkeyPatch) -> None:
    repo = durable.repo_root()
    monkeypatch.setattr(projects, "essay_dir", lambda _m: repo / "src" / "essay_writer")
    monkeypatch.setattr(projects, "uploads_dir", lambda _m: repo / "src" / "uploads")
    monkeypatch.setattr(projects, "kb1_module_dir", lambda _m: repo / "src" / "kb1")
    monkeypatch.setattr(projects, "modules_on_disk", lambda: [ESSAY])

    refused = projects.essay_project_delete(ESSAY, step="preview", where="grokbot")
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
    seq = open_sequence()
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
        return pack_backup._write_snapshot(
            seq,
            reason=pack_backup.REASON_VALIDATE,
            stage=None,
            pack={"idx": idx, "title": f"Draft {idx}"},
        )

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = [fut.result() for fut in [pool.submit(_snap, i) for i in range(4)]]

    ids = [r["snapshot_id"] for r in results]
    assert len(set(ids)) == 4
    root = pack_backup.backups_dir(seq)
    for snap_id in ids:
        assert (root / snap_id / "pack.json").is_file()
        assert (root / snap_id / "manifest.json").is_file()
    # No leftover staging temp directories.
    leftovers = [p for p in root.iterdir() if p.is_dir() and p.name.startswith(".")]
    assert leftovers == []


def test_saved_draft_load_draft_json_rejects_symlinks_and_oversize(
    workspace: Path, tmp_path: Path
) -> None:
    seq = open_sequence()
    outside = tmp_path / "outside.json"
    outside.write_text(json.dumps({"title": "Leaked"}), encoding="utf-8")
    draft_path = saved_draft.draft_json_path(seq)
    draft_path.symlink_to(outside)
    assert saved_draft.load_draft_json(seq) is None

    draft_path.unlink()
    draft_path.write_text(json.dumps({"title": "A" * 500}), encoding="utf-8")
    assert saved_draft.load_draft_json(seq, max_bytes=100) is None
    loaded = saved_draft.load_draft_json(seq, max_bytes=10_000)
    assert isinstance(loaded, dict) and loaded["title"] == "A" * 500


def test_pre_guard_mkdir_refuses_repo_checkout_in_paths_new_version_and_brief(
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

    # brief.extract_marking_table refuses checkout before mkdir.
    monkeypatch.setattr(
        assignment_gate,
        "essay_dir",
        lambda _m: repo / "src" / "essay_writer" / "_never_marking_dir",
    )
    monkeypatch.setattr(
        assignment_gate,
        "marking_table_span",
        lambda _text: "| Criterion | 70%+ |\n|---|---|\n| Analysis | Excellent |\n",
    )
    with pytest.raises(durable.RepoSaveRefused):
        assignment_gate.extract_marking_table(f"{ESSAY}-1")
    assert not (repo / "src" / "essay_writer" / "_never_marking_dir").exists()
