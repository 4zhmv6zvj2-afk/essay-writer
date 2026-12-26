"""Shared popup-copy JSON loader, line sanitizer, and plan/draft re-localization helpers."""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Callable
from importlib.resources import files
from typing import Any, Final, Literal

PopupLanguage = Literal["en", "zh-HK", "yue", "zh-CN"]
_LabelPairs = tuple[tuple[str, tuple[str, ...]], ...]

_ANSI_ESCAPE_RE: Final[re.Pattern[str]] = re.compile(
    r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\))"
)
_PREVIEW_UNSAFE_CHARS_RE: Final[re.Pattern[str]] = re.compile(
    r"[\x00-\x1f\x7f-\x9f\u061c\u180e\u200e\u200f\u2028\u2029\u202a-\u202e\u2066-\u2069\ud800-\udfff\ufffe\uffff\U000e0000-\U000e007f]"
)
_WORD_BAND_EN_RE: Final[re.Pattern[str]] = re.compile(
    r"^(\d+)\s*[-–]\s*(\d+)\s*words\s*\(target\s*(\d+)\)$"
)


def sanitize_popup_line(text: str, *, max_chars: int = 80) -> str:
    """Sanitize untrusted text into a single bounded line safe for confirmation popups."""
    if not isinstance(text, str) or not text:
        return ""
    spaced = re.sub(r"[\t\n\r]+", " ", _ANSI_ESCAPE_RE.sub("", text))
    stripped = _PREVIEW_UNSAFE_CHARS_RE.sub("", spaced)
    cleaned = "".join(ch for ch in stripped if unicodedata.category(ch) != "Cf" and ch != "\u180e")
    collapsed = " ".join(cleaned.split()).strip()
    if max_chars > 3 and len(collapsed) > max_chars:
        return collapsed[: max_chars - 3].rstrip() + "..."
    return collapsed[:max_chars]


def _load_popup_copy_data() -> dict[str, Any]:
    raw = files("essay_writer.runtime").joinpath("popup_copy.json").read_text(encoding="utf-8")
    loaded: dict[str, Any] = json.loads(raw)
    return loaded


def _to_label_pairs(rows: list[list[Any]]) -> _LabelPairs:
    return tuple((str(key), tuple(str(p) for p in prefixes)) for key, prefixes in rows)


_DATA: Final[dict[str, Any]] = _load_popup_copy_data()
LOCALES: Final[dict[str, dict[str, Any]]] = _DATA["locales"]
_RELOCALIZE: Final[dict[str, Any]] = _DATA["relocalize"]
_PLAN_SUMMARY_RE: Final[re.Pattern[str]] = re.compile(_RELOCALIZE["plan_summary_pattern"])
_DRAFT_SUMMARY_RE: Final[re.Pattern[str]] = re.compile(_RELOCALIZE["draft_summary_pattern"])
_VISUALS_HEADER_RE: Final[re.Pattern[str]] = re.compile(_RELOCALIZE["visuals_header_pattern"])
_VISUALS_MORE_RE: Final[re.Pattern[str]] = re.compile(_RELOCALIZE["visuals_more_pattern"])
_PLAN_LABEL_PAIRS: Final[_LabelPairs] = _to_label_pairs(_RELOCALIZE["plan_label_pairs"])
_DRAFT_LABEL_PAIRS: Final[_LabelPairs] = _to_label_pairs(_RELOCALIZE["draft_label_pairs"])


def locale_table(lang: PopupLanguage) -> dict[str, Any]:
    return LOCALES.get(lang, LOCALES["en"])


def visual_preview_header(count: int, lang: PopupLanguage) -> str:
    return str(locale_table(lang)["visual_preview"]["header"]).format(count=count)


def visual_preview_more(remaining: int, lang: PopupLanguage) -> str:
    return str(locale_table(lang)["visual_preview"]["more"]).format(remaining=remaining)


def _match_label_line(line: str, pairs: _LabelPairs) -> tuple[str, str] | None:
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


def _relocalize_body(
    *,
    lang: PopupLanguage,
    summary: str,
    diff_preview: str,
    section_key: str,
    summary_re: re.Pattern[str],
    label_pairs: _LabelPairs,
    line_mapper: Callable[[str, dict[str, Any]], str | None],
    extra_match: Callable[[str], bool] | None = None,
) -> tuple[str, str] | None:
    if lang == "en":
        return None
    sum_match = summary_re.fullmatch(summary.strip())
    raw_lines = diff_preview.splitlines()[:64]
    matched_any = any(
        _match_label_line(ln.strip(), label_pairs)
        or (extra_match is not None and extra_match(ln.strip()))
        for ln in raw_lines
    )
    if sum_match is None and not matched_any:
        return None
    cfg = LOCALES[lang][section_key]
    essay_id = _first_match_group(sum_match)
    new_summary = (
        cfg["summary"].format(essay_id=essay_id)
        if essay_id
        else sanitize_popup_line(summary, max_chars=200)
    )
    new_lines: list[str] = []
    for raw_ln in raw_lines:
        stripped = raw_ln.strip()
        if not stripped:
            continue
        mapped = line_mapper(stripped, cfg)
        new_lines.append(
            mapped if mapped is not None else sanitize_popup_line(stripped, max_chars=180)
        )
    return new_summary, "\n".join(new_lines)


def relocalize_approve_plan_body(
    *,
    lang: PopupLanguage,
    summary: str,
    diff_preview: str,
) -> tuple[str, str] | None:
    """Re-localize a recognized ``approve_plan`` summary/preview when switching languages."""

    def _map_line(stripped: str, cfg: dict[str, Any]) -> str | None:
        hit = _match_label_line(stripped, _PLAN_LABEL_PAIRS)
        if hit is None:
            return None
        key, val = hit
        labels = cfg["labels"]
        if key in {"disagree", "warnings"}:
            return str(labels[key])
        if key == "word_band" and (wb := _WORD_BAND_EN_RE.fullmatch(val)) is not None:
            lo, hi, tgt = wb.groups()
            band = cfg["word_band_value"].format(min_words=lo, max_words=hi, target_words=tgt)
            return f"{labels[key]}{band}"
        return f"{labels[key]}{val}"

    return _relocalize_body(
        lang=lang,
        summary=summary,
        diff_preview=diff_preview,
        section_key="approve_plan_body",
        summary_re=_PLAN_SUMMARY_RE,
        label_pairs=_PLAN_LABEL_PAIRS,
        line_mapper=_map_line,
    )


def relocalize_approve_draft_body(
    *,
    lang: PopupLanguage,
    summary: str,
    diff_preview: str,
) -> tuple[str, str] | None:
    """Re-localize a recognized ``approve_draft`` summary/preview when switching languages."""

    def _map_line(stripped: str, cfg: dict[str, Any]) -> str | None:
        if (vis_hdr := _VISUALS_HEADER_RE.fullmatch(stripped)) is not None:
            count_str = next((g for g in vis_hdr.groups() if g is not None), "0")
            return visual_preview_header(int(count_str), lang)
        if (vis_more := _VISUALS_MORE_RE.fullmatch(stripped)) is not None:
            rem_str = next((g for g in vis_more.groups() if g is not None), "0")
            return visual_preview_more(int(rem_str), lang)
        hit = _match_label_line(stripped, _DRAFT_LABEL_PAIRS)
        if hit is None:
            return None
        key, val = hit
        return f"{cfg['labels'][key]}{val}"

    return _relocalize_body(
        lang=lang,
        summary=summary,
        diff_preview=diff_preview,
        section_key="approve_draft_body",
        summary_re=_DRAFT_SUMMARY_RE,
        label_pairs=_DRAFT_LABEL_PAIRS,
        line_mapper=_map_line,
        extra_match=lambda ln: _VISUALS_HEADER_RE.fullmatch(ln) is not None,
    )
