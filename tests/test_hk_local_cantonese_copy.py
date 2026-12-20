"""Tests for pure natural spoken Hong Kong Cantonese (yue) copy and prompt cues."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from helpers import setup_workspace

from essay_writer.domain.ir import PendingAction
from essay_writer.domain.stylometry_cleaning import contains_cjk
from essay_writer.mcp.confirm_mw import build_elicitation_request
from essay_writer.mcp.popup_copy import (
    CheckpointPopupCopy,
    PopupLanguage,
    RollForwardPopupCopy,
    checkpoint_popup_copy,
    default_module_label,
    generic_empty_message,
    generic_popup_copy,
    reopen_module_popup_copy,
    roll_forward_popup_copy,
)
from essay_writer.mcp.schemas import vnext_instructions
from essay_writer.mcp.server_vnext import dispatch_writer_tool
from essay_writer.mcp.tool_system import _LANGUAGE_SAVED_SUMMARIES
from essay_writer.prompt_loader import text as prompt_text

_CHECKPOINT_ACTIONS = (
    "approve_plan",
    "writing_sheet_skip",
    "approve_draft",
    "delete_project",
    "delete_module",
    "restore_backup",
)

_FORBIDDEN_STIFF_STRINGS = (
    "作文",
    "放棄預覽",
    "匯出 Word",
    "匯出",
    "永久刪除作文",
    "保持原樣",
    "核對改動",
    "重新打開已封存科目",
    "並",
    "亦",
)

_ALLOWED_ASCII_WORDS = frozenset({"Word", "yue"})
_ASCII_WORD_RE = re.compile(r"[A-Za-z]+")


def _checkpoint_fields(copy: CheckpointPopupCopy) -> list[str]:
    fields = [
        copy.decision_title,
        copy.decision_description,
        copy.option_titles[0],
        copy.option_titles[1],
        copy.note_title,
        copy.note_description,
    ]
    if copy.header:
        fields.insert(0, copy.header)
    return fields


def _roll_forward_fields(copy: RollForwardPopupCopy) -> list[str]:
    fields = [
        copy.header,
        copy.decision_title,
        copy.decision_description,
        copy.confirm_title,
        copy.discard_title,
        copy.other_stage_title,
        copy.other_stage_description,
    ]
    if copy.lead:
        fields.append(copy.lead)
    return fields


def _collect_all_yue_strings() -> list[tuple[str, str]]:
    items: list[tuple[str, str]] = [
        ("default_module_label", default_module_label("yue")),
        ("generic_empty_prefix", generic_empty_message("", "yue")),
        ("language_saved_summary", _LANGUAGE_SAVED_SUMMARIES["yue"]),
    ]

    for action in _CHECKPOINT_ACTIONS:
        copy = checkpoint_popup_copy(action, "yue")
        assert copy is not None
        for idx, text in enumerate(_checkpoint_fields(copy)):
            items.append((f"checkpoint:{action}[{idx}]", text))

    generic = generic_popup_copy("yue")
    for idx, text in enumerate(_checkpoint_fields(generic)):
        items.append((f"generic[{idx}]", text))

    rf_cases = (
        (True, 1, False, True),
        (True, 1, False, False),
        (True, 2, False, True),
        (True, 2, False, False),
        (False, 4, True, True),
        (False, 4, True, False),
        (False, 4, False, True),
        (False, 4, False, False),
    )
    for fresh_start, target_stage, from_docx, parent_archived in rf_cases:
        rf = roll_forward_popup_copy(
            lang="yue",
            parent_num=1,
            child_num=2,
            from_docx=from_docx,
            fresh_start=fresh_start,
            parent_archived=parent_archived,
            target_stage=target_stage,
        )
        tag = f"roll_forward(fresh={fresh_start},stage={target_stage},docx={from_docx},arch={parent_archived})"
        for idx, text in enumerate(_roll_forward_fields(rf)):
            items.append((f"{tag}[{idx}]", text))

    for fresh_start in (False, True):
        reopen = reopen_module_popup_copy(
            lang="yue",
            module=default_module_label("yue"),
            parent_num=1,
            child_num=2,
            fresh_start=fresh_start,
        )
        for idx, text in enumerate(_roll_forward_fields(reopen)):
            items.append((f"reopen(fresh={fresh_start})[{idx}]", text))

    return items


def _pending(
    action: str,
    *,
    payload: dict[str, Any] | None = None,
    preview: str = "預覽內容",
) -> PendingAction:
    return PendingAction(
        tx_id=f"tx-{action}-abcdef",
        action=action,
        summary=f"摘要：{action}",
        diff_preview=preview,
        base_ir_sha256="",
        payload=dict(payload) if payload is not None else {"kind": action},
        created_at="2026-12-20T00:00:00+00:00",
    )


def test_yue_copy_forbids_stiff_written_chinese_and_english_code_switching() -> None:
    entries = _collect_all_yue_strings()
    assert len(entries) > 50

    for label, text in entries:
        assert contains_cjk(text), f"Expected CJK in {label}: {text!r}"
        for forbidden in _FORBIDDEN_STIFF_STRINGS:
            assert forbidden not in text, (
                f"Forbidden stiff string {forbidden!r} in {label}: {text!r}"
            )

        ascii_words = _ASCII_WORD_RE.findall(text)
        unexpected = [w for w in ascii_words if w not in _ALLOWED_ASCII_WORDS]
        assert not unexpected, (
            f"Unexpected English code-switching {unexpected!r} in {label}: {text!r}"
        )
        for banned_word in ("plan", "draft", "backup", "confirm", "cancel", "skip", "stage"):
            assert not re.search(rf"\b{banned_word}\b", text, re.IGNORECASE), (
                f"Banned English word {banned_word!r} in {label}: {text!r}"
            )


def test_yue_copy_uses_natural_spoken_hk_cantonese_phrasing() -> None:
    joined = "\n".join(text for _, text in _collect_all_yue_strings())
    for expected_phrase in (
        "份文",
        "大綱",
        "飛咗",
        "唔會郁",
        "完全唔會郁",
        "好，照大綱開始寫",
        "等陣 — 想執下個大綱先",
        "飛咗張寫作單直接寫",
        "等等 — 寫返幾點諗法先",
        "好，照出 Word 檔",
        "永久刪走呢份文",
        "還原返個備份（會蓋過依家份草稿）",
        "算喇，唔改住",
        "開返已封存嘅科",
    ):
        assert expected_phrase in joined, (
            f"Missing natural HK Cantonese phrase: {expected_phrase!r}"
        )


def test_yue_elicitation_requests_preserve_ascii_consts_and_stage_numbers() -> None:
    for action in (*_CHECKPOINT_ACTIONS, "custom_action"):
        req = build_elicitation_request(_pending(action), ui_language="yue")["params"]
        props = req["requestedSchema"]["properties"]
        one_of = props["decision"]["oneOf"]
        assert [item["const"] for item in one_of] == ["confirm", "discard"]
        assert all(contains_cjk(item["title"]) for item in one_of)
        assert contains_cjk(props["decision"]["title"])
        assert contains_cjk(props["decision"]["description"])
        assert contains_cjk(props["note"]["title"])
        assert contains_cjk(props["note"]["description"])

    roll_forward_cases = (
        (
            {
                "kind": "roll_forward",
                "parent_num": 1,
                "child_num": 2,
                "from_docx": True,
                "parent_archived": True,
            },
            "4",
        ),
        (
            {
                "kind": "roll_forward",
                "parent_num": 1,
                "child_num": 2,
                "from_docx": False,
                "parent_archived": False,
            },
            "4",
        ),
        (
            {
                "kind": "roll_forward",
                "parent_num": 1,
                "child_num": 2,
                "fresh_start": True,
                "target_stage": 1,
                "parent_archived": True,
            },
            "1",
        ),
        (
            {
                "kind": "roll_forward",
                "parent_num": 1,
                "child_num": 2,
                "fresh_start": True,
                "target_stage": 2,
                "parent_archived": True,
            },
            "2",
        ),
    )
    for payload, expected_stage_digit in roll_forward_cases:
        req = build_elicitation_request(
            _pending("roll_forward", payload=payload),
            ui_language="yue",
        )["params"]
        assert "第 2 版" in req["message"]
        assert "第 1 版" in req["message"]
        props = req["requestedSchema"]["properties"]
        one_of = props["decision"]["oneOf"]
        assert [item["const"] for item in one_of] == ["confirm", "discard"]
        assert expected_stage_digit in one_of[0]["title"]
        assert "階段" in one_of[0]["title"]
        assert "第 1 版" in one_of[1]["title"]
        assert contains_cjk(props["other_stage"]["title"])
        assert contains_cjk(props["other_stage"]["description"])

    for fresh_start in (False, True):
        req = build_elicitation_request(
            _pending(
                "reopen_module_roll_forward",
                payload={
                    "module": "HKU4001",
                    "parent_num": 1,
                    "child_num": 2,
                    "fresh_start": fresh_start,
                },
            ),
            ui_language="yue",
        )["params"]
        assert "開返已封存嘅科 — HKU4001" in req["message"]
        props = req["requestedSchema"]["properties"]
        one_of = props["decision"]["oneOf"]
        assert [item["const"] for item in one_of] == ["confirm", "discard"]
        assert "HKU4001" in one_of[0]["title"]
        assert "第 2 版" in one_of[0]["title"]
        assert "第 1 版" in one_of[1]["title"]


def test_set_language_yue_returns_natural_hk_cantonese_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ESSAY_WRITER_UI_LANGUAGE", raising=False)
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)

    res = dispatch_writer_tool("essay_system", {"action": "set_language", "ui_language": "yue"})
    assert res.is_error is False
    assert res.structured_content is not None
    summary = str(res.structured_content["summary"])
    assert "作文" not in summary
    assert "香港廣東話（yue）" in summary
    assert "Word 檔" in summary


@pytest.mark.parametrize("lang", ["en", "zh-HK", "zh-CN"])
def test_other_languages_popups_remain_intact(lang: PopupLanguage) -> None:
    req_plan = build_elicitation_request(_pending("approve_plan"), ui_language=lang)["params"]
    one_of = req_plan["requestedSchema"]["properties"]["decision"]["oneOf"]
    assert [item["const"] for item in one_of] == ["confirm", "discard"]

    if lang == "en":
        assert req_plan["message"].startswith("Checkpoint 1 — Approve Essay Plan")
        assert one_of[0]["title"] == "Approve plan and start drafting"
    else:
        assert contains_cjk(req_plan["message"])
        assert all(contains_cjk(item["title"]) for item in one_of)

    rf_req = build_elicitation_request(
        _pending(
            "roll_forward",
            payload={
                "kind": "roll_forward",
                "parent_num": 1,
                "child_num": 2,
                "fresh_start": True,
                "target_stage": 2,
                "parent_archived": True,
            },
        ),
        ui_language=lang,
    )["params"]
    rf_one_of = rf_req["requestedSchema"]["properties"]["decision"]["oneOf"]
    assert [item["const"] for item in rf_one_of] == ["confirm", "discard"]
    assert "2" in rf_one_of[0]["title"]

    reopen_req = build_elicitation_request(
        _pending(
            "reopen_module_roll_forward",
            payload={"module": "HKU4002", "parent_num": 1, "child_num": 2, "fresh_start": False},
        ),
        ui_language=lang,
    )["params"]
    reopen_one_of = reopen_req["requestedSchema"]["properties"]["decision"]["oneOf"]
    assert [item["const"] for item in reopen_one_of] == ["confirm", "discard"]
    assert "HKU4002" in reopen_one_of[0]["title"]


def test_prompts_include_spoken_hk_cantonese_cues_and_stay_under_6000_bytes() -> None:
    instructions = vnext_instructions()
    assert len(instructions.encode("utf-8")) < 6_000
    assert "spoken HK Cantonese" in instructions
    assert "份文" in instructions
    assert "大綱" in instructions

    skill = prompt_text("vnext/antigravity_skill.md", "rules")
    assert "natural spoken HK Cantonese" in skill
    assert "份文" in skill
    assert "大綱" in skill
    assert "草稿" in skill
