"""Tests for Hong Kong Traditional Chinese, Cantonese, and Simplified Chinese Case A UX."""

from __future__ import annotations

import io
import json
import os
import time
from pathlib import Path
from typing import Any

import pytest
from docx import Document
from helpers import setup_workspace

from essay_writer.brief import referencing_detect as ref_detect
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
    PendingAction,
    StudentSeedNote,
    WordBand,
)
from essay_writer.domain.stylometry import (
    compute_stylometric_profile,
    esl_plain_profile,
    standard_profile,
)
from essay_writer.domain.stylometry_cleaning import classify_student_seed, contains_cjk
from essay_writer.engine import roll_forward as rf_mod
from essay_writer.engine.fsm import STUDENT_NOTE_INSTRUCTIONS, apply_micro_writing_sheet
from essay_writer.engine.roll_forward import RollForwardStageError, parse_roll_forward_stage
from essay_writer.install.setup import essay_setup
from essay_writer.mcp.elicitation import (
    build_confirmation_prompt,
    build_elicitation_form_params,
    build_elicitation_request,
    build_mrtr_input_required,
)
from essay_writer.mcp.schemas import WRITER_TOOL_SPECS, vnext_instructions
from essay_writer.mcp.server_vnext import dispatch_writer_tool
from essay_writer.prompt_loader import text as prompt_text
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.workspace import ui_language as ui_lang_mod
from essay_writer.workspace.durable import RepoSaveRefused
from essay_writer.workspace.paths import work_dir
from essay_writer.workspace.setup_store import (
    beside_mirror_record_path,
    canonical_record_path,
    update_setup_secrets,
)
from essay_writer.workspace.ui_language import (
    DEFAULT_UI_LANGUAGE,
    MAX_SETUP_JSON_BYTES,
    SUPPORTED_UI_LANGUAGES,
    load_ui_language,
    normalize_ui_language,
    save_ui_language,
)


def _docx_bytes(*lines: str) -> bytes:
    doc = Document()
    for line in lines:
        doc.add_paragraph(line)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _seed_store(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    module: str = "HKU1001",
    number: int = 1,
) -> SequenceStore:
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    seq_id = f"{module}-{number}"
    folder = work_dir(seq_id)
    folder.mkdir(parents=True, exist_ok=True)
    store = SequenceStore(seq_id)
    contract = AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256="b" * 64,
        genre="essay",
        question="Should Hong Kong expand public housing through brownfield reclamation?",
        word_band=WordBand(min_words=800, max_words=1500, target_words=1200),
        cover_spec=CoverSpec(required_fields=(), field_values=()),
        required_headings=("Introduction", "Housing Policy", "Conclusion"),
        rubric_criteria=(),
        gather_floor=2,
    )
    store.save_contract(contract, actor="student")
    graph = ClaimGraph(
        thesis_or_purpose="Brownfield redevelopment eases housing shortages faster than reclamation.",
        nodes=(
            ClaimNode(
                claim_id="c1",
                section_id="sec-1",
                claim_text="Public housing supply remains far below demand in Hong Kong.",
                rhetorical_move="argument",
                evidence_refs=(),
            ),
        ),
    )
    store.save_claim_graph(graph, actor="assistant")
    return store


def _tool_spec(name: str) -> Any:
    for spec in WRITER_TOOL_SPECS:
        if spec.name == name:
            return spec
    raise KeyError(name)


def _pending(
    action: str,
    *,
    payload: dict[str, Any] | None = None,
    preview: str = "Preview text",
) -> PendingAction:
    return PendingAction(
        tx_id=f"tx-{action}-123456",
        action=action,
        summary=f"Summary for {action}",
        diff_preview=preview,
        base_ir_sha256="",
        payload=dict(payload) if payload is not None else {"kind": action},
        created_at="2026-12-20T00:00:00+00:00",
    )


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, 4),
        ("", 4),
        (1, 1),
        (2, 2),
        (3, 3),
        (4, 4),
        ("stage 1", 1),
        ("phase 2", 2),
        ("drafting", 3),
        ("verify and revise", 4),
        ("１", 1),
        ("２", 2),
        ("３", 3),
        ("４", 4),
        ("階段一：改題目", 1),
        ("阶段二（资料）", 2),
        ("階段四 — 檢查", 4),
        ("階段一 - 改題目", 1),
        ("STAGE ２ — 資料", 2),
        ("階段1", 1),
        ("阶段1", 1),
        ("第1階段", 1),
        ("第一階段", 1),
        ("阶段一", 1),
        ("第 2 階段", 2),
        ("第二步", 2),
        ("第三步", 3),
        ("第4步", 4),
        ("一", 1),
        ("題目", 1),
        ("题目", 1),
        ("要求", 1),
        ("功課要求", 1),
        ("作業要求", 1),
        ("作业要求", 1),
        ("簡介", 1),
        ("简介", 1),
        ("語氣", 1),
        ("语气", 1),
        ("文風", 1),
        ("文风", 1),
        ("改題目", 1),
        ("改题目", 1),
        ("改要求", 1),
        ("改語氣", 1),
        ("改语气", 1),
        ("二", 2),
        ("資料", 2),
        ("资料", 2),
        ("文獻", 2),
        ("文献", 2),
        ("參考資料", 2),
        ("参考资料", 2),
        ("計劃", 2),
        ("计划", 2),
        ("大綱", 2),
        ("大纲", 2),
        ("結構", 2),
        ("结构", 2),
        ("論點", 2),
        ("论点", 2),
        ("搵料", 2),
        ("搵資料", 2),
        ("資料同計劃", 2),
        ("文獻同大綱", 2),
        ("重新計劃", 2),
        ("重新计划", 2),
        ("從頭計劃", 2),
        ("从头计划", 2),
        ("三", 3),
        ("寫作", 3),
        ("写作", 3),
        ("起草", 3),
        ("草稿", 3),
        ("初稿", 3),
        ("重寫", 3),
        ("重写", 3),
        ("再寫", 3),
        ("寫作單", 3),
        ("写作单", 3),
        ("草稿紙", 3),
        ("草稿纸", 3),
        ("四", 4),
        ("檢查", 4),
        ("检查", 4),
        ("修改", 4),
        ("潤色", 4),
        ("润色", 4),
        ("校對", 4),
        ("校对", 4),
        ("審閱", 4),
        ("审阅", 4),
        ("審核", 4),
        ("审核", 4),
        ("核對", 4),
        ("核对", 4),
        ("改文", 4),
        ("改下", 4),
        ("執下", 4),
        ("睇下", 4),
    ],
)
def test_parse_roll_forward_stage_hk_cantonese_and_simplified(raw: Any, expected: int) -> None:
    assert parse_roll_forward_stage(raw) == expected


@pytest.mark.parametrize(
    "blocked",
    [
        5,
        "5",
        "５",
        "五",
        "第5阶段",
        "第五階段",
        "階段5",
        "阶段五",
        "導出",
        "导出",
        "匯出",
        "汇出",
        "生成word",
        "生成 word",
        "最終",
        "最终",
        "完成",
        "歸檔",
        "归档",
        "封存",
        "提交",
        "交功課",
        "交功课",
        "出檔",
        "出档",
        "出word",
        "出 word",
        "階段六",
        "第0階段",
        "階段9",
        "第一二階段",
        "隨便亂打",
        "幫我直接搞掂",
        "階段一" + " " * 260,
        True,
    ],
)
def test_parse_roll_forward_stage_blocks_stage5_and_unrecognized_chinese(blocked: Any) -> None:
    with pytest.raises(RollForwardStageError):
        parse_roll_forward_stage(blocked)


@pytest.mark.parametrize(
    ("filename", "is_docx", "content", "expected_style"),
    [
        ("功課要求.md", False, "Please use APA 7th edition referencing throughout.", "apa7"),
        ("評分準則.txt", False, "All essays must follow Harvard referencing.", "harvard_ctr"),
        ("作业要求.md", False, "References must follow APA 7th edition format.", "apa7"),
        (
            "評核指引.docx",
            True,
            "Follow Harvard (Cite Them Right) referencing style.",
            "harvard_ctr",
        ),
    ],
)
def test_brief_detection_accepts_hk_traditional_and_simplified_filenames(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    filename: str,
    is_docx: bool,
    content: str,
    expected_style: str,
) -> None:
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    seq_id = "HKU2001-1"
    folder = work_dir(seq_id)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / filename
    if is_docx:
        target.write_bytes(_docx_bytes(content))
    else:
        target.write_text(content, encoding="utf-8")

    (folder / "個人筆記.md").write_text("Unrelated note mentioning APA 7th.", encoding="utf-8")
    outside = tmp_path / "outside-brief.md"
    outside.write_text("Outside APA 7th leak.", encoding="utf-8")
    (folder / "題目要求-link.md").symlink_to(outside)

    extracted = _brief_text_in_work_folder(seq_id)
    assert content in extracted
    assert "Unrelated note" not in extracted
    assert "Outside APA 7th leak" not in extracted

    detected = detect_brief_referencing_styles(seq_id)
    assert expected_style in detected["detected_styles"]


def test_contains_cjk_and_classify_student_seed() -> None:
    assert contains_cjk("香港房屋政策") is True
    assert contains_cjk("我覺得 housing supply is not enough 因為政府冇起夠樓 @S1") is True
    assert contains_cjk("简体中文笔记") is True
    assert contains_cjk("𨋢") is True
    assert contains_cjk("𡃁") is True
    assert contains_cjk("Housing supply remains tight across urban districts.") is False

    for text in (
        "香港政府應該加快重建棕地以增加公屋供應。",
        "我覺得政府應該起多啲公屋幫基層家庭 @S1",
        "我认为公共住房政策需要兼顾交通便利度。",
        "我覺得 housing supply is not enough 因為政府冇起夠樓 @S1",
        "This policy are good because 幫到好多市民",
        "This building lift is broken and 𨋢 is too slow for residents",
    ):
        assert classify_student_seed(text) == "bullet", text

    assert (
        classify_student_seed("Public housing lowers rent pressure for low-income families.")
        == "complete_sentence"
    )
    assert (
        classify_student_seed("the policy make rent lower for families without enough money")
        == "rough_sentence"
    )


def test_apply_micro_writing_sheet_all_cjk_and_chinglish_preserves_profile_and_anchors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _seed_store(tmp_path, monkeypatch, module="HKU3001")
    std = standard_profile()
    cjk_notes = [
        StudentSeedNote(
            note_id="n1",
            section_id="sec-1",
            kind="bullet",
            raw_text="我覺得 housing supply is not enough 因為政府冇起夠樓 [@S1, p. 4]",
            citation_ids=("S1",),
        ),
        StudentSeedNote(
            note_id="n2",
            section_id="sec-1",
            kind="bullet",
            raw_text="同時交通配套唔夠好會令基層打工仔通勤時間好長 [@S2, p. 9]",
            citation_ids=("S2",),
        ),
    ]

    profile, manuscript = apply_micro_writing_sheet(store, cjk_notes)
    assert profile.mode == std.mode
    assert profile.sentence_len_mean == std.sentence_len_mean
    assert profile.sentence_len_std == std.sentence_len_std
    assert profile.clause_depth_mean == std.clause_depth_mean
    assert profile.nominalization_rate == std.nominalization_rate
    assert profile.nominalization_rate > 0.0
    assert profile.long_word_rate == std.long_word_rate
    assert len(profile.sample_hashes) == 2
    assert len(profile.scrubbed_excerpts) == 2
    assert "housing supply" in profile.scrubbed_excerpts[0]
    assert [n.raw_text for n in manuscript.seed_notes] == [n.raw_text for n in cjk_notes]
    assert [n.citation_ids for n in manuscript.seed_notes] == [("S1",), ("S2",)]

    store2 = _seed_store(tmp_path / "second", monkeypatch, module="HKU3002")
    esl = esl_plain_profile()
    store2.save_profile(esl, actor="student")
    profile2, _ms2 = apply_micro_writing_sheet(store2, cjk_notes)
    assert profile2.mode == esl.mode
    assert profile2.sentence_len_mean == esl.sentence_len_mean
    assert profile2.nominalization_rate == esl.nominalization_rate
    assert profile2.long_word_rate == esl.long_word_rate
    assert len(profile2.sample_hashes) == 2
    assert len(profile2.scrubbed_excerpts) == 2


def test_apply_micro_writing_sheet_mixed_english_and_cantonese_calibrates_english_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    en_note = StudentSeedNote(
        note_id="en1",
        section_id="sec-1",
        kind="complete_sentence",
        raw_text=(
            "Targeted public housing investment reduces crowding in older districts while "
            "lowering monthly rent burdens for working families."
        ),
        citation_ids=(),
    )
    yue_note = StudentSeedNote(
        note_id="yue1",
        section_id="sec-1",
        kind="bullet",
        raw_text="政府仲要加快改劃棕地同改善巴士接駁 @S1",
        citation_ids=("S1",),
    )

    store_en = _seed_store(tmp_path / "en_only", monkeypatch, module="HKU3003")
    prof_en, _ms_en = apply_micro_writing_sheet(store_en, [en_note])

    store_mix = _seed_store(tmp_path / "mixed", monkeypatch, module="HKU3004")
    prof_mix, ms_mix = apply_micro_writing_sheet(store_mix, [en_note, yue_note])

    assert prof_mix.sentence_len_mean == prof_en.sentence_len_mean
    assert prof_mix.sentence_len_std == prof_en.sentence_len_std
    assert prof_mix.nominalization_rate == prof_en.nominalization_rate
    assert prof_mix.long_word_rate == prof_en.long_word_rate
    assert len(prof_mix.sample_hashes) == 2
    assert len(ms_mix.seed_notes) == 2
    assert ms_mix.seed_notes[1].citation_ids == ("S1",)

    assert "Chinese" in STUDENT_NOTE_INSTRUCTIONS
    assert "Cantonese" in STUDENT_NOTE_INSTRUCTIONS
    assert "mixed Chinglish" in STUDENT_NOTE_INSTRUCTIONS

    raw_en_only = compute_stylometric_profile([en_note.raw_text], mode="writing_sheet")
    assert prof_mix.sentence_len_mean == raw_en_only.sentence_len_mean


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("en", "en"),
        ("en-GB", "en"),
        ("en_US", "en"),
        ("English", "en"),
        ("英文", "en"),
        ("英語", "en"),
        ("英语", "en"),
        ("ｚｈ－ＨＫ", "zh-HK"),
        ("zh-HK", "zh-HK"),
        ("zh_hk", "zh-HK"),
        ("zh-Hant", "zh-HK"),
        ("zh-TW", "zh-HK"),
        ("zh_tw", "zh-HK"),
        ("traditional", "zh-HK"),
        ("Traditional Chinese", "zh-HK"),
        ("繁體", "zh-HK"),
        ("繁体", "zh-HK"),
        ("繁體中文", "zh-HK"),
        ("繁体中文", "zh-HK"),
        ("中文", "zh-HK"),
        ("yue", "yue"),
        ("yue-HK", "yue"),
        ("yue_hk", "yue"),
        ("Cantonese", "yue"),
        ("粵語", "yue"),
        ("粤语", "yue"),
        ("廣東話", "yue"),
        ("广东话", "yue"),
        ("香港廣東話", "yue"),
        ("zh-CN", "zh-CN"),
        ("zh_cn", "zh-CN"),
        ("zh-Hans", "zh-CN"),
        ("simplified", "zh-CN"),
        ("Simplified Chinese", "zh-CN"),
        ("簡體", "zh-CN"),
        ("简体", "zh-CN"),
        ("簡體中文", "zh-CN"),
        ("简体中文", "zh-CN"),
        ("普通话", "zh-CN"),
        ("普通話", "zh-CN"),
    ],
)
def test_normalize_ui_language_aliases(raw: str, expected: str) -> None:
    assert normalize_ui_language(raw, strict=True) == expected
    assert normalize_ui_language(raw, strict=False) == expected


@pytest.mark.parametrize(
    "bad",
    [None, "", "   ", "fr", "ja", "zh\nhk", "en" + " " * 260, 123, True, ["zh-HK"]],
)
def test_normalize_ui_language_invalid_handling(bad: Any) -> None:
    assert normalize_ui_language(bad, strict=False) == DEFAULT_UI_LANGUAGE
    with pytest.raises(ValueError) as exc_info:
        normalize_ui_language(bad, strict=True)
    msg = str(exc_info.value)
    for code in SUPPORTED_UI_LANGUAGES:
        assert code in msg


def test_ui_language_store_mcp_and_security_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ESSAY_WRITER_UI_LANGUAGE", raising=False)
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)

    src_text = (
        Path(__file__).resolve().parents[1] / "src/essay_writer/workspace/ui_language.py"
    ).read_text(encoding="utf-8")
    assert "setup.secrets" + ".json" not in src_text

    sys_spec = _tool_spec("essay_system")
    assert "set_language" in sys_spec.input_schema["properties"]["action"]["enum"]
    ui_lang_schema = sys_spec.input_schema["properties"]["ui_language"]
    assert ui_lang_schema["type"] == "string"
    assert set(ui_lang_schema) <= {"type", "description"}
    assert (
        isinstance(ui_lang_schema.get("description"), str) and ui_lang_schema["description"].strip()
    )

    record = canonical_record_path()
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(
        json.dumps({"app_path": "/example/app", "kb1_path": "/example/KB1", "openalex_key": False}),
        encoding="utf-8",
    )

    res_set = dispatch_writer_tool(
        "essay_system", {"action": "set_language", "ui_language": "廣東話"}
    )
    assert res_set.is_error is False
    assert res_set.structured_content is not None
    assert res_set.structured_content["data"]["ui_language"] == "yue"
    saved = json.loads(record.read_text(encoding="utf-8"))
    assert saved["app_path"] == "/example/app"
    assert saved["kb1_path"] == "/example/KB1"
    assert saved["openalex_key"] is False
    assert saved["ui_language"] == "yue"

    res_health = dispatch_writer_tool("essay_system", {"action": "health"})
    assert res_health.structured_content is not None
    assert res_health.structured_content["data"]["health"]["ui_language"] == "yue"

    monkeypatch.setenv("ESSAY_WRITER_UI_LANGUAGE", "簡體中文")
    assert load_ui_language() == "zh-CN"
    monkeypatch.setenv("ESSAY_WRITER_UI_LANGUAGE", "invalid-lang")
    assert load_ui_language() == "yue"
    monkeypatch.delenv("ESSAY_WRITER_UI_LANGUAGE", raising=False)

    for bad in ("", "   ", "klingon", 42, True):
        res_bad = dispatch_writer_tool(
            "essay_system", {"action": "set_language", "ui_language": bad}
        )
        assert res_bad.is_error is True
        assert res_bad.structured_content is not None
        assert res_bad.structured_content["error_code"] == "invalid-input"

    res_unk = dispatch_writer_tool("essay_system", {"action": "does_not_exist"})
    assert res_unk.is_error is True
    assert res_unk.structured_content is not None
    assert "set_language" in res_unk.structured_content["summary"]

    record.write_text("{not valid json", encoding="utf-8")
    assert load_ui_language() == "en"
    with pytest.raises(ValueError):
        save_ui_language("zh-HK")

    record.write_text(json.dumps(["not", "a", "dict"]), encoding="utf-8")
    assert load_ui_language() == "en"
    with pytest.raises(ValueError):
        save_ui_language("zh-HK")

    record.write_bytes(b"\xff\xfe\x00\x01")
    assert load_ui_language() == "en"

    record.write_text(
        json.dumps({"ui_language": "zh-HK", "pad": "x" * (MAX_SETUP_JSON_BYTES + 1)}),
        encoding="utf-8",
    )
    assert load_ui_language() == "en"
    with pytest.raises(ValueError):
        save_ui_language("zh-HK")

    record.write_text("[" * 2000 + "]" * 2000, encoding="utf-8")
    assert load_ui_language() == "en"
    with pytest.raises(ValueError):
        save_ui_language("zh-HK")

    record.unlink()
    outside = tmp_path / "outside-setup.json"
    outside.write_text(json.dumps({"ui_language": "zh-CN"}), encoding="utf-8")
    record.symlink_to(outside)
    assert load_ui_language() == "en"
    with pytest.raises(OSError):
        save_ui_language("zh-HK")
    res_sym = dispatch_writer_tool(
        "essay_system", {"action": "set_language", "ui_language": "zh-HK"}
    )
    assert res_sym.is_error is True
    assert res_sym.structured_content is not None
    assert res_sym.structured_content["error_code"] == "symlink-refused"

    record.unlink()
    real_dir = tmp_path / "real-setup-dir"
    real_dir.mkdir()
    orig_parent = record.parent
    for child in list(orig_parent.iterdir()):
        child.unlink()
    orig_parent.rmdir()
    orig_parent.symlink_to(real_dir)
    with pytest.raises(OSError):
        save_ui_language("zh-HK")

    rel_target = tmp_path / "rel-target"
    rel_target.mkdir()
    rel_link = tmp_path / "rel-link"
    rel_link.symlink_to(rel_target)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ESSAY_WRITER_ROOT", "rel-link")
    assert load_ui_language() == "en"
    with pytest.raises(OSError):
        save_ui_language("zh-HK")

    repo_record = Path(__file__).resolve().parents[1] / "src" / "essay_writer" / "setup.json"
    monkeypatch.setattr(
        "essay_writer.workspace.ui_language.canonical_record_path",
        lambda: repo_record,
    )
    with pytest.raises(RepoSaveRefused):
        save_ui_language("zh-HK")


def test_essay_setup_preserves_ui_language_in_canonical_and_mirror_records(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ESSAY_WRITER_UI_LANGUAGE", raising=False)
    monkeypatch.delenv("ESSAY_WRITER_ROOT", raising=False)
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setattr("essay_writer.workspace.paths.CLOUD_WORKSPACE", tmp_path / "no-cloud")

    install_root = tmp_path / "private-install"
    install_root.mkdir()
    os.chmod(install_root, 0o700)
    app_path = install_root / "store"
    kb1_path = install_root / "vault"

    res_set = dispatch_writer_tool(
        "essay_system", {"action": "set_language", "ui_language": "zh-HK"}
    )
    assert res_set.is_error is False
    canonical = fake_home / ".essay-writer" / "setup.json"
    assert json.loads(canonical.read_text(encoding="utf-8"))["ui_language"] == "zh-HK"

    preview = essay_setup(
        app_path=str(app_path),
        kb1_path=str(kb1_path),
        step="preview",
        acknowledge_skipped_searches=True,
    )
    assert preview["ok"] is True

    saved = essay_setup(
        app_path=str(app_path),
        kb1_path=str(kb1_path),
        step="save",
        acknowledge_skipped_searches=True,
    )
    assert saved["ok"] is True
    assert saved["wrote"] is True

    canonical_data = json.loads(canonical.read_text(encoding="utf-8"))
    mirror_path = install_root / "setup.json"
    assert mirror_path.is_file()
    mirror_data = json.loads(mirror_path.read_text(encoding="utf-8"))

    for payload in (canonical_data, mirror_data):
        assert payload["ui_language"] == "zh-HK"
        assert payload["app_path"] == str(app_path.resolve())
        assert payload["kb1"] == str(kb1_path.resolve())
    assert load_ui_language() == "zh-HK"


@pytest.mark.parametrize("lang", ["zh-HK", "yue", "zh-CN"])
def test_localized_popups_cover_all_actions_and_keep_ascii_consts(lang: str) -> None:
    checkpoint_actions = (
        "approve_plan",
        "writing_sheet_skip",
        "approve_draft",
        "delete_project",
        "delete_module",
        "restore_backup",
        "custom_action",
    )
    for action in checkpoint_actions:
        p = _pending(action)
        req_en = build_elicitation_request(p, ui_language="en")["params"]
        req_loc = build_elicitation_request(p, ui_language=lang)["params"]

        assert req_loc["mode"] == "form"
        if action != "custom_action":
            assert req_loc["message"] != req_en["message"]
            assert contains_cjk(req_loc["message"])
        else:
            p_empty = _pending(action, preview="")
            req_en_empty = build_elicitation_request(p_empty, ui_language="en")["params"]
            req_loc_empty = build_elicitation_request(p_empty, ui_language=lang)["params"]
            assert req_loc_empty["message"] != req_en_empty["message"]
            assert contains_cjk(req_loc_empty["message"])

        props = req_loc["requestedSchema"]["properties"]
        assert (
            props["decision"]["title"]
            != req_en["requestedSchema"]["properties"]["decision"]["title"]
        )
        assert contains_cjk(props["decision"]["title"])
        assert contains_cjk(props["decision"]["description"])
        assert contains_cjk(props["note"]["title"])
        assert contains_cjk(props["note"]["description"])
        one_of = props["decision"]["oneOf"]
        assert [item["const"] for item in one_of] == ["confirm", "discard"]
        assert all(contains_cjk(item["title"]) for item in one_of)

    for payload in (
        {
            "kind": "roll_forward",
            "parent_num": 1,
            "child_num": 2,
            "from_docx": True,
            "parent_archived": True,
        },
        {
            "kind": "roll_forward",
            "parent_num": 1,
            "child_num": 2,
            "from_docx": False,
            "parent_archived": False,
        },
        {
            "kind": "roll_forward",
            "parent_num": 1,
            "child_num": 2,
            "fresh_start": True,
            "target_stage": 1,
            "parent_archived": True,
        },
        {
            "kind": "roll_forward",
            "parent_num": 1,
            "child_num": 2,
            "fresh_start": True,
            "target_stage": 2,
            "parent_archived": True,
        },
    ):
        p = _pending("roll_forward", payload=payload)
        req_loc = build_elicitation_form_params(p, ui_language=lang).model_dump(
            by_alias=True, exclude_none=True
        )
        assert contains_cjk(req_loc["message"])
        props = req_loc["requestedSchema"]["properties"]
        assert [item["const"] for item in props["decision"]["oneOf"]] == ["confirm", "discard"]
        assert all(contains_cjk(item["title"]) for item in props["decision"]["oneOf"])
        assert contains_cjk(props["other_stage"]["title"])
        assert contains_cjk(props["other_stage"]["description"])

    for fresh in (False, True):
        p = _pending(
            "reopen_module_roll_forward",
            payload={"module": "HKU4001", "parent_num": 1, "child_num": 2, "fresh_start": fresh},
        )
        req_loc = build_elicitation_request(p, ui_language=lang)["params"]
        assert contains_cjk(req_loc["message"])
        props = req_loc["requestedSchema"]["properties"]
        assert [item["const"] for item in props["decision"]["oneOf"]] == ["confirm", "discard"]
        assert all(contains_cjk(item["title"]) for item in props["decision"]["oneOf"])
        assert contains_cjk(props["other_stage"]["title"])
        assert contains_cjk(props["other_stage"]["description"])

    p_tampered = _pending(
        "roll_forward",
        payload={"parent_num": 1, "child_num": 2, "fresh_start": "false", "target_stage": 2},
    )
    req_tampered = build_elicitation_request(p_tampered, ui_language=lang)["params"]
    assert "4" in req_tampered["requestedSchema"]["properties"]["decision"]["oneOf"][0]["title"]

    for bad_stage in (True, 1.0):
        p_bad_stage = _pending(
            "roll_forward",
            payload={
                "parent_num": 1,
                "child_num": 2,
                "fresh_start": True,
                "target_stage": bad_stage,
            },
        )
        req_bad_stage = build_elicitation_request(p_bad_stage, ui_language=lang)["params"]
        assert (
            "2" in req_bad_stage["requestedSchema"]["properties"]["decision"]["oneOf"][0]["title"]
        )


def test_popup_defaults_from_persisted_ui_language_and_invalid_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ESSAY_WRITER_UI_LANGUAGE", raising=False)
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    save_ui_language("yue")

    pending = _pending("approve_plan")
    req_auto = build_elicitation_request(pending)["params"]
    assert contains_cjk(req_auto["message"])

    prompt = build_confirmation_prompt(pending, {"elicitation": {"form": {}}})
    assert contains_cjk(prompt["elicitation"]["params"]["message"])

    mrtr = build_mrtr_input_required(pending)
    assert contains_cjk(mrtr.input_requests["confirm"].params.message)

    req_invalid = build_elicitation_request(pending, ui_language="klingon")["params"]
    assert req_invalid["message"].startswith("Checkpoint 1 — Approve Essay Plan")
    assert req_invalid["requestedSchema"]["properties"]["decision"]["title"] == "Plan approval"


def test_prompts_include_hk_chinese_cantonese_guidance_and_stay_under_budget() -> None:
    instructions = vnext_instructions()
    assert len(instructions.encode("utf-8")) < 6_000
    assert "Traditional" in instructions
    assert "Cantonese" in instructions
    assert "set_language" in instructions
    assert "重做" in instructions
    assert "再做過" in instructions

    skill = prompt_text("vnext/antigravity_skill.md", "rules")
    assert "Traditional Chinese" in skill
    assert "Hong Kong Cantonese" in skill
    assert "Simplified Chinese" in skill
    assert "set_language" in skill
    assert "重做" in skill
    assert "再做過" in skill
    assert "由頭做過" in skill


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("stage 2 重做大綱", 2),
        ("stage2", 2),
        ("第 2 步搵料", 2),
        ("3. 寫作", 3),
        ("2) 計劃", 2),
        ("1、題目", 1),
        ("階段3、起草", 3),
        ("階段二「計劃」", 2),
        ("階段1【題目】", 1),
        ("想改返第一階段", 1),
        ("改返 stage 1", 1),
        ("去階段4", 4),
        ("返去階段2", 2),
        ("幫我轉去階段3", 3),
        ("「階段 1」", 1),
        ("“阶段 2”", 2),
        ("『第 3 步』", 3),
        ("‘stage 4’", 4),
        ("題目及語氣", 1),
        ("題目同語氣", 1),
        ("题目与语气", 1),
        ("資料與計劃", 2),
        ("资料与计划", 2),
        ("檢查與修改", 4),
        ("檢查同修改", 4),
        ("检查与修改", 4),
        ("重寫草稿", 3),
        ("重做大綱", 2),
        ("搵多啲資料", 2),
        ("找多点资料", 2),
        ("執下初稿", 4),
        ("執下草稿", 4),
        ("修改初稿", 4),
        ("檢查草稿", 4),
        ("改下草稿", 4),
        ("改初稿", 4),
        ("改草稿", 4),
        ("改返初稿", 4),
        ("麻煩你執下初稿", 4),
        ("麻煩你修改", 4),
        ("我想要修改", 4),
        ("請幫我修改", 4),
        ("我要修改", 4),
        ("重寫初稿", 3),
        ("重做草稿", 3),
        ("寫初稿", 3),
        ("再寫初稿", 3),
        ("起草", 3),
        ("修改大綱", 2),
        ("階段1改題目", 1),
        ("第1階段改題目", 1),
        ("第 4 步執下", 4),
        ("phase 3 重寫初稿", 3),
        ("stage 1 - check word limit", 1),
        ("stage 4 - final check", 4),
        ("stage 4 - final review", 4),
        ("stage 4 - check final draft", 4),
        ("stage 4 - check completed citations", 4),
        ("stage 2 - done research", 2),
        ("stage 1 - complete the brief", 1),
        ("stage 1 - 5 pages", 1),
        ("stage 1 - 5 minutes", 1),
        ("stage 1 - 5 items", 1),
        ("stage 1 - 5 marks", 1),
        ("stage 1 - 2000 words", 1),
        ("stage 4 - check word usage", 4),
        ("stage 4 - word limit", 4),
        ("stage 4 - word-count", 4),
        ("stage 2 (2026)", 2),
        ("4 - 最後檢查", 4),
        ("4 - 最後，檢查", 4),
        ("4 - 最後的檢查", 4),
        ("4 - 最後改文", 4),
        ("4 - 最後修改", 4),
        ("4 - 最後核對", 4),
    ],
)
def test_parse_roll_forward_stage_hk_phrases_quotes_delimiters_and_nav_verbs(
    raw: str, expected: int
) -> None:
    assert parse_roll_forward_stage(raw) == expected


@pytest.mark.parametrize(
    "s5_input",
    [
        "想直接出 word",
        "直接導出",
        "直接交功課",
        "跳去第5階段",
        "出final",
        "5. 導出",
        "stage5",
        "phase5",
        "完稿",
        "定稿",
        "4 - 直接出word",
        "4 - word",
        "4 - 輸出",
        "4 - 最後",
        "4 - 出 pdf",
        "4 - 出docx",
        "4 - 完 稿",
        "4 - 導 出",
        "4 - 輸 出",
        "4 - 完 成",
        "4 - 交 稿",
        "4 - 最 後",
        "4 - 成 品",
        "4 - 提 交",
        "4 - 交稿",
        "4 - 成品",
        "4 - finish",
        "4 - finalize",
        "4 - exporting",
        "4 - deliver",
        "階段4 - exporting",
        "stage 4 - finalize",
        "stage 4 - final",
        "stage 4. final",
        "stage 4、final",
        "stage 4. done",
        "stage 4 - final.",
        'stage 4 - "final."',
        "stage 4 - 「final。」",
        "stage 4 - (word.)",
        "stage 4 - final!",
        "stage 4 - word!",
        "stage 4.word",
        "stage 4、word",
        "stage 4: done",
        "stage 4: complete",
        "階段4: 直接出word",
        "階段1(跳去階段5)",
        "2 - 直接交功課",
        "階段3：直接完成",
        "1-5",
        "2-5",
        "1-4 跳去第5階段",
        "stage 1 -> 5",
        "stage 1 -> (5)",
        "stage 1 - go to 5",
        "stage 1 - back to 5",
        "stage 1 - return to 5",
        "stage 1 - switch to 5",
        "stage 1 - - - - - - - 5",
        "stage 1 - 轉到 5",
        "stage 1 - 轉 到 5",
        "stage 1 - 回到 5",
        "stage 1 - 回 到 5",
        "stage 1 - 跳 去 5",
        'stage 1 - "5"',
        "stage 1 - “5”",
        "1 → 5",
        "1 => 5",
        "1 -- 5",
        "1..5",
        "stage 1:5",
        "1:5",
        "1 或 5",
        "1 [5]",
        "階段1：5",
        "階段1「5」",
        "階段1【5】",
        "階段1去5",
        "第1階段 5",
        "stage 1 then 5",
        "stage 1 to 5",
        "1 & 5",
        "1&5",
        "stage 1 (5)",
        "階段1(5)",
        "1.5",
        "1，5",
        "1, 5",
    ],
)
def test_parse_roll_forward_stage_refuses_stage5_intent_with_specific_message(
    s5_input: str,
) -> None:
    with pytest.raises(RollForwardStageError) as exc_info:
        parse_roll_forward_stage(s5_input)
    assert "final Word export" in exc_info.value.message
    assert "Stage 4" in exc_info.value.message


@pytest.mark.parametrize(
    "invalid",
    [
        "1-4",
        "1 to 4",
        "1.2",
        "1..2",
        "1 或 2",
        "stage 1 - 6",
        "階段1-3",
        "第一至四階段",
        "題目與大綱",
        "資料與草稿",
        "「」",
        '""',
        "重新",
        "1、2",
        "階段1及階段2",
        "階段一二",
        "3 apples",
        "4 is hard",
        "stage 4 is hard",
        "stage 1 - 階 段 2",
        "第一階段好難",
        "第1階段有咩要做",
        "第1階段 5頁",
    ],
)
def test_parse_roll_forward_stage_rejects_ranges_cross_stage_and_empty_quotes(
    invalid: str,
) -> None:
    with pytest.raises(RollForwardStageError) as exc_info:
        parse_roll_forward_stage(invalid)
    assert "final Word export" not in exc_info.value.message


@pytest.mark.parametrize(
    ("text", "expected_styles"),
    [
        ("請使用APA 7th格式", ["apa7"]),
        ("用APA7格式", ["apa7"]),
        ("必須用Harvard引用", ["harvard_ctr"]),
        ("跟Cite Them Right格式", ["harvard_ctr"]),
        ("採用UNSW Harvard", ["harvard_au"]),
        ("採用Australian Harvard格式", ["harvard_au"]),
        ("參考文獻請使用APA第7版格式。", ["apa7"]),
        ("請使用APA（第7版）格式。", ["apa7"]),
        ("請使用APA（第七版）格式。", ["apa7"]),
        ("請使用APA(第7版)格式。", ["apa7"]),
        ("請使用APA第７版格式。", ["apa7"]),
        ("請使用APA (7th ed.)格式。", ["apa7"]),
        ("請使用APA風格", ["apa7"]),
        ("引用格式：APA", ["apa7"]),
        ("使用哈佛引用格式", ["harvard_ctr"]),
        ("採用澳洲哈佛格式", ["harvard_au"]),
        ("採用新南威爾士哈佛格式", ["harvard_au"]),
        ("請使用MLA格式", ["MLA"]),
        ("本課程須使用IEEE引用格式", ["IEEE"]),
        ("請使用IEEE引用標準", ["IEEE"]),
        ("本論文必須按照APA 7th標準引用。", ["apa7"]),
        ("請採用Chicago第17版格式", ["Chicago"]),
        ("參考文獻\nHarvard, J. (2020). Book.\n評分準則\n請使用 APA 7th 格式。", ["apa7"]),
        ("參考文獻\nHarvard, J. (2020). Book.\n請使用 APA 7th 格式。", ["apa7"]),
        ("參考文獻\nHarvard, J. (2020). Book.\n- 請使用 APA 7th 格式。", ["apa7"]),
        ("參考文獻\nHarvard, J. (2020). Book.\n1. 請使用 APA 7th 格式。", ["apa7"]),
        ("參考文獻\nHarvard, J. (2020). Book.\n- Please use APA 7th format.", ["apa7"]),
        ("報告須引用哈佛的資料，並使用 APA 第7版格式。", ["apa7"]),
    ],
)
def test_referencing_detect_cjk_touching_ascii_editions_and_labels(
    text: str, expected_styles: list[str]
) -> None:
    res = detect_referencing_styles(text)
    assert res["detected_styles"] == expected_styles


@pytest.mark.parametrize(
    ("text", "expected_mismatch"),
    [
        ("本功課須採用APA第6版格式。", "APA 6th"),
        ("請使用APA第六版格式。", "APA 6th"),
        ("請使用APA (6th ed.)格式。", "APA 6th"),
        ("請使用APA（6th ed.）格式。", "APA 6th"),
        ("請使用APA格式（第6版）。", "APA 6th"),
    ],
)
def test_referencing_detect_chinese_and_parenthesized_apa_edition_mismatch(
    text: str, expected_mismatch: str
) -> None:
    res = detect_referencing_styles(text)
    assert res["edition_mismatch"] == expected_mismatch


def test_referencing_detect_chinese_negation_choice_hk_unis_and_negative_controls() -> None:
    for non_style in (
        "This creates apathy among readers.",
        "An unharvarded draft style.",
        "harvard_style = true",
        "my_harvard notes",
        "他從哈佛大學畢業。",
        "請參考哈佛商學院及哈佛商業評論的案例。",
        "本課程討論 IEEE 802.11 標準。",
        "本課程討論 IEEE 標準。",
        "本課程探討建築風格與歷史。",
        "我跟哈佛教授學習。",
        "他用哈佛的案例。",
        "這篇文章引用哈佛的資料。",
        "本文引用哈佛的理論。",
        "報告格式須提及哈佛。",
        "請以PDF格式提交關於IEEE的論文。",
        "請以Word格式分析APA。",
        "請使用APA第十十版格式。",
        "請勿使用 APA 7th。",
        "唔好使用 APA 或 Harvard 格式。",
        "切勿使用 APA 第七版或 Harvard 格式。",
    ):
        assert detect_referencing_styles(non_style)["detected_styles"] == [], non_style

    coord_two = detect_referencing_styles("請使用APA或Harvard格式。")
    assert set(coord_two["detected_styles"]) == {"apa7", "harvard_ctr"}
    assert coord_two["choice_required"] is True
    assert coord_two["style_conflict"] is False

    coord_three = detect_referencing_styles("請使用APA、MLA或Harvard格式。")
    assert set(coord_three["detected_styles"]) == {"apa7", "MLA", "harvard_ctr"}
    assert coord_three["choice_required"] is True
    assert coord_three["style_conflict"] is False

    harvard_masked_offset = detect_referencing_styles(
        "Harvard University APA格式 requires a Harvard格式"
    )
    assert set(harvard_masked_offset["detected_styles"]) == {"apa7", "harvard_ctr"}

    choice_can_use = detect_referencing_styles("可以使用 APA 和 Harvard 格式")
    assert choice_can_use["choice_required"] is True
    assert choice_can_use["style_conflict"] is False

    assert detect_referencing_styles("支咪 APA 7th。")["detected_styles"] == ["apa7"]

    neg = detect_referencing_styles("切勿使用 APA 7th 格式，必須使用 Harvard 格式。")
    assert neg["detected_styles"] == ["harvard_ctr"]
    assert neg["style_conflict"] is False

    choice = detect_referencing_styles("同學可使用 Harvard 或 APA 7th 格式。")
    assert choice["choice_required"] is True
    assert choice["style_conflict"] is False

    choice_but = detect_referencing_styles("同學可使用 Harvard，但亦可使用 APA 7th。")
    assert choice_but["choice_required"] is True
    assert choice_but["style_conflict"] is False

    choice_both = detect_referencing_styles("Harvard 和 APA 7th 均可接受。")
    assert choice_both["choice_required"] is True
    assert choice_both["style_conflict"] is False

    conflict = detect_referencing_styles("報告或論文須使用 APA 7th，並須使用 Harvard。")
    assert conflict["choice_required"] is True
    assert conflict["style_conflict"] is True

    for hk_uni in ("香港大學", "香港中文大学", "香港都會大學"):
        res_uni = detect_referencing_styles(
            f"University of Sydney\n參考\n{hk_uni}\nPlease use Harvard referencing."
        )
        assert res_uni["detected_styles"] == ["harvard_ctr"], hk_uni

    for heading in ("參考文獻", "参考文献", "參考書目", "閱讀書目", "指定閱讀"):
        res_hdr = detect_referencing_styles(
            f"功課要求：請使用 APA 7th 格式。\n\n{heading}\nHarvard, J. (2020). Example book."
        )
        assert res_hdr["detected_styles"] == ["apa7"], heading
        assert res_hdr["style_conflict"] is False


@pytest.mark.parametrize(
    "filename",
    [
        "essay_guidelines.md",
        "course_specification.md",
        "module_instructions.txt",
        "essay_requirements.md",
        "course_outline.md",
        "marking_criteria.md",
        "提交須知.md",
        "格式规范.txt",
        "引用體例.md",
        "課程簡介.md",
        "細則.md",
        "注意事項.txt",
        "課綱.md",
        "計分方式.md",
        "習作.md",
        "課業.md",
        "專題研習.md",
        "期末報告要求.md",
        "期末论文指引.md",
    ],
)
def test_brief_detection_accepts_hk_moodle_canvas_filename_categories(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, filename: str
) -> None:
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    seq_id = "HKU2002-1"
    folder = work_dir(seq_id)
    folder.mkdir(parents=True, exist_ok=True)
    content = "請使用APA 7th格式。"
    (folder / filename).write_text(content, encoding="utf-8")
    (folder / "課堂筆記.md").write_text("Unrelated lecture note APA 6th.", encoding="utf-8")
    (folder / "requirements.txt").write_text("Unrelated dep APA 6th.", encoding="utf-8")
    (folder / "draft_outline.md").write_text("Unrelated draft APA 6th.", encoding="utf-8")
    (folder / "my_outline.md").write_text("Unrelated my outline APA 6th.", encoding="utf-8")
    (folder / "公司簡介.md").write_text("Unrelated company profile APA 6th.", encoding="utf-8")
    (folder / "作者簡介.md").write_text("Unrelated author bio APA 6th.", encoding="utf-8")
    (folder / "inspection_report.md").write_text("Unrelated inspection APA 6th.", encoding="utf-8")
    (folder / "bookmarking.md").write_text("Unrelated bookmarking APA 6th.", encoding="utf-8")
    (folder / "期末論文.md").write_text("Unrelated student thesis APA 6th.", encoding="utf-8")
    (folder / "期末報告.md").write_text("Unrelated student report APA 6th.", encoding="utf-8")

    extracted = _brief_text_in_work_folder(seq_id)
    assert content in extracted
    assert "Unrelated" not in extracted


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("zh", "zh-HK"),
        ("zh-Hant-HK", "zh-HK"),
        ("zh-Hant-TW", "zh-HK"),
        ("zh-Hant-MO", "zh-HK"),
        ("zh-Hans-CN", "zh-CN"),
        ("zh-Hans-SG", "zh-CN"),
        ("zh-yue", "yue"),
        ("zh-yue-HK", "yue"),
        ("yue-Hant-HK", "yue"),
        ("zh_HK.UTF-8", "zh-HK"),
        ("zh-CN.UTF-8", "zh-CN"),
        ("zh_HK.utf8@euro", "zh-HK"),
        ("en-HK", "en"),
        ("en-AU", "en"),
        ("en-NZ", "en"),
        ("en-CA", "en"),
        ("en-Latn-HK", "en"),
        ("香港中文", "zh-HK"),
        ("廣府話", "yue"),
        ("繁體中文（香港）", "zh-HK"),
        ("粵語（香港）", "yue"),
        ("简体中文（新加坡）", "zh-CN"),
        ("中文（中國）", "zh-CN"),
        ("中文（新加坡）", "zh-CN"),
        ("zh (cn)", "zh-CN"),
        ("zh (中國)", "zh-CN"),
        ("中文（香港）", "zh-HK"),
        ("zh-HK(hk)", "zh-HK"),
        ("en-GB(uk)", "en"),
        ("en-IE(ie)", "en"),
        ("en-IN(in)", "en"),
        ("en-ZA(za)", "en"),
        ("zh-Hant-TW(tw)", "zh-HK"),
    ],
)
def test_normalize_ui_language_bcp47_posix_and_region_qualifiers(raw: str, expected: str) -> None:
    assert normalize_ui_language(raw, strict=True) == expected
    assert normalize_ui_language(raw, strict=False) == expected


@pytest.mark.parametrize(
    "bad",
    [
        "xx",
        "en-bad-very-weird-12345",
        "zh-ZZ",
        "zh-Hant-ZZ",
        "en-ZZ",
        "zh-HK.",
        "zh-HK.foobar",
        "en@nonsense",
        "en-AU.invalid@evil",
        "zh--HK",
        "--zh__HK--",
        "en- -US",
        "zh-HK-extra",
        "zh-Hant-Hans",
        "繁體中文（火星）",
        "繁體中文（au）",
        "繁體中文（中國）",
        "繁體中文（新加坡）",
        "简体中文（香港）",
        "简体中文（台灣）",
        "zh  (cn)",
        "zh (au)",
        "zh-HK(au)",
        "zh-CN(hk)",
        "en-GB(cn)",
    ],
)
def test_normalize_ui_language_rejects_unknown_bcp47_tags(bad: str) -> None:
    assert normalize_ui_language(bad, strict=False) == DEFAULT_UI_LANGUAGE
    with pytest.raises(ValueError):
        normalize_ui_language(bad, strict=True)


def test_save_ui_language_syncs_safe_beside_mirror_and_skips_unsafe_mirrors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ESSAY_WRITER_UI_LANGUAGE", raising=False)
    monkeypatch.delenv("ESSAY_WRITER_ROOT", raising=False)
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setattr("essay_writer.workspace.paths.CLOUD_WORKSPACE", tmp_path / "no-cloud")

    install_root = tmp_path / "private-install"
    install_root.mkdir()
    os.chmod(install_root, 0o700)
    app_path = install_root / "store"
    kb1_path = install_root / "vault"

    essay_setup(
        app_path=str(app_path),
        kb1_path=str(kb1_path),
        step="preview",
        acknowledge_skipped_searches=True,
    )
    essay_setup(
        app_path=str(app_path),
        kb1_path=str(kb1_path),
        step="save",
        acknowledge_skipped_searches=True,
    )
    canonical = fake_home / ".essay-writer" / "setup.json"
    mirror = install_root / "setup.json"
    assert mirror.is_file()

    assert save_ui_language("yue") == "yue"
    canonical_data = json.loads(canonical.read_text(encoding="utf-8"))
    mirror_data = json.loads(mirror.read_text(encoding="utf-8"))
    assert canonical_data["ui_language"] == "yue"
    assert mirror_data["ui_language"] == "yue"
    assert mirror_data["app_path"] == str(app_path.resolve())
    assert mirror_data["kb1"] == str(kb1_path.resolve())

    outside = tmp_path / "outside.json"
    outside.write_text(json.dumps({"ui_language": "en"}), encoding="utf-8")
    mirror.unlink()
    mirror.symlink_to(outside)
    assert save_ui_language("zh-CN") == "zh-CN"
    assert json.loads(canonical.read_text(encoding="utf-8"))["ui_language"] == "zh-CN"
    assert json.loads(outside.read_text(encoding="utf-8"))["ui_language"] == "en"

    mirror.unlink()
    mirror.write_text("{corrupt", encoding="utf-8")
    assert save_ui_language("zh-HK") == "zh-HK"
    assert json.loads(canonical.read_text(encoding="utf-8"))["ui_language"] == "zh-HK"
    assert mirror.read_text(encoding="utf-8") == "{corrupt"

    canonical_data["app_path"] = "~nosuchuser_xyz/app"
    canonical.write_text(json.dumps(canonical_data), encoding="utf-8")
    assert save_ui_language("yue") == "yue"
    assert json.loads(canonical.read_text(encoding="utf-8"))["ui_language"] == "yue"
    assert beside_mirror_record_path(canonical, {"app_path": "~nosuchuser_xyz/app"}) is None
    assert beside_mirror_record_path(canonical, {"app_path": "relative/app"}) is None
    updated, mirrored = update_setup_secrets(
        lambda cur: {**cur, "OPENALEX_API_KEY": "example-key"},
        record_path=canonical,
    )
    assert updated["OPENALEX_API_KEY"] == "example-key"
    assert mirrored is False


def test_hk_updated_regexes_stay_linear_under_adversarial_inputs() -> None:
    payloads = [
        " " * 20000 + "x",
        " " * 20000,
        ":" * 20000 + "!",
        "|" * 20000 + "!",
        "stage" + " " * 20000 + "1",
        "第" + " " * 20000 + "階段",
        "APA" + " " * 20000 + "格式",
        "APA" + "一" * 20000,
        "APA第" + "一" * 20000,
        "AGLC" + "1" * 20000 + "x",
        "。" * 20000,
        "Harvard " * 2500 + "University",
        "切勿" + " " * 20000 + "APA",
        "zh" + "-Hant" * 4000,
    ]
    checked = 0
    for mod in (rf_mod, ref_detect, ui_lang_mod):
        for name, val in vars(mod).items():
            if not hasattr(val, "search") or not hasattr(val, "pattern"):
                continue
            checked += 1
            for sample in payloads:
                started = time.process_time()
                val.search(sample)
                assert time.process_time() - started < 0.5, f"Slow regex: {name}"
    assert checked >= 20
    started = time.process_time()
    detect_referencing_styles("哈佛" * 10000)
    assert time.process_time() - started < 0.5
    started = time.process_time()
    with pytest.raises(RollForwardStageError):
        parse_roll_forward_stage("stage 1 " + "- " * 20000 + "5")
    with pytest.raises(RollForwardStageError):
        rf_mod._validate_stage_tail("", "- " * 20000 + "5", require_delim=False)
    assert time.process_time() - started < 0.5
