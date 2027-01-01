"""Pure validation and narrative-author deduplication helpers for Word rendering."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any, TypeGuard

from camp_cite.model import TextRun
from essay_writer.citations.writer_markers import MarkerSpan

_NARRATIVE_YEAR_START = re.compile(
    r"^(?:\d{4}[a-z]?|no\s+date(?:\s+[a-z])?|n\.d\.(?:-?[a-z])?|in\s+press(?:[-\s][a-z])?|forthcoming(?:[-\s][a-z])?)(?=$|\s|,|;|:)",
    re.IGNORECASE,
)
_NARRATIVE_YEAR_TOKEN = re.compile(
    r"(?i)(?:\b\d{4}[a-z]?|\bno\s++date(?:\s++[a-z])?|\bn\.d\.(?:-?[a-z])?|"
    r"\bin\s++press(?:[-\s][a-z])?|\bforthcoming(?:[-\s][a-z])?)(?=\s*+(?:,|$))"
)
_INVERTED_LEAD_INITIALS_RE = re.compile(
    r"^([^,&]+),\s*([A-Z](?:[.\s\-]*[A-Z]\.?){0,4})(?=\s*(?:&|and|et\s+al\.?|$))"
)
_LEADING_DOTTED_INITIALS_RE = re.compile(r"^((?:[A-Z]\.(?:-[A-Z]\.)?\s++)+)(.+)$")
_POSSESSIVE_TAIL = re.compile(r"(?:['\u2019]s|['\u2019])$")
_BRACKET_ORG_ABBR_TAIL = re.compile(r"\s+\[([A-Z][A-Z0-9&.\-]{1,15})\]$")

_VISUAL_OPTIONAL_TEXT_KEYS = (
    "section_id",
    "source_line",
    "x_label",
    "y_label",
    "caption",
    "source_note",
)


def clean_text(val: object) -> str:
    return str(val).strip() if isinstance(val, (int, str)) and not isinstance(val, bool) else ""


def is_seq(value: object) -> TypeGuard[Sequence[Any]]:
    return isinstance(value, Sequence) and not isinstance(value, (str, bytes))


def _ends_with_author_boundary(prefix: str, candidate: str) -> bool:
    if not candidate or len(prefix) < len(candidate):
        return False
    if prefix[-len(candidate) :].casefold() != candidate.casefold():
        return False
    boundary_pos = len(prefix) - len(candidate)
    return boundary_pos == 0 or not prefix[boundary_pos - 1].isalnum()


def _split_author_and_year_tail(part: str) -> tuple[str, str, bool] | None:
    """Split a citation part like ``Smith, 2020, p. 12`` or ``Smith 2020, p. 12`` into ``(author, rest, had_comma)``."""
    match = _NARRATIVE_YEAR_TOKEN.search(part)
    if match is None or match.start() == 0:
        return None
    raw_prefix = part[: match.start()]
    if not (raw_prefix[-1].isspace() or raw_prefix[-1] == ","):
        return None
    trimmed_prefix = raw_prefix.rstrip()
    had_comma = trimmed_prefix.endswith(",")
    author = trimmed_prefix.rstrip(",").rstrip()
    rest = part[match.start() :].strip()
    if not author or not rest or _NARRATIVE_YEAR_START.match(rest) is None:
        return None
    return author, rest, had_comma


def _narrative_author_candidates(lead_author: str) -> list[str]:
    """Generate narrative surface forms matching ``lead_author`` (inverted initials, '&'/'and', Oxford comma)."""
    bases: list[str] = [lead_author]
    inv_m = _INVERTED_LEAD_INITIALS_RE.match(lead_author)
    if inv_m is not None:
        surname_part = inv_m.group(1).strip()
        inits_raw = inv_m.group(2).strip()
        tail = lead_author[inv_m.end() :]
        tokens = [ch for ch in inits_raw if ch.isalpha()]
        if tokens and surname_part:
            spaced = " ".join(tokens)
            dotted = " ".join(f"{t}." for t in tokens)
            stacked = "".join(tokens)
            for form in (spaced, dotted, stacked):
                bases.append(f"{form} {surname_part}{tail}")
    dot_m = _LEADING_DOTTED_INITIALS_RE.match(lead_author)
    if dot_m is not None:
        undotted = dot_m.group(1).replace(".", "")
        bases.append(f"{undotted}{dot_m.group(2)}")

    candidates: list[str] = []
    seen: set[str] = set()
    for base in bases:
        forms = [base]
        if " & " in base:
            forms.append(base.replace(" & ", " and "))
            if ", " in base and ", & " not in base:
                forms.append(base.replace(" & ", ", and "))
            if ", & " in base:
                forms.append(base.replace(", & ", " and "))
        elif " and " in base and ", " in base and ", and " not in base:
            forms.append(base.replace(" and ", ", and "))
        for form in forms:
            key = form.casefold()
            if key not in seen:
                seen.add(key)
                candidates.append(form)
    return candidates


def _parse_uniform_author_parts(visible: str) -> tuple[str, bool, list[str]] | None:
    parts = [part.strip() for part in visible[1:-1].split(";")]
    if not parts:
        return None
    lead_author = ""
    had_comma = True
    rests: list[str] = []
    for part in parts:
        split = _split_author_and_year_tail(part)
        if split is None:
            return None
        author, rest, part_comma = split
        if not lead_author:
            lead_author = author
            had_comma = part_comma
        elif author.casefold() != lead_author.casefold():
            return None
        rests.append(rest)
    return lead_author, had_comma, rests


def strip_redundant_narrative_author(
    span: MarkerSpan,
    visible: str,
    preceding_text: str,
    *,
    full_org_name: str = "",
) -> str:
    """Drop duplicated author name in ``Author [@S1, p. 12]`` -> ``Author (2020, p. 12)``.

    Supports both comma-separated styles (CTR / APA 7th) and comma-free UNSW
    Australian Harvard, including group abbreviations in both styles.
    """
    if (
        span.form != "parenthetical"
        or not preceding_text
        or not preceding_text[-1].isspace()
        or not (visible.startswith("(") and visible.endswith(")"))
        or any(item.primary_author for item in span.items)
    ):
        return visible
    parsed = _parse_uniform_author_parts(visible)
    if parsed is None:
        return visible
    lead_author, had_comma, rests = parsed
    prefix = _POSSESSIVE_TAIL.sub("", preceding_text.rstrip())
    for cand in _narrative_author_candidates(lead_author):
        if _ends_with_author_boundary(prefix, cand):
            return "(" + "; ".join(rests) + ")"
    abbr_match = _BRACKET_ORG_ABBR_TAIL.search(lead_author)
    if abbr_match is not None:
        base_author = lead_author[: abbr_match.start()].strip()
        abbr = abbr_match.group(1)
        if _ends_with_author_boundary(prefix, base_author):
            joiner = ", " if had_comma else " "
            return "(" + "; ".join(f"{abbr}{joiner}{r}" for r in rests) + ")"
    if full_org_name and _ends_with_author_boundary(prefix, full_org_name):
        return "(" + "; ".join(rests) + ")"
    return visible


def preserve_runs_after_strip(
    original_runs: tuple[TextRun, ...],
    raw_visible: str,
    stripped_visible: str,
) -> tuple[TextRun, ...]:
    """Slice ``original_runs`` so italic/bold spans survive redundant-author stripping."""
    if not original_runs or not any(r.italic or r.bold for r in original_runs):
        return (TextRun(stripped_visible),)
    if stripped_visible == raw_visible:
        return original_runs
    char_styles: list[tuple[bool, bool, bool, bool]] = []
    for run in original_runs:
        style_key = (run.italic, run.bold, run.superscript, run.small_caps)
        char_styles.extend([style_key] * len(run.text))
    if len(char_styles) != len(raw_visible):
        return (TextRun(stripped_visible),)

    out: list[TextRun] = []
    search_from = 0
    if stripped_visible.startswith("(") and stripped_visible.endswith(")"):
        out.append(TextRun("("))
        inner_parts = stripped_visible[1:-1].split("; ")
        for idx, part in enumerate(inner_parts):
            if idx > 0:
                out.append(TextRun("; "))
            pos = raw_visible.find(part, search_from)
            if pos >= 0:
                for offset, ch in enumerate(part):
                    it, bo, sup, sc = char_styles[pos + offset]
                    if out and (
                        out[-1].italic == it
                        and out[-1].bold == bo
                        and out[-1].superscript == sup
                        and out[-1].small_caps == sc
                    ):
                        out[-1] = TextRun(
                            out[-1].text + ch,
                            italic=it,
                            bold=bo,
                            superscript=sup,
                            small_caps=sc,
                        )
                    else:
                        out.append(TextRun(ch, italic=it, bold=bo, superscript=sup, small_caps=sc))
                search_from = pos + len(part)
            else:
                out.append(TextRun(part))
        out.append(TextRun(")"))
        return tuple(out)
    return (TextRun(stripped_visible),)


def _is_grid_container(value: object, *, allow_sequence: bool) -> bool:
    if allow_sequence:
        return is_seq(value)
    return isinstance(value, list)


def _validate_table_headers(
    raw_headers: object,
    *,
    allow_sequence: bool,
    table_index: int | None,
) -> tuple[list[str] | None, str | None]:
    if raw_headers is None:
        return None, None
    if (
        not _is_grid_container(raw_headers, allow_sequence=allow_sequence)
        or not isinstance(raw_headers, Sequence)
        or not raw_headers
        or not all(isinstance(cell, str) for cell in raw_headers)
        or not any(cell.strip() for cell in raw_headers)
    ):
        msg = (
            f"tables[{table_index}].headers must be a non-empty list of text cells."
            if table_index is not None
            else "Draft table headers must be a non-empty list of text cells."
        )
        return None, msg
    return [cell.strip() for cell in raw_headers], None


def _validate_table_rows(
    raw_rows: object,
    *,
    allow_sequence: bool,
    table_index: int | None,
    expected_cols: int | None,
) -> tuple[list[list[str]] | None, str | None]:
    if raw_rows is None:
        return None, None
    if (
        not _is_grid_container(raw_rows, allow_sequence=allow_sequence)
        or not isinstance(raw_rows, Sequence)
        or not raw_rows
    ):
        msg = (
            f"tables[{table_index}].rows must be a non-empty list of rows."
            if table_index is not None
            else "Draft table rows must be a non-empty list of rows."
        )
        return None, msg
    clean_rows: list[list[str]] = []
    for row_idx, row in enumerate(raw_rows):
        if (
            not _is_grid_container(row, allow_sequence=allow_sequence)
            or not isinstance(row, Sequence)
            or not row
            or not all(isinstance(cell, str) for cell in row)
        ):
            msg = (
                f"tables[{table_index}].rows[{row_idx}] must be a non-empty list of text cells."
                if table_index is not None
                else "Each draft table row must be a non-empty list of text cells."
            )
            return None, msg
        if expected_cols is None:
            expected_cols = len(row)
        elif len(row) != expected_cols:
            msg = (
                f"tables[{table_index}].rows[{row_idx}] has {len(row)} cells; expected {expected_cols}."
                if table_index is not None
                else "Draft table rows must match the table column count."
            )
            return None, msg
        clean_rows.append([cell.strip() for cell in row])
    return clean_rows, None


def validate_table_grid(
    raw_headers: object,
    raw_rows: object,
    *,
    allow_sequence: bool = False,
    table_index: int | None = None,
) -> tuple[list[str] | None, list[list[str]] | None, str | None]:
    """Validate optional structured table headers and rows."""
    if raw_headers is None and raw_rows is None:
        return None, None, None
    clean_headers, header_err = _validate_table_headers(
        raw_headers, allow_sequence=allow_sequence, table_index=table_index
    )
    if header_err is not None:
        return None, None, header_err
    expected_cols = len(clean_headers) if clean_headers is not None else None
    clean_rows, rows_err = _validate_table_rows(
        raw_rows,
        allow_sequence=allow_sequence,
        table_index=table_index,
        expected_cols=expected_cols,
    )
    if rows_err is not None:
        return None, None, rows_err
    return clean_headers, clean_rows, None


def validate_table_grid_strict(
    raw_headers: object,
    raw_rows: object,
    *,
    strict: bool = True,
) -> tuple[list[str] | None, list[list[str]] | None]:
    clean_headers, clean_rows, error = validate_table_grid(
        raw_headers, raw_rows, allow_sequence=True
    )
    if error is not None:
        if strict:
            raise ValueError(error)
        return None, None
    return clean_headers, clean_rows


def _validate_draft_sections(raw_sec: Sequence[Any]) -> list[dict[str, Any]]:
    sections: list[dict[str, Any]] = []
    for sec in raw_sec:
        if not isinstance(sec, Mapping) or not isinstance(sec.get("heading"), str):
            raise ValueError("The draft record is not readable.")
        paras = sec.get("paragraphs")
        if not is_seq(paras) or any(not isinstance(p, str) for p in paras):
            raise ValueError("The draft record is not readable.")
        sec_entry: dict[str, Any] = {"heading": sec["heading"], "paragraphs": list(paras)}
        sec_id = clean_text(sec.get("section_id"))
        if sec_id:
            sec_entry["section_id"] = sec_id
        sections.append(sec_entry)
    return sections


def _validate_visual_entry(
    item: object,
    *,
    kind: str,
    visual_kind: str,
    strict_visuals: bool,
) -> dict[str, Any]:
    if not isinstance(item, Mapping):
        raise ValueError(f"Draft {kind} entries must be objects.")
    label = clean_text(item.get("label"))
    if not label or not isinstance(item.get("label"), str):
        raise ValueError(f"Draft {kind} entry is invalid.")
    entry: dict[str, Any] = {"kind": visual_kind, "label": label}
    for opt_key in _VISUAL_OPTIONAL_TEXT_KEYS:
        val = item.get(opt_key)
        if isinstance(val, str) and val.strip():
            entry[opt_key] = val.strip()
    raw_chart_type = item.get("chart_type")
    if isinstance(raw_chart_type, str) and raw_chart_type.strip():
        ct = raw_chart_type.strip()
        if ct not in ("bar", "column", "line"):
            raise ValueError(f"Unsupported chart_type: {ct!r}")
        if visual_kind != "figure":
            raise ValueError(f"chart_type {ct!r} is only valid on figures.")
        entry["chart_type"] = ct
    if item.get("headers") is not None or item.get("rows") is not None:
        headers, rows = validate_table_grid_strict(
            item.get("headers"), item.get("rows"), strict=strict_visuals
        )
        if headers is not None:
            entry["headers"] = headers
        if rows is not None:
            entry["rows"] = rows
    return entry


def validate_draft(
    draft: object,
    *,
    strict_visuals: bool = True,
) -> tuple[str, list[dict[str, Any]], list[dict[str, Any]]]:
    if not isinstance(draft, Mapping):
        raise ValueError("The draft record is not readable.")
    title, raw_sec = draft.get("title"), draft.get("sections")
    if not isinstance(title, str) or not is_seq(raw_sec):
        raise ValueError("The draft record is not readable.")
    sections = _validate_draft_sections(raw_sec)
    visuals: list[dict[str, Any]] = []
    for kind in ("figures", "tables"):
        raw = draft.get(kind)
        if raw is None:
            continue
        if not is_seq(raw):
            raise ValueError(f"Draft {kind} must be a sequence.")
        visual_kind = "figure" if kind == "figures" else "table"
        for item in raw:
            visuals.append(
                _validate_visual_entry(
                    item, kind=kind, visual_kind=visual_kind, strict_visuals=strict_visuals
                )
            )
    return title.strip(), sections, visuals
