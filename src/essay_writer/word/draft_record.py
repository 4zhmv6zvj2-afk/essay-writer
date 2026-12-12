"""An essay draft as a title, sections, and paragraphs with source markers.

A marker is `@S` and digits: `[@S3]`, `[@S3, p. 12]`, `[@S3, pp. 12-14]`,
`[@S3; @S7]`, or `@S3` when the author is the subject. Gates 7 and 9,
pack validation, and the first-draft citation-cap check all read this record.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, TypeGuard

from essay_writer.citations.cite_open import (
    page_printed_for_id,
    page_span_printed,
    source_by_short_id,
)

_ITEM = re.compile(r"@S(\d+)(?:,\s*(p|pp)\.\s+(\d+(?:\s*[-–—]\s*\d+)?))?\Z")
_NARRATIVE = re.compile(r"@S(\d+)")
_WORD = re.compile(r"[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*")
_HEADING_LINE = re.compile(r"^#{1,6}\s+(.+?)\s*$")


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
    from essay_writer.research.sources import is_retracted_source

    counts = _short_counts(sources)
    by_short = _unique_short_sources(sources)
    refusals: list[str] = []
    for section in record["sections"]:
        heading = section["heading"]
        entries: list[tuple[int, str]] = []
        if isinstance(heading, str) and heading.strip():
            entries.append((0, heading))
        entries.extend(enumerate(section["paragraphs"], start=1))
        for number, paragraph in entries:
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
                    matched_source = by_short.get(item.source_id)
                    if matched_source is not None and is_retracted_source(matched_source):
                        refusals.append(
                            _line(
                                heading,
                                number,
                                shown,
                                "that source has been retracted and cannot be cited.",
                            )
                        )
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


def paragraph_snippet(paragraph: str, limit: int = 72) -> str:
    """Short opening snippet of one paragraph for refusal messages."""
    collapsed = re.sub(r"\s+", " ", paragraph).strip()
    if len(collapsed) <= limit:
        return collapsed
    cut = collapsed[:limit].rsplit(" ", 1)[0].strip()
    if len(cut) < limit // 2:
        cut = collapsed[:limit].strip()
    return cut + "..."


def paragraph_label(heading: str, number: int, paragraph: str) -> str:
    """Human-readable paragraph locator with heading, number, and opening text."""
    snippet = paragraph_snippet(paragraph)
    if heading:
        return f'section {heading}, paragraph {number} ("{snippet}")'
    return f'paragraph {number} ("{snippet}")'


def record_from_pack(
    pack: Mapping[str, Any] | None = None, body: str | None = None
) -> dict[str, Any]:
    """Build a draft record from a pack or raw body text."""
    title = ""
    if isinstance(pack, Mapping):
        raw_title = pack.get("title")
        if isinstance(raw_title, str):
            title = raw_title.strip()
    if isinstance(body, str) and body.strip():
        lines = [line.strip() for line in body.splitlines() if line.strip()]
        sections: list[dict[str, Any]] = []
        heading = ""
        paragraphs: list[str] = []
        started = False
        for line in lines:
            match = _HEADING_LINE.fullmatch(line)
            if match is not None:
                if started:
                    sections.append({"heading": heading, "paragraphs": paragraphs})
                heading = match.group(1).strip()
                paragraphs = []
                started = True
                continue
            paragraphs.append(line)
            started = True
        if started:
            sections.append({"heading": heading, "paragraphs": paragraphs})
        return {"title": title, "sections": sections}
    if not isinstance(pack, Mapping):
        return {"title": "", "sections": []}
    raw_sections = pack.get("sections")
    if not isinstance(raw_sections, list):
        return {"title": title, "sections": []}
    built: list[dict[str, Any]] = []
    for section in raw_sections:
        if not isinstance(section, Mapping):
            continue
        raw_heading = section.get("heading")
        sec_heading = raw_heading.strip() if isinstance(raw_heading, str) else ""
        raw_body = section.get("body")
        raw_paragraphs = section.get("paragraphs")
        if isinstance(raw_body, str) and raw_body.strip():
            sec_paragraphs = [line.strip() for line in raw_body.splitlines() if line.strip()]
        elif isinstance(raw_paragraphs, list):
            sec_paragraphs = [
                item.strip() for item in raw_paragraphs if isinstance(item, str) and item.strip()
            ]
        else:
            sec_paragraphs = []
        built.append({"heading": sec_heading, "paragraphs": sec_paragraphs})
    return {"title": title, "sections": built}


_FROZEN_SAVED_FIELDS = frozenset(
    {
        "id",
        "source_id",
        "short_id",
        "locator",
        "author",
        "authors",
        "year",
        "title",
        "container",
        "journal",
        "volume",
        "issue",
        "pages",
        "article_number",
        "publisher",
        "place",
        "edition",
        "doi",
        "url",
        "accessed",
        "in_text",
        "reference",
        "field_sources",
        "printed_pages",
        "conflict",
        "gap",
        "note",
        "usable",
        "withheld",
        "retracted",
        "retraction_doi",
    }
)


def _source_matches_entry(entry: Mapping[str, Any], source: Mapping[str, Any]) -> bool:
    from essay_writer.research.sources import same_source

    src_short = str(source.get("short_id") or "").strip()
    ent_short = str(entry.get("short_id") or "").strip()
    if src_short and ent_short and src_short != ent_short:
        return False
    src_id = str(source.get("source_id") or source.get("id") or "").strip()
    ent_id = str(entry.get("source_id") or entry.get("id") or "").strip()
    if src_id and ent_id and src_id != ent_id:
        return False
    src_loc = str(source.get("locator") or "").strip().replace("\\", "/").casefold()
    ent_loc = str(entry.get("locator") or "").strip().replace("\\", "/").casefold()
    if src_loc and ent_loc and src_loc != ent_loc:
        return False
    if src_short and ent_short and src_short == ent_short:
        return True
    if src_id and ent_id and src_id == ent_id:
        return True
    if src_loc and ent_loc and src_loc == ent_loc:
        return True
    return same_source(dict(entry), dict(source))


def _sync_opened_pages(entry: dict[str, Any], essay_id: str) -> dict[str, Any]:
    """Sync opened-PDF page/article-number normalisation onto a saved source entry."""
    locator = entry.get("locator")
    if not isinstance(locator, str) or not locator.strip().lower().endswith(".pdf"):
        return entry
    from essay_writer.citations.cite_open import apply_opened_citation

    opened = apply_opened_citation(dict(entry), essay_id)
    out = dict(entry)
    if opened.get("pages"):
        out["pages"] = opened["pages"]
    else:
        out.pop("pages", None)
    if opened.get("article_number"):
        out["article_number"] = opened["article_number"]
    return out


def resolve_saved_sources(
    essay_id: str, pack_sources: Sequence[Mapping[str, Any]] | None = None
) -> list[dict[str, Any]]:
    """Saved source entries for ``essay_id``, filtered and enriched by ``pack_sources`` if given."""
    if essay_id:
        from essay_writer.research.saved_sources import list_written, load_citation_list

        if list_written(essay_id):
            entries = [
                _sync_opened_pages(dict(entry), essay_id)
                for entry in (load_citation_list(essay_id).get("entries") or [])
                if isinstance(entry, Mapping)
            ]
            if pack_sources is None:
                return entries
            matched: list[dict[str, Any]] = []
            for source in pack_sources:
                if not isinstance(source, Mapping):
                    continue
                found = next(
                    (entry for entry in entries if _source_matches_entry(entry, source)),
                    None,
                )
                if found is None:
                    continue
                merged = dict(found)
                for key, value in source.items():
                    if key in _FROZEN_SAVED_FIELDS:
                        continue
                    if value not in (None, ""):
                        merged[key] = value
                if not merged.get("id") and found.get("source_id"):
                    merged["id"] = found["source_id"]
                if not merged.get("short_id") and found.get("short_id"):
                    merged["short_id"] = found["short_id"]
                matched.append(merged)
            return matched
    return [dict(source) for source in (pack_sources or ()) if isinstance(source, Mapping)]


def _unique_short_sources(sources: Sequence[Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]:
    counts = _short_counts(sources)
    by_short: dict[str, Mapping[str, Any]] = {}
    for source in sources:
        ident = source.get("short_id")
        if not isinstance(ident, str) or not ident.strip():
            continue
        key = ident.strip()
        if counts.get(key) == 1:
            by_short[key] = source
    return by_short


def _format_marker_item(source: Mapping[str, Any], short_id: str, page: str, form: str) -> str:
    from essay_writer.research.sources import short_form

    stored = str(source.get("in_text") or "").strip() or short_form(source)
    inner = stored[1:-1].strip() if stored.startswith("(") and stored.endswith(")") else stored
    if not inner:
        inner = short_id
    page_suffix = ""
    if page:
        label = "pp." if re.search(r"[-–—]", page) else "p."
        page_suffix = f", {label} {page}"
    if form == "narrative":
        if ", " in inner:
            author_part, year_part = inner.rsplit(", ", 1)
            return f"{author_part} ({year_part}{page_suffix})"
        return inner
    return f"{inner}{page_suffix}"


def render_marker_text(
    text: str,
    sources: Sequence[Mapping[str, Any]],
) -> str:
    """Replace valid source markers with short Harvard citations for exact word counting."""
    if not isinstance(text, str) or "@S" not in text:
        return text if isinstance(text, str) else ""
    spans, _broken = read_markers(text)
    if not spans:
        return text
    by_short = _unique_short_sources(sources)
    if not by_short:
        return text
    out = text
    for span in reversed(spans):
        if any(item.source_id not in by_short for item in span.items):
            continue
        rendered_items = [
            _format_marker_item(by_short[item.source_id], item.source_id, item.page, span.form)
            for item in span.items
        ]
        if span.form == "narrative":
            rendered = rendered_items[0]
        else:
            rendered = "(" + "; ".join(rendered_items) + ")"
        out = out[: span.start] + rendered + out[span.end :]
    return out


def count_record_words(
    record: Mapping[str, Any],
    sources: Sequence[Mapping[str, Any]] = (),
    *,
    exclude_citations: bool,
) -> int:
    """Count words on a draft record, either excluding markers or rendering them first."""
    if not _readable(record):
        return 0
    total = 0
    for section in record["sections"]:
        for paragraph in section["paragraphs"]:
            if exclude_citations:
                spans, _broken = read_markers(paragraph)
                cleaned = paragraph
                for span in reversed(spans):
                    cleaned = cleaned[: span.start] + " " + cleaned[span.end :]
                total += len(_WORD.findall(cleaned))
            else:
                rendered = render_marker_text(paragraph, sources)
                total += len(_WORD.findall(rendered))
    return total


def _minimum_and_maximum(
    essay_id: str,
    word_count: int,
    sources: Sequence[Mapping[str, Any]],
    has_markers_in_record: bool,
    *,
    minimum_sources: int | None = None,
    maximum_sources: int | None = None,
) -> tuple[int | None, int | None]:
    from essay_writer.research.min_sources import (
        assignment_floor,
        cap_for_words,
        load_gather,
        rate_for_words,
    )

    floor_info = (
        assignment_floor(essay_id)
        if essay_id
        else {"floor_from": "no_length", "floor": 8, "words": None}
    )
    floor_from = floor_info.get("floor_from")
    raw_floor = floor_info.get("floor")
    stated_floor = (
        raw_floor
        if floor_from == "stated" and isinstance(raw_floor, int) and not isinstance(raw_floor, bool)
        else None
    )
    if maximum_sources is not None:
        cap = maximum_sources
    elif essay_id and floor_from == "no_length":
        cap = None
    else:
        cap = cap_for_words(word_count) if word_count > 0 else None
        if stated_floor is not None and cap is not None and stated_floor > cap:
            cap = stated_floor

    minimum: int | None
    if minimum_sources is not None:
        minimum = minimum_sources
    elif stated_floor is not None:
        minimum = stated_floor
        gather = load_gather(essay_id) if essay_id else None
        if (
            isinstance(gather, dict)
            and gather.get("exhausted") is True
            and isinstance(gather.get("count"), int)
            and not isinstance(gather.get("count"), bool)
        ):
            minimum = min(minimum, gather["count"])
    elif floor_from == "word_rate" and word_count > 0:
        has_saved_short = any(
            isinstance(s.get("short_id"), str) and s["short_id"].strip() for s in sources
        )
        has_written_list = False
        if not has_markers_in_record and not has_saved_short and essay_id:
            from essay_writer.research.saved_sources import list_written

            has_written_list = list_written(essay_id)
        if not has_markers_in_record and not has_saved_short and not has_written_list:
            minimum = None
        else:
            brief_words = floor_info.get("words")
            band_low = (
                round(brief_words * 0.9)
                if isinstance(brief_words, int)
                and not isinstance(brief_words, bool)
                and brief_words > 0
                else None
            )
            if (
                band_low is not None
                and word_count >= band_low
                and isinstance(raw_floor, int)
                and not isinstance(raw_floor, bool)
            ):
                minimum = raw_floor
            else:
                minimum = rate_for_words(word_count)
                if cap is not None:
                    minimum = min(minimum, cap)
            gather = load_gather(essay_id) if essay_id else None
            if (
                isinstance(gather, dict)
                and gather.get("exhausted") is True
                and isinstance(gather.get("count"), int)
                and not isinstance(gather.get("count"), bool)
            ):
                minimum = min(minimum, gather["count"])
    else:
        minimum = None
    return minimum, cap


def check_record_citations(
    record: object,
    sources: Sequence[Mapping[str, Any]],
    *,
    essay_id: str = "",
    exclude_citations: bool = False,
    opened_pages: Mapping[str, Sequence[object]] | None = None,
    minimum_sources: int | None = None,
    maximum_sources: int | None = None,
    check_floor: bool = True,
    check_cap: bool = True,
) -> dict[str, Any]:
    """Check markers, saved sources, opened pages, minimum number of sources, citation cap, and word count."""
    if not _readable(record):
        return {
            "ok": False,
            "refusals": ["The draft record is not readable."],
            "issues": [
                {
                    "code": "draft",
                    "kind": "unreadable",
                    "reason": "The draft record is not readable.",
                }
            ],
            "distinct_ids": [],
            "all_marker_ids": [],
            "cited_paragraphs": [],
            "has_markers": False,
            "word_count": 0,
            "minimum": None,
            "maximum": None,
            "cap_exceeded": False,
            "below_minimum": False,
        }

    from essay_writer.research.sources import is_retracted_source

    counts = _short_counts(sources)
    by_short = _unique_short_sources(sources)
    issues: list[dict[str, str]] = []
    distinct_ids: list[str] = []
    distinct_seen: set[str] = set()
    all_marker_ids: list[str] = []
    all_seen: set[str] = set()
    cited_paragraphs: list[str] = []
    cited_seen: set[str] = set()
    has_markers_in_record = False

    for section in record["sections"]:
        heading = section["heading"]
        entries: list[tuple[str, str]] = []
        if isinstance(heading, str) and heading.strip():
            entries.append((f"{heading} heading", heading))
        for number, paragraph in enumerate(section["paragraphs"], start=1):
            entries.append((paragraph_label(heading, number, paragraph), paragraph))
        for label, paragraph in entries:
            spans, broken = read_markers(paragraph)
            if spans or broken:
                has_markers_in_record = True
                if label not in cited_seen:
                    cited_seen.add(label)
                    cited_paragraphs.append(label)
            for marker in broken:
                issues.append(
                    {
                        "code": "source-marker",
                        "kind": "broken",
                        "reason": f"{label}, {marker}: that marker is not readable.",
                    }
                )
            for span in spans:
                shown = paragraph[span.start : span.end]
                for item in span.items:
                    if item.source_id not in all_seen:
                        all_seen.add(item.source_id)
                        all_marker_ids.append(item.source_id)
                    count = counts.get(item.source_id, 0)
                    if count != 1:
                        reason = (
                            "that source id is on more than one source."
                            if count > 1
                            else "that source is not on the list."
                        )
                        issues.append(
                            {
                                "code": "not-in-sources",
                                "kind": "duplicate-source" if count > 1 else "unknown-source",
                                "reason": f"{label}, {shown}: {reason}",
                            }
                        )
                        continue
                    matched_source = by_short.get(item.source_id)
                    if matched_source is not None and is_retracted_source(matched_source):
                        issues.append(
                            {
                                "code": "retracted-source",
                                "kind": "retracted",
                                "reason": (
                                    f"{label}, {shown}: that source has been retracted and cannot be cited."
                                ),
                            }
                        )
                        continue
                    if item.source_id not in distinct_seen:
                        distinct_seen.add(item.source_id)
                        distinct_ids.append(item.source_id)
                    if not item.page:
                        continue
                    if not page_printed_for_id(
                        item.source_id,
                        item.page,
                        sources,
                        essay_id or None,
                        opened_pages=opened_pages,
                    ):
                        issues.append(
                            {
                                "code": "not-in-sources",
                                "kind": "unprinted-page",
                                "reason": (
                                    f"{label}, {shown}: that page is not printed in the opened file."
                                ),
                            }
                        )

    word_count = count_record_words(record, sources, exclude_citations=exclude_citations)
    minimum, maximum = _minimum_and_maximum(
        essay_id,
        word_count,
        sources,
        has_markers_in_record,
        minimum_sources=minimum_sources,
        maximum_sources=maximum_sources,
    )

    cap_ids = distinct_ids if sources else all_marker_ids
    cap_exceeded = bool(check_cap and maximum is not None and len(cap_ids) > maximum)
    if cap_exceeded:
        where = "; ".join(cited_paragraphs)
        issues.append(
            {
                "code": "citation-cap",
                "kind": "over-cap",
                "reason": (
                    f"Too many distinct sources cited ({len(cap_ids)} in {word_count} words; "
                    f"cap is {maximum}). Cited paragraphs: {where}. "
                    "Revise those paragraphs to cite fewer sources."
                ),
            }
        )

    below_minimum = bool(check_floor and minimum is not None and len(distinct_ids) < minimum)
    if below_minimum:
        issues.append(
            {
                "code": "source-floor",
                "kind": "below-minimum",
                "reason": (
                    f"Too few distinct sources cited ({len(distinct_ids)} cited; "
                    f"minimum is {minimum})."
                ),
            }
        )

    return {
        "ok": not issues,
        "refusals": [issue["reason"] for issue in issues],
        "issues": issues,
        "distinct_ids": distinct_ids,
        "all_marker_ids": all_marker_ids,
        "cited_paragraphs": cited_paragraphs,
        "has_markers": has_markers_in_record,
        "word_count": word_count,
        "minimum": minimum,
        "maximum": maximum,
        "cap_exceeded": cap_exceeded,
        "below_minimum": below_minimum,
        "has_valid_cited_authors": all(
            (source := source_by_short_id(sid, sources)) is not None
            and isinstance(source.get("author") or source.get("authors"), (str, list))
            and bool(source.get("author") or source.get("authors"))
            and bool(source.get("year"))
            for sid in distinct_ids
        ),
    }
