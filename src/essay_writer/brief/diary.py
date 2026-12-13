"""Reflective diary as a third kind of writing.

The brief decides when the whole assignment is a diary of entries.
Workshop names, one module code, and one deadline are not rules here.
"""

from __future__ import annotations

import re
from typing import Any

from essay_writer.brief import brief_io as essay_brief_io
from essay_writer.citations.textutil import (
    section_word_band,
    unmarked_labels,
    word_band_from_brief_text,
)

MAX_DIARY_ENTRIES = 100

_DIARY_NAME = re.compile(r"(?i)\b(?:reflective diary|learning diary|reflective journal)\b")
_TITLE_DIARY = re.compile(
    r"(?i)(?:assignment(?:\s+title)?(?:\s+\d+)?|title)\s*:\s*[^\n]{0,180}"
    r"\b(?:individual\s+)?(?:reflective diary|learning diary|reflective journal)\b"
)
_ENTRIES = re.compile(
    r"(?i)\b(?:entries|each entry|one entry|per entry|weekly entries|workshop entries)\b"
)
_OWN = re.compile(r"(?i)\b(?:decisions?|learning events?|own practice|first person)\b")
_ANALYSIS = re.compile(r"(?i)\b(?:analys\w*|theory|evidence)\b")
_SECTION_ONLY = re.compile(
    r"(?i)\b(?:reflective section|reflection section|section (?:on|of) reflection)\b"
)
_GENRE_LINE = re.compile(r"(?im)^\s*genre\s*:\s*(essay|report)\b")
_TITLE_OTHER = re.compile(r"(?im)^(?:assignment(?:\s+title)?(?:\s+\d+)?|title)\s*:\s*([^\n]+)$")

_AIM = "aim"
_TASK = "assignment task"
_BLOCK_END = re.compile(
    r"(?i)^(?:aim|assignment task|assignment question|essay question|report question|"
    r"question|task|assignment ask|ask|title|format|genre|module code|module title|"
    r"title page|word count|submission|pages|referencing|harvard|"
    r"marking criteria|assessment criteria|mark scheme|marking guidelines?|"
    r"rubric|feedback form)\b"
)

_OCCASION = re.compile(r"(?i)one entry for each [^:\n]{0,60}:\s*([^\n.]+)")
_ENTRY_COUNT = re.compile(r"(?i)\b(\d+|two|three|four|five|six|seven|eight)\s+entries\b")
_WORD_NUM = {
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
}
_LIST_HEAD = re.compile(
    r"(?i)^\s*#{0,3}\s*"
    r"(?:entries|sections|occasions|workshops?)"
    r"(?:\s+[A-Za-z][A-Za-z'-]*){0,4}"
    r"\s*:?\s*$"
)
_LIST_ITEM = re.compile(r"^\s*(?:[-*]|\d{1,2}[.)])\s+(\S.*?)\s*$")
_BUDGET_UNIT = (
    r"(?:(?:approx\.?|approximately|about|around|up\s+to|max\.?|min\.?|~)\s*)?"
    r"\d[\d,]{0,10}(?:\s*[-–—]\s*\d[\d,]{0,10})?\s*"
    r"(?:words?|%|percent|marks?|pts?|points?)"
)
_PART_BUDGET_PAREN = re.compile(
    rf"\s*\(\s*{_BUDGET_UNIT}(?:\s*[,;/]\s*{_BUDGET_UNIT})?\s*\)\s*$",
    re.IGNORECASE,
)


def clean_part_name(name: str) -> str:
    """Normalise whitespace and strip trailing word/percentage/mark budget parentheticals."""
    cleaned = re.sub(r"\s+", " ", name).strip(" .;")
    while True:
        stripped = _PART_BUDGET_PAREN.sub("", cleaned).strip(" .;")
        if stripped == cleaned:
            break
        cleaned = stripped
    return cleaned


def _title_is_diary(labels: str) -> bool:
    return _TITLE_DIARY.search(labels) is not None


def _title_is_other(labels: str) -> bool:
    match = _TITLE_OTHER.search(labels)
    if match is None:
        return False
    line = match.group(1)
    if _DIARY_NAME.search(line):
        return False
    return re.search(r"(?i)\b(?:essay|report|case study|case analysis)\b", line) is not None


def diary_signals(text: str) -> bool:
    """True when the whole assignment is a reflective diary of entries.

    The name alone is not enough. An essay or a report that only contains
    a reflective section stays that kind of writing.
    """
    if not isinstance(text, str) or not text.strip():
        return False

    labels = unmarked_labels(text)
    if not _DIARY_NAME.search(labels):
        return False
    if not (_ENTRIES.search(labels) or (_OWN.search(labels) and _ANALYSIS.search(labels))):
        return False
    if _title_is_diary(labels):
        return True
    if _GENRE_LINE.search(labels):
        return False
    if _title_is_other(labels):
        return False
    if _SECTION_ONLY.search(labels):
        return False
    return True


def _paragraph(lines: list[str], start: int) -> str:
    taken: list[str] = []
    for line in lines[start:]:
        stripped = line.strip()
        if not stripped:
            if taken:
                break
            continue
        if stripped.startswith("#"):
            break
        if _BLOCK_END.match(stripped) and not taken:
            break
        if _BLOCK_END.match(stripped) and ":" in stripped[:40]:
            break
        taken.append(stripped)
    return " ".join(taken).strip()


def _block_after(labels: str, heading: str) -> str | None:
    lines = labels.splitlines()
    heading_pat = re.escape(heading).replace(r"\ ", r"\s+")
    same_pat = re.compile(rf"(?i)^#{{0,3}}\s*{heading_pat}\s*:\s*(.*)$")
    bare_pat = re.compile(rf"(?i)^#{{0,3}}\s*{heading_pat}\s*:?$")
    for index, line in enumerate(lines):
        stripped = line.strip()
        same = same_pat.match(stripped)
        if same:
            rest = same.group(1).strip()
            extra = _paragraph(lines, index + 1)
            joined = " ".join(part for part in (rest, extra) if part).strip()
            return joined or None
        if bare_pat.fullmatch(stripped):
            return _paragraph(lines, index + 1)
    return None


def diary_ask(text: str) -> str | None:
    """Aim and assignment task, when the brief uses those headings."""
    if not isinstance(text, str) or not text.strip():
        return None

    labels = unmarked_labels(text)
    aim = _block_after(labels, _AIM)
    task = _block_after(labels, _TASK)
    parts = [part for part in (aim, task) if part]
    if not parts:
        return None
    return " ".join(parts)


def named_entries(text: str) -> list[str]:
    """Entry or section names the brief prints. Nothing is added."""
    if not isinstance(text, str) or not text.strip():
        return []
    match = _OCCASION.search(text)
    if match:
        return _split_list(match.group(1))
    names: list[str] = []
    capture = False
    for line in text.splitlines():
        stripped = line.strip()
        if _LIST_HEAD.match(stripped):
            if capture and names:
                break
            capture = True
            continue
        if not capture:
            continue
        item = _LIST_ITEM.match(line)
        if item:
            cleaned = clean_part_name(item.group(1))
            if cleaned:
                names.append(cleaned)
            continue
        if not stripped:
            if names:
                break
            continue
        break
    return names


def entry_count(text: str) -> int | None:
    named = named_entries(text)
    if named:
        return len(named)
    if not isinstance(text, str):
        return None
    match = _ENTRY_COUNT.search(text)
    if match is None:
        return None
    raw = match.group(1).casefold()
    if raw.isdigit():
        return min(int(raw), MAX_DIARY_ENTRIES)
    return _WORD_NUM.get(raw)


def _split_list(blob: str) -> list[str]:
    raw = [re.sub(r"\s+", " ", part).strip(" .;") for part in re.split(r"[,;]", blob)]
    parts = [part for part in raw if part]
    if len(parts) > 1:
        parts[-1] = re.sub(r"(?i)^and\s+", "", parts[-1]).strip(" .;")
    elif len(parts) == 1:
        parts = [
            re.sub(r"\s+", " ", part).strip(" .;")
            for part in re.split(r"(?i)\s+\band\b\s+", parts[0])
            if part.strip(" .;")
        ]
    names: list[str] = []
    for part in parts:
        cleaned = clean_part_name(part)
        if cleaned:
            names.append(cleaned)
    return names


def section_word_plan(
    text: str,
    *,
    names: list[str] | None = None,
    part_count: int | None = None,
) -> dict[str, Any]:
    """Total band plus a length for each entry the brief names.

    A length the brief does not state is a plan. It is not a brief rule
    and it is not a mark band. A clash is shown and neither figure is dropped.
    Names passed in are the assignment record. They are not parsed again.
    """

    total = word_band_from_brief_text(text)
    section = section_word_band(text)
    if names is None:
        names = named_entries(text)
    else:
        names = [name.strip() for name in names if isinstance(name, str) and name.strip()]
    names = names[:MAX_DIARY_ENTRIES]
    if part_count is None:
        count = len(names) if names else (entry_count(text) or 0)
    else:
        count = max(0, part_count)
    count = min(count, MAX_DIARY_ENTRIES)
    clash = None
    plan_not_brief_rule = False
    sections: list[dict[str, Any]] = []
    if section and names:
        for name in names:
            sections.append({**section, "name": name, "from_brief": True, "named_by_brief": True})
    elif section and count:
        for index in range(count):
            sections.append(
                {
                    **section,
                    "name": f"Entry {index + 1}",
                    "from_brief": True,
                    "named_by_brief": False,
                }
            )
    elif total and (names or count) and not section:
        plan_not_brief_rule = True
        labels = names or [f"Entry {index + 1}" for index in range(count)]
        named_by_brief = bool(names)
        limit = total.get("limit")
        tolerance = total.get("tolerance", 0.10)
        if isinstance(limit, int) and limit > 0 and labels:
            base = limit // len(labels)
            extra = limit - base * len(labels)
            for index, name in enumerate(labels):
                part = base + (extra if index == len(labels) - 1 else 0)
                low = round(part * (1 - float(tolerance)))
                high = round(part * (1 + float(tolerance)))
                sections.append(
                    {
                        "name": name,
                        "min": low,
                        "max": high,
                        "limit": part,
                        "tolerance": tolerance,
                        "from_brief": False,
                        "named_by_brief": named_by_brief,
                    }
                )
    if names and not sections:
        for name in names:
            sections.append({"name": name, "from_brief": True, "named_by_brief": True})
    if section and total and sections:
        per = section.get("limit")
        whole = total.get("limit")
        if isinstance(per, int) and isinstance(whole, int) and sections:
            product = per * len(sections)
            total_min = total.get("min")
            total_max = total.get("max")
            if (
                isinstance(total_min, int)
                and isinstance(total_max, int)
                and not (total_min <= product <= total_max)
            ):
                clash = (
                    "The per-entry lengths and the total do not add up. "
                    "The entry length stays on the entry and the total stays on the whole body."
                )
    unnamed_note = None
    if not names and count:
        unnamed_note = "The brief did not name these parts."
    return {
        "total": total,
        "sections": sections,
        "plan_not_brief_rule": plan_not_brief_rule,
        "clash": clash,
        "named_by_brief": bool(names),
        "unnamed_note": unnamed_note,
    }


def section_plan_for(essay_id: str) -> dict[str, Any]:
    """Section lengths from the assignment record, not a second parse."""
    from essay_writer.brief.assignment_gate import assignment_requirements

    record = assignment_requirements(essay_id)
    if record.get("mapped") is False:
        return {
            "ok": False,
            "mapped": False,
            "reason": record.get("reason"),
            "sections": [],
            "total": None,
            "plan_not_brief_rule": False,
            "clash": None,
            "named_by_brief": False,
            "unnamed_note": None,
        }
    stored = record.get("named_entries")
    names = stored if isinstance(stored, list) else []
    if record.get("lock") in {"thesis", "purpose_and_scope"}:
        names = []
        count = 0
    elif isinstance(record.get("part_count"), int):
        count = record["part_count"]
    else:
        count = len(names)
    plan = section_word_plan(
        essay_brief_io.module_brief_text(essay_id), names=names, part_count=count
    )
    plan["unnamed_note"] = record.get("unnamed_note")
    plan["named_by_brief"] = record.get("named_by_brief") is True
    plan["mapped"] = True
    return plan
