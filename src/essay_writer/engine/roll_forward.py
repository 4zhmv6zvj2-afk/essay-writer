"""Pure roll-forward stage parser and atomic child-version builder for essay-writer vNext.

Creates a fresh child version (e.g. ``MOD101-2``) from an existing version (e.g. ``MOD101-1``)
without ever mutating the parent version folder or database:
- Parses human stage descriptions for Stages 1–4 while refusing Stage 5 / Compile / Complete /
  Archive jumps with plain-English explanations.
- Copies the parent folder cleanly into a staging directory (excluding old compiled deliverables,
  writing sheets, lock files, and legacy artifacts), optionally imports an edited ``.docx`` via
  ``word_import``, atomically resets ``sequence.db`` via ``reset_for_roll_forward``, and publishes
  the child directory with ``os.replace``.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import stat
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from essay_writer.domain.ir import EvidenceCatalog
from essay_writer.engine.fsm import compute_phase
from essay_writer.engine.word_import import WordImportResult, import_edited_word_manuscript
from essay_writer.prompt_loader import UNTRUSTED_FENCE
from essay_writer.store.sequence_db import (
    DRAFT_JSON_NAME,
    SEQUENCE_DB_NAME,
    SOURCES_NAME,
    SequenceStore,
    run_readonly_safe,
)
from essay_writer.word.docx_primitives import read_docx_bytes_bounded
from essay_writer.workspace.durable import file_lock, is_link, refuse_repo_write, replace_bytes
from essay_writer.workspace.paths import (
    STAGE_POINTER_REL,
    STATE_FILENAME,
    archived_path,
    essay_dir,
    essay_id_error,
    has_symlink_ancestor,
    is_archived,
    last_saved_path,
    path_has_symlink_from,
    read_last_saved,
    refuse_absolute_symlink_chain,
    resolve_upload_source_path,
    sequence_dir,
    sequence_numbers,
    workspace_root,
    write_last_saved,
)
from essay_writer.workspace.vnext_projects import (
    normalize_version_target,
    parse_sequence_id,
    unarchive_module_direct,
)

ROLL_FORWARD_STAGE_NAMES: Final[dict[int, str]] = {
    1: "Brief and voice",
    2: "Evidence and plan",
    3: "Writing sheet and drafting",
    4: "Verify and revise",
}

_STAGE_PREFIX_RE: Final[re.Pattern[str]] = re.compile(r"^(?:stage|phase)(?:[\s:\-]+|(?=\d))")
_POLITE_PREFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:我想要|我想|我要|請幫我|请帮我|幫我|帮我|麻煩你|麻烦你|麻煩|麻烦|想|要|請|请)\s*+"
)
_LEADING_INTENT_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:(?:我想要|我想|我要|請幫我|请帮我|幫我|帮我|麻煩你|麻烦你|麻煩|麻烦|想|要|請|请)\s*+)?"
    r"(?:(?:直接|立即|重新)\s*+)?"
    r"(?:(?:改返去?|返去|回去|回到|跳去|跳到|轉去|转去|轉到|转到|去|由|從|从)\s*+)?"
)
_QTY_UNIT_LOOKAHEAD: Final[str] = (
    r"(?!\d|\s*+(?:(?:more|extra|additional|new|other|further)\s++)?"
    r"(?:%|pages?|words?|minutes?|mins?|items?|marks?|points?|pts?|"
    r"refs?|references?|sources?|citations?|paragraphs?|chars?|"
    r"字|頁|页|分鐘?|分钟?|篇|個|个|份|段|節|节|條|条)(?![a-z0-9]))"
)
_STAGE_ORDINAL_TAIL_GUARD: Final[str] = (
    r"(?:\s*+(?:階段|阶段|步|部分)|"
    r"(?!\d|\s*+(?:段|段落|句|句子|頁|页|行|章|節|节|個|个|篇|條|条|項|项|次|版|號|号|"
    r"年|月|日|周|週|題|题|字|分鐘?|分钟?|份|%)(?![a-z0-9]))(?![a-z0-9]))"
)
_PRE_EXPORT_TAIL_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![a-z0-9])(?:before|prior\s++to|pre[\s-])\s*+(?:final\s++)?"
    r"(?:export(?:ing)?|submi(?:t|tting|ssion)|compil(?:e|ing)|finali[sz](?:e|ing)|deliver(?:y|ing)?)(?![a-z0-9])"
)
_CJK_WS_RE: Final[re.Pattern[str]] = re.compile(r"(?<=[\u4e00-\u9fff])\s++(?=[\u4e00-\u9fff])")
_STAGE_5_INTENT_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:導出|导出|匯出|汇出|輸出|输出|完稿|定稿|完成|交稿|交功課|交功课|"
    r"成品|(?:最後|最后)(?!(?:[\s,，、:：\-的嘅一]{0,4}"
    r"(?:檢查|检查|核對|核对|修改|審閱|审阅|審核|审核|草稿|初稿|改文|改稿|"
    r"執|执|潤飾|润饰|潤色|润色|修訂|修订|覆核|复核|校對|校对|確認|确认|段|段落|句|部分)))|"
    r"出\s*+(?:word|pdf|docx|final|檔|档)|生成\s*+(?:word|pdf|docx)|"
    r"歸檔|归档|封存|提交|"
    r"(?:最終|最终)(?!\s*+(?:稿|草稿|初稿|檢查|检查|核對|核对|修改|審閱|审阅|審核|审核|"
    r"校對|校对|覆核|复核|潤色|润色|潤飾|润饰|修訂|修订|確認|确认))|"
    r"(?<![a-z0-9])(?:export|exporting|exported|compile|compiling|compiled|"
    r"finalize|finalise|finalized|finalised|finalizing|finalising|"
    r"submit|submitting|submission|archive|archiving|archived|"
    r"finish|finished|deliver|delivery|word\s++export|export\s++word|final\s++word)(?![a-z0-9])|"
    r"(?<![a-z0-9])(?:stage|phase)[\s:\-]*+5(?![a-z0-9])|"
    rf"(?:第\s*+[5五]{_STAGE_ORDINAL_TAIL_GUARD}|(?<![0-9一二三四])(?:階段|阶段)\s*+[5五]{_QTY_UNIT_LOOKAHEAD}|"
    r"(?<![0-9])[5五]\s*+(?:階段|阶段|步|部分)))"
)
_STAGE_5_STANDALONE_WORD_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:^|[-–—:：(\s\[\]「『【.、\"'“”‘’])word[.。!！?？]*+[)\]」』】\"'“”‘’.。!！?？]?$"
)
_STAGE_5_STANDALONE_EN_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:final|done|complete|completed|finished|word)$"
)
_STAGE_5_TAIL_CLAUSE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:^|[,，;；:：|=>→⇒\-–—(\[「『【\"'“”‘’]|(?<![a-z0-9])(?:then|and|or)(?![a-z0-9]))"
    r"\s*+(?:final|done|complete|completed|finished|word)"
    r"(?=\s*+(?:$|[,，;；.。!！?？)\]」』】\"'“”‘’]|(?<![a-z0-9])(?:then|and|or)(?![a-z0-9])))"
)
_STAGE_5_TAIL_END_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![a-z0-9])(?:final|done|complete|completed|finished|word)"
    r"[.。!！?？)\]」』】\"'“”‘’\s]*+$"
)
_STAGE_5_TRAILING_DIGIT_RE: Final[re.Pattern[str]] = re.compile(
    rf"(?<![0-9a-z一二三四五六七八九十零])[5五]{_QTY_UNIT_LOOKAHEAD}"
    r"[.。!！?？)\]」』】\"'“”‘’\s]*+$"
)
_STAGE_LEADING_SEP_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:[-–—~～到至/／、,，.&:;；|=>→⇒+\[\]()「」『』【】\"'“”‘’]++"
    r"|(?<![a-z0-9])(?:go\s++to|jump\s++to|move\s++to|skip\s++to|"
    r"back\s++to|return\s++to|switch\s++to|up\s++to|through|thru|plus|until|to|then|and|or)(?![a-z0-9])"
    r"|(?:跳去|跳到|轉去|轉到|转去|转到|返去|回去|回到|改返去?|去|或|與|与|及|同|和))\s*+"
)
_STAGE_BARE_DIGIT_TAIL_RE: Final[re.Pattern[str]] = re.compile(
    rf"([0-9一二三四五六七八九十零]){_QTY_UNIT_LOOKAHEAD}"
)
_OTHER_STAGE_MARKER_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:(?<![a-z0-9])(?:stage|phase)[\s:\-]*+([1-5])(?![0-9])|"
    rf"(?:第\s*+([1-5一二三四五]){_STAGE_ORDINAL_TAIL_GUARD}|(?:階段|阶段)\s*+([1-5一二三四五])))"
)
_NUMERIC_STAGE_WITH_LABEL_RE: Final[re.Pattern[str]] = re.compile(
    r"^([1-5])(?:(?P<sep>\s++|[.)、,，:：;；|=>\-–—~～/／&(\[「『【→⇒])(?P<tail>.*))?$"
)
_CN_STAGE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:第\s*+([1-5一二三四五])(?:\s*+(?P<unit>階段|阶段|步|部分))?|(?P<header>階段|阶段)\s*+([1-5一二三四五]))"
    r"(?P<tail>.*)$"
)
_CN_DIGIT_MAP: Final[dict[str, int]] = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5}
_WRAP_PAIRS: Final[tuple[tuple[str, str], ...]] = (
    ("「", "」"),
    ("『", "』"),
    ("“", "”"),
    ("‘", "’"),
    ('"', '"'),
    ("'", "'"),
    ("(", ")"),
    ("[", "]"),
    ("【", "】"),
)
_CN_DELIMITERS: Final[str] = " \t.)、,，:：;；|=>-–—~～/／&([「『【→⇒"
_EXPLICIT_LABEL_DELIMS: Final[frozenset[str]] = frozenset(".):：;；-–—([「『【、")
_CN_REVISE_VERB_PREFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:修改|改下|改返|改動|改动|改|執|执|核對|核对|檢查|检查|審閱|审阅|審核|审核|校對|校对|潤色|润色|潤飾|润饰|修訂|修订|睇)"
    r"(?:下|返|番)?\s*+"
)
_CN_ACTION_PREFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:重做|重寫|重写|重新|再寫|再写|再|寫|写|起|搵|找|查)(?:下|返|多啲|多点|多點|番)?\s*+"
)
_CN_DRAFT_NOUNS: Final[frozenset[str]] = frozenset({"草稿", "初稿", "正文", "內文", "内文"})
_CN_PAIR_SEP_RE: Final[re.Pattern[str]] = re.compile(r"(?:與|与|及|同|和|/|&)")
_CN_STAGE_NOUN_TO_ID: Final[dict[str, int]] = {
    **dict.fromkeys(
        (
            "題目",
            "题目",
            "要求",
            "功課要求",
            "功课要求",
            "作業要求",
            "作业要求",
            "簡介",
            "简介",
            "語氣",
            "语气",
            "文風",
            "文风",
            "風格",
            "风格",
        ),
        1,
    ),
    **dict.fromkeys(
        (
            "資料",
            "资料",
            "文獻",
            "文献",
            "參考資料",
            "参考资料",
            "計劃",
            "计划",
            "大綱",
            "大纲",
            "結構",
            "结构",
            "論點",
            "论点",
            "研究",
        ),
        2,
    ),
    **dict.fromkeys(
        (
            "寫作",
            "写作",
            "起草",
            "草稿",
            "初稿",
            "寫作單",
            "写作单",
            "草稿紙",
            "草稿纸",
            "正文",
            "內文",
            "内文",
        ),
        3,
    ),
    **dict.fromkeys(
        (
            "檢查",
            "检查",
            "修改",
            "潤色",
            "润色",
            "校對",
            "校对",
            "審閱",
            "审阅",
            "審核",
            "审核",
            "核對",
            "核对",
            "改動",
            "改动",
            "評審",
            "评审",
            "意見",
            "意见",
        ),
        4,
    ),
}

_STAGE_1_ALIASES: Final[frozenset[str]] = frozenset(
    {
        "1",
        "brief",
        "voice",
        "brief and voice",
        "brief & voice",
        "brief/voice",
        "assignment brief",
        "contract",
        "intake",
        "一",
        "改題目",
        "改题目",
        "改要求",
        "改語氣",
        "改语气",
    }
)
_STAGE_2_ALIASES: Final[frozenset[str]] = frozenset(
    {
        "2",
        "research",
        "sources",
        "evidence",
        "plan",
        "evidence and plan",
        "evidence & plan",
        "sources and plan",
        "sources & plan",
        "claim graph",
        "argument plan",
        "evidence graph",
        "二",
        "搵料",
        "搵資料",
        "重新計劃",
        "重新计划",
        "從頭計劃",
        "从头计划",
    }
)
_STAGE_3_ALIASES: Final[frozenset[str]] = frozenset(
    {
        "3",
        "draft",
        "drafting",
        "writing sheet",
        "micro writing sheet",
        "writing sheet and drafting",
        "writing sheet & drafting",
        "rewrite",
        "redraft",
        "三",
        "重寫",
        "重写",
        "再寫",
    }
)
_STAGE_4_ALIASES: Final[frozenset[str]] = frozenset(
    {
        "4",
        "verify",
        "revise",
        "review",
        "verify and revise",
        "verify & revise",
        "check",
        "gates",
        "independent review",
        "四",
        "改文",
        "改下",
        "執下",
        "睇下",
    }
)
_STAGE_5_BLOCKED_ALIASES: Final[frozenset[str]] = frozenset(
    {
        "5",
        "compile",
        "export",
        "word",
        "word export",
        "final",
        "final word",
        "final word export",
        "complete",
        "completed",
        "finished",
        "done",
        "archive",
        "archived",
        "compile and export",
        "submit",
        "五",
        "導出",
        "导出",
        "匯出",
        "汇出",
        "生成word",
        "生成 word",
        "最終",
        "最终",
        "完成",
        "完稿",
        "定稿",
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
    }
)

_STAGE_5_REFUSAL_MSG: Final[str] = (
    "I can't jump straight to final Word export because your edits haven't been checked or "
    "reviewed yet. Choose Stage 4 (Verify and revise) to check them first, or pick Stages 1–3 "
    "if you want to revisit your brief, sources, or drafting."
)
_STAGE_5_NEXT_STEP: Final[str] = (
    "Choose Stage 4 (Verify and revise), or pick Stage 1 (brief), Stage 2 (sources and plan), "
    "or Stage 3 (drafting)."
)
_UNRECOGNIZED_STAGE_MSG: Final[str] = (
    "I didn't recognise that stage. Choose Stage 4 (Verify and revise), or type Stage 1 (brief), "
    "Stage 2 (sources and plan), or Stage 3 (drafting)."
)
_FRESH_START_DOCX_REFUSAL_MSG: Final[str] = (
    "Fresh start cannot be combined with an edited Word (.docx) file. "
    "Remove the file to start fresh, or omit fresh_start to import your Word edits."
)
_FRESH_START_STAGE_REFUSAL_MSG: Final[str] = (
    "Fresh start can only begin at Stage 2 (Evidence and plan) or Stage 1 (Brief and voice). "
    "Omit fresh_start to revise an existing draft at Stage 3 or Stage 4."
)
_FRESH_START_STAGE_NEXT_STEP: Final[str] = (
    "Choose Stage 2 (Evidence and plan) or Stage 1 (Brief and voice) for a fresh start, "
    "or omit fresh_start for Stage 3 or Stage 4."
)

_EXCLUDED_COPY_DIRS: Final[frozenset[str]] = frozenset({".drafts", "backups"})
_EXCLUDED_COPY_ALL_DEPTH_FILES: Final[frozenset[str]] = frozenset(
    {
        SEQUENCE_DB_NAME,
        f"{SEQUENCE_DB_NAME}-journal",
        f"{SEQUENCE_DB_NAME}-wal",
        f"{SEQUENCE_DB_NAME}-shm",
        "debug.log",
        "debug.log.1",
        "ml-events.jsonl",
        "ml-events.jsonl.1",
        ".decision-audit-cache.json",
        ".decision-audit-provenance.json",
    }
)
_EXCLUDED_COPY_ROOT_FILES: Final[frozenset[str]] = frozenset(
    {
        "writing-sheet.docx",
        "imported-edits.docx",
        STATE_FILENAME,
        DRAFT_JSON_NAME,
        SOURCES_NAME,
        Path(STAGE_POINTER_REL).name,
    }
)
_EXCLUDED_COPY_EXACT_FILES: Final[frozenset[str]] = (
    _EXCLUDED_COPY_ROOT_FILES | _EXCLUDED_COPY_ALL_DEPTH_FILES
)
_EXCLUDED_DELIVERABLE_SUFFIXES: Final[tuple[str, ...]] = (
    "-final.docx",
    "-findings.docx",
    "-comments.docx",
    "-provenance.json",
)


class RollForwardStageError(ValueError):
    """Plain-English refusal raised when a roll-forward stage choice is invalid or blocked."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "invalid-roll-forward-stage",
        next_step: str = _STAGE_5_NEXT_STEP,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.next_step = next_step


def _strip_wrapping_quotes(text: str) -> str:
    current = text
    for _ in range(8):
        if len(current) < 2:
            break
        matched = False
        for open_ch, close_ch in _WRAP_PAIRS:
            if current[0] != open_ch or current[-1] != close_ch:
                continue
            inner = current[1:-1]
            if open_ch == close_ch:
                if open_ch in inner:
                    continue
            else:
                depth = 0
                balanced = True
                for ch in inner:
                    if ch == open_ch:
                        depth += 1
                    elif ch == close_ch:
                        depth -= 1
                        if depth < 0:
                            balanced = False
                            break
                if not balanced or depth != 0:
                    continue
            current = inner.strip()
            matched = True
            break
        if not matched:
            break
    return current


def _stage_token_to_int(token: str) -> int:
    return _CN_DIGIT_MAP[token] if token in _CN_DIGIT_MAP else int(token)


_STAGE_ALIAS_TO_ID: Final[dict[str, int]] = {
    **_CN_STAGE_NOUN_TO_ID,
    **dict.fromkeys(_STAGE_1_ALIASES, 1),
    **dict.fromkeys(_STAGE_2_ALIASES, 2),
    **dict.fromkeys(_STAGE_3_ALIASES, 3),
    **dict.fromkeys(_STAGE_4_ALIASES, 4),
    **dict.fromkeys(_STAGE_5_BLOCKED_ALIASES, 5),
}


def _lookup_stage_alias(candidate: str) -> int | None:
    stage = _STAGE_ALIAS_TO_ID.get(candidate)
    if stage == 5:
        raise RollForwardStageError(_STAGE_5_REFUSAL_MSG)
    return stage


def _match_cn_noun_or_pair(text: str) -> int | None:
    direct = _CN_STAGE_NOUN_TO_ID.get(text)
    if direct is not None:
        return direct
    parts = _CN_PAIR_SEP_RE.split(text, maxsplit=2)
    if len(parts) == 2:
        left = _CN_STAGE_NOUN_TO_ID.get(parts[0].strip())
        right = _CN_STAGE_NOUN_TO_ID.get(parts[1].strip())
        if left is not None and left == right:
            return left
    return None


def _parse_cn_compositional_stage(text: str) -> int | None:
    direct = _match_cn_noun_or_pair(text)
    if direct is not None:
        return direct
    revise_match = _CN_REVISE_VERB_PREFIX_RE.match(text)
    if revise_match is not None:
        remainder = text[revise_match.end() :].strip()
        if remainder in _CN_DRAFT_NOUNS:
            return 4
        if remainder:
            return _match_cn_noun_or_pair(remainder)
    stripped = _CN_ACTION_PREFIX_RE.sub("", text, count=1).strip()
    if stripped and stripped != text:
        return _match_cn_noun_or_pair(stripped)
    return None


def _has_stage_5_intent(text: str, *, is_label_tail: bool = False) -> bool:
    compact = _CJK_WS_RE.sub("", text)
    check_text = _PRE_EXPORT_TAIL_RE.sub(" ", compact) if is_label_tail else compact
    if _STAGE_5_INTENT_RE.search(check_text):
        return True
    if _STAGE_5_STANDALONE_WORD_RE.search(check_text):
        return True
    if is_label_tail:
        if _STAGE_5_TAIL_CLAUSE_RE.search(check_text) or _STAGE_5_TAIL_END_RE.search(check_text):
            return True
        if _STAGE_5_TRAILING_DIGIT_RE.search(check_text):
            return True
        cleaned_tail = _strip_wrapping_quotes(
            check_text.lstrip(" \t-–—:：;；|=>.、").rstrip(".。!！?？")
        ).rstrip(".。!！?？")
        if _STAGE_5_STANDALONE_EN_RE.fullmatch(cleaned_tail):
            return True
    return False


def _match_stage_range_tail(compact: str) -> str | None:
    pos = 0
    saw_sep = False
    while pos < len(compact):
        step = _STAGE_LEADING_SEP_RE.match(compact, pos)
        if step is None:
            break
        saw_sep = True
        pos = step.end()
    if not saw_sep:
        return None
    digit = _STAGE_BARE_DIGIT_TAIL_RE.match(compact, pos)
    return digit.group(1) if digit is not None else None


def _is_recognized_stage_tail(tail: str) -> bool:
    cleaned = _strip_wrapping_quotes(tail.strip())
    if not cleaned:
        return True
    if cleaned in {"開始", "开始"}:
        return True
    if _lookup_stage_alias(cleaned) is not None:
        return True
    if _parse_cn_compositional_stage(cleaned) is not None:
        return True
    return False


def _validate_stage_tail(
    sep: str, tail: str, *, require_delim: bool, require_recognized_without_delim: bool = False
) -> None:
    combined = (sep + tail).lstrip()
    if not combined:
        return
    compact = _CJK_WS_RE.sub("", combined)
    if _has_stage_5_intent(combined, is_label_tail=True):
        raise RollForwardStageError(_STAGE_5_REFUSAL_MSG)
    if require_delim and combined[0] not in _CN_DELIMITERS:
        raise RollForwardStageError(_UNRECOGNIZED_STAGE_MSG)
    if not require_delim and not sep and compact[0] in "0123456789一二三四五六七八九十零":
        bare_digit_match = _STAGE_BARE_DIGIT_TAIL_RE.match(compact)
        if bare_digit_match is not None:
            if bare_digit_match.group(1) in {"5", "五"}:
                raise RollForwardStageError(_STAGE_5_REFUSAL_MSG)
            raise RollForwardStageError(_UNRECOGNIZED_STAGE_MSG)
        if require_recognized_without_delim:
            raise RollForwardStageError(_UNRECOGNIZED_STAGE_MSG)
    range_digit = _match_stage_range_tail(compact)
    if range_digit is not None:
        if range_digit in {"5", "五"}:
            raise RollForwardStageError(_STAGE_5_REFUSAL_MSG)
        raise RollForwardStageError(_UNRECOGNIZED_STAGE_MSG)
    bare_match = _STAGE_BARE_DIGIT_TAIL_RE.match(compact)
    if bare_match is not None:
        if bare_match.group(1) in {"5", "五"}:
            raise RollForwardStageError(_STAGE_5_REFUSAL_MSG)
        raise RollForwardStageError(_UNRECOGNIZED_STAGE_MSG)
    other_match = _OTHER_STAGE_MARKER_RE.search(compact)
    if other_match is not None:
        tok = other_match.group(1) or other_match.group(2) or other_match.group(3)
        if _stage_token_to_int(tok) == 5:
            raise RollForwardStageError(_STAGE_5_REFUSAL_MSG)
        raise RollForwardStageError(_UNRECOGNIZED_STAGE_MSG)
    first_delim = combined[0] if combined[0] in _EXPLICIT_LABEL_DELIMS else ""
    if require_recognized_without_delim and not first_delim:
        if not _is_recognized_stage_tail(combined):
            raise RollForwardStageError(_UNRECOGNIZED_STAGE_MSG)


def parse_roll_forward_stage(raw: str | int | None) -> int:
    """Parse a student or tool stage choice into ``1``, ``2``, ``3``, or ``4`` (default ``4``).

    Refuses Stage 5 / compile / export / complete / archive jumps, out-of-range numbers,
    multi-stage ranges, booleans, and unrecognized text with plain-English
    ``RollForwardStageError``.
    """
    if raw is None:
        return 4
    if isinstance(raw, bool):
        raise RollForwardStageError(_UNRECOGNIZED_STAGE_MSG)
    if isinstance(raw, int):
        if raw in (1, 2, 3, 4):
            return raw
        if raw == 5:
            raise RollForwardStageError(_STAGE_5_REFUSAL_MSG)
        raise RollForwardStageError(_UNRECOGNIZED_STAGE_MSG)
    if not isinstance(raw, str) or len(raw) > 256:
        raise RollForwardStageError(_UNRECOGNIZED_STAGE_MSG)

    normalized = unicodedata.normalize("NFKC", raw)
    cleaned = " ".join(normalized.strip().casefold().split())
    if not cleaned:
        return 4

    unwrapped = _strip_wrapping_quotes(cleaned)
    if not unwrapped:
        raise RollForwardStageError(_UNRECOGNIZED_STAGE_MSG)

    polite_stripped = _POLITE_PREFIX_RE.sub("", unwrapped, count=1).strip() or unwrapped
    revise_match = _CN_REVISE_VERB_PREFIX_RE.match(polite_stripped)
    if (
        revise_match is not None
        and polite_stripped[revise_match.end() :].strip() in _CN_DRAFT_NOUNS
    ):
        return 4

    nav_stripped = _LEADING_INTENT_RE.sub("", unwrapped, count=1).strip() or unwrapped
    core = _STAGE_PREFIX_RE.sub("", nav_stripped).strip() or nav_stripped

    for candidate in dict.fromkeys((unwrapped, core)):
        hit = _lookup_stage_alias(candidate)
        if hit is not None:
            return hit

    cn_match = _CN_STAGE_RE.fullmatch(core)
    if cn_match is not None:
        token = cn_match.group(1) or cn_match.group(4)
        digit = _stage_token_to_int(token)
        if digit == 5:
            raise RollForwardStageError(_STAGE_5_REFUSAL_MSG)
        has_stage_word = cn_match.group("unit") is not None or cn_match.group("header") is not None
        _validate_stage_tail(
            "",
            cn_match.group("tail"),
            require_delim=not has_stage_word,
            require_recognized_without_delim=True,
        )
        return digit

    num_match = _NUMERIC_STAGE_WITH_LABEL_RE.fullmatch(core)
    if num_match is not None:
        digit = int(num_match.group(1))
        if digit == 5:
            raise RollForwardStageError(_STAGE_5_REFUSAL_MSG)
        _validate_stage_tail(
            num_match.group("sep") or "",
            num_match.group("tail") or "",
            require_delim=False,
            require_recognized_without_delim=True,
        )
        return digit

    if _has_stage_5_intent(unwrapped):
        raise RollForwardStageError(_STAGE_5_REFUSAL_MSG)

    for candidate in dict.fromkeys((core, nav_stripped)):
        comp = _parse_cn_compositional_stage(candidate)
        if comp is not None:
            return comp

    raise RollForwardStageError(_UNRECOGNIZED_STAGE_MSG)


def _remove_staging_tree(staging: Path, ws_root: Path) -> None:
    if path_has_symlink_from(staging, ws_root) or not staging.exists():
        return
    resolved = staging.resolve()
    base = ws_root.resolve()
    if resolved == base or not resolved.is_relative_to(base):
        return
    if resolved.is_dir():
        shutil.rmtree(resolved)


def _coerce_bool_arg(raw: object) -> bool:
    """Accept only strict ``bool`` (or ``None`` as ``False``) for ``fresh_start``."""
    if raw is None:
        return False
    if isinstance(raw, bool):
        return raw
    raise ValueError("fresh_start must be a boolean.")


def _should_exclude_file(name: str, rel_dir: Path, *, fresh_start: bool = False) -> bool:
    lowered = name.casefold()
    if lowered.endswith((".lock", ".tmp")) or lowered.startswith(".tmp-"):
        return True
    if lowered in _EXCLUDED_COPY_ALL_DEPTH_FILES:
        return True
    if rel_dir == Path("."):
        if lowered in _EXCLUDED_COPY_ROOT_FILES:
            return True
        if any(lowered.endswith(suffix) for suffix in _EXCLUDED_DELIVERABLE_SUFFIXES):
            return True
        if fresh_start:
            if lowered == "first-draft.md":
                return True
            if "-track-changes-" in lowered and lowered.endswith(".docx"):
                return True
    if (rel_dir / name).as_posix().casefold() == STAGE_POINTER_REL.casefold():
        return True
    return False


def _read_regular_file_nofollow(path: Path) -> bytes | None:
    """Read a regular file without following symlinks, returning ``None`` on errors or non-regular files."""
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_BINARY", 0)
    )
    fd = -1
    try:
        if is_link(path):
            return None
        lstat_res = path.lstat()
        if stat.S_ISLNK(lstat_res.st_mode) or not stat.S_ISREG(lstat_res.st_mode):
            return None
        fd = os.open(path, flags)
        fstat_res = os.fstat(fd)
        if not stat.S_ISREG(fstat_res.st_mode) or not os.path.samestat(lstat_res, fstat_res):
            return None
        with os.fdopen(fd, "rb") as handle:
            fd = -1
            return handle.read()
    except OSError:
        return None
    finally:
        if fd >= 0:
            os.close(fd)


def _copy_parent_for_roll_forward(
    src_dir: Path,
    staging_dir: Path,
    *,
    fresh_start: bool = False,
) -> None:
    """Symlink-safe copy of a parent version folder excluding compiled deliverables and legacy files."""
    staging_dir.mkdir(parents=True, exist_ok=True)
    for dirpath, dirnames, filenames in os.walk(src_dir, followlinks=False):
        current = Path(dirpath)
        rel = current.relative_to(src_dir)
        dirnames[:] = [
            name
            for name in sorted(dirnames)
            if name.casefold() not in _EXCLUDED_COPY_DIRS and not is_link(current / name)
        ]
        target_dir = staging_dir / rel
        target_dir.mkdir(parents=True, exist_ok=True)
        for name in sorted(filenames):
            if _should_exclude_file(name, rel, fresh_start=fresh_start):
                continue
            src_file = current / name
            data = _read_regular_file_nofollow(src_file)
            if data is None:
                continue
            replace_bytes(target_dir / name, data)


def roll_forward_sequence(
    parent_id: str,
    *,
    target_stage: int | str | None = None,
    edited_docx_path: Path | None = None,
    edited_docx_bytes: bytes | None = None,
    child_number: int | None = None,
    fresh_start: bool = False,
) -> dict[str, Any]:
    """Atomically create a new child version from ``parent_id`` at ``target_stage`` (1–4).

    Never modifies ``parent_id``'s folder or ``sequence.db``. When ``edited_docx_path`` is
    supplied, imports the student's edited Word manuscript with deterministic Harvard-to-``@S#``
    re-linking and stores a copy at ``imported-edits.docx`` inside the new child folder.
    When ``fresh_start=True``, starts at Stage 2 by default (or Stage 1 when requested),
    keeping brief, voice profile, research files, saved sources, and append-only provenance
    while clearing the old claim graph, writing sheet, draft, and review verdicts.
    """
    if not isinstance(fresh_start, bool):
        raise TypeError("fresh_start must be a boolean.")
    parsed = parse_sequence_id(parent_id)
    if parsed is None:
        raise ValueError(f"{parent_id!r} is not a valid version ID (for example MOD101-1).")
    module, parent_num = parsed
    if fresh_start:
        if edited_docx_path is not None:
            raise ValueError(_FRESH_START_DOCX_REFUSAL_MSG)
        if target_stage is None or (isinstance(target_stage, str) and not target_stage.strip()):
            stage = 2
        else:
            stage = parse_roll_forward_stage(target_stage)
            if stage not in (1, 2):
                raise RollForwardStageError(
                    _FRESH_START_STAGE_REFUSAL_MSG,
                    code="invalid-roll-forward-stage",
                    next_step=_FRESH_START_STAGE_NEXT_STEP,
                )
    else:
        stage = parse_roll_forward_stage(target_stage)

    if is_archived(module):
        raise ValueError(f"{module} is archived. Reopen {module} before starting a new version.")

    ws_root = workspace_root()
    mod_dir = essay_dir(module)
    versions_dir = mod_dir / "versions"
    src_dir = sequence_dir(module, parent_num)
    last_path = last_saved_path(module)
    if (
        path_has_symlink_from(mod_dir, ws_root)
        or path_has_symlink_from(versions_dir, ws_root)
        or path_has_symlink_from(src_dir, ws_root)
        or path_has_symlink_from(last_path, ws_root)
    ):
        raise ValueError("Cannot roll forward through a symbolic link in the essay workspace.")

    if versions_dir.is_dir():
        for entry in versions_dir.iterdir():
            if entry.is_symlink():
                raise ValueError(
                    "Cannot roll forward through a symbolic link in the essay workspace."
                )

    src_db = src_dir / SEQUENCE_DB_NAME
    if src_db.is_symlink():
        raise OSError(f"{SEQUENCE_DB_NAME} cannot be a symlink.")
    if not src_db.is_file():
        raise FileNotFoundError(src_db)

    edited_bytes: bytes | None = None
    edited_path_obj: Path | None = None
    if edited_docx_path is not None:
        edited_path_obj = Path(edited_docx_path)
        if edited_path_obj.suffix.lower() != ".docx":
            raise ValueError("Edited draft must be a Word (.docx) file.")
        if edited_docx_bytes is not None:
            if not isinstance(edited_docx_bytes, (bytes, bytearray)):
                raise TypeError("edited_docx_bytes must be bytes or None.")
            edited_bytes = bytes(edited_docx_bytes)
        else:
            edited_bytes = read_docx_bytes_bounded(edited_path_obj)

    module_lock = versions_dir / ".roll-forward.lock"
    word_result: WordImportResult | None = None
    imported_tutor_comments: list[dict[str, Any]] = []
    with file_lock(module_lock):
        if (
            path_has_symlink_from(mod_dir, ws_root)
            or path_has_symlink_from(versions_dir, ws_root)
            or path_has_symlink_from(src_dir, ws_root)
            or path_has_symlink_from(last_path, ws_root)
        ):
            raise ValueError("Cannot roll forward through a symbolic link in the essay workspace.")
        if versions_dir.is_dir():
            for entry in versions_dir.iterdir():
                if entry.is_symlink():
                    raise ValueError(
                        "Cannot roll forward through a symbolic link in the essay workspace."
                    )

        existing_nums = sequence_numbers(module)
        if child_number is not None:
            if (
                isinstance(child_number, bool)
                or not isinstance(child_number, int)
                or child_number < 1
            ):
                raise ValueError("child_number must be a positive integer.")
            candidate_dir = sequence_dir(module, child_number)
            if path_has_symlink_from(candidate_dir, ws_root):
                raise ValueError(
                    "Cannot roll forward through a symbolic link in the essay workspace."
                )
            if child_number in existing_nums or candidate_dir.exists():
                raise ValueError(f"{module}-{child_number} already exists.")
            child_num = child_number
        else:
            child_num = (max(existing_nums) + 1) if existing_nums else (parent_num + 1)

        child_id = f"{module}-{child_num}"
        dst_dir = sequence_dir(module, child_num)
        staging = dst_dir.with_name(f".{child_num}.partial")

        if path_has_symlink_from(dst_dir, ws_root) or path_has_symlink_from(staging, ws_root):
            raise ValueError("Cannot roll forward through a symbolic link in the essay workspace.")
        if dst_dir.exists():
            raise ValueError(f"{child_id} already exists.")
        refuse_repo_write(dst_dir)
        refuse_repo_write(staging)

        try:
            _remove_staging_tree(staging, ws_root)
            _copy_parent_for_roll_forward(src_dir, staging, fresh_start=fresh_start)

            parent_db_bytes = SequenceStore.open_readonly(parent_id, db_path=src_db).read_db_bytes()
            if not parent_db_bytes:
                raise FileNotFoundError(src_db)
            staging_db = staging / SEQUENCE_DB_NAME
            replace_bytes(staging_db, parent_db_bytes)
            staging_store = SequenceStore(child_id, db_path=staging_db)

            if edited_path_obj is not None and edited_bytes is not None:
                contract = staging_store.load_contract()
                evidence = staging_store.load_evidence() or EvidenceCatalog(records=())
                parent_ms = staging_store.load_latest_manuscript()
                word_result = import_edited_word_manuscript(
                    edited_path_obj,
                    sequence_id=child_id,
                    contract=contract,
                    evidence=evidence,
                    parent_manuscript=parent_ms,
                    docx_bytes=edited_bytes,
                )
                replace_bytes(staging / "imported-edits.docx", edited_bytes)

            imported_tutor_comments = (
                [comment.to_dict() for comment in word_result.tutor_comments]
                if word_result is not None and word_result.tutor_comments
                else []
            )
            staging_store.reset_for_roll_forward(
                child_id,
                target_stage=stage,
                imported_manuscript=word_result.manuscript if word_result is not None else None,
                parent_id=parent_id,
                imported_docx_sha256=word_result.docx_sha256 if word_result is not None else None,
                tutor_comments=imported_tutor_comments,
                fresh_start=fresh_start,
            )

            # Remove transient staging lock file before publishing.
            staging_lock = staging / ".sequence.db.lock"
            if staging_lock.is_file() and not staging_lock.is_symlink():
                staging_lock.unlink()

            os.replace(staging, dst_dir)
        except BaseException:
            _remove_staging_tree(staging, ws_root)
            raise

    warnings: list[str] = []
    try:
        write_last_saved(module, child_num)
    except (OSError, ValueError, RuntimeError) as exc:
        warnings.append(f"Could not update last-saved version pointer: {exc}")

    child_phase = "unknown"
    persisted_tutor_comments: list[dict[str, Any]] = list(imported_tutor_comments)
    try:
        ro_child = SequenceStore.open_readonly(child_id)
        try:
            child_phase = run_readonly_safe(lambda: compute_phase(ro_child).value)
        except (OSError, ValueError, RuntimeError) as exc:
            warnings.append(f"Could not compute phase for {child_id}: {exc}")
        try:
            persisted_tutor_comments = run_readonly_safe(ro_child.load_tutor_comments)
        except (OSError, ValueError, RuntimeError) as exc:
            warnings.append(f"Could not read tutor comments for {child_id}: {exc}")
    except (OSError, ValueError, RuntimeError) as exc:
        warnings.append(f"Could not reopen {child_id} read-only: {exc}")

    parent_archived = False
    try:
        ro_parent = SequenceStore.open_readonly(parent_id)
        parent_archived = run_readonly_safe(ro_parent.is_version_archived)
    except (OSError, ValueError, RuntimeError) as exc:
        warnings.append(f"Could not read archive status for {parent_id}: {exc}")

    result: dict[str, Any] = {
        "parent_id": parent_id,
        "essay_id": child_id,
        "module": module,
        "target_stage": stage,
        "stage_label": ROLL_FORWARD_STAGE_NAMES[stage],
        "phase": child_phase,
        "fresh_start": fresh_start,
        "from_docx": word_result is not None,
        "imported_docx_sha256": word_result.docx_sha256 if word_result is not None else None,
        "relinked_citations": word_result.relinked_citations if word_result is not None else 0,
        "unrecognized_citations": (
            list(word_result.unrecognized_citations) if word_result is not None else []
        ),
        "stripped_cover_lines": (
            word_result.stripped_cover_lines if word_result is not None else 0
        ),
        "stripped_reference_lines": (
            word_result.stripped_reference_lines if word_result is not None else 0
        ),
        "tutor_comments": persisted_tutor_comments,
        "tutor_comment_count": len(persisted_tutor_comments),
        "parent_archived": parent_archived,
        "warnings": warnings,
    }
    if persisted_tutor_comments:
        result["untrusted"] = True
        result["untrusted_notice"] = UNTRUSTED_FENCE
    return result


def _optional_str(args: Mapping[str, Any], key: str) -> str | None:
    raw = args.get(key)
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    return None


def resolve_roll_forward_source_docx(
    args: Mapping[str, Any],
    *,
    require_file: bool,
    active_module: str | None = None,
    parent_id: str | None = None,
) -> Path | None:
    """Resolve and validate an edited ``.docx`` path with strict confinement and symlink checks."""
    source_raw = _optional_str(args, "source_path") or _optional_str(args, "file_path")
    name = _optional_str(args, "name")
    if not source_raw and not name:
        if require_file:
            raise ValueError("Please provide an edited Word (.docx) file to start a new version.")
        return None

    if name is not None and Path(name).suffix.lower() != ".docx":
        raise ValueError("Only an edited Word (.docx) file can be used to start a new version.")

    src = resolve_upload_source_path(
        source_path=source_raw,
        name=name,
        active_essay_id=parent_id,
        active_module=active_module,
        allowed_suffixes=(".docx",),
        invalid_suffix_message=(
            "Only an edited Word (.docx) file can be used to start a new version."
        ),
        missing_source_message="Please provide an edited Word (.docx) file to start a new version.",
    )
    if not src.is_file():
        raise FileNotFoundError(src)
    return src


def resolve_roll_forward_parent(
    args: Mapping[str, Any],
    *,
    require_module: bool,
) -> tuple[str, int, str, int, str]:
    """Validate and resolve canonical ``(module, parent_num, parent_id, child_num, child_id)``."""
    raw_module = _optional_str(args, "module")
    raw_essay_id = _optional_str(args, "essay_id")
    raw_parent = _optional_str(args, "parent")
    raw_version = _optional_str(args, "version")

    mod: str
    norm_essay_id: str | None = None
    if raw_module is not None:
        if parse_sequence_id(raw_module) is not None:
            raise ValueError(
                f"Give the module code without a version number (for example {raw_module.rpartition('-')[0]})."
            )
        mod_err = essay_id_error(raw_module)
        if mod_err:
            raise ValueError(mod_err)
        mod = raw_module
        if raw_essay_id is not None:
            norm_essay_id = normalize_version_target(mod, raw_essay_id)
            if norm_essay_id is None:
                raise ValueError(
                    f"{raw_essay_id} is not a valid version for {mod}. "
                    f"Give a version such as {mod}-1."
                )
    else:
        if require_module:
            raise ValueError("Please provide a module code.")
        if raw_essay_id is None:
            raise ValueError("Please provide an essay ID or module code.")
        parsed_eid = parse_sequence_id(raw_essay_id)
        if parsed_eid is None:
            raise ValueError(
                f"{raw_essay_id} is not a valid essay version ID (for example MOD101-1)."
            )
        mod = parsed_eid[0]
        norm_essay_id = f"{parsed_eid[0]}-{parsed_eid[1]}"

    norm_parent: str | None = None
    if raw_parent is not None:
        norm_parent = normalize_version_target(mod, raw_parent)
        if norm_parent is None:
            raise ValueError(
                f"{raw_parent} is not a valid version for {mod}. "
                f"Give a version such as 1 or {mod}-1."
            )

    norm_version: str | None = None
    if raw_version is not None:
        norm_version = normalize_version_target(mod, raw_version)
        if norm_version is None:
            raise ValueError(
                f"{raw_version} is not a valid version for {mod}. "
                f"Give a version such as 1 or {mod}-1."
            )

    specified = [tok for tok in (norm_essay_id, norm_parent, norm_version) if tok is not None]
    unique_targets = list(dict.fromkeys(specified))
    if len(unique_targets) > 1:
        raise ValueError(
            f"Conflicting essay targets ({' vs '.join(unique_targets)}). "
            "Specify only one parent version."
        )

    numbers = sequence_numbers(mod)
    parent_id: str
    parent_num: int
    if unique_targets:
        parent_id = unique_targets[0]
        parsed_target = parse_sequence_id(parent_id)
        if parsed_target is None:
            raise ValueError(f"{parent_id} is not a valid essay version ID.")
        parent_num = parsed_target[1]
    else:
        if not numbers:
            raise ValueError(f"{mod} has no version to start a new version from yet.")
        saved = read_last_saved(mod)
        parent_num = saved if saved in numbers else numbers[-1]
        parent_id = f"{mod}-{parent_num}"

    child_num = (max(numbers) + 1) if numbers else (parent_num + 1)
    child_id = f"{mod}-{child_num}"
    return mod, parent_num, parent_id, child_num, child_id


@dataclass(frozen=True)
class RollForwardPlan:
    """Validated non-mutating roll-forward plan ready for staging or immediate execution."""

    module: str
    parent_num: int
    parent_id: str
    child_num: int
    child_id: str
    target_stage: int
    stage_label: str
    has_explicit_start_stage: bool
    edited_docx_path: Path | None
    edited_docx_sha256: str | None
    parent_ir_sha256: str
    parent_archived: bool
    parent_phase: str
    module_archived: bool
    fresh_start: bool = False

    def build_payload(self, *, kind: str) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "kind": kind,
            "module": self.module,
            "parent_id": self.parent_id,
            "parent_num": self.parent_num,
            "child_id": self.child_id,
            "child_num": self.child_num,
            "target_stage": self.target_stage,
            "fresh_start": self.fresh_start,
            "from_docx": self.edited_docx_path is not None,
            "parent_archived": self.parent_archived,
            "edited_docx_path": (
                str(self.edited_docx_path) if self.edited_docx_path is not None else None
            ),
            "edited_docx_sha256": self.edited_docx_sha256,
        }
        if kind == "reopen_module_roll_forward":
            payload["explicit_start_stage"] = self.has_explicit_start_stage
        return payload


def prepare_roll_forward_plan(
    *,
    module: str,
    parent_num: int,
    parent_id: str,
    child_num: int,
    child_id: str,
    args: Mapping[str, Any],
    require_docx: bool,
) -> RollForwardPlan:
    """Validate stage, edited ``.docx`` SHA-256, workspace symlinks, and parent state without mutating disk."""
    fresh_start = _coerce_bool_arg(args.get("fresh_start"))
    if fresh_start:
        if require_docx:
            raise ValueError(
                "Fresh start cannot be used with edited Word (.docx) uploads. "
                "Use essay_project(action='clone', fresh_start=true) instead."
            )
        for key in ("source_path", "file_path", "name"):
            raw_val = args.get(key)
            if raw_val is not None and (not isinstance(raw_val, str) or bool(raw_val.strip())):
                raise ValueError(_FRESH_START_DOCX_REFUSAL_MSG)

    raw_start_stage = args.get("start_stage")
    has_explicit_start_stage = raw_start_stage is not None and (
        not isinstance(raw_start_stage, str) or bool(raw_start_stage.strip())
    )
    if fresh_start:
        if has_explicit_start_stage:
            parsed_stage = parse_roll_forward_stage(raw_start_stage)
            if parsed_stage not in (1, 2):
                raise RollForwardStageError(
                    _FRESH_START_STAGE_REFUSAL_MSG,
                    code="invalid-roll-forward-stage",
                    next_step=_FRESH_START_STAGE_NEXT_STEP,
                )
        else:
            parsed_stage = 2
            has_explicit_start_stage = True
        edited_docx_path: Path | None = None
    else:
        parsed_stage = parse_roll_forward_stage(raw_start_stage) if has_explicit_start_stage else 4
        edited_docx_path = resolve_roll_forward_source_docx(
            args,
            require_file=require_docx,
            active_module=module,
            parent_id=parent_id,
        )
    edited_docx_sha256: str | None = None
    if edited_docx_path is not None:
        edited_bytes = read_docx_bytes_bounded(edited_docx_path)
        edited_docx_sha256 = hashlib.sha256(edited_bytes).hexdigest()

    ws_root = workspace_root()
    mod_dir = essay_dir(module)
    versions_dir = mod_dir / "versions"
    src_dir = sequence_dir(module, parent_num)
    if (
        mod_dir.is_symlink()
        or versions_dir.is_symlink()
        or src_dir.is_symlink()
        or ws_root.is_symlink()
        or has_symlink_ancestor(src_dir)
    ):
        raise OSError("Cannot roll forward through a symbolic link in the essay workspace.")

    ro_parent = SequenceStore.open_readonly(parent_id)
    if not ro_parent.exists():
        raise FileNotFoundError(ro_parent.db_path)
    parent_ms = ro_parent.load_latest_manuscript()
    parent_ir_sha = parent_ms.ir_sha256 if parent_ms is not None else ""
    parent_archived = ro_parent.is_version_archived()
    parent_phase = compute_phase(ro_parent).value

    return RollForwardPlan(
        module=module,
        parent_num=parent_num,
        parent_id=parent_id,
        child_num=child_num,
        child_id=child_id,
        target_stage=parsed_stage,
        stage_label=ROLL_FORWARD_STAGE_NAMES[parsed_stage],
        has_explicit_start_stage=has_explicit_start_stage,
        edited_docx_path=edited_docx_path,
        edited_docx_sha256=edited_docx_sha256,
        parent_ir_sha256=parent_ir_sha,
        parent_archived=parent_archived,
        parent_phase=parent_phase,
        module_archived=is_archived(module),
        fresh_start=fresh_start,
    )


def execute_roll_forward_payload(
    payload: Mapping[str, Any],
    *,
    override_stage: str | int | None = None,
) -> dict[str, Any]:
    """Execute a validated roll-forward or archived-module-reopen payload atomically."""
    kind = str(payload.get("kind") or "roll_forward")
    module = str(payload["module"])
    parent_id = str(payload["parent_id"])
    parsed_parent = parse_sequence_id(parent_id)
    if parsed_parent is None or parsed_parent[0] != module:
        raise ValueError(f"{parent_id} does not belong to module {module}.")
    fresh_start = _coerce_bool_arg(payload.get("fresh_start"))
    default_stage = 2 if fresh_start else 4
    raw_stage: str | int | None = (
        override_stage
        if override_stage is not None
        and (not isinstance(override_stage, str) or override_stage.strip())
        else payload.get("target_stage", default_stage)
    )
    effective_stage = parse_roll_forward_stage(raw_stage)
    if fresh_start and effective_stage not in (1, 2):
        raise RollForwardStageError(
            _FRESH_START_STAGE_REFUSAL_MSG,
            code="invalid-roll-forward-stage",
            next_step=_FRESH_START_STAGE_NEXT_STEP,
        )

    edited_path: Path | None = None
    verified_edited_bytes: bytes | None = None
    raw_edited = payload.get("edited_docx_path")
    if (
        fresh_start
        and raw_edited is not None
        and (not isinstance(raw_edited, str) or bool(raw_edited.strip()))
    ):
        raise ValueError(_FRESH_START_DOCX_REFUSAL_MSG)
    if isinstance(raw_edited, str) and raw_edited.strip():
        edited_path = Path(raw_edited)
        refuse_absolute_symlink_chain(edited_path)
        if edited_path.suffix.lower() != ".docx":
            raise ValueError("Edited draft must be a Word (.docx) file.")
        verified_edited_bytes = read_docx_bytes_bounded(edited_path)
        expected_sha = payload.get("edited_docx_sha256")
        if isinstance(expected_sha, str) and expected_sha.strip():
            actual_sha = hashlib.sha256(verified_edited_bytes).hexdigest()
            if actual_sha != expected_sha.strip():
                raise ValueError(
                    "Your edited Word file changed after this preview was created. "
                    "Upload the file again to start the new version."
                )

    reopened_module = False
    saved_archived_bytes: bytes | None = None
    marker_path = archived_path(module)
    if kind == "reopen_module_roll_forward" and is_archived(module):
        if marker_path.is_symlink() or has_symlink_ancestor(marker_path):
            raise OSError("Archive marker cannot be a symlink.")
        saved_archived_bytes = marker_path.read_bytes()
        unarch = unarchive_module_direct(module)
        if unarch.get("ok") is not True:
            err_msg = next(
                (
                    val.strip()
                    for key in ("reason", "message", "summary", "next")
                    if isinstance((val := unarch.get(key)), str) and val.strip()
                ),
                f"Could not reopen archived module {module}.",
            )
            raise ValueError(err_msg)
        reopened_module = True

    raw_child_num = payload.get("child_num")
    expected_child_num = (
        raw_child_num
        if isinstance(raw_child_num, int)
        and not isinstance(raw_child_num, bool)
        and raw_child_num >= 1
        else None
    )
    pre_existing_nums = set(sequence_numbers(module))
    try:
        rolled = roll_forward_sequence(
            parent_id,
            target_stage=effective_stage,
            edited_docx_path=edited_path,
            edited_docx_bytes=verified_edited_bytes,
            fresh_start=fresh_start,
        )
    except BaseException:
        post_existing_nums = set(sequence_numbers(module))
        child_published = bool(post_existing_nums - pre_existing_nums) or (
            expected_child_num is not None
            and expected_child_num not in pre_existing_nums
            and sequence_dir(module, expected_child_num).exists()
        )
        if reopened_module and saved_archived_bytes is not None and not child_published:
            marker_path.parent.mkdir(parents=True, exist_ok=True)
            replace_bytes(marker_path, saved_archived_bytes)
        raise

    return {
        "roll_forward": rolled,
        "reopened_module": reopened_module,
        "essay_id": rolled["essay_id"],
        "phase": rolled["phase"],
    }
