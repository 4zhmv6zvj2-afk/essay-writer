"""Tests for Hong Kong Traditional Chinese, Cantonese, and Simplified Chinese Case A UX."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest
from docx import Document
from helpers import setup_workspace

from essay_writer.brief.assignment_gate import (
    _brief_text_in_work_folder,
    detect_brief_referencing_styles,
)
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
from essay_writer.engine.fsm import STUDENT_NOTE_INSTRUCTIONS, apply_micro_writing_sheet
from essay_writer.engine.roll_forward import RollForwardStageError, parse_roll_forward_stage
from essay_writer.mcp.confirm_mw import (
    build_confirmation_prompt,
    build_elicitation_form_params,
    build_elicitation_request,
    build_mrtr_input_required,
)
from essay_writer.mcp.schemas import WRITER_TOOL_SPECS, vnext_instructions
from essay_writer.mcp.server_vnext import dispatch_writer_tool
from essay_writer.prompt_loader import text as prompt_text
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.workspace.durable import RepoSaveRefused
from essay_writer.workspace.paths import work_dir
from essay_writer.workspace.setup_store import canonical_record_path
from essay_writer.workspace.ui_language import (
    DEFAULT_UI_LANGUAGE,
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
    action: str, *, payload: dict[str, Any] | None = None, preview: str = "Preview text"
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


# ---------------------------------------------------------------------------
# 1. Chinese / Traditional / Cantonese / Full-width Stage Parser
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        # Existing English / numeric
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
        # Full-width digits & punctuation
        ("１", 1),
        ("２", 2),
        ("３", 3),
        ("４", 4),
        ("階段一：改題目", 1),
        ("阶段二（资料）", 2),
        ("階段四 — 檢查", 4),
        ("階段一 - 改題目", 1),
        ("STAGE ２ — 資料", 2),
        # Chinese stage prefixes / numerals
        ("階段1", 1),
        ("阶段1", 1),
        ("第1階段", 1),
        ("第一階段", 1),
        ("阶段一", 1),
        ("第 2 階段", 2),
        ("第二步", 2),
        ("第三步", 3),
        ("第4步", 4),
        # Stage 1 aliases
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
        # Stage 2 aliases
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
        # Stage 3 aliases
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
        # Stage 4 aliases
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
        True,
    ],
)
def test_parse_roll_forward_stage_blocks_stage5_and_unrecognized_chinese(blocked: Any) -> None:
    with pytest.raises(RollForwardStageError):
        parse_roll_forward_stage(blocked)


# ---------------------------------------------------------------------------
# 2. HK Traditional + Simplified Brief / Rubric Auto-Detection
# ---------------------------------------------------------------------------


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

    # Unrelated Chinese note and symlinked brief must be ignored.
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


# ---------------------------------------------------------------------------
# 3. Micro Writing Sheet CJK / Cantonese / HK Chinglish Handling
# ---------------------------------------------------------------------------


def test_contains_cjk_and_classify_student_seed() -> None:
    assert contains_cjk("香港房屋政策") is True
    assert contains_cjk("我覺得 housing supply is not enough 因為政府冇起夠樓 @S1") is True
    assert contains_cjk("简体中文笔记") is True
    assert contains_cjk("Housing supply remains tight across urban districts.") is False

    # Pure Traditional, Cantonese, Simplified, and mixed Chinglish (with English finite verbs) -> bullet
    for text in (
        "香港政府應該加快重建棕地以增加公屋供應。",
        "我覺得政府應該起多啲公屋幫基層家庭 @S1",
        "我认为公共住房政策需要兼顾交通便利度。",
        "我覺得 housing supply is not enough 因為政府冇起夠樓 @S1",
        "This policy are good because 幫到好多市民",
    ):
        assert classify_student_seed(text) == "bullet", text

    # English seeds stay unaffected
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

    # Existing profile (e.g., esl_plain) is preserved verbatim on all-CJK re-import.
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

    # Sanity check STUDENT_NOTE_INSTRUCTIONS mentions Chinese, Cantonese, and mixed Chinglish.
    assert "Chinese" in STUDENT_NOTE_INSTRUCTIONS
    assert "Cantonese" in STUDENT_NOTE_INSTRUCTIONS
    assert "mixed Chinglish" in STUDENT_NOTE_INSTRUCTIONS

    # Confirm compute_stylometric_profile was not called with the Cantonese note text in mixed mode.
    raw_en_only = compute_stylometric_profile([en_note.raw_text], mode="writing_sheet")
    assert prof_mix.sentence_len_mean == raw_en_only.sentence_len_mean


# ---------------------------------------------------------------------------
# 4. ui_language Store + essay_system(action="set_language" / "health")
# ---------------------------------------------------------------------------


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


@pytest.mark.parametrize("bad", [None, "", "   ", "fr", "ja", "zh\nhk", 123, True, ["zh-HK"]])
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

    # Single-owner hygiene: ui_language.py must not reference the secrets filename literal.
    src_text = (
        Path(__file__).resolve().parents[1] / "src/essay_writer/workspace/ui_language.py"
    ).read_text(encoding="utf-8")
    assert "setup.secrets" + ".json" not in src_text

    # Schema exposes set_language and ui_language.
    sys_spec = _tool_spec("essay_system")
    assert "set_language" in sys_spec.input_schema["properties"]["action"]["enum"]
    assert sys_spec.input_schema["properties"]["ui_language"] == {"type": "string"}

    # Seed existing setup.json keys and confirm save_ui_language preserves them.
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

    # health reports persisted ui_language.
    res_health = dispatch_writer_tool("essay_system", {"action": "health"})
    assert res_health.structured_content is not None
    assert res_health.structured_content["data"]["health"]["ui_language"] == "yue"

    # Env override takes precedence when valid; invalid env value falls back to saved setup.
    monkeypatch.setenv("ESSAY_WRITER_UI_LANGUAGE", "簡體中文")
    assert load_ui_language() == "zh-CN"
    monkeypatch.setenv("ESSAY_WRITER_UI_LANGUAGE", "invalid-lang")
    assert load_ui_language() == "yue"
    monkeypatch.delenv("ESSAY_WRITER_UI_LANGUAGE", raising=False)

    # Invalid / empty / non-string via MCP refused cleanly as invalid-input.
    for bad in ("", "   ", "klingon", 42, True):
        res_bad = dispatch_writer_tool(
            "essay_system", {"action": "set_language", "ui_language": bad}
        )
        assert res_bad.is_error is True
        assert res_bad.structured_content is not None
        assert res_bad.structured_content["error_code"] == "invalid-input"

    # Unknown action lists set_language.
    res_unk = dispatch_writer_tool("essay_system", {"action": "does_not_exist"})
    assert res_unk.is_error is True
    assert res_unk.structured_content is not None
    assert "set_language" in res_unk.structured_content["summary"]

    # Corrupt JSON / non-dict / bad UTF-8: load falls back to "en", save refuses to wipe.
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

    # Symlinked setup.json refused on save and ignored on load.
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

    # Symlinked parent directory refused on save.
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

    # Repo checkout write refused.
    repo_record = Path(__file__).resolve().parents[1] / "src" / "essay_writer" / "setup.json"
    monkeypatch.setattr(
        "essay_writer.workspace.ui_language.canonical_record_path",
        lambda: repo_record,
    )
    with pytest.raises(RepoSaveRefused):
        save_ui_language("zh-HK")


# ---------------------------------------------------------------------------
# 5. Localized Native MCP Form Elicitation Popups
# ---------------------------------------------------------------------------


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

    # roll_forward: normal + fresh_start Stage 1 + fresh_start Stage 2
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

    # reopen_module_roll_forward: normal + fresh_start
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

    # Tampered fresh_start="false" treated as normal roll-forward (Stage 4), bool target_stage=True -> Stage 2.
    p_tampered = _pending(
        "roll_forward",
        payload={"parent_num": 1, "child_num": 2, "fresh_start": "false", "target_stage": 2},
    )
    req_tampered = build_elicitation_request(p_tampered, ui_language=lang)["params"]
    assert "4" in req_tampered["requestedSchema"]["properties"]["decision"]["oneOf"][0]["title"]

    p_bool_stage = _pending(
        "roll_forward",
        payload={"parent_num": 1, "child_num": 2, "fresh_start": True, "target_stage": True},
    )
    req_bool_stage = build_elicitation_request(p_bool_stage, ui_language=lang)["params"]
    assert "2" in req_bool_stage["requestedSchema"]["properties"]["decision"]["oneOf"][0]["title"]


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

    # Invalid explicit ui_language falls back cleanly to exact English copy.
    req_invalid = build_elicitation_request(pending, ui_language="klingon")["params"]
    assert req_invalid["message"].startswith("Checkpoint 1 — Approve Essay Plan")
    assert req_invalid["requestedSchema"]["properties"]["decision"]["title"] == "Plan approval"


# ---------------------------------------------------------------------------
# 6. Prompts Stay Under 6 KB and Carry Chinese / Cantonese / set_language
# ---------------------------------------------------------------------------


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
