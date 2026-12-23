"""Pure tabular mark-scheme and weight-table parsing helpers for briefs."""

from __future__ import annotations

import re

from essay_writer.brief.brief_io import PERCENT_RE

FIELD_LINE = re.compile(r"(?i)^[A-Za-z][A-Za-z ]{0,40}:\s*\S")
BAND_RANGE = re.compile(r"(\d{1,3})\s*+%?\s*+[-–]\s*(\d{1,3})\s*%?")

# A plain weight row, a column header such as "Section Weight", and a pipe row
# open a weights block. A labelled field or ordinary prose does not, whatever
# percentage it carries, so `Word count: ... 10%` is not read as a weight.
_PLAIN_WEIGHT_ROW = re.compile(
    r"(?i)^\s*+(?:(?:[-*•]|\d{1,2}[.)])\s*+)?[A-Za-z](?:[A-Za-z &/'().,\-]{0,62}[A-Za-z&/'().,\-])?"
    r"(?:\s*+[—–\-:]\s*+|\s*+)\d{1,3}(?:\.\d+)?\s*+(?:%|pts?|points?|marks?)\s*+(?:\.\s*+)?$"
)
_WEIGHT_HEADER_WORDS = frozenset({
    "section", "sections", "part", "parts", "criterion", "criteria",
    "component", "components", "item", "items", "area", "areas",
    "weight", "weights", "weighting", "weightings", "mark", "marks",
    "percentage", "score", "%",
})  # fmt: skip
# A prose sentence that starts with one of these is not a weight row.
_PROSE_OPENERS = frozenset({
    "this", "these", "the", "a", "an", "there", "it", "you", "your",
    "students", "we", "each", "all", "some", "for", "in", "on", "at",
    "to", "and", "or", "if", "when", "where", "which", "that", "as",
    "by", "with",
})  # fmt: skip
_WEIGHT_LABEL_WORDS = frozenset({
    "section", "sections", "part", "parts", "criterion", "criteria",
    "component", "components", "item", "items", "area", "areas",
    "assessment", "task", "element", "elements", "topic", "topics",
})  # fmt: skip
_WEIGHT_VALUE_WORDS = frozenset({
    "weight", "weights", "weighting", "weightings", "mark", "marks",
    "percentage", "percentages", "score", "point", "points", "pt", "pts",
    "max", "out", "%",
})  # fmt: skip
_WEIGHT_BAND_WORDS = frozenset({
    "1st", "first", "2:1", "2:2", "3rd",
    "distinction", "merit", "credit", "pass", "fail",
})  # fmt: skip
_TOTAL_LABEL = re.compile(
    r"(?i)^(?:total|overall)(?:\s+(?:weight|weighting|marks?|points?|pts?|score|%))?$"
)
_CELL_PERCENT = re.compile(r"^\(?\s*(\d{1,3}(?:\.\d+)?)\s*%\s*\)?$")
_CELL_POINTS = re.compile(r"(?i)^\(?\s*(\d{1,3}(?:\.\d+)?)\s*(?:pts?|points?|marks?)\s*\)?$")
_CELL_BARE_NUM = re.compile(r"^\(?\s*(\d{1,3}(?:\.\d+)?)\s*\)?$")
POINTS_RE = re.compile(r"(?i)(?<![\d.])(\d{1,3}(?:\.\d+)?)\s*(?:pts?|points?|marks?)\b")
_POINTS_HEADER_WORDS = frozenset({"point", "points", "pt", "pts", "mark", "marks"})
_TABULAR_SPLIT = re.compile(r"\t| {2,}")


def _split_tabular_cells(line: str) -> list[str]:
    stripped = line.strip()
    if not stripped:
        return []
    if "|" in stripped:
        return [cell.strip() for cell in stripped.strip("|").split("|") if cell.strip()]
    return [cell.strip() for cell in _TABULAR_SPLIT.split(stripped) if cell.strip()]


def is_weight_table_header(line: str) -> bool:
    """True when a row is a multi-column header naming criteria/sections and weights."""
    if not line or PERCENT_RE.search(line) or BAND_RANGE.search(line):
        return False
    cells = _split_tabular_cells(line)
    if not 2 <= len(cells) <= 6:
        return False
    if any(len(re.findall(r"[A-Za-z0-9%]+", cell)) > 6 for cell in cells):
        return False
    first_words = re.findall(r"[A-Za-z]+", cells[0])
    if not first_words or first_words[0].casefold() in _PROSE_OPENERS:
        return False
    if not any(word.casefold() in _WEIGHT_LABEL_WORDS for word in first_words):
        return False
    for cell in cells:
        for token in re.findall(r"[A-Za-z0-9:]+", cell):
            if token.casefold() in _WEIGHT_BAND_WORDS:
                return False
    rest_tokens = [
        token.casefold() for cell in cells[1:] for token in re.findall(r"[A-Za-z%]+", cell)
    ]
    return any(token in _WEIGHT_VALUE_WORDS for token in rest_tokens)


def _header_uses_points(line: str) -> bool:
    cells = _split_tabular_cells(line)
    rest_tokens = [
        token.casefold() for cell in cells[1:] for token in re.findall(r"[A-Za-z%]+", cell)
    ]
    return any(token in _POINTS_HEADER_WORDS for token in rest_tokens) and "%" not in rest_tokens


def _tabular_weight_row(
    line: str,
    *,
    allow_bare_points: bool = False,
) -> tuple[str, float, bool, str] | None:
    """Parse one row of a standalone weight table as (label, value, is_total, unit)."""
    stripped = line.strip()
    if not stripped or stripped.startswith("#") or BAND_RANGE.search(stripped):
        return None
    if not stripped.startswith("|") and FIELD_LINE.match(stripped):
        return None
    cells = _split_tabular_cells(stripped)
    if len(cells) >= 2:
        if all(set(cell) <= set("-: ") for cell in cells):
            return None
        label = cells[0]
        if not re.search(r"[A-Za-z]", label) or len(re.findall(r"[A-Za-z]+", label)) > 16:
            return None
        pcts: list[float] = []
        pts: list[float] = []
        for cell in cells[1:]:
            match = _CELL_PERCENT.fullmatch(cell)
            if match:
                pcts.append(float(match.group(1)))
                continue
            pt_match = _CELL_POINTS.fullmatch(cell)
            if pt_match:
                pts.append(float(pt_match.group(1)))
                continue
            if allow_bare_points:
                num_match = _CELL_BARE_NUM.fullmatch(cell)
                if num_match:
                    pts.append(float(num_match.group(1)))
        if not pcts and not pts:
            tail = re.match(r"^(.*?)\s+(\d{1,3}(?:\.\d+)?)\s*%$", label)
            if tail and re.search(r"[A-Za-z]", tail.group(1)):
                label = tail.group(1).strip()
                pcts = [float(tail.group(2))]
        if len(pcts) == 1 and 0 < pcts[0] <= 100 and not pts:
            return label, pcts[0], bool(_TOTAL_LABEL.fullmatch(label.strip())), "%"
        if len(pts) == 1 and pts[0] > 0 and not pcts:
            return label, pts[0], bool(_TOTAL_LABEL.fullmatch(label.strip())), "pts"
        return None
    words = re.findall(r"[A-Za-z]+", stripped)
    if len(words) > 8 or (words and words[0].casefold() in _PROSE_OPENERS):
        return None
    if _PLAIN_WEIGHT_ROW.match(stripped):
        pcts = [float(value) for value in PERCENT_RE.findall(stripped)]
        if len(pcts) == 1 and 0 < pcts[0] <= 100:
            label = PERCENT_RE.sub("", stripped).strip(" -–—:.")
            return label, pcts[0], bool(_TOTAL_LABEL.fullmatch(label)), "%"
        pts = [float(value) for value in POINTS_RE.findall(stripped)]
        if len(pts) == 1 and pts[0] > 0:
            label = POINTS_RE.sub("", stripped).strip(" -–—:.")
            return label, pts[0], bool(_TOTAL_LABEL.fullmatch(label)), "pts"
    return None


def tabular_weights_block(brief: str, *, unit_filter: str | None = None) -> str:
    """Standalone tabular weight block summing to 100% (or point-based breakdown)."""
    if not brief:
        return ""
    lines = brief.splitlines()
    index = 0
    while index < len(lines):
        if not is_weight_table_header(lines[index]):
            index += 1
            continue
        allow_bare = _header_uses_points(lines[index])
        taken: list[str] = [lines[index].strip()]
        weights: list[float] = []
        units: set[str] = set()
        saw_blank = False
        pending = ""
        pos = index + 1
        while pos < len(lines):
            stripped = lines[pos].strip()
            if not stripped:
                if pending:
                    break
                if weights:
                    saw_blank = True
                pos += 1
                continue
            if stripped.startswith("#") or (
                not stripped.startswith("|") and FIELD_LINE.match(stripped)
            ):
                break
            if is_weight_table_header(stripped):
                break
            cells = _split_tabular_cells(stripped)
            if cells and all(set(cell) <= set("-: ") for cell in cells):
                pos += 1
                continue
            row = _tabular_weight_row(stripped, allow_bare_points=allow_bare)
            if row is not None:
                _label, value, is_total, unit = row
                if is_total:
                    pos += 1
                    break
                weights.append(value)
                units.add(unit)
                taken.append(f"{pending} {stripped}".strip() if pending else stripped)
                pending = ""
                saw_blank = False
                pos += 1
                continue
            if PERCENT_RE.search(stripped) or BAND_RANGE.search(stripped) or saw_blank or pending:
                break
            if len(re.findall(r"[A-Za-z]+", stripped)) > 12:
                break
            pending = stripped
            pos += 1
        if len(weights) >= 2 and len(units) == 1:
            unit = next(iter(units))
            if unit_filter is None or unit == unit_filter:
                if unit == "%" and abs(sum(weights) - 100.0) <= 0.01:
                    return "\n".join(taken).strip()
                if unit == "pts" and sum(weights) > 0:
                    return "\n".join(taken).strip()
        index = max(index + 1, pos)
    return ""


def opens_weights(first: str) -> bool:
    """True when this first line looks like a weights table or a weight row.

    A pipe row, a plain ``Drivers 20%`` row, and a column header are accepted.
    Anything else, a labelled field or prose, ends a weights block with nothing
    captured, so a percentage in ``Word count:`` is not read as a weight.
    """
    if first.lstrip().startswith("|") or is_weight_table_header(first):
        return True
    words = re.findall(r"[A-Za-z]+", first)
    if len(words) > 8 or (words and words[0].casefold() in _PROSE_OPENERS):
        return False
    if _PLAIN_WEIGHT_ROW.match(first):
        return True
    tokens = re.findall(r"[A-Za-z%]+", first)
    return bool(tokens) and all(token.casefold() in _WEIGHT_HEADER_WORDS for token in tokens)
