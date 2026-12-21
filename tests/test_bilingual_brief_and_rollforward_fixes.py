"""Regression tests for brief filename matching, bilingual referencing negation,
Stage 1–4 roll-forward parsing, and roll-forward post-publish/DB-copy safety.
"""

from __future__ import annotations

import io
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from docx import Document
from helpers import setup_workspace

from essay_writer.brief.assignment_gate import (
    _brief_text_in_work_folder,
    detect_brief_referencing_styles,
)
from essay_writer.brief.referencing_detect import detect_referencing_styles
from essay_writer.domain.ir import (
    AssignmentContract,
    ClaimGraph,
    ClaimNode,
    CoverSpec,
    WordBand,
)
from essay_writer.engine import roll_forward as rf_mod
from essay_writer.engine.roll_forward import (
    RollForwardStageError,
    execute_roll_forward_payload,
    parse_roll_forward_stage,
    roll_forward_sequence,
)
from essay_writer.store.sequence_db import SEQUENCE_DB_NAME, SequenceStore
from essay_writer.workspace.paths import (
    archived_path,
    is_archived,
    sequence_dir,
    work_dir,
)


def _docx_bytes(*lines: str) -> bytes:
    doc = Document()
    for line in lines:
        doc.add_paragraph(line)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _seed_v1(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    module: str = "HKB1001",
    archived: bool = False,
) -> tuple[str, Path, SequenceStore]:
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    v1_id = f"{module}-1"
    folder = work_dir(v1_id)
    folder.mkdir(parents=True, exist_ok=True)
    store = SequenceStore(v1_id)
    contract = AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256="b" * 64,
        genre="essay",
        question="Evaluate urban housing policies in Hong Kong.",
        word_band=WordBand(min_words=800, max_words=1500, target_words=1200),
        cover_spec=CoverSpec(required_fields=(), field_values=()),
        required_headings=("Introduction", "Analysis", "Conclusion"),
        rubric_criteria=(),
        gather_floor=1,
    )
    store.save_contract(contract, actor="student")
    graph = ClaimGraph(
        thesis_or_purpose="Targeted brownfield development expands supply faster.",
        nodes=(
            ClaimNode(
                claim_id="c1",
                section_id="sec-1",
                claim_text="Public housing waiting times remain high.",
                rhetorical_move="argument",
                evidence_refs=(),
            ),
        ),
    )
    store.save_claim_graph(graph, actor="assistant")
    store.approve_plan(actor="student")
    if archived:
        marker = archived_path(module)
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text('{"archived": true}', encoding="utf-8")
    return v1_id, folder, store


# ---------------------------------------------------------------------------
# 1. M6 — Brief filename camelCase splitting and digit-adjacent ASCII tokens
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("filename", "is_docx"),
    [
        ("AssignmentBrief.pdf", False),
        ("CW1Brief.pdf", False),
        ("Task1.pdf", False),
        ("Assignment1.docx", True),
        ("APABrief.md", False),
    ],
)
def test_brief_filename_matches_camelcase_and_digit_adjacent_tokens(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    filename: str,
    is_docx: bool,
) -> None:
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    seq_id = "HKB1002-1"
    folder = work_dir(seq_id)
    folder.mkdir(parents=True, exist_ok=True)
    content = "Please use APA 7th edition referencing throughout."
    target = folder / filename
    if is_docx:
        target.write_bytes(_docx_bytes(content))
    elif filename.endswith(".pdf"):
        # Minimal readable text fallback is tested via monkeypatch below for .pdf
        monkeypatch.setattr(
            "essay_writer.brief.assignment_gate._read",
            lambda path, _eid=None: content if path.name == filename else "",
        )
        target.write_bytes(b"%PDF-1.4\n")
    else:
        target.write_text(content, encoding="utf-8")

    # Non-brief exclusions must stay excluded.
    (folder / "bookmarking.md").write_text("Unrelated bookmarking APA 6th.", encoding="utf-8")
    (folder / "requirements.txt").write_text("Unrelated deps APA 6th.", encoding="utf-8")
    (folder / "draft_outline.md").write_text("Unrelated draft APA 6th.", encoding="utf-8")
    (folder / "inspection_report.md").write_text("Unrelated report APA 6th.", encoding="utf-8")
    (folder / "my_notes.md").write_text("Unrelated notes APA 6th.", encoding="utf-8")

    extracted = _brief_text_in_work_folder(seq_id)
    assert content in extracted
    assert "Unrelated" not in extracted

    if not filename.endswith(".pdf"):
        detected = detect_brief_referencing_styles(seq_id)
        assert detected["detected_styles"] == ["apa7"]


# ---------------------------------------------------------------------------
# 2. M4, M5, L16 — Chinese & HK Cantonese referencing negation & style names
# ---------------------------------------------------------------------------


def test_referencing_detect_chinese_choice_guard_and_trailing_negation() -> None:
    # M4: negated choice cue + trailing Chinese negation must never allow Harvard
    # or set choice_required=True.
    for text in (
        "請使用APA格式，哈佛格式不可以使用。",
        "請使用APA格式，哈佛格式不可使用。",
        "請使用APA格式，哈佛格式不可以用。",
        "請使用APA格式，哈佛格式唔可以使用。",
        "請使用APA格式，哈佛格式唔可以用。",
    ):
        res = detect_referencing_styles(text)
        assert res["detected_styles"] == ["apa7"], text
        assert res["choice_required"] is False, text
        assert res["style_conflict"] is False, text


def test_referencing_detect_expanded_negations_and_cantonese_contrast() -> None:
    for non_style in (
        "不接受APA格式。",
        "不允許APA格式。",
        "不允许APA格式。",
        "不能用APA格式。",
        "不應使用APA格式。",
        "不应使用APA格式。",
        "毋須使用APA格式。",
        "無需使用APA格式。",
        "並非APA格式。",
        "唔接受APA格式。",
        "APA格式不被接受。",
        "APA格式不獲接受。",
        "APA格式不获接受。",
        "APA格式不被允许。",
        "APA格式不獲允許。",
        "APA格式不获允许。",
        "APA格式唔接受。",
        "APA格式唔可以。",
    ):
        res = detect_referencing_styles(non_style)
        assert res["detected_styles"] == [], (non_style, res)
        assert res["style_conflict"] is False, non_style

    cantonese = detect_referencing_styles("APA格式唔接受，用哈佛。")
    assert cantonese["detected_styles"] == ["harvard_ctr"], cantonese
    assert cantonese["style_conflict"] is False

    contrast = detect_referencing_styles("不接受APA格式，請用哈佛格式。")
    assert contrast["detected_styles"] == ["harvard_ctr"], contrast
    assert contrast["choice_required"] is False
    assert contrast["style_conflict"] is False


def test_referencing_detect_harvard_non_ref_and_adjacency() -> None:
    for text in (
        "分析哈佛個案，引用格式為APA。",
        "分析哈佛个案，引用格式为APA。",
        "採用哈佛模式分析企業，引用格式為APA。",
        "運用哈佛框架進行研究，引用格式為APA。",
        "以哈佛為例說明管理策略，引用格式為APA。",
        "以哈佛为例说明管理策略，引用格式为APA。",
    ):
        res = detect_referencing_styles(text)
        assert res["detected_styles"] == ["apa7"], (text, res)
        assert res["style_conflict"] is False, (text, res)
        assert res["choice_required"] is False, (text, res)

    # Adjacent Harvard style contexts still detect Harvard.
    for text in (
        "請使用哈佛式格式。",
        "請使用哈佛引用格式。",
        "請採用哈佛體例。",
        "請使用哈佛風格。",
        "引用格式：哈佛",
    ):
        res = detect_referencing_styles(text)
        assert res["detected_styles"] == ["harvard_ctr"], (text, res)


def test_referencing_detect_joint_acceptance_cues() -> None:
    for text in (
        "APA及哈佛格式均接受。",
        "APA同哈佛格式均接受。",
        "APA及哈佛格式都接受。",
        "APA及哈佛格式皆可以。",
        "APA同哈佛格式均得。",
    ):
        res = detect_referencing_styles(text)
        assert set(res["detected_styles"]) == {"apa7", "harvard_ctr"}, (text, res)
        assert res["choice_required"] is True, (text, res)
        assert res["style_conflict"] is False, (text, res)


def test_referencing_detect_fullwidth_and_chinese_style_names() -> None:
    assert detect_referencing_styles("請使用ＡＰＡ格式。")["detected_styles"] == ["apa7"]
    assert detect_referencing_styles("請使用ＡＰＡ７格式。")["detected_styles"] == ["apa7"]
    assert detect_referencing_styles("請使用ＡＰＡ第６版格式。")["edition_mismatch"] == "APA 6th"

    chicago = detect_referencing_styles("請使用芝加哥格式。")
    assert chicago["detected_styles"] == ["Chicago"]
    assert chicago["unsupported_styles"] == ["Chicago"]
    assert chicago["supported_styles"] == []

    # Non-referencing mentions of Chicago remain excluded.
    assert detect_referencing_styles("他畢業於芝加哥大學。")["detected_styles"] == []

    assert detect_referencing_styles("請使用美國心理學會格式。")["detected_styles"] == ["apa7"]
    assert detect_referencing_styles("请使用美国心理学会格式。")["detected_styles"] == ["apa7"]
    assert (
        detect_referencing_styles("請使用美國心理學會第6版格式。")["edition_mismatch"] == "APA 6th"
    )
    # Negated Chinese style names must not be detected.
    assert detect_referencing_styles("不接受美國心理學會格式。")["detected_styles"] == []
    assert detect_referencing_styles("芝加哥格式不被接受。")["detected_styles"] == []


# ---------------------------------------------------------------------------
# 3. M7 & L17 — Valid Stage 1–4 roll-forward inputs & ambiguous Stage-5 tails
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("第三階段：改第5段", 3),
        ("第三階段：重寫最後一段", 3),
        ("第四階段：檢查最終稿", 4),
        ("Stage 4: check before export", 4),
        ("Stage 2 - 5 more refs", 2),
        ("Stage 2 - 5 more references", 2),
        ("由第二階段開始", 2),
        ("從第一階段开始", 1),
    ],
)
def test_parse_roll_forward_stage_accepts_valid_stage_1_to_4_requests(
    raw: str, expected: int
) -> None:
    assert parse_roll_forward_stage(raw) == expected


@pytest.mark.parametrize(
    "blocked",
    [
        "跳過第五階段",
        "Stage 3–5",
        "Stage 4 - through 5",
        "Stage 4 (+5)",
        "Stage 4 - check before export and export",
        "Stage 4: final word export",
        "第三階段：改第5段並跳去第五階段",
    ],
)
def test_parse_roll_forward_stage_refuses_stage5_and_ambiguous_tails(blocked: str) -> None:
    with pytest.raises(RollForwardStageError) as exc_info:
        parse_roll_forward_stage(blocked)
    assert "final Word export" in exc_info.value.message


# ---------------------------------------------------------------------------
# 4. M1, L1, L2, L3, L5 — Roll-forward post-publish, DB copy, locking & guard
# ---------------------------------------------------------------------------


def test_execute_roll_forward_payload_does_not_rearchive_after_child_published(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    v1_id, _v1_folder, _store = _seed_v1(tmp_path, monkeypatch, module="HKB2001", archived=True)
    assert is_archived("HKB2001") is True

    orig_replace = os.replace
    target_dir = sequence_dir("HKB2001", 2)

    def _replace_then_fail_post_publish(src: Any, dst: Any) -> None:
        orig_replace(src, dst)
        if Path(dst) == target_dir:
            raise RuntimeError("simulated post-publish crash")

    # Patch os.replace inside roll_forward module so dst_dir exists before exception escapes.
    monkeypatch.setattr(rf_mod.os, "replace", _replace_then_fail_post_publish)

    payload = {
        "kind": "reopen_module_roll_forward",
        "module": "HKB2001",
        "parent_id": v1_id,
        "parent_num": 1,
        "child_id": "HKB2001-2",
        "child_num": 2,
        "target_stage": 4,
    }
    with pytest.raises(RuntimeError, match="simulated post-publish crash"):
        execute_roll_forward_payload(payload)

    assert sequence_dir("HKB2001", 2).is_dir()
    assert is_archived("HKB2001") is False


def test_execute_roll_forward_payload_restores_archive_when_failed_before_publish(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    v1_id, _v1_folder, _store = _seed_v1(tmp_path, monkeypatch, module="HKB2002", archived=True)
    marker = archived_path("HKB2002")
    saved = marker.read_bytes()

    def _fail_before_publish(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("boom before publish")

    monkeypatch.setattr(rf_mod, "_copy_parent_for_roll_forward", _fail_before_publish)

    payload = {
        "kind": "reopen_module_roll_forward",
        "module": "HKB2002",
        "parent_id": v1_id,
        "parent_num": 1,
        "child_id": "HKB2002-2",
        "child_num": 2,
        "target_stage": 4,
    }
    with pytest.raises(RuntimeError, match="boom before publish"):
        execute_roll_forward_payload(payload)

    assert not sequence_dir("HKB2002", 2).exists()
    assert is_archived("HKB2002") is True
    assert marker.read_bytes() == saved


def test_roll_forward_post_publish_steps_are_best_effort_with_warnings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    v1_id, _v1_folder, _store = _seed_v1(tmp_path, monkeypatch, module="HKB2003")

    def _fail_write_last_saved(*_args: Any, **_kwargs: Any) -> None:
        raise OSError("disk hiccup")

    monkeypatch.setattr(rf_mod, "write_last_saved", _fail_write_last_saved)
    monkeypatch.setattr(
        rf_mod,
        "compute_phase",
        lambda _store: (_ for _ in ()).throw(ValueError("phase unreadable")),
    )

    result = roll_forward_sequence(v1_id, target_stage=4)
    assert result["essay_id"] == "HKB2003-2"
    assert sequence_dir("HKB2003", 2).is_dir()
    assert isinstance(result.get("warnings"), list)
    assert len(result["warnings"]) >= 2


def test_roll_forward_uses_sqlite_backup_api_and_excludes_sidecars_and_private_logs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    v1_id, v1_folder, _store = _seed_v1(tmp_path, monkeypatch, module="HKB2004")

    # Place fake sidecars and private 0600 logs in parent folder.
    for private_name in (
        "sequence.db-journal",
        "sequence.db-wal",
        "sequence.db-shm",
        "debug.log",
        "debug.log.1",
        "ml-events.jsonl",
        "ml-events.jsonl.1",
    ):
        (v1_folder / private_name).write_text("sensitive", encoding="utf-8")

    # Track that read_db_bytes() is actually invoked during roll-forward.
    orig_read_db_bytes = SequenceStore.read_db_bytes
    calls: list[str] = []

    def _spy_read_db_bytes(self: SequenceStore) -> bytes | None:
        calls.append(self.essay_id)
        return orig_read_db_bytes(self)

    monkeypatch.setattr(SequenceStore, "read_db_bytes", _spy_read_db_bytes)

    result = roll_forward_sequence(v1_id, target_stage=4)
    assert v1_id in calls

    child_folder = sequence_dir("HKB2004", 2)
    assert (child_folder / SEQUENCE_DB_NAME).is_file()
    for excluded in (
        "sequence.db-journal",
        "sequence.db-wal",
        "sequence.db-shm",
        "debug.log",
        "debug.log.1",
        "ml-events.jsonl",
        "ml-events.jsonl.1",
    ):
        assert not (child_folder / excluded).exists(), excluded
    assert result["essay_id"] == "HKB2004-2"


def test_roll_forward_fails_cleanly_when_read_db_bytes_returns_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    v1_id, _v1_folder, _store = _seed_v1(tmp_path, monkeypatch, module="HKB2005")
    monkeypatch.setattr(SequenceStore, "read_db_bytes", lambda _self: None)

    with pytest.raises(FileNotFoundError):
        roll_forward_sequence(v1_id, target_stage=4)
    assert not sequence_dir("HKB2005", 2).exists()


def test_roll_forward_serializes_concurrent_calls_with_module_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    v1_id, _v1_folder, _store = _seed_v1(tmp_path, monkeypatch, module="HKB2006")

    # Slow down copy slightly to maximize overlap between two concurrent threads.
    orig_copy = rf_mod._copy_parent_for_roll_forward

    def _slow_copy(src_dir: Path, staging_dir: Path, *, fresh_start: bool = False) -> None:
        time.sleep(0.05)
        orig_copy(src_dir, staging_dir, fresh_start=fresh_start)

    monkeypatch.setattr(rf_mod, "_copy_parent_for_roll_forward", _slow_copy)

    results: list[dict[str, Any]] = []
    errors: list[BaseException] = []

    def _worker() -> None:
        try:
            results.append(roll_forward_sequence(v1_id, target_stage=4))
        except BaseException as exc:
            errors.append(exc)

    t1 = threading.Thread(target=_worker)
    t2 = threading.Thread(target=_worker)
    t1.start()
    t2.start()
    t1.join(timeout=10)
    t2.join(timeout=10)

    assert errors == []
    assert sorted(r["essay_id"] for r in results) == ["HKB2006-2", "HKB2006-3"]


def test_reset_for_roll_forward_fail_closed_on_non_canonical_parent_and_non_partial_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    v1_id, v1_folder, _store = _seed_v1(tmp_path, monkeypatch, module="HKB2007")
    parent_db = v1_folder / SEQUENCE_DB_NAME
    parent_bytes = parent_db.read_bytes()

    # Non-partial staging dir must be refused even when it is a distinct copy.
    bad_dir = v1_folder.parent / "2"
    bad_dir.mkdir(parents=True, exist_ok=True)
    bad_db = bad_dir / SEQUENCE_DB_NAME
    bad_db.write_bytes(parent_bytes)
    bad_store = SequenceStore("HKB2007-2", db_path=bad_db)

    with pytest.raises(ValueError, match=r"\.N\.partial"):
        bad_store.reset_for_roll_forward("HKB2007-2", target_stage=2, parent_id=v1_id)

    # Trailing newline bypass probe on staging dir name (POSIX; invalid on NTFS).
    if sys.platform != "win32":
        nl_dir = v1_folder.parent / ".2.partial\n"
        nl_dir.mkdir(parents=True, exist_ok=True)
        nl_db = nl_dir / SEQUENCE_DB_NAME
        nl_db.write_bytes(parent_bytes)
        nl_store = SequenceStore("HKB2007-2", db_path=nl_db)
        with pytest.raises(ValueError, match=r"\.N\.partial"):
            nl_store.reset_for_roll_forward("HKB2007-2", target_stage=2, parent_id=v1_id)

    partial_ok = v1_folder.parent / ".2.partial"
    partial_ok.mkdir(parents=True, exist_ok=True)
    ok_db = partial_ok / SEQUENCE_DB_NAME
    ok_db.write_bytes(parent_bytes)
    partial_store = SequenceStore("HKB2007-2", db_path=ok_db)

    # Non-canonical parent_id must fail closed instead of skipping protection.
    for bad_parent in ("HKB2007", "../HKB2007-1", "not-a-valid-id", "HKB2007-0"):
        with pytest.raises(ValueError, match=r"canonical|valid"):
            partial_store.reset_for_roll_forward("HKB2007-2", target_stage=2, parent_id=bad_parent)

    # Valid .2.partial staging dir with non-canonical self._essay_id fails closed too.
    bad_self_store = SequenceStore("not-canonical", db_path=ok_db)
    with pytest.raises(ValueError, match=r"canonical|valid"):
        bad_self_store.reset_for_roll_forward("HKB2007-2", target_stage=2, parent_id=v1_id)

    # Valid .2.partial staging dir with canonical IDs succeeds.
    res = partial_store.reset_for_roll_forward("HKB2007-2", target_stage=2, parent_id=v1_id)
    assert res["child_sequence_id"] == "HKB2007-2"
    assert parent_db.read_bytes() == parent_bytes


def test_referencing_detect_trailing_chinese_negation_rematch() -> None:
    for text in (
        "請使用APA格式，哈佛格式毋須使用。",
        "請使用APA格式，哈佛格式無需使用。",
        "請使用APA格式，哈佛格式並非使用。",
        "請使用APA格式，哈佛格式毋须使用。",
        "請使用APA格式，哈佛格式无需使用。",
        "請使用APA格式，哈佛格式无须使用。",
        "請使用APA格式，哈佛格式并非使用。",
        "請使用APA格式，哈佛格式唔須使用。",
        "請使用APA格式，哈佛格式唔须使用。",
        "請使用APA格式，哈佛格式唔使用。",
        "請使用APA格式，哈佛格式不可以。",
    ):
        res = detect_referencing_styles(text)
        assert res["detected_styles"] == ["apa7"], (text, res)
        assert res["choice_required"] is False, (text, res)
        assert res["style_conflict"] is False, (text, res)

    for text in (
        "哈佛格式毋須。",
        "哈佛格式無需。",
        "哈佛格式無須。",
        "哈佛格式毋须。",
        "哈佛格式无需。",
        "哈佛格式无须。",
        "哈佛格式唔使。",
        "哈佛格式唔須。",
        "哈佛格式唔须。",
        "哈佛格式並非。",
        "哈佛格式并非。",
        "哈佛格式不可以。",
    ):
        res = detect_referencing_styles(text)
        assert res["detected_styles"] == [], (text, res)
        assert res["choice_required"] is False, (text, res)
        assert res["style_conflict"] is False, (text, res)

    # Legitimate positives remain intact.
    both_ok = detect_referencing_styles("請使用APA格式，亦可使用哈佛格式。")
    assert set(both_ok["detected_styles"]) == {"apa7", "harvard_ctr"}
    assert both_ok["choice_required"] is True
    assert both_ok["style_conflict"] is False


@pytest.mark.parametrize(
    "blocked",
    [
        "Stage 4: before export, final",
        "Stage 4: before export, done",
        "Stage 4: check before export, complete",
        "Stage 4: check before export then done",
        "Stage 4: check before export 5",
        "第四階段：檢查最終稿，final",
        "第四階段：檢查最終稿 then done",
        "Stage 4: before export, final, check",
    ],
)
def test_parse_roll_forward_stage_blocks_hidden_stage5_tails_rematch(blocked: str) -> None:
    with pytest.raises(RollForwardStageError) as exc_info:
        parse_roll_forward_stage(blocked)
    assert "final Word export" in exc_info.value.message


def test_execute_roll_forward_payload_avoids_docx_double_read_toctou(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import hashlib

    v1_id, v1_folder, _store = _seed_v1(tmp_path, monkeypatch, module="HKB2008")
    docx_path = v1_folder / "edited.docx"
    good_bytes = _docx_bytes("Edited intro paragraph with enough academic text.")
    docx_path.write_bytes(good_bytes)
    expected_sha = hashlib.sha256(good_bytes).hexdigest()

    orig_read = rf_mod.read_docx_bytes_bounded
    reads = 0

    def _swap_after_first_read(path: Path) -> bytes:
        nonlocal reads
        reads += 1
        data = orig_read(path)
        if reads == 1:
            # Simulate attacker swapping file between hash check and import.
            docx_path.write_bytes(_docx_bytes("SWAPPED MALICIOUS CONTENT"))
        return data

    monkeypatch.setattr(rf_mod, "read_docx_bytes_bounded", _swap_after_first_read)

    payload = {
        "kind": "roll_forward",
        "module": "HKB2008",
        "parent_id": v1_id,
        "parent_num": 1,
        "child_id": "HKB2008-2",
        "child_num": 2,
        "target_stage": 4,
        "edited_docx_path": str(docx_path),
        "edited_docx_sha256": expected_sha,
    }
    res = execute_roll_forward_payload(payload)
    assert reads == 1
    imported = sequence_dir("HKB2008", 2) / "imported-edits.docx"
    assert imported.read_bytes() == good_bytes
    assert res["essay_id"] == "HKB2008-2"


def test_roll_forward_excludes_case_variant_dirs_and_nested_private_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    v1_id, v1_folder, _store = _seed_v1(tmp_path, monkeypatch, module="HKB2009")

    # Case-variant excluded dirs (relevant on case-insensitive APFS/HFS+).
    (v1_folder / "Backups").mkdir()
    (v1_folder / "Backups" / "old.txt").write_text("old backup", encoding="utf-8")
    (v1_folder / ".Drafts").mkdir()
    (v1_folder / ".Drafts" / "scratch.md").write_text("scratch", encoding="utf-8")

    # Nested private logs, DB/sidecar copies, and decision audit files.
    nested = v1_folder / "notes"
    nested.mkdir()
    for name in (
        "debug.log",
        "debug.log.1",
        "ml-events.jsonl",
        "ml-events.jsonl.1",
        "sequence.db",
        "sequence.db-journal",
        "sequence.db-wal",
        "sequence.db-shm",
        ".decision-audit-cache.json",
        ".decision-audit-provenance.json",
    ):
        (nested / name).write_text("private", encoding="utf-8")
    (nested / "keep.md").write_text("student notes", encoding="utf-8")

    roll_forward_sequence(v1_id, target_stage=4)
    child_folder = sequence_dir("HKB2009", 2)
    assert not (child_folder / "Backups").exists()
    assert not (child_folder / ".Drafts").exists()
    assert (child_folder / "notes" / "keep.md").read_text(encoding="utf-8") == "student notes"
    for name in (
        "debug.log",
        "debug.log.1",
        "ml-events.jsonl",
        "ml-events.jsonl.1",
        "sequence.db",
        "sequence.db-journal",
        "sequence.db-wal",
        "sequence.db-shm",
        ".decision-audit-cache.json",
        ".decision-audit-provenance.json",
    ):
        assert not (child_folder / "notes" / name).exists(), name


def test_reset_for_roll_forward_rejects_zero_leading_zero_and_unicode_partial_dirs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    v1_id, v1_folder, _store = _seed_v1(tmp_path, monkeypatch, module="HKB2010")
    parent_bytes = (v1_folder / SEQUENCE_DB_NAME).read_bytes()

    for bad_name in (".0.partial", ".01.partial", ".\uff12.partial", ".\u0662.partial"):
        bad_dir = v1_folder.parent / bad_name
        bad_dir.mkdir(parents=True, exist_ok=True)
        bad_db = bad_dir / SEQUENCE_DB_NAME
        bad_db.write_bytes(parent_bytes)
        bad_store = SequenceStore("HKB2010-2", db_path=bad_db)
        with pytest.raises(ValueError, match=r"\.N\.partial"):
            bad_store.reset_for_roll_forward("HKB2010-2", target_stage=2, parent_id=v1_id)


def test_referencing_detect_bare_cn_fastpath_and_cue_parity() -> None:
    started = time.process_time()
    repeated = detect_referencing_styles("哈佛" * 10000)
    assert repeated["detected_styles"] == []
    assert time.process_time() - started < 0.5

    for non_style in (
        "哈佛大學研究指出現象。",
        "哈佛" * 50,
    ):
        assert detect_referencing_styles(non_style)["detected_styles"] == [], non_style

    for text in (
        # Suffix-adjacent cues
        "哈佛格式",
        "哈佛體例",
        "哈佛体例",
        "哈佛風格",
        "哈佛风格",
        "哈佛引用",
        "哈佛引文",
        "哈佛參考文獻",
        "哈佛参考文献",
        "哈佛標準",
        "哈佛标准",
        # Label-before cues
        "引用：哈佛",
        "參考：哈佛",
        "参考：哈佛",
        "書目：哈佛",
        "书目：哈佛",
        # English verb cues
        "use 哈佛",
        "using 哈佛",
        "follow 哈佛",
        "adopt 哈佛",
        "per 哈佛",
        "referenced in 哈佛",
        "cited with 哈佛",
        # Chinese verb cues
        "使用哈佛",
        "採用哈佛",
        "采用哈佛",
        "遵循哈佛",
        "依照哈佛",
        "按照哈佛",
        "跟從哈佛",
        "跟从哈佛",
        # Short verb cues with sentence ref-style context
        "不接受APA格式，改用哈佛。",
        "不接受APA格式，轉用哈佛。",
        "不接受APA格式，转用哈佛。",
        "不接受APA格式，用哈佛。",
    ):
        res = detect_referencing_styles(text)
        assert res["detected_styles"] == ["harvard_ctr"], (text, res)
