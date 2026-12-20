"""Localized copy tables for native MCP Form Elicitation popups.

Pure zero-IO leaf module supporting ``en``, ``zh-HK``, ``yue``, and ``zh-CN``.
English strings stay byte-for-byte identical to the original prompt wording.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final, Literal

PopupLanguage = Literal["en", "zh-HK", "yue", "zh-CN"]

_PREVIEW_WHITESPACE_CTRL_RE: Final[re.Pattern[str]] = re.compile(r"[\t\n\r]+")
_PREVIEW_UNSAFE_CHARS_RE: Final[re.Pattern[str]] = re.compile(
    r"[\x00-\x1f\x7f-\x9f\u061c\u200e\u200f\u2028\u2029\u202a-\u202e\u2066-\u2069"
    r"\ud800-\udfff\ufffe\uffff\U000e0000-\U000e007f]"
)
_SEQ_ID_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9_]+-\d+$")
_WORD_BAND_EN_RE: Final[re.Pattern[str]] = re.compile(
    r"^(\d+)\s*[-–]\s*(\d+)\s*words\s*\(target\s*(\d+)\)$"
)
_VISUALS_HEADER_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:Visuals \((\d+)\):|圖表（(\d+)）：|图表（(\d+)）：)$"
)
_VISUALS_MORE_RE: Final[re.Pattern[str]] = re.compile(
    r"^- (?:\.\.\. and (\d+) more|……另有 (\d+) 項|……仲有 (\d+) 項|……另有 (\d+) 项)$"
)


def sanitize_popup_line(text: str, *, max_chars: int = 80) -> str:
    """Sanitize untrusted text into a single bounded line safe for confirmation popups."""
    if not isinstance(text, str) or not text:
        return ""
    spaced = _PREVIEW_WHITESPACE_CTRL_RE.sub(" ", text)
    cleaned = _PREVIEW_UNSAFE_CHARS_RE.sub("", spaced)
    collapsed = " ".join(cleaned.split()).strip()
    if max_chars > 3 and len(collapsed) > max_chars:
        return collapsed[: max_chars - 3].rstrip() + "..."
    return collapsed[:max_chars]


@dataclass(frozen=True)
class CheckpointPopupCopy:
    header: str
    decision_title: str
    decision_description: str
    option_titles: tuple[str, str]
    note_title: str
    note_description: str


@dataclass(frozen=True)
class RollForwardPopupCopy:
    header: str
    lead: str
    decision_title: str
    decision_description: str
    confirm_title: str
    discard_title: str
    other_stage_title: str
    other_stage_description: str


_DEFAULT_MODULE_LABELS: Final[dict[PopupLanguage, str]] = {
    "en": "this module",
    "zh-HK": "此科目",
    "yue": "呢科",
    "zh-CN": "此课程",
}

_CHECKPOINT_COPY: Final[dict[PopupLanguage, dict[str, CheckpointPopupCopy]]] = {
    "en": {
        "approve_plan": CheckpointPopupCopy(
            header="Checkpoint 1 — Approve Essay Plan",
            decision_title="Plan approval",
            decision_description=(
                "Approve this essay plan to unlock drafting, or decline to make changes first."
            ),
            option_titles=("Approve plan and start drafting", "Not yet — request changes"),
            note_title="Optional note",
            note_description="Optional feedback or requested changes to the plan.",
        ),
        "writing_sheet_skip": CheckpointPopupCopy(
            header="Checkpoint 3 — Micro Writing Sheet",
            decision_title="Writing style sheet",
            decision_description=(
                "Skip the short Micro Writing Sheet and start drafting now, or cancel to fill one out first."
            ),
            option_titles=(
                "Skip writing sheet and start drafting",
                "Cancel — fill writing sheet first",
            ),
            note_title="Optional note",
            note_description="Optional reason or voice preference.",
        ),
        "approve_draft": CheckpointPopupCopy(
            header="Checkpoint 4 — Final Draft Approval",
            decision_title="Final draft approval",
            decision_description=(
                "Approve this AI-reviewed draft to create your final Word file, or decline to request revisions."
            ),
            option_titles=("Approve final draft for Word export", "Not yet — request revisions"),
            note_title="Optional note",
            note_description="Optional revision note if you want changes first.",
        ),
        "delete_project": CheckpointPopupCopy(
            header="Delete Essay",
            decision_title="Delete confirmation",
            decision_description="Permanently delete this essay project, or cancel to keep it.",
            option_titles=("Permanently delete essay", "Cancel — keep essay"),
            note_title="Optional note",
            note_description="Optional note.",
        ),
        "delete_module": CheckpointPopupCopy(
            header="Delete Module",
            decision_title="Delete module confirmation",
            decision_description=(
                "Permanently delete this entire module and all its unarchived versions, "
                "or cancel to keep it."
            ),
            option_titles=("Permanently delete module", "Cancel — keep module"),
            note_title="Optional note",
            note_description="Optional note.",
        ),
        "restore_backup": CheckpointPopupCopy(
            header="Restore Backup Snapshot",
            decision_title="Restore confirmation",
            decision_description=(
                "Restore this saved backup snapshot and overwrite your current draft state, "
                "or cancel to keep your current draft."
            ),
            option_titles=(
                "Restore backup (overwrite current draft)",
                "Cancel — keep current draft",
            ),
            note_title="Optional note",
            note_description="Optional note.",
        ),
    },
    "zh-HK": {
        "approve_plan": CheckpointPopupCopy(
            header="檢查點 1 — 確認文章計劃",
            decision_title="確認計劃",
            decision_description="確認這份文章大綱以開始起草英文草稿，或暫不確認以先作修改。",
            option_titles=("確認計劃並開始起草", "暫不確認 — 先修改計劃"),
            note_title="備註（選填）",
            note_description="選填：希望調整的論點或修改意見。",
        ),
        "writing_sheet_skip": CheckpointPopupCopy(
            header="檢查點 3 — 微型寫作單",
            decision_title="微型寫作單",
            decision_description="略過簡短的微型寫作單並立即開始起草，或取消以先填寫你的個人論點筆記。",
            option_titles=("略過微型寫作單並開始起草", "取消 — 先填寫微型寫作單"),
            note_title="備註（選填）",
            note_description="選填：略過原因或語氣偏好。",
        ),
        "approve_draft": CheckpointPopupCopy(
            header="檢查點 4 — 確認最終草稿",
            decision_title="最終草稿確認",
            decision_description="確認這份已由 AI 審閱的英文草稿以匯出最終 Word 檔案，或暫不確認以要求修改。",
            option_titles=("確認最終草稿並匯出 Word", "暫不確認 — 要求修改"),
            note_title="備註（選填）",
            note_description="選填：如希望先修改，請簡述調整內容。",
        ),
        "delete_project": CheckpointPopupCopy(
            header="刪除文章版本",
            decision_title="確認刪除",
            decision_description="永久刪除此文章項目，或取消以保留檔案。",
            option_titles=("永久刪除文章", "取消 — 保留文章"),
            note_title="備註（選填）",
            note_description="選填備註。",
        ),
        "delete_module": CheckpointPopupCopy(
            header="刪除整個科目",
            decision_title="確認刪除科目",
            decision_description="永久刪除此科目及其所有未封存的版本，或取消以保留科目。",
            option_titles=("永久刪除科目", "取消 — 保留科目"),
            note_title="備註（選填）",
            note_description="選填備註。",
        ),
        "restore_backup": CheckpointPopupCopy(
            header="還原備份快照",
            decision_title="確認還原",
            decision_description="還原此備份快照並覆寫目前草稿進度，或取消以保留現有草稿。",
            option_titles=("還原備份（覆寫目前草稿）", "取消 — 保留現有草稿"),
            note_title="備註（選填）",
            note_description="選填備註。",
        ),
    },
    "yue": {
        "approve_plan": CheckpointPopupCopy(
            header="檢查點 1 — 確認份文個 plan",
            decision_title="確認個 plan",
            decision_description="睇啱呢個 plan 就可以開始寫英文 draft，或者先唔確認、執下個 plan 先。",
            option_titles=("OK，照呢個 plan 開始寫", "等陣 — 想執下個 plan 先"),
            note_title="備註（唔填都得）",
            note_description="唔填都得：寫低你想改邊啲論點或者方向。",
        ),
        "writing_sheet_skip": CheckpointPopupCopy(
            header="檢查點 3 — 微型寫作單",
            decision_title="微型寫作單",
            decision_description="可以直接飛咗張微型寫作單即刻開始寫，或者等等、寫返幾點你嘅諗法先。",
            option_titles=("飛咗張寫作單直接寫", "等等 — 寫返幾點諗法先"),
            note_title="備註（唔填都得）",
            note_description="唔填都得：講低點解飛咗，或者想要咩語氣。",
        ),
        "approve_draft": CheckpointPopupCopy(
            header="檢查點 4 — 確認最終 draft",
            decision_title="確認最終 draft",
            decision_description="睇啱呢份由 AI reviewer check 完嘅英文 draft 就可以出 Word 檔，或者先唔確認、執多轉。",
            option_titles=("OK，照出 Word 檔", "等陣 — 想執多轉先"),
            note_title="備註（唔填都得）",
            note_description="唔填都得：如果想改，簡單寫低要執邊度就得。",
        ),
        "delete_project": CheckpointPopupCopy(
            header="刪走呢份文",
            decision_title="確認刪走",
            decision_description="永久刪走呢份文，或者取消、留返佢喺度。",
            option_titles=("永久刪走呢份文", "取消 — 留返呢份文"),
            note_title="備註（唔填都得）",
            note_description="有需要可以寫低備註，唔填都得。",
        ),
        "delete_module": CheckpointPopupCopy(
            header="刪走成科",
            decision_title="確認刪走成科",
            decision_description="永久刪走成科同埋入面所有未封存嘅版本，或者取消、留返佢喺度。",
            option_titles=("永久刪走成科", "取消 — 留返呢科"),
            note_title="備註（唔填都得）",
            note_description="有需要可以寫低備註，唔填都得。",
        ),
        "restore_backup": CheckpointPopupCopy(
            header="還原 backup",
            decision_title="確認還原 backup",
            decision_description="還原返呢個 backup，會蓋過依家份 draft 進度，或者取消、留返依家呢份。",
            option_titles=("還原返個 backup（會蓋過依家份 draft）", "取消 — 留返依家份 draft"),
            note_title="備註（唔填都得）",
            note_description="有需要可以寫低備註，唔填都得。",
        ),
    },
    "zh-CN": {
        "approve_plan": CheckpointPopupCopy(
            header="检查点 1 — 确认论文计划",
            decision_title="确认计划",
            decision_description="确认这份论文大纲以开始撰写英文草稿，或暂不确认以便先作修改。",
            option_titles=("确认计划并开始起草", "暂不确认 — 先修改计划"),
            note_title="备注（选填）",
            note_description="选填：希望调整的论点或修改意见。",
        ),
        "writing_sheet_skip": CheckpointPopupCopy(
            header="检查点 3 — 微型写作单",
            decision_title="微型写作单",
            decision_description="跳过简短的微型写作单并立即开始起草，或取消以先填写你的个人论点笔记。",
            option_titles=("跳过微型写作单并开始起草", "取消 — 先填写微型写作单"),
            note_title="备注（选填）",
            note_description="选填：跳过原因或语气偏好。",
        ),
        "approve_draft": CheckpointPopupCopy(
            header="检查点 4 — 确认最终草稿",
            decision_title="最终草稿确认",
            decision_description="确认这份已由 AI 审阅的英文草稿以导出最终 Word 文件，或暂不确认以要求修改。",
            option_titles=("确认最终草稿并导出 Word", "暂不确认 — 要求修改"),
            note_title="备注（选填）",
            note_description="选填：如需先修改，请简述调整内容。",
        ),
        "delete_project": CheckpointPopupCopy(
            header="删除论文版本",
            decision_title="确认删除",
            decision_description="永久删除此论文项目，或取消以保留文件。",
            option_titles=("永久删除论文", "取消 — 保留论文"),
            note_title="备注（选填）",
            note_description="选填备注。",
        ),
        "delete_module": CheckpointPopupCopy(
            header="删除整个课程",
            decision_title="确认删除课程",
            decision_description="永久删除此课程及其所有未归档的版本，或取消以保留课程。",
            option_titles=("永久删除课程", "取消 — 保留课程"),
            note_title="备注（选填）",
            note_description="选填备注。",
        ),
        "restore_backup": CheckpointPopupCopy(
            header="还原备份快照",
            decision_title="确认还原",
            decision_description="还原此备份快照并覆盖当前草稿进度，或取消以保留现有草稿。",
            option_titles=("还原备份（覆盖当前草稿）", "取消 — 保留现有草稿"),
            note_title="备注（选填）",
            note_description="选填备注。",
        ),
    },
}

_GENERIC_COPY: Final[dict[PopupLanguage, CheckpointPopupCopy]] = {
    "en": CheckpointPopupCopy(
        header="",
        decision_title="Decision",
        decision_description="Choose whether to save this change or discard the preview.",
        option_titles=("Confirm and save", "Discard preview"),
        note_title="Optional note",
        note_description="Optional note or brief edit instruction.",
    ),
    "zh-HK": CheckpointPopupCopy(
        header="",
        decision_title="確認決定",
        decision_description="選擇是否儲存這次變更，或取消此預覽。",
        option_titles=("確認並儲存", "放棄預覽"),
        note_title="備註（選填）",
        note_description="選填備註或簡短修改指示。",
    ),
    "yue": CheckpointPopupCopy(
        header="",
        decision_title="確認改動",
        decision_description="揀要唔要 save 低呢次改動，定係算喇、唔改住。",
        option_titles=("OK，save 低改動", "算喇 — 唔改住"),
        note_title="備註（唔填都得）",
        note_description="唔填都得：寫低備註或者簡單講點改。",
    ),
    "zh-CN": CheckpointPopupCopy(
        header="",
        decision_title="确认决定",
        decision_description="选择是否保存这次变更，或放弃此预览。",
        option_titles=("确认并保存", "放弃预览"),
        note_title="备注（选填）",
        note_description="选填备注或简短修改指示。",
    ),
}

_GENERIC_EMPTY_PREFIX: Final[dict[PopupLanguage, str]] = {
    "en": "Confirm this update: ",
    "zh-HK": "確認這次更新：",
    "yue": "確認下呢次更新：",
    "zh-CN": "确认这次更新：",
}


def default_module_label(lang: PopupLanguage) -> str:
    return _DEFAULT_MODULE_LABELS.get(lang, _DEFAULT_MODULE_LABELS["en"])


def checkpoint_popup_copy(action: str, lang: PopupLanguage) -> CheckpointPopupCopy | None:
    table = _CHECKPOINT_COPY.get(lang, _CHECKPOINT_COPY["en"])
    return table.get(action)


def generic_popup_copy(lang: PopupLanguage) -> CheckpointPopupCopy:
    return _GENERIC_COPY.get(lang, _GENERIC_COPY["en"])


def generic_empty_message(summary: str, lang: PopupLanguage) -> str:
    prefix = _GENERIC_EMPTY_PREFIX.get(lang, _GENERIC_EMPTY_PREFIX["en"])
    return f"{prefix}{summary}"


def roll_forward_popup_copy(
    *,
    lang: PopupLanguage,
    parent_num: object,
    child_num: object,
    from_docx: bool,
    fresh_start: bool,
    parent_archived: bool,
    target_stage: int,
) -> RollForwardPopupCopy:
    if lang == "zh-HK":
        if fresh_start:
            header = f"開始第 {child_num} 版（重新開始）"
            prefix = (
                f"你已完成的作品（第 {parent_num} 版）已安全封存且不會被修改。"
                if parent_archived
                else f"第 {parent_num} 版會保持不變。"
            )
            if target_stage == 1:
                return RollForwardPopupCopy(
                    header=header,
                    lead=(
                        f"{prefix}我會由階段 1（題目及語氣）重新開始第 {child_num} 版，保留你的研究檔案與紀錄，"
                        "並清除舊計劃及草稿；你亦可在「其他階段」輸入「階段 2」（資料與計劃）。"
                    ),
                    decision_title="起始階段",
                    decision_description=(
                        f"由階段 1（題目及語氣）重新開始第 {child_num} 版以更新功課要求或文風（保留研究檔案與紀錄），"
                        f"或取消以保留第 {parent_num} 版。"
                    ),
                    confirm_title="階段 1 — 題目及語氣（重新開始）",
                    discard_title=f"取消 — 保留第 {parent_num} 版不變",
                    other_stage_title="其他階段（選填）",
                    other_stage_description=(
                        "選填：留空以使用階段 1（題目及語氣），或輸入「階段 2」（資料與計劃）。"
                        "重新開始不可跳至階段 3–5。"
                    ),
                )
            return RollForwardPopupCopy(
                header=header,
                lead=(
                    f"{prefix}我會由階段 2（資料與計劃）重新開始第 {child_num} 版，保留你的功課要求、語氣設定、"
                    "研究檔案與紀錄，並清除舊計劃及草稿；如需同時修改要求或語氣，可在「其他階段」輸入「階段 1」。"
                ),
                decision_title="起始階段",
                decision_description=(
                    f"由階段 2（資料與計劃）重新開始第 {child_num} 版，保留要求、語氣、研究檔案與紀錄並清除舊計劃及草稿，"
                    f"或取消以保留第 {parent_num} 版。"
                ),
                confirm_title="階段 2 — 資料與計劃（建議）",
                discard_title=f"取消 — 保留第 {parent_num} 版不變",
                other_stage_title="其他階段（選填）",
                other_stage_description=(
                    "選填：留空以使用階段 2（資料與計劃），或輸入「階段 1」（題目及語氣）一併修改要求或文風。"
                    "重新開始不可跳至階段 3–5。"
                ),
            )
        prefix = (
            f"你已完成的作品（第 {parent_num} 版）已安全封存且不會被修改。"
            if parent_archived
            else f"第 {parent_num} 版會保持不變。"
        )
        source_desc = "你修改後的 Word 檔案" if from_docx else "你已儲存的文章"
        return RollForwardPopupCopy(
            header=f"開始第 {child_num} 版",
            lead=(
                f"{prefix}我會根據{source_desc}建立第 {child_num} 版 — 選擇階段 4 以檢查及審閱修改內容，"
                "或在「其他階段」輸入階段 1（題目）、階段 2（資料與計劃）或階段 3（起草）。"
            ),
            decision_title="起始階段",
            decision_description=(
                f"選擇階段 4（檢查與修改）來核對修改內容，或取消以保留第 {parent_num} 版不變。"
            ),
            confirm_title="階段 4 — 檢查與修改（建議）",
            discard_title=f"取消 — 保留第 {parent_num} 版不變",
            other_stage_title="其他階段（選填）",
            other_stage_description=(
                "選填：留空以使用階段 4，或輸入階段 1（題目）、階段 2（資料與計劃）或階段 3（起草）。"
                "未完成檢查前不可直接跳至階段 5（匯出 Word）。"
            ),
        )

    if lang == "yue":
        if fresh_start:
            header = f"開第 {child_num} 版（由頭做過）"
            prefix = (
                f"你做完嗰份第 {parent_num} 版已經安全封存咗，完全唔會郁。"
                if parent_archived
                else f"第 {parent_num} 版完全唔會郁。"
            )
            if target_stage == 1:
                return RollForwardPopupCopy(
                    header=header,
                    lead=(
                        f"{prefix}我會喺階段 1（題目同語氣）重新開第 {child_num} 版，留返你啲研究檔案同紀錄，"
                        "清走舊 plan 同 draft；你都可以喺「其他階段」打「階段 2」（資料同 plan）。"
                    ),
                    decision_title="由邊個階段開始",
                    decision_description=(
                        f"喺階段 1（題目同語氣）重新開第 {child_num} 版去改功課要求或者文風（留返研究檔案同紀錄），"
                        f"或者取消、留返第 {parent_num} 版唔郁。"
                    ),
                    confirm_title="階段 1 — 題目同語氣（由頭做過）",
                    discard_title=f"取消 — 留返第 {parent_num} 版唔郁",
                    other_stage_title="其他階段（唔填都得）",
                    other_stage_description=(
                        "唔填都得：留空就用階段 1（題目同語氣），或者打「階段 2」（資料同 plan）。"
                        "由頭做過唔可以直接跳去階段 3–5。"
                    ),
                )
            return RollForwardPopupCopy(
                header=header,
                lead=(
                    f"{prefix}我會喺階段 2（資料同 plan）重新開第 {child_num} 版，留返功課要求、語氣、研究檔案同紀錄，"
                    "清走舊 plan 同 draft；如果想連要求同語氣都改，可以喺「其他階段」打「階段 1」。"
                ),
                decision_title="由邊個階段開始",
                decision_description=(
                    f"喺階段 2（資料同 plan）重新開第 {child_num} 版，留返功課要求、語氣、研究檔案同紀錄，清走舊 plan 同 draft，"
                    f"或者取消、留返第 {parent_num} 版唔郁。"
                ),
                confirm_title="階段 2 — 資料同 plan（建議）",
                discard_title=f"取消 — 留返第 {parent_num} 版唔郁",
                other_stage_title="其他階段（唔填都得）",
                other_stage_description=(
                    "唔填都得：留空就用階段 2（資料同 plan），或者打「階段 1」（題目同語氣）一齊改要求或者文風。"
                    "由頭做過唔可以直接跳去階段 3–5。"
                ),
            )
        prefix = (
            f"你做完嗰份第 {parent_num} 版已經安全封存咗，完全唔會郁。"
            if parent_archived
            else f"第 {parent_num} 版完全唔會郁。"
        )
        source_desc = "你改過嘅 Word 檔" if from_docx else "你 save 低咗嗰份文"
        return RollForwardPopupCopy(
            header=f"開第 {child_num} 版",
            lead=(
                f"{prefix}我會用{source_desc}開第 {child_num} 版 — 揀階段 4 去 check 返你改咗啲咩，"
                "或者喺「其他階段」打階段 1（題目）、階段 2（資料同 plan）或者階段 3（寫 draft）。"
            ),
            decision_title="由邊個階段開始",
            decision_description=(
                f"揀階段 4（檢查同修改）去 check 返你改咗嘅地方，或者取消、留返第 {parent_num} 版唔郁。"
            ),
            confirm_title="階段 4 — 檢查同修改（建議）",
            discard_title=f"取消 — 留返第 {parent_num} 版唔郁",
            other_stage_title="其他階段（唔填都得）",
            other_stage_description=(
                "唔填都得：留空就用階段 4，或者打階段 1（題目）、階段 2（資料同 plan）或者階段 3（寫 draft）。"
                "未 check 好前唔可以直接跳去階段 5（出 Word 檔）。"
            ),
        )

    if lang == "zh-CN":
        if fresh_start:
            header = f"开始第 {child_num} 版（重新开始）"
            prefix = (
                f"你已完成的作品（第 {parent_num} 版）已安全归档且不会被修改。"
                if parent_archived
                else f"第 {parent_num} 版将保持不变。"
            )
            if target_stage == 1:
                return RollForwardPopupCopy(
                    header=header,
                    lead=(
                        f"{prefix}我将从阶段 1（题目与语气）重新开始第 {child_num} 版，保留你的研究文件与记录，"
                        "并清除旧计划和草稿；你也可以在“其他阶段”中输入“阶段 2”（资料与计划）。"
                    ),
                    decision_title="起始阶段",
                    decision_description=(
                        f"从阶段 1（题目与语气）重新开始第 {child_num} 版以更新作业要求或文风（保留研究文件与记录），"
                        f"或取消以保留第 {parent_num} 版。"
                    ),
                    confirm_title="阶段 1 — 题目与语气（重新开始）",
                    discard_title=f"取消 — 保留第 {parent_num} 版不变",
                    other_stage_title="其他阶段（选填）",
                    other_stage_description=(
                        "选填：留空以使用阶段 1（题目与语气），或输入“阶段 2”（资料与计划）。"
                        "重新开始不可跳至阶段 3–5。"
                    ),
                )
            return RollForwardPopupCopy(
                header=header,
                lead=(
                    f"{prefix}我将从阶段 2（资料与计划）重新开始第 {child_num} 版，保留你的作业要求、语气设置、"
                    "研究文件与记录，并清除旧计划和草稿；如需同时修改要求或语气，可在“其他阶段”中输入“阶段 1”。"
                ),
                decision_title="起始阶段",
                decision_description=(
                    f"从阶段 2（资料与计划）重新开始第 {child_num} 版，保留要求、语气、研究文件与记录并清除旧计划和草稿，"
                    f"或取消以保留第 {parent_num} 版。"
                ),
                confirm_title="阶段 2 — 资料与计划（建议）",
                discard_title=f"取消 — 保留第 {parent_num} 版不变",
                other_stage_title="其他阶段（选填）",
                other_stage_description=(
                    "选填：留空以使用阶段 2（资料与计划），或输入“阶段 1”（题目与语气）一并修改要求或文风。"
                    "重新开始不可跳至阶段 3–5。"
                ),
            )
        prefix = (
            f"你已完成的作品（第 {parent_num} 版）已安全归档且不会被修改。"
            if parent_archived
            else f"第 {parent_num} 版将保持不变。"
        )
        source_desc = "你修改后的 Word 文件" if from_docx else "你已保存的论文"
        return RollForwardPopupCopy(
            header=f"开始第 {child_num} 版",
            lead=(
                f"{prefix}我将根据{source_desc}创建第 {child_num} 版 — 选择阶段 4 以检查并审阅修改内容，"
                "或在“其他阶段”中输入阶段 1（题目）、阶段 2（资料与计划）或阶段 3（起草）。"
            ),
            decision_title="起始阶段",
            decision_description=(
                f"选择阶段 4（检查与修改）核对修改内容，或取消以保留第 {parent_num} 版不变。"
            ),
            confirm_title="阶段 4 — 检查与修改（建议）",
            discard_title=f"取消 — 保留第 {parent_num} 版不变",
            other_stage_title="其他阶段（选填）",
            other_stage_description=(
                "选填：留空以使用阶段 4，或输入阶段 1（题目）、阶段 2（资料与计划）或阶段 3（起草）。"
                "未完成检查前不可直接跳至阶段 5（导出 Word）。"
            ),
        )

    # English (100% byte-for-byte original wording)
    if fresh_start:
        header = f"Start Version {child_num} (Fresh start)"
        if target_stage == 1:
            lead = (
                f"Your finished essay (Version {parent_num}) is safely archived and won't be changed. "
                f"I'll start Version {child_num} fresh from Stage 1 (Brief and voice), keeping your "
                "research files and provenance while clearing the old plan and draft — or type "
                "Stage 2 (Evidence and plan) in Other stage."
                if parent_archived
                else f"Version {parent_num} stays untouched. I'll start Version {child_num} fresh "
                "from Stage 1 (Brief and voice), keeping your research files and provenance while "
                "clearing the old plan and draft — or type Stage 2 (Evidence and plan) in Other stage."
            )
            return RollForwardPopupCopy(
                header=header,
                lead=lead,
                decision_title="Starting stage",
                decision_description=(
                    f"Start Version {child_num} fresh from Stage 1 (Brief and voice) to update your "
                    "brief or voice profile while keeping research files and provenance, "
                    f"or cancel to keep Version {parent_num} as it is."
                ),
                confirm_title="Stage 1 — Brief and voice (fresh start)",
                discard_title=f"Cancel — keep Version {parent_num} as it is",
                other_stage_title="Other stage (optional)",
                other_stage_description=(
                    "Optional: leave blank for Stage 1 (brief and voice), or type Stage 2 "
                    "(Evidence and plan). Stages 3–5 are not available for a fresh start."
                ),
            )
        lead = (
            f"Your finished essay (Version {parent_num}) is safely archived and won't be changed. "
            f"I'll start Version {child_num} fresh from Stage 2 (Evidence and plan), keeping your "
            "brief, voice profile, research files, and provenance while clearing the old plan and "
            "draft — or type Stage 1 (brief and voice) in Other stage to change those too."
            if parent_archived
            else f"Version {parent_num} stays untouched. I'll start Version {child_num} fresh "
            "from Stage 2 (Evidence and plan), keeping your brief, voice profile, research files, "
            "and provenance while clearing the old plan and draft — or type Stage 1 (brief and "
            "voice) in Other stage to change those too."
        )
        return RollForwardPopupCopy(
            header=header,
            lead=lead,
            decision_title="Starting stage",
            decision_description=(
                f"Start Version {child_num} fresh from Stage 2 (Evidence and plan), keeping your "
                "brief, voice profile, research files, and provenance while clearing the old plan "
                f"and draft, or cancel to keep Version {parent_num} as it is."
            ),
            confirm_title="Stage 2 — Evidence and plan (Recommended)",
            discard_title=f"Cancel — keep Version {parent_num} as it is",
            other_stage_title="Other stage (optional)",
            other_stage_description=(
                "Optional: leave blank for Stage 2 (Evidence and plan), or type Stage 1 "
                "(brief and voice) if you also want to change the brief or voice profile. "
                "Stages 3–5 are not available for a fresh start."
            ),
        )

    if from_docx and parent_archived:
        lead = (
            f"Your finished essay (Version {parent_num}) is safely archived and won't be changed. "
            f"I'll start Version {child_num} from your edited Word file — choose Stage 4 to check "
            "and review your edits, or type Stage 1 (brief), Stage 2 (sources and plan), or "
            "Stage 3 (drafting) in Other stage."
        )
    elif from_docx:
        lead = (
            f"Version {parent_num} stays untouched. I'll start Version {child_num} from your "
            "edited Word file — choose Stage 4 to check and review your edits, or type Stage 1 "
            "(brief), Stage 2 (sources and plan), or Stage 3 (drafting) in Other stage."
        )
    elif parent_archived:
        lead = (
            f"Your finished essay (Version {parent_num}) is safely archived and won't be changed. "
            f"I'll start Version {child_num} from your saved essay — choose Stage 4 to check and "
            "revise your draft, or type Stage 1 (brief), Stage 2 (sources and plan), or Stage 3 "
            "(drafting) in Other stage."
        )
    else:
        lead = (
            f"Version {parent_num} stays untouched. I'll start Version {child_num} from your "
            "saved essay — choose Stage 4 to check and revise your draft, or type Stage 1 "
            "(brief), Stage 2 (sources and plan), or Stage 3 (drafting) in Other stage."
        )
    return RollForwardPopupCopy(
        header=f"Start Version {child_num}",
        lead=lead,
        decision_title="Starting stage",
        decision_description=(
            "Choose Stage 4 (Verify and revise) to check and review your edits, "
            f"or cancel to keep Version {parent_num} as it is."
        ),
        confirm_title="Stage 4 — Verify and revise (Recommended)",
        discard_title=f"Cancel — keep Version {parent_num} as it is",
        other_stage_title="Other stage (optional)",
        other_stage_description=(
            "Optional: leave blank for Stage 4, or type Stage 1 (brief), "
            "Stage 2 (sources and plan), or Stage 3 (drafting). "
            "Stage 5 (final Word export) is not allowed until edits are checked."
        ),
    )


def reopen_module_popup_copy(
    *,
    lang: PopupLanguage,
    module: str,
    parent_num: object,
    child_num: object,
    fresh_start: bool,
) -> RollForwardPopupCopy:
    if lang == "zh-HK":
        other_desc = (
            "選填：留空以保留所選階段（階段 1 或階段 2；選用階段 2 時要求與語氣維持不變），"
            "或輸入「階段 1」一併修改要求或語氣。重新開始不可跳至階段 3–5。"
            if fresh_start
            else "選填：留空以使用所選階段（預設階段 4），或輸入階段 1（題目）、階段 2（資料與計劃）或階段 3（起草）。"
        )
        return RollForwardPopupCopy(
            header=f"重新開啟已封存科目 — {module}",
            lead="",
            decision_title="重新開啟已封存科目",
            decision_description=(
                f"重新開啟 {module} 並開始第 {child_num} 版，同時保持第 {parent_num} 版永久封存，"
                "或取消以保持兩者不變。"
            ),
            confirm_title=f"重新開啟 {module} 並開始第 {child_num} 版（建議）",
            discard_title=f"取消 — 保持 {module} 與第 {parent_num} 版封存",
            other_stage_title="其他階段（選填）",
            other_stage_description=other_desc,
        )

    if lang == "yue":
        other_desc = (
            "唔填都得：留空就照用揀咗嘅階段（階段 1 或者階段 2；用階段 2 時要求同語氣唔會變），"
            "或者打「階段 1」一齊改要求同語氣。由頭做過唔可以直接跳去階段 3–5。"
            if fresh_start
            else "唔填都得：留空就用揀咗嘅階段（預設階段 4），或者打階段 1（題目）、階段 2（資料同 plan）或者階段 3（寫 draft）。"
        )
        return RollForwardPopupCopy(
            header=f"開返已封存嘅科 — {module}",
            lead="",
            decision_title="開返已封存嘅科",
            decision_description=(
                f"開返 {module} 同開第 {child_num} 版，第 {parent_num} 版會繼續永久封存，"
                "或者取消、兩邊都完全唔會郁。"
            ),
            confirm_title=f"開返 {module} 同開第 {child_num} 版（建議）",
            discard_title=f"取消 — 留返 {module} 同第 {parent_num} 版封存唔郁",
            other_stage_title="其他階段（唔填都得）",
            other_stage_description=other_desc,
        )

    if lang == "zh-CN":
        other_desc = (
            "选填：留空以保留所选阶段（阶段 1 或阶段 2；使用阶段 2 时要求与语气保持不变），"
            "或输入“阶段 1”一并修改要求或语气。重新开始不可跳至阶段 3–5。"
            if fresh_start
            else "选填：留空以使用所选阶段（默认阶段 4），或输入阶段 1（题目）、阶段 2（资料与计划）或阶段 3（起草）。"
        )
        return RollForwardPopupCopy(
            header=f"重新打开已归档课程 — {module}",
            lead="",
            decision_title="重新打开已归档课程",
            decision_description=(
                f"重新打开 {module} 并开始第 {child_num} 版，同时保持第 {parent_num} 版永久归档，"
                "或取消以保持两者不变。"
            ),
            confirm_title=f"重新打开 {module} 并开始第 {child_num} 版（建议）",
            discard_title=f"取消 — 保持 {module} 与第 {parent_num} 版归档",
            other_stage_title="其他阶段（选填）",
            other_stage_description=other_desc,
        )

    # English (100% byte-for-byte original wording)
    other_desc = (
        "Optional: leave blank to keep the selected stage "
        "(Stage 1 or Stage 2; brief and voice stay as-is on Stage 2), "
        "or type Stage 1 if you also want to change the brief or voice. "
        "Stages 3–5 are not available for a fresh start."
        if fresh_start
        else "Optional: leave blank for the selected stage (default Stage 4), "
        "or type Stage 1 (brief), Stage 2 (sources and plan), or Stage 3 (drafting)."
    )
    return RollForwardPopupCopy(
        header=f"Reopen Archived Module — {module}",
        lead="",
        decision_title="Reopen archived module",
        decision_description=(
            f"Reopen {module} and start Version {child_num} while keeping "
            f"Version {parent_num} permanently archived, or cancel to leave both untouched."
        ),
        confirm_title=f"Reopen {module} and start Version {child_num} (Recommended)",
        discard_title=f"Cancel — keep {module} and Version {parent_num} archived",
        other_stage_title="Other stage (optional)",
        other_stage_description=other_desc,
    )


_ROLL_FORWARD_STAGE_LABELS: Final[dict[PopupLanguage, dict[int, str]]] = {
    "en": {
        1: "Brief and voice",
        2: "Evidence and plan",
        3: "Writing sheet and drafting",
        4: "Verify and revise",
    },
    "zh-HK": {
        1: "題目及語氣",
        2: "資料與計劃",
        3: "微型寫作單與起草",
        4: "檢查與修改",
    },
    "yue": {
        1: "題目同語氣",
        2: "資料同 plan",
        3: "微型寫作單同寫 draft",
        4: "檢查同修改",
    },
    "zh-CN": {
        1: "题目与语气",
        2: "资料与计划",
        3: "微型写作单与起草",
        4: "检查与修改",
    },
}


def format_backup_timestamp(created_at: object) -> str:
    """Format an ISO backup timestamp into a plain student-friendly UTC label."""
    if not isinstance(created_at, str) or not created_at.strip():
        return ""
    raw = created_at.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return ""
    if dt.tzinfo is not None:
        dt = dt.astimezone(UTC)
    return dt.strftime("%Y-%m-%d %H:%M UTC")


def localized_stage_label(stage: int, lang: PopupLanguage) -> str:
    table = _ROLL_FORWARD_STAGE_LABELS.get(lang, _ROLL_FORWARD_STAGE_LABELS["en"])
    return table.get(stage, table[4])


def approve_plan_popup_body(
    *,
    lang: PopupLanguage,
    essay_id: str,
    question: str,
    min_words: int,
    max_words: int,
    target_words: int,
    thesis_or_purpose: str,
    claim_count: int,
    disagreement_lines: list[str],
    warning_lines: list[str],
) -> tuple[str, list[str]]:
    if lang == "zh-HK":
        summary = f"確認 {essay_id} 的題目要求與論點計劃"
        lines = [
            f"題目：{question}",
            f"字數範圍：{min_words}–{max_words} 字（目標 {target_words} 字）",
            f"中心論點／目的：{thesis_or_purpose}",
            f"計劃論點數：{claim_count}",
        ]
        if disagreement_lines:
            lines.append("已開啟文獻的分歧：")
            lines.extend(f"- {ln}" for ln in disagreement_lines)
        if warning_lines:
            lines.append("需檢視的計劃證據提示：")
            lines.extend(f"- {ln}" for ln in warning_lines)
        return summary, lines
    if lang == "yue":
        summary = f"確認 {essay_id} 嘅題目要求同 plan"
        lines = [
            f"題目：{question}",
            f"字數範圍：{min_words}–{max_words} 字（目標 {target_words} 字）",
            f"中心論點／方向：{thesis_or_purpose}",
            f"計劃論點數：{claim_count}",
        ]
        if disagreement_lines:
            lines.append("已開文獻有分歧嘅地方：")
            lines.extend(f"- {ln}" for ln in disagreement_lines)
        if warning_lines:
            lines.append("plan 證據提提你：")
            lines.extend(f"- {ln}" for ln in warning_lines)
        return summary, lines
    if lang == "zh-CN":
        summary = f"确认 {essay_id} 的题目要求与论点计划"
        lines = [
            f"题目：{question}",
            f"字数范围：{min_words}–{max_words} 字（目标 {target_words} 字）",
            f"中心论点／目的：{thesis_or_purpose}",
            f"计划论点数：{claim_count}",
        ]
        if disagreement_lines:
            lines.append("已打开文献的分歧：")
            lines.extend(f"- {ln}" for ln in disagreement_lines)
        if warning_lines:
            lines.append("需检查的计划证据提示：")
            lines.extend(f"- {ln}" for ln in warning_lines)
        return summary, lines
    summary = f"Approve brief and argument plan for {essay_id}"
    lines = [
        f"Question: {question}",
        f"Word band: {min_words}-{max_words} words (target {target_words})",
        f"Thesis / purpose: {thesis_or_purpose}",
        f"Planned claims: {claim_count}",
    ]
    if disagreement_lines:
        lines.append("Where opened papers disagree:")
        lines.extend(f"- {ln}" for ln in disagreement_lines)
    if warning_lines:
        lines.append("Plan evidence checks to review:")
        lines.extend(f"- {ln}" for ln in warning_lines)
    return summary, lines


def approve_draft_popup_body(
    *,
    lang: PopupLanguage,
    essay_id: str,
    title: str,
    word_count: int,
    section_count: int,
    cited_count: int,
    visual_lines: list[str],
    briefing: str,
) -> tuple[str, list[str]]:
    if lang == "zh-HK":
        summary = f"確認 {essay_id} 已由 AI 審閱的草稿並匯出最終 Word 檔案"
        lines = [
            f"標題：{title}",
            f"正文字數：{word_count}",
            f"章節數：{section_count}",
            f"已引用驗證文獻：{cited_count}",
        ]
        if visual_lines:
            lines.extend(visual_lines)
        if briefing:
            lines.append(f"AI 評分準則簡報（非評分）：{briefing}")
        return summary, lines
    if lang == "yue":
        summary = f"確認 {essay_id} 由 AI reviewer check 完嘅 draft 並出 Word 檔"
        lines = [
            f"標題：{title}",
            f"正文字數：{word_count}",
            f"章節數：{section_count}",
            f"已引用驗證文獻：{cited_count}",
        ]
        if visual_lines:
            lines.extend(visual_lines)
        if briefing:
            lines.append(f"AI rubric 簡報（唔係分數）：{briefing}")
        return summary, lines
    if lang == "zh-CN":
        summary = f"确认 {essay_id} 已由 AI 审阅的草稿并导出最终 Word 文件"
        lines = [
            f"标题：{title}",
            f"正文字数：{word_count}",
            f"章节数：{section_count}",
            f"已引用验证文献：{cited_count}",
        ]
        if visual_lines:
            lines.extend(visual_lines)
        if briefing:
            lines.append(f"AI 评分标准简报（非评分）：{briefing}")
        return summary, lines
    summary = f"Approve AI-reviewed draft of {essay_id} for final Word export"
    lines = [
        f"Title: {title}",
        f"Body words: {word_count}",
        f"Sections: {section_count}",
        f"Cited verified sources: {cited_count}",
    ]
    if visual_lines:
        lines.extend(visual_lines)
    if briefing:
        lines.append(f"AI rubric briefing (not a grade): {briefing}")
    return summary, lines


def visual_preview_header(count: int, lang: PopupLanguage) -> str:
    if lang == "zh-HK":
        return f"圖表（{count}）："
    if lang == "yue":
        return f"圖表（{count}）："
    if lang == "zh-CN":
        return f"图表（{count}）："
    return f"Visuals ({count}):"


def visual_preview_more(remaining: int, lang: PopupLanguage) -> str:
    if lang == "zh-HK":
        return f"- ……另有 {remaining} 項"
    if lang == "yue":
        return f"- ……仲有 {remaining} 項"
    if lang == "zh-CN":
        return f"- ……另有 {remaining} 项"
    return f"- ... and {remaining} more"


def visual_preview_bullet(
    *,
    lang: PopupLanguage,
    label: str,
    kind: str,
    chart_type: str | None,
    section_label: str,
    cited_ids: list[str],
    row_count: int,
    categories: list[str],
) -> str:
    if lang == "en":
        kind_desc = f"{chart_type} chart" if chart_type else kind
        cites_part = (
            f", cites {', '.join('@' + sid for sid in cited_ids[:3])}"
            if cited_ids
            else ", no citations"
        )
        cat_part = f": {', '.join(categories[:3])}" if categories else ""
        row_noun = "row" if row_count == 1 else "rows"
        return f"- {label} ({kind_desc}, in '{section_label}'{cites_part}, {row_count} {row_noun}{cat_part})"
    if lang == "zh-HK":
        kind_desc = f"{chart_type} 圖表" if chart_type else ("表格" if kind == "table" else "圖表")
        cites_part = (
            f"，引用 {', '.join('@' + sid for sid in cited_ids[:3])}" if cited_ids else "，無引用"
        )
        cat_part = f"：{', '.join(categories[:3])}" if categories else ""
        return (
            f"- {label}（{kind_desc}，「{section_label}」{cites_part}，{row_count} 列{cat_part}）"
        )
    if lang == "yue":
        kind_desc = f"{chart_type} 圖表" if chart_type else ("表格" if kind == "table" else "圖表")
        cites_part = (
            f"，引用 {', '.join('@' + sid for sid in cited_ids[:3])}" if cited_ids else "，未引用"
        )
        cat_part = f"：{', '.join(categories[:3])}" if categories else ""
        return (
            f"- {label}（{kind_desc}，「{section_label}」{cites_part}，{row_count} 行{cat_part}）"
        )
    kind_desc = f"{chart_type} 图表" if chart_type else ("表格" if kind == "table" else "图表")
    cites_part = (
        f"，引用 {', '.join('@' + sid for sid in cited_ids[:3])}" if cited_ids else "，无引用"
    )
    cat_part = f"：{', '.join(categories[:3])}" if categories else ""
    return f"- {label}（{kind_desc}，“{section_label}”{cites_part}，{row_count} 行{cat_part}）"


def writing_sheet_skip_popup_body(
    *,
    lang: PopupLanguage,
    reason: str = "",
) -> tuple[str, list[str]]:
    clean_reason = sanitize_popup_line(reason, max_chars=180)
    if lang == "zh-HK":
        summary = "略過微型寫作單並開始起草"
        lines = [
            "你可以略過簡短的微型寫作單並立即開始起草。",
            "即使略過，簡明學術寫作風格檢查仍會自動維持運作。",
        ]
        if clean_reason:
            lines.append(f"原因：{clean_reason}")
        return summary, lines
    if lang == "yue":
        summary = "飛咗張微型寫作單即刻開始寫"
        lines = [
            "你可以直接飛咗張微型寫作單即刻開始寫。",
            "就算飛咗，簡明學術寫作檢查都會自動繼續行。",
        ]
        if clean_reason:
            lines.append(f"原因：{clean_reason}")
        return summary, lines
    if lang == "zh-CN":
        summary = "跳过微型写作单并开始起草"
        lines = [
            "你可以跳过简短的微型写作单并立即开始起草。",
            "即使跳过，简明学术写作风格检查仍会自动保持运行。",
        ]
        if clean_reason:
            lines.append(f"原因：{clean_reason}")
        return summary, lines
    summary = "Skip the Micro Writing Sheet and start drafting"
    lines = [
        "You can skip the short Micro Writing Sheet and start drafting right away.",
        "Plain academic style checks stay active automatically even when you skip.",
    ]
    if clean_reason:
        lines.append(f"Reason: {clean_reason}")
    return summary, lines


def chat_fallback_message(summary: str, lang: PopupLanguage) -> str:
    clean_summary = sanitize_popup_line(summary, max_chars=240)
    if lang == "zh-HK":
        return f"預覽已就緒：{clean_summary}。請確認以儲存，或放棄以取消。"
    if lang == "yue":
        return f"預覽準備好：{clean_summary}。確認就 save 低，或者取消就唔改。"
    if lang == "zh-CN":
        return f"预览已就绪：{clean_summary}。请确认以保存，或放弃以取消。"
    return f"Preview ready: {clean_summary}. Confirm to save or discard to cancel."


def restore_backup_popup_body(
    *,
    lang: PopupLanguage,
    essay_id: str,
    created_at: object = None,
) -> tuple[str, str]:
    clean_id = sanitize_popup_line(essay_id, max_chars=80) if isinstance(essay_id, str) else ""
    saved_label = format_backup_timestamp(created_at)
    if lang == "zh-HK":
        target = f"{clean_id} " if clean_id else ""
        if saved_label:
            summary = f"還原 {target}在 {saved_label} 儲存的備份"
            preview = f"這將還原 {target}於 {saved_label} 建立的已驗證備份，並覆寫目前的草稿進度。"
        else:
            summary = f"還原 {target}已儲存的備份"
            preview = f"這將還原 {target}的已驗證備份，並覆寫目前的草稿進度。"
        return summary, preview
    if lang == "yue":
        target = f"{clean_id} " if clean_id else ""
        if saved_label:
            summary = f"還原 {target}喺 {saved_label} save 低嘅 backup"
            preview = (
                f"呢個會還原 {target}喺 {saved_label} 整好嘅 backup，會蓋過依家份 draft 進度。"
            )
        else:
            summary = f"還原 {target}save 低咗嘅 backup"
            preview = f"呢個會還原 {target}嘅 backup，會蓋過依家份 draft 進度。"
        return summary, preview
    if lang == "zh-CN":
        target = f"{clean_id} " if clean_id else ""
        if saved_label:
            summary = f"还原 {target}在 {saved_label} 保存的备份"
            preview = f"这将还原 {target}于 {saved_label} 创建的已验证备份，并覆盖当前的草稿进度。"
        else:
            summary = f"还原 {target}已保存的备份"
            preview = f"这将还原 {target}的已验证备份，并覆盖当前的草稿进度。"
        return summary, preview
    target = f"for {clean_id}" if clean_id else "for this essay"
    if saved_label:
        summary = f"Restore saved backup {target} ({saved_label})"
        preview = (
            f"Restore the verified backup saved {saved_label} {target} "
            "and overwrite your current draft state."
        )
    else:
        summary = f"Restore saved backup {target}"
        preview = f"Restore the verified backup {target} and overwrite your current draft state."
    return summary, preview


def _format_delete_target(module: str, version: object, *, is_module: bool) -> str:
    if is_module:
        return module
    if isinstance(version, int) and not isinstance(version, bool) and version >= 1:
        return f"{module}-{version}"
    if isinstance(version, str):
        clean_ver = sanitize_popup_line(version, max_chars=80)
        if clean_ver:
            if clean_ver.isdigit():
                return f"{module}-{clean_ver}"
            if clean_ver.startswith(f"{module}-") or _SEQ_ID_RE.fullmatch(clean_ver):
                return clean_ver
            return clean_ver
    return module


def delete_popup_body(
    *,
    lang: PopupLanguage,
    module: str,
    version: object = None,
    is_module: bool = False,
    scope_preview: str = "",
) -> tuple[str, str]:
    clean_mod = sanitize_popup_line(module, max_chars=80) if isinstance(module, str) else ""
    if not clean_mod:
        clean_mod = default_module_label(lang)
    target = _format_delete_target(clean_mod, version, is_module=is_module)
    scope_lines = [
        cleaned
        for raw_ln in scope_preview.splitlines()[:6]
        if (cleaned := sanitize_popup_line(raw_ln, max_chars=160))
    ]
    if lang == "zh-HK":
        if is_module:
            summary = f"刪除科目 {clean_mod}"
            base = f"永久刪除科目 {clean_mod} 及其所有未封存的版本。"
        else:
            summary = f"刪除 {target}"
            base = f"永久刪除文章版本 {target}。"
        if scope_lines:
            return summary, "\n".join([base, "刪除範圍：", *scope_lines])
        return summary, base
    if lang == "yue":
        if is_module:
            summary = f"刪走成科 {clean_mod}"
            base = f"永久刪走 {clean_mod} 成科同入面所有未封存嘅版本。"
        else:
            summary = f"刪走 {target}"
            base = f"永久刪走呢份文（{target}）。"
        if scope_lines:
            return summary, "\n".join([base, "刪除範圍：", *scope_lines])
        return summary, base
    if lang == "zh-CN":
        if is_module:
            summary = f"删除课程 {clean_mod}"
            base = f"永久删除课程 {clean_mod} 及其所有未归档的版本。"
        else:
            summary = f"删除 {target}"
            base = f"永久删除论文版本 {target}。"
        if scope_lines:
            return summary, "\n".join([base, "删除范围：", *scope_lines])
        return summary, base
    if is_module:
        summary = f"Delete module {clean_mod}"
        base = f"Permanently delete module {clean_mod}."
    else:
        summary = f"Delete {target}"
        base = f"Permanently delete {target}."
    if scope_lines:
        return summary, "\n".join([base, "Scope:", *scope_lines])
    return summary, base


_PLAN_SUMMARY_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:Approve brief and argument plan for (.+?)"
    r"|確認 (.+?) 的題目要求與論點計劃"
    r"|確認 (.+?) 嘅題目要求同 plan"
    r"|确认 (.+?) 的题目要求与论点计划)$"
)
_DRAFT_SUMMARY_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:Approve (?:AI-)?reviewed draft of (.+?) for final Word export"
    r"|確認 (.+?) 已由 AI 審閱的草稿並匯出最終 Word 檔案"
    r"|確認 (.+?) 由 AI reviewer check 完嘅 draft 並出 Word 檔"
    r"|确认 (.+?) 已由 AI 审阅的草稿并导出最终 Word 文件)$"
)

_PLAN_LABEL_PAIRS: Final[tuple[tuple[str, tuple[str, ...]], ...]] = (
    ("question", ("Question:", "題目：", "题目：")),
    ("word_band", ("Word band:", "字數範圍：", "字数范围：")),
    (
        "thesis",
        ("Thesis / purpose:", "中心論點／目的：", "中心論點／方向：", "中心论点／目的："),
    ),
    ("claims", ("Planned claims:", "計劃論點數：", "计划论点数：")),
    (
        "disagree",
        (
            "Where opened papers disagree:",
            "已開啟文獻的分歧：",
            "已開文獻有分歧嘅地方：",
            "已打开文献的分歧：",
        ),
    ),
    (
        "warnings",
        (
            "Plan evidence checks to review:",
            "需檢視的計劃證據提示：",
            "plan 證據提提你：",
            "需检查的计划证据提示：",
        ),
    ),
)

_PLAN_TARGET_LABELS: Final[dict[PopupLanguage, dict[str, str]]] = {
    "zh-HK": {
        "question": "題目：",
        "word_band": "字數範圍：",
        "thesis": "中心論點／目的：",
        "claims": "計劃論點數：",
        "disagree": "已開啟文獻的分歧：",
        "warnings": "需檢視的計劃證據提示：",
    },
    "yue": {
        "question": "題目：",
        "word_band": "字數範圍：",
        "thesis": "中心論點／方向：",
        "claims": "計劃論點數：",
        "disagree": "已開文獻有分歧嘅地方：",
        "warnings": "plan 證據提提你：",
    },
    "zh-CN": {
        "question": "题目：",
        "word_band": "字数范围：",
        "thesis": "中心论点／目的：",
        "claims": "计划论点数：",
        "disagree": "已打开文献的分歧：",
        "warnings": "需检查的计划证据提示：",
    },
}

_DRAFT_LABEL_PAIRS: Final[tuple[tuple[str, tuple[str, ...]], ...]] = (
    ("title", ("Title:", "標題：", "标题：")),
    ("words", ("Body words:", "正文字數：", "正文字数：")),
    ("sections", ("Sections:", "章節數：", "章节数：")),
    ("cited", ("Cited verified sources:", "已引用驗證文獻：", "已引用验证文献：")),
    (
        "briefing",
        (
            "Examiner briefing:",
            "AI rubric briefing (not a grade):",
            "AI 評分準則簡報（非評分）：",
            "AI rubric 簡報（唔係分數）：",
            "AI 评分标准简报（非评分）：",
        ),
    ),
)

_DRAFT_TARGET_LABELS: Final[dict[PopupLanguage, dict[str, str]]] = {
    "zh-HK": {
        "title": "標題：",
        "words": "正文字數：",
        "sections": "章節數：",
        "cited": "已引用驗證文獻：",
        "briefing": "AI 評分準則簡報（非評分）：",
    },
    "yue": {
        "title": "標題：",
        "words": "正文字數：",
        "sections": "章節數：",
        "cited": "已引用驗證文獻：",
        "briefing": "AI rubric 簡報（唔係分數）：",
    },
    "zh-CN": {
        "title": "标题：",
        "words": "正文字数：",
        "sections": "章节数：",
        "cited": "已引用验证文献：",
        "briefing": "AI 评分标准简报（非评分）：",
    },
}


def _match_label_line(
    line: str, pairs: tuple[tuple[str, tuple[str, ...]], ...]
) -> tuple[str, str] | None:
    for key, prefixes in pairs:
        for prefix in prefixes:
            if line.startswith(prefix):
                return key, sanitize_popup_line(line[len(prefix) :].strip(), max_chars=360)
    return None


def _first_match_group(match: re.Match[str] | None) -> str:
    if match is None:
        return ""
    for grp in match.groups():
        if isinstance(grp, str) and grp.strip():
            return sanitize_popup_line(grp, max_chars=80)
    return ""


def relocalize_approve_plan_body(
    *,
    lang: PopupLanguage,
    summary: str,
    diff_preview: str,
) -> tuple[str, str] | None:
    """Re-localize a recognized ``approve_plan`` summary/preview when switching languages."""
    if lang == "en":
        return None
    sum_match = _PLAN_SUMMARY_RE.fullmatch(summary.strip())
    raw_lines = diff_preview.splitlines()
    matched_any_label = any(_match_label_line(ln.strip(), _PLAN_LABEL_PAIRS) for ln in raw_lines)
    if sum_match is None and not matched_any_label:
        return None

    essay_id = _first_match_group(sum_match)
    if essay_id:
        if lang == "zh-HK":
            new_summary = f"確認 {essay_id} 的題目要求與論點計劃"
        elif lang == "yue":
            new_summary = f"確認 {essay_id} 嘅題目要求同 plan"
        else:
            new_summary = f"确认 {essay_id} 的题目要求与论点计划"
    else:
        new_summary = sanitize_popup_line(summary, max_chars=200)

    labels = _PLAN_TARGET_LABELS[lang]
    new_lines: list[str] = []
    for raw_ln in raw_lines:
        stripped = raw_ln.strip()
        if not stripped:
            continue
        hit = _match_label_line(stripped, _PLAN_LABEL_PAIRS)
        if hit is not None:
            key, val = hit
            if key in {"disagree", "warnings"}:
                new_lines.append(labels[key])
            elif key == "word_band":
                wb = _WORD_BAND_EN_RE.fullmatch(val)
                if wb is not None:
                    lo, hi, tgt = wb.groups()
                    if lang == "zh-CN":
                        new_lines.append(f"{labels[key]}{lo}–{hi} 字（目标 {tgt} 字）")
                    else:
                        new_lines.append(f"{labels[key]}{lo}–{hi} 字（目標 {tgt} 字）")
                else:
                    new_lines.append(f"{labels[key]}{val}")
            else:
                new_lines.append(f"{labels[key]}{val}")
        else:
            new_lines.append(sanitize_popup_line(stripped, max_chars=180))
    return new_summary, "\n".join(new_lines)


def relocalize_approve_draft_body(
    *,
    lang: PopupLanguage,
    summary: str,
    diff_preview: str,
) -> tuple[str, str] | None:
    """Re-localize a recognized ``approve_draft`` summary/preview when switching languages."""
    if lang == "en":
        return None
    sum_match = _DRAFT_SUMMARY_RE.fullmatch(summary.strip())
    raw_lines = diff_preview.splitlines()
    matched_any_label = any(
        _match_label_line(ln.strip(), _DRAFT_LABEL_PAIRS)
        or _VISUALS_HEADER_RE.fullmatch(ln.strip())
        for ln in raw_lines
    )
    if sum_match is None and not matched_any_label:
        return None

    essay_id = _first_match_group(sum_match)
    if essay_id:
        if lang == "zh-HK":
            new_summary = f"確認 {essay_id} 已由 AI 審閱的草稿並匯出最終 Word 檔案"
        elif lang == "yue":
            new_summary = f"確認 {essay_id} 由 AI reviewer check 完嘅 draft 並出 Word 檔"
        else:
            new_summary = f"确认 {essay_id} 已由 AI 审阅的草稿并导出最终 Word 文件"
    else:
        new_summary = sanitize_popup_line(summary, max_chars=200)

    labels = _DRAFT_TARGET_LABELS[lang]
    new_lines: list[str] = []
    for raw_ln in raw_lines:
        stripped = raw_ln.strip()
        if not stripped:
            continue
        vis_hdr = _VISUALS_HEADER_RE.fullmatch(stripped)
        if vis_hdr is not None:
            count_str = next((g for g in vis_hdr.groups() if g is not None), "0")
            new_lines.append(visual_preview_header(int(count_str), lang))
            continue
        vis_more = _VISUALS_MORE_RE.fullmatch(stripped)
        if vis_more is not None:
            rem_str = next((g for g in vis_more.groups() if g is not None), "0")
            new_lines.append(visual_preview_more(int(rem_str), lang))
            continue
        hit = _match_label_line(stripped, _DRAFT_LABEL_PAIRS)
        if hit is not None:
            key, val = hit
            new_lines.append(f"{labels[key]}{val}")
        else:
            new_lines.append(sanitize_popup_line(stripped, max_chars=180))
    return new_summary, "\n".join(new_lines)


def reopen_module_popup_body(
    *,
    lang: PopupLanguage,
    module: str,
    parent_id: str,
    parent_num: object,
    child_id: str,
    child_num: object,
    target_stage: int,
    fresh_start: bool,
    edited_docx_name: str = "",
) -> tuple[str, str, list[str]]:
    stage_label = localized_stage_label(target_stage, lang)
    if lang == "zh-HK":
        lines = [
            f"科目 {module} 目前已封存。",
            f"第 {parent_num} 版（{parent_id}）會保持永久封存且不會被修改。",
        ]
        if fresh_start:
            lines.append(
                f"第 {child_num} 版（{child_id}）會從階段 {target_stage} — {stage_label} 重新開始。"
            )
            lines.append("保留你的功課要求、語氣設定、研究檔案與紀錄；清除舊計劃及草稿。")
            summary = (
                f"{module} 已封存。確認以重新開啟 {module} 並從階段 {target_stage}（{stage_label}）"
                f"重新開始第 {child_num} 版（{child_id}），同時保持第 {parent_num} 版（{parent_id}）永久封存。"
            )
            ret_summary = (
                f"{module} 已封存。確認以重新開啟 {module} 並從階段 {target_stage}（{stage_label}）"
                f"重新開始第 {child_num} 版，同時保持第 {parent_num} 版永久封存，或取消以保持兩者不變。"
            )
        else:
            lines.append(
                f"第 {child_num} 版（{child_id}）會在階段 {target_stage} — {stage_label} 開啟。"
            )
            if edited_docx_name:
                lines.append(f"已修改的 Word 檔案：{edited_docx_name}")
            summary = (
                f"{module} 已封存。確認以重新開啟 {module} 並開始第 {child_num} 版（{child_id}），"
                f"同時保持第 {parent_num} 版（{parent_id}）永久封存。"
            )
            ret_summary = (
                f"{module} 已封存。確認以重新開啟 {module} 並開始第 {child_num} 版，"
                f"同時保持第 {parent_num} 版永久封存，或取消以保持兩者不變。"
            )
        return summary, ret_summary, lines

    if lang == "yue":
        lines = [
            f"{module} 呢科依家已封存。",
            f"第 {parent_num} 版（{parent_id}）會繼續永久封存，完全唔會郁。",
        ]
        if fresh_start:
            lines.append(
                f"第 {child_num} 版（{child_id}）會喺階段 {target_stage} — {stage_label} 重新開始。"
            )
            lines.append("留返功課要求、語氣、研究檔案同紀錄；清走舊 plan 同 draft。")
            summary = (
                f"{module} 已封存。確認開返 {module} 兼喺階段 {target_stage}（{stage_label}）"
                f"重新開第 {child_num} 版（{child_id}），第 {parent_num} 版（{parent_id}）會繼續永久封存。"
            )
            ret_summary = (
                f"{module} 已封存。確認開返 {module} 兼喺階段 {target_stage}（{stage_label}）"
                f"重新開第 {child_num} 版，第 {parent_num} 版繼續封存唔郁，或者取消、兩邊都唔郁。"
            )
        else:
            lines.append(
                f"第 {child_num} 版（{child_id}）會喺階段 {target_stage} — {stage_label} 開。"
            )
            if edited_docx_name:
                lines.append(f"你改過嘅 Word 檔：{edited_docx_name}")
            summary = (
                f"{module} 已封存。確認開返 {module} 兼開第 {child_num} 版（{child_id}），"
                f"第 {parent_num} 版（{parent_id}）會繼續永久封存。"
            )
            ret_summary = (
                f"{module} 已封存。確認開返 {module} 兼開第 {child_num} 版，"
                f"第 {parent_num} 版繼續封存唔郁，或者取消、兩邊都唔郁。"
            )
        return summary, ret_summary, lines

    if lang == "zh-CN":
        lines = [
            f"课程 {module} 当前已归档。",
            f"第 {parent_num} 版（{parent_id}）将保持永久归档且不会被修改。",
        ]
        if fresh_start:
            lines.append(
                f"第 {child_num} 版（{child_id}）将从阶段 {target_stage} — {stage_label} 重新开始。"
            )
            lines.append("保留你的作业要求、语气设置、研究文件与记录；清除旧计划和草稿。")
            summary = (
                f"{module} 已归档。确认以重新打开 {module} 并从阶段 {target_stage}（{stage_label}）"
                f"重新开始第 {child_num} 版（{child_id}），同时保持第 {parent_num} 版（{parent_id}）永久归档。"
            )
            ret_summary = (
                f"{module} 已归档。确认以重新打开 {module} 并从阶段 {target_stage}（{stage_label}）"
                f"重新开始第 {child_num} 版，同时保持第 {parent_num} 版永久归档，或取消以保持两者不变。"
            )
        else:
            lines.append(
                f"第 {child_num} 版（{child_id}）将在阶段 {target_stage} — {stage_label} 打开。"
            )
            if edited_docx_name:
                lines.append(f"已修改的 Word 文件：{edited_docx_name}")
            summary = (
                f"{module} 已归档。确认以重新打开 {module} 并开始第 {child_num} 版（{child_id}），"
                f"同时保持第 {parent_num} 版（{parent_id}）永久归档。"
            )
            ret_summary = (
                f"{module} 已归档。确认以重新打开 {module} 并开始第 {child_num} 版，"
                f"同时保持第 {parent_num} 版永久归档，或取消以保持两者不变。"
            )
        return summary, ret_summary, lines

    lines = [
        f"Module {module} is currently archived.",
        f"Version {parent_num} ({parent_id}) will stay permanently archived and untouched.",
    ]
    if fresh_start:
        lines.append(
            f"Version {child_num} ({child_id}) will start fresh at Stage {target_stage} — {stage_label}."
        )
        lines.append(
            "Keeps your brief, voice profile, research files, and provenance; clears the old plan and draft."
        )
        summary = (
            f"{module} is archived. Confirm to reopen {module} and start Version {child_num} "
            f"({child_id}) fresh at Stage {target_stage} ({stage_label}) — "
            "keeping your brief, voice profile, research files, and provenance while "
            "clearing the old plan and draft — and leaving "
            f"Version {parent_num} ({parent_id}) permanently archived."
        )
        ret_summary = (
            f"{module} is archived. Confirm to reopen {module} and start Version {child_num} "
            f"fresh at Stage {target_stage} ({stage_label}) while keeping "
            f"Version {parent_num} permanently archived, or cancel to leave both untouched."
        )
    else:
        lines.append(
            f"Version {child_num} ({child_id}) will open at Stage {target_stage} — {stage_label}."
        )
        if edited_docx_name:
            lines.append(f"Edited Word file: {edited_docx_name}")
        summary = (
            f"{module} is archived. Confirm to reopen {module} and start Version {child_num} "
            f"({child_id}) while keeping Version {parent_num} ({parent_id}) permanently archived."
        )
        ret_summary = (
            f"{module} is archived. Confirm to reopen {module} and start Version {child_num} "
            f"while keeping Version {parent_num} permanently archived, or cancel to leave both untouched."
        )
    return summary, ret_summary, lines


def roll_forward_popup_body(
    *,
    lang: PopupLanguage,
    parent_id: str,
    parent_num: object,
    child_id: str,
    child_num: object,
    target_stage: int,
    fresh_start: bool,
    parent_archived: bool,
    edited_docx_name: str = "",
) -> tuple[str, list[str]]:
    stage_label = localized_stage_label(target_stage, lang)
    if lang == "zh-HK":
        parent_state = "已封存且不會被修改" if parent_archived else "保持不變"
        if fresh_start:
            lines = [
                f"上一版本：{parent_id}（{parent_state}）",
                f"新版本：{child_id}",
                f"起始階段：階段 {target_stage} — {stage_label}（重新開始）",
                "保留：功課要求、語氣設定、研究檔案與紀錄。",
                "清除：舊論點計劃、微型寫作單、草稿及審閱結果。",
            ]
            lead = (
                f"你已完成的作品（第 {parent_num} 版）已安全封存且不會被修改。"
                f"要從階段 {target_stage}（{stage_label}）重新開始第 {child_num} 版（{child_id}），"
                "保留功課要求、語氣設定、研究檔案與紀錄，並清除舊計劃及草稿嗎？"
                if parent_archived
                else f"第 {parent_num} 版會保持不變。要從階段 {target_stage}（{stage_label}）重新開始第 {child_num} 版（{child_id}），"
                "保留功課要求、語氣設定、研究檔案與紀錄，並清除舊計劃及草稿嗎？"
            )
            return lead, lines
        lines = [
            f"上一版本：{parent_id}（{parent_state}）",
            f"新版本：{child_id}",
            f"建議階段：階段 {target_stage} — {stage_label}",
        ]
        if edited_docx_name:
            lines.append(f"已修改的 Word 檔案：{edited_docx_name}")
        lead = (
            f"你已完成的作品（第 {parent_num} 版）已安全封存且不會被修改。"
            f"要從階段 {target_stage}（{stage_label}）開始第 {child_num} 版（{child_id}）嗎？"
            if parent_archived
            else f"第 {parent_num} 版會保持不變。要從階段 {target_stage}（{stage_label}）開始第 {child_num} 版（{child_id}）嗎？"
        )
        return lead, lines

    if lang == "yue":
        parent_state = "已封存，唔會郁" if parent_archived else "唔會郁"
        if fresh_start:
            lines = [
                f"上一版：{parent_id}（{parent_state}）",
                f"新版：{child_id}",
                f"起始階段：階段 {target_stage} — {stage_label}（由頭做過）",
                "留返：功課要求、語氣、研究檔案同紀錄。",
                "清走：舊 plan、微型寫作單、draft 同審閱結果。",
            ]
            lead = (
                f"你做完嗰份第 {parent_num} 版已經安全封存咗，完全唔會郁。"
                f"係咪要喺階段 {target_stage}（{stage_label}）重新開第 {child_num} 版（{child_id}），"
                "留返功課要求、語氣、研究檔案同紀錄，清走舊 plan 同 draft？"
                if parent_archived
                else f"第 {parent_num} 版完全唔會郁。係咪要喺階段 {target_stage}（{stage_label}）重新開第 {child_num} 版（{child_id}），"
                "留返功課要求、語氣、研究檔案同紀錄，清走舊 plan 同 draft？"
            )
            return lead, lines
        lines = [
            f"上一版：{parent_id}（{parent_state}）",
            f"新版：{child_id}",
            f"建議階段：階段 {target_stage} — {stage_label}",
        ]
        if edited_docx_name:
            lines.append(f"你改過嘅 Word 檔：{edited_docx_name}")
        lead = (
            f"你做完嗰份第 {parent_num} 版已經安全封存咗，完全唔會郁。"
            f"係咪要喺階段 {target_stage}（{stage_label}）開第 {child_num} 版（{child_id}）？"
            if parent_archived
            else f"第 {parent_num} 版完全唔會郁。係咪要喺階段 {target_stage}（{stage_label}）開第 {child_num} 版（{child_id}）？"
        )
        return lead, lines

    if lang == "zh-CN":
        parent_state = "已归档且不会被修改" if parent_archived else "保持不变"
        if fresh_start:
            lines = [
                f"上一版本：{parent_id}（{parent_state}）",
                f"新版本：{child_id}",
                f"起始阶段：阶段 {target_stage} — {stage_label}（重新开始）",
                "保留：作业要求、语气设置、研究文件与记录。",
                "清除：旧论点计划、微型写作单、草稿及审阅结果。",
            ]
            lead = (
                f"你已完成的作品（第 {parent_num} 版）已安全归档且不会被修改。"
                f"要从阶段 {target_stage}（{stage_label}）重新开始第 {child_num} 版（{child_id}），"
                "保留作业要求、语气设置、研究文件与记录，并清除旧计划和草稿吗？"
                if parent_archived
                else f"第 {parent_num} 版将保持不变。要从阶段 {target_stage}（{stage_label}）重新开始第 {child_num} 版（{child_id}），"
                "保留作业要求、语气设置、研究文件与记录，并清除旧计划和草稿吗？"
            )
            return lead, lines
        lines = [
            f"上一版本：{parent_id}（{parent_state}）",
            f"新版本：{child_id}",
            f"建议阶段：阶段 {target_stage} — {stage_label}",
        ]
        if edited_docx_name:
            lines.append(f"已修改的 Word 文件：{edited_docx_name}")
        lead = (
            f"你已完成的作品（第 {parent_num} 版）已安全归档且不会被修改。"
            f"要从阶段 {target_stage}（{stage_label}）开始第 {child_num} 版（{child_id}）吗？"
            if parent_archived
            else f"第 {parent_num} 版将保持不变。要从阶段 {target_stage}（{stage_label}）开始第 {child_num} 版（{child_id}）吗？"
        )
        return lead, lines

    if fresh_start:
        lines = [
            f"Parent version: {parent_id} ({'archived and untouched' if parent_archived else 'unchanged'})",
            f"New version: {child_id}",
            f"Starting stage: Stage {target_stage} — {stage_label} (fresh start)",
            "Keeps: brief, voice profile, research files, and provenance.",
            "Clears: old argument plan, writing sheet, draft, and review verdicts.",
        ]
        lead = (
            f"Your finished essay (Version {parent_num}) is safely archived and won't be changed. "
            f"Start Version {child_num} ({child_id}) fresh at Stage {target_stage} "
            f"({stage_label}), keeping your brief, voice profile, research files, and "
            "provenance while clearing the old plan and draft?"
            if parent_archived
            else f"Version {parent_num} stays untouched. Start Version {child_num} ({child_id}) "
            f"fresh at Stage {target_stage} ({stage_label}), keeping your brief, voice "
            "profile, research files, and provenance while clearing the old plan and draft?"
        )
        return lead, lines
    lines = [
        f"Parent version: {parent_id} ({'archived and untouched' if parent_archived else 'unchanged'})",
        f"New version: {child_id}",
        f"Recommended stage: Stage {target_stage} — {stage_label}",
    ]
    if edited_docx_name:
        lines.append(f"Edited Word file: {edited_docx_name}")
    lead = (
        f"Your finished essay (Version {parent_num}) is safely archived and won't be changed. "
        f"Start Version {child_num} ({child_id}) at Stage {target_stage} "
        f"({stage_label})?"
        if parent_archived
        else f"Version {parent_num} stays untouched. Start Version {child_num} ({child_id}) "
        f"at Stage {target_stage} ({stage_label})?"
    )
    return lead, lines
