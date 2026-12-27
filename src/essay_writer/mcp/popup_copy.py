"""Localized copy tables for native MCP Form Elicitation popups.

Loads static localized templates for ``en``, ``zh-HK``, ``yue``, and ``zh-CN``
from packaged ``essay_writer.runtime/popup_copy.json``. English strings stay
byte-for-byte identical to the original prompt wording.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final

from essay_writer.mcp.popup_relocalize import (
    LOCALES,
    PopupLanguage,
    locale_table,
    relocalize_approve_draft_body,
    relocalize_approve_plan_body,
    sanitize_popup_line,
    visual_preview_header,
    visual_preview_more,
)

__all__ = [
    "CheckpointPopupCopy",
    "PopupLanguage",
    "RollForwardPopupCopy",
    "approve_draft_popup_body",
    "approve_plan_popup_body",
    "chat_fallback_message",
    "checkpoint_popup_copy",
    "default_module_label",
    "delete_popup_body",
    "format_backup_timestamp",
    "generic_empty_message",
    "generic_popup_copy",
    "localized_stage_label",
    "relocalize_approve_draft_body",
    "relocalize_approve_plan_body",
    "reopen_module_popup_body",
    "reopen_module_popup_copy",
    "restore_backup_popup_body",
    "roll_forward_popup_body",
    "roll_forward_popup_copy",
    "sanitize_popup_line",
    "visual_preview_bullet",
    "visual_preview_header",
    "visual_preview_more",
    "writing_sheet_skip_popup_body",
]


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


def _build_checkpoint_copy(entry: dict[str, Any]) -> CheckpointPopupCopy:
    titles = entry["option_titles"]
    return CheckpointPopupCopy(
        header=entry["header"],
        decision_title=entry["decision_title"],
        decision_description=entry["decision_description"],
        option_titles=(titles[0], titles[1]),
        note_title=entry["note_title"],
        note_description=entry["note_description"],
    )


_CHECKPOINT_COPY: Final[dict[str, dict[str, CheckpointPopupCopy]]] = {
    lang: {action: _build_checkpoint_copy(entry) for action, entry in loc["checkpoints"].items()}
    for lang, loc in LOCALES.items()
}
_GENERIC_COPY: Final[dict[str, CheckpointPopupCopy]] = {
    lang: _build_checkpoint_copy(loc["generic"]) for lang, loc in LOCALES.items()
}


def default_module_label(lang: PopupLanguage) -> str:
    return str(locale_table(lang)["default_module_label"])


def checkpoint_popup_copy(action: str, lang: PopupLanguage) -> CheckpointPopupCopy | None:
    return _CHECKPOINT_COPY.get(lang, _CHECKPOINT_COPY["en"]).get(action)


def generic_popup_copy(lang: PopupLanguage) -> CheckpointPopupCopy:
    return _GENERIC_COPY.get(lang, _GENERIC_COPY["en"])


def generic_empty_message(summary: str, lang: PopupLanguage) -> str:
    return f"{locale_table(lang)['generic_empty_prefix']}{summary}"


def _roll_forward_prefix_key(parent_archived: bool, parent_archived_reason: str | None) -> str:
    if not parent_archived:
        return "prefix_unarchived"
    return "prefix_superseded" if parent_archived_reason == "superseded" else "prefix_archived"


def _roll_forward_parent_state_key(
    parent_archived: bool, parent_archived_reason: str | None
) -> str:
    if not parent_archived:
        return "parent_unarchived_state"
    return (
        "parent_superseded_state"
        if parent_archived_reason == "superseded"
        else "parent_archived_state"
    )


def roll_forward_popup_copy(
    *,
    lang: PopupLanguage,
    parent_num: object,
    child_num: object,
    from_docx: bool,
    fresh_start: bool,
    parent_archived: bool,
    parent_archived_reason: str | None = None,
    target_stage: int,
) -> RollForwardPopupCopy:
    rf = locale_table(lang)["roll_forward_copy"]
    prefix = rf[_roll_forward_prefix_key(parent_archived, parent_archived_reason)].format(
        parent_num=parent_num
    )
    if fresh_start:
        branch = rf["fresh_stage1"] if target_stage == 1 else rf["fresh_stage2"]
        header_tpl = rf["fresh_header"]
        lead_tpl = branch["lead"]
    else:
        branch = rf["resume"]
        header_tpl = rf["resume_header"]
        lead_tpl = branch["lead_docx" if from_docx else "lead_saved"]
    return RollForwardPopupCopy(
        header=header_tpl.format(child_num=child_num),
        lead=lead_tpl.format(prefix=prefix, child_num=child_num),
        decision_title=rf["decision_title"],
        decision_description=branch["decision_description"].format(
            child_num=child_num, parent_num=parent_num
        ),
        confirm_title=branch["confirm_title"],
        discard_title=rf["discard_title"].format(parent_num=parent_num),
        other_stage_title=rf["other_stage_title"],
        other_stage_description=branch["other_stage_description"],
    )


def reopen_module_popup_copy(
    *,
    lang: PopupLanguage,
    module: str,
    parent_num: object,
    child_num: object,
    fresh_start: bool,
) -> RollForwardPopupCopy:
    rm = locale_table(lang)["reopen_module_copy"]
    other_key = "other_stage_description_fresh" if fresh_start else "other_stage_description_resume"
    return RollForwardPopupCopy(
        header=rm["header"].format(module=module),
        lead="",
        decision_title=rm["decision_title"],
        decision_description=rm["decision_description"].format(
            module=module, parent_num=parent_num, child_num=child_num
        ),
        confirm_title=rm["confirm_title"].format(module=module, child_num=child_num),
        discard_title=rm["discard_title"].format(module=module, parent_num=parent_num),
        other_stage_title=rm["other_stage_title"],
        other_stage_description=rm[other_key],
    )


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
    labels: dict[str, str] = locale_table(lang)["stage_labels"]
    return labels.get(str(stage), labels["4"])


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
    cfg = locale_table(lang)["approve_plan_body"]
    labels = cfg["labels"]
    word_band = cfg["word_band_value"].format(
        min_words=min_words, max_words=max_words, target_words=target_words
    )
    lines = [
        f"{labels['question']}{question}",
        f"{labels['word_band']}{word_band}",
        f"{labels['thesis']}{thesis_or_purpose}",
        f"{labels['claims']}{claim_count}",
    ]
    if disagreement_lines:
        lines.append(labels["disagree"])
        lines.extend(f"- {ln}" for ln in disagreement_lines)
    if warning_lines:
        lines.append(labels["warnings"])
        lines.extend(f"- {ln}" for ln in warning_lines)
    return cfg["summary"].format(essay_id=essay_id), lines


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
    cfg = locale_table(lang)["approve_draft_body"]
    labels = cfg["labels"]
    lines = [
        f"{labels['title']}{title}",
        f"{labels['words']}{word_count}",
        f"{labels['sections']}{section_count}",
        f"{labels['cited']}{cited_count}",
    ]
    if visual_lines:
        lines.extend(visual_lines)
    if briefing:
        lines.append(f"{labels['briefing']}{briefing}")
    return cfg["summary"].format(essay_id=essay_id), lines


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
    vp = locale_table(lang)["visual_preview"]
    if chart_type:
        kind_desc = vp["chart_type_fmt"].format(chart_type=chart_type)
    elif vp["kind_table"] is not None:
        kind_desc = vp["kind_table"] if kind == "table" else vp["kind_other"]
    else:
        kind_desc = kind
    cites_part = (
        vp["cites_some"].format(cites=", ".join("@" + sid for sid in cited_ids[:3]))
        if cited_ids
        else vp["cites_none"]
    )
    cat_part = f"{vp['cat_prefix']}{', '.join(categories[:3])}" if categories else ""
    row_noun = vp["row_singular"] if row_count == 1 else vp["row_plural"]
    return str(vp["bullet"]).format(
        label=label,
        kind_desc=kind_desc,
        section_label=section_label,
        cites_part=cites_part,
        row_count=row_count,
        row_noun=row_noun,
        cat_part=cat_part,
    )


def writing_sheet_skip_popup_body(
    *,
    lang: PopupLanguage,
    reason: str = "",
) -> tuple[str, list[str]]:
    cfg = locale_table(lang)["writing_sheet_skip_body"]
    clean_reason = sanitize_popup_line(reason, max_chars=180)
    lines = list(cfg["lines"])
    if clean_reason:
        lines.append(f"{cfg['reason_prefix']}{clean_reason}")
    return str(cfg["summary"]), lines


def chat_fallback_message(summary: str, lang: PopupLanguage) -> str:
    return str(locale_table(lang)["chat_fallback"]).format(
        summary=sanitize_popup_line(summary, max_chars=400)
    )


def restore_backup_popup_body(
    *,
    lang: PopupLanguage,
    essay_id: str,
    created_at: object = None,
) -> tuple[str, str]:
    cfg = locale_table(lang)["restore_backup_body"]
    clean_id = sanitize_popup_line(essay_id, max_chars=80) if isinstance(essay_id, str) else ""
    saved_label = format_backup_timestamp(created_at)
    target = (
        cfg["target_with_id"].format(essay_id=clean_id) if clean_id else cfg["target_without_id"]
    )
    if saved_label:
        return (
            cfg["summary_with_ts"].format(target=target, saved_label=saved_label),
            cfg["preview_with_ts"].format(target=target, saved_label=saved_label),
        )
    return cfg["summary_no_ts"].format(target=target), cfg["preview_no_ts"].format(target=target)


def _format_delete_target(module: str, version: object, *, is_module: bool) -> str:
    if is_module:
        return module
    if isinstance(version, int) and not isinstance(version, bool) and version >= 1:
        return f"{module}-{version}"
    if isinstance(version, str):
        clean_ver = sanitize_popup_line(version, max_chars=80)
        if clean_ver:
            if clean_ver.isascii() and clean_ver.isdigit() and not clean_ver.startswith("0"):
                return f"{module}-{clean_ver}"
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
    cfg = locale_table(lang)["delete_body"]
    clean_mod = sanitize_popup_line(module, max_chars=80) if isinstance(module, str) else ""
    if not clean_mod:
        clean_mod = default_module_label(lang)
    target = _format_delete_target(clean_mod, version, is_module=is_module)
    scope_lines = [
        c
        for raw_ln in (scope_preview.splitlines()[:6] if isinstance(scope_preview, str) else ())
        if (c := sanitize_popup_line(raw_ln, max_chars=160))
    ]
    if is_module:
        summary = cfg["module_summary"].format(module=clean_mod)
        base = cfg["module_base"].format(module=clean_mod)
    else:
        summary = cfg["version_summary"].format(target=target)
        base = cfg["version_base"].format(target=target)
    if scope_lines:
        return summary, "\n".join([base, cfg["scope_header"], *scope_lines])
    return summary, base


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
    cfg = locale_table(lang)["reopen_module_body"]
    ctx = {
        "module": module,
        "parent_id": parent_id,
        "parent_num": parent_num,
        "child_id": child_id,
        "child_num": child_num,
        "target_stage": target_stage,
        "stage_label": localized_stage_label(target_stage, lang),
        "edited_docx_name": edited_docx_name,
    }
    lines = [tpl.format(**ctx) for tpl in cfg["archived_lines"]]
    if fresh_start:
        lines.extend([cfg["fresh_stage_line"].format(**ctx), cfg["fresh_keeps_line"]])
        return cfg["fresh_summary"].format(**ctx), cfg["fresh_ret_summary"].format(**ctx), lines
    lines.append(cfg["resume_stage_line"].format(**ctx))
    if edited_docx_name:
        lines.append(cfg["edited_docx_line"].format(**ctx))
    return cfg["resume_summary"].format(**ctx), cfg["resume_ret_summary"].format(**ctx), lines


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
    parent_archived_reason: str | None = None,
    edited_docx_name: str = "",
) -> tuple[str, list[str]]:
    loc = locale_table(lang)
    cfg = loc["roll_forward_body"]
    rf = loc["roll_forward_copy"]
    ctx = {
        "prefix": rf[_roll_forward_prefix_key(parent_archived, parent_archived_reason)].format(
            parent_num=parent_num
        ),
        "parent_id": parent_id,
        "parent_num": parent_num,
        "parent_state": cfg[
            _roll_forward_parent_state_key(parent_archived, parent_archived_reason)
        ],
        "child_id": child_id,
        "child_num": child_num,
        "target_stage": target_stage,
        "stage_label": localized_stage_label(target_stage, lang),
        "edited_docx_name": edited_docx_name,
    }
    lines = [cfg["parent_line"].format(**ctx), cfg["child_line"].format(**ctx)]
    if fresh_start:
        lines.extend(
            [
                cfg["fresh_stage_line"].format(**ctx),
                cfg["fresh_keeps_line"],
                cfg["fresh_clears_line"],
            ]
        )
        return cfg["fresh_lead"].format(**ctx), lines
    lines.append(cfg["resume_stage_line"].format(**ctx))
    if edited_docx_name:
        lines.append(cfg["edited_docx_line"].format(**ctx))
    return cfg["resume_lead"].format(**ctx), lines
