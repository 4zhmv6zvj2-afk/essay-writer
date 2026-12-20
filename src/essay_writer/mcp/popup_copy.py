"""Localized copy tables for native MCP Form Elicitation popups.

Pure zero-IO leaf module supporting ``en``, ``zh-HK``, ``yue``, and ``zh-CN``.
English strings stay byte-for-byte identical to the original prompt wording.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

PopupLanguage = Literal["en", "zh-HK", "yue", "zh-CN"]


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
                "Approve this reviewed draft to create your final Word file, or decline to request revisions."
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
            header="檢查點 1 — 核准作文計劃",
            decision_title="核准計劃",
            decision_description="核准這份作文大綱以開始起草英文草稿，或暫不核准以先作修改。",
            option_titles=("核准計劃並開始起草", "暫不核准 — 先修改計劃"),
            note_title="備註（選填）",
            note_description="選填：希望調整的論點或修改意見。",
        ),
        "writing_sheet_skip": CheckpointPopupCopy(
            header="檢查點 3 — 微型寫作單",
            decision_title="寫作風格單",
            decision_description="略過簡短的微型寫作單並立即開始起草，或取消以先填寫你的個人論點筆記。",
            option_titles=("略過寫作單並開始起草", "取消 — 先填寫寫作單"),
            note_title="備註（選填）",
            note_description="選填：略過原因或語氣偏好。",
        ),
        "approve_draft": CheckpointPopupCopy(
            header="檢查點 4 — 核准最終草稿",
            decision_title="最終草稿核准",
            decision_description="核准這份已審閱的英文草稿以匯出最終 Word 檔案，或暫不核准以要求修改。",
            option_titles=("核准最終草稿並匯出 Word", "暫不核准 — 要求修改"),
            note_title="備註（選填）",
            note_description="選填：如希望先修改，請簡述調整內容。",
        ),
        "delete_project": CheckpointPopupCopy(
            header="刪除作文版本",
            decision_title="確認刪除",
            decision_description="永久刪除此作文項目，或取消以保留檔案。",
            option_titles=("永久刪除作文", "取消 — 保留作文"),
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
            decision_description="睇啱呢份 check 好嘅英文 draft 就可以出 Word 檔，或者先唔確認、執多轉。",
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
            decision_title="写作风格单",
            decision_description="跳过简短的微型写作单并立即开始起草，或取消以先填写你的个人论点笔记。",
            option_titles=("跳过写作单并开始起草", "取消 — 先填写写作单"),
            note_title="备注（选填）",
            note_description="选填：跳过原因或语气偏好。",
        ),
        "approve_draft": CheckpointPopupCopy(
            header="检查点 4 — 确认最终草稿",
            decision_title="最终草稿确认",
            decision_description="确认这份已审阅的英文草稿以导出最终 Word 文件，或暂不确认以要求修改。",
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
        source_desc = "你修改後的 Word 檔案" if from_docx else "你已儲存的作文"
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
                        f"{prefix}我會由階段 1（題目同語氣）由頭開第 {child_num} 版，留返你啲研究檔案同紀錄，"
                        "清走舊 plan 同 draft；你都可以喺「其他階段」打「階段 2」（資料同 plan）。"
                    ),
                    decision_title="由邊個階段開始",
                    decision_description=(
                        f"由階段 1（題目同語氣）由頭開第 {child_num} 版去改功課要求或者文風（留返研究檔案同紀錄），"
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
                    f"{prefix}我會由階段 2（資料同 plan）由頭開第 {child_num} 版，留返功課要求、語氣、研究檔案同紀錄，"
                    "清走舊 plan 同 draft；如果想連要求同語氣都改，可以喺「其他階段」打「階段 1」。"
                ),
                decision_title="由邊個階段開始",
                decision_description=(
                    f"由階段 2（資料同 plan）由頭開第 {child_num} 版，留返功課要求、語氣、研究檔案同紀錄，同埋清走舊 plan 同 draft，"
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
                f"{prefix}我會用{source_desc}開第 {child_num} 版 — 揀階段 4 去 check 同修改你改過嘅地方，"
                "或者喺「其他階段」打階段 1（題目）、階段 2（資料同 plan）或者階段 3（寫 draft）。"
            ),
            decision_title="由邊個階段開始",
            decision_description=(
                f"揀階段 4（檢查同修改）去 check 返改過嘅地方，或者取消、留返第 {parent_num} 版唔郁。"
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
            "或者打「階段 1」一齊改要求同語氣。由頭做過唔可以跳去階段 3–5。"
            if fresh_start
            else "唔填都得：留空就用揀咗嘅階段（預設階段 4），或者打階段 1（題目）、階段 2（資料同 plan）或者階段 3（寫 draft）。"
        )
        return RollForwardPopupCopy(
            header=f"開返已封存嘅科 — {module}",
            lead="",
            decision_title="開返已封存嘅科",
            decision_description=(
                f"開返 {module} 同埋開第 {child_num} 版，第 {parent_num} 版會繼續永久封存，"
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
