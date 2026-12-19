"""Basics-opening lines, markdown rubric-table summaries, and draft seed/gate checks.

Clean leaf below drafting, ``word/review.py``, and ``diagnostics/build_status.py``.
One draft ask loads the assignment once through ``read_basics_opening`` and reuses it.
"""

from __future__ import annotations

import re
from typing import Any, NamedTuple

from essay_writer.brief import assignment_gate as essay_assignment_gate
from essay_writer.brief.assignment_gate import assignment_gate, mark_scheme_text
from essay_writer.brief.brief_contract import FINDINGS_HOW_TO_SCORE_HIGH, FINDINGS_NONE
from essay_writer.brief.brief_io import (
    begin_brief_ask,
    brief_ask_active,
    end_brief_ask,
    keep_opening,
    take_opening,
)
from essay_writer.workspace.confirm import PREVIEW, refuse
from essay_writer.workspace.state import load_state, save_state, state_lock

__all__ = [
    "BasicsOpening",
    "attach_basics_pass",
    "basics_pass_block",
    "basics_pass_lines",
    "basics_pass_opens",
    "basics_pass_replaced_wrong",
    "cached_approved_look",
    "confirm_gate",
    "maybe_seed_basics_on_draft",
    "read_basics_opening",
    "remember_approved_look",
    "seed_basics_look",
    "standard_opening",
]


class BasicsOpening(NamedTuple):
    """One load: whether a brief is active, and the three opening lines."""

    active: bool
    lines: tuple[str, str, str]


_RUBRIC_FIRST_CELL_HEADERS = frozenset(
    {
        "criterion",
        "criteria",
        "item/criterion",
        "item/criteria",
        "item / criterion",
        "item / criteria",
        "marking criterion",
        "marking criteria",
        "assessment criterion",
        "assessment criteria",
        "assessment area",
        "marking area",
        "area",
        "domain",
        "component",
        "dimension",
        "aspect",
        "section",
        "element",
    }
)
_RUBRIC_TOTAL_CELLS = frozenset({"total", "overall"})


def _pipe_cells(line: str) -> list[str]:
    raw = line.strip()
    if raw.startswith("|"):
        raw = raw[1:]
    if raw.endswith("|"):
        raw = raw[:-1]
    return [re.sub(r"\s+", " ", re.sub(r"[*_`]+", "", cell)).strip() for cell in raw.split("|")]


def _is_markdown_separator_row(cells: list[str]) -> bool:
    return bool(cells) and all(not cell or set(cell) <= set("-: ") for cell in cells)


def _format_plain_list(items: list[str]) -> str:
    if len(items) == 1:
        return items[0]
    if len(items) == 2:
        return f"{items[0]} and {items[1]}"
    return f"{', '.join(items[:-1])}, and {items[-1]}"


def _markdown_table_scores_summary(scheme: str, matched_index: int, band: str) -> str:
    """Plain-English summary for a Markdown rubric table row. Never emits raw pipes."""
    lines = scheme.splitlines()
    matched_cells = _pipe_cells(lines[matched_index])
    non_empty = [cell for cell in matched_cells if cell and not set(cell) <= set("-: ")]
    if not non_empty:
        return band

    next_is_sep = False
    for line in lines[matched_index + 1 :]:
        if not line.strip():
            break
        if "|" in line:
            next_is_sep = _is_markdown_separator_row(_pipe_cells(line))
        break

    first_folded = non_empty[0].casefold()
    is_header = next_is_sep or first_folded in _RUBRIC_FIRST_CELL_HEADERS
    if is_header:
        top_label = next(
            (cell for cell in non_empty if band.casefold() in cell.casefold()),
            band,
        )
        criteria: list[str] = []
        seen: set[str] = set()
        remaining = lines[matched_index + 1 :]
        for offset, line in enumerate(remaining):
            stripped = line.strip()
            if not stripped:
                next_nonempty = next(
                    (ln.strip() for ln in remaining[offset + 1 :] if ln.strip()), ""
                )
                if "|" in next_nonempty or re.match(
                    r"(?i)^#{0,3}\s*(?:page\s+\d+|rubric|marking|assessment)\b[^\n]*(?:\bcont(?:inued|\.)\b|\d+$)",
                    next_nonempty,
                ):
                    continue
                break
            if "|" not in line:
                if re.match(
                    r"(?i)^#{0,3}\s*(?:page\s+\d+|rubric|marking|assessment)\b[^\n]*(?:\bcont(?:inued|\.)\b|\d+$)",
                    stripped,
                ):
                    continue
                break
            cells = _pipe_cells(line)
            if _is_markdown_separator_row(cells) or not cells:
                continue
            name = cells[0].strip(" .:—-")
            folded = name.casefold()
            if (
                not name
                or folded in _RUBRIC_FIRST_CELL_HEADERS
                or folded in _RUBRIC_TOTAL_CELLS
                or folded in seen
            ):
                continue
            seen.add(folded)
            criteria.append(name)
        if criteria:
            summary = f"{_format_plain_list(criteria)} (top band: {top_label})"
        else:
            summary = top_label
    elif len(non_empty) >= 2:
        summary = f"{non_empty[0]}: {'; '.join(non_empty[1:])}"
    else:
        summary = non_empty[0]

    summary = re.sub(r"\s+", " ", summary.replace("|", " ")).strip().rstrip(".")
    if not summary or band.casefold() not in summary.casefold():
        return band
    return summary


def _three_opening_lines(essay_id: str, record: dict[str, Any]) -> tuple[str, str, str]:
    """The three opening lines from an assignment record this ask already loaded."""
    scheme = mark_scheme_text(essay_id)
    band = record.get("highest_band") if isinstance(record.get("highest_band"), str) else ""
    snippet = ""
    if record.get("mark_scheme") and band:
        for index, line in enumerate(scheme.splitlines()):
            if band.casefold() in line.casefold() and line.strip():
                if "|" in line:
                    snippet = _markdown_table_scores_summary(scheme, index, band)
                else:
                    snippet = re.sub(r"\s+", " ", line).strip()
                break

    # The assignment label picks the sentence. A later type uses the same label.
    kind = record.get("findings_opening")
    if kind == FINDINGS_HOW_TO_SCORE_HIGH and record.get("mark_scheme") and band:
        quoted = essay_assignment_gate.top_column_quote(scheme, band)
        scores = f"How to score high: {quoted}."
    elif kind == FINDINGS_NONE or not record.get("mark_scheme"):
        if essay_assignment_gate.percentage_weights_only(essay_id):
            scores = essay_assignment_gate.PERCENTAGE_WEIGHTS
        else:
            scores = essay_assignment_gate.NO_MARK_SCHEME
    elif snippet:
        scores = f"The mark scheme scores {snippet}."
    elif band:
        scores = f"The mark scheme scores {band}."
    else:
        scores = "The mark scheme is on this module and does not name what it scores."
    format_line = essay_assignment_gate.format_gap_line(essay_id, record.get("format"))
    question_line = essay_assignment_gate.question_gap_line(essay_id, record.get("question"))
    return scores, format_line, question_line


def read_basics_opening(essay_id: str) -> BasicsOpening:
    """Whether a brief is active, and the three opening lines.

    One draft ask loads the assignment once. A later call in that ask reuses
    the opening. A call outside an ask loads once for itself.
    """

    own = None
    if not brief_ask_active():
        own = begin_brief_ask()
    try:
        cached = take_opening(essay_id)
        if isinstance(cached, BasicsOpening):
            return cached
        record = essay_assignment_gate.read_assignment(essay_id)
        opening = BasicsOpening(
            active=record.get("active") is True,
            lines=_three_opening_lines(essay_id, record),
        )
        keep_opening(essay_id, opening)
        return opening
    finally:
        if own is not None:
            end_brief_ask(own)


def basics_pass_lines(essay_id: str) -> tuple[str, str, str]:
    """The three lines chat shows before a save. The question stays in the student's words."""
    return read_basics_opening(essay_id).lines


def standard_opening(essay_id: str) -> str:
    """The one scores line wherever a standard sentence is required.

    A diary table prints How to score high and the printed top column.
    An essay or a report with a scheme prints what the mark scheme scores.
    With no scheme, the line says no mark scheme is on the module.
    A later writing type uses this function. It does not grow a second sentence.
    """
    return basics_pass_lines(essay_id)[0]


def basics_pass_opens(text: str, lines: tuple[str, str, str]) -> bool:
    opened = [line.strip() for line in text.splitlines() if line.strip()]
    return len(opened) >= 3 and tuple(opened[:3]) == lines


def _scores_line_shaped(line: str) -> bool:
    return (
        line.startswith("The mark scheme scores")
        or line.startswith("How to score high:")
        or line.startswith(essay_assignment_gate.NO_MARK_SCHEME)
        or line == essay_assignment_gate.PERCENTAGE_WEIGHTS
        or line == "The mark scheme is on this module and does not name what it scores."
    )


def basics_pass_replaced_wrong(text: str, lines: tuple[str, str, str]) -> bool:
    """True when the note opens with three Basics-shaped lines that are not the brief's pass."""
    opened = [line.strip() for line in text.splitlines() if line.strip()]
    if len(opened) < 3:
        return False
    triple = tuple(opened[:3])
    if triple == lines:
        return False
    scores, format_line, question_line = triple
    if not format_line.startswith("Format:") or not question_line.startswith("Question:"):
        return False
    return _scores_line_shaped(scores)


def cached_approved_look(essay_id: str) -> str | None:
    value = load_state(essay_id).get("approved_look")
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def remember_approved_look(essay_id: str, look: str) -> None:
    if not isinstance(look, str) or not look.strip():
        return
    with state_lock(essay_id):
        state = load_state(essay_id)
        state["approved_look"] = look.strip()
        save_state(essay_id, state)


def seed_basics_look(
    essay_id: str,
    text: str,
    lines: tuple[str, str, str] | None = None,
) -> str:
    """Prefill the three Basics lines from this ask, or reuse the last approved look.

    Pass the lines this ask already loaded. A call without them loads once.
    """
    if lines is None:
        lines = read_basics_opening(essay_id).lines
    if basics_pass_opens(text, lines):
        return text
    cached = cached_approved_look(essay_id)
    stripped = text.strip()
    if not stripped:
        return cached if cached else "\n".join(lines)
    prefix = "\n".join(lines)
    if cached and basics_pass_opens(cached, lines):
        tail = stripped
        if tail.casefold() == cached.casefold():
            return cached
        return f"{prefix}\n{tail}"
    return f"{prefix}\n{stripped}"


def maybe_seed_basics_on_draft(
    essay_id: str,
    stage: str,
    confirm_phase: str | None,
    text: str,
    *,
    minting: bool,
) -> tuple[str, bool, BasicsOpening | None]:
    """On draft, prepend the Basics pass instead of refusing when the note never opened with it.

    Drafting steps (``stage == "5"``) do not read the brief here. Other steps read it once and
    return that load for the reply and the guidance in the same build.
    """
    if stage == "5":
        return text, False, None
    opening = read_basics_opening(essay_id)
    if minting or confirm_phase != PREVIEW or not opening.active:
        return text, False, opening
    lines = opening.lines
    if basics_pass_opens(text, lines) or basics_pass_replaced_wrong(text, lines):
        return text, False, opening

    seeded = seed_basics_look(essay_id, text, lines)
    return seeded, seeded != text, opening


def basics_pass_block(essay_id: str, text: str) -> dict[str, object] | None:
    """Refuse a save while the short Basics pass is not the first three lines.

    Daily use, with no brief and no mark scheme, is unchanged. Drafting steps do not call this.
    This ask loads the brief once and does not change the student's note.
    """
    opening = read_basics_opening(essay_id)
    if not opening.active:
        return None
    lines = opening.lines
    if basics_pass_opens(text, lines):
        return None
    if basics_pass_replaced_wrong(text, lines):
        reason = (
            "Before the save, the chat opens with the short opening summary. "
            "The first three lines are what the mark scheme scores, "
            "the format the brief names, and the assignment question in the student's words. "
            "Those three lines must match the brief on this module."
        )
    else:
        reason = (
            "Before the save, the chat opens with the short opening summary. "
            "The first three lines are what the mark scheme scores, "
            "the format the brief names, and the assignment question in the student's words. "
            "Delivering annotation.docx alone is not this pass."
        )
    return refuse(
        "basics-pass",
        reason,
        next=(
            "Start with the opening summary, the brief's format, and the assignment "
            "question in your own words, then try again."
        ),
        basics_pass=list(lines),
    )


def attach_basics_pass(essay_id: str) -> list[str] | None:
    """The three lines for a reply, when a brief or mark scheme is on the module."""
    opening = read_basics_opening(essay_id)
    if not opening.active:
        return None
    return list(opening.lines)


def confirm_gate(essay_id: str, look: str) -> dict[str, object] | None:
    """Refuse Confirm while the assignment requirements check is on and the note misses it."""
    report = assignment_gate(essay_id, look, seat="grok_bot")
    if report.get("ok") is True:
        return None
    return refuse(
        "assignment-gate",
        str(report.get("reason") or ""),
        next=str(
            report.get("next")
            or "Fix the assignment details noted above, then try this step again."
        ),
        assignment=report,
    )
