"""Brief to assignment record.

One read fills the parts, the title page, and the findings-opening label.
Stage 2, stage 3, stage 5, and Word read that record. A writing type with
no mapping does not use the essay or report contract.

The findings-opening label selects the shared standard sentence.
findings_note_clears and the mid-status basis both read that sentence.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from essay_writer.brief import assignment_gate as essay_assignment_gate
from essay_writer.brief.assignment_gate import mark_scheme_text
from essay_writer.brief.cover_spec import (
    layout_spec,
    missing_cover_fields,
    module_id_from_brief,
    module_title_from_brief,
    scrub_title_page_labels,
    title_page_spec,
)
from essay_writer.brief.diary import (
    clean_part_name as _clean_part_name,
)
from essay_writer.brief.diary import (
    diary_ask,
    diary_signals,
    entry_count,
    named_entries,
)
from essay_writer.citations.textutil import unmarked_labels
from essay_writer.workspace.confirm import refuse
from essay_writer.workspace.paths import module_code
from essay_writer.workspace.state import load_state, save_state

FINDINGS_HOW_TO_SCORE_HIGH = "how_to_score_high"
FINDINGS_MARK_SCHEME = "mark_scheme"
FINDINGS_NONE = "none"

UNMAPPED_REASON = (
    "This writing type has no brief-to-assignment mapping. "
    "It does not use the essay or report contract."
)
MAPPED_TYPE_OVERLAY = (
    "The assignment record holds the parts, the title page, the page layout, and the kept decision. "
    "Follow that record. Print a registration number when that record requires it. "
    "Put the page number where that record says."
)
UNNAMED_NOTE = "The brief did not name these parts."

REQUIRED_MAPPING_KEYS = (
    "named_entries",
    "title_page",
    "findings_opening",
    "lock",
)

CONTRACT_STAGES = frozenset({"2", "3", "5"})

_GENERIC_ENTRY = re.compile(r"(?i)\bentry\s+\d+\b")
_GENERIC_HEADING = re.compile(r"(?i)^entry\s+\d+$")
_BRIEF_GENRE_LINE = re.compile(r"(?im)^\s*genre\s*:\s*([a-z][a-z0-9_-]{0,40})\b")
_PROGRAMME_LINE = re.compile(r"(?im)^\s*(?:(?:degree|course)\s+)?program(?:me)?\s*:\s*(.+?)\s*$")

Mapper = Callable[..., dict[str, Any]]
_MAPPERS: dict[str, Mapper] = {}


def genre_from_brief_text(text: str) -> str | None:
    """Genre the brief names. Nothing is guessed from the module code.

    A reflective diary of entries is chosen before a missing essay or report
    label is treated as no format. An explicit essay or report line still wins
    when the assignment is that kind of writing.
    """
    if not isinstance(text, str) or not text.strip():
        return None
    if diary_signals(text):
        return "diary"
    match = _BRIEF_GENRE_LINE.search(unmarked_labels(text))
    if match is None:
        return None
    return match.group(1).casefold()


def contract_question(writing_type: str | None, text: str) -> str | None:
    """Writing-type-specific question extractor when the brief uses type headings."""
    if writing_type == "diary":
        return diary_ask(text)
    return None


def finalize_contract_title_page(
    record: dict[str, Any],
    *,
    essay_id: str,
    writing_type: str | None,
    brief_body: str,
    brief: str,
    table_span: str,
) -> None:
    """Re-parse cover asks with any marking table, scrub crumbs, and extract module/programme."""
    title_page = record.get("title_page")
    if not isinstance(title_page, dict):
        return
    if writing_type in {None, "essay", "report", "diary"} and brief_body and table_span:
        title_page = title_page_spec(f"{brief_body}\n{table_span}")
    source_text = brief_body or brief
    cleaned_tp = scrub_title_page_labels(title_page, source_text)
    record["title_page"] = cleaned_tp
    tp_fields = set(cleaned_tp.get("fields") or ())
    tp_labels = {str(lbl).casefold() for lbl in (cleaned_tp.get("labels") or ())}
    if "module_code" in tp_fields:
        found_code = module_id_from_brief(source_text) or module_code(essay_id)
        if found_code:
            record["module_code"] = found_code
    if "module_title" in tp_fields or "module title" in tp_labels:
        found_title = module_title_from_brief(source_text)
        if found_title:
            record["module_title"] = found_title
    if cleaned_tp.get("programme") is True or "programme" in tp_labels:
        prog_match = _PROGRAMME_LINE.search(source_text)
        if prog_match and prog_match.group(1).strip():
            record["programme"] = prog_match.group(1).strip()


def writing_type_of(prescribed: str | None) -> str | None:
    """Genre key for the mapping. The reflective-diary format uses diary."""
    if not isinstance(prescribed, str) or not prescribed.strip():
        return None
    if prescribed.strip().casefold() == "reflective diary":
        return "diary"
    return prescribed.strip().casefold()


def has_mapping(writing_type: str | None) -> bool:
    return isinstance(writing_type, str) and writing_type in _MAPPERS


def register_mapping(writing_type: str, mapper: Mapper) -> None:
    """Add a writing type. Essay, report, and diary stay registered here."""
    key = writing_type.strip().casefold()
    if not key or key in {"essay", "report", "diary"}:
        raise ValueError("essay, report, and diary already have mappings")
    _MAPPERS[key] = mapper


def unregister_mapping(writing_type: str) -> None:
    key = writing_type.strip().casefold()
    if key in {"essay", "report", "diary"}:
        return
    _MAPPERS.pop(key, None)


def _parts(text: str, *, use_list: bool) -> dict[str, Any]:

    names = named_entries(text) if use_list else []
    count = entry_count(text) if use_list else None
    if use_list and not names and count:
        note = UNNAMED_NOTE
    else:
        note = None
    return {
        "named_entries": names,
        "named_by_brief": bool(names),
        "part_count": count,
        "unnamed_note": note,
    }


def _opening(kind: str, *, has_scheme: bool) -> str:
    if not has_scheme:
        return FINDINGS_NONE
    return kind


def _map_essay(text: str, *, has_scheme: bool) -> dict[str, Any]:
    return {
        **_parts(text, use_list=False),
        "lock": "thesis",
        "title_page": title_page_spec(text),
        "findings_opening": _opening(FINDINGS_MARK_SCHEME, has_scheme=has_scheme),
    }


_REPORT_LIST_HEAD = re.compile(
    r"(?i)^\s*#{0,3}\s*(?:(?:required|report|main)\s+){0,2}"
    r"sections?(?:\s+headings?)?(?:\s+[A-Za-z][A-Za-z'\-]*){0,2}\s*:?\s*$"
)
_REPORT_LIST_ITEM = re.compile(r"^\s*(?:[-*]|\d{1,2}[.)])\s+(\S.*?)\s*$")
_REPORT_HEADING_PREFIX = re.compile(r"^\d+(?:\.\d+)*[.)]?\s+")


def report_section_names(text: str) -> list[str]:
    """Section names a report brief or mark scheme lists under a sections heading.

    A workshop list, an entry list, or prose is not this list. Nothing is added.
    """
    if not isinstance(text, str) or not text.strip():
        return []
    names: list[str] = []
    capture = False
    for line in text.splitlines():
        stripped = line.strip()
        if _REPORT_LIST_HEAD.match(stripped):
            if capture and names:
                break
            capture = True
            continue
        if not capture:
            continue
        item = _REPORT_LIST_ITEM.match(line)
        if item:
            cleaned = _clean_part_name(item.group(1))
            if cleaned:
                names.append(cleaned)
            continue
        if not stripped:
            if names:
                break
            continue
        break
    return names


def _map_report(text: str, *, has_scheme: bool, scheme: str = "") -> dict[str, Any]:
    """A report keeps the sections the brief or the mark scheme names.

    The list is read, never widened: a brief that names no section adds none.
    """
    names = report_section_names(text) or report_section_names(scheme)
    parts = {
        "named_entries": names,
        "named_by_brief": bool(names),
        "part_count": len(names) or None,
        "unnamed_note": None,
        "named_parts_source": "report" if names else None,
    }
    return {
        **parts,
        "lock": "purpose_and_scope",
        "title_page": title_page_spec(text),
        "findings_opening": _opening(FINDINGS_MARK_SCHEME, has_scheme=has_scheme),
    }


def _map_diary(text: str, *, has_scheme: bool) -> dict[str, Any]:
    return {
        **_parts(text, use_list=True),
        "named_parts_source": "diary",
        "lock": "entries",
        "title_page": title_page_spec(text),
        "findings_opening": _opening(FINDINGS_HOW_TO_SCORE_HIGH, has_scheme=has_scheme),
    }


_MAPPERS["essay"] = _map_essay
_MAPPERS["report"] = _map_report
_MAPPERS["diary"] = _map_diary


def _unmapped(writing_type: str) -> dict[str, Any]:
    return {
        "mapped": False,
        "writing_type": writing_type,
        "named_entries": [],
        "named_by_brief": False,
        "part_count": None,
        "unnamed_note": None,
        "lock": None,
        "title_page": None,
        "findings_opening": None,
        "reason": UNMAPPED_REASON,
    }


def _unlabeled(text: str, *, has_scheme: bool) -> dict[str, Any]:
    return {
        "mapped": True,
        "writing_type": None,
        "named_entries": [],
        "named_by_brief": False,
        "part_count": None,
        "unnamed_note": None,
        "lock": None,
        "title_page": title_page_spec(text),
        "findings_opening": _opening(FINDINGS_MARK_SCHEME, has_scheme=has_scheme),
    }


def contract_for(
    writing_type: str | None,
    text: str,
    *,
    has_scheme: bool,
    scheme: str = "",
) -> dict[str, Any]:
    """The brief fields for this writing type. An unknown type fails closed."""

    if not writing_type:
        filled = _unlabeled(text, has_scheme=has_scheme)
        filled["page_layout"] = layout_spec(text)
        return filled
    mapper = _MAPPERS.get(writing_type)
    if mapper is None:
        row = _unmapped(writing_type)
        row["page_layout"] = {}
        return row
    row = (
        mapper(text, has_scheme=has_scheme, scheme=scheme)
        if writing_type == "report"
        else mapper(text, has_scheme=has_scheme)
    )
    if not isinstance(row, dict) or any(key not in row for key in REQUIRED_MAPPING_KEYS):
        missed = _unmapped(writing_type)
        missed["page_layout"] = {}
        return missed
    filled = dict(row)
    filled["page_layout"] = layout_spec(text)
    filled["mapped"] = True
    filled["writing_type"] = writing_type
    return filled


def _record(essay_id: str) -> dict[str, Any]:

    return essay_assignment_gate.read_assignment(essay_id)


def assignment_silence_gaps(essay_id: str) -> list[str]:
    """Gap sentences when a brief or scheme is on the module but silent on a requirement.

    Stage 1 and stage 3 doors attach these beside the Basics pass so the chat names
    what is missing without filling samples-study defaults. The format and
    question sentences are the same ones the Basics pass speaks: a brief whose
    prose shows a signal says the read failed, not that the brief is silent.
    """
    record = _record(essay_id)
    if record.get("active") is not True:
        return []
    gaps: list[str] = []
    if not record.get("format"):
        gaps.append(essay_assignment_gate.format_gap_line(essay_id, record.get("format")))
    if not record.get("question"):
        gaps.append(essay_assignment_gate.question_gap_line(essay_id, record.get("question")))
    from essay_writer.specialists.writer import document_word_band

    if not document_word_band(essay_id):
        gaps.append("Word band: the brief does not name one.")
    return gaps


def opening_card_lines(essay_id: str, stage: str) -> list[str]:
    """Part names and the top band a next-stage Confirm note has to carry."""
    record = _record(essay_id)
    lines: list[str] = []
    if stage in CONTRACT_STAGES:
        for name in record.get("named_entries") or []:
            if isinstance(name, str) and name.strip():
                lines.append(name.strip())
    band = record.get("highest_band")
    if isinstance(band, str) and band.strip():
        lines.append(band.strip())
    return lines


def stage_contract_refusal(essay_id: str, stage: str, text: str) -> dict[str, Any] | None:
    """Refuse an unmapped type, and Entry N when the brief named the parts."""

    record = _record(essay_id)
    if record.get("active") is not True:
        return None
    if record.get("mapped") is False:
        return refuse(
            "brief-mapping",
            str(record.get("reason") or UNMAPPED_REASON),
            next="Check the assignment brief format or ask to map this task type, then try again.",
        )
    if stage not in CONTRACT_STAGES:
        return None
    if stage == "2" and record.get("named_parts_source") == "report":
        # A report's named sections belong to the draft headings, not the
        # purpose-and-scope lock, so stage 2 is not refused on them.
        return None
    names = [
        name
        for name in (record.get("named_entries") or [])
        if isinstance(name, str) and name.strip()
    ]
    if not names:
        return None
    body = text or ""
    missing = [name for name in names if name.casefold() not in body.casefold()]
    generic = _GENERIC_ENTRY.search(body) is not None
    if not missing and not generic:
        return None
    shown = "; ".join(names)
    if record.get("named_parts_source") == "report":
        reason = f"The brief names these report sections: {shown}. Use those section names instead."
    else:
        reason = f"The brief names these parts: {shown}. Entry numbers are not those names."
    return refuse(
        "named-parts",
        reason,
        next="Use the exact part names from the assignment brief, then try this step again.",
        named_entries=names,
    )


def missing_title_fields(
    essay_id: str,
    pack: dict[str, Any],
    report: dict[str, Any] | None = None,
) -> list[str]:
    """Required title-page fields the pack does not carry. Nothing is invented.

    A forbidden or silent name is not missing. An asked label with no stored
    value is left blank on the cover and blocks Word until it is supplied.
    """

    if report is None:
        report = {
            "title": pack.get("title") or pack.get("assessment"),
            "word_count": {},
        }
    return missing_cover_fields(essay_id, pack, report)


def named_heading_issues(essay_id: str, headings: list[str]) -> list[str]:
    """Word headings against the names on the assignment record."""
    from essay_writer.word.draft_from_review import scheme_section_titles

    if scheme_section_titles(mark_scheme_text(essay_id)):
        # Mark-scheme section titles are already the heading check. They win.
        return []
    record = _record(essay_id)
    if record.get("mapped") is False:
        return []
    names = [
        cleaned
        for name in (record.get("named_entries") or [])
        if isinstance(name, str) and (cleaned := _clean_part_name(name))
    ]
    if not names:
        return []
    clean = [
        heading.strip() for heading in headings if isinstance(heading, str) and heading.strip()
    ]
    is_report = record.get("named_parts_source") == "report"
    comparable = (
        [_REPORT_HEADING_PREFIX.sub("", heading).strip() for heading in clean]
        if is_report
        else clean
    )
    shown = "; ".join(names)
    if any(_GENERIC_HEADING.fullmatch(heading) for heading in comparable):
        if is_report:
            return [
                f"The brief names these report sections: {shown}. Use those section names instead."
            ]
        return [f"The brief names these parts: {shown}. Entry numbers are not those names."]
    if [heading.casefold() for heading in comparable] != [name.casefold() for name in names]:
        if is_report:
            return [
                f"The report headings are the sections the brief names, in that order: {shown}."
            ]
        return [f"The headings are the parts the brief names, in that order: {shown}."]
    return []


def word_contract_refusal(
    essay_id: str,
    pack: dict[str, Any],
    report: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Word refuses a missing required field, generic headings, or an unmapped type."""

    record = _record(essay_id)
    if record.get("active") is True and record.get("mapped") is False:
        return refuse(
            "brief-mapping",
            str(record.get("reason") or UNMAPPED_REASON),
            next="Check the assignment brief format or ask to map this task type, then try again.",
            wrote=False,
        )
    if report is None:
        from essay_writer.word.validate import inspect_pack

        report = inspect_pack(essay_id, pack)
    missing = missing_title_fields(essay_id, pack, report)
    if missing:
        if len(missing) == 1:
            reason = (
                f"The title page is missing the {missing[0]}. Supply it. "
                "It is not invented and it is not taken from a sample."
            )
        else:
            shown = ", ".join(missing)
            reason = (
                f"The title page is missing the {shown}. Supply them. "
                "They are not invented and they are not taken from a sample."
            )
        return refuse(
            "title-page",
            reason,
            next="Provide the missing title-page details in this chat, then try again.",
            missing_fields=missing,
            wrote=False,
        )
    headings: list[str] = []
    sections = pack.get("sections")
    if isinstance(sections, list):
        for section in sections:
            if isinstance(section, dict) and isinstance(section.get("heading"), str):
                headings.append(section["heading"])
    issues = named_heading_issues(essay_id, headings)
    if issues:
        return refuse(
            "named-parts",
            issues[0],
            next=(
                "Match the section headings to the parts named in the assignment brief, "
                "then try again."
            ),
            wrote=False,
        )
    return None


def sequence_registration(essay_id: str) -> str | None:
    """The registration number stored once on this sequence. Nothing is invented."""

    number = load_state(essay_id).get("registration_number")
    if isinstance(number, str) and number.strip():
        return number.strip()
    return None


def remember_registration(essay_id: str, number: object) -> str | None:
    """Store the first non-empty number. A later call reuses that value."""

    stored = sequence_registration(essay_id)
    if stored:
        return stored
    if not isinstance(number, str) or not number.strip():
        return None
    state = load_state(essay_id)
    state["registration_number"] = number.strip()
    save_state(essay_id, state)
    return number.strip()


def pack_with_registration(essay_id: str, pack: dict[str, Any]) -> dict[str, Any]:
    """Copy the stored number onto a pack when the assignment record requires it."""
    record = _record(essay_id)
    spec = record.get("title_page")
    if not isinstance(spec, dict) or not spec.get("registration"):
        return pack
    filled = dict(pack)
    stored = sequence_registration(essay_id)
    supplied = filled.get("registration_number")
    if supplied in (None, "", False):
        supplied = filled.get("student_number")
    if stored:
        filled["registration_number"] = stored
        return filled
    kept = remember_registration(essay_id, supplied)
    if kept:
        filled["registration_number"] = kept
    return filled


def student_fields_label(essay_id: str, pack: dict[str, Any]) -> str:
    """Present title-page fields the brief required. Omitted when none are present."""
    record = _record(essay_id)
    spec = record.get("title_page")
    if not isinstance(spec, dict):
        return "omitted"
    present: list[str] = []
    number = pack.get("registration_number")
    if number in (None, "", False):
        number = pack.get("student_number")
    if spec.get("registration") and number not in (None, "", False):
        present.append("registration")
    student = pack.get("student_name")
    if spec.get("name") == "required" and isinstance(student, str) and student.strip():
        present.append("name")
    if not present:
        return "omitted"
    return ",".join(present)
