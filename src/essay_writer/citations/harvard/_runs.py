"""Italic/roman run styling for pre-existing or saved Harvard reference lines."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from essay_writer.citations.harvard._format import StyledLine, TextRun, format_reference

_QUOTED_TITLE = re.compile(r"['‘][^'‘’]+['’],\s+")
_YEAR_THEN_TITLE = re.compile(r"\(\d{4}[a-z]?\)\.?\s+")
_STANDALONE_QUOTED = re.compile(r"['‘](.+?)['’]")
_REVIEW_SUBTITLE = re.compile(r"\.\s+[Aa] review\b")
_CONTAINER_BREAK = re.compile(r",\s+(?=pp\.|\d|\()", re.IGNORECASE)
_TITLE_MARK = re.compile(r"[.!?]")
_CHAPTER_LEAD = re.compile(r"^in\s+", re.IGNORECASE)
_EDITOR_END = re.compile(r"\(\s*eds?\.?\s*\)\s*", re.IGNORECASE)
_ABBREVIATION_BEFORE = re.compile(r"(?:\b[A-Z]|\b(?:pp?|vol|no|fig|ed|eds|edn|Dr|Mr|Mrs|Ms|Prof))$")


def _to_styled(text: str, parts: Sequence[tuple[str, bool]]) -> StyledLine:
    runs = tuple(TextRun(piece, italic) for piece, italic in parts if piece)
    return StyledLine(text=text, runs=runs)


def _title_break_end(rest: str) -> int:
    for match in _TITLE_MARK.finditer(rest):
        index = match.start()
        mark = match.group(0)
        if mark in "!?":
            return index + 1
        before = rest[:index]
        after = rest[index + 1 :]
        if _ABBREVIATION_BEFORE.search(before):
            continue
        if before.endswith(tuple("0123456789")) and after[:1].isdigit():
            continue
        return index
    return -1


def _mark_span(line: str, span: str) -> StyledLine | None:
    if not span.strip():
        return None
    match = re.search(re.escape(span), line, flags=re.IGNORECASE)
    if match is None:
        return None
    return _to_styled(
        line,
        (
            (line[: match.start()], False),
            (line[match.start() : match.end()], True),
            (line[match.end() :], False),
        ),
    )


def _extend_review_subtitle(rest: str, end: int) -> int:
    match = _REVIEW_SUBTITLE.match(rest[end:])
    if match is None:
        return end
    return end + match.end()


def _runs_for_known_source(
    line: str,
    sources: Sequence[Mapping[str, Any]],
) -> StyledLine | None:
    folded = line.casefold()
    chosen = ""
    score = -1
    for source in sources:
        if not isinstance(source, Mapping):
            continue
        title = str(source.get("title") or "").strip()
        container = str(source.get("container") or "").strip()
        if title and title.casefold() not in folded:
            continue
        if container and container.casefold() in folded:
            span = container
            rank = len(title) + 1
        elif title and not container:
            span = title
            rank = len(title)
        else:
            continue
        if rank > score:
            chosen = span
            score = rank
    if not chosen:
        return None
    return _mark_span(line, chosen)


def _runs_for_saved_line(text: str) -> StyledLine:
    if not text:
        return StyledLine(text="", runs=())
    quoted = _QUOTED_TITLE.search(text)
    if quoted:
        start = quoted.end()
        rest = text[start:]
        if _CHAPTER_LEAD.match(rest):
            editor = _EDITOR_END.search(rest)
            if editor:
                title_start = editor.end()
                end = _title_break_end(rest[title_start:])
                if end > 0:
                    return _to_styled(
                        text,
                        (
                            (text[:start], False),
                            (rest[:title_start], False),
                            (rest[title_start : title_start + end], True),
                            (rest[title_start + end :], False),
                        ),
                    )
        break_at = _CONTAINER_BREAK.search(rest)
        end = break_at.start() if break_at else _title_break_end(rest)
        if end < 0:
            end = len(rest)
        journal = rest[:end]
        if journal.strip():
            return _to_styled(
                text,
                (
                    (text[:start], False),
                    (journal, True),
                    (rest[end:], False),
                ),
            )
    year = _YEAR_THEN_TITLE.search(text)
    if year:
        start = year.end()
        rest = text[start:]
        if rest.startswith(("'", "‘")):
            inner = _STANDALONE_QUOTED.match(rest)
            if inner and inner.group(1).strip():
                opening, closing = inner.span(1)
                return _to_styled(
                    text,
                    (
                        (text[:start], False),
                        (rest[:opening], False),
                        (rest[opening:closing], True),
                        (rest[closing:], False),
                    ),
                )
            return _to_styled(text, ((text, False),))
        end = _title_break_end(rest)
        if end > 0:
            end = _extend_review_subtitle(rest, end)
            return _to_styled(
                text,
                (
                    (text[:start], False),
                    (rest[:end], True),
                    (rest[end:], False),
                ),
            )
    return _to_styled(text, ((text, False),))


def style_reference_line(
    line: str,
    sources: Sequence[Mapping[str, Any]] = (),
    *,
    exact_lookup: Mapping[str, StyledLine] | None = None,
) -> StyledLine:
    """Return a StyledLine with italic runs for a saved Harvard reference string."""
    cleaned = line.strip() if isinstance(line, str) else ""
    if not cleaned:
        return StyledLine(text="", runs=())
    if exact_lookup is not None:
        hit = exact_lookup.get(cleaned)
        if hit is not None:
            return hit
    else:
        for source in sources:
            if not isinstance(source, Mapping):
                continue
            styled = format_reference(source)
            if styled.text == cleaned:
                return styled
    known = _runs_for_known_source(cleaned, sources)
    if known is not None:
        return known
    return _runs_for_saved_line(cleaned)
