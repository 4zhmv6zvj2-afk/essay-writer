"""Backwards-compatible italic/roman run styling facade delegating to ``camp_cite``."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from camp_cite.model import TextRun as CampTextRun
from camp_cite.styles.harvard_ctr import (
    StyledLine as CampStyledLine,
)
from camp_cite.styles.harvard_ctr import (
    mark_span as _camp_mark_span,
)
from camp_cite.styles.harvard_ctr import (
    runs_for_saved_line as _camp_runs_for_saved_line,
)
from camp_cite.styles.harvard_ctr import (
    style_reference_line as _camp_style_reference_line,
)
from essay_writer.citations.harvard._format import StyledLine, TextRun


def _to_legacy_line(line: CampStyledLine) -> StyledLine:
    return StyledLine(
        text=line.text,
        runs=tuple(TextRun(run.text, run.italic) for run in line.runs),
    )


def _mark_span(line: str, span: str) -> StyledLine | None:
    styled = _camp_mark_span(line, span)
    return _to_legacy_line(styled) if styled is not None else None


def _runs_for_saved_line(text: str) -> StyledLine:
    return _to_legacy_line(_camp_runs_for_saved_line(text))


def style_reference_line(
    line: str,
    sources: Sequence[Mapping[str, Any]] = (),
    *,
    exact_lookup: Mapping[str, StyledLine] | None = None,
) -> StyledLine:
    """Return a StyledLine with italic runs for a saved Harvard reference string."""
    camp_lookup: dict[str, CampStyledLine] | None = None
    if exact_lookup is not None:
        camp_lookup = {
            key: CampStyledLine(
                text=val.text,
                runs=tuple(CampTextRun(r.text, italic=r.italic) for r in val.runs),
            )
            for key, val in exact_lookup.items()
        }
    return _to_legacy_line(_camp_style_reference_line(line, sources, exact_lookup=camp_lookup))
