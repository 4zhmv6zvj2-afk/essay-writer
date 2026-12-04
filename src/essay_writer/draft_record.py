"""An essay draft as a title, sections, and paragraphs with source markers.

Nothing in the live essay path reads this record. A marker is `@S` and digits:
`[@S3]`, `[@S3, p. 12]`, `[@S3; @S7]`, or `@S3` when the author is the subject.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, TypeGuard

from essay_writer.cite_open import page_span_printed

_ITEM = re.compile(r"@S(\d+)(?:,\s*(p|pp)\.\s+(\d+(?:\s*[-–—]\s*\d+)?))?\Z")
_NARRATIVE = re.compile(r"@S(\d+)")


@dataclass(frozen=True)
class Marker:
    source_id: str
    page: str


@dataclass(frozen=True)
class Span:
    start: int
    end: int
    form: str
    items: tuple[Marker, ...]


def read_markers(text: str) -> tuple[list[Span], list[str]]:
    """Marker spans in one paragraph, and any marker text that is not readable."""
    spans: list[Span] = []
    broken: list[str] = []
    index = 0
    length = len(text)
    while index < length:
        bracket = text.find("[", index)
        at = text.find("@", index)
        if bracket < 0 and at < 0:
            break
        if at >= 0 and (bracket < 0 or at < bracket):
            if at > 0 and text[at - 1].isalnum():
                index = at + 1
                continue
            span = _narrative_at(text, at)
            if span is None:
                if text.startswith("@S", at):
                    end = _broken_end(text, at)
                    broken.append(text[at:end])
                    index = end
                    continue
                index = at + 1
                continue
            spans.append(span)
            index = span.end
            continue
        end = text.find("]", bracket + 1)
        chunk_end = length if end < 0 else end + 1
        chunk = text[bracket:chunk_end]
        if "@S" not in chunk:
            index = bracket + 1 if end < 0 else chunk_end
            continue
        if end < 0:
            broken.append(chunk)
            break
        items = _items(text[bracket + 1 : end])
        if items is None:
            broken.append(chunk)
            index = chunk_end
            continue
        spans.append(Span(bracket, chunk_end, "parenthetical", items))
        index = chunk_end
    return spans, broken


def draft_refusals(
    record: object,
    sources: Sequence[Mapping[str, Any]],
    opened_pages: Mapping[str, Sequence[object]] | None = None,
) -> list[str]:
    """Refusals for a draft record. An empty list means the markers are usable."""
    if not _readable(record):
        return ["The draft record is not readable."]
    counts = _short_counts(sources)
    refusals: list[str] = []
    for section in record["sections"]:
        heading = section["heading"]
        for number, paragraph in enumerate(section["paragraphs"], start=1):
            spans, broken = read_markers(paragraph)
            for marker in broken:
                refusals.append(_line(heading, number, marker, "that marker is not readable."))
            for span in spans:
                shown = paragraph[span.start : span.end]
                for item in span.items:
                    count = counts.get(item.source_id, 0)
                    if count != 1:
                        reason = (
                            "that source id is on more than one source."
                            if count > 1
                            else "that source is not on the list."
                        )
                        refusals.append(_line(heading, number, shown, reason))
                        continue
                    if not item.page:
                        continue
                    printed = _printed(opened_pages, item.source_id)
                    if not page_span_printed(item.page, printed):
                        refusals.append(
                            _line(
                                heading,
                                number,
                                shown,
                                "that page is not printed in the opened file.",
                            )
                        )
    return refusals


def _narrative_at(text: str, index: int) -> Span | None:
    match = _NARRATIVE.match(text, index)
    if match is None:
        return None
    end = match.end()
    if end < len(text) and text[end].isalnum():
        return None
    return Span(index, end, "narrative", (Marker(f"S{match.group(1)}", ""),))


def _broken_end(text: str, index: int) -> int:
    end = index + 2
    while end < len(text) and not text[end].isspace() and text[end] not in "[]":
        end += 1
    return end


def _items(inside: str) -> tuple[Marker, ...] | None:
    parts = [part.strip() for part in inside.split(";")]
    if not parts or any(not part for part in parts):
        return None
    items: list[Marker] = []
    for part in parts:
        match = _ITEM.fullmatch(part)
        if match is None:
            return None
        label, page = match.group(2), match.group(3) or ""
        if label == "p" and not page.isdigit():
            return None
        if label == "pp" and re.search(r"[-–—]", page) is None:
            return None
        items.append(Marker(f"S{match.group(1)}", page))
    return tuple(items)


def _readable(record: object) -> TypeGuard[dict[str, Any]]:
    if not isinstance(record, dict):
        return False
    if not isinstance(record.get("title"), str) or not isinstance(record.get("sections"), list):
        return False
    for section in record["sections"]:
        if not isinstance(section, dict):
            return False
        paragraphs = section.get("paragraphs")
        if not isinstance(section.get("heading"), str) or not isinstance(paragraphs, list):
            return False
        if any(not isinstance(paragraph, str) for paragraph in paragraphs):
            return False
    return True


def _short_counts(sources: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for source in sources:
        ident = source.get("short_id")
        if not isinstance(ident, str) or not ident.strip():
            continue
        key = ident.strip()
        counts[key] = counts.get(key, 0) + 1
    return counts


def _printed(
    opened_pages: Mapping[str, Sequence[object]] | None, source_id: str
) -> tuple[str, ...]:
    if opened_pages is None or source_id not in opened_pages:
        return ()
    return tuple(str(page) for page in opened_pages[source_id])


def _line(heading: str, paragraph: int, marker: str, reason: str) -> str:
    name = heading if heading else "untitled"
    return f"section {name}, paragraph {paragraph}, {marker}: {reason}"
