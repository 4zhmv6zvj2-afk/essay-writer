"""Reflective diary as a third kind of writing.

The brief decides when the whole assignment is a diary of entries.
Workshop names, one module code, and one deadline are not rules here.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal

from essay_writer.brief import brief_io as essay_brief_io
from essay_writer.brief.cover_spec import (
    _ASSIGNMENT_LINE,
    _BRIEF_TITLE_LINE,
    _CRUMB_LABEL,
    _FIELD_CUE,
    _FIELD_CUE_WORTH,
    _MODULE_TITLE,
    _cover_stored_title,
    _stated_cover_values,
    cover_label_kept,
    gate_tip_cover_title,
    module_id_from_brief,
    stored_cover_title,
    title_page_spec,
)
from essay_writer.brief.cover_spec import diary_ask as diary_ask
from essay_writer.brief.cover_spec import diary_signals as diary_signals
from essay_writer.brief.cover_spec import extract_marking_table as extract_marking_table
from essay_writer.brief.cover_spec import genre_from_brief_text as genre_from_brief_text
from essay_writer.brief.cover_spec import marking_table_bounds as marking_table_bounds
from essay_writer.brief.cover_spec import marking_table_span as marking_table_span
from essay_writer.brief.cover_spec import mint_module_id as mint_module_id
from essay_writer.brief.cover_spec import scrub_title_page_labels as scrub_title_page_labels
from essay_writer.brief.cover_spec import top_column_quote as top_column_quote
from essay_writer.citations.textutil import section_word_band, word_band_from_brief_text
from essay_writer.workspace.paths import module_code, sequence_number

MAX_DIARY_ENTRIES = 100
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

_COVER_RESIDUE = re.compile(
    r"(?i)^(?:"
    r"registration number\s*:|"
    r"word count\s*:|"
    r"counted words\s*:|"
    r"stated word count\s*:|"
    r"conclusion\s*:|"
    r"module title\s*:|"
    r"module code\s*:|"
    r"assignment title\s*:|"
    r"name\s*:"
    r")"
)
_MARGIN = re.compile(r"(?i)(\d+(?:\.\d+)?)\s*cm\s+margins")
_PAGE_RIGHT = re.compile(
    r"(?i)(?:"
    r"page\s+numbers?.{0,80}?(?:lower|bottom)[\s-]*right"
    r"|(?:lower|bottom)[\s-]*right.{0,80}?page\s+numbers?"
    r")"
)
_SIZE = re.compile(r"(?i)\bsize\s+12\b")
_HEADING_LARGER = re.compile(r"(?i)heading[^\n]{0,40}\b(?:14|16|18|larger)\b")
_JUSTIFY = re.compile(
    r"(?i)fully justified|body text[^\n]{0,40}justif|\bjustif\w*\s+(?:body\s+)?text\b"
)

NAME_KEYS = frozenset({"student_name", "student"})
NUMBER_KEYS = frozenset({"student_number", "student_id", "student_no", "registration_number"})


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
            names.append(item.group(1).strip())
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
    parts = re.split(r",|\band\b|&", blob)
    names: list[str] = []
    for part in parts:
        cleaned = re.sub(r"\s+", " ", part).strip(" .;")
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


def conclusion_chat_line(pack: dict[str, Any]) -> str:
    """Kept for word.py compatibility; returns empty string now that conclusion chat is removed."""
    del pack
    return ""


def assignment_on_cover(
    pack: dict[str, Any],
    report: dict[str, Any],
    brief: str,
) -> str:
    """The assignment title the cover prints.

    A pack title of Draft is the working file, not the assignment title.
    The brief's own assignment-title line is used when the pack has none.
    Nothing is invented.
    """
    for key in ("assessment", "title"):
        if not isinstance(pack, dict):
            break
        found = _cover_stored_title(pack.get(key))
        if found:
            return found
    found = _cover_stored_title(report.get("title"))
    if found:
        return found
    if not isinstance(brief, str):
        return ""
    match = _ASSIGNMENT_LINE.search(brief)
    if match is not None:
        return match.group(1).strip()
    match = _BRIEF_TITLE_LINE.search(brief)
    if match is None:
        return ""
    return match.group(1).strip()


def cover_residue_line(line: str, cover_lines: list[str] | None = None) -> bool:
    """An earlier cover line or a Draft wrapper line. Essay prose is kept."""
    text = line.strip()
    if not text:
        return True
    if gate_tip_cover_title(text):
        return True
    folded = text.casefold()
    if folded in {"draft", "references"}:
        return True
    if cover_lines:
        known = {item.strip().casefold() for item in cover_lines if item and item.strip()}
        if folded in known:
            return True
    if _COVER_RESIDUE.match(text):
        return True
    if text.endswith(":") and len(text.split()) <= 8:
        return True
    if len(text.split()) <= 6 and _CRUMB_LABEL.search(text):
        return True
    if len(text.split()) <= 24 and _FIELD_CUE.search(text) and _FIELD_CUE_WORTH.search(text):
        return True
    return False


def title_page_extra_values(pack: dict[str, Any]) -> dict[str, str]:
    """Values the pack supplies for asked title-page labels outside the known keys."""
    raw = pack.get("title_page_fields")
    if not isinstance(raw, dict):
        return {}
    kept: dict[str, str] = {}
    for key, value in raw.items():
        if not isinstance(key, str) or not isinstance(value, str):
            continue
        text = value.strip()
        if text:
            kept[key.casefold()] = text
    return kept


def custom_cover_value(label: str, pack: dict[str, Any]) -> str | None:
    """Stored value for a brief-named cover label. Nothing is invented."""
    key = label.casefold()
    found = title_page_extra_values(pack).get(key)
    if found:
        return found
    alias = key.replace(" ", "_")
    if alias in {"title", "essay_title", "programme"}:
        raw = pack.get("title" if alias == "essay_title" else alias)
        if isinstance(raw, str) and raw.strip():
            return raw.strip()
    return None


def blank_field_labels(spec: dict[str, Any], brief: str = "") -> list[str]:
    """Cover labels for asked fields that are not known keys. The value stays blank.

    Labels already stored on the assignment record are filtered again, so a
    mark-scheme crumb cached from an earlier read is not printed.
    """
    values = _stated_cover_values(brief) if isinstance(brief, str) and brief.strip() else []
    lines: list[str] = []
    for label in spec.get("labels") or []:
        if not isinstance(label, str):
            continue
        text = label.strip().rstrip(":").strip()
        if text and cover_label_kept(text, values):
            lines.append(f"{text}:")
    return lines


def _cover_line_present(lines: list[str], text: str) -> bool:
    """True when an exact cover line or the same assignment title is already printed."""
    wanted = text.strip()
    if not wanted:
        return False
    folded = wanted.casefold()
    for line in lines:
        if line.strip() == wanted:
            return True
        if line.strip().casefold() == folded:
            return True
    return False


@dataclass(frozen=True)
class CoverFieldRow:
    """One cover row from the brief and marking table. Values are never invented."""

    label: str
    value: str
    kind: Literal["asked", "house"]
    key: str = ""


def print_cover_row(row: CoverFieldRow) -> str:
    """Format one cover row. A filled custom field is a bare value; empty is Label:."""
    value = row.value
    label = row.label
    key = row.key
    if key == "registration":
        return f"Registration number: {value}" if value else "Registration number:"
    if key == "word_count":
        return f"Word count: {value}" if value else "Word count:"
    if key == "stated_word_count":
        return f"Stated word count: {value}"
    if key == "module_title" and not value:
        return "Module title:"
    if key == "module_code" and not value:
        return "Module code:"
    if key == "assignment_title" and not value:
        return "Assignment title:"
    if key == "name" and not value:
        return "Name:"
    if key == "custom" and not value:
        return f"{label}:"
    if value:
        return value
    if label:
        return f"{label}:"
    return ""


def _row_present(rows: list[CoverFieldRow], text: str) -> bool:
    wanted = text.strip()
    if not wanted:
        return False
    folded = wanted.casefold()
    for row in rows:
        line = print_cover_row(row)
        if line.strip() == wanted or line.strip().casefold() == folded:
            return True
    return False


def _put_stored_title_first(
    rows: list[CoverFieldRow],
    pack: dict[str, Any],
    report: dict[str, Any],
) -> list[CoverFieldRow]:
    """A real stored title is the first visible line. A placeholder stays off."""
    title = stored_cover_title(pack, report)
    if not title:
        return rows
    kept = [row for row in rows if print_cover_row(row).strip() != title]
    return [CoverFieldRow("", title, "house", "assignment_title"), *kept]


def cover_field_rows(
    essay_id: str,
    pack: dict[str, Any],
    report: dict[str, Any],
    *,
    essay: bool,
) -> list[CoverFieldRow]:
    """Brief plus marking table → ordered cover rows.

    Programme rows print only when the brief asks. A diary cover and an essay
    cover use that same rule. A real stored title is the first line.
    """
    from essay_writer.brief.assignment_gate import assignment_requirements, read_assignment
    from essay_writer.brief.programme import PROGRAMME

    brief = essay_brief_io.module_brief_text(essay_id)
    seen = assignment_requirements(essay_id)
    stored = seen.get("title_page")
    spec = stored if isinstance(stored, dict) and stored.get("fields") else title_page_spec(brief)
    fields = list(spec.get("fields") or [])
    rows: list[CoverFieldRow] = []

    if spec.get("programme"):
        for programme_key in ("partner", "award", "title", "code"):
            rows.append(CoverFieldRow("", str(PROGRAMME[programme_key]), "house", "programme"))

    module_title = pack.get("module_title")
    if not isinstance(module_title, str) or not module_title.strip():
        found = _MODULE_TITLE.search(brief)
        module_title = found.group(1).strip() if found else ""
    assignment = assignment_on_cover(pack, report, brief)
    code = module_id_from_brief(brief) or module_code(essay_id)
    number_str = _present_text(pack.get("registration_number")) or _present_text(
        pack.get("student_number")
    )
    counted = report.get("word_count", {}).get("counted")
    counted_str = str(counted) if isinstance(counted, int) else ""

    for key in fields:
        if key == "module_title":
            value = (
                module_title.strip()
                if isinstance(module_title, str) and module_title.strip()
                else ""
            )
            rows.append(CoverFieldRow("Module title", value, "asked", "module_title"))
        elif key == "module_code":
            rows.append(
                CoverFieldRow(
                    "Module code",
                    str(code) if code else "",
                    "asked",
                    "module_code",
                )
            )
        elif key == "assignment_title":
            value = assignment.strip() if isinstance(assignment, str) and assignment.strip() else ""
            rows.append(CoverFieldRow("Assignment title", value, "asked", "assignment_title"))
        elif key == "registration" and spec.get("registration"):
            rows.append(CoverFieldRow("Registration number", number_str, "asked", "registration"))
        elif key == "word_count":
            rows.append(CoverFieldRow("Word count", counted_str, "asked", "word_count"))
        elif key == "name" and spec.get("name") == "required":
            student = pack.get("student_name")
            value = student.strip() if isinstance(student, str) and student.strip() else ""
            rows.append(CoverFieldRow("Name", value, "asked", "name"))

    stated_values = _stated_cover_values(brief)
    for label in spec.get("labels") or []:
        if not isinstance(label, str):
            continue
        text = label.strip().rstrip(":").strip()
        if not text:
            continue
        stored_value = custom_cover_value(text, pack)
        if stored_value:
            rows.append(CoverFieldRow(text, stored_value, "asked", "custom"))
        elif cover_label_kept(text, stated_values):
            rows.append(CoverFieldRow(text, "", "asked", "custom"))

    if spec.get("name") != "required":
        rows = [
            row
            for row in rows
            if row.key != "name" and not _looks_like_name_line(print_cover_row(row), pack)
        ]

    if not essay:
        if seen.get("lock") == "entries" or seen.get("format") == "reflective diary":
            if sequence_number(essay_id) is not None:
                sequence_label = essay_id
            else:
                sequence_label = str(module_id_from_brief(brief) or module_code(essay_id) or "")
            if sequence_label and not _row_present(rows, sequence_label):
                rows.append(CoverFieldRow("", sequence_label, "house", "sequence_id"))
        return _put_stored_title_first(rows, pack, report)

    record = read_assignment(essay_id)
    if record.get("active") is True and record.get("mapped") is False:
        return _put_stored_title_first(rows, pack, report)
    lock = record.get("lock")

    if lock in {None, "thesis", "purpose_and_scope"}:
        if sequence_number(essay_id) is not None:
            sequence_label = essay_id
        else:
            sequence_label = str(module_id_from_brief(brief) or module_code(essay_id) or "")
        if sequence_label and not _row_present(rows, sequence_label):
            rows.append(CoverFieldRow("", sequence_label, "house", "sequence_id"))
        if (
            isinstance(assignment, str)
            and assignment.strip()
            and not _row_present(rows, assignment.strip())
        ):
            rows.append(CoverFieldRow("", assignment.strip(), "house", "assignment_title"))
        if lock in {None, "purpose_and_scope"} and not any(row.key == "word_count" for row in rows):
            rows.append(CoverFieldRow("Word count", counted_str, "house", "word_count"))

    stated = report.get("word_count", {}).get("stated")
    if isinstance(stated, int) and not any(row.key == "stated_word_count" for row in rows):
        rows.append(CoverFieldRow("Stated word count", str(stated), "house", "stated_word_count"))

    return _put_stored_title_first(rows, pack, report)


def cover_lines_from_field_rows(
    essay_id: str,
    pack: dict[str, Any],
    rows: list[CoverFieldRow],
) -> list[str]:
    """Print cover rows. Registration is ordered before counted words when stored."""
    from essay_writer.brief.assignment_gate import assignment_requirements

    seen = assignment_requirements(essay_id)
    stored = seen.get("title_page")

    brief = essay_brief_io.module_brief_text(essay_id)
    spec = stored if isinstance(stored, dict) and stored.get("fields") else title_page_spec(brief)
    lines = [print_cover_row(row) for row in rows]
    lines = [line for line in lines if line]
    if spec.get("name") != "required":
        lines = [line for line in lines if not _looks_like_name_line(line, pack)]
    return with_registration_line(lines, spec, pack)


def ensure_house_cover_lines(
    essay_id: str,
    pack: dict[str, Any],
    report: dict[str, Any],
    lines: list[str],
) -> list[str]:
    """Module or sequence id, assignment title, and report word count when the brief stayed silent."""
    from essay_writer.brief.assignment_gate import read_assignment

    record = read_assignment(essay_id)
    if record.get("active") is True and record.get("mapped") is False:
        return lines
    lock = record.get("lock")
    if lock not in {None, "thesis", "purpose_and_scope"}:
        return lines
    brief = essay_brief_io.module_brief_text(essay_id)
    if sequence_number(essay_id) is not None:
        code = essay_id
    else:
        code = module_id_from_brief(brief) or module_code(essay_id)
    assignment = assignment_on_cover(pack, report, brief)
    counted = report.get("word_count", {}).get("counted")
    out = list(lines)
    if code and not _cover_line_present(out, str(code)):
        out.append(str(code))
    if (
        isinstance(assignment, str)
        and assignment.strip()
        and not _cover_line_present(out, assignment)
    ):
        out.append(assignment.strip())
    if lock in {None, "purpose_and_scope"} and not any(
        item.startswith(("Word count:", "Counted words:")) for item in out
    ):
        if isinstance(counted, int):
            out.append(f"Word count: {counted}")
        else:
            out.append("Word count:")
    return out


def registration_cover_line(spec: dict[str, Any], pack: dict[str, Any]) -> str | None:
    """The registration line when the brief asks and a number is already stored."""
    if not spec.get("registration"):
        return None
    number = pack.get("registration_number") or pack.get("student_number")
    if number in (None, "", False):
        return None
    return f"Registration number: {number}"


def with_registration_line(
    lines: list[str],
    spec: dict[str, Any],
    pack: dict[str, Any],
) -> list[str]:
    """Put the stored registration on the one cover, before the counted words."""
    line = registration_cover_line(spec, pack)
    if line is None:
        return lines
    if any(item.startswith("Registration number:") for item in lines):
        return lines
    for index, item in enumerate(lines):
        if item.startswith(("Word count:", "Counted words:")):
            return lines[:index] + [line] + lines[index:]
    return lines + [line]


def layout_spec(text: str) -> dict[str, Any]:
    """Page layout the brief states, for every writing type. Silence leaves the app measurement."""
    spec: dict[str, Any] = {}
    if not isinstance(text, str) or not text.strip():
        return spec
    margin = _MARGIN.search(text)
    if margin:
        spec["margin_cm"] = float(margin.group(1))
    if _PAGE_RIGHT.search(text):
        spec["page_number"] = "right"
    if _SIZE.search(text) and not _HEADING_LARGER.search(text):
        spec["body_pt"] = 12
        spec["heading_pt"] = 12
    if _JUSTIFY.search(text):
        spec["justify"] = True
    return spec


def layout_for(essay_id: str) -> dict[str, Any]:
    """Page layout on the assignment record. The brief is read once into that record."""
    from essay_writer.brief.assignment_gate import read_assignment

    stored = read_assignment(essay_id).get("page_layout")
    if isinstance(stored, dict):
        return dict(stored)
    return layout_spec(essay_brief_io.module_brief_text(essay_id))


def title_page_cover_lines(
    essay_id: str,
    pack: dict[str, Any],
    report: dict[str, Any],
) -> list[str]:
    """Title-page lines the brief asks for. A missing value stays a blank label.

    Programme rows print only when the brief asks. House sequence and
    word-count rows are not added on this path.
    """
    rows = cover_field_rows(essay_id, pack, report, essay=False)
    return cover_lines_from_field_rows(essay_id, pack, rows)


def diary_cover_lines(
    essay_id: str,
    pack: dict[str, Any],
    report: dict[str, Any],
) -> list[str]:
    """Diary cover: brief-asked fields, plus the sequence id. Programme prints when the brief asks."""
    rows = cover_field_rows(essay_id, pack, report, essay=False)
    return cover_lines_from_field_rows(essay_id, pack, rows)


def _present_text(value: object) -> str:
    """Stored cover text. Whitespace is empty and is not a registration number."""
    if value in (None, "", False):
        return ""
    if isinstance(value, str):
        return value.strip()
    return str(value).strip()


def missing_cover_fields(
    essay_id: str,
    pack: dict[str, Any],
    report: dict[str, Any],
) -> list[str]:
    """Required cover fields with no stored value. Custom labels use title_page_fields."""
    from essay_writer.brief.assignment_gate import assignment_requirements

    record = assignment_requirements(essay_id)
    if record.get("mapped") is False:
        return []
    spec = record.get("title_page")
    if not isinstance(spec, dict):
        return []
    brief = essay_brief_io.module_brief_text(essay_id)
    missing: list[str] = []
    number = _present_text(pack.get("registration_number")) or _present_text(
        pack.get("student_number")
    )
    if spec.get("registration") and not number:
        missing.append("registration number")
    student = pack.get("student_name")
    if spec.get("name") == "required" and not (isinstance(student, str) and student.strip()):
        missing.append("name")
    module_title = pack.get("module_title")
    if not isinstance(module_title, str) or not module_title.strip():
        found = _MODULE_TITLE.search(brief)
        module_title = found.group(1).strip() if found else ""
    assignment = assignment_on_cover(pack, report, brief)
    code = module_id_from_brief(brief) or module_code(essay_id)
    counted = report.get("word_count", {}).get("counted")
    fields = list(spec.get("fields") or [])
    if "module_title" in fields and not (isinstance(module_title, str) and module_title.strip()):
        missing.append("module title")
    if "module_code" in fields and not code:
        missing.append("module code")
    if "assignment_title" in fields and not (isinstance(assignment, str) and assignment.strip()):
        missing.append("assignment title")
    if "word_count" in fields and not isinstance(counted, int):
        missing.append("word count")
    for label in spec.get("labels") or []:
        if not isinstance(label, str):
            continue
        text = label.strip().rstrip(":").strip()
        if not text or not cover_label_kept(text, _stated_cover_values(brief)):
            continue
        if custom_cover_value(text, pack):
            continue
        missing.append(text.lower())
    return missing


def _looks_like_name_line(line: str, pack: dict[str, Any]) -> bool:
    student = pack.get("student_name")
    if isinstance(student, str) and student.strip() and student.strip() in line:
        return True
    return False


def blocked_identity_keys(essay_id: str, pack: dict[str, Any]) -> list[str]:
    """Student fields the file must not carry.

    The title page on the assignment record decides. A registration number
    is allowed when the brief asks, and a name only when the brief asks.
    An unmapped writing type blocks every student field.
    """
    from essay_writer.brief.assignment_gate import read_assignment
    from essay_writer.brief.programme import STUDENT_KEYS

    record = read_assignment(essay_id)
    stored = record.get("title_page")
    spec = stored if record.get("mapped") is not False and isinstance(stored, dict) else None
    blocked: list[str] = []
    keys = set(STUDENT_KEYS) | {"registration_number"}
    for key in keys:
        if key not in pack or pack.get(key) in (None, "", False):
            continue
        if spec is None:
            blocked.append(key)
            continue
        if key in NAME_KEYS:
            if spec.get("name") != "required":
                blocked.append(key)
            continue
        if key in NUMBER_KEYS:
            if not spec.get("registration"):
                blocked.append(key)
            continue
        blocked.append(key)
    return blocked
