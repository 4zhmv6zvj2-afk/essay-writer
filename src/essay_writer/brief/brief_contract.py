"""Pure Brief-to-assignment-contract mapping.

Sits cleanly below ``brief/assignment_gate.py`` with zero imports from
``assignment_gate`` or ``word/``. Maps brief text and writing types onto
named parts, title-page specs, page layouts, and findings-opening labels.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from essay_writer.brief.cover_spec import (
    layout_spec,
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
from essay_writer.workspace.paths import module_code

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

GENERIC_ENTRY_RE = re.compile(r"(?i)\bentry\s+\d+\b")
GENERIC_HEADING_RE = re.compile(r"(?i)^entry\s+\d+$")
REPORT_HEADING_PREFIX_RE = re.compile(r"^\d+(?:\.\d+)*[.)]?\s+")
_BRIEF_GENRE_LINE = re.compile(
    r"(?im)^[ \t]*+(?:\|[ \t]*+)?genre[ \t]*+(?::[ \t]*+(?:\|[ \t]*+)?|\|[ \t]*+)([^\n|]++)$"
)
_PROGRAMME_LINE = re.compile(
    r"(?im)^[ \t]*+(?:[-*•][ \t]++)?(?:(?:degree|course)[ \t]++)?"
    r"(?:program(?:me)?|degree(?:[ \t]++(?:title|name))?)[ \t]*+(?::[ \t]*+(?:\|[ \t]*+)?|\|[ \t]*+)([^\n]++)$"
)
_REPORT_LIST_HEAD = re.compile(
    r"(?i)^\s*+(?:#{1,3}\s*+)?(?:(?:required|report|main)\s+){0,2}"
    r"sections?(?:\s+headings?)?(?:\s+[A-Za-z][A-Za-z'\-]*){0,2}\s*+:?\s*+$"
)
_REPORT_LIST_ITEM = re.compile(r"^\s*+(?:[-*]|\d{1,2}[.)])\s++(\S.*)$")

Mapper = Callable[..., dict[str, Any]]
_MAPPERS: dict[str, Mapper] = {}


def genre_from_brief_text(text: str) -> str | None:
    """Genre the brief names. Nothing is guessed from the module code."""
    if not isinstance(text, str) or not text.strip():
        return None
    plain = unmarked_labels(text.replace("\u00a0", " ").replace("\u202f", " "))
    match = _BRIEF_GENRE_LINE.search(plain)
    if match is not None:
        raw = re.sub(r"\s+", " ", match.group(1)).strip(" .").casefold()
        raw = re.sub(r"\(\s*(?:not|no|unlike|rather\s+than|instead\s+of)\b[^)]*\)", " ", raw)
        raw = re.sub(
            r"(?:[-–—,;]\s*|\s+)(?:not|unlike|rather\s+than|instead\s+of)\b.*$", "", raw
        ).strip(" .:-–—")
        if re.search(
            r"\b(?:reflective\s+(?:diary|journal|log|portfolio)|learning\s+(?:diary|journal|log)|diary)\b",
            raw,
        ):
            return "diary"
        if re.search(r"\breport\b", raw) and not re.search(r"\bessay\b", raw):
            return "report"
        if re.search(r"\bessay\b", raw) and not re.search(r"\breport\b", raw):
            return "essay"
        token = re.match(r"([a-z][a-z0-9_-]{0,40})\b", raw)
        if token is not None:
            return token.group(1)
    if diary_signals(text):
        return "diary"
    return None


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
    scheme: str = "",
) -> None:
    """Re-parse cover asks with any marking table, scrub crumbs, and extract module/programme."""
    title_page = record.get("title_page")
    if not isinstance(title_page, dict):
        return
    if writing_type in {None, "essay", "report", "diary"} and brief_body and table_span:
        title_page = title_page_spec(f"{brief_body}\n{table_span}")
    source_text = brief_body or brief
    cleaned_tp = scrub_title_page_labels(title_page, source_text)
    if scheme:
        scheme_tp = title_page_spec(scheme)
        if scheme_tp.get("name") == "forbidden":
            cleaned_tp = dict(cleaned_tp)
            cleaned_tp["name"] = "forbidden"
            cleaned_tp["fields"] = [
                key for key in (cleaned_tp.get("fields") or ()) if key != "name"
            ]
        if scheme_tp.get("registration") is True and cleaned_tp.get("registration") is not True:
            cleaned_tp = dict(cleaned_tp)
            cleaned_tp["registration"] = True
            fields = list(cleaned_tp.get("fields") or ())
            if "registration" not in fields:
                fields.append("registration")
            cleaned_tp["fields"] = fields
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
        plain_source = unmarked_labels(source_text.replace("\u00a0", " ").replace("\u202f", " "))
        prog_match = _PROGRAMME_LINE.search(plain_source)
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


def report_section_names(text: str) -> list[str]:
    """Section names a report brief or mark scheme lists under a sections heading."""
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
        item = _REPORT_LIST_ITEM.match(stripped)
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
    """A report keeps the sections the brief or the mark scheme names."""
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
